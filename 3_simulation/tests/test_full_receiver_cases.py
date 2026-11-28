"""Case lists of the full-receiver RTL PER flow (flow D): format, hashes and addressing; no Vivado.

* the shipped smoke case runs through the real `prepare_cases` step of run_rtl_per.py (hash and truth checks, private copies);
* the 16-batch paper cohort list is consistent with the board PER case list (same stimuli, same SHA-256) and, when the
  release asset `iq_cohort_8x200` has been extracted, every stimulus exists and matches its SHA-256.
"""
from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

SIM = Path(__file__).resolve().parents[1]
REPO = SIM.parent
PART = SIM / "full_receiver_per"
sys.path.insert(0, str(PART))
sys.path.insert(0, str(SIM))

import run_rtl_per as rrp  # noqa: E402

COHORT = PART / "cases" / "cases_cohort16.json"
BOARD = REPO / "5_board" / "per_campaign" / "cases_p0_2_per_200.json"


class SmokeCase(unittest.TestCase):
    def test_prepare_cases_on_the_shipped_smoke_batch(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "run"
            out.mkdir()
            result = rrp.prepare_cases(PART / "smoke" / "cases_smoke.json", out)
            self.assertEqual(len(result), 1)
            case = result[0]
            self.assertEqual(case["name"], "m7_snr20_b000")
            self.assertEqual(case["transmitted_packets"], 10)
            self.assertEqual(case["samples"], 16200)
            self.assertEqual(case["stimulus_sha256"],
                             "d09555b32a3be28e388a00b39fa132a05708f92b8e3803df462c22480434cc21")
            self.assertTrue(Path(case["stimulus"]).is_file())


class CohortList(unittest.TestCase):
    def setUp(self):
        self.cohort = json.loads(COHORT.read_text(encoding="utf-8"))

    def test_sixteen_batches_two_per_snr_point(self):
        cases = self.cohort["cases"]
        self.assertEqual(len(cases), 16)
        self.assertEqual(len({c["name"] for c in cases}), 16)
        points = sorted({(c["name"].split("_")[0], c["snr_db"]) for c in cases})
        self.assertEqual(points, [("m3", 9.0), ("m3", 10.0), ("m3", 11.0), ("m3", 13.0),
                                  ("m7", 18.0), ("m7", 20.0), ("m7", 22.0), ("m7", 25.0)])
        self.assertEqual({c["name"].rsplit("_", 1)[1] for c in cases}, {"b000", "b001"})

    def test_every_case_is_sha_bound_and_matches_the_board_case_list(self):
        if not BOARD.is_file():
            self.skipTest("board case list not present")
        board = {c["case_id"]: c for c in json.loads(BOARD.read_text(encoding="utf-8"))["cases"]}
        for case in self.cohort["cases"]:
            ref = board[case["name"]]
            self.assertEqual(case["stimulus_sha256"], ref["stimulus_sha256"], case["name"])
            self.assertEqual(case["stimulus"], "../../../5_board/per_campaign/" + ref["stimulus"], case["name"])
            self.assertEqual(case["packet_manifest"], case["stimulus"].rsplit("/", 1)[0] + "/packet_manifest.json")
            self.assertEqual(float(case["snr_db"]), float(ref["snr_db"]))

    def test_extracted_asset_matches_when_present(self):
        present = [c for c in self.cohort["cases"] if (COHORT.parent / c["stimulus"]).is_file()]
        if not present:
            self.skipTest("release asset iq_cohort_8x200 not extracted")
        for case in present:
            data = (COHORT.parent / case["stimulus"]).read_bytes()
            self.assertEqual(hashlib.sha256(data).hexdigest(), case["stimulus_sha256"], case["name"])

    def test_fields_are_accepted_by_the_loader(self):
        allowed = {"name", "case_id", "packet_manifest", "manifest", "stimulus", "stimulus_sha256",
                   "manifest_sha256", "snr_db", "tb"}
        for case in self.cohort["cases"]:
            self.assertFalse(set(case) - allowed, case["name"])
        self.assertFalse(set(self.cohort) - {"defaults", "cases"})


if __name__ == "__main__":
    unittest.main()
