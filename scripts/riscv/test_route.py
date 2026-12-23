"""Fast regression checks for route.py. No layout tools or input kits required."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import patch
import fcntl
import json
import sys

import route
import streamout


def marker_report(*rules):
    items = "".join(f"<item><category>{rule}</category></item>" for rule in rules)
    return ("<report-database><generator>klayout_drc.py</generator><top-cell>TinyChip</top-cell>"
            "<categories><category><name>METAL5_ANTENNA</name></category>"
            "<category><name>METAL1.2</name></category></categories>"
            f"<items>{items}</items></report-database>")


def drc_receipt(**fields):
    return dict(report=streamout.REPORT, deckSha256=streamout.HASHES[streamout.DECK], **fields)


class LayoutTest(TestCase):
    log = """worst slack max 2.000
TinyChip violations 0
TinyChip stage timing
worst slack max 0.923
worst slack min 0.001
tns max 0.000
tns min 0.000
TinyChip stage complete
"""

    def test_router_slot_serializes_attempts_and_releases_on_interrupt(self):
        with TemporaryDirectory() as tmp, patch.object(route, "TOOLS", Path(tmp)):
            with (Path(tmp) / "openroad.lock").open("a") as contender:
                with self.assertRaises(KeyboardInterrupt), route.router_slot():
                    with self.assertRaises(BlockingIOError):
                        fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    raise KeyboardInterrupt
                fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_router_exit_137_retains_the_stage_and_memory_diagnostic(self):
        with TemporaryDirectory() as tmp:
            result = {"stages": []}
            command = [sys.executable, "-c", "print('TinyChip stage floorplan'); raise SystemExit(137)"]
            with self.assertRaisesRegex(ValueError, "exit 137.*memory"):
                route.invoke(Path(tmp), command, result)
            self.assertEqual(result["dockerExitCode"], 137)
            self.assertEqual(result["stages"], ["floorplan"])

    def test_extracted_loads_select_only_supported_drivers_once(self):
        verilog = """ CLKBUF_X1 _48770_ (.A(net20934), .Z(_21103_));
 BUF_X2 _51237_ (.A(_20674_), .Z(_22251_));
 DFF_X1 _94865_ (.D(_01626_), .Q(d));
 INV_X2 other (.A(i), .ZN(o));"""
        report = """max slew
_94865_/Q   0.20 0.28 -0.09 (VIOLATED)
max capacitance
_94865_/Q  60.73 146.87 -86.14 (VIOLATED)
_48770_/Z  60.73 62.18 -1.45 (VIOLATED)
_51237_/Z 121.15 122.30 -1.14 (VIOLATED)
other/ZN 100 75 25 (MET)"""
        self.assertEqual(route.load_changes(report, verilog),
                         ["_48770_/Z CLKBUF_X1 CLKBUF_X2", "_51237_/Z BUF_X2 BUF_X4",
                          "_94865_/Q DFF_X1 +BUF_X4"])
        for pin in ("other/ZN", "missing/Z", "_94865_/D", "_48770_/A", "[bad]/Z"):
            with self.subTest(pin=pin), self.assertRaises(ValueError):
                route.load_changes(report + "\n" + pin + " 1 2 -1 (VIOLATED)", verilog)
        with self.assertRaises(ValueError):
            route.load_changes("", verilog)

    def test_separate_fetch_nand_loads_resize_each_output_once(self):
        verilog = """ NAND2_X1 _76607_ (.A1(a), .A2(b), .ZN(y));
 NAND2_X1 _76631_ (.A1(c), .A2(d), .ZN(z));"""
        report = """max slew
