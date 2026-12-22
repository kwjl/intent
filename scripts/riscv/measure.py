"""Frozen RV64 integer images, independent Sail runs and Verilator comparison."""
import hashlib
import json
import random
import re
import struct
import shutil
import subprocess
from pathlib import Path
from transition import obligations

START = 0x80000000
SEED = 42
SRC = Path(__file__).resolve().parent
NAMES = ("fetch", "fused", "mutant")
THEOREMS = ("wiring", "integerUnit", "x0Read", "x0Write", "retire", "illegalZero",
            "signBug", "fused", "staged", "chip")
ALLOWED = {"propext", "Quot.sound", "Classical.choice"}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def digest(path):
    return sha(Path(path).read_bytes())


def require(test, message):
    if not test:
        raise ValueError(message)


def immediate(f, dst, src, n):
    return (n & 4095) << 20 | src << 15 | f << 12 | dst << 7 | 0x13


def register(f, dst, a, b, alt=False):
    return int(alt) << 30 | b << 20 | a << 15 | f << 12 | dst << 7 | 0x33


def programs():
    # Edge cases, every supported opcode, write suppression and data dependencies.
    edge = [immediate(0, 1, 0, -1), immediate(0, 2, 0, 63),
            immediate(0, 0, 1, -2048), immediate(0, 3, 0, 2047)]
    edge += [register(f, 4 + f, 1, 2) for f in range(8)]
    edge += [register(f, 12 + f, 1, 2, True) for f in (0, 5)]
    edge += [immediate(f, 20 + f, 3, -2048) for f in (0, 2, 3, 4, 6, 7)]
    edge += [register(0, 31, 5, 5), register(0, 31, 31, 1)]
    chain = [immediate(0, 1, 1, 1) for _ in range(64)]
    rng = random.Random(SEED)
    validation = [immediate(0, i, 0, rng.randrange(-2048, 2048)) for i in range(1, 32)]
    while len(validation) < 256:
        d, a, b = [rng.randrange(32) for _ in range(3)]
        if rng.randrange(2):
            f = rng.randrange(8)
            validation.append(register(f, d, a, b, f in (0, 5) and rng.randrange(2)))
        else:
            validation.append(immediate(rng.choice((0, 2, 3, 4, 6, 7)), d, a,
                                        rng.randrange(-2048, 2048)))
    return {"edges": edge, "chain": chain, "heldout": validation}


def elf(words):
    code = struct.pack(f"<{len(words)}I", *words)
    header = struct.pack("<16sHHIQQQIHHHHHH", b"\x7fELF\x02\x01\x01", 2, 243, 1, START, 64,
                         0, 0, 64, 56, 1, 0, 0, 0)
    segment = struct.pack("<IIQQQQQQ", 1, 5, 4096, START, START, len(code), len(code), 4096)
    return (header + segment).ljust(4096, b"\0") + code


def run(args, log, stdin=None):
    result = subprocess.run(args, input=stdin, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, timeout=30)
    Path(log).write_text(result.stdout)
    result.check_returncode()
    return result.stdout


def oracle(label, words):
    path = label + ".elf"
    Path(path).write_bytes(elf(words))
    output = run(["sail_riscv_sim", "--stop-at-pc", hex(START + 4 * len(words)),
                  "--inst-limit", str(len(words) + 1), "--trace-instr", "--trace-reg", path],
                 label + ".sail")
    rows = []
    for line in output.splitlines():
        inst = re.match(r"^\[(\d+)\] \[M\]: (0x[\da-fA-F]+) \((0x[\da-fA-F]+)\)", line)
        write = re.fullmatch(r"x(\d+) <- (0x[\da-fA-F]+)", line)
        if inst:
            n, pc, word = [int(x, 0) for x in inst.groups()]
            require(n == len(rows) and pc == START + 4 * n and word == words[n], "Sail fetch")
            rd = (word >> 7) & 31
            rows.append([pc, word, rd, None if rd else 0])
        elif write:
            rd, value = [int(x, 0) for x in write.groups()]
            require(rows and rows[-1][2:] == [rd, None], "Sail write")
            rows[-1][-1] = value
    require(len(rows) == len(words) and all(r[-1] is not None for r in rows), "Sail incomplete")
    return rows


def trace_id(rows):
    return sha(b"".join(struct.pack("<QIBQ", *r) for r in rows))


