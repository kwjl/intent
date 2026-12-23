"""Rehearse physical implementation of a verified TinyChip block on open Nangate45."""
import argparse
from collections import Counter
from contextlib import contextmanager
import fcntl
import json
import math
import os
import platform
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import time
import uuid
import xml.etree.ElementTree as ET

import streamout
from firesim import sha
from implementation import verified_inputs
from measure import SRC, require
from physical import LIB_SHA, PERIOD_NS, TOOLS, compare_samples, simulate_mapped

IMAGE = "openroad/orfs@sha256:cc53632c3176fcff740066ca2a1f1af0039baf16bfb5a71b9d0d17411633b0e4"
SDC = "93f2bf1924e8e7e467fe202bc3d31bf3f7f19873b7a8f35f92247f81eba646ec"
CORNER = "Nangate45 TT 1.1 V 25 C"
STAGES = "floorplan placement clock global routing extraction timing complete".split()
NETLIST = "TinyChip.mapped.v"
CONSTRAINTS = "TinyChip.mapped.sdc"
RECIPE = SRC / "OpenROAD.Dockerfile"
PIN = TOOLS / "openroad.json"
ROUTED = ("route.log", "routed.def", "routed.v", "routed.spef", "setup.rpt", "hold.rpt",
          "electrical.rpt", "constraints.rpt")
OUTPUTS = (*ROUTED, "TinyChip.gds", "streamout.json")


def setup():
    subprocess.run([sys.executable, "-B", SRC / "streamout.py", "--setup"], check=True)
    if platform.machine().lower() in ("arm64", "aarch64"):
        with RECIPE.open("rb") as recipe:
            image = subprocess.check_output(["docker", "build", "-q", "--platform", "linux/arm64", "-"],
                                            stdin=recipe, text=True).strip()
        require(re.fullmatch("sha256:[a-f0-9]{64}", image), "Expected a Docker image ID")
        PIN.write_text(json.dumps(dict(image=image, recipe=sha(RECIPE))) + "\n")
    else:
        subprocess.run(["docker", "pull", "--platform", "linux/amd64", IMAGE], check=True)


def backend():
    if platform.machine().lower() not in ("arm64", "aarch64"):
        return "linux/amd64", IMAGE
    require(PIN.is_file(), "Run python3 -B scripts/riscv/route.py --setup first")
    pin = json.loads(PIN.read_text())
    require(pin["recipe"] == sha(RECIPE) and re.fullmatch("sha256:[a-f0-9]{64}", pin["image"]),
            "Run route.py --setup to rebuild the ARM image")
    return "linux/arm64", pin["image"]


def inputs(run):
    _, rtl = verified_inputs(run)
    ph = json.loads((run / "physical/status.json").read_text())
    work = run / ph["directory"]
    require(ph["corner"] == CORNER and ph["periodNs"] == PERIOD_NS and ph["clock"] == "clock"
            and ph["libertySha256"] == LIB_SHA and sha(work / CONSTRAINTS) == SDC,
            "Expected the Hammer Nangate45 library and 10 ns constraints")
    manifest = json.loads((run / "firesim/manifest.json").read_text())
    require(sha(run / "design.json") == manifest["files"]["design.json"]
            and sha(run / "dv.cpp") == manifest["files"]["dv.cpp"] == sha(SRC / "dv.cpp")
            and sha(run / "program.hex") == ph["gateHashes"]["program.hex"],
            "Program, design or testbench differs from verified inputs")
    return work, dict(run=run.name, schedule=manifest["schedule"], rtlSha256=rtl,
                      netlistSha256=ph["netlistSha256"], sdcSha256=SDC, libertySha256=LIB_SHA,
                      manifestSha256=sha(run / "firesim/manifest.json"),
                      hammerSha256=sha(run / "physical/status.json"))


def save(work, result):
    pending = work / "status.tmp"
    pending.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    pending.replace(work / "status.json")


