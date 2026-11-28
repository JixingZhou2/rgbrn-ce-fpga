#!/usr/bin/env python3
"""Covariance-based baselines on the six TGn profiles A-F, scored against RG-BRN.

Estimators (every one sees only the two noisy L-LTF observations at inference):
  ls            dual-L-LTF average
  openwifi_lltf retained openwifi 3-tone smoother (floating-point algorithm, no fitting)
  pca_mixed     rank-r PCA denoiser fitted on the mixed A-F train split (rank chosen on mixed val)
  lmmse_zs      estimated-covariance LMMSE fitted on the TGn-B train split, applied zero-shot to A-F
  lmmse_pooled  the same LMMSE fitted on the MIXED A-F train split (one covariance for all profiles)
Retained RG-BRN rows: per-sample errors of the A-F evaluation
(6_experiments/tgn_af/eval/af_test/per_sample_errors.csv, columns RG-BRN-TGnB / RG-BRN-MixedAF).

Metric (EVAL_METHOD): per-sample NMSE on the 52 active tones; per-SNR value = 10 log10(linear mean over the
256 pairs of a profile and SNR); profile macro = 10 log10(equal-weight mean of the nine per-SNR linear
means); A-F macro = the same construction on the pooled 13,824 pairs (equal to 10 log10 of the mean of the
six per-profile linear macros); high-SNR = the four levels >= 25 dB.  95 % intervals: 1,000 paired
bootstrap resamples (seed 20261009) of the 256 pairs inside every (profile, SNR) cell.

Run from the repository root (about 30-45 s on 4 CPU threads, < 3 GB RAM, no GPU):

    python -B 6_experiments/af_baselines/af_baselines.py [--out work/af_baselines]
            [--assets-root <dir>]        # directory that holds work/data and work/tgn_af/data (default: repo root)

Inputs are the release assets `data_tgnb_v3`, `tgn_af_data_mixed`, `tgn_af_data_per_profile`
(python -B tools/fetch_assets.py --extract --only data_tgnb_v3,tgn_af_data_mixed,tgn_af_data_per_profile)
and the tracked files of 6_experiments/tgn_af/eval/.  Outputs go to --out (a new directory; existing files
are never overwritten, and the recorded results are never a valid --out).
"""
import os

for _v in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_v] = "4"
import argparse
import csv
import json
import platform
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
_TOOLS = next(p for p in HERE.parents if (p / "tools" / "repo_root.py").is_file()) / "tools"
sys.path.insert(0, str(_TOOLS))
import repo_root as rr  # noqa: E402

ROOT = rr.repo_root(HERE)
SIM = ROOT / "3_simulation"
sys.path.insert(0, str(SIM))                 # paper_experiments.{data,baselines,metrics}
sys.path.insert(0, str(SIM / "baselines"))   # evaluate_openwifi_nominal.predict_openwifi_lltf

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from paper_experiments.data import load_dataset, file_sha256  # noqa: E402
from paper_experiments import baselines as B  # noqa: E402
from paper_experiments.metrics import nmse_per_sample, db  # noqa: E402
from evaluate_openwifi_nominal import predict_openwifi_lltf  # noqa: E402

LETTERS = "ABCDEF"
SNRS = [0.0, 5.0, 10.0, 15.0, 20.0, 25.0, 30.0, 35.0, 40.0]
HI = [i for i, s in enumerate(SNRS) if s >= 25]
SCOPES = {**{c: [i] for i, c in enumerate(LETTERS)}, "A-F": list(range(6)), "B-F": list(range(1, 6))}
NOISE_SCALES = (0.25, 0.5, 0.7, 1.0, 1.4, 2.0, 3.0, 4.0)
PCA_RANKS = (2, 3, 4, 5, 6, 8, 10, 12, 16, 20, 24, 32, 40, 52)
BOOT = 1000
SEED = 20261009
RG = ("rgbrn_zs", "rgbrn_mixed")

ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
ap.add_argument("--out", default=str(ROOT / "work" / "af_baselines"), help="new output directory (default work/af_baselines)")
ap.add_argument("--assets-root", default=os.environ.get("RGBRN_ASSET_ROOT", str(ROOT)),
                help="directory holding work/data and work/tgn_af/data (extracted release assets); env RGBRN_ASSET_ROOT")
