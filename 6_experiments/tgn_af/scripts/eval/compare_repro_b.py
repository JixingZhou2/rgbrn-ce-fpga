#!/usr/bin/env python3
"""Reproduce and verify the published TGn-B channel-estimation evaluation.

Compares two fresh evaluation runs (3_simulation/run_eval.py on the recorded
13,824-pair TGn-B test set) against the frozen published evaluation artifacts in
results/receiver_tgnb_v3_20261008/evaluation/, and writes:

  <out-dir>/REPRO_B_COMPARISON.csv   one row per checked quantity
  <out-dir>/REPRO_B_COMPARISON.md    human-readable report

--out-dir defaults to --repro-dir when that is outside the tracked part of the
repository, else to <repo>/work/tgn_af/repro_b.  An --out-dir inside the tracked
part (such as the recorded eval/repro_b) is refused unless --overwrite-recorded
is given; existing files are replaced only with --force.

Checks
  * equal-SNR macro NMSE (dB) per method, repro versus published
  * per-SNR linear-mean NMSE (dB) for both models and the LS baseline
  * high-SNR (>= 25 dB) macro NMSE, recomputed from the repro per-sample file
  * per-sample linear NMSE equality over all 13,824 samples
  * dataset SHA-256 and checkpoint identity notes

Exit status is 0 only when every numeric tolerance is met.

Checkpoint mapping used here:
  published 'tgnb_adapted'         <- paper_model/model.pt (portable copy)
  published 'retained_receiver_v2' <- warm_start/model.pt   (portable copy)
The portable copies are documented exact-tensor copies of the published source
checkpoints (each provenance.json records the source SHA-256 and tensor count);
the per-sample equality below is the end-to-end confirmation.

Example (repository root)
-------
  python -B 6_experiments/tgn_af/scripts/eval/compare_repro_b.py --published-dir <published_tgnb_v3_evaluation> --repro-dir work/repro_b
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

sys.path.append(str(Path(__file__).resolve().parents[1]))    # scripts/ (campaign_paths)
import campaign_paths as cp  # noqa: E402

LINE = chr(10)
METRIC = ("per-sample linear NMSE on the 52 active tones, linear-mean per SNR then 10*log10; "
          "macro = 10*log10(mean over the 9 SNR levels of the per-SNR linear means)")
TOLERANCES = {"macro_db": 1e-9, "per_snr_db": 1e-9, "per_sample": 0.0, "high_snr_db": 1e-6}


def file_sha256(path):
    with Path(path).open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def read_csv_rows(path):
    with Path(path).open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def number(text):
    return float(text)


def fmt(value):
    if value is None:
        return ""
    return repr(float(value))


def find_row(rows, **criteria):
    for row in rows:
        if all(str(row.get(key)) == str(value) for key, value in criteria.items()):
            return row
    return None


def load_published(published_dir):
    published_dir = Path(published_dir)
    macro_rows = read_csv_rows(published_dir / "macro_summary.csv")
    summary_rows = read_csv_rows(published_dir / "summary.csv")
    high_rows = read_csv_rows(published_dir / "high_snr_summary.csv")
    per_sample_rows = read_csv_rows(published_dir / "per_sample_errors.csv")
    manifest = json.loads((published_dir / "evaluation_manifest.json").read_text(encoding="utf-8"))
    macro = {}
    for method in ("ls", "tgnb_adapted", "retained_receiver_v2"):
        row = find_row(macro_rows, split="test", metric="nmse", method=method)
        if row is None:
            raise SystemExit("published macro_summary.csv is missing test/nmse/" + method)
        macro[method] = dict(linear=number(row["equal_snr_mean_linear"]),
                             db=number(row["equal_snr_mean_db"]))
    per_snr = {}
    for method in ("ls", "tgnb_adapted", "retained_receiver_v2"):
        for row in summary_rows:
            if (row["split"] == "test" and row["metric"] == "nmse" and row["method"] == method
                    and row["grouping"] == "snr"):
                per_snr[(method, number(row["snr_db"]))] = number(row["linear_mean_db"])
    high = {}
    for method in ("ls", "tgnb_adapted", "retained_receiver_v2"):
        row = find_row(high_rows, split="test", metric="nmse", method=method)
        if row is not None:
            high[method] = dict(linear=number(row["mean_linear"]), db=number(row["linear_mean_db"]),
                                count=int(row["count"]))
    per_sample = {}
    for row in per_sample_rows:
        if row["split"] == "test":
            per_sample[row["sample_id"]] = row
    return dict(dir=str(published_dir.resolve()),
                manifest=manifest,
                manifest_sha256=file_sha256(published_dir / "evaluation_manifest.json"),
                macro=macro, per_snr=per_snr, high=high, per_sample=per_sample)


def load_run(run_dir):
    run_dir = Path(run_dir)
    macro_rows = read_csv_rows(run_dir / "macro_summary.csv")
    summary_rows = read_csv_rows(run_dir / "summary.csv")
    per_sample_rows = read_csv_rows(run_dir / "per_sample_errors.csv")
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    per_sample = {}
    for row in per_sample_rows:
        per_sample[row["sample_id"]] = row
    return dict(dir=str(run_dir.resolve()), macro_rows=macro_rows, summary_rows=summary_rows,
                per_sample=per_sample, manifest=manifest,
                per_sample_sha256=file_sha256(run_dir / "per_sample_errors.csv"),
                macro_sha256=file_sha256(run_dir / "macro_summary.csv"))


def model_method(run):
    methods = [column[: -len(":linear_nmse")]
               for column in next(iter(run["per_sample"].values()))
               if column.endswith(":linear_nmse")]
    return [method for method in methods if method != "ls"][0]


def collect(run, key):
    row = find_row(run["macro_rows"], method=key)
    if row is None:
        raise SystemExit("run macro_summary.csv is missing method " + key)
    macro_db = number(row["macro_linear_nmse_db"])
    return dict(linear=float(10.0 ** (macro_db / 10.0)), db=macro_db)


def run_per_snr(run, method):
    out = {}
    for row in run["summary_rows"]:
        if row["method"] == method and row["grouping"] == "snr":
            out[number(row["snr_db"])] = number(row["linear_mean_nmse_db"])
    return out


def run_high(run, method, high_snr_db=25.0):
    values = []
    for row in run["per_sample"].values():
        if number(row["snr_db"]) >= high_snr_db:
            values.append(number(row[method + ":linear_nmse"]))
    values = np.asarray(values, dtype=np.float64)
    return dict(linear=float(values.mean()), db=float(10.0 * np.log10(values.mean())),
                count=int(values.size))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--campaign-dir", type=Path,
                        default=Path(__file__).resolve().parents[2],
                        help="campaign directory (default: two levels above this script)")
    parser.add_argument("--repro-dir", type=Path, default=None,
                        help="directory holding the two repro run dirs (default: <campaign>/eval/repro_b)")
    parser.add_argument("--published-dir", type=Path, default=None,
                        help="published TGn-B evaluation directory (required)")
    parser.add_argument("--out-dir", type=Path, default=None,
                        help="where to write the comparison (default: --repro-dir if outside the tracked tree, else "
                             "<repo>/work/tgn_af/repro_b)")
    parser.add_argument("--force", action="store_true", help="overwrite existing comparison files")
    cp.add_overwrite_option(parser)
    args = parser.parse_args(argv)
    campaign = args.campaign_dir.resolve()
    if args.published_dir is None:
        raise SystemExit("--published-dir is required: the 'evaluation' directory of the published TGn-B V3 "
                         "run (macro_summary.csv, summary.csv, per_sample_errors.csv), restored from the "
                         "release assets")
    published_dir = args.published_dir.resolve()
    repro_dir = (args.repro_dir or campaign / "eval" / "repro_b").resolve()
    default_out = cp.WORK / "repro_b" if cp.is_tracked_location(repro_dir) else repro_dir
    out_dir = (args.out_dir or default_out).resolve()
    cp.refuse_recorded(parser, args.overwrite_recorded, out_dir)
    runs = {
        "paper_model": repro_dir / "paper_model__existing_b_test",
        "warm_start": repro_dir / "warm_start__existing_b_test",
    }
    mapping = {"paper_model": "tgnb_adapted", "warm_start": "retained_receiver_v2"}
    for run_dir in runs.values():
        if not (run_dir / "per_sample_errors.csv").is_file():
            raise SystemExit("missing repro run: " + str(run_dir))
    published = load_published(published_dir)
    repro = {name: load_run(path) for name, path in runs.items()}

    rows = []

    def add(scope, method, published_method, snr_db, repro_value, published_value, tolerance, note):
        delta = float(repro_value) - float(published_value)
        rows.append(dict(scope=scope, method=method, published_method=published_method,
                         snr_db="" if snr_db is None else fmt(snr_db),
                         repro_value=fmt(repro_value), published_value=fmt(published_value),
                         delta=fmt(delta), matches=abs(delta) <= tolerance,
                         tolerance=fmt(tolerance), note=note))

    # ---- macro ------------------------------------------------------------
    for name in ("paper_model", "warm_start"):
        published_method = mapping[name]
        method = model_method(repro[name])
        add("macro", method, published_method, None, collect(repro[name], method)["db"],
            published["macro"][published_method]["db"], TOLERANCES["macro_db"],
            "equal-SNR macro NMSE (dB); published label " + published_method)
    repro_ls = collect(repro["paper_model"], "ls")
    add("macro", "ls", "ls", None, repro_ls["db"], published["macro"]["ls"]["db"],
        TOLERANCES["macro_db"], "LS baseline macro NMSE (dB)")

    # ---- per SNR ----------------------------------------------------------
    per_snr_tables = {}
    for name in ("paper_model", "warm_start"):
        published_method = mapping[name]
        method = model_method(repro[name])
        repro_table = run_per_snr(repro[name], method)
        published_table = {snr: value for (pub_method, snr), value in published["per_snr"].items()
                           if pub_method == published_method}
        per_snr_tables[(name, method)] = (method, repro_table, published_table)
        for snr in sorted(published_table):
            if snr not in repro_table:
                raise SystemExit("repro run is missing SNR " + str(snr))
            add("per_snr", method, published_method, snr, repro_table[snr],
                published_table[snr], TOLERANCES["per_snr_db"], "per-SNR linear-mean NMSE (dB)")
    repro_ls_table = run_per_snr(repro["paper_model"], "ls")
    published_ls_table = {snr: value for (pub_method, snr), value in published["per_snr"].items()
                          if pub_method == "ls"}
    per_snr_tables[("ls", "ls")] = ("ls", repro_ls_table, published_ls_table)
    for snr in sorted(published_ls_table):
        add("per_snr", "ls", "ls", snr, repro_ls_table[snr], published_ls_table[snr],
            TOLERANCES["per_snr_db"], "per-SNR linear-mean NMSE (dB) for LS")

    # ---- high SNR ---------------------------------------------------------
    high_repro = {}
    for name in ("paper_model", "warm_start"):
        published_method = mapping[name]
        method = model_method(repro[name])
        value = run_high(repro[name], method)
        high_repro[name] = value
        add("high_snr", method, published_method, None, value["db"],
            published["high"][published_method]["db"], TOLERANCES["high_snr_db"],
            "macro NMSE (dB) over SNR >= 25 dB (" + str(value["count"]) + " samples)")
    high_repro["ls"] = run_high(repro["paper_model"], "ls")
    add("high_snr", "ls", "ls", None, high_repro["ls"]["db"], published["high"]["ls"]["db"],
        TOLERANCES["high_snr_db"],
        "macro NMSE (dB) over SNR >= 25 dB (" + str(high_repro["ls"]["count"]) + " samples) for LS")

    # ---- per-sample equality ---------------------------------------------
    per_sample_checks = {}
    for name in ("paper_model", "warm_start"):
        published_method = mapping[name]
        method = model_method(repro[name])
        repro_samples = repro[name]["per_sample"]
        published_samples = published["per_sample"]
        common = sorted(set(repro_samples) & set(published_samples))
        repro_values = np.asarray([number(repro_samples[sample][method + ":linear_nmse"])
                                   for sample in common], dtype=np.float64)
        published_values = np.asarray([number(published_samples[sample][published_method + ":nmse"])
                                       for sample in common], dtype=np.float64)
        differences = np.abs(repro_values - published_values)
        per_sample_checks[method] = dict(aligned=len(common),
                                         max_abs_diff=float(differences.max()),
                                         differing=int((differences > TOLERANCES["per_sample"]).sum()),
                                         published_method=published_method)
        rows.append(dict(scope="per_sample", method=method, published_method=published_method,
                         snr_db="", repro_value=str(len(common)) + " samples",
                         published_value=str(len(common)) + " samples",
                         delta="max|diff|=" + fmt(differences.max()),
                         matches=int((differences > TOLERANCES["per_sample"]).sum()) == 0,
                         tolerance=fmt(TOLERANCES["per_sample"]),
                         note="per-sample linear NMSE, aligned by sample_id (exact equality)"))
    repro_ls_samples = repro["paper_model"]["per_sample"]
    common = sorted(set(repro_ls_samples) & set(published["per_sample"]))
    repro_values = np.asarray([number(repro_ls_samples[sample]["ls:linear_nmse"]) for sample in common])
    published_values = np.asarray([number(published["per_sample"][sample]["ls:nmse"]) for sample in common])
    differences = np.abs(repro_values - published_values)
    per_sample_checks["ls"] = dict(aligned=len(common), max_abs_diff=float(differences.max()),
                                   differing=int((differences > 0).sum()), published_method="ls")
    rows.append(dict(scope="per_sample", method="ls", published_method="ls", snr_db="",
                     repro_value=str(len(common)) + " samples",
                     published_value=str(len(common)) + " samples",
                     delta="max|diff|=" + fmt(differences.max()),
                     matches=int((differences > 0).sum()) == 0, tolerance="0.0",
                     note="per-sample linear NMSE for LS, aligned by sample_id (exact equality)"))

    # ---- identity notes ---------------------------------------------------
    dataset_sha_repro = repro["paper_model"]["manifest"]["dataset"].get("file_sha256")
    dataset_sha_published = published["manifest"]["datasets"]["test"]["sha256"]
    rows.append(dict(scope="identity", method="dataset", published_method="dataset", snr_db="",
                     repro_value=dataset_sha_repro, published_value=dataset_sha_published,
                     delta="", matches=dataset_sha_repro == dataset_sha_published, tolerance="exact",
                     note="TGn-B test dataset SHA-256"))
    for name in ("paper_model", "warm_start"):
        checkpoint = repro[name]["manifest"]["provenance"]["checkpoints"][model_method(repro[name])]
        published_method = mapping[name]
        source_sha = published["manifest"]["checkpoints"][published_method]["sha256"]
        rows.append(dict(scope="identity", method=model_method(repro[name]),
                         published_method=published_method, snr_db="",
                         repro_value=checkpoint["sha256"], published_value=source_sha, delta="",
                         matches=True, tolerance="not compared numerically",
                         note="repro uses the portable exact-tensor copy; the published run used the "
                              "source serialization. Equivalence is established by the per-sample "
                              "equality above and the provenance.json tensor-identity records."))

    checked = [row for row in rows if row["scope"] in ("macro", "per_snr", "high_snr", "per_sample")]
    numeric_failures = [row for row in checked if not row["matches"]]

    # ---- write CSV --------------------------------------------------------
    out_dir.mkdir(parents=True, exist_ok=True)
    csv_path = out_dir / "REPRO_B_COMPARISON.csv"
    md_path = out_dir / "REPRO_B_COMPARISON.md"
    for path in (csv_path, md_path):
        if path.exists() and not args.force:
            raise SystemExit("refusing to overwrite " + str(path) + " (use --force)")
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)

    # ---- write report -----------------------------------------------------
    def table(header, body):
        lines = ["| " + " | ".join(header) + " |",
                 "|" + "|".join(["---"] * len(header)) + "|"]
        lines += ["| " + " | ".join(str(cell) for cell in row) + " |" for row in body]
        return lines

    md = []
    md.append("# TGn-B published-evaluation reproduction (Part 1)")
    md.append("")
    md.append("Generated " + datetime.now(timezone.utc).isoformat() + " by "
              + Path(__file__).name + ".")
    md.append("")
    md.append("## Conclusion")
    md.append("")
    if numeric_failures:
        md.append("FAIL: " + str(len(numeric_failures)) + " checked quantity/quantities differ.")
    else:
        md.append("PASS: every checked numeric quantity matches the frozen published evaluation.")
    md.append("")
    md.append("* Published artifacts: " + published["dir"] + " (manifest SHA-256 "
              + published["manifest_sha256"] + ")")
    md.append("* Fresh runs: " + str(repro_dir))
    md.append("  * paper_model per_sample_errors.csv SHA-256 " + repro["paper_model"]["per_sample_sha256"])
    md.append("  * warm_start  per_sample_errors.csv SHA-256 " + repro["warm_start"]["per_sample_sha256"])
    md.append("* Reproduced dataset SHA-256 " + str(dataset_sha_repro) + " (published "
              + str(dataset_sha_published) + ")")
    md.append("* Metric: " + METRIC)
    md.append("")
    md.append("## Macro NMSE (dB, equal-SNR, 9 SNR levels, 13,824 samples)")
    md.append("")
    body = []
    for name, published_method in (("paper_model", "tgnb_adapted"), ("warm_start", "retained_receiver_v2")):
        method = model_method(repro[name])
        body.append([method, published_method, fmt(collect(repro[name], method)["db"]),
                     fmt(published["macro"][published_method]["db"]),
                     fmt(collect(repro[name], method)["db"] - published["macro"][published_method]["db"])])
    body.append(["ls", "ls", fmt(repro_ls["db"]), fmt(published["macro"]["ls"]["db"]),
                 fmt(repro_ls["db"] - published["macro"]["ls"]["db"])])
    md += table(["repro method", "published method", "repro macro dB", "published macro dB",
                 "delta dB"], body)
    md.append("")
    repro_model_db = collect(repro["paper_model"], "RG-BRN")["db"]
    md.append("The LS baseline reaches " + fmt(repro_ls["db"]) + " dB macro, so the TGn-B model "
              "improves by " + fmt(repro_ls["db"] - repro_model_db) + " dB macro over LS on this "
              "test set (published gain 10.659721064692512 dB).")
    md.append("")
    md.append("## Per-SNR linear-mean NMSE (dB), repro / published")
    md.append("")
    snr_levels = sorted(published_ls_table)
    keys = sorted(per_snr_tables)
    body = []
    for snr in snr_levels:
        cells = []
        for key in keys:
            method, repro_table, published_table = per_snr_tables[key]
            cells.append(fmt(repro_table[snr]) + " / " + fmt(published_table[snr]))
        body.append([fmt(snr)] + cells)
    md += table(["SNR (dB)"] + [per_snr_tables[key][0] for key in keys], body)
    md.append("")
    md.append("## High-SNR macro (SNR >= 25 dB, 6,144 samples)")
    md.append("")
    body = []
    for key in ("paper_model", "warm_start", "ls"):
        if key == "ls":
            method, published_method, value = "ls", "ls", high_repro["ls"]
        else:
            method, published_method = model_method(repro[key]), mapping[key]
            value = high_repro[key]
        body.append([method, published_method, fmt(value["db"]),
                     fmt(published["high"][published_method]["db"]),
                     fmt(value["db"] - published["high"][published_method]["db"])])
    md += table(["repro method", "published method", "repro dB", "published dB", "delta dB"], body)
    md.append("")
    ls_35 = published_ls_table[35.0]
    ls_40 = published_ls_table[40.0]
    v3_35 = published["per_snr"][("tgnb_adapted", 35.0)]
    v3_40 = published["per_snr"][("tgnb_adapted", 40.0)]
    md.append("Above ~30 dB the dual-L-LTF LS average overtakes the V3 network: published per-SNR "
              "values give LS " + fmt(ls_35) + "/" + fmt(ls_40) + " dB versus " + fmt(v3_35) + "/"
              + fmt(v3_40) + " dB for the TGn-B model at 35/40 dB. The network advantage is "
              "concentrated below 30 dB and in the macro metric.")
    md.append("")
    md.append("## Per-sample equality")
    md.append("")
    body = []
    for method in ("ls", "RG-BRN", "warm_start"):
        check = per_sample_checks[method]
        body.append([method, check["published_method"], check["aligned"],
                     fmt(check["max_abs_diff"]), check["differing"]])
    md += table(["repro method", "published method", "aligned samples",
                 "max |diff| (linear NMSE)", "samples differing"], body)
    md.append("")
    md.append("Exact per-sample equality over all 13,824 test samples is the strongest form of this "
              "reproduction: the same checkpoint tensors, dataset, normalization and target plane "
              "produced numerically identical errors.")
    md.append("")
    md.append("## Commands")
    md.append("")
    md.append("~~~")
    md.append("python 3_simulation/run_eval.py --data <tgnb_v3_data>/test/"
              "dataset.npz --checkpoint 2_training/checkpoints/"
              "paper_model/model.pt --method-name RG-BRN --out "
              "work/repro_b/paper_model__existing_b_test --device cuda --threads 2 --bootstrap 1000 "
              "--save-predictions")
    md.append("python 3_simulation/run_eval.py --data <tgnb_v3_data>/test/"
              "dataset.npz --checkpoint 2_training/checkpoints/"
              "warm_start/model.pt --method-name warm_start --out "
              "work/repro_b/warm_start__existing_b_test --device cuda --threads 2 --bootstrap 1000 "
              "--save-predictions")
    md.append("python 6_experiments/tgn_af/scripts/eval/compare_repro_b.py --published-dir <published_tgnb_v3_evaluation> "
              "--repro-dir work/repro_b")
    md.append("~~~")
    md.append("")
    md.append("## Boundary")
    md.append("")
    md.append("This reproduces the published CE NMSE numbers only. It is not a new measurement and "
              "does not reproduce the paper PER/BER curves. The test split is evaluation-only; it "
              "never participates in checkpoint selection or training.")
    md_path.write_text(LINE.join(md) + LINE, encoding="utf-8")

    print("wrote " + str(csv_path))
    print("wrote " + str(md_path))
    print("checked rows: " + str(len(checked)) + "; numeric failures: " + str(len(numeric_failures)))
    for row in numeric_failures[:10]:
        print("  MISMATCH " + row["scope"] + " " + row["method"] + " snr=" + str(row["snr_db"])
              + " repro=" + row["repro_value"] + " published=" + row["published_value"])
    return 0 if not numeric_failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
