import Unit
import SailExec

namespace Tiny
open LeanRV64D LeanRV64D.Functions
noncomputable section

def sail (i : Inst) : SailM ExecutionResult :=
  let r := execute_RTYPE (.Regidx i.b) (.Regidx i.a) (.Regidx i.d)
  let k := execute_ITYPE i.imm (.Regidx i.a) (.Regidx i.d)
  match i.op with
  | .add => r .ADD
  | .sub => r .SUB
  | .sll => r .SLL
  | .slt => r .SLT
  | .sltu => r .SLTU
  | .xor => r .XOR
  | .srl => r .SRL
  | .sra => r .SRA
  | .or => r .OR
  | .and => r .AND
  | .addi => k .ADDI
  | .slti => k .SLTI
  | .sltiu => k .SLTIU
  | .xori => k .XORI
  | .ori => k .ORI
  | .andi => k .ANDI

-- Model the register ports with the generated Sail register accessors. The
-- unused second operand for OP-IMM is unconstrained by the component proof.
def commit (i : Inst) : SailM ExecutionResult := do
  let raw := encode i
  let x ← rX_bits (.Regidx (raw.extractLsb 19 15))
  let y ← if i.op.isImm then pure 0 else rX_bits (.Regidx (raw.extractLsb 24 20))
  let (valid, result) := rtl raw x y
  if valid = 1 then
    wX_bits (.Regidx (raw.extractLsb 11 7)) result
    pure RETIRE_SUCCESS
  else pure (.Illegal_Instruction ())

theorem x0Read : rX_bits (.Regidx 0) = pure 0 := by rfl
theorem x0Write (x : BitVec 64) : wX_bits (.Regidx 0) x = pure () := by rfl

set_option maxHeartbeats 1000000 in
theorem retire (i : Inst) : commit i = sail i := by
  have ⟨ha, hd, hb⟩ := wiring i
  obtain ⟨o, a, b, d, imm⟩ := i
  cases o <;> simp only [Op.isImm, if_true, if_false, Bool.false_eq_true] at hb <;>
    simp [commit, sail, ha, hd, hb, integerUnit, Op.isImm, alu, execute_RTYPE, execute_ITYPE,
      sign_extend, Sail.BitVec.signExtend, zero_extend, Sail.BitVec.zeroExtend, bool_to_bit,
      bool_bit_forwards, zopz0zI_s, zopz0zI_u, BitVec.ofBool, Sail.BitVec.toNatInt,
      Sail.shift_bits_left, Sail.shift_bits_right, shift_bits_right_arith, Sail.BitVec.extractLsb,
      BitVec.slt, BitVec.ult, Functions.log2_xlen, bind_assoc] <;> rfl
end
end Tiny

namespace Tiny
open LeanRV64D
noncomputable section

-- The image is the aligned, initialized prefix of instruction RAM from
-- the current PC. The output records the architectural retirement sequence.
abbrev Trace := List (BitVec 64 × ExecutionResult)

def reference (pc : BitVec 64) : List Inst → SailM Trace
  | [] => pure []
  | i :: rest => do
    let result ← sail i
    let tail ← reference (pc + 4) rest
    pure ((pc, result) :: tail)

inductive Phase | fetch | execute

-- Consume exactly one cycle per recursive transition. Fetch holds the PC
-- and all architectural registers. The fused schedule skips that phase.
def tick (staged : Bool) (phase : Phase) (pc : BitVec 64) (ram : List Inst) :
    Nat → SailM Trace
  | 0 => pure []
  | fuel + 1 =>
    match ram, phase with
    | [], _ => pure []
    | i :: rest, .fetch => tick staged .execute pc (i :: rest) fuel
    | i :: rest, .execute => do
      let result ← commit i
      let tail ← tick staged (if staged then .fetch else .execute) (pc + 4) rest fuel
      pure ((pc, result) :: tail)

theorem fused (pc : BitVec 64) (ram : List Inst) :
    tick false .execute pc ram ram.length = reference pc ram := by
  induction ram generalizing pc with
  | nil => rfl
  | cons i rest ih => simp [tick, reference, retire, ih]

theorem staged (pc : BitVec 64) (ram : List Inst) :
    tick true .fetch pc ram (ram.length * 2) = reference pc ram := by
  induction ram generalizing pc with
  | nil => rfl
  | cons i rest ih => simp [Nat.add_mul, tick, reference, retire, ih]

theorem chip (ram : List Inst) :
    tick true .fetch 0x80000000 ram (ram.length * 2) =
    tick false .execute 0x80000000 ram ram.length := by
  rw [staged, fused]
end
end Tiny
