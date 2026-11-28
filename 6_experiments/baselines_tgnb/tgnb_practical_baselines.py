"""Realizable channel estimators on the TGn-B receiver-domain test set.

Scores LS, a validation-tuned smoother, DFT and PCA denoisers, a learned linear map and an
LMMSE with training-split mean/covariance and a per-packet noise variance estimated from the two
L-LTF symbols, next to RG-BRN V3 (its recorded per-sample errors) on the 13,824 test pairs.

Data   the retained TGn-B splits (release asset `data_tgnb_v3`): 54,000 train / 6,912 val / 13,824 test
       pairs, SNR 0:5:40 dB.  All fitting uses TRAIN, every hyper-parameter is selected on VAL, TEST is
       only scored.
Metric per-sample NMSE on the 52 active tones against `href`; per-SNR value = 10 log10 of the linear
       mean; macro = 10 log10 of the equal-weight mean of the nine per-SNR linear means; "high-SNR" =
       the same construction over 25/30/35/40 dB.

The estimator library is the repository's own copy of the workspace modules
`paper_experiments.baselines` (fit_baselines, estimate_noise_features, _covariance_lmmse, _ls, ...) and
`paper_experiments.metrics` (NMSE) in `3_simulation/`; they are imported unchanged.

Run from the repository root (about 45 s on a CPU, <= 4 threads):

    python -B 6_experiments/baselines_tgnb/tgnb_practical_baselines.py [--data-dir work/data] [--out work/baselines_tgnb]

Recorded results are never overwritten: the output directory must be new or empty of these files.
"""
import argparse
import csv
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = next(p for p in HERE.parents if (p / "tools" / "repo_root.py").is_file())

ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
ap.add_argument("--data-dir", type=Path, default=None,
                help="directory with train/val/test/dataset.npz of the release asset data_tgnb_v3 "
                     "(default: $RGBRN_TGNB_DATA, else <repo>/work/data)")
ap.add_argument("--v3-errors", type=Path, default=HERE / "recorded" / "v3_test_per_sample_nmse.csv",
                help="per-sample NMSE of RG-BRN V3 on the test split (columns split?, sample_id, ls:nmse, "
                     "tgnb_adapted:nmse); also accepts the per_sample_errors.csv written by "
                     "3_simulation/run_eval.py --method-name tgnb_adapted (columns *:linear_nmse)")
ap.add_argument("--reference-csv", type=Path, default=REPO / "7_paper_results" / "data" / "nmse_by_snr.csv",
                help="per-SNR NMSE table of the paper data; rows of LS, openwifi L-LTF and RG-BRN V3 are "
                     "copied into retained_reference_methods.csv")
ap.add_argument("--out", type=Path, default=REPO / "work" / "baselines_tgnb",
                help="output directory (default work/baselines_tgnb; files are never overwritten)")
ap.add_argument("--boot", type=int, default=1000, help="bootstrap resamples (default 1000)")
ap.add_argument("--threads", type=int, default=2, help="BLAS threads (default 2, at most 4)")
args = ap.parse_args()
if not 1 <= args.threads <= 4:
    ap.error("--threads must be 1..4")
for _v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ[_v] = str(args.threads)

sys.dont_write_bytecode = True
sys.path.insert(0, str(REPO / "3_simulation"))
import numpy as np  # noqa: E402
from paper_experiments.data import load_dataset  # noqa: E402
from paper_experiments import baselines as B  # noqa: E402
from paper_experiments.metrics import nmse_per_sample, db  # noqa: E402

DATA = args.data_dir or Path(os.environ.get("RGBRN_TGNB_DATA") or (REPO / "work" / "data"))
for split in ("train", "val", "test"):
    if not (DATA / split / "dataset.npz").is_file():
        ap.error("missing %s: extract the release asset with  python -B tools/fetch_assets.py --extract "
                 "--only data_tgnb_v3  (or pass --data-dir)" % (DATA / split / "dataset.npz"))
if args.out.resolve() == (HERE / "recorded").resolve():
    ap.error("--out must not be the directory of the recorded results")
_names = ("nmse_by_snr_practical_baselines.csv", "macro_summary_practical_baselines.csv", "retained_reference_methods.csv",
          "selection_and_diagnostics.json", "run_info.json")
