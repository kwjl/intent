"""Replay trusted local Verilator builds on shared images and check actual issue order."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from design import ROOT, preflight
from factory import compare
from firesim import check_bundle
from measure import START, digest, programs, require, trace_id
from spike import design_oracle, verify


def issue_at(cycle):
    """Read the pipeline's pre-edge witness from Verilator VCD, by name."""
    pins, values = {}, {}
    time = None
    with open("waves.vcd") as capture:
        for line in capture:
            line = line.strip()
            if line.startswith("$var"):
                _, _, _, code, name, *_ = line.split()
                if name in ("issueValid", "issuePc", "issueBypass"):
                    pins[code] = name
            elif line.startswith("#"):
                if int(line[1:]) > 2 * cycle:
                    break
                time = int(line[1:])
            elif line and time is not None:
                if line.startswith("b"):
                    bits, code = line[1:].split()
                elif line[0] in "01xz":
                    bits, code = line[0], line[1:]
                else:
                    continue
                if code in pins:
                    values[pins[code]] = int(bits, 2)
    require(time == 2 * cycle and len(values) == 3, "Missing pipeline issue witness")
    return values


def validate(run, schedule):
    result = json.loads((run / "result.json").read_text())
    require(result["run"] == run.name and result["schedule"] == schedule and
            result["isa"] == "ffff" and not result["error"] and result["stages"][-1] == "prepared",
            "Expected completed full-ISA-mask builds in fetch, inorder, ooo order")
    bundle = run / "firesim"
    check_bundle(bundle)
    manifest = json.loads((bundle / "manifest.json").read_text())
    require(manifest["run"] == run.name and manifest["schedule"] == schedule and
            manifest["isa"] == "ffff" and digest(run / "TinyChip.sv") == manifest["files"]["TinyChip.sv"],
            "Mismatched build")
    binary = run / "obj_chip/VTinyChip"
    print(schedule, run.name, digest(binary), flush=True)
    return binary


def test(directory, builds):
    os.chdir(directory)
    preflight()
    trials = {**programs(), "x11": [0x00058093],
              "issue": [0x00100093, 0x00108093, 0x00108093, 0x00700113]}
    for label, words in trials.items():
        work = directory / label
        work.mkdir()
        os.chdir(work)
        reference = design_oracle(words)
        verify(reference)
        if label == "x11":
            require(reference == [[START, words[0], 1, 0]], "x11 reset drift")
        Path("program.hex").write_text("".join(f"{w:08x}\n" for w in words))
        for schedule, binary in builds.items():
            with open("samples.txt", "w") as out:
                subprocess.run([binary], stdout=out, check=True, timeout=30)
            result = compare("samples.txt", schedule, reference)
            require(result["trace"] == trace_id(reference), "Trace mismatch")
            if label == "issue" and schedule != "fetch":
                state = issue_at(5)
                print(schedule, "cycle 5", state)
                if schedule == "ooo":
                    require(state == dict(issueValid=1, issuePc=START + 12, issueBypass=1),
                            "No independent issue ahead of word 2")
                else:
                    require(not state["issueBypass"] and not state["issueValid"], "Expected in-order stall")
            print(schedule, label, len(reference), "retired in", result["cycles"], "cycles")
    # A fast incomplete trace and changed packet must never count as success.
    Path("short").write_text("\n".join(Path("samples.txt").read_text().splitlines()[:-1]))
    try:
        compare("short", "ooo", reference)
    except ValueError as exc:
        require("missing stop" in str(exc), str(exc))
    else:
        raise ValueError("Missing stop accepted")
    bundle = shutil.copytree(builds["fetch"].parents[1] / "firesim", work / "changed")
    (bundle / "TinyHarness.scala").write_text("changed")
    try:
        check_bundle(bundle)
    except ValueError as exc:
        require("Changed artifact" in str(exc), str(exc))
    else:
        raise ValueError("Changed harness accepted")
    print("PASS. All traces match. Missing stop and changed harness rejected.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("fetch", "inorder", "ooo"):
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    binaries = {k: validate(path.resolve(), k) for k, path in vars(args).items()}
    with tempfile.TemporaryDirectory() as scratch:
        try:
            test(Path(scratch), binaries)
        finally:
            os.chdir(ROOT)
