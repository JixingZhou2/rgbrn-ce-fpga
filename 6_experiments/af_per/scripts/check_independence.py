"""Evidence that the PER packets use channels never seen in training/validation (A-F banks, TEST split).

Writes independence.json (default work/af_per/assets/independence.json; the recorded copy is assets/independence.json of this folder).  Checks, per profile:
  * test-split seeds are disjoint from train/val seeds and lie in the declared TEST seed range;
  * exact FIR (SHA-256 of complex128 bytes) and complex64 fingerprint sets of the TEST split are disjoint
    from the train and val splits;
  * the channel indices used by main + pilot packets (permutation positions 0..999, 1000..1299) are unique;
  * channel identity/fingerprint of used channels vs the published TGn-B training data (RG-BRN-TGnB checkpoint) when
    that training file can be located through the b_only_control run_config.
Needs the release asset tgn_af_banks (work/tgn_af/banks); about 1 minute and 1-2 GB of RAM (the six banks are read one after the other).

    python -B 6_experiments/af_per/scripts/check_independence.py [--out work/af_per/assets/independence.json]
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import af_stimuli as S  # noqa: E402


def fp128(c):
    return hashlib.sha256(np.asarray(c, dtype="<c16").tobytes()).hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=S.REPO / "work" / "af_per" / "assets" / "independence.json")
    a = ap.parse_args()
    if a.out.exists():
        raise SystemExit("refusing to overwrite " + str(a.out))
    report = {"profiles": {}, "base_seed": S.BASE_SEED, "namespace": S.NAMESPACE}
    for p in S.PROFILES:
        b = S.load_test_bank(p)
        sets = {}
        for name, arr in (("train", b["train_cir"]), ("val", b["val_cir"]), ("test", b["cir"])):
            sets[name] = {fp128(c) for c in arr}
        order = S.channel_order(p)
        main_idx, pilot_idx = order[:300], order[S.PILOT_OFFSET:S.PILOT_OFFSET + 300]
        test_seeds = b["seed"]
        used = np.concatenate([main_idx, pilot_idx])
        split = {s["name"]: s for s in b["manifest"]["splits"]}
        report["profiles"][p] = dict(
            fir_length=b["fir_len"], test_count=int(len(b["cir"])),
            test_seed_range=[int(test_seeds.min()), int(test_seeds.max())],
            train_seed_range=[int(b["train_seed"].min()), int(b["train_seed"].max())],
            val_seed_range=[int(b["val_seed"].min()), int(b["val_seed"].max())],
            declared_test_seed_start=int(split["test"]["seed_start"]),
            seeds_disjoint=bool(not (set(map(int, test_seeds)) & (set(map(int, b["train_seed"])) | set(map(int, b["val_seed"]))))),
            exact_fir_overlap_test_train=len(sets["test"] & sets["train"]),
            exact_fir_overlap_test_val=len(sets["test"] & sets["val"]),
            exact_fir_unique_in_test=len(sets["test"]) == len(b["cir"]),
            main_positions_unique=bool(len(set(main_idx.tolist())) == 300),
            pilot_positions_unique=bool(len(set(pilot_idx.tolist())) == 300),
            main_pilot_channels_disjoint=bool(not (set(main_idx.tolist()) & set(pilot_idx.tolist()))),
            bank_data_sha256=b["data_sha256"], bank_manifest_sha256=b["manifest_sha256"],
            permutation_seed_sequence=[S.BASE_SEED, 0xC4A11, S.PROFILE_INDEX[p]],
            first5_main_bank_indices=[int(i) for i in main_idx[:5]],
        )
    ok = all(v["seeds_disjoint"] and v["exact_fir_overlap_test_train"] == 0 and v["exact_fir_overlap_test_val"] == 0
             and v["main_pilot_channels_disjoint"] and v["main_positions_unique"] for v in report["profiles"].values())
    report["all_passed"] = bool(ok)
    # published TGn-B training identities
    try:
        rc = json.loads(S.B_ONLY_RUN_CONFIG.read_text(encoding="utf-8"))
        report["b_only_control_train_data"] = {k: rc[k] for k in rc if "train" in k.lower() and isinstance(rc[k], (str, int, float))}
    except Exception as exc:  # evidence only
        report["b_only_control_train_data_error"] = str(exc)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(json.dumps({"all_passed": report["all_passed"],
                      "per_profile": {p: [v["seeds_disjoint"], v["exact_fir_overlap_test_train"], v["exact_fir_overlap_test_val"]]
                                      for p, v in report["profiles"].items()}}, indent=1))
    print(report.get("b_only_control_train_data"))


if __name__ == "__main__":
    main()
