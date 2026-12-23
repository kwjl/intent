// Compiled with the same TinyChip definitions and generated Image constants
// by both the local smoke simulation and the FireSim target.
class TinySmoke extends Module {
  val passed = IO(Output(Bool()))
  val failed = IO(Output(Bool()))
  val image = VecInit(Image.words.map(_.U(32.W)))
  val writes = VecInit(Image.data.map(_.U(64.W)))
  val size = Image.words.length
  require(size > 0 && size <= 256 && Image.data.length == size)

  // Initialize the entire asynchronous-read instruction RAM, including
  // trailing zeros. Do not let the program execute until the last write.
  val loaded = RegInit(0.U(9.W))
  val loading = loaded < 256.U
  when(loading) { loaded := loaded + 1.U }
  val dut = withReset(reset.asBool || loading) {
    Module(new TinyChip(staged = Image.staged, badExtension = false))
  }
  dut.load := loading
  dut.index := loaded(7, 0)
  def lookup(table: Vec[UInt], index: UInt): UInt =
    if (size == 1) table(0) else table(index(log2Ceil(size) - 1, 0))
  dut.word := Mux(loaded < size.U, lookup(image, loaded), 0.U)

  val order = RegInit(0.U(9.W))
  val pending = RegInit(false.B)
  val execute = if (Image.elastic) dut.retire || dut.fault
                else if (Image.staged) pending else true.B
  val active = RegInit(0.U(13.W))
  val atEnd = order === size.U
  val pc = "h80000000".U(64.W) + (order << 2)
  val expected = lookup(image, order)
  val commitOk = dut.retire && !dut.fault && dut.pc === pc &&
    dut.insn === expected && dut.rd === expected(11, 7) && dut.data === lookup(writes, order)
  val stopOk = dut.fault && !dut.retire && dut.pc === pc && dut.insn === 0.U
  val idleOk = !dut.retire && !dut.fault
  val done = RegInit(false.B)
  val error = RegInit(false.B)
  when(!done && !error) {
    when(loading || !execute) { error := !idleOk }
      .elsewhen(atEnd) { done := stopOk; error := !stopOk }
      .otherwise { error := !commitOk; order := order + 1.U }
    when(!loading) {
      pending := !pending
      active := active + 1.U
      when(active === 4095.U && !(execute && atEnd && stopOk)) { error := true.B }
    }
  }
  passed := done
  failed := error
}
