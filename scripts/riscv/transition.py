"""Discharge one-clock TinyChip wiring obligations on the flattened RTL.

The ALU value is a cut point. Its arithmetic is checked independently in Lean.
Yosys models one synchronous update between states s and t.
"""
import subprocess
from pathlib import Path


def wire(name, state="s"):
    return f"(|TinyChip_n {name}| {state})"


def memory(state):
    return f"(|TinyChip_m mem_ext.Memory| {state})"


def bv(n, width=64):
    return f"(_ bv{n} {width})"


def obligations(staged):
    checks = []

    def check(name, expr, state="s"):
        checks.append(f"(= {wire(name, state)} {expr})")

    reset = wire("reset")
    pc = wire("pc")
    insn = wire("insn")
    rd = wire("rd")
    valid = wire("core.alu.legal")
    pending = wire("core.execute") if staged else "true"
    commit = f"(and (not {reset}) {pending} {valid})"
    image = f"(select {memory('s')} ((_ extract 9 2) {pc}))"
    fetched = f"(ite (bvult {pc} {bv(0x80000400)}) {image} {bv(0, 32)})"
    loaded = f"(store {memory('s')} {wire('index')} {wire('word')})"
    checks.append(f"(= {memory('t')} (ite (and {reset} {wire('load')}) {loaded} {memory('s')}))")
    if staged:
        check("core.execute", f"(and (not {reset}) (not {pending}))", "t")
        check("core.execute_insn_r",
              f"(ite (and (not {reset}) (not {pending})) {fetched} {wire('core.execute_insn_r')})", "t")
        check("insn", wire("core.execute_insn_r"))
    else:
        check("insn", fetched)
    check("core.alu.insn", insn)
    for src, high, low in [("a", 19, 15), ("b", 24, 20)]:
        idx = f"((_ extract {high} {low}) {insn})"
        for i in range(32):
            value = wire(f"core.registers_{i}") if i else bv(0)
            checks.append(f"(=> (= {idx} {bv(i, 5)}) (= {wire('core.alu.'+src)} {value}))")
    check("rd", f"((_ extract 11 7) {insn})")
    check("data", f"(ite (= {rd} {bv(0, 5)}) {bv(0)} {wire('core.alu.result')})")
    check("retire", commit)
    check("fault", f"(and (not {reset}) {pending} (not {valid}))")
    check("pc", f"(ite {reset} {bv(0x80000000)} (ite {commit} (bvadd {pc} {bv(4)}) {pc}))", "t")
    for i in range(1, 32):
        name = f"core.registers_{i}"
        update = f"(and {commit} (= {rd} {bv(i, 5)}))"
        check(name, f"(ite {reset} {bv(0)} (ite {update} {wire('data')} {wire(name)}))", "t")
    return checks


def verify(name):
    rtl = Path(name + ".smt2").read_text()
    checks = obligations(name == "fetch")
    query = rtl + """
(declare-const s |TinyChip_s|)
(declare-const t |TinyChip_s|)
(assert (|TinyChip_h| s))
(assert (|TinyChip_h| t))
(assert (|TinyChip_t| s t))
(check-sat)
(assert (not (and
""" + "\n".join(checks) + "\n)))\n(check-sat)\n"
    file = name + ".check.smt2"
    Path(file).write_text(query)
    result = subprocess.run(["z3", "-T:90", file], text=True, capture_output=True, timeout=100)
    Path(name + ".z3").write_text(result.stdout + result.stderr)
    expected = "sat" if name == "badpc" else "unsat"
    if result.returncode or result.stdout.split() != ["sat", expected]:
        raise ValueError(f"Unexpected {name} transition check. Inspect {name}.z3")
    if name == "badpc":
        print("PC +8 mutation detected")
    else:
        print(name, len(checks), "transition obligations passed")


if __name__ == "__main__":
    for design in ("fetch", "fused", "badpc"):
        verify(design)