_clash = [n for n in _names if (args.out / n).exists()]
if _clash:
    ap.error("refusing to overwrite %s in %s (use a new --out directory)" % (", ".join(_clash), args.out))
args.out.mkdir(parents=True, exist_ok=True)
out = args.out
t_start = time.time()

train = load_dataset(DATA / "train" / "dataset.npz")
val = load_dataset(DATA / "val" / "dataset.npz")
test = load_dataset(DATA / "test" / "dataset.npz")
mask = np.asarray(test["mask"], bool)
K = int(mask.sum())
snr_test = np.asarray(test["snr_db"], float)
levels = np.unique(snr_test)
snr_val = np.asarray(val["snr_db"], float)


def ls_of(d):
    return B._ls(np.asarray(d["h1"], np.complex128), np.asarray(d["h2"], np.complex128), mask)


def val_score(pred):  # equal samples per SNR in val (768) => mean of per-sample NMSE == equal-SNR macro (linear)
    return float(np.mean(nmse_per_sample(pred, val["href"], mask)))


def macro_db(err, snr):
    return float(db(np.mean([err[snr == l].mean() for l in levels])))


ls_val, ls_test = ls_of(val), ls_of(test)
print("val LS macro dB", db(val_score(ls_val)))

sel = {}  # selection logs

# ---------------------------------------------------------------- (1) workspace baselines, fitted on train / tuned on val
state = B.fit_baselines(train, val)  # smooth, dft(L<=16, taps 0..L-1), linear_lmmse, gate_smooth, gate_dft
for name in ("smooth", "dft", "linear_lmmse", "gate_smooth", "gate_dft"):
    m = state["models"][name]
    sel[f"ws_{name}"] = {k: v for k, v in m.items() if k in ("kind", "span", "length", "ridge", "base", "feature", "mu_db", "s_db", "selected_val_nmse")}
    sel[f"ws_{name}"]["validation_search"] = m["validation_search"]

# ---------------------------------------------------------------- (2) covariance model from TRAIN href
ref_tr = np.asarray(train["href"], np.complex128)[:, mask]
mean_c = ref_tr.mean(axis=0)
cen = ref_tr - mean_c
cov = cen.T @ cen.conj() / len(cen)
ev, evec = np.linalg.eigh(cov)
ev = np.maximum(ev, 0)
order = np.argsort(ev)[::-1]
ev, evec = ev[order], evec[:, order]
cov_model = {"mean": mean_c, "eigenvalues": ev, "eigenvectors": evec}
sel["train_covariance"] = dict(samples=int(len(cen)), trace=float(ev.sum()), mean_power_per_tone=float(np.mean(np.abs(ref_tr) ** 2)),
                               eig_top8=[float(x) for x in ev[:8]], eig_energy_fraction_top8=float(ev[:8].sum() / ev.sum()),
                               eig_energy_fraction_top16=float(ev[:16].sum() / ev.sum()))

# (a) LMMSE, estimated covariance (train) + noise variance estimated from the two L-LTF symbols themselves
feat_val, feat_test = B.estimate_noise_features(val), B.estimate_noise_features(test)
cand = []
for est in ("phasepc", "l2"):
    for sc in (0.25, 0.5, 0.7, 1.0, 1.4, 2.0, 3.0, 4.0):
        p = B._covariance_lmmse(ls_val, mask, cov_model, sc * feat_val[f"noise_var_{est}"])
        cand.append(dict(noise_estimator=est, noise_scale=sc, val_nmse_db=float(db(val_score(p)))))
best = min(cand, key=lambda r: r["val_nmse_db"])
sel["lmmse_est_cov_est_noise"] = dict(best=best, validation_search=cand)
pred_lmmse = B._covariance_lmmse(ls_test, mask, cov_model, best["noise_scale"] * feat_test[f"noise_var_{best['noise_estimator']}"])

# (a') same estimator restricted to the r dominant eigen-directions (r chosen on VAL): cheaper variant
lr_cands = []
for r in (4, 6, 8, 10, 12, 16, 24, 32, 52):
    cm = {"mean": mean_c, "eigenvalues": np.where(np.arange(len(ev)) < r, ev, 0.0), "eigenvectors": evec}
    p = B._covariance_lmmse(ls_val, mask, cm, best["noise_scale"] * feat_val[f"noise_var_{best['noise_estimator']}"])
    lr_cands.append(dict(rank=r, val_nmse_db=float(db(val_score(p)))))