_76631_/ZN 0.20 0.20 -0.00 (VIOLATED)
max capacitance
_76631_/ZN 59.36 93.44 -34.08 (VIOLATED)
_76607_/ZN 59.36 72.61 -13.25 (VIOLATED)"""
        self.assertEqual(route.load_changes(report, verilog),
                         ["_76607_/ZN NAND2_X1 NAND2_X2", "_76631_/ZN NAND2_X1 NAND2_X2"])
        for pin, master in (("Z", "NAND2_X1"), ("A1", "NAND2_X1"),
                            ("ZN", "NOR2_X1"), ("ZN", "NAND2_X2")):
            with self.subTest(pin=pin, master=master), self.assertRaisesRegex(
                    ValueError, "unsupported driver"):
                route.load_changes(report.replace("/ZN", "/" + pin),
                                   verilog.replace("NAND2_X1", master))

    def test_feedback_requires_an_audited_source_and_matching_plan(self):
        with TemporaryDirectory() as tmp:
            run = Path(tmp)
            attempt = "a" * 32
            parent = run / "layout" / attempt
            parent.mkdir(parents=True)
            status = parent / "status.json"
            source = dict(status="violations", repairLoads=True, electricalClean=False)
            status.write_text(json.dumps(source))
            (parent / "electrical.rpt").write_text("_48770_/Z 60.73 62.18 -1.45 (VIOLATED)")
            (parent / "routed.v").write_text(" CLKBUF_X1 _48770_ (.A(a), .Z(z));")
            with patch.object(route, "_audit_files", side_effect=ValueError("Changed layout output")):
                with self.assertRaisesRegex(ValueError, "Changed layout output"):
                    route.feedback(run, attempt)
            with patch.object(route, "_audit_files"):
                plan = route.feedback(run, attempt)
                result = dict(attempt="b" * 32, repairLoads=True, feedback=plan)
                route.check_feedback(run, result)
                with self.assertRaises(ValueError):
                    route.check_feedback(run, dict(result, feedback=dict(plan, changes=[])))
                for change in (dict(repairLoads=False), dict(electricalClean=True),
                               dict(feedback=plan), dict(status="failed"), dict(run="other")):
                    status.write_text(json.dumps(dict(source, **change)))
                    with self.subTest(change=change), self.assertRaises(ValueError):
                        route.check_feedback(run, result)
            with self.assertRaises(ValueError):
                route.feedback(run, "../wrong")

    def test_new_overloads_preserve_all_audited_repairs_in_order(self):
        with TemporaryDirectory() as tmp, patch.object(route, "_audit_files") as audit:
            run = Path(tmp)
            first, second, third = ("a" * 32, "b" * 32, "c" * 32)

            def write(attempt, report, verilog, **fields):
                d = run / "layout" / attempt
                d.mkdir(parents=True)
                (d / "electrical.rpt").write_text(report)
                (d / "routed.v").write_text(verilog)
                status = d / "status.json"
                status.write_text(json.dumps(dict(status="violations", repairLoads=True,
                                                  electricalClean=False, **fields)))
                return status

            a = write(first, "_94865_/Q 60.73 146.87 -86.14 (VIOLATED)",
                      " DFF_X1 _94865_ (.D(d), .Q(q));")
            initial = route.feedback(run, first)
            write(second, "_77116_/Z 60.73 78.95 -18.22 (VIOLATED)\n"
                  "_84835_/Z 60.65 71.16 -10.51 (VIOLATED)",
                  " CLKBUF_X1 _77116_ (.A(i), .Z(z));\n BUF_X1 _84835_ (.A(j), .Z(o));",
                  feedback=initial)
            audit.reset_mock()
            plan = route.feedback(run, second)
            self.assertEqual([c.args[1] for c in audit.call_args_list], [second, first])
            self.assertEqual(plan["changes"], ["_94865_/Q DFF_X1 +BUF_X4",
                                               "_77116_/Z CLKBUF_X1 CLKBUF_X2",
                                               "_84835_/Z BUF_X1 BUF_X2"])
            result = dict(attempt=third, repairLoads=True, feedback=plan)
            route.check_feedback(run, result)
            with self.assertRaisesRegex(ValueError, "Changed layout feedback"):
                route.check_feedback(run, dict(result, feedback=dict(plan, changes=plan["changes"][1:])))
            write(third, "_94865_/Q 60.73 146.87 -86.14 (VIOLATED)",
                  " DFF_X1 _94865_ (.D(d), .Q(q));", feedback=plan)
            with self.assertRaisesRegex(ValueError, "Repeated driver repair"):
                route.feedback(run, third)
            a.write_text(a.read_text() + "\n")
            with self.assertRaisesRegex(ValueError, "Changed layout feedback"):
                route.feedback(run, second)
            a.write_text(json.dumps(dict(json.loads(a.read_text()), feedback=plan)))
            with self.assertRaisesRegex(ValueError, "Cyclic layout feedback"):
                route.feedback(run, second)

    def test_reaudit_matches_logged_changes_to_the_repair_plan(self):
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "routed.def").write_text(
                "UNITS DISTANCE MICRONS 2000 ;\nCOMPONENTS 1 ;\n"
                "- _48770_ CLKBUF_X2 + PLACED ( 100 100 ) N ;\nEND COMPONENTS\n")
            for name in ("routed.spef", "routed.v", "version.txt", "hold.rpt", "setup.rpt"):
                (work / name).write_text("slack (MET)\n")
            for name in ("electrical.rpt", "constraints.rpt"):
                (work / name).touch()
            change = "_48770_/Z CLKBUF_X1 CLKBUF_X2"
            stages = "".join(f"TinyChip stage {s}\n" for s in route.STAGES[:-2])
            log = work / "route.log"
            log.write_text(stages + f"TinyChip change {change}\n" + self.log)
            result = dict(stages=route.STAGES, density=route.density(work / "routed.def"),
                          feedback=dict(changes=[change]))
            route.collect(work, result)
            route.check_measurements(work, result)
            for edits in ([], [change, change], [change.replace("X2", "X3")]):
                log.write_text(stages + "".join(f"TinyChip change {c}\n" for c in edits) + self.log)
                with self.subTest(edits=edits), self.assertRaisesRegex(ValueError, "driver changes"):
                    route.check_measurements(work, result)

    def test_use_extracted_timing_and_both_rule_checks(self):
        data = dict(route.metrics(self.log), constraintsClean=True, electricalClean=True,
                    drc={"status": "passed"})
        self.assertEqual(data["setupNs"], 0.923)
        self.assertTrue(route.clean(data))
        for field, value in (("holdNs", -0.001), ("setupNs", -0.02), ("holdTns", -2.1),
                             ("violations", 1), ("electricalClean", False),
                             ("constraintsClean", False), ("drc", {"status": "failed"})):
            with self.subTest(field=field):
                self.assertFalse(route.clean({**data, field: value}))

    def test_missing_or_ambiguous_checks(self):
        for invalid in ("", self.log.replace("0.001", "nan"), self.log + "tns min 0.0\n",
                        self.log.replace("violations 0", "violations -1"), self.log.split("tns")[0]):
            with self.assertRaises(ValueError):
                route.metrics(invalid)

    def test_cell_origins_exclude_fill_and_taps(self):
        with TemporaryDirectory() as tmp:
            source = Path(tmp) / "routed.def"
            source.write_text("""UNITS DISTANCE MICRONS 2000 ;
