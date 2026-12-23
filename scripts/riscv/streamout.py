"""Export and reopen routed.def in a TinyChip layout attempt. Run --setup once for local tools."""
import argparse
import base64
from collections import Counter
import hashlib
from importlib.metadata import version
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys

TOP = "TinyChip"
GDS = TOP + ".gds"
REPORT = TOP + ".lyrdb"
TOOLS = Path(__file__).resolve().parents[2] / ".dev/rv/streamout"
PYTHON = TOOLS / "env/bin/python"
KLAYOUT = "0.30.14"
# Same OpenROAD-flow-scripts revision as setup-physical.sh's Nangate45 Liberty.
REF = "df44b09f7fa26c05714b9670d860253315c9145d"
PLATFORM = "platforms/nangate45/"
TECH = PLATFORM + "FreePDK45.lyt"
TECH_LEF = PLATFORM + "lef/NangateOpenCellLibrary.tech.lef"
CELL_LEF = PLATFORM + "lef/NangateOpenCellLibrary.macro.mod.lef"
CELLS = PLATFORM + "gds/NangateOpenCellLibrary.gds"
DECK = PLATFORM + "drc/FreePDK45_drc.py"
DRC = "util/klayout_drc.py"
HASHES = {
    TECH: "45382e7c1ad2c3727fec79fc0249dceff8ce8fab8ef815017ad5de3350a87a12",
    TECH_LEF: "834a79295054cd4209178d1bade67c353863c47bb4b3c22ee38b862b7cec37f2",
    CELL_LEF: "a43aea339f12a57a63497783e508ba16f3da2dc056d3247dec7d99707c2dedef",
    CELLS: "7fdbd7f4e46283fdd9b9a369e1cae1a7f6f742c8e75cfe943c17f451626fe8e8",
    DECK: "5726891d685002a24c3dbb01f7be73abc4553238b30fe100648c3dd31a874b51",
    DRC: "8a63ccb4b9890e46bc6762862901477a487f01e1593a37b2289afe9042f0cee4",
}


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def check_views(*names):
    for name in names:
        path = TOOLS / name
        require(path.is_file() and sha(path) == HASHES[name], f"Missing or changed ORFS input {name}")


def setup():
    if not PYTHON.is_file():
        subprocess.run([sys.executable, "-m", "venv", TOOLS / "env"], check=True)
    subprocess.run([PYTHON, "-I", "-m", "pip", "install", "--disable-pip-version-check",
                    "--no-cache-dir", "--only-binary=:all:", f"klayout=={KLAYOUT}"], check=True)
    api = "repos/The-OpenROAD-Project/OpenROAD-flow-scripts/contents/flow"
    for name, digest in HASHES.items():
        path = TOOLS / name
        if not path.exists():
            response = subprocess.check_output(["gh", "api", "--hostname", "github.com",
                                                f"{api}/{name}?ref={REF}"], timeout=90)
            data = base64.b64decode(json.loads(response)["content"])
            require(hashlib.sha256(data).hexdigest() == digest, f"Unexpected digest for {name}")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        check_views(name)
        print("Verified", name)


