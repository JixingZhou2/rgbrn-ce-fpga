"""The campaign recipes hash-freeze a list of repository-relative software files; all of them must exist here.

The three `prepare_*_campaign` scripts bind `ROOT/<name>` for every name returned by their `_sources()`;
`ROOT` is 3_simulation/system_per_cpp, which therefore bundles `scripts/`, `paper_experiments/` and (through
cesim_min) the C++ channel-estimator model.  Static test, nothing is executed beyond importing the modules.
"""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _fixture as fx  # noqa: E402

ROOT = fx.ROOT
FAMILIES = ("prepare_tgnb_system_campaign", "prepare_tgnb_mcs3_system_campaign",
            "prepare_tgnb_mcs3_dense_system_campaign")


class FrozenSourceTests(unittest.TestCase):
    def test_every_frozen_software_name_resolves(self):
        import importlib
        missing = []
        for family in FAMILIES:
            module = importlib.import_module("scripts." + family)
            for name in module._sources():
                if not (ROOT / name).is_file():
                    missing.append((family, name))
        self.assertEqual(missing, [])

    def test_control_scripts_launch_the_bundled_runners(self):
        for script, runner in (("control_tgnb_system_campaign.ps1", "run_tgnb_system_campaign.py"),
                               ("control_tgnb_mcs3_system_campaign.ps1", "run_tgnb_mcs3_system_campaign.py"),
                               ("control_tgnb_mcs3_dense_system_campaign.ps1", "run_tgnb_mcs3_dense_system_campaign.py")):
            text = (ROOT / "scripts" / script).read_text(encoding="utf-8")
            self.assertIn("scripts/" + runner, text)
            self.assertTrue((ROOT / "scripts" / runner).is_file())
            self.assertIn("Split-Path -Parent $PSScriptRoot", text)       # repoRoot = system_per_cpp

    def test_no_workstation_literals_remain(self):
        bad = []
        pattern = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z]:[\\/](?!Xilinx|Program Files|Python3|Windows)|<(?:WS|ABS|USER|HOST|AMD_TOOLS|VIVADO_ROOT|MATLAB_ROOT|PYTHON)>")
        for path in sorted(ROOT.rglob("*")):
            # results/ and work/ are the git-ignored run folders (their manifests record the user's own paths)
            if path.is_file() and path.suffix in (".py", ".ps1", ".m", ".cpp", ".h", ".json", ".md", ".txt") \
                    and "__pycache__" not in path.parts and path.relative_to(ROOT).parts[0] not in ("results", "work"):
                text = path.read_text(encoding="utf-8", errors="replace")
                for number, line in enumerate(text.splitlines(), 1):
                    if pattern.search(line) and "re.compile" not in line and "DRIVE_PATH" not in line and "pattern" not in line:
                        bad.append("%s:%d" % (path.relative_to(ROOT).as_posix(), number))
        self.assertEqual(bad, [])

    def test_backend_defaults_do_not_depend_on_a_workstation(self):
        text = (ROOT / "scripts" / "system_error_rate_backend.py").read_text(encoding="utf-8")
        self.assertNotIn("AMDDesignTools", text)
        self.assertIn('TREE = ROOT / "cesim_min"', text)


if __name__ == "__main__":
    unittest.main()