ap.add_argument("--eval-csv", default=str(ROOT / "6_experiments" / "tgn_af" / "eval" / "af_test" / "per_sample_errors.csv"))
ap.add_argument("--macro-table", default=str(ROOT / "6_experiments" / "tgn_af" / "eval" / "af_test_analysis" / "table_model_macro.csv"))
ap.add_argument("--recorded", default=str(HERE / "recorded"),
                help="recorded results; only summary.json is read, to check the TGn-B baseline reproduction")
args = ap.parse_args()
out = Path(args.out).resolve()
if out == (HERE / "recorded").resolve():
    sys.exit("refusing to write into the recorded results; use the default --out or another new directory")
out.mkdir(parents=True, exist_ok=True)
A = Path(args.assets_root)
D_TGNB = A / "work" / "data"
D_MIX = A / "work" / "tgn_af" / "data" / "mixed"
D_PP = A / "work" / "tgn_af" / "data" / "per_profile"
for p in (D_TGNB / "train" / "dataset.npz", D_MIX / "test" / "dataset.npz", D_PP / "TGn-A" / "train" / "dataset.npz", Path(args.eval_csv)):
    if not p.is_file():
        sys.exit("missing input %s\nextract the assets: python -B tools/fetch_assets.py --extract --only "
                 "data_tgnb_v3,tgn_af_data_mixed,tgn_af_data_per_profile  [--dest <dir>, then --assets-root <dir>]" % p)
T0 = time.time()
stage = {}


class Tee:
    def __init__(self, path):
        self.f = open(path, "x", encoding="utf-8")

    def write(self, s):
        sys.__stdout__.write(s)
        self.f.write(s)
        self.f.flush()

    def flush(self):
        sys.__stdout__.flush()
        self.f.flush()


sys.stdout = Tee(out / "run.log")


def tick(name):
    stage[name] = round(time.time() - T0, 1)
    print("[%7.1f s] %s" % (stage[name], name))


print("argv:", sys.argv, "python", platform.python_version(), "numpy", np.__version__, "threads=4")

KEEP = ("h1", "h2", "href", "snr_db", "sample_id", "profile", "mask")


def load_slim(path):
    d = load_dataset(path)
    s = {k: np.asarray(d[k]) for k in KEEP if k in d}
    s["h1"] = s["h1"].astype(np.complex128)
    s["h2"] = s["h2"].astype(np.complex128)
    s["href"] = s["href"].astype(np.complex128)
    s["mask"] = np.asarray(s["mask"], bool)
    s["snr_db"] = np.asarray(s["snr_db"], float)
    s["sample_id"] = np.asarray([str(x) for x in s["sample_id"]])
    del d
    return s


def ls_of(d):
    return B._ls(d["h1"], d["h2"], d["mask"])


hashes = {}


def reg(path):
    path = Path(path)
    try:
        key = path.resolve().relative_to(Path(args.assets_root).resolve()).as_posix()
    except ValueError:
        try:
            key = path.resolve().relative_to(ROOT).as_posix()
        except ValueError:
            key = path.name
    hashes[key] = file_sha256(path)
    return str(path)


# ------------------------------------------------------------------ data
mix = {sp: load_slim(reg(D_MIX / sp / "dataset.npz")) for sp in ("train", "val", "test")}
mask = mix["test"]["mask"]
K = int(mask.sum())
assert K == 52
for sp in ("train", "val", "test"):
    d = mix[sp]
    pc = np.array([int(str(p)[-1] in "abcdef" and "abcdef".index(str(p)[-1])) for p in d["profile"]])
    d["pcode"] = pc
    d["scode"] = np.array([SNRS.index(float(s)) for s in d["snr_db"]])
    print(sp, len(pc), "per-profile counts", np.bincount(pc).tolist(), "per-SNR counts", np.bincount(d["scode"]).tolist())
