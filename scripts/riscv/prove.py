"""Check one design.json and program.sail against the frozen RV64 architecture."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
import time

from measure import SRC, digest, require, sha, trace_id


LEAN = SRC.parents[1] / ".dev/rv/lean-4.29.0-darwin_aarch64/bin/lean"
LEAN_SHA = "2974847fff2e2621502841f4c2dbac4035b4847d6060a4f2087cbc0d04005e37"
UNIT_SHA = "c0bf5ac9158ba01b8f5491295bb5c98f07fbf2b1d7ad49d3ccd01a9a374be893"
THEOREMS = ("bounds", "encodings", "profile", "effects")
ALLOWED = {"propext", "Quot.sound"}
SCOPE = "RV64 architectural model against Sail retirement events. No RTL or timing proof."


def instruction(word):
    """Produce a witness. Lean must re-encode it to the original word."""
    op, f3, f7 = word & 127, (word >> 12) & 7, word >> 25
    a, d = (word >> 15) & 31, (word >> 7) & 31
    if op == 19 and f3 not in (1, 5):
        name = ("addi", None, "slti", "sltiu", "xori", None, "ori", "andi")[f3]
        b, imm = 0, word >> 20
    elif op == 51 and (f7 == 0 or (f7 == 32 and f3 in (0, 5))):
        name = ("add", "sll", "slt", "sltu", "xor", "srl", "or", "and")[f3]
        if f7:
            name = "sub" if f3 == 0 else "sra"
        b, imm = (word >> 20) & 31, 0
    else:
        raise ValueError(f"Unsupported RV64 word {word:08x}")
    return f"⟨.{name}, {a}, {b}, {d}, {imm}⟩"


def events(trace):
    # Read the observed writes independently of design.json. A missing write
    # denotes x0. Reject over-wide literals before Lean can truncate them.
    rows = []
    for n, line in enumerate(trace.splitlines(), 1):
        if not rows and line in ("Unable to locate tohost symbol; disabling HTIF.",
                                 "Entry point: 0x80000000", "CSR mip (0x344) <- 0x0000000000000080"):
            continue
        fetch = re.fullmatch(r"\[([0-9]+)\] \[M\]: (0x[\da-fA-F]{1,16}) "
                             r"\((0x[\da-fA-F]{1,8})\)(?: .*)?", line)
        write = re.fullmatch(r"x([0-9]+) <- (0x[\da-fA-F]{1,16})", line)
        if fetch:
            index, pc, word = fetch.groups()
            require(int(index) == len(rows) < 256, f"Invalid Sail order at line {n}")
            rows.append([int(pc, 16), int(word, 16), 0, 0])
        elif write:
            rd, value = write.groups()
            require(rows and rows[-1][2] == 0 and 0 < int(rd) < 32, f"Invalid Sail write at line {n}")
            rows[-1][2:] = int(rd), int(value, 16)
        else:
            raise ValueError(f"Unexpected Sail output at line {n}")
    return rows


EXECUTE = """end Tiny

namespace Design
open Tiny
set_option maxRecDepth 16384
set_option maxHeartbeats 2000000

-- Bit positions in design.json's ISA mask, in factory.ENCODINGS order.
def slot : Op → Nat
  | .add => 0   | .sll => 1   | .slt => 2    | .sltu => 3
  | .xor => 4   | .srl => 5   | .or => 6     | .and => 7
  | .sub => 8   | .sra => 9   | .addi => 10  | .slti => 11
  | .sltiu => 12 | .xori => 13 | .ori => 14   | .andi => 15

-- One deterministic retirement per instruction after reset. No interrupts,
-- data memory, pipeline stages or cycles. A suppressed x0 write reports (0, 0).
abbrev Registers := Reg → BitVec 64
abbrev Event := BitVec 64 × BitVec 32 × Reg × BitVec 64

def execute (pc : BitVec 64) (r : Registers) : List Inst → List Event
  | [] => []
  | i :: rest =>
    let data := if i.d = 0 then 0 else alu i (r i.a) (r i.b)
    let next := fun d => if i.d ≠ 0 ∧ d = i.d then data else r d
    (pc, encode i, i.d, data) :: execute (pc + 4) next rest

"""

CLAIMS = """theorem bounds : 0 < words.length ∧ words.length ≤ 256 ∧
    ∀ e ∈ sailEvents, 0x80000000 ≤ e.1.toNat ∧ e.1.toNat + 4 ≤ 0x80000400 ∧
      e.1.toNat % 4 = 0 := by decide +kernel

theorem encodings : image.map encode = words := by decide +kernel

theorem profile : ∀ i ∈ image, isa.getLsbD (slot i.op) = true := by decide +kernel

theorem effects : execute 0x80000000 (fun _ => 0) image = sailEvents := by decide +kernel

