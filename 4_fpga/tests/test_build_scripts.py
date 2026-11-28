#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Static checks of the PS-free board build scripts (no Vivado, no board, nothing is built).

    python -B 4_fpga/tests/test_build_scripts.py

* every Tcl script of board_zcu102/{build,sim} is syntactically complete (braces, brackets and
  quotes balance; checked with the Tcl interpreter embedded in Python's tkinter when available)
* the Tcl scripts hold no absolute workstation path and no interpreter default (CF_PYTHON pattern)
* the PS-free scripts read the weight images from inside this repository
* the helper Python scripts compile
* on Windows: the PowerShell wrappers parse, and `-DryRun` prints the documented command line
  without creating any directory
"""
from __future__ import annotations

import os
import py_compile
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
FPGA = HERE.parent
REPO = FPGA.parent
HW = REPO / "hardware" / "openwifi-hw-cf2r2"
BZ = HW / "ip" / "openofdm_rx" / "board_zcu102"
TCL_FILES = sorted(list((BZ / "build").glob("*.tcl")) + list((BZ / "sim").glob("*.tcl")))
PS_FILES = [FPGA / "rebuild_board_psfree.ps1", FPGA / "rebuild_board_psfree_mixed.ps1"]
JTAG_TCL = [BZ / "build" / "build_zcu102_jtag.tcl", BZ / "build" / "build_zcu102_jtag_mixed_20261124.tcl"]


def tcl_complete(text: str):
    try:
        import tkinter
    except ImportError:
        return None
    t = tkinter.Tcl()
    t.setvar("script_text", text)
    return t.eval("info complete $script_text") == "1"


class TclTests(unittest.TestCase):
    def test_files_present(self):
        names = {p.name for p in TCL_FILES}
        for n in ("build_zcu102.tcl", "build_zcu102_jtag.tcl", "build_zcu102_jtag_mixed_20261124.tcl",
                  "ce_analysis.tcl", "ce_analysis2.tcl", "mk_sys_sim.tcl"):
            self.assertIn(n, names)

    def test_syntax_complete(self):
        for f in TCL_FILES:
            ok = tcl_complete(f.read_text(encoding="utf-8"))
            if ok is None:
                self.skipTest("tkinter (embedded Tcl) not available")
            self.assertTrue(ok, "%s: unbalanced braces/brackets/quotes" % f.name)

    def test_no_absolute_workstation_paths(self):
        pat = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z]:[\\/]")
        generic = re.compile(r"(?i)^[a-z]:[\\/](xilinx|program files|python3\d+|windows)")
        for f in TCL_FILES:
            for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
                for m in pat.finditer(line):
                    self.assertTrue(generic.match(line[m.start():]), "%s:%d absolute path: %s" % (f.name, n, line.strip()))

    def test_python_comes_from_cf_python(self):
        for f in TCL_FILES:
            text = f.read_text(encoding="utf-8")
            self.assertNotRegex(text, r"python\.exe\}?", f.name)
            if "cf2_board_sources.py" in text or "board_clock_profile.py" in text:
                self.assertIn("CF_PYTHON", text, f.name)

    def test_jtag_scripts_use_repository_weight_directories(self):
        v3 = JTAG_TCL[0].read_text(encoding="utf-8")
        mixed = JTAG_TCL[1].read_text(encoding="utf-8")
        for text in (v3, mixed):
            self.assertIn("set V3DIR [file normalize [file join $CF model params_v3]]", text)
            self.assertNotIn("verification", text.replace("verification run directory", ""))
        self.assertIn("set MIXEDDIR [file normalize [file join $CF model params_mixed_af]]", mixed)
        for d in ("params_v3", "params_mixed_af"):
            mems = sorted(p.name for p in (HW / "channel_first" / "model" / d).glob("*.mem"))
            self.assertEqual(mems, ["bnn_affine.mem", "bnn_fp_layers.mem", "bnn_rprelu.mem",
                                    "bnn_rsign.mem", "bnn_snr.mem", "bnn_weights.mem"], d)

    def test_jtag_scripts_keep_documented_options_and_markers(self):
        for f in JTAG_TCL:
            text = f.read_text(encoding="utf-8")
            for opt in ("-stage", "-variant", "-ce-mhz", "-weights", "-project", "-out", "-jobs"):
                self.assertIn(opt, text, f.name)
            for marker in ("JTAG-BD-VALID", "JTAG-BOARD-PREPARED", "JTAG-BOARD-SYNTHESIZED", "JTAG-BOARD-DONE"):
                self.assertIn(marker, text, f.name)


class PythonTests(unittest.TestCase):
    def test_python_helpers_compile(self):
        files = [FPGA / "extract_impl_numbers.py", BZ / "sim" / "cmp_board.py", BZ / "sim" / "sys_xcheck.py"]
        with tempfile.TemporaryDirectory() as d:
            for i, f in enumerate(files):
                py_compile.compile(str(f), cfile=str(Path(d, "%d.pyc" % i)), doraise=True)


class SpdxTests(unittest.TestCase):
    """Check C21: every .v/.sv/.vh under ip/openofdm_rx has an SPDX line or a NOTICE/LICENSE above it."""

    def test_every_rtl_file_is_covered(self):
        root = HW / "ip" / "openofdm_rx"
        uncovered = []
        for f in sorted(root.rglob("*")):
            if f.suffix.lower() not in (".v", ".sv", ".vh", ".svh"):
                continue
            head = f.read_bytes()[:600].decode("utf-8", errors="replace")
            if "SPDX-License-Identifier" in head:
                continue
            d, covered = f.parent, False
            while True:
                if (d / "NOTICE").is_file() or (d / "LICENSE").is_file() or (d / "LICENSE.txt").is_file():
                    covered = True
                    break
                if d == root.parent:
                    break
                d = d.parent
            if not covered:
                uncovered.append(str(f.relative_to(root)))
        self.assertEqual(uncovered, [])


@unittest.skipUnless(os.name == "nt", "PowerShell wrappers are tested on Windows only")
class PowerShellTests(unittest.TestCase):
    @staticmethod
    def ps(command: str):
        return subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                               "-Command", command], capture_output=True, text=True, timeout=120)

    def test_parse(self):
        for f in PS_FILES + sorted(FPGA.glob("rebuild_*.ps1")):
            cmd = ("$e=$null;$t=$null;[void][System.Management.Automation.Language.Parser]::ParseFile('%s',[ref]$t,[ref]$e);"
                   "if($e.Count){$e|%%{$_.Message};exit 1}" % str(f).replace("'", "''"))
            r = self.ps(cmd)
            self.assertEqual(r.returncode, 0, "%s: %s" % (f.name, r.stdout + r.stderr))

    def test_dry_run_prints_documented_command_and_creates_nothing(self):
        results = HW / "results"
        before = results.exists()
        for script, extra in (("rebuild_board_psfree.ps1", ""), ("rebuild_board_psfree_mixed.ps1", "")):
            r = self.ps("& '%s' -Stage bd -DryRun -Stamp unittest %s" % (str(FPGA / script), extra))
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            out = r.stdout
            self.assertIn("-tclargs -stage bd -variant full", out)
            self.assertIn("-ce-mhz 200 -jobs 4", out)
            self.assertIn("JTAG-BD-VALID", out)
            self.assertIn("jt_full", out.replace("jt_full_mixed", "jt_full"))
        r = self.ps("& '%s' -Stage route -DryRun -Stamp unittest" % str(FPGA / "rebuild_board_psfree_mixed.ps1"))
        self.assertIn("-weights mixed", r.stdout)
        self.assertIn("build_zcu102_jtag_mixed_20261124.tcl", r.stdout)
        self.assertIn("WNS -0.172 ns", r.stdout)            # recorded run of this flow: setup timing not met
        self.assertIn("WNS 0.000 ns", r.stdout)             # timing-closed implementation of the same design
        self.assertIn("6_experiments/timing_closure", r.stdout)
        self.assertEqual(results.exists(), before)
        self.assertFalse((HW / "channel_first" / "jt_full_unittest").exists())

    def test_existing_output_directory_is_refused(self):
        with tempfile.TemporaryDirectory(dir=str(HW)) as d:
            r = self.ps("& '%s' -DryRun -Project '%s'" % (str(FPGA / "rebuild_board_psfree.ps1"), d))
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("Refusing to overwrite", r.stdout + r.stderr)

    def test_directory_outside_the_hardware_tree_is_refused(self):
        r = self.ps("& '%s' -DryRun -Out '%s'" % (str(FPGA / "rebuild_board_psfree.ps1"),
                                                 str(Path(tempfile.gettempdir()) / "psfree_outside_unittest")))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("must be inside", r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