assert np.all(np.bincount(mix["test"]["pcode"]) == 2304)
tick("loaded mixed splits")

# the per-profile splits are the profile slices of the mixed splits (same sample ids)
pp_sizes = {}
for c in LETTERS:
    for sp in ("train", "val", "test"):
        fp = reg(D_PP / ("TGn-%s" % c) / sp / "dataset.npz")
        with np.load(fp, allow_pickle=False) as z:
            ids_pp = np.asarray([str(x) for x in z["sample_id"]])
        d = mix[sp]
        ids_mix = d["sample_id"][d["pcode"] == LETTERS.index(c)]
        assert len(ids_mix) == len(ids_pp) and set(ids_mix) == set(ids_pp), (c, sp)
        pp_sizes[sp] = len(ids_pp)
print("per-profile train/val/test sample_id sets == mixed-split profile slices: OK; sizes", pp_sizes)
tick("checked per-profile splits")

v3 = {sp: load_slim(reg(D_TGNB / sp / "dataset.npz")) for sp in ("train", "val", "test")}
tick("loaded TGn-B V3 splits")

# retained RG-BRN per-sample errors (A-F evaluation), aligned by sample_id
EVAL_CSV = reg(args.eval_csv)
ps = pd.read_csv(EVAL_CSV).set_index("sample_id")
tid = list(mix["test"]["sample_id"])
assert set(tid) == set(ps.index) and len(tid) == len(ps)
ps = ps.loc[tid]
for c in ("ls:linear_nmse", "RG-BRN-TGnB:linear_nmse", "RG-BRN-MixedAF:linear_nmse"):
    assert c in ps.columns
assert (ps["profile"].to_numpy() == mix["test"]["profile"]).all()
assert np.allclose(ps["snr_db"].to_numpy(float), mix["test"]["snr_db"])
tick("aligned retained per-sample errors")


# ------------------------------------------------------------------ estimator fitting
def fit_cov(href_tr):
    ref = href_tr[:, mask]
    mean = ref.mean(axis=0)
    cen = ref - mean
    cov = cen.T @ cen.conj() / len(cen)
    ev, evec = np.linalg.eigh(cov)
    ev = np.maximum(ev, 0)
    o = np.argsort(ev)[::-1]
    ev, evec = ev[o], evec[:, o]
    frac = {"top%d" % k: float(ev[:k].sum() / ev.sum()) for k in (1, 2, 4, 8, 16, 24)}
    return {"mean": mean, "eigenvalues": ev, "eigenvectors": evec}, frac


def val_score(pred, val):
    return float(np.mean(nmse_per_sample(pred, val["href"], mask)))


def fit_lmmse(train, val, label):
    """Estimated-covariance LMMSE: covariance from TRAIN href; noise estimator + scale chosen on VAL."""
    model, frac = fit_cov(train["href"])
    ls_val = ls_of(val)
    feat = B.estimate_noise_features(val)
    cand = []
    for est in ("phasepc", "l2"):
        for sc in NOISE_SCALES:
            p = B._covariance_lmmse(ls_val, mask, model, sc * feat["noise_var_" + est])
            cand.append(dict(noise_estimator=est, noise_scale=sc, val_nmse_db=float(db(val_score(p, val)))))
    best = min(cand, key=lambda r: r["val_nmse_db"])
    print("fit %-14s n_train=%d n_val=%d best=%s top4=%.4f top8=%.4f" % (label, len(train["h1"]), len(val["h1"]), best, frac["top4"], frac["top8"]))
    return dict(model=model, best=best, search=cand, cov_energy_fraction=frac, n_train=len(train["h1"]), n_val=len(val["h1"]))


def apply_lmmse(fit, d):
    b = fit["best"]
    feat = B.estimate_noise_features(d)
    return B._covariance_lmmse(ls_of(d), mask, fit["model"], b["noise_scale"] * feat["noise_var_" + b["noise_estimator"]])


