"""PROTOCOL.md Sec. 7-8: evaluate the six LS-augmented DNN checkpoints once and compare.

All prediction and metric functions are the existing ones, imported unchanged:
  paper_experiments.models.predict / load_checkpoint (deployed V3 only),
  3_simulation/baselines/evaluate_tgnb_receiver_model.summarize_predictions   (E1-E3),
  6_experiments/ablation/stress_phase.rotate / summarize                      (E4),
  6_experiments/ablation_af/eval_af_zero_shot.summary_rows                    (E5).
The new checkpoints are loaded here because the stock loader does not accept their configuration.
The evaluator needs its three fixed method slots; here "retained_receiver_v2" holds the DEPLOYED V3 model and
"tgnb_adapted" holds the scored candidate.  Every output row is relabelled (LS / deployed_V3 / run name).
Nothing is written before all harness checks of Sec. 7 have passed.

usage (repository root):
  python -B 6_experiments/lsdnn_baseline/eval_mlp.py                        # runs below work/lsdnn_baseline/runs
  python -B 6_experiments/lsdnn_baseline/eval_mlp.py --source recorded      # the shipped checkpoints (recorded/checkpoints)
Output: work/lsdnn_baseline/results (never recorded/).  Needs the assets data_tgnb_v3 and tgn_af_data_mixed.  The
recorded run used a GPU (84 s); on a CPU the common-phase stress of the deployed network alone takes several minutes.

Differences to the script of the campaign (metric and prediction code unchanged): repository locations, option
--source / --device / --out, comparator values read from ../ablation/recorded and ../ablation_af/recorded, the
dataset-metadata protocol check recorded as skipped when the generation sources named inside the metadata are not in
the checkout (as in ../ablation/evaluate_ckpt.py), and harness check 2 tolerance --af-tol for non-GPU devices.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True
import lsdnn_common as L  # noqa: E402
sys.path.insert(0, str(HERE.parent / "ablation_af"))

import numpy as np  # noqa: E402
import torch  # noqa: E402

import mlp_model  # noqa: E402
import train_mlp  # noqa: E402
import stress_phase as stress  # noqa: E402  (6_experiments/ablation)
import eval_af_zero_shot as afmod  # noqa: E402  (6_experiments/ablation_af)
from paper_experiments.data import assert_disjoint, file_sha256, load_dataset  # noqa: E402
from paper_experiments.metrics import nmse_per_sample  # noqa: E402
from paper_experiments.models import load_checkpoint, predict  # noqa: E402
import evaluate_tgnb_receiver_model as ev  # noqa: E402  (frozen evaluator, imported unchanged)

V3_TGNB_MACRO_DB = -22.565856
V3_AF_MACRO_DB = -17.581
RUN_NAMES = [f"{v}_s{s}" for v, s in train_mlp.QUEUE]
SNRS = list(range(0, 41, 5))
PHASES = list(stress.PHASES)
PROFILES = list(afmod.PROFILES)
COMPARATORS = {"deployed_V3": ["_v3"], "LS": ["_ls"],
               "bin_pc (RG-BRN single stage)": ["bin_pc_s1", "bin_pc_s2", "bin_pc_s3"],
               "fp32_pc": ["fp32_pc_s1", "fp32_pc_s2"],
               "bin_nogate": ["bin_nogate_s1", "bin_nogate_s2"]}
METRICS = (["tgnb_test_macro_db", "tgnb_val_macro_db", "tgnb_test_ge25_db"]
           + [f"tgnb_test_snr{s}_db" for s in SNRS]
           + [f"phase{p}_macro_db" for p in PHASES] + ["phase60_ge25_db"]
           + ["af_macro_db", "bf_macro_db", "af_ge25_db", "af_0_15_db"]
           + [f"af_{p}_macro_db" for p in PROFILES])
COST = ["params", "real_macs", "logical_binary_products", "storage_bytes", "best_epoch", "train_seconds"]


def read_csv(path):
    with open(path, encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def write_csv(path, rows):
    rows = list(rows)
    keys = []
    for row in rows:
        keys += [k for k in row if k not in keys]
    with Path(path).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=keys)
        writer.writeheader()
        writer.writerows(rows)


def score(label, seed, model, data, v3_cache, device):
    """E1-E5 for one model.  data = dict(val=..., test=..., af=...)."""
    out = dict(macro_rows=[], summary_rows=[], phase_rows=[])
    values = {}
    for split in ("val", "test"):
        ds = data[split]
        preds = {"ls": (ds["h1"] + ds["h2"]) * 0.5, "retained_receiver_v2": v3_cache[split],
                 "tgnb_adapted": v3_cache[split] if model is None else predict(model, ds, batch_size=128, device=device)}
        summ = ev.summarize_predictions(ds, preds, high_snr_db=25.0, equalizer_tau=0.05,
                                        bootstrap=1000, seed=20261009)
        # LS rows are stored once, from the V3 call (whose candidate slot is the V3 model itself).
        for slot, name in [("tgnb_adapted", label)] + ([("ls", "LS")] if label == "deployed_V3" else []):
            out["macro_rows"] += [dict(m, method=name) for m in summ["macro_summary"] if m["method"] == slot]
            out["summary_rows"] += [
                dict(r, method=name, gain_vs_deployed_v3_db=r["gain_vs_v2_db"],
                     fraction_worse_than_deployed_v3=r["fraction_worse_than_v2"])
                for r in summ["summary"] if r["method"] == slot and r["grouping"] in ("all", "high_snr", "snr")]
        macro = {m["method"]: m["equal_snr_mean_db"] for m in summ["macro_summary"] if m["metric"] == "nmse"}
        values[f"tgnb_{split}_macro_db"] = macro["tgnb_adapted"]
        if split == "test":
            own = [r for r in summ["summary"] if r["method"] == "tgnb_adapted" and r["metric"] == "nmse"]
            values["tgnb_test_ge25_db"] = next(r for r in own if r["grouping"] == "high_snr")["linear_mean_db"]
            for r in own:
                if r["grouping"] == "snr":
                    values[f"tgnb_test_snr{int(r['snr_db'])}_db"] = r["linear_mean_db"]
            values["_test_macro_ls_db"] = macro["ls"]

    test = data["test"]
    mask = np.asarray(test["mask"], bool)
    snr = np.asarray(test["snr_db"], float)
    levels = np.unique(snr)

    def phase_rows(run, predictor):
        rows = []
        for phi in PHASES:
            sh = stress.rotate(test, phi)
            err = nmse_per_sample(predictor(sh), sh["href"], mask)
            per, macro, high = stress.summarize(err, snr, levels)
            row = dict(run=run, seed=seed if run != "LS" else "", phase_deg=phi,
                       equivalent_cfo_khz=round(phi / 360.0 / (stress.T_SYM_US * 1e-6) / 1e3, 4),
                       macro_nmse_db=macro, highsnr_ge25_db=high)
            row.update({f"nmse_db_snr{int(l)}": per[float(l)] for l in levels})
            rows.append(row)
        return rows

    used = model if model is not None else v3_cache["model"]
    rows = phase_rows(label, lambda sh: predict(used, sh, batch_size=128, device=device))
    out["phase_rows"] = rows
    for r in rows:
        values[f"phase{r['phase_deg']}_macro_db"] = r["macro_nmse_db"]
    values["phase60_ge25_db"] = next(r for r in rows if r["phase_deg"] == 60)["highsnr_ge25_db"]

    af = data["af"]
    af_mask = np.asarray(af["mask"], bool)
    af_snr = np.asarray(af["snr_db"], float)
    af_prof = np.asarray([str(x) for x in af["profile"]])
    err = nmse_per_sample(predict(used, af, batch_size=128, device=device), af["href"], af_mask)
    per, summ_row = afmod.summary_rows(label, seed, label, err, af_prof, af_snr)
    out["af_per_profile"], out["af_summary"], out["af_error"] = per, summ_row, err
    values.update(af_macro_db=summ_row["af_macro_db"], bf_macro_db=summ_row["bf_macro_db"],
                  af_ge25_db=summ_row["af_highsnr_ge25_db"], af_0_15_db=summ_row["af_band_0_15_db"])
    for r in per:
        values[f"af_{r['profile']}_macro_db"] = r["macro_nmse_db"]
    if label == "deployed_V3":
        ls_phase = phase_rows("LS", lambda sh: (sh["h1"] + sh["h2"]) * 0.5)
        ls_err = nmse_per_sample((af["h1"] + af["h2"]) * 0.5, af["href"], af_mask)
        ls_per, ls_summ = afmod.summary_rows("LS", "", "LS", ls_err, af_prof, af_snr)
        out.update(ls_phase_rows=ls_phase, ls_af_per_profile=ls_per, ls_af_summary=ls_summ, ls_af_error=ls_err)
    out["values"] = values
    return out


def run_files(source, name):
    """(job_meta, summary, history, checkpoint path, expected SHA-256) of one run."""
    base = L.RUNS / name if source == "runs" else L.RECORDED / "runs" / name
    meta = json.loads((base / "job_meta.json").read_text(encoding="utf-8"))
    summary = json.loads((base / "train/summary.json").read_text(encoding="utf-8"))
    if source == "runs":
        history = json.loads((base / "train/history.json").read_text(encoding="utf-8"))
        return meta, summary, history, base / "train/best.pt", summary["checkpoint_sha256"]
    curves = [r for r in read_csv(L.RECORDED / "training_curves.csv") if r["run"] == name]
    history = [dict(epoch=int(r["epoch"]), training_loss=float(r["training_loss"]), linear_mean_nmse_db=float(r["val_nmse_db"]),
                    mean_linear_nmse=10 ** (float(r["val_nmse_db"]) / 10), epoch_seconds=float(r["epoch_seconds"])) for r in curves]
    prov = json.loads((L.RECORDED / "checkpoints/provenance.json").read_text(encoding="utf-8"))["checkpoints"][name]
    if prov["source_checkpoint_sha256"] != summary["checkpoint_sha256"]:
        raise SystemExit(f"{name}: provenance does not name the checkpoint of the recorded run")
    return meta, summary, history, L.RECORDED / "checkpoints" / prov["file"], prov["portable_checkpoint_sha256"]


def load_new_checkpoint(source, name, device):
    """Harness check 4, then strict load of one new checkpoint."""
    meta, summary, history, path, expected = run_files(source, name)
    sha = file_sha256(path)
    if meta.get("status") != "completed" or summary.get("status") != "completed" or len(history) != train_mlp.EPOCHS:
        raise SystemExit(f"{name}: training is not complete")
    if sha != expected or (source == "runs" and sha != meta["checkpoint_sha256"]):
        raise SystemExit(f"HARNESS CHECK 4 FAILED for {name}: checkpoint SHA-256 differs")
    saved = torch.load(path, map_location="cpu", weights_only=False)
    model = mlp_model.build_mlp(saved["model_config"])
    model.load_state_dict(saved["sd"], strict=True)
    best = min(history, key=lambda r: r["mean_linear_nmse"])
    if saved["epoch"] != best["epoch"]:
        raise SystemExit(f"{name}: checkpoint epoch differs from the history minimum")
    return model.to(device).eval(), meta, summary, history, best, sha


def comparator_values():
    """Recorded files of ../ablation and ../ablation_af only.  Items that those files do not hold are marked 'missing'."""
    rows, sources = {}, {}
    af_sum_path = L.AF_RECORDED / "af_zero_shot_summary.csv"
    af_per_path = L.AF_RECORDED / "af_zero_shot_per_profile.csv"
    stress_path = L.ABL_RECORDED / "ablation_phase_stress.csv"

    def remember(path):
        sources[L.C.rel(path)] = file_sha256(path)

    for path in (af_sum_path, af_per_path, stress_path):
        remember(path)
    af_sum = {r["run"]: r for r in read_csv(af_sum_path)}
    af_per = read_csv(af_per_path)
    frames = read_csv(stress_path)

    def add_af(row, run):
        if run in af_sum:
            s = af_sum[run]
            row.update(af_macro_db=float(s["af_macro_db"]), bf_macro_db=float(s["bf_macro_db"]),
                       af_ge25_db=float(s["af_highsnr_ge25_db"]), af_0_15_db=float(s["af_band_0_15_db"]))
            for r in af_per:
                if r["run"] == run:
                    row[f"af_{r['profile']}_macro_db"] = float(r["macro_nmse_db"])

    def add_phase(row, frame):
        for r in frame:
            row[f"phase{int(float(r['phase_deg']))}_macro_db"] = float(r["macro_nmse_db"])
            if int(float(r["phase_deg"])) == 60:
                row["phase60_ge25_db"] = float(r["highsnr_ge25_db"])

    for group, runs in COMPARATORS.items():
        for run in runs:
            row = {}
            frame = [r for r in frames if r["run"] == run]
            add_phase(row, frame)
            if run in ("_v3", "_ls"):
                zero = next(r for r in frame if int(float(r["phase_deg"])) == 0)
                row["tgnb_test_macro_db"] = float(zero["macro_nmse_db"])
                row["tgnb_test_ge25_db"] = float(zero["highsnr_ge25_db"])
                for s in SNRS:
                    row[f"tgnb_test_snr{s}_db"] = float(zero[f"nmse_db_snr{s}"])
                seed = 11 if run == "_v3" else ""
                if run == "_v3":
                    path = L.ABL_RECORDED / "runs/bin_pc_s1/result.json"
                    base = json.loads(path.read_text(encoding="utf-8"))
                    for key, src in (("params", "params_total"), ("real_macs", "real_conv_macs"),
                                     ("logical_binary_products", "logical_binary_products"), ("storage_bytes", "packed_bytes")):
                        row[key] = base[src]  # same architecture as the single-stage binary runs
            else:
                path = L.ABL_RECORDED / "runs" / run / "result.json"
                remember(path)
                res = json.loads(path.read_text(encoding="utf-8"))
                seed = res["seed"]
                row.update(tgnb_test_macro_db=res["test_macro_nmse_db"],
                           tgnb_val_macro_db=res["val_macro_nmse_db_frozen_eval"],
                           tgnb_test_ge25_db=res["test_high_snr_ge25_db"],
                           params=res["params_total"], real_macs=res["real_conv_macs"],
                           logical_binary_products=res["logical_binary_products"], storage_bytes=res["packed_bytes"],
                           best_epoch=res["best_epoch"], train_seconds=res["train_elapsed_seconds_sum_epochs"])
                for s in SNRS:
                    row[f"tgnb_test_snr{s}_db"] = res["per_snr_test_nmse_db"][str(s)]
            add_af(row, run)
            rows[run] = dict(group=group, run=run, seed=seed, source="recorded result files", **row)
    return rows, sources


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", choices=["runs", "recorded"], default="runs")
    ap.add_argument("--device", default="cuda")
    ap.add_argument("--out", type=Path, default=L.OUT / "results")
    ap.add_argument("--af-tol", type=float, default=None,
                    help="tolerance of harness check 2 on the deployed network (default 1e-8 on cuda as recorded, 1e-2 on cpu)")
    a = ap.parse_args(argv)
    if L.RECORDED in (a.out.resolve(), *a.out.resolve().parents):
        raise SystemExit("refusing to write into the tracked recorded/ folder")
    if (a.out / "check.json").exists():
        raise SystemExit("output directory already holds results: %s (choose a new --out)" % a.out)
    t0 = time.time()
    started = datetime.now(timezone.utc).isoformat()
    torch.set_num_threads(3)
    torch.backends.cudnn.allow_tf32 = False
    torch.backends.cuda.matmul.allow_tf32 = False
    torch.backends.cudnn.deterministic = True
    torch.backends.cudnn.benchmark = False
    device = a.device
    af_tol = a.af_tol if a.af_tol is not None else (1e-8 if device.startswith("cuda") else 1e-2)
    hashes = dict(data=L.check_data_files(("train", "val", "test", "af")), sources=L.check_sources())

    train = load_dataset(L.data_path("train"))
    data = {"val": load_dataset(L.data_path("val")), "test": load_dataset(L.data_path("test")),
            "af": load_dataset(L.data_path("af"))}
    assert_disjoint(train, data["val"], data["test"])
    assert len(train["h1"]) == 54000 and len(data["val"]["h1"]) == 6912 and len(data["test"]["h1"]) == 13824
    try:
        protocol = ev.validate_tgnb_protocol({"train": train, "val": data["val"], "test": data["test"]})
    except ValueError as exc:
        if "generation source changed or missing" not in str(exc):
            raise
        protocol = dict(status="skipped: " + str(exc))
    del train
    af_prof = np.asarray([str(x) for x in data["af"]["profile"]])
    assert len(af_prof) == 13824 and all((af_prof == p).sum() == 2304 for p in PROFILES)

    # ---- pipeline check on the deployed checkpoint (harness checks 1 and 2) ----
    t = time.time()
    v3, v3_cfg, _ = load_checkpoint(L.C.V3_CKPT, device=device)
    cache = {"model": v3}
    for split in ("val", "test"):
        cache[split] = predict(v3, data[split], batch_size=128, device=device)
    v3_out = score("deployed_V3", 11, None, data, cache, device)
    check1 = v3_out["values"]["tgnb_test_macro_db"] - V3_TGNB_MACRO_DB
    ref = afmod.retained_errors(L.RETAINED_AF_CSV, [str(x) for x in data["af"]["sample_id"]])
    check2_ls = float(np.max(np.abs(v3_out["ls_af_error"] - ref["ls:linear_nmse"])))
    check2_v3 = float(np.max(np.abs(v3_out["af_error"] - ref["RG-BRN-TGnB:linear_nmse"])))
    af_v3 = v3_out["af_summary"]["af_macro_db"]
    print(f"V3 TGn-B test macro {v3_out['values']['tgnb_test_macro_db']:.6f} dB (diff {check1:+.2e}); "
          f"A-F macro {af_v3:.6f} dB; per-sample max diff LS {check2_ls:.2e}, V3 {check2_v3:.2e}", flush=True)
    if abs(check1) > 1e-4:
        raise SystemExit("HARNESS CHECK 1 FAILED")
    if not (check2_ls <= 1e-8 and check2_v3 <= af_tol):
        raise SystemExit("HARNESS CHECK 2 FAILED")
    if abs(af_v3 - V3_AF_MACRO_DB) > 5e-4:
        raise SystemExit("PIPELINE CHECK FAILED: A-F macro of the deployed checkpoint")
    v3_seconds = time.time() - t

    scored, infos = {}, {}
    for name in RUN_NAMES:
        t = time.time()
        model, meta, summary, history, best, sha = load_new_checkpoint(a.source, name, device)
        out = score(name, meta["seed"], model, data, cache, device)
        diff = out["values"]["phase0_macro_db"] - out["values"]["tgnb_test_macro_db"]
        if abs(diff) > 1e-4:
            raise SystemExit(f"HARNESS CHECK 3 FAILED for {name}: {diff}")
        scored[name] = out
        infos[name] = dict(meta=meta, summary=summary, history=history, best=best, sha=sha,
                           check3_diff_db=diff, eval_seconds=time.time() - t,
                           counts=mlp_model.check_variant_counts(meta["variant"]))
        v = out["values"]
        print(f"{name:10s} TGn-B {v['tgnb_test_macro_db']:.4f}  40 dB {v['tgnb_test_snr40_db']:.4f}  "
              f"phase60 {v['phase60_macro_db']:.4f}  A-F {v['af_macro_db']:.4f}  ({time.time() - t:.1f} s)", flush=True)

    # ---- all harness checks passed: write results ----
    comp, comp_sources = comparator_values()
    OUT = a.out
    OUT.mkdir(parents=True, exist_ok=True)
    main_rows, all_rows = [], []
    for name in sorted(RUN_NAMES):
        info, v = infos[name], scored[name]["values"]
        variant, seed = info["meta"]["variant"], info["meta"]["seed"]
        cost = dict(params=info["counts"]["params"], real_macs=info["counts"]["macs"], logical_binary_products=0,
                    storage_bytes=info["counts"]["fp32_bytes"], best_epoch=info["best"]["epoch"],
                    train_seconds=info["summary"]["elapsed_seconds"])
        main_rows.append(dict(variant=variant, id=mlp_model.VARIANTS[variant]["label"], run=name, seed=seed, **cost,
                              job_wall_seconds=info["meta"]["job_wall_seconds_this_process"],
                              resumed=info["meta"]["resumed"], best_val_nmse_db=info["best"]["linear_mean_nmse_db"],
                              final_epoch_val_nmse_db=info["history"][-1]["linear_mean_nmse_db"],
                              **{m: v[m] for m in METRICS}, checkpoint_sha256=info["sha"]))
        all_rows.append(dict(group=variant, run=name, seed=seed, source="this evaluation", **cost,
                             **{m: v[m] for m in METRICS}))
    for run, row in comp.items():
        all_rows.append({k: row.get(k, "missing") for k in ["group", "run", "seed", "source"] + COST + METRICS})
    write_csv(OUT / "mlp_baseline_results.csv", main_rows)
    write_csv(OUT / "all_runs_values.csv", all_rows)

    groups = ["lsdnn1", "lsdnn2"] + list(COMPARATORS)
    aggregate = {}
    agg_rows = []
    for group in groups:
        members = [r for r in all_rows if r["group"] == group]
        for metric in METRICS + COST:
            present = [r for r in members if r.get(metric, "missing") != "missing"]
            row = dict(group=group, metric=metric, n_seeds=len(members),
                       seeds=" ".join(str(r["seed"]) for r in members))
            if len(present) != len(members):
                row.update(mean="missing", sample_sd="missing", min="missing", max="missing", values="missing")
            else:
                x = np.asarray([r[metric] for r in present], float)
                aggregate[(group, metric)] = float(x.mean())
                row.update(mean=float(x.mean()), sample_sd=float(x.std(ddof=1)) if len(x) > 1 else "",
                           min=float(x.min()), max=float(x.max()),
                           values=";".join(repr(float(a_)) for a_ in x))
            agg_rows.append(row)
    write_csv(OUT / "variant_aggregate.csv", agg_rows)

    diff_rows = []
    for variant in ("lsdnn1", "lsdnn2"):
        for comparator in COMPARATORS:
            for metric in METRICS:
                x = aggregate.get((variant, metric))
                y = aggregate.get((comparator, metric))
                diff_rows.append(dict(variant=variant, comparator=comparator, metric=metric, variant_mean_db=x,
                                      comparator_mean_db="missing" if y is None else y,
                                      variant_minus_comparator_db="missing" if y is None else x - y,
                                      sign="positive: variant has higher (worse) NMSE than comparator"))
    write_csv(OUT / "differences_vs_comparators.csv", diff_rows)

    outputs = [v3_out] + [scored[n] for n in RUN_NAMES]
    write_csv(OUT / "tgnb_macro_summary.csv", [r for o in outputs for r in o["macro_rows"]])
    keys = ["split", "metric", "method", "grouping", "profile", "snr_db", "count", "mean_linear", "linear_mean_db",
            "mean_ci_low_db", "mean_ci_high_db", "gain_vs_ls_db", "gain_vs_ls_ci_low_db", "gain_vs_ls_ci_high_db",
            "gain_vs_deployed_v3_db", "p95_linear", "fraction_worse_than_ls", "fraction_worse_than_deployed_v3",
            "independent_channels", "bootstrap_repetitions"]
    summary_rows = [{k: r[k] for k in keys} for o in outputs for r in o["summary_rows"]]
    write_csv(OUT / "tgnb_summary_rows.csv", summary_rows)
    write_csv(OUT / "tgnb_per_snr.csv", [r for r in summary_rows if r["grouping"] == "snr" and r["metric"] == "nmse"])
    write_csv(OUT / "phase_stress.csv",
              [r for o in outputs for r in o["phase_rows"]] + v3_out["ls_phase_rows"])
    write_csv(OUT / "af_zero_shot_per_profile.csv",
              v3_out["ls_af_per_profile"] + [r for o in outputs for r in o["af_per_profile"]])
    write_csv(OUT / "af_zero_shot_summary.csv", [v3_out["ls_af_summary"]] + [o["af_summary"] for o in outputs])
    write_csv(OUT / "training_curves.csv",
              [dict(run=n, epoch=r["epoch"], training_loss=r["training_loss"], val_nmse_db=r["linear_mean_nmse_db"],
                    epoch_seconds=r["epoch_seconds"]) for n in RUN_NAMES for r in infos[n]["history"]])

    # informational: recomputed LS / V3 values against the recorded comparator files
    recomputed = {"_v3": v3_out["values"]}
    ls_values = {f"phase{r['phase_deg']}_macro_db": r["macro_nmse_db"] for r in v3_out["ls_phase_rows"]}
    ls_values.update(af_macro_db=v3_out["ls_af_summary"]["af_macro_db"],
                     bf_macro_db=v3_out["ls_af_summary"]["bf_macro_db"],
                     tgnb_test_macro_db=v3_out["values"]["_test_macro_ls_db"])
    recomputed["_ls"] = ls_values
    retained_diff = {run: max(abs(values[m] - comp[run][m]) for m in METRICS if m in values and m in comp[run])
                     for run, values in recomputed.items()}
    check = dict(started_utc=started, finished_utc=datetime.now(timezone.utc).isoformat(), source=a.source, device=device,
                 seconds=time.time() - t0, v3_check_seconds=v3_seconds,
                 eval_seconds_per_run={n: infos[n]["eval_seconds"] for n in RUN_NAMES},
                 input_sha256=hashes, comparator_source_sha256=comp_sources,
                 harness=dict(check1_diff_db=check1, check2_ls=check2_ls, check2_v3=check2_v3, check2_v3_tolerance=af_tol,
                              check3_diff_db={n: infos[n]["check3_diff_db"] for n in RUN_NAMES}),
                 own_source_sha256={p: file_sha256(HERE / p) for p in ("mlp_model.py", "train_mlp.py", "eval_mlp.py")},
                 protocol_sha256=file_sha256(HERE / "PROTOCOL.md"),
                 tgnb_protocol_check=protocol["status"], v3_config=v3_cfg.to_dict(),
                 recomputed_ls_v3_vs_retained_max_abs_diff_db=retained_diff,
                 environment=train_mlp.environment(),
                 results_sha256={p.name: file_sha256(p) for p in sorted(OUT.glob("*.csv"))})
    (OUT / "check.json").write_text(json.dumps(check, indent=2), encoding="utf-8")
    print("recorded comparator agreement (max |diff| dB):", retained_diff)
    for group in groups:
        def f(metric):
            value = aggregate.get((group, metric))
            return "missing" if value is None else f"{value:.4f}"
        print(f"{group:30s} TGn-B {f('tgnb_test_macro_db')}  40 dB {f('tgnb_test_snr40_db')}  "
              f"phase60 {f('phase60_macro_db')}  A-F {f('af_macro_db')}  >=25 {f('tgnb_test_ge25_db')}")
    print(f"done in {time.time() - t0:.1f} s", flush=True)


if __name__ == "__main__":
    main()
