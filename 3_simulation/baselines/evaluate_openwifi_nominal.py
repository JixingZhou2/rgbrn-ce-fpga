"""Measure openwifi legacy-LTF smoothing on the immutable nominal test pairs.

This is a floating-point algorithm evaluation, not a bit-accurate RTL or packet
simulation. No observations are generated, no model is trained or selected, and
all outputs must go to a new directory.
"""
from __future__ import annotations

import argparse
import csv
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

from paper_experiments.data import MASK, file_sha256, load_dataset
from paper_experiments.evaluate import write_csv, write_report
from paper_experiments.metrics import db, nmse_per_sample

FROZEN = RESULTS / "iscas2027_full_20261002"
DATA = FROZEN / "suite/data/test.npz"
EXPECTED_DATA_SHA256 = "7642e5a4147cf20ba9efe074b0cdde7e1085c76a69622f28b26d10de9397d232"
NATIVE = RESULTS / "iscas2027_system_tgnb300_20261008/backends/original_openwifi"
METHOD = "openwifi_lltf"
BANDS = ((1, 27), (38, 64))
SOURCE_RANGES = {
    "source/verilog/chan_est_orig.v": [[350, 388], [396, 438]],
    "source/verilog/equalizer.v": [[439, 455]],
    "source/verilog/calc_mean.v": [[38, 41]],
}


def json_write(path, value):
    with Path(path).open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, allow_nan=False)
        stream.write("\n")


def read_csv(path):
    with Path(path).open(newline="", encoding="utf-8-sig") as stream:
        return list(csv.DictReader(stream))


def relative(path):
    return relative_to_layout(path, ROOT)


def hashes(paths):
    return {relative(path): file_sha256(path) for path in paths}


def predict_openwifi_lltf(h1, h2, mask=MASK):
    """Pair mean then 3-tone equal smoothing, repeating each band's endpoints.

    Inputs are sign-removed legacy-LTF channel observations in natural FFT
    order. Neither targets nor SNR/profile labels enter this estimator.
    Native input quantization, arithmetic shifts and divider rounding are
    deliberately excluded from this floating-point algorithm comparison.
    """
    first, second = np.asarray(h1, np.complex128), np.asarray(h2, np.complex128)
    if first.ndim != 2 or first.shape != second.shape or first.shape[1] != 64:
        raise ValueError("Expected matching (N,64) observation arrays")
    if not np.array_equal(mask, MASK) or not np.isfinite(first).all() or not np.isfinite(second).all():
        raise ValueError("Expected the legacy active-tone mask and finite inputs")
    pair_mean = (first + second) * 0.5
    prediction = np.zeros_like(pair_mean)
    for start, stop in BANDS:
        tones = np.arange(start, stop)
        left = np.maximum(tones - 1, start)
        right = np.minimum(tones + 1, stop - 1)
        prediction[:, tones] = (pair_mean[:, left] + pair_mean[:, tones] + pair_mean[:, right]) / 3.0
    return prediction


def independent_operator():
    """Explicit 64x64 matrix built without prediction's neighbor gather code."""
    matrix = np.zeros((64, 64), np.float64)
    for a, b in ((1, 26), (38, 63)):
        matrix[a, a], matrix[a, a + 1] = 2 / 3, 1 / 3
        matrix[b, b], matrix[b, b - 1] = 2 / 3, 1 / 3
        for row in range(a + 1, b):
            matrix[row, row - 1:row + 2] = 1 / 3
    return matrix


