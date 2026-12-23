import freechips.rocketchip.diplomacy.{AddressSet, IdRange, RegionType, TransferSizes}
import freechips.rocketchip.tilelink._
import org.chipsalliance.cde.config.Parameters
import org.chipsalliance.diplomacy.lazymodule.{LazyModule, SimpleLazyModule}
import ujson.{Arr, Obj}

// Parameter graph only. TinyChip uses a direct Mem read and a separate reset-time
// loader. Do not instantiate .module, drive bundles, or substitute this for its RTL.
object Topology {
  private val entry = BigInt("80000000", 16)
  private val capacity = 1024
  private val word = 4
  private def hex(n: BigInt): String = "0x" + n.toString(16)

  private class FetchLink(requestBytes: Int, beatBytes: Int)(implicit p: Parameters)
      extends SimpleLazyModule {
    private val hart = TLMasterParameters.v2(
      name = "hart0.fetch", sourceId = IdRange(0, 1), executesOnly = true, requestFifo = true,
      visibility = Seq(AddressSet(entry, capacity - 1)),
      emits = TLMasterToSlaveTransferSizes(get = TransferSizes(requestBytes)))
    private val memory = TLSlaveParameters.v2(
      name = Some("instructionRam"), address = Seq(AddressSet(entry, capacity - 1)),
      executable = true, regionType = RegionType.IDEMPOTENT, fifoId = Some(0),
      supports = TLMasterToSlaveTransferSizes(get = TransferSizes(word)),
      emits = TLSlaveToMasterTransferSizes())

    val fetch = TLClientNode(Seq(TLMasterPortParameters.v2(Seq(hart), TLChannelBeatBytes(word))))
    val ram = TLManagerNode(Seq(TLSlavePortParameters.v1(Seq(memory), beatBytes)))
    ram := fetch
  }

  private def resolve(requestBytes: Int = word, beatBytes: Int = word): TLEdgeOut = {
    implicit val p: Parameters = Parameters.empty
    val graph = LazyModule(new FetchLink(requestBytes, beatBytes))
    val Seq(out) = graph.fetch.edges.out
    val Seq(in) = graph.ram.edges.in
    require(out.master == in.master && out.slave == in.slave && out.bundle == in.bundle,
      "Client and manager disagree about the resolved edge")
    out
  }

  def main(args: Array[String]): Unit = {
    val edge = resolve()
    val Seq(client) = edge.master.masters
    val Seq(manager) = edge.slave.slaves
    val Seq(visibility) = client.visibility
    val Seq(region) = manager.address
    val transfers = edge.diplomaticClaimsMasterToSlave
    val bundle = edge.bundle
    val checks = Arr()
    def check(name: String, expected: Boolean, observed: Boolean): Unit = {
      require(observed == expected, s"$name expected $expected, got $observed")
      checks.value += Obj("name" -> name, "expected" -> expected, "observed" -> observed)
    }

    // Scalar address probes retain all PC bits, even when the bundle is narrower.
    def mapped(pc: BigInt): Boolean =
      visibility.contains(pc) && edge.slave.find(pc).contains(manager)
    def fetch(pc: BigInt, bytes: Int = word, source: Int = 0): Boolean =
      edge.master.find(source).contains(client) && manager.executable &&
        transfers.get.contains(bytes) && pc % bytes == 0 &&
        (0 until bytes).forall(i => mapped(pc + i))

    check("single beat Get only", true,
      transfers == TLMasterToSlaveTransferSizes(get = TransferSizes(word)) &&
      edge.master.channelBytes == edge.slave.channelBytes && edge.slave.beatBytes == word &&
      client.executesOnly && !manager.mayDenyGet && bundle.dataBits == 32 &&
      bundle.addressBits == 32 && !bundle.hasBCE)
    check("single ordered source", true,
      client.sourceId == IdRange(0, 1) && client.requestFifo && manager.fifoId.isDefined &&
      edge.slave.endSinkId == 0)
    check("exact visible RAM", true, visibility == region && region.contiguous &&
      region.base == entry && region.mask == capacity - 1 && manager.regionType == RegionType.IDEMPOTENT)
    check("first byte", true, mapped(entry))
    check("last byte", true, mapped(entry + capacity - 1))
    check("byte below RAM", false, mapped(entry - 1))
    check("byte above RAM", false, mapped(entry + capacity))
    check("first fetch", true, fetch(entry))
    check("last fetch", true, fetch(entry + capacity - word))
    check("misaligned fetch", false, fetch(entry + 2))
    check("all word starts and unaligned offsets", true,
      (0 until capacity).forall(i => fetch(entry + i) == (i % word == 0)))
    check("fetch below RAM", false, fetch(entry - word))
    check("fetch past RAM", false, fetch(entry + capacity))
    check("high PC alias", false, fetch(entry + (BigInt(1) << bundle.addressBits)))
    check("byte Get", false, fetch(entry, 1))
    check("halfword Get", false, fetch(entry, 2))
    check("doubleword Get", false, fetch(entry, 8))
    check("unallocated source", false, fetch(entry, source = 1))
    check("write", false, transfers.putFull.contains(word) || transfers.putPartial.contains(word))

    // A disjoint set of claims yields an empty intersection. An oversized bus
    // instead fails Rocket Chip's require in TLEdgeParameters during resolution.
    check("8-byte client has a common Get size", false,
      !resolve(requestBytes = 8).diplomaticClaimsMasterToSlave.get.none)
    val badWidthRejected = try {
      resolve(beatBytes = 8)
      false
    } catch {
      case e: IllegalArgumentException if e.getMessage.contains("Link's max transfer") => true
    }
    check("oversized beat rejected by Rocket Chip", true, badWidthRejected)

    val link = Obj(
      "protocol" -> "TileLink", "client" -> client.name, "manager" -> manager.name,
      "visibility" -> Obj("base" -> hex(visibility.base), "mask" -> hex(visibility.mask)),
      "base" -> hex(region.base), "mask" -> hex(region.mask), "last" -> hex(region.max),
      "alignmentBytes" -> region.alignment.toInt, "regionType" -> manager.regionType.toString,
      "executable" -> manager.executable, "coherent" -> bundle.hasBCE,
      "sourceIds" -> Obj("start" -> client.sourceId.start, "endExclusive" -> client.sourceId.end),
      "endSinkId" -> edge.slave.endSinkId, "requestFifo" -> client.requestFifo,
      "fifoId" -> manager.fifoId.get, "beatBytes" -> edge.slave.beatBytes,
      "addressBits" -> bundle.addressBits, "dataBits" -> bundle.dataBits,
      "getBytes" -> transfers.get.max, "operations" -> Arr("Get"), "adapters" -> Arr(),
      "minLatency" -> edge.slave.minLatency, "mayDenyGet" -> manager.mayDenyGet)
    println(ujson.write(Obj("harts" -> edge.master.masters.size, "entry" -> hex(entry),
      "ramBytes" -> (region.mask + 1).toInt, "edge" -> link, "checks" -> checks)))
  }
}
