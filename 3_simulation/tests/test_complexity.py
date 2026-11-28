"""complexity.py reproduces the model-size and operation counts quoted by the paper (CPU, seconds).

Counts of the RG-BRN V3 model (2_training/checkpoints/paper_model):
    trainable parameters          179,544  (172,032 binary latent weights + 7,512 other)
    packed inference storage       62,816 bytes (61.34 KiB)
    binary products per estimate   11,010,048 (= 172,032 x 64 tones)
    real stem/head MACs per est.      124,160

    python -B -m unittest discover -s 3_simulation/tests -v
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

SIM = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SIM))

from paper_experiments import complexity  # noqa: E402

PAPER = dict(trainable=179_544, binary=172_032, packed_bytes=62_816, binary_products=11_010_048, real_macs=124_160)
CHECKPOINT = SIM.parent / "2_training" / "checkpoints" / "paper_model" / "model.pt"
HEADER = SIM / "cpp" / "receiver_checkpoint_weights.h"
RESULTS = SIM / "results"


def strip(report):
    """Drop fields that legitimately change between runs (software versions, source hash)."""
    report = json.loads(json.dumps(report))
    report.pop("software", None)
    return report


class HeaderCounts(unittest.TestCase):
    def test_paper_numbers_from_the_exported_header(self):
        report = complexity.current_bnn_complexity(HEADER)
        self.assertEqual(report["parameters"]["trainable"], PAPER["trainable"])
        self.assertEqual(report["parameters"]["binary_latent_trainable"], PAPER["binary"])
        self.assertEqual(report["storage_bytes"]["complete_unfused_packed_inference_fp32"], PAPER["packed_bytes"])
        self.assertEqual(report["operations_per_64_tone_estimate"]["logical_binary_products"], PAPER["binary_products"])
        self.assertEqual(report["operations_per_64_tone_estimate"]["stem_head_real_MACs"], PAPER["real_macs"])
        self.assertEqual(round(PAPER["packed_bytes"] / 1024, 2), 61.34)
        self.assertEqual(report["operations_per_64_tone_estimate"]["logical_binary_products"], 172_032 * 64)

    def test_report_contains_no_absolute_path(self):
        text = json.dumps(complexity.current_bnn_complexity(HEADER))
        self.assertNotRegex(text, r"[A-Za-z]:[\\/]")
        self.assertEqual(json.loads(text)["header"], "3_simulation/cpp/receiver_checkpoint_weights.h")

    def test_shipped_header_report_is_current(self):
        shipped = json.loads((RESULTS / "complexity_header_paper_model.json").read_text(encoding="utf-8"))
        self.assertEqual(shipped, json.loads(json.dumps(complexity.current_bnn_complexity(HEADER))))


@unittest.skipUnless(CHECKPOINT.is_file(), "paper checkpoint not present")
class CheckpointCounts(unittest.TestCase):
    def test_paper_numbers_from_the_checkpoint(self):
        try:
            import torch  # noqa: F401
        except ImportError:
            self.skipTest("PyTorch not installed")
        report = complexity.checkpoint_complexity(CHECKPOINT)
        self.assertEqual(report["parameters"]["trainable"], PAPER["trainable"])
        self.assertEqual(report["parameters"]["binary_weight_elements"], PAPER["binary"])
        self.assertEqual(report["storage_bytes"]["theoretical_unfused_packed_inference"], PAPER["packed_bytes"])
        self.assertEqual(report["operations_per_estimate"]["logical_binary_products"], PAPER["binary_products"])
        self.assertEqual(report["operations_per_estimate"]["real_convolution_MACs"], PAPER["real_macs"])
        shipped = json.loads((RESULTS / "complexity_checkpoint_paper_model.json").read_text(encoding="utf-8"))
        self.assertEqual(strip(shipped), strip(report))


if __name__ == "__main__":
    unittest.main()