def placements(path):
    # KLayout can silently omit an unplaced component. Establish an independent
    # count of each master in the flat OpenROAD DEF before importing the layout.
    text = re.sub(r"#.*", "", path.read_text())
    require(re.search(r"\bDESIGN\s+TinyChip\s*;", text), "Expected DESIGN TinyChip")
    require(re.search(r"\bEND\s+DESIGN\s*$", text), "Incomplete DEF")
    require(re.search(r"\bUNITS\s+DISTANCE\s+MICRONS\s+2000\s*;", text),
            "Expected Nangate45 DEF units (2000 per micron)")
    die = re.search(r"\bDIEAREA\s+\(\s*(-?\d+)\s+(-?\d+)\s*\)\s+"
                    r"\(\s*(-?\d+)\s+(-?\d+)\s*\)\s*;", text)
    require(die, "Expected a rectangular DIEAREA")
    x0, y0, x1, y1 = map(int, die.groups())
    require(x1 > x0 and y1 > y0, "Empty DIEAREA")
    placed = re.compile(r"\+\s*(?:PLACED|FIXED|COVER)\s+\(\s*(-?\d+)\s+(-?\d+)\s*\)\s+F?[NSWE]\b")
    pins = re.search(r"\bPINS\s+(\d+)\s*;(.*?)\bEND\s+PINS\b", text, re.S)
    if pins:
        records = [r for r in pins[2].split(";") if r.strip()]
        require(len(records) == int(pins[1]) and all(placed.search(r) for r in records),
                "Missing or unplaced DEF pin")
    block = re.search(r"\bCOMPONENTS\s+(\d+)\s*;(.*?)\bEND\s+COMPONENTS\b", text, re.S)
    require(block and int(block[1]), "No DEF components")
    names = set()
    masters = Counter()
    for record in block[2].strip().split(";"):
        if not record.strip():
            continue
        component = re.match(r"\s*-\s+(\S+)\s+(\S+)", record)
        require(component, "Invalid component record")
        require(component[1] not in names, f"Duplicate component {component[1]}")
        names.add(component[1])
        loc = placed.search(record)
        require(loc and not re.search(r"\+\s*UNPLACED\b", record), f"Unplaced component {component[1]}")
        x, y = map(int, loc.groups())
        require(x0 <= x < x1 and y0 <= y < y1, f"Component {component[1]} outside die")
        masters[component[2]] += 1
    require(sum(masters.values()) == int(block[1]), "DEF component count mismatch")
    block = re.search(r"\bNETS\s+(\d+)\s*;(.*?)\bEND\s+NETS\b", text, re.S)
    require(block and int(block[1]), "No DEF signal nets")
    nets = block[2]
    require(re.search(r"\+\s*ROUTED\s+", nets), "No routed signal nets")
    require(not re.search(r"(?:\+\s*ROUTED|\bNEW)\s+(?!metal(?:[1-9]|10)\b)\S", nets),
            "Unknown signal routing layer")
    return masters


def inspect_layout(layout, masters):
    top = layout.top_cell()
    require(top and top.name == TOP, "Expected a single TinyChip top")
    counts = Counter(inst.cell.name for inst in top.each_inst() if not inst.cell.name.startswith("VIA_"))
    require(counts == masters, f"Placed component mismatch. Missing {masters - counts}, extra {counts - masters}")
    for cell in layout.each_cell():
        require(not cell.is_empty() and cell.bbox().area() > 0, f"Missing geometry for {cell.name}")
        if cell.name in masters:
            require(cell.bbox(layout.find_layer(11, 0)).area() > 0, f"No metal1 geometry for {cell.name}")
    # The pinned FreePDK45 layer map places metal1..metal10 on 11/0, 13/0, ... 29/0.
    layers = [layout.find_layer(n, 0) for n in range(11, 30, 2)]
    metal = [top.shapes(i) for i in layers if i is not None]
    require(any(s.is_path() and s.path_length() > 0 and s.path_width > 0
                for shapes in metal for s in shapes.each()), "Missing top-level routing geometry")
    return sum(shapes.size() for shapes in metal)


def export(source, output, masters):
    import klayout.db as db

    tech = db.Technology()
    tech.load(str(TOOLS / TECH))
    options = tech.load_layout_options
    # The generic .lyt refers to a combined LEF. Use only the actual route.tcl inputs.
    options.lefdef_config.lef_files = [str(TOOLS / TECH_LEF), str(TOOLS / CELL_LEF)]
    options.lefdef_config.read_lef_with_def = False
    layout = db.Layout()
    layout.read(str(source), options)
    # The pinned GDS is on a finer grid than DEF (five GDS units per DEF unit).
    # A second Layout.read resets dbu without scaling already imported shapes.
    dbu = layout.dbu
    top = layout.cell(TOP)
    require(top, "KLayout did not import TinyChip")

    # Discard LEF abstractions before merging the GDS. Keep DEF vias and routing.
    for name in masters:
        cell = layout.cell(name)
        require(cell, f"Missing LEF cell {name}")
        cell.clear()
    layout.read(str(TOOLS / CELLS))
    require(layout.dbu == dbu == 0.0001, "Incompatible layout units")
    for name in masters:
        require(not layout.cell(name).is_empty(), f"No Nangate45 GDS geometry for {name}")

    # Copy just the reachable hierarchy, excluding unused library cells.
    final = db.Layout()
    final.dbu = layout.dbu
    final.create_cell(TOP).copy_tree(top)
    save = db.SaveLayoutOptions()
    save.gds2_write_timestamps = False
    save.gds2_max_cellname_length = 32000
    final.write(str(output), save)
    reopened = db.Layout()
    reopened.read(str(output))
    shapes = inspect_layout(reopened, masters)
    diff = db.LayoutDiff()
    # GDS stores numeric layers. Rectangular DEF pin polygons read back as boxes.
    flags = diff.NoLayerNames | diff.BoxesAsPolygons | diff.Silent
    require(diff.compare(final.top_cell(), reopened.top_cell(), flags, 0),
            "GDS readback changed geometry or placement")
    return shapes


