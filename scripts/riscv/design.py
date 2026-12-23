"""Build one named TinyChip, compare to Sail, then stage a FireSim smoke target."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import uuid
import time

from measure import SRC, START, digest, programs, require, trace_id
from firesim import CONFIG, check_bundle
from factory import SCHEDULES, compare, restrict, specs

ROOT = SRC.parents[1]
TOOLS = ROOT / ".dev/rv"
STUDY = "9c8abc519a6ab0811e672051f71d392a402d6f9b2cdbca45e6ff809fd096deea"
EMIT = """
object Build extends App {
  def emit(name: String, top: => RawModule): Unit = {
    Files.writeString(Paths.get(name + ".fir"), _root_.circt.stage.ChiselStage.emitCHIRRTL(top))
    val sv = _root_.circt.stage.ChiselStage.emitSystemVerilog(
      top, firtoolOpts = Array("-disable-all-randomization", "-strip-debug-info"))
    Files.writeString(Paths.get(name + ".sv"), sv)
  }
  emit("TinyChip", new TinyChip(staged = Image.staged, badExtension = false))
  emit("TinySmoke", new TinySmoke)
}
"""


def program(label, code):
    if label != "custom":
        require(not code, "Unexpected machine code")
        return programs()[label]
    require(re.fullmatch(r"[0-9a-fA-F]{8}(,[0-9a-fA-F]{8}){0,255}", code),
            "Use 1 to 256 comma-separated 32-bit hex words")
    words = [int(word, 16) for word in code.split(",")]
    for n, word in enumerate(words):
        op, f3, f7 = word & 127, (word >> 12) & 7, word >> 25
        require((op == 19 and f3 not in (1, 5)) or
                (op == 51 and (f7 == 0 or (f7 == 32 and f3 in (0, 5)))),
                f"Unsupported instruction at word {n}: {word:08x}")
    return words


def write(path, data):
    path = Path(path)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, indent=2) + "\n")
    temp.replace(path)


def stage(name):
    print(f"[TinyChip] {name}", flush=True)
    write("progress.json", {"stage": name})
    with open("stages.log", "a") as out:
        print(name, file=out)


def build(cmd, log):
    with open(log, "w") as out:
        print("+", *cmd, file=out, flush=True)
        timeout = {"metasim.log": 1200, "physical.log": 900}.get(log, 360)
        subprocess.run(cmd, stdout=out, stderr=subprocess.STDOUT, timeout=timeout, check=True)


def preflight():
    bins = [TOOLS / "env/bin", TOOLS / "sail-riscv-Mac-arm64/bin"]
    os.environ.update(PATH=os.pathsep.join([*map(str, bins), os.environ["PATH"]]),
                      COURSIER_CACHE=str(TOOLS / "coursier"),
                      CHISEL_FIRTOOL_CACHE=str(TOOLS / "firtool"),
                      COURSIER_REPOSITORIES="https://repo.maven.apache.org/maven2")
    require((TOOLS / "scala-cli.jar").is_file(), "Run bash scripts/riscv/setup.sh first")
    receipt = TOOLS / "report.json"
    require(receipt.is_file() and digest(receipt) == STUDY,
            "Missing or changed proof report. Replay bash scripts/riscv/check.sh")
    study = json.loads(receipt.read_text())
    for file in ("Tiny.scala", "sim.cpp", "measure.py", "transition.py", "Chip.lean",
                 "Unit.lean", "Audit.lean", "extract.py", "check.sh"):
        require(digest(SRC / file) == study["inputs"][file], f"Changed proof input: {file}")
    for tool in ("java", "make", "c++", "sail_riscv_sim", "verilator-cli"):
        require(shutil.which(tool), f"Missing {tool}")
    require(digest(shutil.which("sail_riscv_sim")) == study["inputs"]["sail_riscv_sim"],
            "Sail simulator differs from the proof study")
    version = subprocess.check_output(["verilator-cli", "--version"], text=True)
    require(version.startswith("Verilator 5.054 "), "Expected Verilator 5.054")
    shutil.copyfile(receipt, "proof.json")
    return study


def generate(cfg, expected):
    schedule = cfg["schedule"]
    elastic = schedule in ("inorder", "ooo")
    source = (SRC / "Tiny.scala").read_text()
    definitions, emit, _ = source.partition("object Emit extends App")
    require(emit and "class TinyChip(" in definitions, "Unknown TinyChip generator")
    # Both Chisel toolchains compile the same definitions. Only the package,
    # compiler directives and outer simulation harness differ.
    body = definitions[definitions.index("import chisel3._"):].replace(
        "import java.nio.file.{Files, Paths}\n", "")
    body = restrict(body, int(cfg["isa"], 16))
    constructor = "new TinyChip(staged = Image.staged, badExtension = false)"
    instance = constructor
    if elastic:
        body += (SRC / "Pipeline.scala").read_text()
        instance = f"new PipelineChip(ooo = {str(schedule == 'ooo').lower()})"
    if cfg["defect"]:
        body = body.replace("new IntegerUnit(false)", "new IntegerUnit(true)")
        instance = instance.replace("badExtension = false", "badExtension = true")
    def literals(i):
        return ",\n    ".join(f'BigInt("{r[i]:x}", 16)' for r in expected)
    image = f"""
