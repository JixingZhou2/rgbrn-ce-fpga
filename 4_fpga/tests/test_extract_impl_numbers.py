#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tests of 4_fpga/extract_impl_numbers.py on scrubbed excerpts of the Vivado reports of the
PS-free ZCU102 build (fixtures/).  No Vivado, no board.

    python -B 4_fpga/tests/test_extract_impl_numbers.py

The expected numbers are the ones printed in the fixture files (routed design, Vivado 2025.2).
"""
from __future__ import annotations

import csv
import io
import re
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import extract_impl_numbers as ein  # noqa: E402

FIX = HERE / "fixtures"


def rows_of(name: str, depth: int = 2):
    return ein.extract(FIX / name, depth)


def lookup(rows, section, item, metric):
    for r in rows:
        if r[2] == section and r[3] == item and r[4] == metric:
            return r[5]
    raise KeyError((section, item, metric))


class UtilizationTests(unittest.TestCase):
    def setUp(self):
        self.rows = rows_of("utilization_excerpt.rpt.txt")

    def test_kind_and_meta(self):
        self.assertEqual({r[1] for r in self.rows}, {"utilization"})
        meta = {r[4]: r[5] for r in self.rows if r[2] == "meta"}
        self.assertEqual(meta["device"], "xczu9eg-ffvb1156-2-e")
        self.assertEqual(meta["design_state"], "Routed")
        self.assertTrue(meta["tool_version"].startswith("Vivado v.2025.2"))

    def test_clb_logic(self):
        self.assertEqual(lookup(self.rows, "CLB Logic", "CLB LUTs", "used"), "217928")
        self.assertEqual(lookup(self.rows, "CLB Logic", "CLB LUTs", "available"), "274080")
        self.assertEqual(lookup(self.rows, "CLB Logic", "CLB LUTs", "util_percent"), "79.51")
        self.assertEqual(lookup(self.rows, "CLB Logic", "CLB LUTs > LUT as Memory > LUT as Shift Register", "used"), "5043")
        self.assertEqual(lookup(self.rows, "CLB Logic", "CLB Registers", "used"), "218881")

    def test_memory_and_dsp(self):
        self.assertEqual(lookup(self.rows, "BLOCKRAM", "Block RAM Tile", "used"), "689.5")
        self.assertEqual(lookup(self.rows, "BLOCKRAM", "Block RAM Tile > RAMB36/FIFO*", "used"), "146")
        self.assertEqual(lookup(self.rows, "BLOCKRAM", "Block RAM Tile > RAMB18", "used"), "1087")
        self.assertEqual(lookup(self.rows, "ARITHMETIC", "DSPs", "used"), "1731")

    def test_register_type_table_is_skipped(self):
        self.assertFalse([r for r in self.rows if r[2] == "Summary of Registers by Type"])


class HierarchyTests(unittest.TestCase):
    def test_depth_filter(self):
        shallow = rows_of("utilization_hier_excerpt.rpt.txt", depth=1)
        deep = rows_of("utilization_hier_excerpt.rpt.txt", depth=3)
        items1 = {r[3] for r in shallow if r[2] != "meta"}
        items3 = {r[3] for r in deep if r[2] != "meta"}
        self.assertIn("system_wrapper", items1)
        self.assertIn("system_wrapper/system_i", items1)
        self.assertNotIn("system_wrapper/system_i/axi_dma_0", items1)
        self.assertIn("system_wrapper/system_i/axi_dma_0", items3)
        self.assertEqual(lookup(deep, "Utilization by Hierarchy", "system_wrapper", "total_luts"), "217928")
        self.assertEqual(lookup(deep, "Utilization by Hierarchy", "system_wrapper/system_i/axi_dma_0", "ramb36"), "2")
        self.assertEqual(lookup(deep, "Utilization by Hierarchy", "system_wrapper/system_i/axi_dma_0", "module"), "system_axi_dma_0_0")


class TimingTests(unittest.TestCase):
    def setUp(self):
        self.rows = rows_of("timing_summary_excerpt.rpt.txt")

    def test_design_summary(self):
        g = lambda m: lookup(self.rows, "Design Timing Summary", "all clocks", m)
        self.assertEqual(g("wns_ns"), "0.096")
        self.assertEqual(g("whs_ns"), "0.010")
        self.assertEqual(g("tns_ns"), "0.000")
        self.assertEqual(g("tns_failing_endpoints"), "0")
        self.assertEqual(g("tns_total_endpoints"), "843048")
        self.assertEqual(g("wpws_ns"), "0.500")

    def test_clock_domains(self):
        self.assertEqual(lookup(self.rows, "Clock Summary", "clk_out2_system_clk_wiz_0_0", "frequency_mhz"), "200.020")
        self.assertEqual(lookup(self.rows, "Intra Clock Table", "clk_out2_system_clk_wiz_0_0", "wns_ns"), "0.096")
        self.assertEqual(lookup(self.rows, "Intra Clock Table", "clk_out1_system_clk_wiz_0_0", "wns_ns"), "1.544")
        self.assertEqual(lookup(self.rows, "Inter Clock Table",
                                "clk_out2_system_clk_wiz_0_0 -> clk_out1_system_clk_wiz_0_0", "wns_ns"), "2.264")

    def test_clock_without_setup_paths_has_no_wns(self):
        with self.assertRaises(KeyError):
            lookup(self.rows, "Intra Clock Table", "user_si570_sysclk_clk_p", "wns_ns")
        self.assertEqual(lookup(self.rows, "Intra Clock Table", "user_si570_sysclk_clk_p", "wpws_ns"), "0.500")


class PowerTests(unittest.TestCase):
    def setUp(self):
        self.rows = rows_of("power_report.rpt.txt")

    def test_summary(self):
        self.assertEqual(lookup(self.rows, "Summary", "Total On-Chip Power (W)", "value"), "4.894")
        self.assertEqual(lookup(self.rows, "Summary", "Dynamic (W)", "value"), "4.219")
        self.assertEqual(lookup(self.rows, "Summary", "Device Static (W)", "value"), "0.675")
        self.assertEqual(lookup(self.rows, "Summary", "Confidence Level", "value"), "Medium")

    def test_components_and_hierarchy(self):
        self.assertEqual(lookup(self.rows, "On-Chip Components", "DSPs", "power_w"), "0.672")
        self.assertEqual(lookup(self.rows, "On-Chip Components", "DSPs", "used"), "1731")
        self.assertEqual(lookup(self.rows, "By Hierarchy", "system_wrapper/system_i/openofdm_rx_0", "power_w"), "3.936")
        # depth 3 and deeper is not kept with the default --hier-depth 2
        self.assertFalse([r for r in self.rows if r[2] == "By Hierarchy" and r[3].count("/") > 2])


class PrivacyAndCliTests(unittest.TestCase):
    def test_fixture_headers_contain_host_and_command_lines_but_output_does_not(self):
        src = (FIX / "utilization_excerpt.rpt.txt").read_text(encoding="utf-8")
        self.assertRegex(src, r"\|\s*Host\s*:")
        self.assertRegex(src, r"\|\s*Command\s*:")
        rows = rows_of("utilization_excerpt.rpt.txt")
        text = "\n".join(",".join(r) for r in rows)
        self.assertNotRegex(text, r"Host|Command|<HOST>|<WS>|[A-Za-z]:[\\/]")

    def test_output_with_a_drive_path_is_refused(self):
        with self.assertRaises(ein.ReportError):
            ein.check_clean("a,b\nC:\\work\\x,1\n", "x.csv")

    def test_cli_writes_long_and_summary_csv(self):
        with tempfile.TemporaryDirectory() as d:
            out, summ, js = Path(d, "long.csv"), Path(d, "sum.csv"), Path(d, "sum.json")
            rc = ein.main([str(FIX), "--out", str(out), "--summary", str(summ), "--json", str(js),
                           "--label", "fixture", "--quiet"])
            self.assertEqual(rc, 0)
            long_rows = list(csv.DictReader(io.StringIO(out.read_text(encoding="utf-8"))))
            self.assertEqual(set(long_rows[0]), {"source", "kind", "section", "item", "metric", "value"})
            s = list(csv.DictReader(io.StringIO(summ.read_text(encoding="utf-8"))))
            self.assertEqual(len(s), 1)
            s = s[0]
            self.assertEqual((s["label"], s["lut"], s["ff"], s["dsp"], s["ramb36"], s["ramb18"]),
                             ("fixture", "217928", "218881", "1731", "146", "1087"))
            self.assertEqual((s["wns_ns"], s["whs_ns"]), ("0.096", "0.010"))
            self.assertEqual((s["wns_clk_200mhz_ns"], s["wns_clk_100mhz_ns"]), ("0.096", "1.544"))
            self.assertEqual((s["power_total_w"], s["power_dynamic_w"], s["power_static_w"]), ("4.894", "4.219", "0.675"))
            self.assertTrue(js.is_file())
            # byte-identical second run
            out2 = Path(d, "long2.csv")
            ein.main([str(FIX), "--out", str(out2), "--quiet"])
            self.assertEqual(out.read_bytes(), out2.read_bytes())

    def test_unrecognised_file_is_an_error(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d, "x.rpt")
            f.write_text("hello\n", encoding="utf-8")
            self.assertEqual(ein.main([str(f), "--quiet"]), 2)
            self.assertEqual(ein.main([d, "--quiet"]), 2)

    def test_fixtures_are_free_of_private_strings(self):
        # the scrub tool of this repository is the reference check (tools/scrub_paths.py --check)
        tools = HERE.parents[1] / "tools"
        if not (tools / "scrub_paths.py").is_file():
            self.skipTest("tools/scrub_paths.py not present")
        sys.path.insert(0, str(tools))
        import scrub_paths as sp
        scr = sp.Scrubber()
        for f in sorted(FIX.glob("*.txt")):
            self.assertEqual(scr.find_violations(f.read_text(encoding="utf-8")), [], f.name)


if __name__ == "__main__":
    unittest.main(verbosity=2)
