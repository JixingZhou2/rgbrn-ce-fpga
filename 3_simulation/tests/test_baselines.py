"""Synthetic checks of the baseline tooling (no dataset, no workspace; seconds on a CPU).

The real TGn-B test split is a release asset; running the acceptance check on it is the documented
`check_macro_nmse.py --data ...` step of 3_simulation/README.md.
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

import numpy as np

SIM = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SIM))
sys.path.insert(0, str(SIM / "baselines"))

import check_macro_nmse as cmn  # noqa: E402
from evaluate_openwifi_nominal import predict_openwifi_lltf  # noqa: E402
from paper_experiments.data import MASK  # noqa: E402
from paper_experiments.metrics import nmse_per_sample, summarize  # noqa: E402


def synthetic(n_per_level=12, levels=(0.0, 10.0, 20.0), seed=7):
    rng = np.random.default_rng(seed)
    n = n_per_level * len(levels)
    snr = np.repeat(np.asarray(levels), n_per_level)
    href = np.zeros((n, 64), np.complex128)
    href[:, MASK] = rng.normal(size=(n, 52)) + 1j * rng.normal(size=(n, 52))
    sigma = 10 ** (-snr / 20.0)[:, None]
    noise = lambda: (rng.normal(size=(n, 64)) + 1j * rng.normal(size=(n, 64))) * sigma / np.sqrt(2)
    return dict(h1=href + noise(), h2=href + noise(), href=href, mask=MASK, snr_db=snr,
                profile=np.array(["B"] * n), channel_id=np.array(["c%d" % i for i in range(n)]))


class MacroTests(unittest.TestCase):
    def test_macro_matches_the_retained_summarize(self):
        data = synthetic()
        ls = (data["h1"] + data["h2"]) * 0.5
        ratios = nmse_per_sample(ls, data["href"], data["mask"])
        _rows, macro = summarize(ratios, ratios, data, method="ls", bootstrap=0)
        self.assertEqual(cmn.macro_db(ratios, data["snr_db"]), macro["macro_linear_nmse_db"])

    def test_ls_and_openwifi_are_finite_and_ordered_at_high_snr(self):
        data = synthetic(levels=(30.0, 40.0))
        result = cmn.ls_and_openwifi(data)
        self.assertTrue(all(np.isfinite(v) for v in result.values()))
        # at high SNR the smoothing bias of a frequency-selective channel exceeds the noise it removes
        self.assertGreater(result["openwifi_lltf"], result["ls"])

    def test_smoothing_preserves_a_constant_band(self):
        constant = np.zeros((1, 64), np.complex128)
        constant[:, 1:27], constant[:, 38:64] = 2 + 3j, -5 + 7j
        np.testing.assert_allclose(predict_openwifi_lltf(constant, constant), constant, atol=3e-14)


class ExpectedFile(unittest.TestCase):
    def test_expected_values_round_to_the_paper_numbers(self):
        expected = json.loads(cmn.EXPECTED.read_text(encoding="utf-8"))
        for method, value in expected["macro_nmse_db"].items():
            self.assertEqual(round(value, 2), expected["paper_rounding_db"][method], method)
        self.assertLess(expected["macro_nmse_db"]["tgnb_adapted"], expected["macro_nmse_db"]["openwifi_lltf"])
        self.assertLess(expected["macro_nmse_db"]["openwifi_lltf"], expected["macro_nmse_db"]["ls"])

    def test_compare_flags_a_mismatch(self):
        expected = json.loads(cmn.EXPECTED.read_text(encoding="utf-8"))
        good = {"ls": expected["macro_nmse_db"]["ls"] + 1e-4}
        bad = {"ls": expected["macro_nmse_db"]["ls"] + 1e-2}
        self.assertTrue(cmn.compare(good, expected, 5e-4)[0]["ok"])
        self.assertFalse(cmn.compare(bad, expected, 5e-4)[0]["ok"])

    def test_macro_csv_layouts(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            a = Path(tmp) / "a.csv"
            a.write_text("method,macro_linear_nmse_db,macro_weighting\nopenwifi_lltf,-16.336391920187346,x\n")
            b = Path(tmp) / "b.csv"
            b.write_text("split,metric,method,equal_snr_mean_linear,equal_snr_mean_db\n"
                         "val,nmse,tgnb_adapted,0.0056,-22.5\ntest,nmse,tgnb_adapted,0.0055,-22.56585615986338\n")
            self.assertEqual(cmn.read_macro_csv(a), {"openwifi_lltf": -16.336391920187346})
            self.assertEqual(cmn.read_macro_csv(b), {"tgnb_adapted": -22.56585615986338})


if __name__ == "__main__":
    unittest.main()