COMPONENTS 4 ;
- F0 FILLCELL_X1 + PLACED ( 100 200 ) N ;
- T1 TAPCELL_X1 + FIXED ( 900 50000 ) S ;
    - FF0 DFF_X1 + SOURCE DIST + PLACED ( 999800 999000 ) FS ;
- FF1 DFF_X1 + PLACED ( 100 100 ) N ;
END COMPONENTS
""")
            bins = route.density(source)
            self.assertEqual((sum(bins), bins[31], bins[31 * 32]), (2, 1, 1))
            source.write_text(source.read_text().replace("COMPONENTS 4", "COMPONENTS 5"))
            with self.assertRaises(ValueError):
                route.density(source)

    def test_antenna_markers_cannot_be_hidden_by_zero_router_violations(self):
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            report = work / "TinyChip.lyrdb"
            report.write_text(marker_report(*(["METAL5_ANTENNA"] * 13)))
            drc = drc_receipt(status="failed", violations=13, rules={"METAL5_ANTENNA": 13},
                              reportSha256=route.sha(report))
            route.check_drc(work, drc)
            for change in (dict(status="passed", violations=0), dict(violations=1),
                           dict(rules={"short": -1, "METAL5_ANTENNA": 14})):
                with self.assertRaises(ValueError):
                    route.check_drc(work, {**drc, **change})
            report.write_text("")
            with self.assertRaises(ValueError):
                route.check_drc(work, drc)

    def test_gds_export_alone_cannot_pass_drc(self):
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            for status, issue in (("error", "could not finish"), ("unrun", "did not run")):
                with self.subTest(status=status), self.assertRaisesRegex(
                        ValueError, f"GDS export passed. KLayout DRC {issue}"):
                    route.check_drc(work, dict(status=status, violations=None))
            report = work / "TinyChip.lyrdb"
            drc = drc_receipt(status="passed", rules={}, violations=0)
            with self.assertRaisesRegex(ValueError, "Incomplete research DRC"):
                route.check_drc(work, drc)
            report.touch()
            with self.assertRaisesRegex(ValueError, "Incomplete research DRC"):
                route.check_drc(work, dict(drc, reportSha256=route.sha(report)))
            report.write_text(marker_report())
            route.check_drc(work, dict(drc, reportSha256=route.sha(report)))

    def test_drc_recounts_markers_even_with_a_matching_report_digest(self):
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            report = work / streamout.REPORT
            report.write_text(marker_report("'METAL1.2'"))
            drc = drc_receipt(status="failed", rules={"METAL1.2": 1}, violations=1,
                              reportSha256=route.sha(report))
            route.check_drc(work, drc)
            for change in (dict(status="passed", rules={}, violations=0),
                           dict(rules={"METAL5_ANTENNA": 1}), dict(report="other.lyrdb"),
                           dict(deckSha256="0" * 64)):
                with self.subTest(change=change), self.assertRaises(ValueError):
                    route.check_drc(work, {**drc, **change})
            for invalid in ("truncated", marker_report().replace("TinyChip", "Other"),
                            marker_report("unknown"), marker_report().replace("<items></items>", "")):
                report.write_text(invalid)
                with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                    route.check_drc(work, drc_receipt(status="passed", rules={}, violations=0,
                                                      reportSha256=route.sha(report)))

    def test_only_intentional_clock_outputs_can_be_open(self):
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / route.NETLIST).write_text(""" CLKBUF_X3 clkload13 (.A(clknet_42_clock));
 INV_X1 clkload1 (.A(clknet_leaf_21_clock));
 INV_X1 clkload2 (.A(data));
 INV_X1 clkload3 (.ZN(clknet_leaf_21_clock));
 DFF_X1 clkload4 (.A(clknet_leaf_21_clock));
 INV_X1 actual (.A(clknet_leaf_21_clock));
 INV_X8 clkload98 (.A(clknet_7_115__leaf_clock));