-- Keep a local name such as Design.propext distinct from the core axiom.
set_option pp.fullNames true
#print axioms bounds
#print axioms encodings
#print axioms profile
#print axioms effects
end Design
"""


def source(words, rows, isa, inputs):
    # Embed the pinned architectural definitions verbatim, so Proof.lean
    # needs only Init and cannot pick up stale or design-provided .olean files.
    unit = (SRC / "Unit.lean").read_bytes()
    require(sha(unit) == UNIT_SHA, "Changed Unit.lean model")
    model = unit.decode().split("import Extracted\n", 1)[1].split("theorem wiring", 1)[0]
    result = f"-- {SCOPE}\n"
    for name, checksum in inputs.items():
        result += f"-- {name} SHA-256 {checksum}\n"
    result += "import Init\n" + model + EXECUTE
    result += f"def isa : BitVec 16 := 0x{isa:04x}\n\n"
    for name, ty, values in (
        ("image", "Inst", map(instruction, words)),
        ("words", "(BitVec 32)", (f"0x{w:08x}" for w in words)),
        ("sailEvents", "Event", (f"(0x{pc:016x}, 0x{w:08x}, {d}, 0x{v:016x})"
                                 for pc, w, d, v in rows)),
    ):
        result += f"def {name} : List {ty} := [\n  " + ",\n  ".join(values) + "]\n\n"
    return result + CLAIMS


def audit(output):
    proofs = {}
    for line in output.splitlines():
        match = re.fullmatch(r"'Design\.(\w+)' (?:does not depend on any axioms|"
                             r"depends on axioms: \[([^\]]+)\])", line)
        require(match, "Unexpected Lean diagnostic")
        name, deps = match.groups()
        used = set(deps.split(", ")) if deps else set()
        require(name not in proofs and used <= ALLOWED, f"Failed axiom audit for {name}")
        proofs[name] = sorted(used)
    require(set(proofs) == set(THEOREMS), "Missing or unexpected Lean theorem")
    return proofs


def prove(run, report, log):
    design = (run / "design.json").read_bytes()
    trace = (run / "program.sail").read_bytes()
    inputs = {"design.json": sha(design), "program.sail": sha(trace), "Unit.lean": UNIT_SHA,
              "prove.py": digest(__file__), "lean": LEAN_SHA}
    report["inputs"] = inputs
    config = json.loads(design)
    encoded = config.get("words") if isinstance(config, dict) else None
    require(isinstance(encoded, list) and 1 <= len(encoded) <= 256 and
            all(isinstance(w, str) and re.fullmatch("[0-9a-fA-F]{8}", w) for w in encoded),
            "Expected 1 to 256 eight-digit hex words in design.json")
    words = [int(w, 16) for w in encoded]
    # The original demo predates selectable subsets and enables every operation.
    isa = config.get("isa", "ffff")
    require(isinstance(isa, str) and re.fullmatch("[0-9a-fA-F]{4}", isa) and isa != "0000",
            "Expected a nonempty 16-bit ISA mask")
    rows = events(trace.decode())
    require(len(rows) == len(words), "Sail instruction count differs from design")
    report.update(instructions=len(words), isa=isa.lower(), sail=trace_id(rows))
    proof = source(words, rows, int(isa, 16), inputs)
    (run / "Proof.lean").write_text(proof)
    report["proofSha256"] = sha(proof.encode())
    require(digest(LEAN) == LEAN_SHA, "Changed pinned Lean binary")
    version = subprocess.check_output([LEAN, "--version"], env={}, timeout=10, text=True).strip()
    print(version, file=log)
    require("version 4.29.0," in version, "Expected Lean 4.29.0")
    report["tool"] = version
    cmd = [str(LEAN), "--trust=0", "--threads=2", "Proof.lean"]
    print("+", *cmd, file=log, flush=True)
    result = subprocess.run(cmd, cwd=run, env={}, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, timeout=90, text=True)
    print(result.stdout, end="", file=log)
    if result.returncode:
        failed = re.findall(r"'Design\.(\w+)' depends on axioms: \[[^\]]*\bsorryAx\b", result.stdout)
        if failed:
            raise ValueError("Lean could not prove " + ", ".join(failed))
    result.check_returncode()
    proofs = audit(result.stdout)
    for name in ("design.json", "program.sail", "Proof.lean"):
        expected = report["proofSha256"] if name == "Proof.lean" else inputs[name]
        require(digest(run / name) == expected, f"{name} changed during proof")
    report["proofs"] = proofs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path, metavar="RUN_DIR")
    run = parser.parse_args().run.resolve()
    if not run.is_dir():
        parser.error("Expected a design run directory")
    start = time.monotonic()
    for name in ("lean.json", "lean.log", "Proof.lean"):
        (run / name).unlink(missing_ok=True)
    report = dict(schema="intent.riscv.lean.v1", status="failed", scope=SCOPE)
    with (run / "lean.log").open("w") as log:
        try:
            prove(run, report, log)
            report["status"] = "passed"
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            report["error"] = str(exc)
            print(exc, file=log)
    report["elapsedSeconds"] = round(time.monotonic() - start, 3)
    report["log"] = digest(run / "lean.log")
    (run / "lean.json").write_text(json.dumps(report, indent=2) + "\n")
    if report["status"] != "passed":
        print(f"Lean failed: {report['error']}. See {run / 'lean.log'}", file=sys.stderr)
        return 1
    print(f"Lean verified a {report['instructions']}-word program. {SCOPE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
