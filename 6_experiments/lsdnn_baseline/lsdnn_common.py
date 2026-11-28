"""Locations and data identities shared by the scripts of the LS-DNN baseline (portable: no workstation path).

  repository root   found through tools/repo_root.py (``$RGBRN_ROOT`` overrides), via ../ablation/ablation_common.py
  run directory     ``$RGBRN_LSDNN_OUT``, else ``<root>/work/lsdnn_baseline`` (git-ignored): ``runs/``, ``logs/``, ``results/``
  datasets          TGn-B: ``<root>/work/data`` (asset data_tgnb_v3; ``$RGBRN_ABLATION_DATA`` moves it);
                    A-F test: ``<root>/work/tgn_af/data/mixed/test/dataset.npz`` (asset tgn_af_data_mixed)
  recorded results  ``6_experiments/lsdnn_baseline/recorded`` (never written by a script)

A dataset file is accepted with either of two SHA-256 values: that of the research copy (PROTOCOL.md Sec. 6) or that of the
release-asset copy, whose metadata strings were rewritten when the asset was scrubbed (release/assets.json lists both).
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.dont_write_bytecode = True

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "ablation"))
import ablation_common as C  # noqa: E402  (puts 3_simulation and the frozen evaluator on sys.path)

REPO = C.REPO
RECORDED = HERE / "recorded"
OUT = Path(os.environ.get("RGBRN_LSDNN_OUT") or (REPO / "work" / "lsdnn_baseline")).resolve()
RUNS = OUT / "runs"
AF_TEST = REPO / "work" / "tgn_af" / "data" / "mixed" / "test" / "dataset.npz"
RETAINED_AF_CSV = REPO / "6_experiments" / "tgn_af" / "eval" / "af_test" / "per_sample_errors.csv"
ABL_RECORDED = REPO / "6_experiments" / "ablation" / "recorded"
AF_RECORDED = REPO / "6_experiments" / "ablation_af" / "recorded"

# name -> (research copy, release-asset copy)
DATA_SHA256 = {
    "train": ("e5f87c1e143fdae25dcc45b976aecd875643b0864ef65af227dd0fe31ccfff17",
              "f7692a85ab32a54e7697990df8e65a79e0e658f7ec4d8884ffe566d0c22567e9"),
    "val": ("a71ce914841036c4d5a7df6974fb43e99604b135407cb8f3cb7bc6cfde6f5657",
            "78f2c082b52346263cff6eab806fe9756d0ab111eb2d4de4df88d76af5f255f3"),
    "test": ("ff2680797d7157ee9603b30d48908e32428888e4a0a92c7ef4feae800e173e5d",
             "e4d6aad4ec78b3dff8c7783bc07c520aaa0947b0a65e35af7ce432e51673fc05"),
    "af": ("642b973a7949c915f4cfb8352851920fea9ab73cc811e69d9e91686fb5ed943e",
           "ef7f9a908178e956269312300709dbf90cfeba5adb47f2951be5d2ae0ee8d0c0"),
}
# source files of the campaign (PROTOCOL.md Sec. 6) -> repository copy
SOURCE_SHA256 = {
    "2_training/paper_experiments/training.py": "8c86038a0ec325a810a01e70e762c5ed259d14bd1e71871749ca1fe46416789d",
    "3_simulation/paper_experiments/data.py": "322cb3fb8756a55f87f3075591d9d435eac628ecfb1cfde43d6fad86ac479fa0",
    "3_simulation/paper_experiments/models.py": "0475eb4b3b4b52f38ca702e1998c81b89f858c6b2419effebe5012ec6d16e2fb",
    "3_simulation/paper_experiments/metrics.py": "4baee067f63db39d4cbb6db2862c7b241e1ff9951d0a679bec6a084772653a68",
}


def data_path(name: str) -> Path:
    if name == "af":
        if not AF_TEST.is_file():
            raise SystemExit("dataset missing: %s\nextract the release asset: python -B tools/fetch_assets.py --extract "
                             "--only tgn_af_data_mixed" % AF_TEST)
        return AF_TEST
    return C.check_data(name)


def check_data_files(names, override=None) -> dict:
    """Hash the named dataset files; refuse a file that is neither the research nor the release-asset copy."""
    from paper_experiments.data import file_sha256
    result = {}
    for name in names:
        path = Path((override or {}).get(name) or data_path(name))
        digest = file_sha256(path)
        if digest not in DATA_SHA256[name]:
            raise SystemExit("SHA-256 of %s (%s) is neither the research copy nor the release-asset copy: %s\nthese scripts accept "
                             "only the research files or the assets data_tgnb_v3 / tgn_af_data_mixed; regenerated datasets are "
                             "refused" % (name, path.name, digest))
        result[name] = dict(sha256=digest, copy="research" if digest == DATA_SHA256[name][0] else "release asset")
    return result


def check_sources() -> dict:
    from paper_experiments.data import file_sha256
    result = {}
    for rel, expected in SOURCE_SHA256.items():
        digest = file_sha256(REPO / rel)
        if digest != expected:
            raise SystemExit("SHA-256 mismatch for %s: %s != %s (PROTOCOL.md Sec. 6)" % (rel, digest, expected))
        result[rel] = digest
    return result
