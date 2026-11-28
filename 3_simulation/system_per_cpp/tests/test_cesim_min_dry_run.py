"""Dry-run test of the trimmed simulator tree (no Vivado, no XSim, no network).

It proves, by static analysis and by running the backend's complete `prepare` step against a throw-away copy
of cesim_min, that every file the C++-in-RTL PER backend opens is either shipped in cesim_min or is one of the
two declared classes of files that Vivado generates (IP simulation wrappers, Viterbi netlist) or provides
(glbl.v, xsim.ini, busdef).

    python -B -m unittest discover -s 3_simulation/system_per_cpp/tests -v
"""
from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _fixture as fx  # noqa: E402

backend, check_tree, ROOT = fx.backend, fx.check_tree, fx.ROOT
DRIVE_PATH = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z]:[\\/]")


class StaticTreeTests(unittest.TestCase):
    def test_backend_constants_point_into_the_trimmed_tree(self):
        self.assertEqual(backend.TREE, ROOT / "cesim_min")
        for path in (backend.TREE, backend.RTL, backend.TEMPLATE, backend.DEFAULT_WEIGHTS):
            self.assertTrue(path.exists(), path)
        self.assertEqual(backend.RTL, backend.TREE / "ip/openofdm_rx/verilog")

    def test_every_file_the_backend_opens_is_shipped_or_declared_generated(self):
        report = check_tree.analyse(backend.TREE)
        self.assertEqual(report["missing"], [], "files the backend opens but the tree lacks")
        self.assertEqual(report["counts"]["generated"], 8)
        self.assertEqual(report["counts"]["external"], 1)
        self.assertEqual(report["unreferenced_rtl"], [], "RTL shipped but neither compiled nor included")

    def test_generated_wrappers_are_the_eight_ip_definitions(self):
        report = check_tree.analyse(backend.TREE)
        expected = {"atan_lut", "complex_multiplier", "deinter_lut", "div_for_rotafft", "div_gen_csi_over_nova",
                    "div_gen_div_gen_0_0", "rot_lut", "xfft_v9"}
        self.assertEqual({Path(p).stem for p in report["generated"]}, expected)
        for rel in report["generated"]:
            wrapper = backend.TREE / rel
            self.assertTrue((wrapper.parent.parent / (wrapper.stem + ".xci")).is_file(), rel)

    def test_compile_lists_use_only_relative_or_tokenised_paths(self):
        for path in sorted((backend.TEMPLATE).iterdir()):
            if path.suffix in (".prj", ".bat"):
                text = path.read_text(encoding="utf-8")
                self.assertIsNone(DRIVE_PATH.search(text), path.name)
        prj = (backend.TEMPLATE / "dot11_tb_vlog.prj").read_text(encoding="utf-8")
        self.assertIn("@VIVADO@", prj)
        self.assertIn("@VITERBI_FUNCSIM@", prj)

    def test_template_command_lines_parse_with_the_backend_helpers(self):
        for tool, name in (("xvlog", "compile.bat"), ("xvhdl", "compile.bat"), ("xelab", "elaborate.bat")):
            args = backend._tool_args(backend.TEMPLATE / name, tool)
            self.assertTrue(args, tool)
            self.assertNotIn("--incr", args)
        elaborate = backend._tool_args(backend.TEMPLATE / "elaborate.bat", "xelab")
        for flag in ("-sv_root", "--snapshot", "--debug", "-sv_lib"):
            self.assertIn(flag, elaborate)

    def test_shipped_files_match_the_trim_manifest(self):
        manifest = json.loads((backend.TREE / "trim_manifest.json").read_text(encoding="utf-8"))
        import hashlib
        bad = []
        for row in manifest["files"]:
            data = (backend.TREE / row["path"]).read_bytes()
            if hashlib.sha256(data).hexdigest() != row["sha256"]:
                bad.append(row["path"])
        self.assertEqual(bad, [])
        shipped = {p.relative_to(backend.TREE).as_posix() for p in backend.TREE.rglob("*")
                   if p.is_file() and "__pycache__" not in p.parts
                   and p.relative_to(backend.TREE).parts[0] != "tools" and not p.name.lower().startswith(("readme", "notice"))}
        listed = {r["path"] for r in manifest["files"]}
        allowed_extra = {"trim_manifest.json"}
        generated_or_local = {p for p in shipped - listed if p.startswith(("ip_sim_generated", "viterbi_v7_0_funcsim"))
                              or "/sim/" in p or p.endswith((".dcp", ".mif"))}
        self.assertEqual(sorted(shipped - listed - allowed_extra - generated_or_local), [])


