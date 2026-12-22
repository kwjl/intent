//> using scala 2.13.16
//> using dep org.chipsalliance::chisel:6.7.0
//> using plugin org.chipsalliance:::chisel-plugin:6.7.0
import chisel3._
import chisel3.util._
import java.nio.file.{Files, Paths}

// RV64 integer slice. One hart, one clock, no interrupts or data memory.
// Accept all ten base OP instructions and the six non-shift OP-IMMs.
class IntegerUnit(badExtension: Boolean) extends RawModule {
  val insn = IO(Input(UInt(32.W)))
  val a = IO(Input(UInt(64.W)))
  val b = IO(Input(UInt(64.W)))
  val result = IO(Output(UInt(64.W)))
  val legal = IO(Output(Bool()))
  val f3 = insn(14, 12)
  val f7 = insn(31, 25)
  val immediate = insn(6, 0) === "h13".U
  val reg = insn(6, 0) === "h33".U
  val alternate = reg && f7 === 32.U
  legal := (immediate && f3 =/= 1.U && f3 =/= 5.U) ||
    (reg && (f7 === 0.U || (alternate && (f3 === 0.U || f3 === 5.U))))
  val imm = insn(31, 20)
  val extended = if (badExtension) imm.pad(64) else imm.asSInt.pad(64).asUInt
  val rhs = Mux(immediate, extended, b)
  val shift = b(5, 0)
  result := MuxLookup(f3, 0.U)(Seq(
    0.U -> Mux(alternate, a - rhs, a + rhs),
    1.U -> (a << shift)(63, 0),
    2.U -> (a.asSInt < rhs.asSInt).asUInt,
    3.U -> (a < rhs).asUInt,
    4.U -> (a ^ rhs),
    5.U -> Mux(alternate, (a.asSInt >> shift).asUInt, a >> shift),
    6.U -> (a | rhs),
    7.U -> (a & rhs)
  ))
}

class TinyCore(staged: Boolean, badExtension: Boolean) extends Module {
  val word = IO(Input(UInt(32.W)))
  val enabled = IO(Input(Bool()))
  val pc = IO(Output(UInt(64.W)))
  val insn = IO(Output(UInt(32.W)))
  val retire = IO(Output(Bool()))
  val fault = IO(Output(Bool()))
  val rd = IO(Output(UInt(5.W)))
  val data = IO(Output(UInt(64.W)))
  val registers = RegInit(VecInit(Seq.fill(32)(0.U(64.W))))
  val address = RegInit("h80000000".U(64.W))
  pc := address
  val execute = if (staged) {
    val pending = RegInit(false.B)
    when(enabled) { pending := !pending }
    insn := RegEnable(word, enabled && !pending)
    pending
  } else {
    insn := word
    true.B
  }
  val alu = Module(new IntegerUnit(badExtension))
  alu.insn := insn
  alu.a := registers(insn(19, 15))
  alu.b := registers(insn(24, 20))
  rd := insn(11, 7)
  data := Mux(rd.orR, alu.result, 0.U)
  retire := enabled && execute && alu.legal
  fault := enabled && execute && !alu.legal
  when(retire) {
    when(rd.orR) { registers(rd) := data }
    address := address + 4.U
  }
}

// Program port is used only while reset is asserted. The first word outside
// the 1 KiB program RAM is illegal, so execution cannot wrap to word zero.
class TinyChip(staged: Boolean, badExtension: Boolean) extends Module {
  val load = IO(Input(Bool()))
  val index = IO(Input(UInt(8.W)))
  val word = IO(Input(UInt(32.W)))
  val pc = IO(Output(UInt(64.W)))
  val insn = IO(Output(UInt(32.W)))
  val rd = IO(Output(UInt(5.W)))
  val data = IO(Output(UInt(64.W)))
  val retire = IO(Output(Bool()))
  val fault = IO(Output(Bool()))
  val mem = Mem(256, UInt(32.W))
  when(reset.asBool && load) { mem(index) := word }
  val core = Module(new TinyCore(staged, badExtension))
  core.enabled := !reset.asBool
  core.word := Mux(core.pc < "h80000400".U, mem(core.pc(9, 2)), 0.U)
  pc := core.pc
  insn := core.insn
  rd := core.rd
  data := core.data
  retire := core.retire
  fault := core.fault
}

object Emit extends App {
  for (name <- Seq("fetch", "fused", "mutant")) {
    val sv = _root_.circt.stage.ChiselStage.emitSystemVerilog(
      new TinyChip(name == "fetch", name == "mutant"),
      firtoolOpts = Array("-disable-all-randomization", "-strip-debug-info"))
    Files.writeString(Paths.get(name + ".sv"), sv)
  }
}