def validate_algorithm(data, prediction):
    tolerance = 3e-14
    constant = np.zeros((1, 64), np.complex128)
    constant[:, 1:27], constant[:, 38:64] = 2 + 3j, -5 + 7j
    actual = predict_openwifi_lltf(constant, constant)
    constant_error = float(np.max(np.abs(actual - constant)))
    if constant_error > tolerance:
        raise AssertionError("Separate-band constant preservation failed")

    # Four distinct edge impulses independently specify the repeated endpoint.
    edge_error = 0.0
    for tone, neighbor in ((1, 2), (26, 25), (38, 39), (63, 62)):
        impulse = np.zeros((1, 64), np.complex128)
        impulse[0, tone] = 1 + 2j
        expected = np.zeros_like(impulse)
        expected[0, tone], expected[0, neighbor] = (1 + 2j) * 2 / 3, (1 + 2j) / 3
        edge_error = max(edge_error, float(np.max(np.abs(predict_openwifi_lltf(impulse, impulse) - expected))))
    if edge_error > tolerance:
        raise AssertionError("Band-edge impulse replication failed")

    inactive = np.zeros((1, 64), np.complex128)
    inactive[:, ~MASK] = 1e5 + 2e5j
    inactive_error = float(np.max(np.abs(predict_openwifi_lltf(inactive, inactive))))
    if inactive_error != 0:
        raise AssertionError("Guard/DC observations entered the estimate")

    asymmetric_error = float(np.max(np.abs(predict_openwifi_lltf(constant * 2, constant * 0) - constant)))
    if asymmetric_error > tolerance:
        raise AssertionError("Paired-observation averaging failed")

    matrix = independent_operator()
    no_crossing = not np.any(matrix[1:27, 38:64]) and not np.any(matrix[38:64, 1:27])
    if not no_crossing:
        raise AssertionError("Reference operator crosses DC")
    maximum = 0.0
    for start in range(0, len(prediction), 2048):
        stop = start + 2048
        mean = (data["h1"][start:stop].astype(np.complex128) + data["h2"][start:stop].astype(np.complex128)) / 2
        reference = mean @ matrix.T
        maximum = max(maximum, float(np.max(np.abs(reference - prediction[start:stop]))))
    if maximum > tolerance:
        raise AssertionError(f"Independent matrix mismatch: {maximum}")
    return dict(
        passed=True, tolerance_absolute=tolerance,
        constant_separate_bands_max_error=constant_error,
        four_band_edge_impulses_max_error=edge_error,
        inactive_dc_guard_impulses_max_error=inactive_error,
        asymmetric_pair_averaging_max_error=asymmetric_error,
        no_cross_dc_or_guard_weights=bool(no_crossing),
        all_sample_matrix_comparison=dict(samples=len(prediction), complex_components=int(prediction.size), max_abs_error=maximum),
    )


