"""Generate a Hammer build graph from verified RTL. No backend job is submitted."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from firesim import check_bundle, sha
from measure import SRC, require

TARGETS = "formal-syn par formal-par timing-par power-par drc lvs"


def verified_inputs(run):
    bundle = run / "firesim"
    check_bundle(bundle)
    manifest = json.loads((bundle / "manifest.json").read_text())
    physical = json.loads((run / "physical/status.json").read_text())
    rtl = run / "TinyChip.sv"
    require(manifest["run"] == run.name and manifest["flow"] in ("physical", "all")
            and physical["status"] == "estimated" and physical["top"] == "TinyChip"
            and manifest["files"]["TinyChip.sv"] == physical["rtlSha256"] == sha(rtl),
            "Expected the verified RTL and its matching Hammer estimate")
    passed = {stage["name"] for stage in physical["stages"] if stage["status"] == "passed"}
    require({"hammer", "synthesis", "gates"} <= passed, "Missing gate replay")
    work = physical["directory"]
    require(re.fullmatch("physical/attempt-[a-zA-Z0-9_-]+", work), "Unexpected synthesis directory")
    require(sha(run / work / "TinyChip.mapped.v") == physical["netlistSha256"], "Changed netlist")
    for name in ("samples.txt", "program.hex", "dv.cpp", "mapped.txt", "cells.v", "waves.vcd"):
        require(sha(run / work / name) == physical["gateHashes"][name], f"Changed gate input or output {name}")
    require(sha(run / "samples.txt") == physical["gateHashes"]["samples.txt"], "Changed RTL trace")
    return rtl, manifest["files"]["TinyChip.sv"]


def plan(run, project=None, environment=None, output=None):
    rtl, digest = verified_inputs(run)
    # Hammer emits absolute paths directly into make recipes. Keep licensed
    # configuration, logs and build products outside the review workspace.
    if project:
        require(output and not output.is_relative_to(SRC.parents[1]), "Choose a private external output directory")
        hammer = shutil.which("hammer-vlsi")
        require(hammer, "Select the site's Hammer environment")
        tool = Path(hammer)
        output.mkdir(mode=0o700, exist_ok=False)
    else:
        require(not output and not environment, "A site project is required with external settings")
        tool = SRC.parents[1] / ".dev/rv/physical/env/bin/hammer-vlsi"
        output = Path(tempfile.mkdtemp(prefix="plan-", dir=run / "physical"))
    tool = tool.resolve()
    for path in (project, environment, tool, output):
        if path:
            require(re.fullmatch(r"[a-zA-Z0-9_./+-]+", str(path)), "Use make-safe paths for the Hammer graph")
    shutil.copyfile(rtl, output / rtl.name)
    require(sha(output / rtl.name) == digest, "RTL changed during handoff")
    inputs = {"vlsi.core.build_system": "make", "synthesis.inputs.top_module": "TinyChip",
              "synthesis.inputs.input_files": [str(output / rtl.name)]}
    if not project:
        inputs["vlsi.core.technology"] = "hammer.technology.nop"
    layer = output / "rtl.json"
    layer.write_text(json.dumps(inputs, indent=2) + "\n")
    env = dict(os.environ, PATH=str(tool.parent) + os.pathsep + os.environ["PATH"])
    for key in ("HAMMER_ENVIRONMENT_CONFIGS", "HAMMER_DRIVER_OBJ_DIR", "MAKEFLAGS", "MAKEFILES",
                "HAMMER_EXEC", "HAMMER_EXTRA_ARGS"):
        env.pop(key, None)
    cmd = [tool]
    if environment:
        cmd.extend(["-e", environment])
    if project:
        cmd.extend(["-p", project])
    cmd.extend(["-p", layer, "--obj_dir", output, "build"])
    with (output / "graph.log").open("w") as log:
        subprocess.run(cmd, cwd=output, env=env, check=True, timeout=90, stdout=log, stderr=log)
    # Hammer 1.2's generated rules depend on the pre-layout formal/timing
    # input while consuming the post-layout input. Add the missing prerequisites.
    graph = output / "flow.mk"
    graph.write_text(f""".PHONY: implementation
implementation: {TARGETS}
override HAMMER_FORMAL_PAR_DEPENDENCIES += {output}/formal-par-input.json
override HAMMER_TIMING_PAR_DEPENDENCIES += {output}/timing-par-input.json
include hammer.d
""")
    dry = subprocess.check_output(["make", "-nf", "flow.mk", "implementation"], cwd=output,
                                  env=env, text=True, timeout=30)
    (output / "commands.log").write_text(dry)
    actions = [line.split()[-1] for line in dry.splitlines() if line.startswith(str(tool) + " ")]
    for before, after in (("syn", "syn-to-par"), ("syn-to-par", "par"), ("syn-to-formal", "formal"),
                          ("par-to-formal", "formal"), ("par-to-timing", "timing"), ("par-to-sim", "sim"),
                          ("sim-to-power", "power"), ("par-to-power", "power"),
                          ("par-to-drc", "drc"), ("par-to-lvs", "lvs")):
        require(before in actions and after in actions[actions.index(before) + 1:],
                f"Missing or unordered Hammer actions {before} to {after}")
    receipt = dict(run=run.name, rtlSha256=digest, mode="site" if project else "local dry run",
                   signoff=False, executed=False, actions=actions,
                   files={p.name: sha(p) for p in (layer, graph, output / "hammer.d", output / "commands.log")})
    if project:
        receipt["projectSha256"] = sha(project)
        if environment:
            receipt["environmentSha256"] = sha(environment)
    else:
        receipt["directory"] = "physical/" + output.name
        os.link(output / "commands.log", run / "physical" / (output.name + "-commands.log"))
    (output / "plan.json").write_text(json.dumps(receipt, indent=2) + "\n")
    if not project:
        os.link(output / "plan.json", run / "physical" / (output.name + ".json"))
    print("Hammer plan verified. No physical jobs executed.", output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--project", type=Path, help="Trusted site Hammer project, including technology and constraints")
    parser.add_argument("--environment", type=Path, help="Private Hammer environment config")
    parser.add_argument("--output", type=Path, help="New private directory on the approved implementation host")
    args = parser.parse_args()
    plan(*(p.resolve() if p else None for p in vars(args).values()))
