"""Run a local Hammer/Yosys cell estimate on RUN_DIR/TinyChip.sv. Never claim signoff."""
import argparse
import hashlib
from importlib.metadata import version
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import traceback

TOOLS = Path(__file__).resolve().parents[2] / ".dev/rv/physical"
BIN = TOOLS / "env/bin"
LIB = TOOLS / "nangate45/lib/NangateOpenCellLibrary_typical.lib"
LIB_SHA = "8d540a4d4cf6d09d27c87ad067857a9c0c2eeb023ab7a56e058cd3113db4e9b1"
PERIOD_NS = 10
VERILATOR = TOOLS.parent / "env/bin/verilator-cli"
BLOCKED = {
    "pdk": "Only the public Nangate45 typical Liberty view is provisioned. No signoff PDK.",
    "par": "Site layout requires approved physical views. OpenROAD rehearsal is separate.",
    "sta": "Multicorner timing is unavailable at mapping. ABC delay is an estimate.",
    "drc": "No routed layout or qualified design rule deck.",
    "lvs": "No extracted layout netlist or LVS deck.",
    "power": "No routed parasitics, activity window or power integrity analysis.",
    "equivalence": "RTL to mapped netlist equivalence has not been checked.",
}


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class MissingTools(Exception):
    pass


def configuration(rtl):
    # The full Hammer 1.2 Nangate45 plugin has incompatible metal grid metadata.
    # Register only the NLDM view we actually have. All delays are exploratory.
    library = dict(nldm_liberty_file=str(LIB), supplies=dict(VDD="1.1 V", GND="0 V"),
                   corner=dict(nmos="typical", pmos="typical", temperature="25 C"))
    return {
        "vlsi.core.technology": "hammer.technology.nop",
        "vlsi.technology.extra_libraries": [{"library": library}],
        "vlsi.inputs.supplies.VDD": "1.1 V",
        "vlsi.inputs.mmmc_corners": [dict(name="TT", type="extra", voltage="1.1 V", temp="25 C")],
        "vlsi.inputs.clocks": [dict(name="clock", path="[get_ports clock]",
                                   period=f"{PERIOD_NS} ns", uncertainty="0.1 ns")],
        "vlsi.inputs.default_output_load": "5 fF",
        "vlsi.inputs.custom_sdc_constraints": [
            "set_input_delay -clock clock -min 0 [all_inputs -no_clock]",
            "set_input_delay -clock clock -max 1 [all_inputs -no_clock]",
            "set_output_delay -clock clock -min 0 [all_outputs]",
            "set_output_delay -clock clock -max 1 [all_outputs]",
        ],
        "vlsi.core.synthesis_tool": "hammer.synthesis.yosys",
        "synthesis.yosys.yosys_bin": str(BIN / "yowasp-yosys"),
        "synthesis.yosys.version": "0.72",
        "synthesis.inputs.input_files": [str(rtl)],
        "synthesis.inputs.top_module": "TinyChip",
    }


def check_elaboration(path):
    modules = json.loads(path.read_text())["modules"]
    if set(modules) != {"TinyChip"}:
        raise ValueError("Expected a flattened TinyChip with no black boxes")
    top = modules["TinyChip"]
    clock = top["ports"].get("clock", {})
    if clock.get("direction") != "input" or len(clock["bits"]) != 1:
        raise ValueError("TinyChip requires a scalar clock input")
    memories = []
    for cell in top["cells"].values():
        kind, pins, params = cell["type"], cell["connections"], cell["parameters"]
        if kind == "$mem_v2":
            memories.append((int(params["SIZE"], 2), int(params["WIDTH"], 2)))
            if (int(params["RD_CLK_ENABLE"], 2) or pins["WR_CLK"] != clock["bits"]
                    or int(params["WR_CLK_ENABLE"], 2) != 1 or int(params["WR_CLK_POLARITY"], 2) != 1):
                raise ValueError("Expected asynchronous read and rising-edge write on clock")
        elif "CLK" in pins and (pins["CLK"] != clock["bits"] or int(params["CLK_POLARITY"], 2) != 1):
            raise ValueError("Unexpected derived clock or falling-edge register")
        elif "ARST" in pins or "latch" in kind:
            raise ValueError("Expected synchronous reset and edge-triggered registers")
    if (256, 32) not in memories:
        raise ValueError("Missing TinyChip 1 KiB instruction memory")
    return sum(depth * width for depth, width in memories)