fits = {}
fits["zs"] = fit_lmmse(v3["train"], v3["val"], "lmmse_zs(TGn-B)")
fits["pooled"] = fit_lmmse(mix["train"], mix["val"], "lmmse_pooled")
tick("fitted LMMSE (zero-shot, pooled)")

# reproduction check of the TGn-B baseline run: same statistics, same selection, same test macro
macro_v3 = None
rec_sum = Path(args.recorded) / "summary.json"
if rec_sum.is_file():
    rc = json.loads(rec_sum.read_text(encoding="utf-8"))
    bb = rc["selection"]["lmmse_zs"]
    assert bb["noise_estimator"] == fits["zs"]["best"]["noise_estimator"] and bb["noise_scale"] == fits["zs"]["best"]["noise_scale"]
    assert abs(bb["val_nmse_db"] - fits["zs"]["best"]["val_nmse_db"]) < 1e-9
    e3 = nmse_per_sample(apply_lmmse(fits["zs"], v3["test"]), v3["test"]["href"], mask)
    lv = np.unique(v3["test"]["snr_db"])
    macro_v3 = float(db(np.mean([e3[v3["test"]["snr_db"] == l].mean() for l in lv])))
    base_macro = float(rc["reproduction_checks"]["tgnb_baseline_run_macro_db"])
    print("repro TGn-B test: zero-shot LMMSE macro %.6f dB vs recorded TGn-B baseline %.6f dB" % (macro_v3, base_macro))
    assert abs(macro_v3 - base_macro) < 1e-6
else:
    base_macro = None
    print("recorded summary.json not found: TGn-B baseline reproduction check skipped")
del v3

# PCA denoiser on mixed train, rank from mixed val
pm, pfrac = fit_cov(mix["train"]["href"])
rank_c = []


def pca_pred(d, r):
    V = pm["eigenvectors"][:, :r]
    p = np.zeros_like(d["h1"])
    p[:, mask] = ((ls_of(d)[:, mask] - pm["mean"]) @ V.conj()) @ V.T + pm["mean"]
    return p


for r in PCA_RANKS:
    rank_c.append(dict(rank=r, val_nmse_db=float(db(val_score(pca_pred(mix["val"], r), mix["val"])))))
rbest = min(rank_c, key=lambda x: x["val_nmse_db"])
print("PCA rank search on mixed val:", rank_c, "-> rank", rbest["rank"])

# ------------------------------------------------------------------ test predictions and per-sample errors (mixed test order)
test = mix["test"]
H = test["href"]
ls_t = ls_of(test)
E = {}
E["ls"] = nmse_per_sample(ls_t, H, mask)
assert np.allclose(E["ls"], ps["ls:linear_nmse"].to_numpy(float), rtol=1e-6, atol=1e-12), "LS differs from retained evaluator"
E["openwifi_lltf"] = nmse_per_sample(predict_openwifi_lltf(test["h1"], test["h2"], mask), H, mask)
E["pca_mixed"] = nmse_per_sample(pca_pred(test, rbest["rank"]), H, mask)
E["lmmse_zs"] = nmse_per_sample(apply_lmmse(fits["zs"], test), H, mask)
E["lmmse_pooled"] = nmse_per_sample(apply_lmmse(fits["pooled"], test), H, mask)
E["rgbrn_zs"] = ps["RG-BRN-TGnB:linear_nmse"].to_numpy(float)
E["rgbrn_mixed"] = ps["RG-BRN-MixedAF:linear_nmse"].to_numpy(float)
tick("scored all estimators on the A-F test set")

