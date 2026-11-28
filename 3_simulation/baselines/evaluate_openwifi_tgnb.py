"""Measure openwifi smoothing on frozen TGn-B receiver test observations.

Recompute LS/openwifi from the accepted paired L-LTF inputs and reaggregate the
hash-bound, previously measured V3 per-sample errors. No neural inference,
training, waveform generation, receiver simulation or test selection is run.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import platform
import sys

import numpy as np

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]          # 3_simulation (holds paper_experiments/)
HERE = Path(__file__).resolve().parent                # 3_simulation/baselines
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))
from _layout import RESULTS, relative_to_layout  # noqa: E402
from paper_experiments.data import file_sha256, load_dataset
from paper_experiments.evaluate import write_csv
from paper_experiments.metrics import db, nmse_per_sample, summarize
from evaluate_openwifi_nominal import (
    hashes, json_write, predict_openwifi_lltf, read_csv, relative, validate_algorithm,
)

FROZEN = RESULTS / "receiver_tgnb_v3_20261008"
DATA = FROZEN / "data/test/dataset.npz"
EVALUATION = FROZEN / "evaluation"
PRIOR = RESULTS / "openwifi_nominal_nmse_20261009"
EXPECTED_DATA_SHA256 = "ff2680797d7157ee9603b30d48908e32428888e4a0a92c7ef4feae800e173e5d"
EXPECTED_CHECKPOINT_SHA256 = "b329c62f521a059c60065477a66b6192636bebc4d69c220471132438f74876ca"
METHODS = ("ls", "openwifi_lltf", "tgnb_adapted")
LABELS = {"ls": "Dual-L-LTF LS", "openwifi_lltf": "openwifi L-LTF smoothing",
          "tgnb_adapted": "TGn-B-adapted BNN V3"}
SCOPE = ("Conditional channel-estimation NMSE on accepted TGn-B paired legacy-LTF observations "
         "from an approximate receiver frontend; packet-domain SNR; not PER, native HT-LTF re-estimation, or bit-accurate RTL")


def check(condition, description):
    if not condition:
        raise AssertionError(description)


def run(output):
    output = Path(output).resolve()
    if output.exists():
        raise FileExistsError(f"Refusing to overwrite {output}")
    for protected in (FROZEN, PRIOR):
        if output == protected or protected in output.parents:
            raise ValueError("Frozen run directories cannot contain the new evaluation")

    manifest_path = EVALUATION / "evaluation_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    prior_provenance = json.loads((PRIOR / "provenance.json").read_text(encoding="utf-8"))
    expected_sources = manifest["source_sha256"]
    original_artifacts = [EVALUATION / name for name in ("per_sample_errors.csv", "summary.csv", "macro_summary.csv")]
    sources = [ROOT / name for name in expected_sources]
    native_sources = [ROOT / record["path"] for record in prior_provenance["native_reference"]["sources"]]
    checkpoint_record = manifest["checkpoints"]["tgnb_adapted"]
    checkpoint = Path(checkpoint_record["path"])
    dataset_record = manifest["datasets"]["test"]
    data_generator_sources = [Path(path) for path in dataset_record["metadata"]["source_hashes"]]
    evidence = [Path(path) for path in checkpoint_record["training_artifacts"]]
    prior_files = [path for path in PRIOR.rglob("*") if path.is_file()]
    protected_paths = sorted(set([DATA, manifest_path, checkpoint, FROZEN / "data/test/manifest.json",
                                 HERE / "evaluate_openwifi_nominal.py", Path(__file__).resolve(),
                                 *original_artifacts, *sources, *native_sources, *data_generator_sources,
                                 *evidence, *prior_files]))
    before = hashes(protected_paths)
    check(before[relative(DATA)] == EXPECTED_DATA_SHA256 == dataset_record["sha256"], "TGn-B dataset hash mismatch")
    check(Path(dataset_record["path"]).resolve() == DATA, "Original dataset path differs")
    check(before[relative(checkpoint)] == EXPECTED_CHECKPOINT_SHA256 == checkpoint_record["sha256"], "V3 checkpoint binding differs")
    check(manifest["status"] == "complete" and manifest["test_fixture"] is False, "Original formal evaluation incomplete")
    artifact_binding = {path.name: before[relative(path)] == manifest["artifacts_sha256"][path.name]
                        for path in original_artifacts}
    check(all(artifact_binding.values()), "Original result artifact binding differs")
    source_binding = {name: before[relative(ROOT / name)] == expected for name, expected in expected_sources.items()}
    check(all(source_binding.values()), "Original evaluation source changed")
    generator_binding = {path: before[relative(Path(path))] == expected
                         for path, expected in dataset_record["metadata"]["source_hashes"].items()}
    check(all(generator_binding.values()), "Data generator source changed")
    native_binding = {record["path"]: before[record["path"]] == record["sha256"]
                      for record in prior_provenance["native_reference"]["sources"]}
    check(all(native_binding.values()), "Previously audited native algorithm source changed")
    implementation_record = prior_provenance["implementation"]
    check(before[implementation_record["path"]] == implementation_record["sha256"], "Previously validated openwifi implementation changed")
    prior_audit = json.loads((PRIOR / "final_audit.json").read_text(encoding="utf-8"))
    prior_hash_checks = {path: file_sha256(ROOT / path) == expected for path, expected in prior_audit["artifacts_sha256"].items()}
    check(prior_audit["passed"] and all(prior_hash_checks.values()), "Prior nominal evaluation audit no longer binds its results")
    bootstrap, bootstrap_seed = manifest["settings"]["bootstrap"], manifest["settings"]["seed"]
    check(bootstrap == 1000 and bootstrap_seed == 20261009, "Unexpected original receiver bootstrap settings")

    print("Loading 13,824 frozen TGn-B test pairs and bound original per-sample errors", flush=True)
    dataset = load_dataset(DATA)
    n = len(dataset["h1"])
    snrs, counts = np.unique(dataset["snr_db"], return_counts=True)
    check(n == 13824 and len(np.unique(dataset["channel_id"])) == n, "Unexpected sample/channel count")
    check(len(np.unique(dataset["channel_fingerprint"])) == n, "Duplicate physical-channel fingerprints")
    check(np.array_equal(snrs, np.arange(0, 41, 5)) and np.all(counts == 1536), "Unexpected SNR grid or accepted quota")
    check(dataset["metadata"]["split"] == "test" and dataset["metadata"]["channel_model"] == "TGn-B", "Unexpected dataset split/model")
    check(dataset["metadata"]["reference_plane"] == "receiver_lltf_replay_approx_v1", "Unexpected receiver reference plane")
    check(np.all((dataset["win0"] >= dataset["window_low"]) & (dataset["win0"] <= dataset["window_high"])), "An accepted window violates its bounds")
    check(dataset["metadata"]["candidate_count"] == manifest["input_acceptance"]["test"]["attempted_candidates"], "Candidate denominator mismatch")
    stored_rows = [row for row in read_csv(EVALUATION / "per_sample_errors.csv") if row["split"] == "test"]
    check(len(stored_rows) == n and len({row["sample_id"] for row in stored_rows}) == n, "Stored error identities incomplete or duplicated")
    stored_index = {row["sample_id"]: row for row in stored_rows}
    ordered = [stored_index[str(identity)] for identity in dataset["sample_id"]]
    identity_matches = all(str(dataset["channel_id"][i]) == row["channel_id"]
                           and str(dataset["profile"][i]) == row["profile"]
                           and float(dataset["snr_db"][i]) == float(row["snr_db"])
                           for i, row in enumerate(ordered))
    check(identity_matches, "Original per-record identities differ from the current dataset")
    stored_ratios = {method: np.array([float(row[f"{method}:nmse"]) for row in ordered])
                     for method in ("ls", "tgnb_adapted")}
    check(all(np.isfinite(values).all() and np.all(values >= 0) for values in stored_ratios.values()), "Invalid original NMSE ratios")

    # Receiver h1/h2 are already complex128; this exactly matches original LS.
    ls = (dataset["h1"] + dataset["h2"]) * 0.5
    prediction = predict_openwifi_lltf(dataset["h1"], dataset["h2"], dataset["mask"])
    ratios = {"ls": nmse_per_sample(ls, dataset["href"], dataset["mask"]),
              "openwifi_lltf": nmse_per_sample(prediction, dataset["href"], dataset["mask"]),
              "tgnb_adapted": stored_ratios["tgnb_adapted"]}
    ls_record_error = float(np.max(np.abs(ratios["ls"] - stored_ratios["ls"])))
    check(ls_record_error <= 1e-15, "Recomputed receiver LS per-record ratios differ")
    print("Checking the unchanged smoothing implementation and all paired inputs", flush=True)
    # A power-of-two scale changes only the error-check units; inference and
    # metrics above use the original raw receiver LSB units. This lets the
    # existing independent-matrix checker retain its unit-scale tolerance.
    scale = float(2 ** np.ceil(np.log2(max(1.0, np.max(np.abs(dataset["h1"])), np.max(np.abs(dataset["h2"]))))))
    algorithm_checks = validate_algorithm({"h1": dataset["h1"] / scale, "h2": dataset["h2"] / scale}, prediction / scale)
    algorithm_checks["comparison_unit_scale"] = scale
    algorithm_checks["raw_receiver_units_max_abs_error"] = algorithm_checks["all_sample_matrix_comparison"]["max_abs_error"] * scale
    algorithm_checks["scope"] = "All predictions generated in original units; exact power-of-two scaling only for error-check tolerance"

    rows, macros = [], []
    for method in METHODS:
        grouped, macro = summarize(ratios[method], ratios["ls"], dataset, method=method,
                                   bootstrap=bootstrap, seed=bootstrap_seed)
        rows.extend(grouped)
        macros.append(macro)
    original_rows = {(row["method"], float(row["snr_db"])): row for row in read_csv(EVALUATION / "summary.csv")
                     if row["split"] == "test" and row["metric"] == "nmse" and row["grouping"] == "snr"}
    original_macros = {row["method"]: row for row in read_csv(EVALUATION / "macro_summary.csv")
                       if row["split"] == "test" and row["metric"] == "nmse"}
    reaggregation = []
    for row in rows:
        if row["method"] == "openwifi_lltf" or row["grouping"] != "snr":
            continue
        original = original_rows[row["method"], row["snr_db"]]
        error = abs(row["linear_mean_nmse_db"] - float(original["linear_mean_db"]))
        ci_error = max(abs(row["nmse_ci_low_db"] - float(original["mean_ci_low_db"])),
                       abs(row["nmse_ci_high_db"] - float(original["mean_ci_high_db"])))
        check(error <= 1e-12 and ci_error <= 1e-12, "Original LS/V3 grouped metric or bootstrap mismatch")
        check(row["count"] == int(original["count"]), "Original grouped counts differ")
        reaggregation.append(dict(method=row["method"], snr_db=row["snr_db"], mean_abs_difference_db=error,
                                  ci_max_abs_difference_db=ci_error))
    macro_errors = {row["method"]: abs(row["macro_linear_nmse_db"] - float(original_macros[row["method"]]["equal_snr_mean_db"]))
                    for row in macros if row["method"] != "openwifi_lltf"}
    check(len(reaggregation) == 18 and max(macro_errors.values()) <= 1e-12, "Original aggregate coverage or macro differs")
    comparison = [dict(method=row["method"], label=LABELS[row["method"]], snr_db=row["snr_db"], count=row["count"],
                       nmse_db=row["linear_mean_nmse_db"], nmse_ci_low_db=row["nmse_ci_low_db"], nmse_ci_high_db=row["nmse_ci_high_db"],
                       gain_vs_ls_db=row["gain_vs_ls_db"],
                       origin="reaggregated original per-sample errors" if row["method"] == "tgnb_adapted" else "new deterministic prediction")
                  for row in rows if row["grouping"] == "snr"]

    provenance = dict(schema_version=1, scope=SCOPE, dataset=dict(path=relative(DATA), sha256=EXPECTED_DATA_SHA256, metadata=dataset["metadata"]),
                      implementation=dict(path=relative(Path(__file__)), sha256=before[relative(Path(__file__))]),
                      reused_openwifi_implementation=implementation_record, native_reference=prior_provenance["native_reference"],
                      original_receiver_evaluation=dict(path=relative(manifest_path), sha256=before[relative(manifest_path)],
                          artifact_sha256={path.name: before[relative(path)] for path in original_artifacts},
                          checkpoint=checkpoint_record, sample_identity_alignment="sample_id, channel_id, profile and SNR; all 13824 test records"),
                      inference_policy=dict(openwifi="unchanged deterministic floating algorithm on raw receiver CE units",
                          ls="original receiver paired average arithmetic",
                          tgnb_adapted="reuse of hash-bound original per-sample NMSE; no new neural inference"),
                      no_training_fitting_tuning_or_simulation=True)
    config = dict(schema_version=1, created_utc=datetime.now(timezone.utc).isoformat(), scope=SCOPE,
                  dataset=str(DATA), data_sha256=EXPECTED_DATA_SHA256, methods=list(METHODS),
                  samples=n, independent_channels=n, samples_per_snr=1536, snr_grid=snrs.tolist(),
                  snr_definition=dataset["metadata"]["snr_definition"], target_definition=dataset["metadata"]["target_definition"],
                  bootstrap=bootstrap, bootstrap_seed=bootstrap_seed,
                  seed_aggregation="V3 is one existing adaptation seed (11); no seed averaging or ensembling",
                  input_acceptance=manifest["input_acceptance"]["test"],
                  command=[sys.executable, "-B", str(Path(__file__).resolve()), "--out", str(output)],
                  environment=dict(python=platform.python_version(), numpy=np.__version__, platform=platform.platform()))
    tests = dict(passed=True, original_result_artifact_binding=artifact_binding, original_source_binding=source_binding,
                 original_generator_source_binding=generator_binding, native_source_binding=native_binding,
                 previous_nominal_artifacts_verified=prior_hash_checks, sample_identity_alignment_passed=identity_matches,
                 original_ls_per_sample_max_abs_difference=ls_record_error, algorithm_checks=algorithm_checks,
                 original_ls_v3_reaggregation=reaggregation, original_ls_v3_macro_abs_differences_db=macro_errors)

    output.mkdir(parents=True, exist_ok=False)
    for name, value in (("config", config), ("provenance", provenance), ("test_audit", tests), ("preservation_before", before)):
        json_write(output / f"{name}.json", value)
    write_csv(output / "summary.csv", rows)
    write_csv(output / "macro_summary.csv", macros)
    write_csv(output / "comparison_by_snr.csv", comparison)
    write_csv(output / "nmse_by_snr.csv", [row for row in comparison if row["method"] == "openwifi_lltf"])
    target_energy = np.sum(np.abs(dataset["href"][:, dataset["mask"]].astype(np.complex128)) ** 2, axis=1)
    per_sample = [dict(sample_id=str(dataset["sample_id"][i]), channel_id=str(dataset["channel_id"][i]),
                       profile=str(dataset["profile"][i]), snr_db=float(dataset["snr_db"][i]),
                       target_energy_52=float(target_energy[i]), **{f"{method}:linear_nmse": float(ratios[method][i]) for method in METHODS})
                  for i in range(n)]
    write_csv(output / "per_sample_errors.csv", per_sample)
    with (output / "predictions.npz").open("xb") as stream:
        np.savez_compressed(stream, ls=ls, openwifi_lltf=prediction, href=dataset["href"], sample_id=dataset["sample_id"])
    json_write(output / "science_summary.json", dict(scope=SCOPE, per_snr=comparison, macros=macros,
                                                    input_acceptance=config["input_acceptance"],
                                                    no_v3_prediction_claim="V3 ratios reused from audited original results; no V3 predictions regenerated"))
    with np.load(output / "predictions.npz", allow_pickle=False) as stored:
        saved_prediction_check = (np.array_equal(stored["ls"], ls) and np.array_equal(stored["openwifi_lltf"], prediction)
                                  and np.array_equal(stored["href"], dataset["href"])
                                  and np.array_equal(stored["sample_id"], dataset["sample_id"]))
    check(saved_prediction_check, "Saved predictions, targets or identities differ")
    after = hashes(protected_paths)
    check(before == after, "A protected input or previous output changed")
    json_write(output / "preservation_after.json", after)
    artifacts = hashes(sorted(path for path in output.rglob("*") if path.is_file()))
    json_write(output / "final_audit.json", dict(passed=True, created_utc=datetime.now(timezone.utc).isoformat(),
               samples_evaluated=n, matching_test_record_identities=True, original_results_and_checkpoint_hash_bound=True,
               original_ls_per_record_verified=True, original_ls_v3_nine_point_and_macro_reaggregation_verified=True,
               original_ls_v3_bootstrap_intervals_reproduced=True, independent_matrix_and_boundary_checks_passed=True,
               saved_predictions_targets_and_ids_verified=bool(saved_prediction_check),
               protected_file_count=len(before), protected_files_unchanged=True, artifacts_sha256=artifacts, scope=SCOPE))
    print(json.dumps(dict(output=str(output), macros=macros,
                          openwifi_per_snr=[row for row in comparison if row["method"] == "openwifi_lltf"],
                          all_checks_passed=True), indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=RESULTS / "openwifi_tgnb_nmse_20261009")
    run(parser.parse_args().out)


if __name__ == "__main__":
    main()