blr = min(lr_cands, key=lambda r: r["val_nmse_db"])
sel["lmmse_est_cov_est_noise_lowrank"] = dict(best=blr, validation_search=lr_cands)
cm = {"mean": mean_c, "eigenvalues": np.where(np.arange(len(ev)) < blr["rank"], ev, 0.0), "eigenvectors": evec}
pred_lmmse_lr = B._covariance_lmmse(ls_test, mask, cm, best["noise_scale"] * feat_test[f"noise_var_{best['noise_estimator']}"])
# diagnostic ratio: estimated per-LTF noise variance vs the simulator's injected (time-domain) variance
inj = np.asarray(test["injected_noise_variance"], float)
ratio_rows = []
for l in levels:
    k = snr_test == l
    ratio_rows.append(dict(snr_db=float(l), est_noise_var_phasepc_mean=float(feat_test["noise_var_phasepc"][k].mean()),
                           est_noise_var_l2_mean=float(feat_test["noise_var_l2"][k].mean()), injected_time_domain_var_mean=float(inj[k].mean()),
                           ratio_phasepc_over_injected=float(feat_test["noise_var_phasepc"][k].mean() / inj[k].mean()),
                           ratio_l2_over_injected=float(feat_test["noise_var_l2"][k].mean() / inj[k].mean())))
sel["noise_estimate_vs_injected"] = ratio_rows


# (b) DFT / low-rank denoising of the dual-L-LTF LS estimate, hyper-parameters chosen on VAL
def window_operator(delays, ridge):
    delays = np.asarray(delays) % 64
    full = np.exp(-2j * np.pi * np.arange(64)[:, None] * delays[None, :] / 64)
    obs = full[mask]
    gram = obs.conj().T @ obs
    reg = float(ridge) * float(np.trace(gram).real / len(delays))
    return full @ np.linalg.solve(gram + reg * np.eye(len(delays)), obs.conj().T)


dft_cands = []
for a in (0, 2, 4, 6, 8, 12):          # window starts `a` taps before delay 0 (circular, covers receiver timing shift)
    for L in (4, 6, 8, 10, 12, 14, 16, 20, 24, 28, 32):
        for ridge in (0.0, 1e-4, 1e-2, 0.1):
            if L > K:
                continue
            op = window_operator(np.arange(-a, L - a), ridge)
            p = ls_val[:, mask] @ op.T
            dft_cands.append(dict(start_offset=-a, taps=L, ridge=ridge, val_nmse_db=float(db(val_score(p)))))
bd = min(dft_cands, key=lambda r: r["val_nmse_db"])
sel["dft_window_denoise"] = dict(best=bd, validation_search=dft_cands)
op = window_operator(np.arange(bd["start_offset"], bd["start_offset"] + bd["taps"]), bd["ridge"])
pred_dftw = ls_test[:, mask] @ op.T

rank_cands = []
for r in (2, 3, 4, 5, 6, 8, 10, 12, 16, 20, 24):
    V = evec[:, :r]
    p = np.zeros_like(ls_val)
    p[:, mask] = ((ls_val[:, mask] - mean_c) @ V.conj()) @ V.T + mean_c
    rank_cands.append(dict(rank=r, val_nmse_db=float(db(val_score(p)))))
br = min(rank_cands, key=lambda r: r["val_nmse_db"])
sel["lowrank_pca_denoise"] = dict(best=br, validation_search=rank_cands)
V = evec[:, :br["rank"]]
pred_rank = np.zeros_like(ls_test)
pred_rank[:, mask] = ((ls_test[:, mask] - mean_c) @ V.conj()) @ V.T + mean_c

