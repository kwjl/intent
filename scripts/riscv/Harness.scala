// FireSim 1.22.0, standalone examples project. No external memory or guest OS.
import org.chipsalliance.cde.config.Parameters
import firesim.lib.bridges.{PeekPokeBridge, RationalClockBridge, ResetPulseBridge, ResetPulseBridgeParameters}
import midas.targetutils.GlobalResetCondition
import midas.widgets.{TerminationBridge, TerminationBridgeParams, TerminationCondition}

class TinyHarness(implicit val p: Parameters) extends RawModule {
  val clock = RationalClockBridge().io.clocks.head
  val step = PeekPokeBridge(clock, WireInit(false.B))
  val pulse = Module(new ResetPulseBridge(ResetPulseBridgeParameters()))
  pulse.io.clock := clock
  val reset = pulse.io.reset
  GlobalResetCondition(reset)
  withClockAndReset(clock, reset) {
    val smoke = Module(new TinySmoke)
    TerminationBridge(Seq(smoke.failed, smoke.passed), TerminationBridgeParams(Seq(
      TerminationCondition.error("TinyChip mismatch"),
      TerminationCondition.pass("TinyChip PASS")
    )))
  }
}
