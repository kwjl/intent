"""Check a local TinyChip bundle and optionally run Golden Gate or metasimulation."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import sys
import shutil

PIN = "e1bdea8bb042b900995436ecc3d7c44100eb9da0"  # FireSim 1.22.0
CONFIG = dict(revision=PIN, project="examples", design="TinyHarness",
              targetConfig="NoConfig", platformConfig="F2Config", status="prepared")


def sha(file):
    return hashlib.sha256(file.read_bytes()).hexdigest()


def check_bundle(packet):
    info = json.loads((packet / "manifest.json").read_text())
    design = json.loads((packet / "design.json").read_text())
    schedule = design["schedule"]
    if (info["schema"] != "intent.riscv.design.v1" or info["firesim"] != CONFIG or
            schedule not in ("fetch", "fused", "inorder", "ooo") or info["top"] != "TinyChip" or
            any(info[k] != design[k] for k in ("name", "schedule", "program", "run", "isa", "flow", "defect"))):
        raise ValueError("Incompatible TinyChip design or FireSim configuration")
    trace = f"program.{schedule}.trace"
    expected = {"zero.json", "firesim.py", "TinyHarness.scala", "design.json", "TinyChip.sv", "TinySmoke.sv",
                "program.elf", "program.sail", trace, "proof.json", "dv.cpp", "smoke.cpp", "TinyChip.fir", "ISA.adoc", "Architecture.adoc",
                "Design.scala", "smoke.log"}
    if design["flow"] != "rtl":
        expected.update(("lean.json", "Proof.lean", "spike.json", "diplomacy.json"))
        lean = json.loads((packet / "lean.json").read_text())
        spike = json.loads((packet / "spike.json").read_text())
        bus = json.loads((packet / "diplomacy.json").read_text())
        if (lean["status"] != "passed" or spike["matched"] is not True or
                lean["sail"] != info["sail"] or spike["trace"] != info["sail"] or
                spike["elf"] != sha(packet / "program.elf") or
                lean["proofSha256"] != sha(packet / "Proof.lean") or
                bus["status"] != "passed" or bus["run"] != info["run"] or
                bus["designSha256"] != sha(packet / "design.json")):
            raise ValueError("Verification receipts differ from the selected design")
    if set(info["files"]) != expected:
        raise ValueError("Incomplete FireSim bundle")
    for name in expected:
        if sha(packet / name) != info["files"][name]:
            raise ValueError(f"Changed artifact: {name}")
    count = len(design["words"])
    period = 2 if schedule == "fetch" else 1
    if (not 1 <= count <= 256 or info["retired"] != count or info["defect"] or
            not count <= info["cycles"] < info["smokeTicks"] - 256 <= 4096 or
            (schedule in ("fetch", "fused") and
             (info["cycles"] != count * period or info["smokeTicks"] != 256 + (count + 1) * period))):
        raise ValueError("Invalid retirement or cycle count")


def source_id(sim):
    # Also works for unpacked source archives with no Git metadata.
    source = hashlib.sha256()
    for base in ("src", "make", "midas", "firesim-lib", "rocket-chip", "cde",
                 "berkeley-hardfloat", "diplomacy", "project"):
        for p in sorted((sim / base).rglob("*")):
            rel = p.relative_to(sim)
            if set(rel.parts) & {"target", ".git", ".bloop", ".bsp", ".metals"}:
                continue
            if p.suffix in (".scala", ".sbt", ".cc", ".h", ".mk") and p.is_file():
                source.update(f"{rel} {sha(p)}\n".encode())
    for name in ("Makefile", "build.sbt", "project/build.properties"):
        source.update(sha(sim / name).encode())
    return source.hexdigest()


def darwin_driver(sim, dest):
    # Build only private copies. Darwin's size_t and uint64_t are distinct
    # unsigned types, and libc++ / libSystem supply threading and RT calls.
    shim = dest / "darwin-cxx"
    for name, old, new in (("bridges/cpu_managed_stream.cc", "std::min(", "std::min<size_t>("),
                           ("emul/simif_emul.cc", "uint64_t strb =", "size_t strb =")):
        path = sim / "midas/src/main/cc" / name
        (dest / path.name).write_text(path.read_text().replace(old, new))
    shim.write_text("""#!/bin/bash
