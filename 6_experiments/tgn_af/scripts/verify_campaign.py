"""Verify the multi-profile generalization campaign end-to-end and emit EVIDENCE.json.

Checks every artifact that carries a scientific claim, recomputes the headline
numbers from the raw per-sample evaluation output (not from prose), and records
hashes for the files a reader would open. Exits non-zero if any required artifact
is missing or any numeric sanity check fails. This script never trains, evaluates
or regenerates data; it only audits existing evidence.

The evidence is written to --out, by default below <repo>/work/tgn_af/; an --out
inside the tracked part of the repository (such as the recorded EVIDENCE.json) is
refused unless --overwrite-recorded is given.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import campaign_paths as cp  # noqa: E402

sys.path.insert(0, str(cp.TGN_GEN))
import tgn_profiles  # noqa: E402  (1_dataset_generation/tgn_af/tgn_profiles.py)

CAMPAIGN = cp.CAMPAIGN
REPO = cp.REPO
WORK = cp.WORK

LETTERS = tgn_profiles.LETTERS
REQUIRED_BANKS = [WORK / "banks" / tgn_profiles.model(letter)["model"] / "manifest.json" for letter in LETTERS]
REQUIRED_DATASETS = [WORK / "data" / "per_profile" / tgn_profiles.model(letter)["model"] / split / "manifest.json"
                     for letter in LETTERS for split in ("train", "val", "test")]
TRAIN_ARMS = ("b_only_control", "mixed_af")
EVAL_RUN = CAMPAIGN / "eval" / "af_test"
ANALYSIS = CAMPAIGN / "eval" / "af_test_analysis"
PAPER = ANALYSIS / "paper"
DOCS = CAMPAIGN / "docs"


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def sha256_or_none(path):
    """Digest, or None when the file is missing (a missing release asset is a failed check, not a crash)."""
    return sha256(path) if Path(path).is_file() else None


def require(path, checks, label):
    path = Path(path)
    ok = path.exists()
    checks.append(dict(check="%s:exists" % label, path=_rel(path), passed=bool(ok)))
    if not ok:
        return False
    return True


def near(a, b, tol=1e-9):
    return abs(float(a) - float(b)) <= tol


def _rel(path):
    path = Path(path).resolve()
    try:
        return path.relative_to(REPO).as_posix()
    except ValueError:
        return str(path)


def ref(path):
    """Resolve a path recorded in a manifest (old campaign layout -> work/tgn_af, else repository-relative)."""
    return cp.resolve_recorded(path)


def same_data_as_recorded(path, recorded_sha):
    """True when `path` hashes to `recorded_sha`, or holds exactly the arrays of that recorded file: the release-asset
    copy of the A-F test set (its metadata strings were rewritten when the asset was scrubbed) or a regenerated copy.
    The accepted pairs are those of 1_dataset_generation/reference_hashes.json, tgn_af.mixed.<split>
    (original_file_sha256 -> array_digest, computed by dataset_tools.array_digest)."""
    path = Path(path)
    if not path.is_file():
        return False
    if sha256(path) == recorded_sha:
        return True
    gen = REPO / "1_dataset_generation"
    refs = json.loads((gen / "reference_hashes.json").read_text(encoding="utf-8"))["tgn_af"]["mixed"]
    digests = {r["array_digest"] for r in refs.values() if r.get("original_file_sha256") == recorded_sha}
    if not digests:
        return False
    if str(gen) not in sys.path:
        sys.path.insert(0, str(gen))
    from dataset_tools import array_digest
    return array_digest(path) in digests


def binding_ok(path, expected_sha):
    """True when `path` hashes to `expected_sha`, or when it is the portable re-serialisation of that
    checkpoint (adjacent provenance.json records the source and the portable digest)."""
    path = Path(path)
    if not path.is_file():
        return False
    digest = sha256(path)
    if digest == expected_sha:
        return True
    prov = path.parent / "provenance.json"
    if prov.is_file():
        record = json.loads(prov.read_text(encoding="utf-8"))
        return (record.get("source_checkpoint_sha256") == expected_sha
                and record.get("portable_checkpoint_sha256") == digest)
    return False


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", default=None,
                    help="evidence file to write (default: <repo>/work/tgn_af/EVIDENCE.json, or "
                         "EVIDENCE_summaries_only.json there with --summaries-only)")
    ap.add_argument("--skip-hw", action="store_true", help="do not require the synthesis comparison")
    ap.add_argument("--summaries-only", action="store_true",
                    help="audit only what is tracked in git (per-sample evaluation CSV, analysis outputs, run "
                         "records, docs); skip the checks that need the release assets (channel banks, "
                         "datasets, checkpoints)")
    cp.add_overwrite_option(ap)
    a = ap.parse_args()
    if a.out is None:
        a.out = str(WORK / ("EVIDENCE_summaries_only.json" if a.summaries_only else "EVIDENCE.json"))
    cp.refuse_recorded(ap, a.overwrite_recorded, a.out)
    checks = []

    def check(name, passed, detail=""):
        checks.append(dict(check=name, passed=bool(passed), detail=str(detail)))

    assets = not a.summaries_only

    # --- channel banks -----------------------------------------------------
    for letter, path in (zip(LETTERS, REQUIRED_BANKS) if assets else ()):
        spec = tgn_profiles.model(letter)
        if not require(path, checks, "bank/%s" % spec["model"]):
            continue
        m = json.loads(path.read_text(encoding="utf-8"))
        check("bank/%s/status" % spec["model"], m.get("status") == "completed")
        check("bank/%s/model" % spec["model"], m.get("model") == spec["model"])
        check("bank/%s/delay_profile" % spec["model"], m.get("delay_profile") == spec["delay_profile"])
        check("bank/%s/validation" % spec["model"], m.get("validation", {}).get("passed") is True)
        check("bank/%s/filter_shape" % spec["model"],
              list(m.get("channel_filter_coefficient_shape", [])) == list(spec["filter_shape"]))
        check("bank/%s/path_count" % spec["model"], int(m.get("path_count", -1)) == spec["path_count"])
        check("bank/%s/probe_delays" % spec["model"],
              np.max(np.abs(np.asarray(m["path_delays_seconds"], float).ravel()
                            - np.asarray(spec["path_delays_seconds"], float))) < 1e-10)
        check("bank/%s/data_binding" % spec["model"],
              sha256_or_none(path.parent / m["data_file"]) == m["data_sha256"])

    # --- per-profile datasets ---------------------------------------------
    for path, letter, split in (zip(REQUIRED_DATASETS,
                                    [l for l in LETTERS for _ in ("train", "val", "test")],
                                    ["train", "val", "test"] * 6) if assets else ()):
        spec = tgn_profiles.model(letter)
        label = "dataset/%s/%s" % (spec["model"], split)
        if not require(path, checks, label):
            continue
        m = json.loads(path.read_text(encoding="utf-8"))
        check(label + "/status", m.get("status") == "completed")
        check(label + "/samples", int(m.get("samples", -1)) == tgn_profiles.ACCEPTED_PER_MODEL[split])
        check(label + "/binding", sha256_or_none(path.parent / "dataset.npz") == m["dataset_sha256"])
        check(label + "/profile", m["metadata"]["profiles"] == [spec["profile"]])

    # --- mixed splits ------------------------------------------------------
    mixed = WORK / "data" / "mixed"
    combined_path = mixed / "combined_manifest.json"
    if assets and require(combined_path, checks, "mixed/manifest"):
        cm = json.loads(combined_path.read_text(encoding="utf-8"))
        check("mixed/status", cm.get("status") == "completed")
        check("mixed/disjointness", cm.get("disjointness", {}).get("passed") is True)
        totals = {"train": 54000, "val": 6912, "test": 13824}
        for split, total in totals.items():
            entry = cm["outputs"][split]
            check("mixed/%s/samples" % split, int(entry["samples"]) == total)
            check("mixed/%s/binding" % split, sha256_or_none(ref(entry["dataset"])) == entry["sha256"])
            check("mixed/%s/profiles" % split,
                  all(int(entry["per_profile"][tgn_profiles.model(l)["profile"]]) == total // 6 for l in LETTERS))
        check("mixed/source_hashes", isinstance(cm.get("source_hashes"), dict) and len(cm["source_hashes"]) >= 6)

    # --- training arms -----------------------------------------------------
    runs = {}
    for arm in TRAIN_ARMS:
        out = CAMPAIGN / "runs" / arm
        summary_path = out / "summary.json"
        best = cp.arm_checkpoint(arm)
        if not require(summary_path, checks, "train/%s/summary" % arm):
            continue
        if assets and not require(best, checks, "train/%s/best" % arm):
            continue
        s = json.loads(summary_path.read_text(encoding="utf-8"))
        rc = json.loads((out / "run_config.json").read_text(encoding="utf-8"))
        recipe = rc["training_config"]
        check("train/%s/status" % arm, s.get("status") == "completed")
        check("train/%s/epochs" % arm, int(s.get("epochs", -1)) == 40)
        check("train/%s/budget" % arm, int(recipe.get("epochs", -1)) == 40
              and int(recipe.get("batch_size", -1)) == 128 and near(recipe.get("lr", -1), 5e-5)
              and int(recipe.get("seed", -1)) == 11)
        # the warm start of both arms is the shipped 2_training/checkpoints/warm_start/model.pt
        check("train/%s/pretrained" % arm, cp.WARM_START_CHECKPOINT.is_file()
              and sha256_or_none(cp.WARM_START_CHECKPOINT) == rc["data"]["pretrained"]["sha256"])
        check("train/%s/selection" % arm, "minimum validation" in rc.get("selection_metric", "").lower())
        if assets:
            check("train/%s/best_binding" % arm, binding_ok(best, s["checkpoint_sha256"]))
        runs[arm] = dict(summary=_rel(summary_path), sha256=sha256(summary_path),
                         checkpoint=_rel(best) if assets else None,
                         checkpoint_sha256=sha256(best) if assets else s["checkpoint_sha256"],
                         best_epoch=int(s["best_epoch"]),
                         best_linear_nmse=float(s["best_linear_nmse"]),
                         best_validation_db=float(s["best_validation"]["linear_mean_nmse_db"]),
                         baseline_validation_db=float(s["baseline_validation"]["linear_mean_nmse_db"]))

    # --- evaluation --------------------------------------------------------
    run_dir = EVAL_RUN
    per_sample = run_dir / "per_sample_errors.csv"
    campaign_manifest = run_dir / "campaign_eval_manifest.json"
    if require(per_sample, checks, "eval/per_sample_errors") and require(campaign_manifest, checks, "eval/campaign_manifest"):
        cm = json.loads(campaign_manifest.read_text(encoding="utf-8"))
        if assets:
            check("eval/data_binding", same_data_as_recorded(ref(cm["data"]), cm["data_sha256"]),
                  "recorded SHA-256 %s; the file or its arrays (reference_hashes.json)" % cm["data_sha256"])
        check("eval/data_samples", int(cm["data_samples"]) == 13824)
        check("eval/profiles", sorted(cm["data_profiles"]) == sorted(tgn_profiles.model(l)["profile"] for l in LETTERS))
        expected_methods = {"ls", "RG-BRN-TGnB", "RG-BRN-Bonly", "RG-BRN-MixedAF"}
        with per_sample.open(newline="", encoding="utf-8") as f:
            header = next(csv.reader(f))
        available = {key[:-len(":linear_nmse")] for key in header if key.endswith(":linear_nmse")}
        check("eval/methods", expected_methods <= available, sorted(available))
        arm_of = {"RG-BRN-Bonly": "b_only_control", "RG-BRN-MixedAF": "mixed_af"}
        for name, record in (cm["checkpoints"].items() if assets else ()):
            location = ref(record["path"])
            if name == "RG-BRN-TGnB":
                location = cp.PUBLISHED_CHECKPOINT
            elif not location.is_file() and name in arm_of:
                location = cp.arm_checkpoint(arm_of[name])
            check("eval/checkpoint/%s/binding" % name, binding_ok(location, record["sha256"]))
        check("eval/checkpoint/sets", set(cm["checkpoints"]) == expected_methods - {"ls"})
        # Frozen-evaluator provenance: identity and domain audits.
        ev_manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
        for name, record in ev_manifest["provenance"]["checkpoints"].items():
            check("eval/audit/%s/identity" % name,
                  record["overlap_audit"] == "checked_against_training_identity_file")
            check("eval/audit/%s/domain" % name, record["domain_audit"]["status"] == "matched")
        # Headline arithmetic recomputed from raw per-sample ratios.
        with per_sample.open(newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        profile = np.array([row["profile"] for row in rows])
        snr = np.array([float(row["snr_db"]) for row in rows])
        snr_levels = sorted(set(float(v) for v in snr))
        macros = {}
        for method in expected_methods:
            key = method + ":linear_nmse"
            ratios = np.array([float(row[key]) for row in rows], float)
            macros[method] = {}
            for letter in LETTERS:
                sel = profile == tgn_profiles.model(letter)["profile"]
                per_snr = [ratios[sel & (snr == level)].mean() for level in snr_levels]
                macros[method][letter] = float(10 * np.log10(np.mean(per_snr)))
        ranking = [macros["RG-BRN-TGnB"][letter] for letter in LETTERS]
        check("claim/zero_shot_degradation", ranking[-1] - ranking[1] > 5.0,
              "B-trained macro delta B->F = %.2f dB" % (ranking[-1] - ranking[1]))
        check("claim/zero_shot_monotone_tail",
              all(ranking[i] <= ranking[i + 1] + 0.5 for i in range(1, len(ranking) - 1)),
              "profile macro order = %s" % ", ".join("%s:%.2f" % (l, macros["RG-BRN-TGnB"][l]) for l in LETTERS))
        improvements = {l: macros["RG-BRN-TGnB"][l] - macros["RG-BRN-MixedAF"][l] for l in LETTERS}
        check("claim/mixed_beats_btrained_long_delays",
              all(improvements[l] > 0.5 for l in ("C", "D", "E", "F")),
              "improvements = " + ", ".join("%s:%+.2f dB" % (l, improvements[l]) for l in LETTERS))
        btrained_spread = max(macros["RG-BRN-TGnB"][l] for l in LETTERS) - min(macros["RG-BRN-TGnB"][l] for l in LETTERS)
        mixed_spread = max(macros["RG-BRN-MixedAF"][l] for l in LETTERS) - min(macros["RG-BRN-MixedAF"][l] for l in LETTERS)
        check("claim/mixed_reduces_delay_spread_sensitivity",
              mixed_spread < 0.85 * btrained_spread,
              "A-F spread: B-trained %.2f dB -> mixed %.2f dB (%.0f %% reduction)"
              % (btrained_spread, mixed_spread, 100 * (1 - mixed_spread / btrained_spread)))
        bf_btrained = macros["RG-BRN-TGnB"]["F"] - macros["RG-BRN-TGnB"]["B"]
        bf_mixed = macros["RG-BRN-MixedAF"]["F"] - macros["RG-BRN-MixedAF"]["B"]
        check("claim/mixed_reduces_B_to_F_loss", bf_mixed < bf_btrained - 3.0,
              "B->F loss: B-trained %.2f dB -> mixed %.2f dB" % (bf_btrained, bf_mixed))
        # High-SNR behaviour: recompute per-profile high-SNR macro (SNR >= 25 dB).
        high = {}
        for method in expected_methods:
            key = method + ":linear_nmse"
            ratios = np.array([float(row[key]) for row in rows], float)
            high[method] = {}
            for letter in LETTERS:
                sel = profile == tgn_profiles.model(letter)["profile"]
                high[method][letter] = float(10 * np.log10(ratios[sel & (snr >= 25)].mean()))
        btrained_high_spread = max(high["RG-BRN-TGnB"][l] for l in LETTERS) - min(high["RG-BRN-TGnB"][l] for l in LETTERS)
        mixed_high_spread = max(high["RG-BRN-MixedAF"][l] for l in LETTERS) - min(high["RG-BRN-MixedAF"][l] for l in LETTERS)
        check("claim/mixed_restores_high_snr_behaviour",
              mixed_high_spread < 0.5 * btrained_high_spread,
              "high-SNR (>=25 dB) spread: B-trained %.2f dB -> mixed %.2f dB"
              % (btrained_high_spread, mixed_high_spread))
        # The mixed model beats LS at high SNR on A-E; on F it is within ~1 dB of
        # LS (the zero-shot model is 7.4 dB worse there). Claim this exactly.
        check("claim/mixed_matches_ls_at_high_snr",
              all(high["RG-BRN-MixedAF"][l] < high["ls"][l] for l in "ABCDE")
              and high["RG-BRN-MixedAF"]["F"] < high["ls"]["F"] + 1.5,
              "mixed vs LS high-SNR delta: " + ", ".join("%s:%+.2f" % (l, high["RG-BRN-MixedAF"][l] - high["ls"][l])
                                                         for l in LETTERS))
        check("claim/b_control_reproduces_published",
              abs(macros["RG-BRN-Bonly"]["B"] - macros["RG-BRN-TGnB"]["B"]) < 1.0,
              "B-only control vs published on profile B: %.3f vs %.3f dB"
              % (macros["RG-BRN-Bonly"]["B"], macros["RG-BRN-TGnB"]["B"]))
        headline = dict(macro_linear_nmse_db=macros,
                        high_snr_linear_mean_nmse_db=high,
                        improvement_mixed_minus_btrained_db={l: macros["RG-BRN-TGnB"][l] - macros["RG-BRN-MixedAF"][l]
                                                             for l in LETTERS})
    else:
        headline = None

    # --- analysis outputs --------------------------------------------------
    for name in ("table1_macro_nmse.csv", "table2_gains.csv", "regression.json",
                 "fig_headline_nmse_vs_delay.png", "fig_headline_nmse_vs_delay.pdf",
                 "fig_profile_delta.png"):
        require(PAPER / name, checks, "paper/" + name)
    for name in ("table_model_macro.csv", "table_model_snr.csv", "fig_nmse_vs_profile.png",
                 "fig_nmse_vs_snr_panels.png"):
        require(ANALYSIS / name, checks, "analysis/" + name)

    # --- documentation and architecture evidence ---------------------------
    require(DOCS / "CAMPAIGN_DESIGN.md", checks, "docs/design")
    require(DOCS / "EVAL_METHOD.md", checks, "docs/eval_method")
    require(DOCS / "ARCH_INDEPENDENCE.md", checks, "docs/arch_independence")
    if not a.skip_hw:
        require(DOCS / "SYNTH_WEIGHT_INVARIANCE.md", checks, "docs/synth_weight_invariance")

    failures = [c["check"] for c in checks if not c["passed"]]     # check() and require(): a missing artifact fails too
    status = "PASS" if not failures else "FAIL"
    evidence = dict(schema_version=1, campaign="tgn_multi_profile_generalization", status=status,
                    created_at=__import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
                    failures=failures, checks=checks, headline=headline, training_runs=runs,
                    provenance=dict(
                        python=sys.version.split()[0], numpy=np.__version__,
                        campaign=_rel(CAMPAIGN),
                        repository_root=".",
                        mode="summaries-only" if a.summaries_only else "full",
                        campaign_design_sha256=sha256(DOCS / "CAMPAIGN_DESIGN.md") if (DOCS / "CAMPAIGN_DESIGN.md").is_file() else None,
                        probe_sha256=sha256(tgn_profiles.PROBE),
                        tgn_profiles_sha256=sha256(cp.TGN_GEN / "tgn_profiles.py"),
                        generator_sha256={name: sha256(path) for name, path in (
                            ("bank_matlab", cp.TGN_GEN / "bank" / "matlab" / "tgn_multiprofile_bank.m"),
                            ("bank_python", cp.TGN_GEN / "bank" / "gen_multiprofile_bank.py"),
                            ("dataset_module", cp.TGN_GEN / "data" / "multiprofile_receiver_data.py"),
                            ("dataset_cli", cp.TGN_GEN / "data" / "gen_multiprofile_dataset.py"),
                            ("mixed_builder", cp.TGN_GEN / "data" / "build_combined_datasets.py"),
                            ("train_launcher", REPO / "2_training" / "tgn_af" / "run_training.py"),
                            ("eval_launcher", CAMPAIGN / "scripts" / "eval" / "run_eval_campaign.py"),
                            ("analyzer", CAMPAIGN / "scripts" / "eval" / "analyze_multiprofile.py"),
                        ) if path.is_file()},
                    ))
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(evidence, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    if failures:
        print("FAILED checks:", failures)
        return 1
    print("PASS: %d checks; evidence written to %s" % (len(checks), a.out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