LABEL = {
    "ls": "LS (dual L-LTF)",
    "openwifi_lltf": "openwifi L-LTF 3-tone smoother (retained algorithm)",
    "pca_mixed": "PCA denoiser, mixed-fitted (rank %d)" % rbest["rank"],
    "lmmse_zs": "Est.-cov LMMSE, TGn-B-fitted, zero-shot",
    "lmmse_pooled": "Est.-cov LMMSE, mixed A-F pooled (profile-blind)",
    "rgbrn_zs": "RG-BRN, TGn-B-trained, zero-shot",
    "rgbrn_mixed": "RG-BRN, mixed A-F trained (profile-blind)",
}
KNOWS = {
    "ls": "two observations", "openwifi_lltf": "two observations; fixed 3-tone smoothing",
    "pca_mixed": "two observations; mixed-train eigenbasis, no noise estimate",
    "lmmse_zs": "two observations + per-packet noise estimate; TGn-B-train covariance",
    "lmmse_pooled": "two observations + per-packet noise estimate; one mixed-train covariance",
    "rgbrn_zs": "two observations; TGn-B-trained weights", "rgbrn_mixed": "two observations; one mixed-trained weight set",
}
METHODS = ["ls", "openwifi_lltf", "pca_mixed", "lmmse_zs", "lmmse_pooled", "rgbrn_zs", "rgbrn_mixed"]

# ------------------------------------------------------------------ cell means + stratified paired bootstrap
cell = {}
for p in range(6):
    for s in range(9):
        ix = np.flatnonzero((test["pcode"] == p) & (test["scode"] == s))
        assert len(ix) == 256
        cell[(p, s)] = ix
rng = np.random.default_rng(SEED)
draw = {k: rng.integers(0, 256, size=(BOOT, 256)) for k in sorted(cell)}
PT, BT = {}, {}
for m in METHODS:
    pt = np.zeros((6, 9))
    bt = np.zeros((BOOT, 6, 9))
    for (p, s), ix in cell.items():
        e = E[m][ix]
        pt[p, s] = e.mean()
        bt[:, p, s] = e[draw[(p, s)]].mean(axis=1)
    PT[m], BT[m] = pt, bt
tick("bootstrap")


def macro_of(a, profs):
    return a[..., profs, :].mean(axis=(-2, -1))


def high_of(a, profs):
    return a[..., profs, :][..., HI].mean(axis=(-2, -1))


def snr_of(a, profs, s):
    return a[..., profs, s].mean(axis=-1)


# sanity: reproduce the retained A-F figures
chk = {"ls": -11.921065225322922, "rgbrn_zs": -17.58089554669143, "rgbrn_mixed": -19.970232839295214}
for m, v in chk.items():
    got = float(db(macro_of(PT[m], SCOPES["A-F"])))
    print("A-F macro check %-12s got %.9f  retained %.9f" % (m, got, v))
    assert abs(got - v) < 1e-9
# pooled-sample construction (EVAL_METHOD definition applied to the 13,824 pairs) gives the same number
for m in ("rgbrn_zs", "rgbrn_mixed"):
    pooled = db(np.mean([E[m][test["scode"] == s].mean() for s in range(9)]))
    assert abs(pooled - db(macro_of(PT[m], SCOPES["A-F"]))) < 1e-9
mt = pd.read_csv(reg(args.macro_table))
for m, col in (("rgbrn_zs", "RG-BRN-TGnB"), ("rgbrn_mixed", "RG-BRN-MixedAF"), ("ls", "ls")):
    for i, c in enumerate(LETTERS):
        ref = mt[(mt["method"] == col) & (mt["profile"] == "tgn_" + c.lower())]["macro_linear_nmse_db"].iloc[0]
        assert abs(float(db(macro_of(PT[m], [i]))) - ref) < 1e-9, (m, c)
print("per-profile macros of ls / RG-BRN-TGnB / RG-BRN-MixedAF reproduce table_model_macro.csv to 1e-9")


def ci(x):
    return float(np.quantile(x, 0.025)), float(np.quantile(x, 0.975))