def measure(name, label, words, expected):
    output = run([f"obj_{name}/VTinyChip"], f"{label}.{name}.trace",
                 "".join(f"{word:08x}\n" for word in words))
    raw = [list(map(int, line.split())) for line in output.splitlines()]
    require(len(raw) == len(expected), "partial trace")
    period = 2 if name == "fetch" else 1
    for n, row in enumerate(raw):
        require(len(row) == 5 and row[0] == period * (n + 1), "cycle or field count")
    rows = [r[1:] for r in raw]
    result = dict(cycles=raw[-1][0], trace=trace_id(rows))
    for n, (want, got) in enumerate(zip(expected, rows)):
        if got != want:
            result["difference"] = dict(order=n, cycle=raw[n][0], sail=list(map(hex, want)),
                                        chip=list(map(hex, got)))
            break
    return result


def audit(output):
    result = {}
    for name, axioms in re.findall(r"'Tiny\.(\w+)' depends on axioms: \[([^\]]*)\]", output):
        used = {a.strip() for a in axioms.split(",")}
        require(used <= ALLOWED, f"Unapproved axiom in {name}")
        result[name] = sorted(used)
    require(set(result) == set(THEOREMS), "Missing theorem")
    return result


def declarations():
    locations = {}
    for file in ("Unit.lean", "Chip.lean"):
        source = Path(file).read_text()
        for match in re.finditer(r"^theorem (\w+)\b", source, re.MULTILINE):
            name = match.group(1)
            if name in THEOREMS:
                start = match.start()
                locations[name] = dict(file=file, line=source.count("\n", 0, start) + 1,
                                       statement=source[start:source.index(":= by", start)].strip())
    require(set(locations) == set(THEOREMS), "Missing theorem statement")
    return locations


def lean_sources(root):
    # Pin the dependency sources that accompany the generated instructions.
    files = sorted(p for p in root.rglob("*.lean") if ".lake" not in p.parts)
    require(files, "Missing Lean dependencies")
    return sha("".join(f"{p.relative_to(root)} {digest(p)}\n" for p in files).encode())


def main():
    proofs = audit(Path("axioms.log").read_text())
    inputs = {s: digest(SRC / s) for s in ("Unit.lean", "Chip.lean", "Audit.lean", "Tiny.scala",
                                          "sim.cpp", "measure.py", "extract.py", "transition.py", "check.sh")}
    for s in ("Tiny.scala", "Unit.lean", "Chip.lean", "Audit.lean", "sim.cpp"):
        require(inputs[s] == digest(s), "Sources changed during replay")
    inputs["sail_riscv_sim"] = digest(shutil.which("sail_riscv_sim"))
    for s in ("model", "saillean"):
        inputs[s] = lean_sources(Path.cwd().parent / s)
    for s in ("SailExec.lean", "Extracted.lean"):
        inputs[s] = digest(s)
    for name in ("fetch", "fused", "badpc"):
        expected = ["sat", "sat" if name == "badpc" else "unsat"]
        require(Path(name + ".z3").read_text().split() == expected, "Transition proof")
    tests = []
    # Freeze every image and its Sail oracle before considering any RTL measurements.
    images = [(label, words, oracle(label, words)) for label, words in programs().items()]
    for label, words, expected in images:
        measurements = {name: measure(name, label, words, expected) for name in NAMES}
        ref = trace_id(expected)
        for name in ("fetch", "fused"):
            require(measurements[name]["trace"] == ref, f"{label} {name} mismatch")
        require(measurements["fused"]["cycles"] < measurements["fetch"]["cycles"], "No gain")
        tests.append(dict(name=label, elf=digest(label + ".elf"), retired=len(words),
                          sail=ref, **measurements))
        print(label, len(words), {name: m["cycles"] for name, m in measurements.items()})
    bug = tests[0]["mutant"].get("difference")
    require(bug and bug["order"] == 0 and bug["chip"][-1] == "0xfff" and
            bug["sail"][-1] == "0xffffffffffffffff", "Negative control escaped")
    report = dict(schema="intent.riscv.cycles.v1", seed=SEED, proofs=proofs, declarations=declarations(), inputs=inputs,
                  transitions={"fetch": len(obligations(True)), "fused": len(obligations(False)),
                               "badpc": "counterexample"},
                  rtl={s: digest(s + ".sv") for s in NAMES}, tests=tests,
                  tools={"Lean": "4.29.0", "Sail": "0.17.1", "Chisel": "6.7.0",
                         "firtool": "1.62.1", "Verilator": "5.054", "Yosys": "0.72", "Z3": "5.3.3"},
                  model="51c635c460125ac87955d061fcd902ce03b8011f",
                  runtime="079463134b9c50450b8393e1566a09fc492a34d9")
    Path("report.tmp").write_text(json.dumps(report, indent=2) + "\n")
    Path("report.tmp").replace("report.json")
    print("Report SHA-256", digest("report.json"))


if __name__ == "__main__":
    main()