# ---------------------------------------------------------------- scoring on TEST
preds = {
    "ls": (ls_test, "LS (dual-L-LTF average)", "two noisy observations, known LTS sign"),
    "ws_smooth": (B.predict_baseline("smooth", test, state), "Smoothing (span chosen on val)", "two observations; span chosen on val"),
    "ws_dft_taps0": (B.predict_baseline("dft", test, state), "Partial DFT, taps 0..L-1 (workspace baseline)", "two observations; L and ridge chosen on val"),
    "dft_window": (pred_dftw, "DFT denoising, fixed tap window (val-selected)", "two observations; tap count, window start and ridge chosen on val"),
    "lowrank_pca": (pred_rank, "Low-rank (PCA) denoising, rank from val", "TRAIN covariance eigenbasis; rank chosen on val; no noise estimate"),
    "linear_wiener": (B.predict_baseline("linear_lmmse", test, state), "Learned linear map h1,h2 -> href (workspace linear LMMSE)", "TRAIN second-order statistics; ridge chosen on val; no per-sample noise estimate"),
    "lmmse_est_cov_est_noise": (pred_lmmse, "LMMSE, train covariance + noise estimated from L-LTF pair", "TRAIN channel mean/covariance; per-packet noise variance estimated from the two L-LTF symbols (no SNR label, no true noise)"),
    "lmmse_est_cov_est_noise_lowrank": (pred_lmmse_lr, "LMMSE as above, only r dominant eigen-directions (r from val)", "as above; rank r chosen on val"),
    "gate_dft_phasepc": (B.predict_baseline("gate_dft", test, state), "DFT blended with LS by estimated-SNR gate", "two observations; gate params chosen on val"),
}
err = {k: nmse_per_sample(v[0], test["href"], mask) for k, v in preds.items()}

# RG-BRN V3: per-sample NMSE of the recorded evaluation of the shipped model, aligned by sample_id
with args.v3_errors.open(newline="", encoding="utf-8") as f:
    rows = [r for r in csv.DictReader(f) if r.get("split", "test") == "test"]
ps = {r["sample_id"]: r for r in rows}
sid = [str(s) for s in test["sample_id"]]
assert set(sid) == set(ps) and len(sid) == len(ps), "sample id mismatch"
def _column(name):  # the V3 evaluation writes `<method>:nmse`, run_eval.py writes `<method>:linear_nmse`
    for c in (name + ":nmse", name + ":linear_nmse"):
        if c in rows[0]:
            return c
    raise SystemExit("no %s:nmse / %s:linear_nmse column in %s" % (name, name, args.v3_errors))


c_v3, c_ls = _column("tgnb_adapted"), _column("ls")
v3 = np.array([float(ps[s][c_v3]) for s in sid])
ls_chk = np.array([float(ps[s][c_ls]) for s in sid])
assert np.allclose(ls_chk, err["ls"], rtol=1e-6, atol=1e-12), "LS differs from the recorded evaluation"
err_all = dict(err)
err_all["rgbrn_v3"] = v3
print("macro dB:", {k: round(macro_db(v, snr_test), 3) for k, v in err_all.items()})

# bootstrap (sample-level; every test observation is a distinct physical channel), common indices for paired CIs
rng = np.random.default_rng(20261009)
idx = {l: np.flatnonzero(snr_test == l) for l in levels}
boot = {l: rng.integers(0, len(idx[l]), size=(args.boot, len(idx[l]))) for l in levels}


def boot_means(e):
    return np.stack([e[idx[l]][boot[l]].mean(axis=1) for l in levels], axis=1)  # (B, 9)


bm = {k: boot_means(v) for k, v in err_all.items()}
hi = np.array([l >= 25 for l in levels])

labels = {k: v[1] for k, v in preds.items()}
labels["rgbrn_v3"] = "RG-BRN (V3, deployed checkpoint)"
knows = {k: v[2] for k, v in preds.items()}
knows["rgbrn_v3"] = "two observations; trained on TGn-B train split (54,000), epoch chosen on val"

rows_snr, rows_macro = [], []
for k, e in err_all.items():
    per = np.array([e[snr_test == l].mean() for l in levels])
    lo = np.quantile(db(bm[k]), 0.025, axis=0)
    hiq = np.quantile(db(bm[k]), 0.975, axis=0)
    for i, l in enumerate(levels):
        rows_snr.append(dict(method=k, label=labels[k], snr_db=float(l), count=int((snr_test == l).sum()), nmse_db=float(db(per[i])),
                             ci_low_db=float(lo[i]), ci_high_db=float(hiq[i])))
    mac = float(db(per.mean()))
    mb = db(bm[k].mean(axis=1))
    h25 = float(db(per[hi].mean()))
    hb = db(bm[k][:, hi].mean(axis=1))
    d_v3 = db(bm[k].mean(axis=1)) - db(bm["rgbrn_v3"].mean(axis=1))
    rows_macro.append(dict(method=k, label=labels[k], knows=knows[k], macro_nmse_db=mac,
                           macro_ci_low_db=float(np.quantile(mb, .025)), macro_ci_high_db=float(np.quantile(mb, .975)),
                           highsnr_ge25_macro_db=h25, hs_ci_low_db=float(np.quantile(hb, .025)), hs_ci_high_db=float(np.quantile(hb, .975)),
                           gain_vs_ls_db=float(macro_db(err_all["ls"], snr_test) - mac),
                           macro_minus_v3_db=float(mac - macro_db(v3, snr_test)),
                           macro_minus_v3_ci_low_db=float(np.quantile(d_v3, .025)), macro_minus_v3_ci_high_db=float(np.quantile(d_v3, .975))))