def synthesize(work, result, stages):
    from hammer.synthesis.yosys import YosysSynth
    from hammer.vlsi import HammerDriver, HammerDriverOptions

    class LocalYosys(YosysSynth):
        # YoWASP has no Tcl interpreter. Keep Hammer's driver, technology,
        # constraints and output contract, using native Yosys scripts instead.
        @property
        def steps(self):
            return self.make_steps_from_methods([self.elaborate])

        def execute(self, name, script):
            (work / f"{name}.ys").write_text(script)
            env = dict(os.environ, YOWASP_CACHE_DIR=str(TOOLS / "cache"),
                       YOWASP_MOUNT=f"/work={work}:/lib={LIB.parent}")
            with (work / f"{name}.log").open("w") as log:
                command = [self.get_setting("synthesis.yosys.yosys_bin"), "-s", f"/work/{name}.ys"]
                try:
                    subprocess.run(command, cwd=work, env=env, stdout=log, stderr=subprocess.STDOUT,
                                   check=True, timeout=300 if name == "synthesis" else 45)
                except subprocess.CalledProcessError as exc:
                    text = (work / f"{name}.log").read_text(errors="replace")
                    reason = next((line for line in reversed(text.splitlines()) if "ERROR:" in line),
                                  f"Yosys {name} failed with exit code {exc.returncode}")
                    raise ValueError(reason[:400]) from exc

        def elaborate(self) -> bool:
            self.execute("elaborate", f"""read_verilog -sv -noautowire /work/TinyChip.sv
prep -top {self.top_module} -flatten
check -assert
write_json /work/elaborated.json
write_rtlil /work/elaborated.il
""")
            result["memoryBits"] = check_elaboration(work / "elaborated.json")
            return True

        def run_yosys(self) -> bool:
            # Called by the Hammer Yosys plugin after elaboration. Remove only
            # non-hardware scope metadata before requiring a complete mapping.
            period = int(self.get_clock_ports()[0].period.value_in_units("ps"))
            lib = f"/lib/{LIB.name}"
            (work / "abc.constr").write_text("set_driving_cell BUF_X1\nset_load 5\n")
            self.execute("synthesis", f"""read_rtlil /work/elaborated.il
synth -top {self.top_module} -flatten -noabc
read_liberty -lib {lib}
dfflibmap -liberty {lib}
abc -D {period} -liberty {lib} -constr /work/abc.constr
hilomap -singleton -hicell LOGIC1_X1 Z -locell LOGIC0_X1 Z
clean
delete t:$scopeinfo
check -mapped -assert
tee -o /work/stats.json stat -json -top {self.top_module} -liberty {lib}
write_verilog -noattr -noexpr -nohex -nodec /work/TinyChip.mapped.v
""")
            return True

        def fill_outputs(self) -> bool:
            self.output_files = [self.mapped_v_path]
            self.output_sdc = self.mapped_sdc_path
            return Path(self.mapped_v_path).stat().st_size > 0

    project = configuration(work / "TinyChip.sv")
    (work / "project.json").write_text(json.dumps(project, indent=2))
    driver = HammerDriver(HammerDriverOptions([], [str(work / "project.json")],
                                              str(work / "hammer.log"), str(work)))
    tool = LocalYosys()
    tool.package = project["vlsi.core.synthesis_tool"]
    if not driver.set_up_synthesis_tool(tool, "yosys", str(work)):
        raise ValueError("Hammer could not configure synthesis")
    corner, = tool.get_mmmc_corners()
    if tool.get_timing_libs(corner) != str(LIB) or tool.input_files != project["synthesis.inputs.input_files"]:
        raise ValueError("Unexpected resolved library or input file")
    (work / "resolved.json").write_text(driver.database.get_database_json())
    # A single clock needs no asynchronous groups or path exceptions.
    clocks = [line for line in tool.sdc_clock_constraints.splitlines() if not line.startswith("set_clock_groups")]
    Path(tool.mapped_sdc_path).write_text("\n".join(clocks) + tool.sdc_pin_constraints + "\n")
    stages["hammer"].update(status="passed", reason="Hammer resolved the clock constraints and Nangate45 TT library.",
                            report="resolved.json")
    success, outputs = driver.run_synthesis()
    if not success:
        raise ValueError("Hammer synthesis failed")
    (work / "outputs.json").write_text(json.dumps(outputs, indent=2))
    stats = json.loads((work / "stats.json").read_text())
    top = stats["modules"]["\\TinyChip"]
    flops = top["num_cells_by_type"].get("DFF_X1", 0)
    if (top["num_memories"] or top["num_submodules"] or top["num_processes"] or
            not flops or top["area"] <= 0 or not stats["creator"].startswith("Yosys 0.72 ")):
        raise ValueError("Incomplete Nangate45 mapping or unexpected Yosys version")
    result.update(cells=top["num_cells"], flipFlops=flops, cellArea=top["area"],
                  areaUnit="Nangate45 Liberty units", netlistSha256=sha(Path(tool.mapped_v_path)))
    stages["synthesis"].update(status="passed", report="stats.json",
                               reason=f"{top['num_cells']} mapped cells, {flops} flip-flops. RAM uses logic and registers.")