object Image {{
  val elastic = {str(elastic).lower()}
  val staged = {str(schedule == 'fetch').lower()}
  val words = Seq(
    {literals(1)})
  val data = Seq(
    {literals(3)})
}}
"""
    shared = body + image + (SRC / "Smoke.scala").read_text().replace(constructor, instance)
    prefix = definitions[:definitions.index("import chisel3._")]
    Path("Design.scala").write_text(prefix + "import java.nio.file.{Files, Paths}\n" + shared + EMIT.replace(constructor, instance))
    return "package firesim.examples\n\n" + shared + (SRC / "Harness.scala").read_text()


def simulate(config, words, study):
    name = config["schedule"]
    full = config["flow"] != "rtl"
    stage("sail")
    from spike import design_oracle, verify
    expected = design_oracle(words)
    if full:
        stage("spike")
        verify(expected)
        for key in ("prove", "diplomacy"):
            stage(key)
            build([sys.executable, "-B", str(SRC / (key + ".py")), str(Path.cwd())], key + ".log.txt")
    stage("chisel")
    target = generate(config, expected)
    build(["java", "-jar", str(TOOLS / "scala-cli.jar"), "run", "--server=false", "Design.scala"],
          "chisel.log")
    require(Path("TinyChip.fir").stat().st_size and
            Path("TinyChip.sv").read_text().startswith("// Generated by CIRCT firtool-1.62.1-"),
            "Expected CHIRRTL and CIRCT output")
    frozen = name in ("fetch", "fused") and config["isa"] == "ffff" and not config["defect"]
    if frozen:
        require(digest("TinyChip.sv") == study["rtl"][name], "RTL differs from the proof study")
    stage("verilator")
    for top, driver, folder, flags in (("TinyChip", "dv.cpp", "obj_chip", ["--trace-vcd", "--assert"]),
                                       ("TinySmoke", "smoke.cpp", "obj_smoke", ["--assert"])):
        shutil.copyfile(SRC / driver, driver)
        build(["verilator-cli", "--cc", "--exe", "--build", "-j", "3", "--top-module", top,
               *flags, "-Mdir", folder, top + ".sv", driver], top + ".log")
        if top == "TinyChip":
            Path("program.hex").write_text("".join(f"{word:08x}\n" for word in words))
            with open("samples.txt", "w") as samples, open("dv.log", "w") as errors:
                execution = subprocess.run(["obj_chip/VTinyChip"], stdout=samples, stderr=errors, timeout=30)
            measured = compare("samples.txt", name, expected)
            execution.check_returncode()
            require(measured["trace"] == trace_id(expected) and not config["defect"],
                    "Trace mismatch or fault injection enabled")
            stage("smoke")
    build(["obj_smoke/VTinySmoke"], "smoke.log")
    ticks = int(Path("smoke.log").read_text().splitlines()[-1])
    require(ticks == 256 + measured["stop"], "Wrong stop cycle")
    return target, measured, ticks, frozen


def run(config, code):
    stage("inputs")
    words = program(config["program"], code)
    write("design.json", {**config, "harts": 1, "entry": hex(START), "ramBytes": 1024, "words": [f"{w:08x}" for w in words]})
    specs(config, words)
    study = preflight()
    target, measured, ticks, frozen = simulate(config, words, study)
    stage("package")
    packet = Path("staging")
    packet.mkdir()
    (packet / "TinyHarness.scala").write_text(target)
    shutil.copyfile(SRC / "firesim.py", packet / "firesim.py")
    checks = () if config["flow"] == "rtl" else ("lean.json", "Proof.lean", "spike.json", "diplomacy.json")
    for file in (*checks, "zero.json", "design.json", "Design.scala", "TinyChip.sv", "TinySmoke.sv", "program.elf",
                 "program.sail", f"program.{config['schedule']}.trace", "proof.json",
                 "dv.cpp", "smoke.cpp", "smoke.log", "TinyChip.fir", "ISA.adoc", "Architecture.adoc"):
        shutil.copyfile(file, packet / file)
    manifest = dict(schema="intent.riscv.design.v1", **config, top="TinyChip", harts=1,
                    entry=hex(START), ramBytes=1024, retired=len(words), cycles=measured["cycles"],
                    smokeTicks=ticks, sail=measured["trace"], tools=study["tools"],
                    firesim=CONFIG, frozenRtl=frozen,
                    files={p.name: digest(p) for p in sorted(packet.iterdir())})
    write(packet / "manifest.json", manifest)
    check_bundle(packet)
    packet.rename("firesim")
    print(f"TinyChip {config['name']} matched Sail: {len(words)} retired, {measured['cycles']} cycles")
    print(Path.cwd().relative_to(ROOT) / "firesim/manifest.json")
    if config["flow"] in ("physical", "all"):
        stage("physical")
        build([sys.executable, "-B", str(SRC / "physical.py"), str(Path.cwd())], "physical.log")
        build([sys.executable, "-B", str(SRC / "implementation.py"), str(Path.cwd())], "implementation.log")
    if config["flow"] in ("metasim", "all"):
        stage("metasim")
        build(["bash", str(SRC / "metasim.sh"), str(Path("firesim").resolve())], "metasim.log")
    stage("prepared")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--name", default="TinyDemo")
    p.add_argument("--schedule", choices=SCHEDULES, default="fetch")
    p.add_argument("--program", choices=(*programs(), "custom"), default="edges")
    p.add_argument("--words", default="")
    p.add_argument("--isa", default="ffff")
    p.add_argument("--defect", action="store_true")
    p.add_argument("--flow", choices=("rtl", "verify", "physical", "metasim", "all"), default="rtl")
    p.add_argument("--run", default=uuid.uuid4().hex)
    args = vars(p.parse_args())
    code = args.pop("words")
    if not re.fullmatch("[A-Za-z][A-Za-z0-9_]{0,31}", args["name"]):
        p.error("Design name must be a 1–32 character identifier starting with a letter")
    if not re.fullmatch("[a-f0-9]{32}", args["run"]):
        p.error("Invalid attempt ID")
    if not re.fullmatch("[a-f0-9]{4}", args["isa"]) or args["isa"] == "0000":
        p.error("Choose at least one instruction")
    out = ROOT / ".dev/designs" / args["run"]
    out.mkdir(parents=True, exist_ok=False)
    os.chdir(out)
    print(out.relative_to(ROOT), flush=True)
    started = time.monotonic()
    error = ""
    try:
        run(args, code)
    except Exception as exc:
        error = str(exc) or type(exc).__name__
        print(error, file=sys.stderr)
        write("error.json", {"error": str(exc)})
        return 1
    finally:
        files = [file.as_posix() for base in (Path("."), Path("firesim"), Path("physical"))
                 if base.is_dir() for file in sorted(base.iterdir()) if file.is_file()]
        write("result.json", dict(**args, code=code, error=error[:1200],
              stages=Path("stages.log").read_text().splitlines(), files=files,
              seconds=round(time.monotonic() - started, 1)))
        pointer = out.parent / (args["run"] + ".tmp")
        pointer.write_text(args["run"])
        pointer.replace(out.parent / "latest")
    return 0


if __name__ == "__main__":
    sys.exit(main())
