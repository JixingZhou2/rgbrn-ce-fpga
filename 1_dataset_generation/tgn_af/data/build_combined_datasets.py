"""Build the mixed TGn A-F train/val/test datasets from per-profile datasets.

The mixed training arm must have exactly the same total budget as the published
TGn-B recipe (54,000 train / 6,912 val pairs); the mixed test set has the same
13,824-pair size as the published TGn-B test set. Each sample keeps its TGn
profile label, so every evaluation can be grouped by profile.

The builder re-validates the frozen dataset schema, proves train/val/test
disjointness (identity AND physical-CIR fingerprint, across all six profiles),
and writes a provenance manifest alongside the datasets.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve()
SCRIPTS = HERE.parents[1]          # 1_dataset_generation/tgn_af (tgn_profiles.py)
# Repository root through tools/repo_root.py (works from any script location; RGBRN_ROOT overrides).
sys.path.insert(0, str(next(p for p in HERE.parents if (p / "tools" / "repo_root.py").is_file()) / "tools"))
import repo_root as rr  # noqa: E402
REPO = rr.repo_root()
for candidate in (SCRIPTS, REPO / "2_training"):
    if str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

import tgn_profiles  # noqa: E402
from paper_experiments.data import (  # noqa: E402
    assert_disjoint, file_sha256, load_dataset, save_dataset, validate_dataset,
)

SPLITS = ("train", "val", "test")


def combined_metadata(per_profile, split):
    """One metadata dict shared by every combined split of this campaign."""
    template = per_profile["A"][split]["data"]["metadata"]
    base = json.loads(json.dumps(template))
    base["split"] = split
    base["channel_model"] = "mixed TGn A-F"
    base["profiles"] = [tgn_profiles.model(letter)["profile"] for letter in tgn_profiles.LETTERS]
    base["channel_parameters"] = None
    base["path_delays_seconds"] = None
    base["channel_filter_delay_samples"] = None
    base["channel_bank"] = None
    base["channel_bank_sha256"] = None
    base["channel_bank_data_sha256"] = None
    base["rms_delay_spread_ns"] = None
    base["max_delay_ns"] = None
    base["max_delay"] = max(int(per_profile[letter][split]["data"]["metadata"]["max_delay"])
                            for letter in tgn_profiles.LETTERS)
    base["profiles_metadata"] = {
        tgn_profiles.model(letter)["profile"]: dict(
            model=tgn_profiles.model(letter)["model"],
            delay_profile=tgn_profiles.model(letter)["delay_profile"],
            rms_delay_spread_ns=tgn_profiles.model(letter)["rms_delay_spread_ns"],
            max_delay_ns=tgn_profiles.model(letter)["max_delay_ns"],
            path_count=tgn_profiles.model(letter)["path_count"],
            channel_bank=str(per_profile[letter][split]["data"]["metadata"]["channel_bank"]),
            channel_bank_sha256=per_profile[letter][split]["data"]["metadata"]["channel_bank_sha256"],
            channel_bank_data_sha256=per_profile[letter][split]["data"]["metadata"]["channel_bank_data_sha256"],
            samples=int(len(per_profile[letter][split]["data"]["h1"])),
        )
        for letter in tgn_profiles.LETTERS
    }
    base["generation_cells"] = [cell for letter in tgn_profiles.LETTERS
                                for cell in per_profile[letter][split]["manifest"]["cells"]]
    base["candidate_count"] = int(sum(per_profile[letter][split]["manifest"]["metadata"]["candidate_count"]
                                      for letter in tgn_profiles.LETTERS))
    base["requested_samples"] = int(len(per_profile["A"][split]["data"]["h1"])) * len(tgn_profiles.LETTERS)
    base["accepted_quota_per_profile_snr"] = int(per_profile["A"][split]["manifest"]["metadata"]["accepted_quota_per_profile_snr"])
    base["mixed_construction"] = ("Concatenation of six independently generated per-profile receiver-domain "
                                  "datasets (A-F) with identical receiver front end, waveform templates, SNR grid "
                                  "and per-SNR quota; samples are not resampled or relabelled.")
    base["limitations"] = list(base["limitations"]) + [
        "Mixed A-F dataset concatenates six independently generated per-profile subsets; each sample "
        "retains its own TGn profile label and channel-normalisation statistics.",
        "Per-profile max_delay differs (0-21 integer samples); the combined metadata records the maximum.",
    ]
    return base


def combine(per_profile, split):
    datasets = [per_profile[letter][split]["data"] for letter in tgn_profiles.LETTERS]
    keys = set(datasets[0])
    for data in datasets[1:]:
        if set(data) != keys:
            raise ValueError("per-profile dataset fields differ")
    for letter, data in zip(tgn_profiles.LETTERS, datasets):
        spec = tgn_profiles.model(letter)
        if np.any(data["profile"] != spec["profile"]):
            raise ValueError("profile label mismatch in " + spec["model"])
    combined = {"metadata": combined_metadata(per_profile, split)}
    for key in keys:
        if key == "metadata":
            continue
        if key == "mask":
            combined[key] = datasets[0][key].copy()
            continue
        combined[key] = np.concatenate([data[key] for data in datasets])
    return validate_dataset(combined)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--per-profile-root", required=True, help="output of gen_multiprofile_dataset.py")
    ap.add_argument("--out", required=True)
    ap.add_argument("--expected-counts", nargs=3, type=int, default=None,
                    metavar=("TRAIN", "VAL", "TEST"),
                    help="expected accepted samples per profile/split (default: campaign quota)")
    a = ap.parse_args()
    root = Path(a.per_profile_root).resolve()
    out = Path(a.out).resolve()
    if out.exists():
        raise SystemExit("refusing to overwrite " + str(out))
    expected_counts = dict(zip(SPLITS, a.expected_counts or (
        tgn_profiles.ACCEPTED_PER_MODEL["train"],
        tgn_profiles.ACCEPTED_PER_MODEL["val"],
        tgn_profiles.ACCEPTED_PER_MODEL["test"])))
    per_profile = {}
    for letter in tgn_profiles.LETTERS:
        spec = tgn_profiles.model(letter)
        per_profile[letter] = {}
        for split in SPLITS:
            base = root / spec["model"] / split
            dataset = load_dataset(base / "dataset.npz")
            manifest = json.loads((base / "manifest.json").read_text(encoding="utf-8"))
            if manifest["dataset_sha256"] != file_sha256(base / "dataset.npz"):
                raise ValueError("per-profile dataset hash mismatch: " + str(base))
            expected = expected_counts[split]
            if len(dataset["h1"]) != expected:
                raise ValueError("unexpected sample count in " + str(base))
            if dataset["metadata"]["split"] != split:
                raise ValueError("split metadata mismatch in " + str(base))
            per_profile[letter][split] = dict(data=dataset, manifest=manifest)
    combined = {split: combine(per_profile, split) for split in SPLITS}
    # Every profile must contribute exactly the same quota per SNR cell.
    for split in SPLITS:
        levels = np.unique(combined[split]["snr_db"])
        for letter in tgn_profiles.LETTERS:
            profile = tgn_profiles.model(letter)["profile"]
            counts = [int(np.sum((combined[split]["profile"] == profile) & (combined[split]["snr_db"] == level)))
                      for level in levels]
            if len(set(counts)) != 1:
                raise ValueError("unbalanced profile/SNR counts for " + profile)
    # No physical channel or sample identity may be shared between splits/profiles.
    assert_disjoint(combined["train"], combined["val"], combined["test"])
    for split in SPLITS:
        ids = np.asarray(combined[split]["channel_id"]).astype(str)
        if len(np.unique(ids)) != len(ids):
            raise ValueError("duplicate channel identities inside " + split)
    out.mkdir(parents=True)
    outputs = {}
    for split in SPLITS:
        path = out / split / "dataset.npz"
        save_dataset(combined[split], path)
        outputs[split] = dict(dataset=str(path), sha256=file_sha256(path),
                              samples=int(len(combined[split]["h1"])),
                              per_profile={tgn_profiles.model(letter)["profile"]:
                                           int(np.sum(combined[split]["profile"] == tgn_profiles.model(letter)["profile"]))
                                           for letter in tgn_profiles.LETTERS},
                              per_snr={str(float(level)): int(np.sum(combined[split]["snr_db"] == level))
                                       for level in np.unique(combined[split]["snr_db"])})
    provenance = dict(schema_version=1, status="completed", campaign="tgn_multi_profile_generalization",
                      construction="per-profile receiver-domain datasets -> concatenated mixed A-F",
                      per_profile_root=str(root), out_root=str(out),
                      models={letter: dict(model=tgn_profiles.model(letter)["model"],
                                           profile=tgn_profiles.model(letter)["profile"],
                                           rms_delay_spread_ns=tgn_profiles.model(letter)["rms_delay_spread_ns"],
                                           max_delay_ns=tgn_profiles.model(letter)["max_delay_ns"],
                                           path_count=tgn_profiles.model(letter)["path_count"],
                                           filter_shape=tgn_profiles.model(letter)["filter_shape"],
                                           filter_delay=tgn_profiles.model(letter)["filter_delay"])
                              for letter in tgn_profiles.LETTERS},
                      per_profile_manifests={letter + "/" + split:
                                             dict(manifest=str((root / tgn_profiles.model(letter)["model"] / split / "manifest.json").resolve()),
                                                  manifest_sha256=file_sha256(root / tgn_profiles.model(letter)["model"] / split / "manifest.json"),
                                                  dataset_sha256=per_profile[letter][split]["manifest"]["dataset_sha256"])
                                             for letter in tgn_profiles.LETTERS for split in SPLITS},
                      disjointness=dict(method="paper_experiments.data.assert_disjoint over channel_id, sample_id "
                                               "and channel_fingerprint; plus per-split unique channel identity check",
                                        passed=True),
                      outputs=outputs)
    provenance["source_hashes"] = combined["train"]["metadata"]["source_hashes"]
    manifest_path = out / "combined_manifest.json"
    manifest_path.write_text(json.dumps(provenance, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(json.dumps(dict(status="completed", out=str(out), manifest=str(manifest_path),
                          splits={split: outputs[split]["samples"] for split in SPLITS}), indent=2))


if __name__ == "__main__":
    main()