def compare_samples(work):
    expected = (work / "samples.txt").read_text().splitlines()
    actual = (work / "mapped.txt").read_text().splitlines()
    if not expected or not expected[-1].endswith(" 0 1") or len(expected) != len(actual):
        raise ValueError("Incomplete RTL or gate trace")
    for cycle, (rtl, gate) in enumerate(zip(expected, actual), 1):
        # Idle data is unspecified. Retirement and fault must agree even on a stall.
        if rtl != gate and not (rtl.endswith(" 0 0") and gate.endswith(" 0 0")):
            raise ValueError(f"Mapped gate mismatch at cycle {cycle}. RTL {rtl}, gates {gate}")
    return len(actual)


def simulate_mapped(folder, work, result, stages, *, lint_config=None):
    """Replay the RTL testbench with zero-delay cell models from the same Liberty view."""
    netlist = work / "TinyChip.mapped.v"
    models = work / "cells.v"
    for name in ("program.hex", "dv.cpp", "samples.txt"):
        shutil.copyfile(folder / name, work / name)
    env = dict(os.environ, YOWASP_CACHE_DIR=str(TOOLS / "cache"),
               YOWASP_MOUNT=f"/work={work}:/lib={LIB.parent}")
    script = f"read_liberty -ignore_miss_func -ignore_miss_dir /lib/{LIB.name}\n"
    (work / "cells.ys").write_text(script + "write_verilog -noattr /work/cells.v\n")
    with (work / "gates.log").open("w") as log:
        subprocess.run([BIN / "yowasp-yosys", "-s", "/work/cells.ys"], env=env, cwd=work,
                       stdout=log, stderr=subprocess.STDOUT, check=True, timeout=45)
        subprocess.run([VERILATOR, "--cc", "--exe", "--build", "-j", "4", "--top-module", "TinyChip",
                        "--trace-vcd", "--trace-depth", "1", "--assert", "-Mdir", "obj_mapped",
                        *([lint_config.name] if lint_config else []), netlist.name, models.name, "dv.cpp"], cwd=work,
                       stdout=log, stderr=subprocess.STDOUT, check=True, timeout=360)
        with (work / "mapped.txt").open("w") as samples:
            subprocess.run(["obj_mapped/VTinyChip"], cwd=work, stdout=samples, stderr=log,
                           check=True, timeout=30)
    cycles = compare_samples(work)
    if (sha(netlist) != result["netlistSha256"] or sha(LIB) != LIB_SHA or
            any(sha(work / name) != sha(folder / name) for name in ("program.hex", "dv.cpp", "samples.txt"))):
        raise ValueError("Inputs changed during gate simulation")
    result["gateHashes"] = {name: sha(work / name) for name in
                            ("program.hex", "dv.cpp", "cells.v", "samples.txt", "mapped.txt", "waves.vcd")}
    stages["gates"].update(status="passed", report="mapped.txt",
                          reason=f"Zero-delay Verilator matched RTL through the stop fault in {cycles} cycles.")