""")
            lint = route.clock_loads(work).read_text().splitlines()
            self.assertEqual([entry.split()[-1] for entry in lint[1:]], ["1", "2", "7"])

    def test_gate_replay_cannot_ignore_a_retirement_or_a_fault(self):
        with TemporaryDirectory() as tmp:
            p = Path(tmp)
            (p / "samples.txt").write_text("1 0 0\n2 1 0\n3 0 1\n")
            for row in ("1 1 0\n2 1 0\n3 0 1\n", "1 0 0\n2 1 0\n3 0 0\n", "1 0 0\n2 1 0\n"):
                (p / "mapped.txt").write_text(row)
                with self.assertRaises(ValueError):
                    route.compare_samples(p)

    def test_failed_retry_preserves_last_layout(self):
        with TemporaryDirectory() as tmp, patch.object(route, "inputs", side_effect=ValueError("stale RTL")):
            run = Path(tmp) / ("a" * 32)
            path = run / "layout"
            path.mkdir(parents=True)
            latest = path / "latest"
            latest.write_text("b" * 32)
            attempt = "c" * 32
            self.assertFalse(route.route(run, attempt))
            report = json.loads((path / attempt / "status.json").read_text())
            self.assertEqual(report["status"], "failed")
            self.assertIs(report["signoff"], False)
            self.assertEqual(latest.read_text(), "b" * 32)
            with self.assertRaises(FileExistsError):
                route.route(run, attempt)
            with self.assertRaises(ValueError):
                route.route(run, "../other")


if __name__ == "__main__":
    main()