for r in rows_macro:
    r["selected_hyperparameters"] = json.dumps({
        "ls": None, "rgbrn_v3": None,
        "ws_smooth": {"span": sel["ws_smooth"]["span"]},
        "ws_dft_taps0": {"taps": sel["ws_dft"]["length"], "ridge": sel["ws_dft"]["ridge"]},
        "dft_window": {k: sel["dft_window_denoise"]["best"][k] for k in ("taps", "start_offset", "ridge")},
        "lowrank_pca": {"rank": sel["lowrank_pca_denoise"]["best"]["rank"]},
        "linear_wiener": {"ridge": sel["ws_linear_lmmse"]["ridge"]},
        "lmmse_est_cov_est_noise": {k: sel["lmmse_est_cov_est_noise"]["best"][k] for k in ("noise_estimator", "noise_scale")},
        "lmmse_est_cov_est_noise_lowrank": {"rank": sel["lmmse_est_cov_est_noise_lowrank"]["best"]["rank"]},
        "gate_dft_phasepc": {k: sel["ws_gate_dft"][k] for k in ("mu_db", "s_db")},
    }[r["method"]])


def write(path, rows):
    with Path(path).open("x", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


try:
    write(out / "nmse_by_snr_practical_baselines.csv", rows_snr)
    write(out / "macro_summary_practical_baselines.csv", rows_macro)

    # reference methods of the paper data (LS, openwifi L-LTF smoothing, RG-BRN V3), copied from the tracked
    # per-SNR table of the same test set, not recomputed here
    with args.reference_csv.open(newline="", encoding="utf-8") as f:
        t1 = list(csv.DictReader(f))
    try:
        src_name = args.reference_csv.resolve().relative_to(REPO).as_posix()
    except ValueError:
        src_name = args.reference_csv.name
    ref_rows = []
    for m in ("ls", "openwifi_lltf", "tgnb_adapted"):
        s = sorted((r for r in t1 if r["method"] == m), key=lambda r: float(r["snr_db"]))
        assert len(s) == len(levels), "reference table incomplete for " + m
        nm = np.array([float(r["nmse_db"]) for r in s])
        ref_rows.append(dict(method=m, label=s[0]["label"], macro_nmse_db=float(10 * np.log10((10 ** (nm / 10)).mean())),
                             per_snr_nmse_db=json.dumps([round(float(x), 3) for x in nm]), source=src_name))
    write(out / "retained_reference_methods.csv", ref_rows)
    (out / "selection_and_diagnostics.json").write_text(json.dumps(sel, indent=1, default=float), encoding="utf-8")
    (out / "run_info.json").write_text(json.dumps(dict(
        wall_seconds=round(time.time() - t_start, 1), n_train=len(train["h1"]), n_val=len(val["h1"]), n_test=len(test["h1"]),
        snr_levels=[float(x) for x in levels], bootstrap=args.boot, bootstrap_seed=20261009,
        split_identity_note="every observation is a distinct physical channel_id; bootstrap resamples observations within SNR"), indent=1), encoding="utf-8")
except FileExistsError as exc:
    sys.exit("refusing to overwrite an existing result: %s (use a new --out directory)" % exc)
print("done in %.1f s" % (time.time() - t_start))
for r in rows_macro:
    print("%-34s macro %8.3f  hi25 %8.3f  vs V3 %+6.3f" % (r["method"], r["macro_nmse_db"], r["highsnr_ge25_macro_db"], r["macro_minus_v3_db"]))
