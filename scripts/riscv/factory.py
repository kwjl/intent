"""ISA selection, AsciiDoc specification and architectural trace checks."""
from pathlib import Path
import json
from measure import START, require, trace_id

OP = ("ADD", "SLL", "SLT", "SLTU", "XOR", "SRL", "OR", "AND")
ENCODINGS = {name: (0xfe00707f, i << 12 | 0x33) for i, name in enumerate(OP)}
ENCODINGS.update(SUB=(0xfe00707f, 0x40000033), SRA=(0xfe00707f, 0x40005033))
ENCODINGS.update({("SLTIU" if name == "SLTU" else name + "I"): (0x707f, i << 12 | 0x13)
                  for i, name in enumerate(OP) if i not in (1, 5)})
SCHEDULES = {"fetch": "Separate fetch and execute", "fused": "Single-cycle execution",
             "inorder": "In-order pipeline", "ooo": "Out-of-order issue, ordered retirement"}


def selected(mask):
    return {n: v for i, (n, v) in enumerate(ENCODINGS.items()) if (mask >> i) & 1}


def restrict(body, mask):
    if mask == 65535:
        return body
    # ISA choices can only remove legal instructions from the shared decoder.
    guards = [f'((insn & "h{m:08x}".U) === "h{v:08x}".U)' for m, v in selected(mask).values()]
    anchor = "  val imm = insn(31, 20)"
    require(body.count(anchor) == 1 and guards, "Unknown integer decoder")
    return body.replace(anchor, '  legal := ' + ' ||\n    '.join(guards) + '\n' + anchor)


def specs(cfg, words):
    enabled = selected(int(cfg["isa"], 16))
    rows = "\n".join(f"|{name} |0x{m:08x} |0x{v:08x}" for name, (m, v) in enabled.items())
    Path("ISA.adoc").write_text(f"""= {cfg['name']} ISA
:revnumber: {cfg['run']}

RV64 integer subset with 32-bit instructions and 64-bit register values.
x0 always reads zero. Writes to x0 have no effect. Immediate operands are
sign-extended from 12 bits. Register shifts use the low six bits of rs2.
Unsupported instructions raise fault without retirement. No privilege or exception model.

[cols="1,1,1",options="header"]
|===
|Mnemonic |Mask |Match
{rows}
|===
""")
    Path("Architecture.adoc").write_text(f"""= {cfg['name']} architecture
:revnumber: {cfg['run']}

== Execution

{SCHEDULES[cfg['schedule']]}. A single hart retires in program order.
One clock. Synchronous active-high reset loads all 256 instruction words.
Entry is 0x80000000. Instruction RAM ends at 0x800003ff.
The loader zero fills unused words. The first out-of-range fetch returns zero.
No data bus, interrupts, cache, privileged boot or guest OS.

== Acceptance

Run {cfg['program']} ({len(words)} words). Match PC, instruction, rd and value
against the reference. The next zero word must fault within 4096 active cycles.
Observe retire and fault before the rising edge. Exclude reset and final fault
from retirement cycles. Fault injection enabled: {cfg['defect']}.
""")
    for index, word in enumerate(words):
        require(any(word & m == v for m, v in enabled.values()),
                f"ISA excludes word {index} (0x{word:08x})")


def compare(path, schedule, expected):
    rows = []
    cycles = 0
    fault = False
    with open(f"program.{schedule}.trace", "w") as trace:
        for i, line in enumerate(Path(path).read_text().splitlines(), start=1):
            c, p, w, d, a, r, f = line.split()
            got = [int(p, 16), int(w, 16), int(d), int(a, 16)]
            require(i <= 4096 and int(c) == i and not fault and r in ("0", "1") and f in ("0", "1"),
                    "Malformed waveform")
            order = len(rows)
            end = order == len(expected)
            ref = [START + 4 * order, 0, 0, 0] if end else expected[order]
            fault = f == "1"
            retire = r == "1"
            bad = (fault and (retire or not end or got[:2] != ref[:2])) or (retire and (end or got != ref))
            if schedule in ("fetch", "fused"):
                bad |= (retire or fault) != (schedule == "fused" or i % 2 == 0)
            if bad:
                diff = dict(cycle=i, order=order, sail=list(map(hex, ref)), chip=list(map(hex, got)),
                            retire=retire, fault=fault)
                Path("mismatch.json").write_text(json.dumps(diff, indent=2))
                raise ValueError(f"Mismatch at retirement {order}, cycle {i}. See mismatch.json")
            if retire:
                rows.append(got)
                cycles = i
                print(i, *got, file=trace)
    require(rows == expected and fault, "Incomplete trace or missing stop fault")
    return dict(trace=trace_id(rows), cycles=cycles, stop=i)