@contextmanager
def router_slot():
    # All local variants share Docker's memory budget. Leave the lock file in
    # place so every waiter, including a new process after cancellation, uses
    # the same inode. Closing the descriptor releases the lock.
    with (TOOLS / "openroad.lock").open("a") as slot:
        try:
            fcntl.flock(slot, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Waiting for the active OpenROAD layout in this checkout", flush=True)
            fcntl.flock(slot, fcntl.LOCK_EX)
        yield


def invoke(work, command, result):
    print("OpenROAD", work, flush=True)
    result["command"] = command
    with (work / "route.log").open("w", buffering=1) as log:
        with subprocess.Popen(command, cwd=work, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, errors="replace") as process:
            try:
                for line in process.stdout:
                    log.write(line)
                    if line.startswith("TinyChip stage "):
                        stage = line.split()[-1]
                        require(stage == STAGES[len(result["stages"])], "Unexpected route stage")
                        result["stages"].append(stage)
                        save(work, result)
                        print(line, end="", flush=True)
                    elif line.startswith(("[ERROR", "Error:", "docker:", "TinyChip violations",
                                          "[INFO DRT-0195]", "[INFO DRT-0199]", "[INFO GRT-0102]")):
                        print(line.strip(), flush=True)
                code = process.wait()
                result["dockerExitCode"] = code
                if code == 137:
                    raise ValueError("OpenROAD was killed (Docker exit 137). Check Docker memory "
                                     "and the OOM event log before starting a new layout.")
                require(code == 0, f"OpenROAD failed (Docker exit {code}). Inspect route.log")
            except BaseException:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        process.kill()
                raise


def load_changes(report, verilog):
    """Select only the failing drivers from the extracted OpenSTA report."""
    sizes = {"CLKBUF_X1": "CLKBUF_X2", "CLKBUF_X2": "CLKBUF_X3",
             "BUF_X1": "BUF_X2", "BUF_X2": "BUF_X4", "BUF_X4": "BUF_X8",
             "BUF_X8": "BUF_X16", "BUF_X16": "BUF_X32"}
    pins = {line.split()[0] for line in report.splitlines() if line.rstrip().endswith("(VIOLATED)")}
    require(pins, "No extracted load violations to repair")
    masters = dict((name, master) for master, name in re.findall(
        r"^[ \t]*(\w+)\s+([A-Za-z0-9_]+)\s*\(", verilog, re.M))
    changes = []
    for pin in sorted(pins):
        name, _, port = pin.partition("/")
        master = masters.get(name)
        if port == "Z" and master in sizes:
            change = sizes[master]
        elif port == "ZN" and master == "NAND2_X1":
            change = "NAND2_X2"
        elif port == "Q" and master in ("DFF_X1", "DFF_X2"):
            change = "+BUF_X4"
        else:
            raise ValueError(f"Inspect unsupported driver {pin} in electrical.rpt")
        changes.append(f"{pin} {master} {change}")
    return changes


def feedback(run, attempt):
    """Rebuild the cumulative edits from the measured loads, oldest first."""
    history = []
    seen = set()
    while True:
        require(re.fullmatch("[a-f0-9]{32}", attempt), "Invalid feedback attempt")
        require(attempt not in seen, "Cyclic layout feedback")
        seen.add(attempt)
        parent = run / "layout" / attempt
        require(not parent.is_symlink(), "Unexpected feedback path")
        status = parent / "status.json"
        digest = sha(status)
        source = json.loads(status.read_text())
        require(source["status"] == "violations" and source["repairLoads"] is True
                and source["electricalClean"] is False,
                "Expected a load repair with extracted electrical violations")
        _audit_files(run, attempt, source)
        edits = load_changes((parent / "electrical.rpt").read_text(), (parent / "routed.v").read_text())
        require(sha(status) == digest, "Layout changed while reading feedback")
        history.append((attempt, digest, source.get("feedback"), edits))
        if "feedback" not in source:
            break
        attempt = source["feedback"]["attempt"]

    # Each fresh route starts at the original mapped netlist. Never discard a
    # previous fix, or replay an edit solely because it appeared in a receipt.
    plan = None
    changes = []
    for attempt, digest, previous, edits in reversed(history):
        require(previous == plan, "Changed layout feedback")
        changes = changes + edits
        require(len(set(changes)) == len(changes), "Repeated driver repair")
        plan = dict(attempt=attempt, sourceSha256=digest, changes=changes)
    return plan


def check_feedback(run, result):
    if "feedback" in result:
        plan = result["feedback"]
        require(result["repairLoads"] is True and plan["attempt"] != result["attempt"]
                and feedback(run, plan["attempt"]) == plan, "Changed layout feedback")


def rehearse(work, result):
    # Only mount this fresh attempt. Never execute a path or Tcl file from an imported report.
    arch, image = backend()
    result.update(platform=arch, image=image)
    shell = """set -eu
p=/OpenROAD-flow-scripts/flow/platforms/nangate45
echo "$LIB_SHA  $p/lib/NangateOpenCellLibrary_typical.lib" | sha256sum -c -
export PATH=${OPENROAD:-/OpenROAD-flow-scripts/tools/install/OpenROAD}/bin:$PATH
export KMP_AFFINITY=disabled KMP_TOPOLOGY_METHOD=flat
openroad -version > version.txt
exec stdbuf -oL -eL openroad -no_init -no_splash -threads 4 -exit route.tcl"""
    command = ["docker", "run", "--rm", "--init", "--platform", arch, "--network", "none",
               "--user", f"{os.getuid()}:{os.getgid()}", "-e", "HOME=/tmp", "-e", "LIB_SHA=" + LIB_SHA,
               "-e", "TINY_SCHEDULE=" + result["schedule"],
               "-e", "REPAIR_LOADS=" + ("1" if result.get("repairLoads") else "0"),
               "-e", "TINY_CHANGES=" + " ".join(result.get("feedback", {}).get("changes", [])),
               "-v", f"{work}:/work", "-w", "/work", "--entrypoint", "bash", image, "-c", shell]
    with router_slot():
        check_feedback(work.parents[1], result)
        # A queued attempt may have waited for another layout for a long time.
        for name, key in ((NETLIST, "netlistSha256"), (CONSTRAINTS, "sdcSha256"),
                          ("route.tcl", "scriptSha256")):
            require(sha(work / name) == result[key], "Changed queued routing input " + name)
        invoke(work, command, result)
    collect(work, result)


def collect(work, result):
    result["openroad"] = (work / "version.txt").read_text().strip()
    require(result["stages"] == STAGES, "Incomplete routing or timing")
    log = (work / "route.log").read_text()
    require(re.findall(r"^TinyChip stage (\w+)$", log, re.M) == STAGES, "Wrong stage sequence")
    require(re.findall(r"^TinyChip change (.+)$", log, re.M)
            == result.get("feedback", {}).get("changes", []), "Unexpected driver changes")
    result.update(metrics(log))
    for name in ("routed.def", "routed.spef", "routed.v", "setup.rpt", "hold.rpt"):
        require((work / name).stat().st_size, "Empty " + name)
    for name in ("setup.rpt", "hold.rpt"):
        require("slack (" in (work / name).read_text(), "No timed paths in " + name)
    result["constraintsClean"] = not (work / "constraints.rpt").read_text().strip()
    result["electricalClean"] = not (work / "electrical.rpt").read_text().strip()


def reuse(work, result, previous):
    """Retry verification on a local OpenROAD export without changing the failed attempt."""
    require(re.fullmatch("[a-f0-9]{32}", previous), "Invalid source attempt")
    parent = work.parent / previous
    require(not parent.is_symlink(), "Unexpected layout path")
    source = json.loads((parent / "status.json").read_text())
    require(source["attempt"] == previous and source["status"] == "failed" and
            source["stages"] == STAGES and source["signoff"] is False and
            all(source[k] == v for k, v in result.items()
                if k not in ("attempt", "stages", "status", "scriptSha256", "repairLoads")),
            "Expected a failed check on the same fully routed design")
    for name in (NETLIST, CONSTRAINTS):
        require(sha(parent / name) == sha(work / name), "Changed routing input " + name)
    # Archive the actual generating recipe as evidence. No Tcl runs on this path.
    for name in (*ROUTED, "version.txt", "route.tcl"):
        require(not (parent / name).is_symlink(), "Unexpected source artifact")
        shutil.copyfile(parent / name, work / name)
        require(sha(parent / name) == sha(work / name), "Changed routing output " + name)
    require(sha(work / "route.tcl") == source["scriptSha256"], "Changed OpenROAD recipe")
    result.update(stages=source["stages"], platform=source["platform"], image=source["image"],
                  scriptSha256=source["scriptSha256"], repairLoads=source.get("repairLoads", False),
                  reused=previous, sourceSha256=sha(parent / "status.json"))
    if "feedback" in source:
        result["feedback"] = source["feedback"]
        check_feedback(work.parents[1], result)
    collect(work, result)
    for k in ("openroad", "setupNs", "holdNs", "setupTns", "holdTns", "violations",
              "constraintsClean", "electricalClean"):
        require(result[k] == source[k], "Changed extracted report " + k)
    require(source.get("routedHashes") == {n: sha(work / n) for n in ROUTED},
            "Missing or changed routing evidence. Start a fresh layout.")


def metrics(log):
    def value(key):
        found = re.findall("^" + key + r"\s+(\S+)$", log, re.MULTILINE)
        require(len(found) == 1, "Missing or ambiguous " + key)
        number = float(found[0])
        require(math.isfinite(number), "Non-finite " + key)
        return number

    violations = value("TinyChip violations")
    require(violations.is_integer() and violations >= 0, "Invalid router count")
    timing = log.split("TinyChip stage timing\n")
    require(len(timing) == 2, "Missing extracted timing")
    log = timing[1]
    return dict(violations=int(violations), setupNs=value("worst slack max"),
                holdNs=value("worst slack min"), setupTns=value("tns max"), holdTns=value("tns min"))


def density(path):
    # Count functional cell origins in equal-area bins. DEF starts at the lower left.
    bins = [0] * 1024
    text = path.read_text().split("END COMPONENTS", 1)[0]
    units = int(re.search(r"UNITS DISTANCE MICRONS (\d+)", text)[1])
    header = re.search(r"^COMPONENTS\s+(\d+)\s*;", text, re.M)
    require(header and units == 2000, "Expected Nangate45 DEF components")
    records = [row.strip() for row in text[header.end():].split(";") if row.strip()]
    require(len(records) == int(header[1]), "Incomplete component section")
    for record in records:
        cell = re.match(r"-\s+\S+\s+(\S+)\s+.*?\+ (?:PLACED|FIXED)\s+\(\s*(\d+)\s+(\d+)", record, re.S)
        require(cell, "Invalid component placement")
        if cell[1].startswith(("FILLCELL", "TAPCELL")):
            continue
        x, y = (int(v) * 32 // (500 * units) for v in cell.groups()[1:])
        require(x < 32 and y < 32, "Cell outside the expected block")
        bins[(31 - y) * 32 + x] += 1
    require(sum(bins), "No cells found")
    return bins


def clock_loads(replay):
    # CTS balances sinks with single-input dummy loads. Only their outputs are open.
    # Preserve the exact Verilog, with PINMISSING active everywhere else.
    dummy = re.compile(r"\s*(?:CLKBUF_X[123]|INV_X(?:[1248]|16|32)) clkload\d+ \(\.A\(clknet_\w+\)\);")
    lines = (replay / NETLIST).read_text().splitlines()
    config = replay / "clock-loads.vlt"
    with config.open("w") as stream:
        print("`verilator_config", file=stream)
        for number, line in enumerate(lines, 1):
            if dummy.fullmatch(line):
                print(f'lint_off -rule PINMISSING -file "{NETLIST}" -lines {number}', file=stream)
    return config


def marker_counts(report):
    """Recount the pinned FreePDK45 deck's flat categories from KLayout's XML."""
    try:
        root = ET.parse(report).getroot()
    except ET.ParseError as exc:
        raise ValueError("Malformed KLayout report") from exc
    items = root.findall("items")
    names = {node.text for node in root.findall("categories/category/name")}
    require(root.tag == "report-database" and root.findtext("top-cell") == streamout.TOP
            and root.findtext("generator") == "klayout_drc.py" and len(items) == 1
            and names and all(names), "Wrong or incomplete KLayout report")
    counts = Counter()
    for item in items[0]:
        # KLayout quotes a literal dot in a category such as 'METAL1.2'.
        category = item.findtext("category", "")
        if len(category) >= 2 and category[0] == category[-1] == "'":
            category = category[1:-1]
        require(item.tag == "item" and len(item.findall("category")) == 1
                and category in names, "Unknown KLayout marker")
        counts[category] += 1
    return counts


def check_drc(work, drc):
    # Streamout can successfully reopen the GDS even if the deck could not run.
    status = drc.get("status")
    if status in ("error", "unrun"):
        problem = "did not run" if status == "unrun" else "could not finish"
        raise ValueError(f"GDS export passed. KLayout DRC {problem}. Inspect streamout.log "
                         "and streamout.json before retrying checks.")
    rules = drc.get("rules")
    report = work / streamout.REPORT
    require(isinstance(rules, dict) and all(type(n) is int and n > 0 for n in rules.values())
            and type(drc.get("violations")) is int and sum(rules.values()) == drc["violations"]
            and status == ("failed" if rules else "passed")
            and drc.get("report") == report.name
            and drc.get("deckSha256") == streamout.HASHES[streamout.DECK]
            and report.is_file() and report.stat().st_size > 0
            and sha(report) == drc.get("reportSha256"), "Incomplete research DRC")
    require(marker_counts(report) == rules, "KLayout markers disagree with DRC summary")


def finish(run, work, result):
    result["density"] = density(work / "routed.def")
    result["routedHashes"] = {name: sha(work / name) for name in ROUTED}
    save(work, result)
    print("Replaying the routed netlist in Verilator", flush=True)
    replay = work / "replay"
    replay.mkdir()
    shutil.copyfile(work / "routed.v", replay / NETLIST)
    checked = dict(netlistSha256=sha(work / "routed.v"))
    config = clock_loads(replay)
    simulate_mapped(run, replay, checked, {"gates": {}}, lint_config=config)
    checked["configSha256"] = sha(config)
    result["replay"] = checked
    print("Exporting the routed block to GDS", flush=True)
    save(work, result)
    subprocess.run([sys.executable, "-B", SRC / "streamout.py", work], timeout=2100, check=True)
    gds = json.loads((work / "streamout.json").read_text())
    require(gds["schema"] == "intent.riscv.streamout.v1" and gds["status"] == "passed"
            and gds["signoff"] is False and gds["top"] == "TinyChip"
            and gds["defSha256"] == sha(work / "routed.def")
            and gds["gdsSha256"] == sha(work / "TinyChip.gds"), "GDS export mismatch")
    result["drc"] = gds["drc"]
    check_drc(work, result["drc"])
    result["files"] = {name: sha(work / name) for name in OUTPUTS}
    require(all(result["files"][n] == result["routedHashes"][n] for n in ROUTED),
            "Routing outputs changed during verification")
    require(all(result[k] == v for k, v in inputs(run)[1].items()) and
            sha(work / NETLIST) == result["netlistSha256"] and sha(work / CONSTRAINTS) == SDC and
            sha(work / "route.tcl") == result["scriptSha256"], "Changed inputs during routing")
    check_feedback(run, result)
    result["status"] = "complete" if clean(result) else "violations"


def clean(result):
    return (result["violations"] == 0 and result["drc"]["status"] == "passed"
            and result["constraintsClean"] and result["electricalClean"]
            and min(result[k] for k in ("setupNs", "holdNs", "setupTns", "holdTns")) >= 0)


def check_measurements(work, result):
    measured = dict(stages=result["stages"], density=density(work / "routed.def"))
    if "feedback" in result:
        measured["feedback"] = result["feedback"]
    collect(work, measured)
    require(all(measured[k] == result[k] for k in measured), "Changed physical measurements")


def _audit_files(run, attempt, result):
    """Verify one layout's files. The caller validates its repair history."""
    work = run / "layout" / attempt
    require(result["schema"] == "intent.riscv.layout.v1" and result["attempt"] == attempt and
            result["top"] == "TinyChip" and result["signoff"] is False and
            result["corner"] == CORNER and result["periodNs"] == PERIOD_NS and
            all(result[k] == v for k, v in inputs(run)[1].items()), "Wrong design or layout")
    require(sha(work / NETLIST) == result["netlistSha256"] and sha(work / CONSTRAINTS) == SDC
            and sha(work / "route.tcl") == result["scriptSha256"], "Changed layout inputs")
    require({n: sha(work / n) for n in OUTPUTS} == result["files"], "Changed layout output")
    check_measurements(work, result)
    stream = json.loads((work / "streamout.json").read_text())
    drc = result["drc"]
    require(stream["schema"] == "intent.riscv.streamout.v1" and stream["status"] == "passed"
            and stream["signoff"] is False and stream["top"] == "TinyChip"
            and stream["defSha256"] == result["files"]["routed.def"]
            and stream["gdsSha256"] == result["files"]["TinyChip.gds"]
            and stream["drc"] == drc, "Changed GDS or DRC")
    check_drc(work, drc)
    replay = work / "replay"
    checked = result["replay"]
    require(sha(replay / NETLIST) == result["files"]["routed.v"] == checked["netlistSha256"]
            and sha(replay / "clock-loads.vlt") == checked["configSha256"], "Changed routed test")
    for name in ("samples.txt", "program.hex", "dv.cpp", "mapped.txt", "cells.v", "waves.vcd"):
        require(sha(replay / name) == checked["gateHashes"][name], "Changed replay file " + name)
    for name in ("samples.txt", "program.hex", "dv.cpp"):
        require(sha(run / name) == checked["gateHashes"][name], "Wrong replay input " + name)
    compare_samples(replay)
    require(result["status"] == ("complete" if clean(result) else "violations"), "Invalid outcome")


def audit(run, attempt):
    """Check the saved evidence, including files too large or binary for the renderer."""
    require(re.fullmatch("[a-f0-9]{32}", attempt), "Invalid layout ID")
    work = run / "layout" / attempt
    result = json.loads((work / "status.json").read_text())
    _audit_files(run, attempt, result)
    check_feedback(run, result)
    print(result["schedule"], result["status"], "verified", work / "status.json")
    return clean(result)


def route(run, attempt, previous=None, repair=False, repair_from=None):
    require(re.fullmatch("[0-9a-f]{32}", run.name) and re.fullmatch("[0-9a-f]{32}", attempt),
            "Invalid design or layout ID")
    parent = run / "layout"
    require(not parent.is_symlink(), "Refusing a symlinked layout directory")
    parent.mkdir(exist_ok=True)
    work = parent / attempt
    work.mkdir(mode=0o700)
    start = time.monotonic()
    result = dict(schema="intent.riscv.layout.v1", top="TinyChip", signoff=False,
                  corner=CORNER, periodNs=PERIOD_NS, run=run.name, attempt=attempt,
                  stages=[], status="running", repairLoads=repair or repair_from is not None)
    try:
        synth, hashes = inputs(run)
        result.update(hashes, scriptSha256=sha(SRC / "route.tcl"))
        if repair_from is not None:
            result["feedback"] = feedback(run, repair_from)
        for name, digest in ((NETLIST, hashes["netlistSha256"]), (CONSTRAINTS, SDC),
                             ("route.tcl", result["scriptSha256"])):
            shutil.copyfile((SRC if name == "route.tcl" else synth) / name, work / name)
            require(sha(work / name) == digest, "Changed " + name)
        save(work, result)
        if previous:
            reuse(work, result, previous)
        else:
            rehearse(work, result)
        finish(run, work, result)
    except (Exception, KeyboardInterrupt) as exc:
        result.update(status="failed", error=str(exc)[:800] or "Interrupted")
        print(result["error"], file=sys.stderr)
    finally:
        result["seconds"] = round(time.monotonic() - start, 1)
        save(work, result)
        # Publish only completed attempts. A failed retry leaves the last reviewable layout intact.
        if result["status"] in ("complete", "violations"):
            pointer = work / "pointer"
            pointer.write_text(attempt + "\n")
            pointer.replace(parent / "latest")
        print(result["status"], work / "status.json", flush=True)
    return result["status"] == "complete"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", nargs="?", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--setup", action="store_true")
    mode.add_argument("--check", action="store_true", help="Audit a completed attempt on disk")
    mode.add_argument("--repair-loads", action="store_true",
                      help="Repair electrical loads after global routing and reroute in a new attempt")
    mode.add_argument("--repair-from", metavar="ATTEMPT",
                      help="Use the extracted violations of a load repair to resize or buffer drivers")
    mode.add_argument("--retry-checks", metavar="FAILED_ATTEMPT",
                      help="Recheck a trusted local export after a failed post-route check")
    parser.add_argument("--attempt")
    args = parser.parse_args()
    if args.setup and not args.run:
        setup()
        sys.exit(0)
    if args.setup or not args.run or not args.run.is_dir():
        parser.error("Use --setup or specify an existing design run directory")
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    run = args.run.resolve()
    if args.check:
        attempt = args.attempt or (run / "layout/latest").read_text().strip()
        sys.exit(0 if audit(run, attempt) else 1)
    sys.exit(0 if route(run, args.attempt or uuid.uuid4().hex, args.retry_checks,
                        args.repair_loads, args.repair_from) else 1)