def run(output):
    output = Path(output).resolve()
    if output.exists():
        raise FileExistsError(f"Refusing to overwrite {output}")
    if output == FROZEN or FROZEN in output.parents:
        raise ValueError("The frozen campaign cannot contain new outputs")
    source_paths = [NATIVE / name for name in SOURCE_RANGES]
    module_paths = [ROOT / f"paper_experiments/{name}.py" for name in ("data", "evaluate", "metrics", "baselines")]
    frozen_modules = [FROZEN / "source_snapshot" / path.relative_to(ROOT) for path in module_paths]
    old_summary = FROZEN / "suite/evaluation/summary.csv"
    protected_paths = [DATA, old_summary, FROZEN / "suite/evaluation/manifest.json",
                       FROZEN / "paper_report_final/tables/seed_summary_by_snr.csv",
                       FROZEN / "config.json", NATIVE / "backend.json", *source_paths,
                       *module_paths, *frozen_modules, Path(__file__).resolve()]
    before = hashes(protected_paths)
    if before[relative(DATA)] != EXPECTED_DATA_SHA256:
        raise ValueError("Frozen dataset hash differs from the audited nominal input")
    module_identity = {relative(current): before[relative(current)] == before[relative(frozen)]
                       for current, frozen in zip(module_paths, frozen_modules)}
    if not all(module_identity.values()):
        raise AssertionError("Current metric/data/report modules differ from frozen campaign versions")

    config = dict(
        schema_version=1, created_utc=datetime.now(timezone.utc).isoformat(),
        method=METHOD, label="openwifi L-LTF smoothing", evaluation_only=True,
        training=False, fitting=False, hyperparameter_tuning=False, test_selection=False,
        input=str(DATA), expected_data_sha256=EXPECTED_DATA_SHA256,
        sample_count=54000, physical_channel_count=6000,
        expected_snr_db=list(range(0, 41, 5)),
        algorithm=dict(pair_average="(complex128(h1)+complex128(h2))/2",
                       smoothing="equal 3-point mean with replicated endpoints of each active band",
                       active_bands_natural_fft_inclusive=[[1, 26], [38, 63]],
                       input="LTS-sign-removed channel observations; no additional normalization",
                       inactive_output="zero", target="noiseless pair mean",
                       dtype="complex128", training_observations="paired legacy L-LTF",
                       excluded="native INT16 quantization, arithmetic-shift and divider rounding; HT-LTF update; packet receiver"),
        bootstrap_repetitions=1000, bootstrap_seed=20261002,
        metric="10log10(mean per-record active-tone error energy / target energy)",
        macro="equal nine SNR linear means then dB", seed_aggregation="none; deterministic estimator",
        environment=dict(python=platform.python_version(), executable=sys.executable, numpy=np.__version__, platform=platform.platform()),
        command=[sys.executable, "-B", str(Path(__file__).resolve()), "--out", str(output)],
    )
    provenance = dict(
        dataset_path=str(DATA), data_sha256=EXPECTED_DATA_SHA256,
        implementation=dict(path=relative(Path(__file__)), sha256=before[relative(Path(__file__))]),
        imported_source_sha256=hashes(module_paths), checkpoints={},
        native_reference=dict(audit_scope="local snapshots hashed by this evaluation; upstream correspondence independently audited in the parent task",
                              sources=[dict(path=relative(path), sha256=before[relative(path)],
                                            relevant_line_ranges=SOURCE_RANGES[str(path.relative_to(NATIVE)).replace("\\", "/")])
                                       for path in source_paths],
                              backend=dict(path=relative(NATIVE / "backend.json"), sha256=before[relative(NATIVE / "backend.json")]),
                              upstream_audit_from_parent=dict(
                                  openwifi_hw_commit="d047d794195beb72e12d2a9a6c205c16399cf288",
                                  openofdm_gitlink="2bb3ad1a1f0023bfd15168db4e196ebf0d56d76c",
                                  url="https://github.com/open-sdr/openofdm/blob/2bb3ad1a1f0023bfd15168db4e196ebf0d56d76c/verilog/equalizer.v#L497-L583",
                                  raw_source_sha256="d098abc190606e671ce3e78690c70696f09a463ae71fa321283f9b51f563bb7f",
                                  basis="Parallel source audit and static cycle trace; no RTL simulation performed for this evaluation")),
        algorithm=config["algorithm"], no_training_fitting_or_tuning=True,
        scope="Floating-point legacy-LTF algorithm on matched observations; not native quantized RTL or full HT receiver performance",
    )

    print("Loading the frozen 54,000-pair nominal dataset", flush=True)
    data = load_dataset(DATA)
    if len(data["h1"]) != 54000 or len(np.unique(data["channel_id"])) != 6000:
        raise AssertionError("Unexpected dataset counts")
    if not np.array_equal(np.unique(data["snr_db"]), np.arange(0, 41, 5)):
        raise AssertionError("Unexpected SNR grid")
    if data["metadata"]["reference_plane"] != "A" or data["metadata"]["split"] != "test":
        raise AssertionError("Unexpected test domain")
    if not np.array_equal(data["href"], data["clean_h1"]) or not np.array_equal(data["href"], data["clean_h2"]):
        raise AssertionError("Nominal target differs from the shared noiseless LTF channel")
    prediction = predict_openwifi_lltf(data["h1"], data["h2"], data["mask"])
    print("Validating all predictions against an independent explicit matrix", flush=True)
    tests = validate_algorithm(data, prediction)

    # Frozen evaluate() replaces its initial LS through predict_baseline("ls");
    # _observations casts both inputs to complex128 before averaging. Supply LS
    # explicitly, since write_report's fallback averages the stored complex64.
    ls = (data["h1"].astype(np.complex128) + data["h2"].astype(np.complex128)) * 0.5
    ls_ratios = nmse_per_sample(ls, data["href"], data["mask"])
    old_ls = {float(row["snr_db"]): row for row in read_csv(old_summary)
              if row["method"] == "ls" and row["grouping"] == "snr"}
    if sorted(old_ls) != list(range(0, 41, 5)):
        raise AssertionError("Original LS grid incomplete")
    ls_checks = []
    for snr, old in sorted(old_ls.items()):
        current = float(db(ls_ratios[data["snr_db"] == snr].mean()))
        error = abs(current - float(old["linear_mean_nmse_db"]))
        if error > 1e-12:
            raise AssertionError(f"LS protocol mismatch at {snr}: {error} dB")
        ls_checks.append(dict(snr_db=snr, original_nmse_db=float(old["linear_mean_nmse_db"]),
                              recomputed_nmse_db=current, abs_difference_db=error))
    tests["original_ls_reproduction"] = dict(passed=True, points=ls_checks, tolerance_db=1e-12,
                                             max_abs_difference_db=max(row["abs_difference_db"] for row in ls_checks))
    tests["frozen_module_identity"] = module_identity
    output.mkdir(parents=True, exist_ok=False)
    json_write(output / "config.json", config)
    json_write(output / "provenance.json", provenance)
    json_write(output / "test_audit.json", tests)
    json_write(output / "preservation_before.json", before)
    print("Writing measured NMSE and 1,000 paired channel-bootstrap replicates", flush=True)
    result = write_report(data, {"ls": ls, METHOD: prediction}, output / "evaluation", provenance=provenance,
                          bootstrap=1000, bootstrap_seed=20261002, save_predictions=True, plot=False)
    rows = read_csv(output / "evaluation/summary.csv")
    measured = sorted([row for row in rows if row["method"] == METHOD and row["grouping"] == "snr"],
                      key=lambda row: float(row["snr_db"]))
    if len(measured) != 9 or any(int(row["count"]) != 6000 for row in measured):
        raise AssertionError("Incomplete nominal output")
    science_rows = [dict(method=METHOD, snr_db=float(row["snr_db"]), samples=int(row["count"]),
                         nmse_db=float(row["linear_mean_nmse_db"]),
                         nmse_ci_low_db=float(row["nmse_ci_low_db"]), nmse_ci_high_db=float(row["nmse_ci_high_db"]),
                         gain_vs_ls_db=float(row["gain_vs_ls_db"])) for row in measured]
    write_csv(output / "nmse_by_snr.csv", science_rows)
    macro = next(row for row in result["summary"] if row["method"] == METHOD)
    json_write(output / "science_summary.json", dict(method=METHOD, scope=provenance["scope"],
                                                    per_snr=science_rows, macro=macro))

    manifest = json.loads((output / "evaluation/manifest.json").read_text(encoding="utf-8"))
    manifest_checks = {name: file_sha256(output / "evaluation" / name) == sha
                       for name, sha in manifest["outputs"].items()}
    if not all(manifest_checks.values()):
        raise AssertionError("Written report hashes failed verification")
    with np.load(output / "evaluation/predictions.npz", allow_pickle=False) as stored:
        predictions_verified = np.array_equal(stored[METHOD], prediction) and np.array_equal(stored["ls"], ls)
    if not predictions_verified:
        raise AssertionError("Saved predictions differ")
    after = hashes(protected_paths)
    json_write(output / "preservation_after.json", after)
    unchanged = before == after
    if not unchanged:
        raise AssertionError("A protected input/source changed during evaluation")
    artifacts = hashes(sorted(path for path in output.rglob("*") if path.is_file()))
    json_write(output / "final_audit.json", dict(
        passed=True, created_utc=datetime.now(timezone.utc).isoformat(),
        data_hash_matches_expected=True, full_dataset_evaluated=True, algorithm_validation_passed=tests["passed"],
        original_ls_nine_points_reproduced=True, saved_predictions_verified=bool(predictions_verified),
        report_output_hash_checks=manifest_checks, protected_inputs_unchanged=unchanged,
        protected_file_count=len(before), artifacts_sha256=artifacts,
        scope=provenance["scope"],
    ))
    print(json.dumps(dict(output=str(output), macro=macro, per_snr=science_rows, all_checks_passed=True), indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=RESULTS / "openwifi_nominal_nmse_20261009")
    args = parser.parse_args()
    run(args.out)


if __name__ == "__main__":
    main()