def run_drc(work, log):
    import klayout.rdb as rdb

    check_views(DECK, DRC)
    command = [PYTHON, "-I", "-B", TOOLS / DRC, "--deck", TOOLS / DECK,
               "--in-gds", GDS, "--report-file", REPORT]
    subprocess.run(command, cwd=work, check=True, stdout=log, stderr=log, timeout=1800)
    report = rdb.ReportDatabase(REPORT)
    report.load(str(work / REPORT))
    require(report.top_cell_name == TOP, "DRC report does not match TinyChip")
    violations = report.num_items()
    rules = {c.name(): c.num_items() for c in report.each_category() if c.num_items()}
    return dict(status="failed" if violations else "passed", violations=violations,
                rules=rules, report=REPORT, reportSha256=sha(work / REPORT), deckSha256=HASHES[DECK])


def run(work, log):
    source, output = work / "routed.def", work / GDS
    result = dict(schema="intent.riscv.streamout.v1", status="failed", top=TOP, signoff=False,
                  defSha256=None, gdsSha256=None, cells=0, platform="Nangate45", orfsRef=REF,
                  drc=dict(status="unrun", violations=None),
                  gaps=["Research layout only. No foundry signoff, LVS or electrical verification."])
    try:
        require(source.is_file(), "Missing routed.def")
        result["defSha256"] = sha(source)
        masters = placements(source)
        require(Path(sys.prefix) == PYTHON.parent.parent, "Run streamout.py --setup first")
        result["klayout"] = version("klayout")
        require(result["klayout"] == KLAYOUT, "Unexpected KLayout version")
        check_views(TECH, TECH_LEF, CELL_LEF, CELLS)
        result["viewSha256"] = {name: HASHES[name] for name in (TECH, TECH_LEF, CELL_LEF, CELLS)}
        print(f"KLayout {KLAYOUT}, Nangate45 from ORFS {REF}", file=log, flush=True)
        shapes = export(source, output, masters)
        # The DEF importer only warns when it silently drops a reference to an unknown via.
        for line in (work / "streamout.log").read_text(errors="replace").splitlines():
            if "Invalid via name" in line or "Macro not found" in line:
                raise ValueError(line)
        digest = sha(output)
        print(f"Reopened {GDS}. Components = {sum(masters.values())}, top metal shapes = {shapes}.",
              file=log, flush=True)
        try:
            result["drc"] = run_drc(work, log)
        except Exception as error:
            result["drc"].update(status="error", reason=str(error))
            result["gaps"].append("FreePDK45 DRC did not complete.")
        require(sha(source) == result["defSha256"] and sha(output) == digest,
                "Layout files changed during streamout")
        result.update(status="passed", cells=sum(masters.values()), masters=len(masters),
                      topMetalShapes=shapes, gdsSha256=digest)
    except Exception as error:
        output.unlink(missing_ok=True)
        result["reason"] = str(error)
        result["gaps"].append(str(error))
    text = json.dumps(result, indent=2) + "\n"
    print(text, file=log)
    (work / "streamout.json").write_text(text)
    return 0 if result["status"] == "passed" else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--setup", action="store_true", help="Install pinned KLayout and public ORFS inputs")
    parser.add_argument("attempt", type=Path, nargs="?")
    args = parser.parse_args()
    if args.setup and args.attempt is None:
        setup()
    elif not args.setup and args.attempt and args.attempt.is_dir():
        work = args.attempt.resolve()
        if PYTHON.is_file() and Path(sys.prefix) != PYTHON.parent.parent:
            os.execv(PYTHON, [str(PYTHON), "-I", "-B", __file__, str(work)])
        signal.signal(signal.SIGTERM, signal.default_int_handler)
        for name in (GDS, REPORT, "streamout.json", "streamout.log"):
            (work / name).unlink(missing_ok=True)
        with (work / "streamout.log").open("x") as log:
            # KLayout writes native diagnostics to both standard streams.
            os.dup2(log.fileno(), 1)
            os.dup2(log.fileno(), 2)
            sys.exit(run(work, log))
    else:
        parser.error("Provide --setup or an existing layout attempt directory")