class PrepareBackendDryRunTests(unittest.TestCase):
    """Run backend.prepare_backend on a copy of the tree with a fake Vivado: every copy/rewrite step executes."""

    def _prepare(self, env, estimator):
        run = env.tmp / ("run_" + estimator)
        manifest = backend.prepare_backend(run, vivado=env.vivado, estimator=estimator)
        return run, manifest

    def test_prepare_cpp_estimator(self):
        with fx.dry_environment() as env:
            run, manifest = self._prepare(env, "cpp")
            self.assertEqual(manifest["status"], "prepared")
            self.assertTrue(manifest["weights_used"])
            self.assertEqual(manifest["configuration"]["CE_EN"], 1)
            for tool in ("xvlog", "xvhdl", "xelab"):
                self.assertTrue(manifest["commands"][tool], tool)
            xelab = manifest["commands"]["xelab"]
            self.assertEqual(xelab[xelab.index("-sv_root") + 1], (run / "source" / "ce_dpi").as_posix())
            self.assertEqual(xelab[xelab.index("--debug") + 1], "off")
            private = run / "source" / "verilog"
            tb = (private / "dot11_tb.v").read_text(encoding="utf-8")
            self.assertIn("SYSTEM_CASE_COMPLETE", tb)
            self.assertIn("backend_trial_reset", tb)
            self.assertIn("SYSTEM_ESTIMATOR cpp CE_EN=1 HT_KEEP=1", tb)
            self.assertIn("experiment_mode", (private / "ce_core_dpi.sv").read_text(encoding="utf-8"))
            self.assertIn('`define SAMPLE_FILE "board_stim.txt"', (private / "openofdm_rx_pre_def.v").read_text())
            self.assertIn("`define CE_EN_VAL 1", (private / "cosim_defs.v").read_text())
            for name in ("ce_core.h", "ce_core_model.cpp", "ce_core_dpi.cpp", "ce_core_weights_s16mr_pc.h"):
                self.assertTrue((run / "source" / "ce_dpi" / name).is_file(), name)
            self.assertTrue((run / "work" / "xsim.ini").is_file())
            self.assertEqual({p.name for p in (run / "work").glob("*.mif")},
                             {"atan_lut.mif", "deinter_lut.mif", "rot_lut.mif"})
            self._assert_closed(run, manifest, env)

    def test_prepare_original_openwifi_estimator(self):
        with fx.dry_environment() as env:
            run, manifest = self._prepare(env, "original_openwifi")
            private = run / "source" / "verilog"
            defines = (private / "cosim_defs.v").read_text()
            self.assertIn("`define CE_EN_VAL 0", defines)
            self.assertNotIn("`define CE_NN_ON", defines)
            xelab = manifest["commands"]["xelab"]
            self.assertNotIn("-sv_lib", xelab)
            self.assertNotIn("-sv_root", xelab)
            self.assertFalse(manifest["weights_used"])
            self._assert_closed(run, manifest, env)

    def test_window_guard_applies_to_both_prepared_snapshots(self):
        """The campaigns patch every prepared backend with the reviewed window guard; it refuses any other
        sync_long.v, so this also proves the shipped receiver sources are the reviewed bytes."""
        from scripts import system_error_window_guard as guard
        with fx.dry_environment() as env:
            for estimator in ("cpp", "original_openwifi"):
                run, _manifest = self._prepare(env, estimator)
                receipt = guard.apply_guard(run)
                self.assertEqual({Path(r["path"]).name for r in receipt["patched_files"]}, {"sync_long.v", "dot11_tb.v"})
                saved = json.loads((run / "backend.json").read_text(encoding="utf-8"))
                self.assertTrue(saved["configuration"]["four_state_fft_ltf_checks"])

    def _assert_closed(self, run, manifest, env):
        """Every path in the generated compile lists exists and lies inside the run directory or the Vivado dir."""
        allowed = (str(run.resolve()).lower().replace("\\", "/"), str(env.vivado.resolve()).lower().replace("\\", "/"))
        for name in ("dot11_tb_vlog.prj", "dot11_tb_vhdl.prj"):
            text = "\n".join(line for line in (run / "work" / name).read_text(encoding="utf-8").splitlines()
                             if not line.lstrip().startswith("#"))       # comment lines may mention the tokens
            self.assertNotIn("@VIVADO@", text)
            self.assertNotIn("@VITERBI_FUNCSIM@", text)
            for token in re.findall(r'"([^"\r\n]+)"', text):
                posix = token.replace("\\", "/")
                self.assertTrue(Path(token).exists(), token)
                self.assertTrue(posix.lower().startswith(allowed), "outside run directory: " + token)
        for row in manifest["dependencies"]:
            self.assertTrue(Path(row["used"]).exists(), row)
        outside_tree = [r for r in manifest["sources"] if not str(Path(r["source"]).resolve()).startswith(str(env.tree))]
        self.assertEqual(outside_tree, [], "a snapshot source was read from outside the trimmed tree")

    def test_prepare_refuses_when_generated_wrappers_are_missing(self):
        with fx.dry_environment(with_generated=False) as env:
            with self.assertRaises(FileNotFoundError) as caught:
                backend.prepare_backend(env.tmp / "run_missing", vivado=env.vivado, estimator="cpp")
            self.assertRegex(str(caught.exception).replace("\\", "/"), r"/(sim|cesim_min)/|viterbi")


if __name__ == "__main__":
    unittest.main()