def run(folder):
    output = folder / "physical"
    if output.is_symlink():
        raise ValueError("Refusing a symlinked physical output directory")
    output.mkdir(exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="attempt-", dir=output))
    stages = {name: dict(name=name, status="blocked", reason=reason) for name, reason in
              {"hammer": "Awaiting inputs.", "synthesis": "Requires Hammer configuration.",
               "gates": "Requires mapped cells and an RTL trace.", **BLOCKED}.items()}
    result = dict(schema="intent.riscv.physical.v1", status="blocked", signoff=False, rtlSha256=None,
                  top="TinyChip", clock="clock", periodNs=PERIOD_NS, corner="Nangate45 TT 1.1 V 25 C",
                  stages=list(stages.values()), directory=f"physical/{work.name}")

    def publish():
        temp = work / "status.tmp"
        temp.write_text(json.dumps(result, indent=2) + "\n")
        temp.replace(output / "status.json")

    publish()
    try:
        rtl = folder / "TinyChip.sv"
        (work / rtl.name).write_bytes(rtl.read_bytes())
        result["rtlSha256"] = sha(work / rtl.name)
        if not (BIN / "yowasp-yosys").is_file() or not LIB.is_file():
            raise MissingTools("Missing tools or library. Run bash scripts/riscv/setup-physical.sh.")
        if sha(LIB) != LIB_SHA:
            raise MissingTools("Nangate45 library checksum mismatch. Restore the pinned Liberty view.")
        result["libertySha256"] = LIB_SHA
        result["tools"] = {pkg: version(pkg) for pkg in ("hammer-vlsi", "yowasp-yosys", "yowasp-runtime", "wasmtime")}
        synthesize(work, result, stages)
        simulate_mapped(folder, work, result, stages)
        if sha(rtl) != result["rtlSha256"]:
            raise ValueError("TinyChip.sv changed during synthesis")
        result["status"] = "estimated"
    except Exception as error:
        name = "gates" if stages["synthesis"]["status"] == "passed" else (
            "synthesis" if stages["hammer"]["status"] == "passed" else "hammer")
        result["status"] = "blocked" if isinstance(error, (MissingTools, ImportError)) else "failed"
        (work / "error.log").write_text(traceback.format_exc())
        log = next((log for log in ("gates.log", "synthesis.log", "elaborate.log") if (work / log).exists()), "error.log")
        stages[name].update(status=result["status"], reason=str(error), report=log)
        print(error, file=sys.stderr)
    # The workbench lists only immediate children of physical/. Expose the
    # selected reports there without overwriting evidence from earlier attempts.
    for stage in stages.values():
        if "report" in stage:
            path = work / stage["report"]
            link = output / f"{work.name}-{path.name}"
            os.link(path, link)
            stage["report"] = link.relative_to(folder).as_posix()
    publish()
    print(output / "status.json", result["status"], flush=True)
    return 0 if result["status"] == "estimated" else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir", type=Path)
    args = parser.parse_args()
    if not args.run_dir.is_dir():
        parser.error("Expected an existing run directory")
    if (BIN / "python").is_file() and Path(sys.prefix) != BIN.parent:
        os.execv(BIN / "python", [str(BIN / "python"), "-I", "-B", __file__, str(args.run_dir)])
    sys.exit(run(args.run_dir.resolve()))
