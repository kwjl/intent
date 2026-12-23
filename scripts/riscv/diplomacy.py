"""Resolve the TinyChip fetch contract offline and write RUN_DIR/diplomacy.json.

Run FireSim 1.22.0's firesim-main-classpath target in the local fs-kit
first, or stage firesim-main.jar and scala-compiler-2.13.10.jar in
.dev/rv/diplomacy. A standalone run can use an empty directory.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from zipfile import BadZipFile, ZipFile, ZipInfo

SOURCE = Path(__file__).resolve().with_name("Topology.scala")
CACHE = SOURCE.parents[2] / ".dev/rv/diplomacy"
KIT = CACHE.parent / "fs-kit"
LIBS = CACHE / "dependencies.jar"
COMPILER = CACHE / "scala-compiler-2.13.10.jar"
PINS = {
    "firesim": "e1bdea8bb042b900995436ecc3d7c44100eb9da0",
    "rocketChip": "1b9f43352c7fd6e4e81cb244b422f6c605ffd3df",
    "diplomacy": "a042ff6df083624ceba471367d4292c91b43f7e6",
    "cde": "2bcaeae2b9914bd25497ce3c6fa62dc5ca80e09f",
    "hardfloat": "26f00d00c3f3f57480065e02bfcfde3d3b41ec51",
    "chisel": "3.6.1",
    "scala": "2.13.10",
    "classpathSha256": "eb4ed89540de24c6030ba569565ff7ca5bb6ce0a5ba1bf902a0e8e694c223f13",
    "compilerSha256": "2cd4a964ea48e78c91a2a7b19c4fc67a9868728ace5ee966b1d498270b3c3aa7",
}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def verify(path, expected):
    actual = sha(path.read_bytes())
    if actual != expected:
        raise ValueError(f"{path.name} SHA-256 is {actual}, expected {expected}")


def dependencies(work):
    # Only use the local copies. A concurrent FireSim run can rebuild its
    # assembly with a different target program and generated example classes.
    if not COMPILER.exists():
        maven = KIT / "fs-cache/https/repo.maven.apache.org/maven2/org/scala-lang"
        copy = work / COMPILER.name
        shutil.copyfile(maven / "scala-compiler/2.13.10" / COMPILER.name, copy)
        verify(copy, PINS["compilerSha256"])
        copy.replace(COMPILER)
    verify(COMPILER, PINS["compilerSha256"])
    if not LIBS.exists():
        assembly = CACHE / "firesim-main.jar"
        if not assembly.is_file():
            assembly = work / "firesim-main.jar"
            shutil.copyfile(KIT / "fs/sim/generated-src" / assembly.name, assembly)
        # Pin exactly what gets loaded. Exclude FireSim designs and normalize
        # archive order and timestamps so fresh builds use the same digest.
        packages = ("freechips/", "scala/", "org/chipsalliance/", "chisel3/",
                    "sourcecode/", "firrtl/", "ujson/", "upickle/", "geny/")
        copy = work / LIBS.name
        with ZipFile(assembly) as src, ZipFile(copy, "w") as out:
            for name in sorted(src.namelist()):
                if (name in ("library.properties", "reflect.properties") or
                        name.endswith(".class") and name.startswith(packages)):
                    out.writestr(ZipInfo(name), src.read(name))
        verify(copy, PINS["classpathSha256"])
        copy.replace(LIBS)
    verify(LIBS, PINS["classpathSha256"])


def negotiate():
    # Keep each compilation independent. Targeting Java 11 avoids feeding new
    # JDK class files to the compiler used by this FireSim release.
    CACHE.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=CACHE) as tmp:
        dependencies(Path(tmp))
        source = SOURCE.read_bytes()
        (Path(tmp) / SOURCE.name).write_bytes(source)
        java = ["java", "-Xmx512m", "-XX:ActiveProcessorCount=2", "-XX:TieredStopAtLevel=1", "-cp"]
        subprocess.run([*java, os.pathsep.join(map(str, (COMPILER, LIBS))),
                        "scala.tools.nsc.Main", "-release", "11", "-classpath", str(LIBS),
                        SOURCE.name], cwd=tmp, check=True, timeout=90)
        data = subprocess.check_output([*java, os.pathsep.join((".", str(LIBS))), "Topology"],
                                       cwd=tmp, timeout=30)
    report = json.loads(data)
    report["pins"] = dict(PINS, topologySha256=sha(source), runnerSha256=sha(Path(__file__).read_bytes()))
    return report


def bind_design(report, snapshot):
    config = json.loads(snapshot)
    if (not isinstance(config, dict) or not isinstance(config.get("run"), str) or
            not config["run"]):
        raise ValueError("Expected a run ID in design.json")
    for key in ("harts", "entry", "ramBytes"):
        if key in config and (type(config[key]) is not type(report[key]) or config[key] != report[key]):
            raise ValueError(f"design.json {key} differs from the negotiated configuration")
    words = config.get("words")
    width = report["edge"]["getBytes"]
    if (not isinstance(words, list) or not 1 <= len(words) <= report["ramBytes"] // width or
            not all(isinstance(w, str) and re.fullmatch(r"[0-9a-fA-F]{8}", w) for w in words)):
        raise ValueError("Expected 1 to 256 instruction words in design.json")
    stop = int(report["entry"], 16) + len(words) * width
    report.update(run=config["run"], designSha256=sha(snapshot), programBytes=len(words) * width,
                  lastProgramFetch=hex(stop - width), stopPc=hex(stop),
                  stopInsideRam=stop <= int(report["edge"]["last"], 16))


def run(directory):
    directory.mkdir(parents=True, exist_ok=True)
    output = directory / "diplomacy.json"
    output.unlink(missing_ok=True)  # A failed replay must not leave a stale pass.
    design = directory / "design.json"
    snapshot = design.read_bytes() if design.exists() else None
    report = negotiate()
    report.update(schema="intent.riscv.diplomacy.v1", status="passed", rtlWired=False, interrupts=[],
                  scope="TileLink parameter negotiation and static fetch checks",
                  assumptions=["One clock domain", "Loader writes only during reset"],
                  run=None, designSha256=None)
    if snapshot is not None:
        bind_design(report, snapshot)
    if snapshot != (design.read_bytes() if design.exists() else None):
        raise ValueError("design.json changed during negotiation")
    with tempfile.NamedTemporaryFile(mode="w", dir=directory, delete=False) as temp:
        json.dump(report, temp, indent=2)
        temp.write("\n")
    Path(temp.name).replace(output)
    print(f"Diplomacy passed {len(report['checks'])} parameter checks. RTL is separate. {output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir", type=Path)
    try:
        run(parser.parse_args().run_dir)
    except (OSError, ValueError, BadZipFile, subprocess.SubprocessError) as error:
        parser.exit(1, f"Diplomacy failed. {error}\n")