# ------------------------------------------------------------------ tables
rows_macro, rows_snr = [], []
for sc, profs in SCOPES.items():
    for m in METHODS:
        mac, hs = db(macro_of(PT[m], profs)), db(high_of(PT[m], profs))
        bm, bh = db(macro_of(BT[m], profs)), db(high_of(BT[m], profs))
        r = dict(scope=sc, n_pairs=256 * 9 * len(profs), method=m, label=LABEL[m], macro_db=float(mac), macro_ci_low=ci(bm)[0], macro_ci_high=ci(bm)[1],
                 high25_db=float(hs), high25_ci_low=ci(bh)[0], high25_ci_high=ci(bh)[1])
        for ref in RG:
            for nm, f, pt0, bt0 in (("macro", macro_of, mac, bm), ("high25", high_of, hs, bh)):
                d = db(f(BT[m], profs)) - db(f(BT[ref], profs))
                lo, hi = ci(d)
                r["%s_minus_%s_db" % (nm, ref)] = float(pt0 - db(f(PT[ref], profs)))
                r["%s_minus_%s_ci_low" % (nm, ref)] = lo
                r["%s_minus_%s_ci_high" % (nm, ref)] = hi
        r["knows"] = KNOWS[m]
        rows_macro.append(r)
        for s, snr in enumerate(SNRS):
            v = db(snr_of(PT[m], profs, s))
            b = db(snr_of(BT[m], profs, s))
            lo, hi = ci(b)
            rows_snr.append(dict(scope=sc, method=m, label=LABEL[m], snr_db=snr, count=256 * len(profs), nmse_db=float(v), ci_low_db=lo, ci_high_db=hi))

# class comparison RG-BRN minus LMMSE (negative = RG-BRN ahead)
CLASSES = {"profile_blind": ("rgbrn_mixed", "lmmse_pooled"), "zero_shot": ("rgbrn_zs", "lmmse_zs")}
rows_cls = []
for sc, profs in SCOPES.items():
    for cname, (a, l) in CLASSES.items():
        bands = [("macro", macro_of(PT[a], profs), macro_of(PT[l], profs), macro_of(BT[a], profs), macro_of(BT[l], profs)),
                 ("high25", high_of(PT[a], profs), high_of(PT[l], profs), high_of(BT[a], profs), high_of(BT[l], profs))]
        for s, snr in enumerate(SNRS):
            bands.append(("snr_%g" % snr, snr_of(PT[a], profs, s), snr_of(PT[l], profs, s), snr_of(BT[a], profs, s), snr_of(BT[l], profs, s)))
        for band, pa, pl, ba, bl in bands:
            d = db(ba) - db(bl)
            lo, hi = ci(d)
            rows_cls.append(dict(scope=sc, comparison=cname, rgbrn=a, lmmse=l, band=band, rgbrn_db=float(db(pa)), lmmse_db=float(db(pl)),
                                 rgbrn_minus_lmmse_db=float(db(pa) - db(pl)), ci_low=lo, ci_high=hi,
                                 ahead=("RG-BRN" if hi < 0 else "LMMSE" if lo > 0 else "tie (CI contains 0)")))


