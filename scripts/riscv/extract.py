"""Translate the combinational IntegerUnit subset of Verilator JSON into Lean.
No executable text or identifiers from the input are copied into the proof.
"""
import hashlib
import json
import re
from pathlib import Path


def one(node, key):
    [child] = node[key]
    return child


def translate(file):
    tree = json.loads(Path(file).read_text())
    [module] = [m for m in tree["modulesp"] if m["type"] == "MODULE"]
    if module["name"] != "IntegerUnit":
        raise ValueError("Expected isolated IntegerUnit")
    types = {n["addr"]: n for n in next(n for n in tree["miscsp"]
                                       if n["type"] == "TYPETABLE")["typesp"]}
    names = {"insn": "inst", "a": "x", "b": "y"}

    def expr(n):
        def field(k):
            return expr(one(n, k + "p"))

        op = n["type"]
        if op == "VARREF":
            return names[n["name"]]
        if op == "CONST":
            size, value = re.fullmatch(r"(\d+)'s?h([\da-f]+)", n["name"]).groups()
            return f"({int(value, 16)}#{int(size)})"
        if op == "SEL":
            width = int(n["widthConst"])
            src = field("from")
            offset = one(n, "lsbp")
            if offset["type"] == "CONST":
                lo = int(re.fullmatch(r"\d+'h([\da-f]+)", offset["name"]).group(1), 16)
                return f"(BitVec.extractLsb' {lo} {width} {src})"
            # The eight 64-bit lanes are packed into 512 bits. Shifting
            # and truncating implements the indexed, in-range part-select.
            if n["declRange"] != "[7:0]" or width != 64:
                raise ValueError("Unexpected dynamic select")
            return f"(BitVec.extractLsb' 0 64 ({src} >>> {field('lsb')}))"
        if op == "EXTEND":
            high, low = types[n["dtypep"]]["range"].split(":")
            if low != "0":
                raise ValueError("Nonzero extension range")
            return f"(BitVec.zeroExtend {int(high) + 1} {field('lhs')})"
        if op == "REPLICATE":
            count = one(n, "countp")
            if count["type"] != "CONST":
                raise ValueError("Expected static repeat count")
            repeat = int(re.fullmatch(r"32'sh([\da-f]+)", count["name"]).group(1), 16)
            return f"(BitVec.replicate {repeat} {field('src')})"
        if op == "COND":
            return f"(if {field('cond')} = 1#1 then {field('then')} else {field('else')})"
        a, b = field("lhs"), field("rhs")
        if op in ("LT", "LTS", "EQ", "NEQ"):
            fn = {"LT": "BitVec.ult", "LTS": "BitVec.slt", "EQ": "BEq.beq", "NEQ": "bne"}[op]
            return f"(BitVec.ofBool ({fn} {a} {b}))"
        if op == "SHIFTRS":
            return f"(BitVec.sshiftRight {a} {b}.toNat)"
        operator = {"AND": "&&&", "OR": "|||", "XOR": "^^^", "ADD": "+", "SUB": "-",
                    "CONCAT": "++", "SHIFTL": "<<<", "SHIFTR": ">>>"}[op]
        return f"({a} {operator} {b})"

    body = []
    for statement in module["stmtsp"]:
        if statement["type"] == "VAR":
            continue
        if statement["type"] != "ALWAYS" or statement["keyword"] != "cont_assign":
            raise ValueError("Unexpected sequential logic")
        assign = one(statement, "stmtsp")
        target = one(assign, "lhsp")
        if assign["type"] != "ASSIGNW" or target["type"] != "VARREF" or target["name"] in names:
            raise ValueError("Expected single assignment")
        name = f"n{len(body)}"
        annot = " : BitVec 64" if types[assign["dtypep"]].get("range") == "63:0" else ""
        body.append(f"  let {name}{annot} := {expr(one(assign, 'rhsp'))}")
        names[target["name"]] = name
    return "\n".join([*body, f"  ({names['legal']}, {names['result']})"])


def emit_units():
    good = translate("fused.json")
    if translate("fetch.json") != good or translate("mutant.json") == good:
        raise ValueError("Unexpected ALU change")
    with open("Extracted.lean", "w") as out:
        out.write("import Std\nnamespace Tiny\n")
        for name, body in [("rtl", good), ("mutant", translate("mutant.json"))]:
            out.write(f"def {name} (inst : BitVec 32) (x y : BitVec 64) : BitVec 1 × BitVec 64 :=\n{body}\n")
        out.write("end Tiny\n")


def emit_sail(root):
    # Compile these exact generated definitions with their original types,
    # register accessors, SailM and arithmetic. Avoid unrelated vector ISA files.
    blocks = []
    for file, sha, defs in [
        ("InstsBegin", "a6193ae1b16d8b7c10cbc297813c5ebedab712d1efdbe00cc0e17f3ef7b5e54b",
         ["RETIRE_SUCCESS"]),
        ("InstsEnd", "7439452a71529a2eccbcec9d0496d01e9fee309785d7893201a0421bc38186f6",
         ["execute_ITYPE", "execute_RTYPE"]),
    ]:
        raw = (root / "LeanRV64D" / (file + ".lean")).read_bytes()
        if hashlib.sha256(raw).hexdigest() != sha:
            raise ValueError("Unexpected Sail input " + file)
        for name in defs:
            start = raw.index(b"\ndef " + name.encode() + b" ") + 1
            blocks.append(raw[start:raw.index(b"\n\n", start)].decode())
    Path("SailExec.lean").write_text("""import LeanRV64D.Regs
open Sail Sail.ConcurrencyInterfaceV1
noncomputable section
namespace LeanRV64D.Functions
open ExecutionResult
""" + "\n\n".join(blocks) + "\nend LeanRV64D.Functions\n")


if __name__ == "__main__":
    emit_units()
    emit_sail(Path.cwd().parent / "model")
