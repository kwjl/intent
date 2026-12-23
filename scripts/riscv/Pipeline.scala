// Appended to Tiny.scala's definitions. The queue is always in program order.
class PipelineEntry extends Bundle {
  val insn = UInt(32.W)
  val done = Bool()
  val legal = Bool()
  val result = UInt(64.W)
}

// One fetch, one IntegerUnit and one retirement per cycle at most. No branches
// in this subset, so a queue position also gives the instruction's PC.
class PipelineChip(ooo: Boolean) extends Module {
  override def desiredName = "TinyChip"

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
  val registers = RegInit(VecInit(Seq.fill(32)(0.U(64.W))))
  val depth = if (ooo) 4 else 2
  val entries = Reg(Vec(depth, new PipelineEntry))
  val count = RegInit(0.U(log2Ceil(depth + 1).W))
  val headIndex = RegInit(0.U(9.W))

  // Only the head can change architectural state. An illegal head freezes
  // the queue until reset, including any speculative results behind it.
  val complete = !reset.asBool && count.orR && entries(0).done
  pc := "h80000000".U(64.W) + (headIndex << 2)
  insn := Mux(count.orR, entries(0).insn, 0.U)
  rd := insn(11, 7)
  data := Mux(complete && rd.orR, entries(0).result, 0.U)
  retire := complete && entries(0).legal
  fault := complete && !entries(0).legal
  when(retire) {
    when(rd.orR) { registers(rd) := data }
    headIndex := headIndex + 1.U
  }

  // Read only committed values. Every older nonzero destination is busy
  // through its retiring edge. Ordered writes also protect WAR and WAW.
  val pending = VecInit(entries.indices.map(i => i.U < count && !entries(i).done))
  val oldest = PriorityEncoder(pending)
  val ready = VecInit(entries.indices.map { i =>
    val op = entries(i).insn
    val usesRs2 = op(6, 0) === "h33".U
    val blocked = (0 until i).map { j =>
      val dst = entries(j).insn(11, 7)
      dst.orR && (dst === op(19, 15) || (usesRs2 && dst === op(24, 20)))
    }.foldLeft(false.B)(_ || _)
    pending(i) && !blocked && (if (ooo) true.B else oldest === i.U)
  })
  val active = !reset.asBool && !fault
  val slot = PriorityEncoder(ready)
  val alu = Module(new IntegerUnit(false))
  alu.insn := entries(slot).insn
  alu.a := registers(alu.insn(19, 15))
  alu.b := registers(alu.insn(24, 20))

  // Exclude speculative stop words from the bypass witness. With 00100093
  // 00108093 00108093 00700113, cycle 5 issues word 3 ahead of word 2 in
  // out-of-order mode. The two results still retire on cycles 7 and 8.
  val issueValid = dontTouch(active && ready.asUInt.orR)
  val issuePc = dontTouch(pc + (slot << 2))
  val issueBypass = dontTouch(issueValid && alu.legal && slot > oldest)

  // Finish in the old slot, shift on retirement, then append. This order
  // allows a full queue to retire, execute and refill on the same edge.
  val executed = WireDefault(entries)
  when(issueValid) {
    executed(slot).done := true.B
    executed(slot).legal := alu.legal
    executed(slot).result := alu.result
  }
  entries := executed
  when(retire) {
    for (i <- 0 until depth - 1) { entries(i) := executed(i + 1) }
  }
  val retained = count - retire.asUInt
  val fetchIndex = headIndex + count
  val fetch = active && retained < depth.U && fetchIndex <= 256.U
  val fetched = Mux(fetchIndex < 256.U, mem(fetchIndex(7, 0)), 0.U)
  when(fetch) {
    val tail = retained(log2Ceil(depth) - 1, 0)
    entries(tail).insn := fetched
    entries(tail).done := false.B
  }
  count := retained + fetch.asUInt

  assert(count <= depth.U && headIndex <= 256.U)
  assert(registers(0) === 0.U)
  when(active && count.orR) { assert(retire || issueValid) }
  when(issueBypass) { assert(pending(oldest) && !ready(oldest)) }
}
