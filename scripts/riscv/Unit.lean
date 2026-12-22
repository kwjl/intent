import Extracted

namespace Tiny
set_option maxRecDepth 8192
abbrev Reg := BitVec 5

inductive Op
  | add | sub | sll | slt | sltu | xor | srl | sra | or | and
  | addi | slti | sltiu | xori | ori | andi

def Op.isImm : Op → Bool
  | .addi | .slti | .sltiu | .xori | .ori | .andi => true
  | _ => false

def Op.f3 : Op → BitVec 3
  | .add | .sub | .addi => 0
  | .sll => 1
  | .slt | .slti => 2
  | .sltu | .sltiu => 3
  | .xor | .xori => 4
  | .srl | .sra => 5
  | .or | .ori => 6
  | .and | .andi => 7

def Op.f7 : Op → BitVec 7
  | .sub | .sra => 32
  | _ => 0

structure Inst where
  op : Op
  a : Reg
  b : Reg
  d : Reg
  imm : BitVec 12

def encode (i : Inst) : BitVec 32 :=
  let hi := if i.op.isImm then i.imm else i.op.f7 ++ i.b
  hi ++ i.a ++ i.op.f3 ++ i.d ++ (if i.op.isImm then 19#7 else 51#7)

def alu (i : Inst) (x y : BitVec 64) : BitVec 64 :=
  let b := if i.op.isImm then i.imm.signExtend 64 else y
  let sh := y.extractLsb 5 0
  match i.op with
  | .add | .addi => x + b
  | .sub => x - b
  | .sll => x <<< sh
  | .slt | .slti => (BitVec.ofBool (x.slt b)).zeroExtend 64
  | .sltu | .sltiu => (BitVec.ofBool (x.ult b)).zeroExtend 64
  | .xor | .xori => x ^^^ b
  | .srl => x >>> sh
  | .sra => x.sshiftRight sh.toNat
  | .or | .ori => x ||| b
  | .and | .andi => x &&& b

theorem wiring (i : Inst) :
    (encode i).extractLsb 19 15 = i.a ∧ (encode i).extractLsb 11 7 = i.d ∧
    (if i.op.isImm then (encode i).extractLsb 31 20 = i.imm
     else (encode i).extractLsb 24 20 = i.b) := by
  unfold encode
  split <;> simp (config := { index := false }) (disch := decide)
    [*, BitVec.extractLsb, BitVec.extractLsb'_append_eq_of_add_le,
     BitVec.extractLsb'_append_eq_of_le]

theorem lane (x : BitVec 512) (n : Nat) :
    BitVec.extractLsb' 0 64 (x >>> n) = BitVec.extractLsb' n 64 x := by
  rw [← BitVec.setWidth_eq_extractLsb' (by decide), BitVec.setWidth_ushiftRight_eq_extractLsb]

theorem extendImmediate (imm : BitVec 12) :
    BitVec.replicate 52 (imm.extractLsb' 11 1) ++ imm = imm.signExtend 64 := by
  ext i hi
  simp only [BitVec.getElem_append, BitVec.getElem_signExtend]
  split
  · rfl
  · rw [BitVec.getElem_replicate]
    simp [BitVec.msb_eq_getLsbD_last, Nat.mod_one]

theorem shiftAmount (n : Nat) :
    n % 64 % 18446744073709551616 = n % 64 := Nat.mod_eq_of_lt (by omega)

theorem truncateShift (x : BitVec 64) (n : Nat) :
    BitVec.extractLsb' 0 64 (x.setWidth 127 <<< n) = x <<< n := by
  rw [← BitVec.setWidth_eq_extractLsb' (by decide), BitVec.setWidth_shiftLeft_of_le (by decide)]
  simp

set_option maxHeartbeats 8000000 in
theorem integerUnit (i : Inst) (x y : BitVec 64) :
    rtl (encode i) x y = (1#1, alu i x y) := by
  obtain ⟨o, a, b, d, imm⟩ := i
  cases o <;> simp +ground (config := { index := false }) (disch := decide) only
    [Prod.mk.injEq, Bool.false_eq_true, ↓reduceIte, BitVec.extractLsb'_append_eq_left,
     BitVec.extractLsb'_eq_self, Nat.reduceSub, rtl, encode, alu, Op.isImm, Op.f3, Op.f7,
     BitVec.extractLsb, BitVec.extractLsb'_append_eq_of_add_le, BitVec.extractLsb'_append_eq_of_le] <;>
    simp [-BitVec.replicate_succ] <;>
    simp (config := { index := false }) (disch := decide) only
      [lane, BitVec.extractLsb'_append_eq_of_add_le, BitVec.extractLsb'_append_eq_of_le,
       BitVec.extractLsb'_eq_self, Nat.reduceSub, extendImmediate, shiftAmount, truncateShift]

theorem illegalZero (x y : BitVec 64) : (rtl 0 x y).1 = 0 := by
  simp [rtl]

theorem signBug :
    (mutant 0xfff00093 0 0).2 = 4095 ∧ (rtl 0xfff00093 0 0).2 = 0xffffffffffffffff := by
  simp only [rtl, mutant]
  bv_decide

end Tiny