set -eu
base=$(dirname "$0")
args=()
for arg in "$@"; do
  case "$arg" in
    */cpu_managed_stream.cc|*/simif_emul.cc) args+=("-I$(dirname "$arg")" "$base/$(basename "$arg")") ;;
    -lrt|-lstdc++|-Wl,-rpath=|-Wl,-rpath=RIGIN) ;;
    *) args+=("$arg") ;;
  esac
done
exec /usr/bin/c++ "${args[@]}"
""")
    shim.chmod(0o700)
    return [f"VERILATOR_MAKEFLAGS=-j6 VM_PARALLEL_BUILDS=1 CXX={shim} LINK={shim}",
            "EXTRA_VERILATOR_FLAGS=-Wno-fatal"]


def compile_target(packet, checkout, action):
    sim = checkout.resolve() / "sim"
    if not os.environ.get("FIRESIM_ENV_SOURCED"):
        raise ValueError("Source FireSim's environment in an initialized standalone checkout")
    if source_id(sim) != "3cc662e15b34b41934d12f2822173dfce25e8975e89f0016610e35b194327872":
        raise ValueError(f"Expected clean FireSim {PIN} and its pinned simulation submodules")
    target = sim / "src/main/scala/examples/TinyHarness.scala"
    # Never replace a user's source or reuse a previous simulator.
    (sim / "generated-src").mkdir(exist_ok=True)
    data = (packet / target.name).read_bytes()
    created = False
    try:
        with target.open("xb") as out:
            created = True
            out.write(data)
        dest = Path(tempfile.mkdtemp(prefix="tiny-", dir=sim / "generated-src"))
        print(f"FireSim outputs: {dest}", flush=True)
        cmd = ["make", "TARGET_PROJECT=examples", "DESIGN=TinyHarness", "TARGET_CONFIG=NoConfig",
               "PLATFORM=f2", "PLATFORM_CONFIG=F2Config", f"GENERATED_DIR={dest}", action]
        if sys.platform == "darwin" and action == "run-verilator":
            cmd.extend(darwin_driver(sim, dest))
            if not shutil.which("verilator") and shutil.which("verilator-cli"):
                cmd.append("VERILATOR=verilator-cli --main --timing --cc --exe")
        log = dest / "build.log"
        with log.open("w") as output:
            # Keep the inner timeout below the workspace runner's limit so
            # cancellation can unwind and remove the temporary Scala source.
            with subprocess.Popen(cmd, cwd=sim, stdout=output, stderr=subprocess.STDOUT,
                                  start_new_session=True) as job:
                try:
                    status = job.wait(timeout=1100)
                finally:
                    if job.poll() is None:
                        try:
                            os.killpg(job.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                if status:
                    raise subprocess.CalledProcessError(status, cmd)
        for name in ("FireSim-generated.sv", "FireSim-generated.const.h", "post-bridge-extraction.json"):
            if not (dest / name).stat().st_size:
                raise ValueError(f"Missing {name}")
        bridges = {a.get("widgetClass", "").split(".")[-1]
                   for a in json.loads((dest / "post-bridge-extraction.json").read_text())}
        if not {"ClockBridgeModule", "ResetPulseBridgeModule", "PeekPokeBridgeModule",
                "TerminationBridgeModule"} <= bridges:
            raise ValueError("Missing bridge in FireSim output")
        if action == "run-verilator" and "TinyChip PASS" not in log.read_text().splitlines():
            raise ValueError("FireSim did not report the expected completion")
        print(f"FireSim {action} passed for {sha(packet / 'manifest.json')}")
    finally:
        if created and target.is_file() and target.read_bytes() == data:
            target.unlink()


def interrupted(signum, _frame):
    raise SystemExit(128 + signum)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["check", "compile", "run-verilator"], default="check", nargs="?")
    parser.add_argument("--checkout", type=Path)
    args = parser.parse_args()
    packet = Path(__file__).resolve().parent
    check_bundle(packet)
    print("Bundle verified", sha(packet / "manifest.json"))
    if args.action != "check":
        if not args.checkout:
            parser.error("Specify --checkout with an initialized FireSim 1.22.0 tree")
        signal.signal(signal.SIGTERM, interrupted)
        signal.signal(signal.SIGHUP, interrupted)
        compile_target(packet, args.checkout, args.action)