def write(path, rows):
    with Path(path).open("x", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


write(out / "macro_by_profile.csv", rows_macro)
write(out / "nmse_by_snr_with_ci.csv", rows_snr)
write(out / "class_comparison.csv", rows_cls)

# ------------------------------------------------------------------ printed markdown tables
M = pd.DataFrame(rows_macro)
print("\n### Macro NMSE (dB)")
for band, col in (("macro", "macro_db"), ("high25 (>=25 dB)", "high25_db")):
    print("\n[%s]" % band)
    print("| method | " + " | ".join(SCOPES) + " |")
    print("|---|" + "---:|" * len(SCOPES))
    for m in METHODS:
        print("| %s | " % m + " | ".join("%.2f" % M[(M.method == m) & (M.scope == sc)][col].iloc[0] for sc in SCOPES) + " |")
C = pd.DataFrame(rows_cls)
print("\n### Class comparison RG-BRN minus LMMSE (dB; negative = RG-BRN ahead)")
for cname in CLASSES:
    for band in ("macro", "high25"):
        print("\n[%s / %s]" % (cname, band))
        for sc in SCOPES:
            r = C[(C.scope == sc) & (C.comparison == cname) & (C.band == band)].iloc[0]
            print("  %-4s RG-BRN %.2f  LMMSE %.2f  diff %+.2f [%+.2f, %+.2f]  ahead: %s" % (sc, r.rgbrn_db, r.lmmse_db, r.rgbrn_minus_lmmse_db, r.ci_low, r.ci_high, r.ahead))
print("\n### A-F per-SNR RG-BRN minus LMMSE")
for cname in CLASSES:
    print("[%s]" % cname)
    for s in SNRS:
        r = C[(C.scope == "A-F") & (C.comparison == cname) & (C.band == "snr_%g" % s)].iloc[0]
        print("  %4g dB  RG-BRN %.2f  LMMSE %.2f  diff %+.2f [%+.2f, %+.2f]" % (s, r.rgbrn_db, r.lmmse_db, r.rgbrn_minus_lmmse_db, r.ci_low, r.ci_high))


# ------------------------------------------------------------------ summary.json
def sel_of(f):
    return dict(noise_estimator=f["best"]["noise_estimator"], noise_scale=f["best"]["noise_scale"], val_nmse_db=f["best"]["val_nmse_db"],
                n_train=f["n_train"], n_val=f["n_val"], cov_energy_fraction=f["cov_energy_fraction"])


per_profile = {c: {m: float(db(macro_of(PT[m], [i]))) for m in METHODS} for i, c in enumerate(LETTERS)}
summary = dict(
    metric="per-SNR = 10log10(linear mean); macro = 10log10(mean of nine per-SNR linear means); A-F = same on pooled 13,824 pairs (== 10log10 of the mean of the six per-profile linear macros); B-F = same on the 11,520 pairs of B-F; high25 = SNR>=25 dB levels",
    bootstrap=dict(resamples=BOOT, seed=SEED, scheme="256 test pairs resampled with replacement inside each (profile, SNR) cell; common resample indices for all methods; aggregates recombine the resampled cell means (equal cell weights)",
                   unit="every test pair is a distinct channel_id (13,824 unique), so resampling pairs = resampling channels"),
    n_test=int(len(H)), per_profile_macro_db=per_profile,
    af_macro_db={m: float(db(macro_of(PT[m], SCOPES["A-F"]))) for m in METHODS},
    bf_macro_db={m: float(db(macro_of(PT[m], SCOPES["B-F"]))) for m in METHODS},
    af_high25_db={m: float(db(high_of(PT[m], SCOPES["A-F"]))) for m in METHODS},
    bf_high25_db={m: float(db(high_of(PT[m], SCOPES["B-F"]))) for m in METHODS},
    per_profile_high25_db={c: {m: float(db(high_of(PT[m], [i]))) for m in METHODS} for i, c in enumerate(LETTERS)},
    class_comparison_macro=[{k: r[k] for k in ("scope", "comparison", "band", "rgbrn_db", "lmmse_db", "rgbrn_minus_lmmse_db", "ci_low", "ci_high", "ahead")}
                            for r in rows_cls if r["band"] in ("macro", "high25")],
    selection=dict(lmmse_zs=sel_of(fits["zs"]), lmmse_pooled=sel_of(fits["pooled"]),
                   pca_mixed=dict(best=rbest, search=rank_c, cov_energy_fraction=pfrac)),
    reproduction_checks=dict(
        tgnb_v3_test_lmmse_zs_macro_db=macro_v3, tgnb_baseline_run_macro_db=None if base_macro is None else float(base_macro),
        ls_matches_retained_per_sample=True, af_macro_ls_rgbrn_match_retained=True, per_profile_macro_match_table_model_macro_csv=True),
    openwifi_note="predict_openwifi_lltf from 3_simulation/baselines/evaluate_openwifi_nominal.py (the function that produced the retained TGn-B openwifi_lltf column)",
    input_sha256=hashes,
    stage_seconds=stage, wall_seconds=round(time.time() - T0, 1),
    threads=4, python=platform.python_version(), numpy=np.__version__)
(out / "summary.json").write_text(json.dumps(summary, indent=1, default=float), encoding="utf-8")
tick("done")
