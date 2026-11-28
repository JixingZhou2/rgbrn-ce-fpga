#!/usr/bin/env python3
"""make_tables.py - regenerate the tables of the paper from tracked files of this repository (nothing else is read).

    python -B 7_paper_results/make_tables.py                 # write tables/*.tex and compare each with tables/expected/
    python -B 7_paper_results/make_tables.py --check         # regenerate in memory, compare with tables/expected/, write nothing (offline)
    python -B 7_paper_results/make_tables.py --only tab_acc  # one table (repeatable)
    python -B 7_paper_results/make_tables.py --out DIR       # write somewhere else
    python -B 7_paper_results/make_tables.py --accept        # after a deliberate data refresh: copy the regenerated tables to tables/expected/
    python -B 7_paper_results/make_tables.py --list

Tables: tab_acc (Table I), tab_abl (Table II), tab_impl (Table III), tab_dse (Table IV), tab_compare (Table V) and tab_per, which the
manuscript does not print (its numbers are in Sec. VI-C). Each file is a complete LaTeX float; Tables I-V are byte for byte what the
manuscript includes with \\input{tables/<name>}, and tables/expected/ holds the copies that --check compares with (tab_per there follows
Sec. VI-A in its observation sentence).

Inputs (all inside the repository): 7_paper_results/data/ (including its sub-folders ablation_af/ and lsdnn_baseline/),
6_experiments/dse/results, 6_experiments/gate_diag/results, 6_experiments/baselines_tgnb/recorded and the utilization report excerpt
4_fpga/tests/fixtures/utilization_excerpt.rpt.txt (data/TABLE_INPUTS.md lists the files per table).
Rules: no result number is typed by hand; every cell comes from such a file or is derived from its cells (the printed tokens of prior work
come from data/literature_comparison.csv); compute from unrounded values, round once, half away from zero. A value whose input file or row
is missing prints as a red \\pending{...} marker; nothing is invented.
The machine checks (cross-checks between independent copies of the same number, the statements of data/rtl_facts.json, the literature
figures) stop the run with exit code 2 when one fails.
Exit codes: 0 all tables as expected; 1 a table differs from tables/expected/; 2 a machine check failed or an input is missing.
Python standard library only; numpy (optional) recomputes the paired bootstrap interval of the openwifi smoother in Table I.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import re
import statistics
import sys
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP
from fractions import Fraction
from pathlib import Path

# --------------------------------------------------------------------------------------------------
# paths: every input lies inside the repository
# --------------------------------------------------------------------------------------------------
HERE = Path(__file__).resolve().parent                # 7_paper_results
REPO = HERE.parent
DATA = HERE / "data"
TABLES = HERE / "tables"
EXPECTED = TABLES / "expected"
EXP = REPO / "6_experiments"
ABL_DIR = DATA                                        # Table II, retrained rows (ablation_summary / _variant_aggregate / _phase_stress)
AF_DIR = DATA / "ablation_af"                         # Table II, zero-shot TGn A-F scores of the same runs
MLP_DIR = DATA / "lsdnn_baseline"                     # Table II, dense real-valued baselines (protocol fixed before the runs)
MLP_ROWS = [("Dense, 1 layer", "dense (1 layer)", "lsdnn1"),                            # one 52-unit hidden layer
            ("Dense, 2 layers", "dense (2 layers)", "lsdnn2")]                          # two 104-unit hidden layers
GATE_DIAG = EXP / "gate_diag" / "results"             # Table II, second source of the deployed row, frozen-weight gate values
BASELINES = EXP / "baselines_tgnb" / "recorded"       # per-sample NMSE of LS and RG-BRN (paired interval of Table I)
DSE_RESULTS = EXP / "dse" / "results" / "results.csv" # Table IV, latency basis of Tables III and V
OW_PER_SAMPLE = DATA / "openwifi_per_sample_nmse.csv"
V3_PER_SAMPLE = BASELINES / "v3_test_per_sample_nmse.csv"

PENDING = defaultdict(list)       # table -> ["what (source path)", ...]
SOURCES = defaultdict(list)       # table -> [paths read]
VERIFY_FAIL = []                  # failed machine checks (raised at the end)
VERIFY_OK = defaultdict(int)
NOTES = defaultdict(list)         # table -> informational lines
DIFFS = []                        # (row, kind, unrounded diff rounded, printed diff rounded, unrounded) of tab_acc vs RG-BRN
DIFF_MISMATCH = []                # differences whose 2-decimal text value differs from the printed-value subtraction
TEXT = {}                         # file name -> generated LaTeX (written or compared by main)
RES_G3 = DATA / "g3"
PS_BOARD = REPO / "5_board" / "ps" / "evidence"
PS_POWER_REPORT = PS_BOARD / "power" / "power_report.json"

EXTRA_ROOTS = []                  # test hook only (tools/selftest_tables.py reads scratch copies of the recorded files)


# --------------------------------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------------------------------
def rel(path) -> str:
    p = Path(path)
    try:
        return p.resolve().relative_to(REPO.resolve()).as_posix()
    except ValueError:
        return str(path)


def src(table, path):
    p = rel(path)
    if p not in SOURCES[table]:
        SOURCES[table].append(p)


def _guard(path) -> Path:
    p = Path(path)
    roots = [REPO.resolve()] + [Path(r).resolve() for r in EXTRA_ROOTS]
    q = p.resolve()
    if not any(q == r or r in q.parents for r in roots):
        raise RuntimeError("make_tables.py reads only files inside the repository, refused: %s" % path)
    return p


def read_csv(path, table=None, required=False):
    path = _guard(path)
    if not path.exists():
        if required:
            raise FileNotFoundError("required input missing: %s" % rel(path))
        return None
    if table:
        src(table, path)
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def read_json(path, table=None, required=False):
    path = _guard(path)
    if not path.exists():
        if required:
            raise FileNotFoundError("required input missing: %s" % rel(path))
        return None
    if table:
        src(table, path)
    with path.open(encoding="utf-8-sig") as f:
        return json.load(f)


def read_text(path, table):
    path = _guard(path)
    if not path.is_file():
        raise FileNotFoundError("required input missing: %s" % rel(path))
    src(table, path)
    return path.read_text(encoding="utf-8-sig")


def fl(x):
    try:
        if x is None or str(x).strip() == "":
            return None
        return float(x)
    except ValueError:
        return None


def rnd(x, d):
    return Decimal(repr(float(x))).quantize(Decimal(1).scaleb(-d), rounding=ROUND_HALF_UP)


def sval(x, d=2, plus=False):
    """Signed decimal string, half-up, true minus sign handled by math mode."""
    r = rnd(x, d)
    s = format(r, "f")
    if r == 0:
        s = s.lstrip("-")
    if plus and not s.startswith("-"):
        s = "+" + s
    return s


def mnum(x, d=2, plus=False, bold=False):
    s = sval(x, d, plus)
    return ("$\\mathbf{%s}$" if bold else "$%s$") % s


def thousands(n):
    return f"{int(round(n)):,}"


def esc(s):
    s = str(s).replace("\\", "/")
    for a, b in (("_", r"\_"), ("&", r"\&"), ("%", r"\%"), ("#", r"\#")):
        s = s.replace(a, b)
    return s


def pend(table, what, source, short=None):
    """Return a \\pending marker and record it."""
    PENDING[table].append(f"{what} ({rel(source) if source else '-'})")
    base = Path(str(source)).name if source else ""
    return "\\pending{" + esc(short if short else f"{what} ({base})") + "}"


def pend_span(table, ncol, what, source, short=None, width="2.6cm", align=None):
    m = pend(table, what, source, short)
    a = align if align else "p{%s}" % width
    return "\\multicolumn{%d}{%s}{\\raggedright %s}" % (ncol, a, m)


def macro_db(vals):
    """Equal-weight mean of per-SNR linear means, in dB."""
    return 10.0 * math.log10(sum(10.0 ** (v / 10.0) for v in vals) / len(vals))


def words(tex):
    t = re.sub(r"\$[^$]*\$", "M", tex)
    t = re.sub(r"\\[a-zA-Z]+\*?", " ", t)
    t = t.replace("~", " ").replace("--", " ").replace("{", " ").replace("}", " ").replace("\\", " ")
    return len([w for w in t.split() if re.search(r"[A-Za-z0-9]", w)])


def write_table(name, text):
    TEXT[name] = text


ROW_TINT = "\\rowcolor{cBlue!10}"                      # row of the proposed design (matches the blue of the figures)
TINT_GUARD = "\\providecommand{\\rowcolor}[1]{}"        # no-op if colortbl is not loaded; ignored when it is
NOTE_SIZE = "\\footnotesize"                            # size of the normal-case note below each tabular


def note_block(text):
    """Normal-case note below a tabular (the caption itself is a short title)."""
    return "\\par\\vspace{2pt}\n\\parbox{\\linewidth}{" + NOTE_SIZE + " " + text + "\\par}"


def check_heading(table, title, note, max_note_words):
    check(table, words(title) <= 12, f"caption title has {words(title)} words (> 12)")
    check(table, words(note) <= max_note_words, f"table note has {words(note)} words (> {max_note_words})")


def check(table, ok, msg):
    if ok:
        VERIFY_OK[table] += 1
    else:
        VERIFY_FAIL.append(f"[{table}] {msg}")


def check_close(table, got, want, tol, msg):
    check(table, got is not None and abs(got - want) <= tol, f"{msg}: got {got}, expected {want} (tol {tol})")


def facts():
    return read_json(DATA / "rtl_facts.json", required=True)


# --------------------------------------------------------------------------------------------------
# TABLE 1: tab_acc
# --------------------------------------------------------------------------------------------------
SNRS = [0.0, 5.0, 10.0, 15.0, 20.0, 25.0, 30.0, 35.0, 40.0]

ACC_ROWS = [
    # (label, knows at run time (<= 6 words), file key, method id, expected (macro, decimals, band, decimals))
    ("LS (pair average)", "--", "pb", "ls", (-11.906, 3, -9.368, 3)),
    ("openwifi smoother", "3-tap average", "ow", "openwifi_lltf", (-16.336, 3, -13.80, 2)),
    ("Span-7 smoother", "validated over 3/5/7", "pb", "ws_smooth", (-19.383, 3, -16.983, 3)),
    ("DFT denoiser", "validated 6 taps", "pb", "dft_window", (-19.724, 3, -17.733, 3)),
    ("PCA denoiser", "basis, rank 4", "pb", "lowrank_pca", (-21.601, 3, -19.468, 3)),
    ("Learned linear map", "map, validated ridge", "pb", "linear_wiener", (-22.049, 3, -19.886, 3)),
    ("Covariance LMMSE", "covariance, noise est.", "pb", "lmmse_est_cov_est_noise", (-22.754, 3, -20.239, 3)),
    ("RG-BRN", "deployed weights", "pb", "rgbrn_v3", (-22.566, 3, -20.118, 3)),
]
ACC_DEC = 2          # printed decimals for the nine per-SNR values
ACC_DEC_POOL = 3     # printed decimals for Macro and Band, so that table differences equal the 2-decimal text differences
                     # (2 decimals printed -22.75 vs -22.57 = 0.18 dB, while the unrounded paired difference is 0.1885 = 0.19 dB)


def series(rows, method, lo, hi):
    if rows is None:
        return None
    out = {}
    for r in rows:
        if r["method"] == method:
            v = fl(r["nmse_db"])
            if v is not None:
                out[float(r["snr_db"])] = (v, fl(r.get(lo)), fl(r.get(hi)))
    return out if all(s in out for s in SNRS) else None


def paired_ci_openwifi(T):
    """Paired 95 % bootstrap interval of (openwifi smoother macro - RG-BRN macro), dB.

    Same procedure as 6_experiments/baselines_tgnb/tgnb_practical_baselines.py (1,000 resamples within each SNR level, seed 20261009, common
    indices for all estimators, percentile interval) on the per-sample NMSE of the 13,824 test pairs (openwifi: data/openwifi_per_sample_nmse.csv;
    LS and RG-BRN: 6_experiments/baselines_tgnb/recorded/v3_test_per_sample_nmse.csv). The LS-minus-RG-BRN interval is recomputed with the
    same code and must equal the one stored in macro_summary_practical_baselines.csv before the smoother value is used; the smoother value must
    equal data/openwifi_paired_interval.json. Without numpy the stored value of that file is used.
    Returns {"ow": (diff, lo, hi), "ls": (diff, lo, hi) or absent}."""
    st = read_json(DATA / "openwifi_paired_interval.json", T, required=True)["estimator_minus_rgbrn_macro_db"]
    stored = (st["point"], st["ci_low"], st["ci_high"])
    try:
        import numpy as np
    except ImportError:
        NOTES[T].append("numpy not installed: the stored paired interval of the openwifi smoother (data/openwifi_paired_interval.json) is used")
        return {"ow": stored}
    ow = read_csv(OW_PER_SAMPLE, T, required=True)
    v3 = read_csv(V3_PER_SAMPLE, T, required=True)
    check(T, len(ow) == len(v3) == 13824 and all(a["sample_id"] == b["sample_id"] and float(a["snr_db"]) == float(b["snr_db"])
                                                  for a, b in zip(ow, v3)),
          "per-sample files of the openwifi smoother and of LS / RG-BRN are not the same 13,824 samples in the same order")
    snr = np.array([float(r["snr_db"]) for r in v3])
    err = {"ls": np.array([float(r["ls:nmse"]) for r in v3]),
           "ow": np.array([float(r["openwifi_lltf_nmse"]) for r in ow]),
           "rg": np.array([float(r["tgnb_adapted:nmse"]) for r in v3])}
    levels = np.unique(snr)
    rng = np.random.default_rng(20261009)
    idx = {l: np.flatnonzero(snr == l) for l in levels}
    boot = {l: rng.integers(0, len(idx[l]), size=(1000, len(idx[l]))) for l in levels}
    db = lambda x: 10.0 * np.log10(x)  # noqa: E731

    def bm(e):
        return np.stack([e[idx[l]][boot[l]].mean(axis=1) for l in levels], axis=1)

    def mac(e):
        return float(db(np.mean([e[snr == l].mean() for l in levels])))

    bms = {k: bm(v) for k, v in err.items()}
    out = {}
    for k in ("ls", "ow"):
        d = db(bms[k].mean(axis=1)) - db(bms["rg"].mean(axis=1))
        out[k] = (mac(err[k]) - mac(err["rg"]), float(np.quantile(d, .025)), float(np.quantile(d, .975)))
    for a, b in zip(out["ow"], stored):
        check_close(T, a, b, 1e-6, "recomputed paired interval of the openwifi smoother equals data/openwifi_paired_interval.json")
    return out


def build_acc():
    T = "tab_acc"
    f_ow = DATA / "nmse_by_snr.csv"
    f_pb = DATA / "nmse_by_snr_practical_baselines.csv"
    ow = read_csv(f_ow, T)
    pb = read_csv(f_pb, T)
    macro_rows = read_csv(DATA / "macro_summary_practical_baselines.csv", T) or []
    paired = {r["method"]: (fl(r["macro_minus_v3_db"]), fl(r["macro_minus_v3_ci_low_db"]), fl(r["macro_minus_v3_ci_high_db"]))
              for r in macro_rows}
    pci = paired_ci_openwifi(T)
    if "ls" in pci and "ls" in paired:
        for a, b in zip(pci["ls"], paired["ls"]):
            check_close(T, a, b, 1e-6, "paired interval code reproduces the stored LS-minus-RG-BRN interval")
    paired["openwifi_lltf"] = pci["ow"]
    data = {}
    for label, knows, key, mid, exp in ACC_ROWS:
        assert len(knows.replace(";", "").replace(",", "").split()) <= 6, label
        if key == "ow":
            data[mid] = series(ow, mid, "ci_low", "ci_high")
        else:
            data[mid] = series(pb, mid, "ci_low_db", "ci_high_db")
    # consistency of the two independent copies of LS and RG-BRN
    if ow and pb:
        s1, s2 = series(ow, "tgnb_adapted", "ci_low", "ci_high"), data["rgbrn_v3"]
        if s1 and s2:
            for k in SNRS:
                check_close(T, s1[k][0], s2[k][0], 1e-6, f"RG-BRN nmse_by_snr vs practical at {k} dB")
        s1, s2 = series(ow, "ls", "ci_low", "ci_high"), data["ls"]
        if s1 and s2:
            for k in SNRS:
                check_close(T, s1[k][0], s2[k][0], 1e-9, f"LS nmse_by_snr vs practical at {k} dB")
    lines = []
    hw_by = {}
    macros = {}
    allvals = {}
    pair_checks = []
    for label, knows, key, mid, exp in ACC_ROWS:
        s = data[mid]
        ours = mid == "rgbrn_v3"                          # tinted row with a bold label; the digits stay regular
        name = ("\\textbf{%s}" % label) if ours else label
        kn = knows
        if s is None:
            fn = f_ow if key == "ow" else f_pb
            cell = pend_span(T, 12, f"per-SNR NMSE of {label}", fn, short=f"{label}: {fn.name}", align="c")
            lines.append(f"{name} & {kn} & {cell} \\\\")
            continue
        vals = [s[k][0] for k in SNRS]
        mac, band = macro_db(vals), macro_db(vals[:5])
        macros[mid] = (mac, band)
        allvals[mid] = vals
        em, dm, eb, db_ = exp
        check_close(T, mac, em, 0.5 * 10 ** (-dm) + 1e-9, f"{label} macro")
        check_close(T, band, eb, 0.5 * 10 ** (-db_) + 1e-9, f"{label} band 0-20 dB")
        hws = [(s[k][2] - s[k][1]) / 2 for k in SNRS if s[k][1] is not None and s[k][2] is not None]
        if hws:
            hw_by[mid] = max(hws)
        cells = [mnum(v, ACC_DEC) for v in vals] + [mnum(mac, ACC_DEC_POOL), mnum(band, ACC_DEC_POOL)]
        # every printed NMSE cell against the stored value it formats (per-SNR) and the pooled values recomputed here
        for snr, v, c in zip(SNRS, vals, cells[:9]):
            check_close(T, float(c.strip("$")), v, 0.5 * 10 ** (-ACC_DEC) + 1e-9, f"{label} printed cell at {snr:g} dB")
        pr = paired.get(mid)
        if mid == "rgbrn_v3":
            cells.append("--")
        elif pr is not None and None not in pr:
            pair_checks.append((label, mid, pr[0]))
            cells.append("%s\\,[%s,{\\kern1pt}%s]" % (mnum(pr[0], 2, plus=True), mnum(pr[1], 2), mnum(pr[2], 2)))
        else:
            cells.append(pend(T, f"paired interval of {label}", OW_PER_SAMPLE, short="paired interval"))
        sep = "\\midrule\n" + ROW_TINT + "\n" if ours else ""
        lines.append(sep + f"{name} & {kn} & " + " & ".join(cells) + " \\\\")
    # interval statement (computed)
    def up(x):
        return Decimal(repr(x)).quantize(Decimal("0.01"), rounding="ROUND_CEILING")
    if hw_by:
        hw_all = max(hw_by.values())
        hw_rg = hw_by.get("rgbrn_v3")
        ci_txt = "95\\% bootstrap half-widths per SNR point: "
        if hw_rg is not None:
            ci_txt += "RG-BRN at most " + str(up(hw_rg)) + "\\dB, "
        ci_txt += "all rows at most " + str(up(hw_all)) + "\\dB."
    else:
        ci_txt = "95\\% bootstrap intervals in the repository."
    for label, mid, d in pair_checks:
        if "rgbrn_v3" in macros and mid in macros:
            check_close(T, d, macros[mid][0] - macros["rgbrn_v3"][0], 2e-3, f"{label}: stored paired difference vs macro difference")
    title = "NMSE (\\textnormal{dB}) on TG\\textnormal{n}-B (13,824 Test Pairs)"
    note = ("Macro: equal-weight mean of the nine per-SNR linear means, in dB; Band: the same over 0--20\\dB. "
            "All estimators take the two L-LTF symbols; column~2 lists what each also knows at run time (statistics fitted on the training split; "
            "validated: chosen on the validation split). Last column: estimator minus RG-BRN macro with its paired 95\\% interval. " + ci_txt +
            " DFT: discrete Fourier transform; PCA: principal-component analysis.")
    check_heading(T, title, note, 90)
    check(T, sum(int(r["count"]) for r in (pb or []) if r["method"] == "rgbrn_v3") == 13824
          and len(read_csv(OW_PER_SAMPLE, T) or []) == 13824, "TGn-B test set is not the 13,824 pairs named in the title")
    # table-versus-text consistency of the RG-BRN differences: unrounded (text rule) against printed values
    if "rgbrn_v3" in macros:
        rg = macros["rgbrn_v3"]
        for label, knows, key, mid, exp in ACC_ROWS:
            if mid in macros and mid != "rgbrn_v3":
                for j, nm in enumerate(("macro", "band")):
                    exact = macros[mid][j] - rg[j]
                    printed = float((rnd(macros[mid][j], ACC_DEC_POOL) - rnd(rg[j], ACC_DEC_POOL)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
                    DIFFS.append((label, nm, float(rnd(exact, 2)), printed, exact))
                    # a printed difference that rounds to a different 2-decimal value than the unrounded one is reported
                    if float(rnd(exact, 2)) != printed:
                        DIFF_MISMATCH.append(f"{label} {nm}: unrounded {exact:.4f} -> {float(rnd(exact, 2)):.2f}, printed values -> {printed:.2f}")
    out = []
    out.append("% generated by tools/make_tables.py - do not edit by hand")
    out.append("\\begin{table*}[!t]")
    out.append("\\centering")
    out.append("\\caption{" + title + "}")
    out.append("\\label{tab:acc}")
    out.append("\\scriptsize")
    out.append("\\setlength{\\tabcolsep}{1.25pt}")
    out.append(TINT_GUARD)
    # no @{} at the ends and no @{} gaps inside: the row tint then spans exactly the rules, without white stripes
    out.append("\\begin{tabular}{>{\\raggedright\\arraybackslash}p{2.1cm}>{\\raggedright\\arraybackslash}p{2.15cm}"
               "rrrrrrrrr>{\\hspace{5pt}}r>{\\hspace{3pt}}r>{\\raggedleft\\arraybackslash}p{2.5cm}}")
    out.append("\\toprule")
    out.append(" & & \\multicolumn{9}{c}{NMSE at SNR (dB)} & \\multicolumn{2}{c}{Mean over SNR} & \\\\")
    out.append("\\cmidrule(lr){3-11}\\cmidrule(lr){12-13}")
    out.append("Estimator & Also known at run time & " + " & ".join("%d" % s for s in SNRS) + " & Macro & Band & Macro minus RG-BRN [95\\% interval] \\\\")
    out.append("\\midrule")
    out.extend(lines)
    out.append("\\bottomrule")
    out.append("\\end{tabular}")
    out.append(note_block(note))
    out.append("\\end{table*}")
    write_table("tab_acc.tex", "\n".join(out) + "\n")
    return dict(label="tab:acc", file="tab_acc.tex", columns=14, rows=len(ACC_ROWS), macros=macros,
                note_words=words(note))


# --------------------------------------------------------------------------------------------------
# TABLE 2: tab_abl
# --------------------------------------------------------------------------------------------------
def kib(b):
    v = b / 1024.0
    return ("%.2f" % float(rnd(v, 2))) if v < 100 else ("%.1f" % float(rnd(v, 1)))


def mean_sd(vals):
    n = len(vals)
    m = sum(vals) / n
    if n < 2:
        return m, None
    return m, math.sqrt(sum((v - m) ** 2 for v in vals) / (n - 1))


def ms_cell(vals, d=2):
    m, sd = mean_sd(vals)
    if sd is None:
        return mnum(m, d)
    return "$%s{\\pm}%s$" % (sval(m, d), sval(sd, d))


ABL_ROWS = [
    # (printed label, plain name, variant in ablation_summary.csv, seeds that must at least exist); n is counted from the data
    ("\\textbf{1-bit reference}", "1-bit reference", "binary_gated_pc", 3),
    ("FP32 twin", "FP32 twin", "fp32_gated_pc", 2),
    ("No gate", "no gate", "binary_nogate", 2),
    ("L2 proxy", "L2 proxy", "binary_l2gate", 1),
]
ABL_COLS = ("macro", "db40", "ph60", "af")
ABL_COL_NAMES = {"macro": "TG\\textnormal{n}-B macro", "db40": "40\\dB", "ph60": "$60^\\circ$", "af": "A--F"}
# values stated in the manuscript's plan of the table (macro, 40 dB, 60 deg, A-F); compared only while the seed count is the one listed
ABL_PLAN = {("binary_gated_pc", 3): (-22.859, -40.079, -21.413, -15.76), ("fp32_gated_pc", 2): (-23.367, -42.283, -19.248, -15.64),
            ("binary_l2gate", 1): (-22.845, -40.223, -20.532, -15.72), ("binary_nogate", 1): (-22.779, -35.222, -21.364, -14.05)}
ABL_PLAN_TOL = (5e-4, 5e-4, 5e-4, 5e-3)
AF_PROFILES = ["tgn_a", "tgn_b", "tgn_c", "tgn_d", "tgn_e", "tgn_f"]
AF_PAIRS = 13824                              # TGn A-F test pairs (6 profiles x 9 SNR x 256), printed in the note
PHASE_KHZ = 60.0 / 360.0 / 3.2e-6 / 1e3       # CFO equivalent of 60 deg over the 3.2-us L-LTF symbol spacing


def build_abl():
    """Table II (R4 plan item 1): retrained ablation rows (seed means, n from the data) and the deployed row, with the
    in-distribution macro and 40-dB NMSE, the macro NMSE under a 60-degree common phase and the zero-shot TGn A-F macro."""
    T = "tab_abl"
    abl_dir = ABL_DIR
    f_sum = abl_dir / "ablation_summary.csv"
    f_agg = abl_dir / "ablation_variant_aggregate.csv"
    f_str = abl_dir / "ablation_phase_stress.csv"
    f_af = AF_DIR / "af_zero_shot_summary.csv"
    f_afp = AF_DIR / "af_zero_shot_per_profile.csv"
    f_afc = AF_DIR / "check.json"
    summ = read_csv(f_sum, T) or []
    agg = {r["variant"]: r for r in (read_csv(f_agg, T) or [])}
    stress_rows = read_csv(f_str, T) or []
    af = {r["run"]: r for r in (read_csv(f_af, T) or [])}
    afp = defaultdict(dict)
    for r in (read_csv(f_afp, T) or []):
        afp[r["run"]][r["profile"]] = fl(r["macro_nmse_db"])
    afc = read_json(f_afc, T) or {}
    pb = read_csv(DATA / "nmse_by_snr_practical_baselines.csv", T)
    macro_pb = read_csv(DATA / "macro_summary_practical_baselines.csv", T)
    af_dep = read_csv(DATA / "af_macro_by_profile.csv", T) or []
    gd = read_json(GATE_DIAG / "summary.json", T)
    swap = read_csv(GATE_DIAG / "gate_swap_frozen.csv", T)
    gd_phase = read_csv(GATE_DIAG / "phase_stress.csv", T) or []

    by = defaultdict(list)
    for r in summ:
        by[r["variant"]].append(r)
    stress = {(r["run"], int(float(r["phase_deg"]))): r for r in stress_rows}

    def stress_macro(r):
        """Macro NMSE of one phase-stress row, recomputed from its nine per-SNR values."""
        pv = [fl(r.get("nmse_db_snr%d" % int(s))) for s in SNRS]
        return None if None in pv else macro_db(pv)

    def af_macro(run):
        """A-F macro of one run, recomputed from its six per-profile macros (10log10 of the mean of the linear values)."""
        d = afp.get(run, {})
        pv = [d.get(p) for p in AF_PROFILES]
        return None if None in pv else macro_db(pv)

    # data identities behind the A-F column and the note: same test set, LS and deployed-V3 per-sample errors reproduced
    check(T, (fl(afc.get("ls_max_abs_diff_linear")) or 0.0) < 1e-12 and fl(afc.get("v3_max_abs_diff_linear_vs_retained")) is not None
          and afc["v3_max_abs_diff_linear_vs_retained"] < 1e-12, "A-F check.json: LS / V3 per-sample errors are not reproduced")
    n_af = sum(int(r["n_pairs"]) for r in af_dep if r["method"] == "rgbrn_zs" and r["scope"] in "ABCDEF" and len(r["scope"]) == 1)
    check(T, n_af == AF_PAIRS, f"A-F test pairs {n_af} != {AF_PAIRS} printed in the note")

    # the macro definition on every run row, for the full nine-point set and the >=25 dB subset
    for r in summ:
        pv = [fl(r.get("nmse_db_%ddB" % int(s))) for s in SNRS]
        if None not in pv:
            check_close(T, macro_db(pv), fl(r["macro_nmse_db"]), 2e-3, f"{r['run']}: macro = 10log10(mean of linear) of the nine per-SNR values")
            check_close(T, macro_db(pv[5:]), fl(r["high_snr_ge25_nmse_db"]), 2e-3, f"{r['run']}: >=25 dB = 10log10(mean of linear) over 25-40 dB")
    if macro_pb:
        for r in macro_pb:
            if r["method"] == "rgbrn_v3" and pb:
                sv = [fl(x["nmse_db"]) for s_ in SNRS for x in pb if x["method"] == "rgbrn_v3" and float(x["snr_db"]) == s_]
                check_close(T, macro_db(sv[5:]), fl(r["highsnr_ge25_macro_db"]), 1e-6, "deployed >=25 dB = linear mean over 25-40 dB")

    # packed bytes of the binary network (data/complexity.json), cross-checked against the finished binary runs
    cx = read_json(DATA / "complexity.json", T, required=True)
    cxb = [r for r in cx["rows"] if r["method"] == "binary_pc_s1"][0]
    bin_bytes = int(cxb["theoretical_packed_inference_bytes"])
    for v in ("binary_gated_pc", "binary_nogate", "binary_l2gate"):
        for r in by.get(v, []):
            check(T, bin_bytes is not None and int(float(r["packed_bytes"])) == bin_bytes,
                  f"{r['run']}: packed bytes {r['packed_bytes']} != complexity.json {bin_bytes}")

    # --- per-seed values of the four printed NMSE columns ----------------------------------------------
    def seed_values(variant):
        vals = {c: [] for c in ABL_COLS}
        missing = {c: [] for c in ABL_COLS}
        for r in sorted(by.get(variant, []), key=lambda r: int(float(r["seed"]))):
            run, seed = r["run"], int(float(r["seed"]))
            macro, db40 = fl(r["macro_nmse_db"]), fl(r["nmse_db_40dB"])
            vals["macro"].append(macro)
            vals["db40"].append(db40)
            # 60-degree common phase
            s0, s60 = stress.get((run, 0)), stress.get((run, 60))
            if s0 is None or s60 is None:
                missing["ph60"].append(seed)
            else:
                check(T, s60["variant"] == variant and int(float(s60["seed"])) == seed, f"{run}: phase-stress variant/seed differ")
                check_close(T, fl(s0["macro_nmse_db"]), macro, 1e-4, f"{run}: phase-stress 0-deg macro vs summary")
                check_close(T, fl(s0["nmse_db_snr40"]), db40, 1e-4, f"{run}: phase-stress 0-deg 40 dB vs summary")
                check_close(T, stress_macro(s60), fl(s60["macro_nmse_db"]), 1e-6, f"{run}: 60-deg macro vs its nine per-SNR values")
                check_close(T, fl(s60["equivalent_cfo_khz"]), PHASE_KHZ, 0.05, f"{run}: CFO equivalent of 60 deg")
                vals["ph60"].append(fl(s60["macro_nmse_db"]))
            # zero-shot TGn A-F (same checkpoint)
            a = af.get(run)
            if a is None:
                missing["af"].append(seed)
            else:
                check(T, int(float(a["seed"])) == seed and afc.get("runs", {}).get(run) == r["checkpoint_sha256"],
                      f"{run}: A-F score was not computed from the checkpoint of ablation_summary.csv")
                check_close(T, af_macro(run), fl(a["af_macro_db"]), 1e-9, f"{run}: A-F macro vs its six per-profile macros")
                check_close(T, fl(a["tgnb_v3_test_macro_db"]), macro, 1e-4, f"{run}: A-F summary TGn-B macro vs summary")
                vals["af"].append(fl(a["af_macro_db"]))
        return vals, missing

    # --- retrained rows ------------------------------------------------------------------------------
    NCOL = 6
    rows_tex = ["\\multicolumn{%d}{l}{\\emph{Retrained: single stage, 80 epochs}} \\\\" % NCOL]
    printed = {}                                  # variant -> {column: printed string}, for the independent cell checks
    sds = []                                      # (sd, row name, column name) of every printed seed mean with n >= 2
    nseeds = {}
    for label, plain, variant, min_seeds in ABL_ROWS:
        rs = by.get(variant, [])
        n = len(rs)
        nseeds[variant] = n
        check(T, n >= min_seeds, f"{variant}: {n} seed(s), expected at least {min_seeds}")
        if not rs:
            cells = pend_span(T, 5, f"{variant} runs", f_sum, short=f"{plain} run", width="3.1cm")
            rows_tex.append(f"{label} & {cells} \\\\")
            continue
        vals, missing = seed_values(variant)
        seeds = sorted(int(float(r["seed"])) for r in rs)
        check(T, len(set(seeds)) == n, f"{variant}: duplicate seeds {seeds}")
        cells, printed[variant] = [], {}
        for col, source, short in (("macro", f_sum, "run"), ("db40", f_sum, "run"), ("ph60", f_str, "stress"), ("af", f_af, "A--F")):
            if missing[col]:
                ms = ", ".join(map(str, missing[col]))
                cells.append(pend(T, f"{variant} column {col}: seed(s) {ms}", source, short=f"{short} s{ms}"))
                continue
            m, sd = mean_sd(vals[col])
            cells.append(mnum(m, 2))
            printed[variant][col] = sval(m, 2)
            if sd is not None:
                sds.append((sd, plain, col, variant))
            want = ABL_PLAN.get((variant, n))
            if want is not None:
                j = ABL_COLS.index(col)
                check_close(T, m, want[j], ABL_PLAN_TOL[j] + 1e-9, f"{variant} {col} (n={n}) vs the listed value")
        size = {int(float(r["packed_bytes"])) for r in rs}
        check(T, len(size) == 1, f"{variant}: packed bytes differ between seeds {size}")
        par = kib(max(size))
        printed[variant]["kib"] = par
        rows_tex.append("%s ($n{=}%d$) & %s & %s \\\\" % (label, n, " & ".join(cells), par))

    # --- real-valued dense baselines on the same split and recipe (inputs on the LS average; run folder "lsdnn_baseline") ---------
    mlp = read_csv(MLP_DIR / "mlp_baseline_results.csv", T) or []
    mlp_ps = {(r["run"], int(float(r["phase_deg"]))): r for r in (read_csv(MLP_DIR / "phase_stress.csv", T) or [])}
    mlp_afp = defaultdict(dict)
    for r in (read_csv(MLP_DIR / "af_zero_shot_per_profile.csv", T) or []):
        mlp_afp[r["run"]][r["profile"]] = fl(r["macro_nmse_db"])
    mlp_chk = read_json(MLP_DIR / "check.json", T) or {}
    for key in ("results/receiver_tgnb_v3_20261008/data/test/dataset.npz", "results/tgn_generalization_20261123/data/mixed/test/dataset.npz"):
        check(T, (mlp_chk.get("input_sha256", {}).get(key) or "")[:16] in ("ff2680797d7157ee", "642b973a7949c915"),
              f"dense baselines: test data hash missing or changed for {key}")
    rows_tex.append("\\midrule")
    rows_tex.append("\\multicolumn{%d}{l}{\\emph{Real-valued baselines, same split and recipe}} \\\\" % NCOL)
    for label, plain, vid in MLP_ROWS:
        rs = sorted((r for r in mlp if r["variant"] in (vid, "A" if vid == "lsdnn1" else "B") or r["run"].startswith(vid + "_")),
                    key=lambda r: int(float(r["seed"])))
        check(T, [int(float(r["seed"])) for r in rs] == [1, 2, 3], f"{vid}: expected seeds 1-3, got {[r['seed'] for r in rs]}")
        if not rs:
            rows_tex.append(f"{label} & " + pend_span(T, 5, f"{vid} runs", MLP_DIR, short=f"{plain} run", width="3.1cm") + " \\\\")
            continue
        vals = {c: [] for c in ABL_COLS}
        for r in rs:
            run = r["run"]
            pv = [fl(r["tgnb_test_snr%d_db" % int(s)]) for s in SNRS]
            check_close(T, macro_db(pv), fl(r["tgnb_test_macro_db"]), 1e-6, f"{run}: TGn-B macro vs its nine per-SNR values")
            s60 = mlp_ps.get((run, 60))
            check(T, s60 is not None, f"{run}: no 60-degree row")
            if s60 is not None:
                check_close(T, macro_db([fl(s60["nmse_db_snr%d" % int(s)]) for s in SNRS]), fl(r["phase60_macro_db"]), 1e-6,
                            f"{run}: 60-degree macro vs phase_stress.csv per-SNR values")
            d = mlp_afp.get(run, {})
            afv = [d.get(p) for p in AF_PROFILES]
            check(T, None not in afv, f"{run}: A-F per-profile values missing")
            if None not in afv:
                check_close(T, macro_db(afv), fl(r["af_macro_db"]), 1e-9, f"{run}: A-F macro vs its six per-profile macros")
            vals["macro"].append(fl(r["tgnb_test_macro_db"]))
            vals["db40"].append(fl(r["tgnb_test_snr40_db"]))
            vals["ph60"].append(fl(r["phase60_macro_db"]))
            vals["af"].append(fl(r["af_macro_db"]))
        cells = []
        for col in ABL_COLS:
            m, sd = mean_sd(vals[col])
            cells.append(mnum(m, 2))
            sds.append((sd, plain, col, vid))
        printed[vid] = {c: sval(sum(vals[c]) / len(vals[c]), 2) for c in ABL_COLS}
        size = {int(float(r["storage_bytes"])) for r in rs}
        check(T, len(size) == 1 and size == ({43888} if vid == "lsdnn1" else {131040}), f"{vid}: FP32 storage {size}")
        par = kib(max(size))
        printed[vid]["kib"] = par
        nseeds[vid] = len(rs)
        rows_tex.append("%s ($n{=}%d$) & %s & %s \\\\" % (label, len(rs), " & ".join(cells), par))

    # --- deployed V3 ----------------------------------------------------------------------------------
    dep = {c: None for c in ABL_COLS}
    for r in (macro_pb or []):
        if r["method"] == "rgbrn_v3":
            dep["macro"], v3_hi = fl(r["macro_nmse_db"]), fl(r["highsnr_ge25_macro_db"])
    for r in (pb or []):
        if r["method"] == "rgbrn_v3" and float(r["snr_db"]) == 40.0:
            dep["db40"] = fl(r["nmse_db"])
    v3_60 = stress.get(("_v3", 60))
    if v3_60 is not None:
        dep["ph60"] = fl(v3_60["macro_nmse_db"])
        check_close(T, stress_macro(v3_60), dep["ph60"], 1e-6, "deployed 60-deg macro vs its nine per-SNR values")
        v3_0 = stress.get(("_v3", 0))
        check_close(T, fl(v3_0["macro_nmse_db"]), dep["macro"], 1e-6, "deployed 0-deg macro: phase stress vs practical baselines")
        check_close(T, fl(v3_0["nmse_db_snr40"]), dep["db40"], 1e-6, "deployed 0-deg 40 dB: phase stress vs practical baselines")
    if "_v3" in af:
        dep["af"] = fl(af["_v3"]["af_macro_db"])
        check_close(T, af_macro("_v3"), dep["af"], 1e-9, "deployed A-F macro vs its six per-profile macros")
    check(T, None not in dep.values() and bin_bytes is not None, f"deployed row incomplete: {dep}, bytes {bin_bytes}")
    rows_tex.append("\\midrule")
    rows_tex.append("\\multicolumn{%d}{l}{\\emph{Deployed: three-stage curriculum, 80+40+40 epochs}} \\\\" % NCOL)
    if None in dep.values() or bin_bytes is None:
        cells = pend_span(T, 5, "deployed RG-BRN row", f_str, short="V3 row", width="3.1cm")
        rows_tex.append("RG-BRN & " + cells + " \\\\")
    else:
        printed["_v3"] = {c: sval(dep[c], 2) for c in ABL_COLS}
        printed["_v3"]["kib"] = kib(bin_bytes)
        rows_tex.append(ROW_TINT + "\n\\textbf{RG-BRN deployed} & " + " & ".join(mnum(dep[c], 2) for c in ABL_COLS)
                        + " & " + kib(bin_bytes) + " \\\\")
        for c, want, tol in (("macro", -22.566, 5e-4), ("ph60", -21.248, 5e-4), ("af", -17.58, 5e-3)):
            check_close(T, dep[c], want, tol + 1e-9, f"deployed {c} vs the listed value")

    # --- every printed cell against a second, independent source --------------------------------------
    def agrees(variant, col, other, what):
        s = printed.get(variant, {}).get(col)
        if s is None:
            return                                   # pending cell: reported through PENDING, nothing printed to check
        check(T, other is not None and abs(float(s) - other) <= 0.005 + 1e-4,
              f"{variant} {col}: printed {s}, {what} gives {other}")

    for label, plain, variant, min_seeds in ABL_ROWS:
        a = agg.get(variant)
        if variant not in printed:
            continue
        check(T, a is not None and int(a["n_seeds"]) == nseeds[variant],
              f"{variant}: n = {nseeds[variant]} printed, ablation_variant_aggregate.csv differs")
        runs = [r["run"] for r in by[variant]]
        agrees(variant, "macro", fl(a["macro_nmse_db_mean"]) if a else None, "aggregate CSV")
        agrees(variant, "db40", fl(a["nmse_db_40dB_mean"]) if a else None, "aggregate CSV")
        ph = [stress_macro(stress[(x, 60)]) for x in runs if (x, 60) in stress]
        agrees(variant, "ph60", sum(ph) / len(ph) if len(ph) == len(runs) else None, "per-SNR stress values")
        am = [af_macro(x) for x in runs if x in af]
        agrees(variant, "af", sum(am) / len(am) if len(am) == len(runs) else None, "per-profile A-F values")
        check(T, a is not None and printed[variant]["kib"] == kib(int(float(a["packed_bytes"]))),
              f"{variant}: KiB differs from the aggregate CSV")
    if "_v3" in printed:
        sv = [fl(x["nmse_db"]) for s_ in SNRS for x in (pb or []) if x["method"] == "rgbrn_v3" and float(x["snr_db"]) == s_]
        agrees("_v3", "macro", macro_db(sv) if len(sv) == len(SNRS) else None, "per-SNR practical-baseline values")
        act = next((r for r in (swap or []) if "actual blind" in r["variant"]), None)
        agrees("_v3", "db40", fl(act["nmse_db_snr40"]) if act else None, "gate_swap_frozen.csv")
        g60 = next((r for r in gd_phase if float(r["phase_deg"]) == 60.0 and r["method"] == "RG-BRN V3 (deployed PC gate)"), None)
        agrees("_v3", "ph60", fl(g60["macro_nmse_db"]) if g60 else None, "gate_diag phase_stress.csv")
        zs = next((r for r in af_dep if r["method"] == "rgbrn_zs" and r["scope"] == "A-F"), None)
        agrees("_v3", "af", fl(zs["macro_db"]) if zs else None, "data/af_macro_by_profile.csv")

    # --- frozen-weight gate swaps: stated in the running text (no table rows); the data identities stay checked ---------
    swp = {r["variant"]: r for r in (swap or [])}

    def find(part):
        return next((r for k, r in swp.items() if part in k), None)
    if gd and swp and dep["macro"] is not None:
        d = find("actual blind")
        if d:
            check_close(T, fl(d["macro_nmse_db"]), dep["macro"], 1e-6, "deployed macro: gate_swap_frozen vs practical baselines")
            check_close(T, fl(d["highsnr_ge25_macro_db"]), v3_hi, 1e-6, "deployed >=25 dB: gate_swap_frozen vs practical baselines")
        for part in ("true packet SNR", "g = 0 (full", "proxy shifted by -3 dB", "proxy shifted by +3 dB"):
            r = find(part)
            key = next((k for k in gd["gate_swap_macro_db"] if part in k), None)
            check(T, r is not None and key is not None, f"summary.json / csv entry '{part}' missing")
            if r and key:
                check_close(T, fl(r["macro_nmse_db"]), gd["gate_swap_macro_db"][key], 1e-6, f"summary.json vs csv: {key}")
        sw = [find(p) for p in ("true packet SNR", "proxy shifted by -3 dB", "proxy shifted by +3 dB")]
        if all(sw):
            d_true = abs(fl(sw[0]["macro_nmse_db"]) - dep["macro"])
            d_shift = max(abs(fl(r["macro_nmse_db"]) - dep["macro"]) for r in sw[1:])
            check(T, (sval(d_true, 3), sval(d_shift, 2)) == ("0.014", "0.24"),
                  f"frozen gate swaps quoted in the text (0.014 / 0.24 dB): data give {d_true:.4f} / {d_shift:.4f}")

    # --- note under the table --------------------------------------------------------------------------
    sd_txt = ""
    if sds:
        sd, who, col, variant = max(sds)
        sd_txt = "; largest standard deviation over seeds: %s\\dB{} (%s, %s)" % (sval(sd, 2), who, ABL_COL_NAMES[col])
        runs = [r["run"] for r in by.get(variant, [])]
        if runs:
            second = {"macro": [fl(r["macro_nmse_db"]) for r in by[variant]], "db40": [fl(r["nmse_db_40dB"]) for r in by[variant]],
                      "ph60": [stress_macro(stress[(x, 60)]) for x in runs if (x, 60) in stress],
                      "af": [af_macro(x) for x in runs if x in af]}[col]
            check_close(T, statistics.stdev(second), sd, 1e-4, "largest seed SD: second computation")
    note = ("Means over $n$ training seeds" + sd_txt + ". "
            "Macro: as in Table~\\ref{tab:acc}; 40\\dB: that SNR point; $60^\\circ$ and zero-shot A--F: Sec.~\\ref{sec:protocol}. "
            "1-bit reference: phase-consistent proxy; FP32 twin: real weights and activations; "
            "no gate: blend with $g=0$, head fed the unscaled $\\tilde b$; L2 proxy: symbol-average over symbol-difference power. Dense: real-valued network on the LS "
            "average, one 52-unit or two 104-unit hidden layers. KiB: packed (dense: FP32) parameters.")
    title = "Ablation NMSE (\\textnormal{dB}) on TG\\textnormal{n}-B and TG\\textnormal{n} A--F"
    check_heading(T, title, note, 110)
    out = ["% generated by tools/make_tables.py - do not edit by hand",
           "\\begin{table}[!t]", "\\centering", "\\caption{" + title + "}", "\\label{tab:abl}", "\\scriptsize",
           "\\setlength{\\tabcolsep}{3.9pt}",
           TINT_GUARD,
           "\\begin{tabular}{lccccr}",
           "\\toprule",
           " & \\multicolumn{2}{c}{TG\\textnormal{n}-B} & TG\\textnormal{n}-B, $60^\\circ$ & Zero-shot & \\\\",
           "\\cmidrule(lr){2-3}\\cmidrule(lr){4-4}\\cmidrule(lr){5-5}",
           "Variant & Macro & 40\\dB & Macro & A--F & KiB \\\\",
           "\\midrule"]
    out.extend(rows_tex)
    out += ["\\bottomrule", "\\end{tabular}", note_block(note), "\\end{table}"]
    write_table("tab_abl.tex", "\n".join(out) + "\n")
    return dict(label="tab:abl", file="tab_abl.tex", columns=NCOL, rows=len(ABL_ROWS) + 1, note_words=words(note),
                seeds=nseeds, printed=printed, ablation_dir=rel(abl_dir))


# --------------------------------------------------------------------------------------------------
# TABLE 3: tab_dse
# --------------------------------------------------------------------------------------------------
BANKS = {"b64": "64/4", "b32": "32/2", "b16": "16/1", "b8": "8/1"}


def us_at_200(cycles):
    return Decimal(int(cycles)) / Decimal(200)


def build_dse():
    T = "tab_dse"
    res = read_csv(DSE_RESULTS, T)
    # Include six configurations as rows and report the two 8/1 latency-only cases in the note.
    order = [("64+64", b) for b in ("b64", "b32", "b16")] + [("32+32", b) for b in ("b64", "b32", "b16")]
    omitted = [("64+64", "b8"), ("32+32", "b8")]
    idx = {}
    for r in (res or []):
        idx[(r["engine_pe"], r["banks_profile"])] = r
    lines = []
    ncomp = 0

    # map memory (RAMB18) is set by the bank profile alone: synthesised 64+64 and 32+32 rows at 64/4 print the same count, so a
    # latency-only 32+32 row takes the RAMB18 of the synthesised 64+64 row with the same bank profile
    def ram_of(pe_, bk_):
        rr = idx.get((pe_, bk_))
        return fl(rr["ramb18"]) if rr is not None and rr.get("status") == "COMPLETED" else None
    check(T, ram_of("64+64", "b64") is not None and ram_of("64+64", "b64") == ram_of("32+32", "b64"),
          "RAMB18 of 64+64 and 32+32 at 64/4 differ: the bank-profile rule for latency-only rows does not hold")
    for pe, bk in order:
        r = idx.get((pe, bk))
        if r is not None and r.get("status") == "COMPLETED":
            check(T, (fl(r["setup_wns_ns"]) or -1) > 0, f"{r['tag']}: post-synthesis setup WNS is not positive (caption states the 5-ns clock is met)")

    slot = facts()["receiver_slot"]
    check(T, slot["handshake_overhead_rx_cycles"] == 141 and slot["readiness_bound_rx_cycles"] == 1708,
          "constants of the readiness model differ from data/rtl_facts.json")

    def ready_dagger(cyc_n):
        return "$^\\dagger$" if cyc_n / 2.0 + 141 <= 1708 else "\\phantom{$^\\dagger$}"

    def resources(r, tag, ram_fallback=None):
        """Returns the four resource cells (LUT, FF, DSP, RAMB18) as a string ' & '-joined, or a spanning pending."""
        nonlocal ncomp
        st = (r or {}).get("status", "")
        if st == "COMPLETED":
            lut, ff, dsp, ram = fl(r["clb_lut"]), fl(r["clb_ff"]), fl(r["dsp48e2"]), fl(r["ramb18"])
            r36 = fl(r.get("ramb36")) or 0
            if None not in (lut, ff, dsp, ram):
                check(T, r36 == 0, f"{tag}: RAMB36 count {r36} != 0 (table prints RAMB18 only)")
                ncomp += 1
                return " & ".join([thousands(lut), thousands(ff), thousands(dsp), thousands(ram)])
        if st == "LATENCY_ONLY":
            # the note states "RTL latency only": no LUT, FF or DSP value may exist for such a row
            check(T, all(fl(r.get(k)) is None for k in ("clb_lut", "clb_ff", "dsp48e2")), f"{tag}: LATENCY_ONLY row carries resources")
            return ("\\multicolumn{3}{c}{\\emph{RTL latency only}} & "
                    + (thousands(ram_fallback) if ram_fallback else "--"))
        what = f"post-synthesis LUT, FF, DSP, RAMB18 of {tag}"
        return pend_span(T, 4, what, DSE_RESULTS, short="synthesis row", width="2.9cm")

    for pe, bk in order:
        r = idx.get((pe, bk))
        npe = int(pe.split("+")[0])
        dp = npe * 2 * 2
        if r is None or fl(r.get("latency_cycles")) is None:
            cyc = pend(T, f"cycles of {pe} {bk}", DSE_RESULTS, short="cycles")
            us = "--"
            lat = f"{cyc} & {us}"
        else:
            cyc_n = int(round(fl(r["latency_cycles"])))
            lat = (f"{thousands(cyc_n)} & {format(us_at_200(cyc_n).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP), 'f')}"
                   + ready_dagger(cyc_n))
            check_close(T, fl(r["latency_us_200MHz"]), cyc_n / 200.0, 1e-9, f"{pe} {bk}: us column vs cycles/200")
        lines.append("%d & %s & %d & %s & %s \\\\" % (npe, BANKS[bk], dp, lat, resources(r, f"{pe} {BANKS[bk]}", ram_of("64+64", bk))))
    om = []
    for pe, bk in omitted:
        r = idx.get((pe, bk))
        check(T, r is not None and r.get("status") == "LATENCY_ONLY" and fl(r.get("latency_cycles")) is not None,
              f"{pe} {bk}: expected a LATENCY_ONLY row with cycles")
        if r is not None and fl(r.get("latency_cycles")) is not None:
            om.append("%s\\,$\\mu$s (%s)" % (format(us_at_200(int(round(fl(r["latency_cycles"])))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), "f"), pe))
    nrows = len(lines)
    check(T, nrows <= 8, f"table has {nrows} rows (> 8)")
    title = "Design Space of the Channel-First Engine"
    note = ("Datapaths: PE/engine $\\times$ 2 engines $\\times$ 2 lanes. Cycles: isolated latency, 12-frame RTL simulation (5\\,ns/cycle); "
            "$\\dagger$: ready by the 17.08-$\\mu$s bound (receive cycle: Cycles$/2{+}141$, derived). Resources: out-of-context post-synthesis, "
            "accelerator + frame buffers, 5-ns constraint, pre-route; RAMB18 of the latency-only rows follows the bank profile. Banks 8/1: "
            + " and ".join(om) + ".")
    check_heading(T, title, note, 60)
    out = ["% generated by tools/make_tables.py - do not edit by hand",
           "\\begin{table}[!t]", "\\centering", "\\caption{" + title + "}", "\\label{tab:dse}", "\\scriptsize",
           "\\setlength{\\tabcolsep}{3.0pt}",
           "\\begin{tabular}{@{}rcrrrrrrr@{}}", "\\toprule",
           "PE/engine & Banks & Datapaths & Cycles & $\\mu$s & LUT & FF & DSP & RAMB18 \\\\", "\\midrule"]
    out.extend(lines)
    out += ["\\bottomrule", "\\end{tabular}", note_block(note), "\\end{table}"]
    write_table("tab_dse.tex", "\n".join(out) + "\n")
    return dict(label="tab:dse", file="tab_dse.tex", columns=9, rows=nrows, completed_rows=ncomp, note_words=words(note))


# --------------------------------------------------------------------------------------------------
# TABLE 4a: tab_per
# --------------------------------------------------------------------------------------------------
def exact_mcnemar(b, c):
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    tail = sum(math.comb(n, i) for i in range(k + 1))
    return float(min(Fraction(1), Fraction(2 * tail, 2 ** n)))


def holm(pvals):
    order = sorted(range(len(pvals)), key=lambda i: pvals[i])
    m = len(pvals)
    adj = [None] * m
    run = 0.0
    for rank, i in enumerate(order):
        run = max(run, min(1.0, (m - rank) * pvals[i]))
        adj[i] = run
    return adj


def pfmt(p):
    if p >= 0.01:
        return "$%s$" % ("%.2g" % p)
    mant, exp = ("%.1e" % p).split("e")
    return "$%s\\times10^{%d}$" % (mant, int(exp))


def paired_counts(outcomes, mcs, snr, ref):
    """(n, b, c): b = RG-BRN errs and the comparator is correct, c = RG-BRN correct and the comparator errs; paired by waveform id."""
    key = {}
    for r in outcomes:
        if int(r["mcs"]) == mcs and abs(float(r["snr_db"]) - snr) < 1e-9:
            key[(r["method"], r["waveform_id"])] = int(r["packet_error"])
    waves = sorted({w for (m, w) in key if m == "binary_cpp"})
    n = b = c = 0
    for w in waves:
        a, o = key.get(("binary_cpp", w)), key.get((ref, w))
        if a is None or o is None:
            continue
        n += 1
        b += 1 if (a == 1 and o == 0) else 0
        c += 1 if (a == 0 and o == 1) else 0
    return n, b, c


def build_per():
    T = "tab_per"
    f_cpp = DATA / "per_cpp_methods.csv"
    f_out = DATA / "per_packet_outcomes.csv"
    cpp = read_csv(f_cpp, T, required=True)
    outcomes = read_csv(f_out, T)
    pts = {}
    for r in cpp:
        pts.setdefault(r["point"], {"mcs": int(r["mcs"]), "snr": float(r["snr_db"])})[r["method"]] = (int(r["errors"]), int(r["packets"]))
    # a-priori waterfall rule: openwifi receiver estimator PER in (0.1, 0.9)
    wf = sorted([k for k, v in pts.items() if 0.1 < v["original_openwifi"][0] / v["original_openwifi"][1] < 0.9],
                key=lambda k: (pts[k]["mcs"], pts[k]["snr"]))
    check(T, [(pts[k]["mcs"], pts[k]["snr"]) for k in wf] == [(3, 9.0), (3, 10.0), (3, 11.0), (7, 20.0), (7, 22.0)],
          f"waterfall points {wf} differ from the a-priori set MCS3 9/10/11, MCS7 20/22")
    # McNemar discordant counts from the paired per-packet outcomes (same waveform id across the three methods)
    bc = {}
    if outcomes:
        for k in wf:
            pair = []
            for comp in ("original_openwifi", "ls"):
                n, b, c = paired_counts(outcomes, pts[k]["mcs"], pts[k]["snr"], comp)
                check(T, n == pts[k]["binary_cpp"][1], f"{k} vs {comp}: {n} paired packets != {pts[k]['binary_cpp'][1]}")
                pair.append((b, c))
            bc[(pts[k]["mcs"], pts[k]["snr"])] = tuple(pair)
    tests, keys = [], []
    for k in wf:
        key = (pts[k]["mcs"], pts[k]["snr"])
        if key not in bc:
            continue
        for j, comp in enumerate(("original_openwifi", "ls")):
            b, c = bc[key][j]
            e_rg, n = pts[k]["binary_cpp"]
            e_cmp, n2 = pts[k][comp]
            check(T, b - c == e_rg - e_cmp, f"{k} vs {comp}: b-c={b-c} != error difference {e_rg-e_cmp}")
            tests.append(exact_mcnemar(b, c))
            keys.append((k, j))
    padj = {}
    if len(tests) == 2 * len(wf):
        for (k, j), a in zip(keys, holm(tests)):
            padj[(k, j)] = a
    ls_bound = None
    if padj:
        ls_max = max(v for (k, j), v in padj.items() if j == 1)
        if ls_max < 1e-6:
            e = math.floor(math.log10(ls_max))
            ls_bound = "$<%d\\times10^{%d}$" % (math.ceil(ls_max / 10 ** e), e)
    lines = []
    for k in wf:
        mcs, snr = pts[k]["mcs"], pts[k]["snr"]
        pe = [pts[k][m][0] / pts[k][m][1] for m in ("binary_cpp", "original_openwifi", "ls")]
        if (k, 0) in padj:
            p_ow = pfmt(padj[(k, 0)])
            p_ls = ls_bound if ls_bound else pfmt(padj[(k, 1)])
        else:
            p_ow = pend(T, f"McNemar b/c of MCS{mcs} {snr:g} dB", f_out, short="McNemar: per-packet outcomes")
            p_ls = "--"
        lines.append("MCS%d, %g\\dB & %.3f & %.3f & %.3f & %s & %s \\\\" % (mcs, snr, pe[0], pe[1], pe[2], p_ow, p_ls))
    lines.append("\\midrule")

    def pooled(label, keys_):
        tot = {m: [0, 0] for m in ("binary_cpp", "original_openwifi", "ls")}
        for k in keys_:
            for m in tot:
                tot[m][0] += pts[k][m][0]
                tot[m][1] += pts[k][m][1]
        n = tot["binary_cpp"][1]
        return "%s (%s packets) & %.3f & %.3f & %.3f & -- & -- \\\\" % (
            label, thousands(n), tot["binary_cpp"][0] / n, tot["original_openwifi"][0] / n, tot["ls"][0] / n), tot
    l1, t1 = pooled("Pooled waterfall", wf)
    l2, t2 = pooled("Eight board-matched points", sorted(pts))
    lines += [l1, l2]
    # pooled error totals printed in Sec. VI-C
    check(T, (t1["binary_cpp"][0], t1["original_openwifi"][0], t1["ls"][0]) == (387, 485, 627), f"waterfall totals {t1}")
    check(T, (t2["binary_cpp"][0], t2["original_openwifi"][0], t2["ls"][0]) == (609, 707, 869), f"all-point totals {t2}")
    board = read_csv(DATA / "per_board.csv", T, required=True)
    nb_in = sum(1 for r in (board or []) if str(r["inside_cpp_wilson_ci"]).strip().lower() == "true")
    check(T, board is not None and len(board) == 8 and nb_in == 8 and all(r["cpp_method"] == "binary_cpp" for r in board),
          "board PER: expected 8 points all inside the C++ Wilson 95% interval of binary_cpp")
    check(T, board is not None and {(int(r["mcs"]), float(r["snr_db"])) for r in board} == {(pts[k]["mcs"], pts[k]["snr"]) for k in pts},
          "board PER points differ from the C++ PER points")
    title = "Packet Error Rate of the Complete Receiver"
    # The manuscript does not include tab_per. The observation sentence follows its Sec. VI-A (LS and RG-BRN also use the HT-LTF edge tones).
    note = ("PER from RTL simulation of the complete receiver with the C++ estimator models (200 packets per point; the board PER at the same eight points lies "
            "inside the 95\\% Wilson intervals). Waterfall: the openwifi receiver estimator's PER lies between 0.1 and 0.9. "
            "The openwifi estimator includes its HT-LTF refresh; LS and RG-BRN use the two L-LTF symbols and the HT-LTF edge tones. "
            "Exact McNemar tests of RG-BRN against each comparator on identical waveforms, Holm-adjusted over the ten tests.")
    check_heading(T, title, note, 85)
    out = ["% generated by tools/make_tables.py - do not edit by hand",
           "\\begin{table}[!t]", "\\centering", "\\caption{" + title + "}", "\\label{tab:per}", "\\footnotesize",
           "\\setlength{\\tabcolsep}{2.0pt}",
           "\\begin{tabular}{@{}>{\\raggedright\\arraybackslash}p{2.5cm}ccccc@{}}", "\\toprule",
           "Point & RG-BRN & openwifi & LS & $p$, openwifi & $p$, LS \\\\", "\\midrule"]
    out.extend(lines)
    out += ["\\bottomrule", "\\end{tabular}", note_block(note), "\\end{table}"]
    write_table("tab_per.tex", "\n".join(out) + "\n")
    return dict(label="tab:per", file="tab_per.tex", columns=6, rows=len(wf) + 2,
                waterfall_totals=t1, all_totals=t2, note_words=words(note))


# --------------------------------------------------------------------------------------------------
# TABLE 4b: tab_impl
# --------------------------------------------------------------------------------------------------
def parse_hier(text):
    rows = {}
    for line in text.splitlines():
        if line.startswith("|") and line.count("|") >= 11:
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            try:
                nums = [int(x) for x in cells[2:]]
            except ValueError:
                continue
            rows.setdefault(cells[0], nums)      # LUT, logic, LUTRAM, SRL, FF, RAMB36, RAMB18, URAM, DSP
    return rows


def pct(a, b):
    return format(rnd(100.0 * a / b, 1), "f") + "\\%"


def hier_children(text, parent):
    """Direct children of one instance (its own-logic row "(name)" included) in a Vivado hierarchical utilization
    report, found by the indentation of the instance column; returns [(instance, numbers as in parse_hier)]."""
    rows = []
    for line in text.splitlines():
        if line.startswith("|") and line.count("|") >= 11:
            raw = line.strip().strip("|").split("|")
            try:
                nums = [int(c.strip()) for c in raw[2:]]
            except ValueError:
                continue
            rows.append((len(raw[0]) - len(raw[0].lstrip(" ")), raw[0].strip(), nums))
    i = next((k for k, r in enumerate(rows) if r[1] == parent), None)
    if i is None:
        return []
    out = []
    for indent, name, nums in rows[i + 1:]:
        if indent <= rows[i][0]:
            break
        if indent == rows[i][0] + 2:
            out.append((name, nums))
    return out


UTIL_PATTERNS = (("lut", "CLB LUTs"), ("ff", "CLB Registers"), ("dsp", "DSPs"), ("tile", "Block RAM Tile"))


def parse_util(text):
    """(used, available) of the four device totals in a flat Vivado utilization report."""
    out = {}
    for key, name in UTIL_PATTERNS:
        m = re.search(r"\|\s*" + name + r"\s*\|\s*([\d.]+)\s*\|[^|]*\|[^|]*\|\s*(\d+)\s*\|", text)
        out[key] = (float(m.group(1)), int(m.group(2)))
    return out


def parse_timing(text):
    """Design Timing Summary: WNS, setup endpoints failing/total, WHS, hold endpoints failing/total."""
    m = re.search(r"WNS\(ns\).*\n.*-{3,}.*\n\s*([-\d.]+)\s+([-\d.]+)\s+(\d+)\s+(\d+)\s+([-\d.]+)\s+([-\d.]+)\s+(\d+)\s+(\d+)", text)
    return dict(wns=float(m.group(1)), tns_fail=int(m.group(3)), endpoints=int(m.group(4)),
                whs=float(m.group(5)), ths_fail=int(m.group(7)), hold_endpoints=int(m.group(8)))


def build_impl():
    T = "tab_impl"
    f_util = RES_G3 / "g3_utilization_flat.rpt.txt"
    f_hier = RES_G3 / "g3_utilization_hier_d10.rpt.txt"
    f_tim = RES_G3 / "g3_timing_summary.rpt.txt"
    f_clk = RES_G3 / "g3_clocks.rpt.txt"
    f_e6 = RES_G3 / "g3_e6_ce_share.json"
    f_iutil = RES_G3 / "system_wrapper_utilization_placed.rpt.txt"
    f_itim = RES_G3 / "system_wrapper_timing_summary_routed.rpt.txt"
    f_pow = PS_POWER_REPORT
    f_impl = RES_G3 / "fpga_implementation.csv"
    f_ck = RES_G3 / "fpga_clocks.json"
    util, hier, tim, clkr, iutil, itim = (read_text(f, T) for f in (f_util, f_hier, f_tim, f_clk, f_iutil, f_itim))
    e6, pw, ck = read_json(f_e6, T), read_json(f_pow, T), read_json(f_ck, T)
    impl = read_csv(f_impl, T)
    dse = read_csv(DSE_RESULTS, T)
    if None in (util, hier, tim, clkr, iutil, itim, e6, pw, ck, impl):
        write_table("tab_impl.tex", "% tab_impl: a source is missing\n")
        PENDING[T].append("whole table (routed reports / ledger data missing)")
        return dict(label="tab:impl", file="tab_impl.tex", columns=5, rows=0)
    check(T, "Design State : Routed" in util and "Design State : Routed" in hier, "g3 utilization reports are not routed")
    flat = parse_util(util)
    avail = {k: v[1] for k, v in flat.items()}
    hr = parse_hier(hier)
    # LUT, FF, DSP, RAMB18, RAMB36 of one row of the hierarchical report
    pick = lambda n: (n[0], n[4], n[8], n[6], n[5])
    acc, core, rx, sysr = (hr[k] for k in ("u_accelerator", "u_core", "openofdm_rx_0", "system_wrapper"))
    scope = [("RG-BRN accelerator",) + pick(acc), ("\\;+ CDC adapter and FIFOs",) + pick(core),
             ("Receiver + estimator",) + pick(rx)]
    # cross-check 1: the E6 exporter's JSON of the same routed report (independent parser)
    e6rows = e6["rows"]
    keys = ("total_luts", "ffs", "dsp", "ramb18", "ramb36")
    for label, row, j in (("u_accelerator", acc, next(r for r in e6rows if r["path"] == "u_accelerator")),
                          ("u_core", core, e6["ce_core_subtree"]), ("system_wrapper", sysr, e6["system"])):
        check(T, tuple(j[k] for k in keys) == pick(row), f"{label}: E6 JSON differs from the hierarchical report")
    # cross-check 2: flat routed report totals equal the root of the hierarchical report
    check(T, (flat["lut"][0], flat["ff"][0], flat["dsp"][0], flat["tile"][0])
          == (sysr[0], sysr[4], sysr[8], sysr[5] + sysr[6] / 2.0), "flat vs hierarchical routed totals")
    # cross-check 3: Vivado's own reports in the g3 run directory (utilization after placement: 1 LUT fewer than routed)
    pl = parse_util(iutil)
    check(T, (pl["ff"][0], pl["dsp"][0], pl["tile"][0]) == (flat["ff"][0], flat["dsp"][0], flat["tile"][0]),
          "impl_1 placed report: FF / DSP / BRAM differ from the routed report")
    check(T, 0 <= flat["lut"][0] - pl["lut"][0] <= 1, "impl_1 placed report: LUT differ by more than 1 from routed")
    j = next(r for r in impl if r["build"] == "g3")
    check_close(T, fl(j["lut_total"]), pl["lut"][0], 0, "g3 LUT: fpga_implementation.csv vs impl_1 placed report")
    for key, val in (("ff", sysr[4]), ("dsp", sysr[8]), ("ramb18", sysr[6]), ("ramb36", sysr[5])):
        check_close(T, fl(j[key]), val, 0, f"g3 {key}: fpga_implementation.csv vs routed report")
    check_close(T, fl(j["bram_tiles"]), sysr[5] + sysr[6] / 2.0, 1e-9, "g3 BRAM tiles")
    t = parse_timing(tim)
    wns, tns_fail, endpoints, whs = t["wns"], t["tns_fail"], t["endpoints"], t["whs"]
    check(T, parse_timing(itim) == t, "timing summary: extracted report differs from the impl_1 routed report")
    check(T, t["tns_fail"] == 0 and t["ths_fail"] == 0 and wns >= 0 and whs >= 0
          and "All user specified timing constraints are met." in tim, "g3 timing is not met")
    check_close(T, fl(j["wns_ns"]), wns, 5e-4, "WNS: fpga_implementation.csv vs timing report")
    check_close(T, fl(j["whs_ns"]), whs, 5e-4, "WHS: fpga_implementation.csv vs timing report")
    # clock frequencies from the Clock Summary of the timing report (the periods are rounded to 1 ps, so the printed
    # frequency column is used); cross-checked with the periods of the clock report and with the ledger JSON
    freqs = {n: (float(p), float(f)) for n, p, f in
             re.findall(r"(clk_out\d_system_clk_wiz_0_0)\s+\{[^}]*\}\s+([\d.]+)\s+([\d.]+)", tim)}
    f200, f100 = freqs["clk_out2_system_clk_wiz_0_0"][1], freqs["clk_out1_system_clk_wiz_0_0"][1]
    periods = {n: float(p) for n, p in re.findall(r"^(clk_out\d_system_clk_wiz_0_0)\s+([\d.]+)\s", clkr, re.M)}
    for name, f in (("clk_out2_system_clk_wiz_0_0", f200), ("clk_out1_system_clk_wiz_0_0", f100)):
        check_close(T, periods[name], freqs[name][0], 1e-9, f"{name}: clock report period vs timing summary")
        check_close(T, ck["g3"]["clocks"][name]["freq_mhz"], f, 5e-3, f"{name}: fpga_clocks.json vs timing summary")
    # accelerator modules: direct children of u_accelerator in the routed hierarchical report
    kids = dict(hier_children(hier, "u_accelerator"))
    names = {"(u_accelerator)", "g_engine[0].u_engine", "g_engine[1].u_engine", "u_back", "u_front"} \
        | {"g_map[%d].u_map" % i for i in range(8)}
    check(T, set(kids) == names, f"unexpected children of u_accelerator: {sorted(set(kids) ^ names)}")
    add = lambda *rows: tuple(sum(pick(kids[r])[i] for r in rows) for i in range(5))
    maps = ["g_map[%d].u_map" % i for i in range(8)]
    mods = [("Block engines (2)", add("g_engine[0].u_engine", "g_engine[1].u_engine")),
            ("Frontend", add("u_front")), ("Backend", add("u_back")),
            ("Boundary maps and control", add(*maps, "(u_accelerator)"))]
    for col, k in ((1, "FF"), (2, "DSP"), (3, "RAMB18"), (4, "RAMB36")):
        check_close(T, sum(m[1][col] for m in mods), pick(acc)[col], 0, f"module {k} sum vs accelerator")
    lut_excess = sum(m[1][0] for m in mods) - acc[0]        # cross-hierarchy LUT combining (report footnote)
    check(T, 0 <= lut_excess <= 20 and "cross-hierarchy LUT combining" in hier, f"module LUT sum excess {lut_excess}")
    for name in names:
        want = pick(kids[name])
        cand = [tuple(r[k] for k in keys) for r in e6rows if r["path"] == name]
        check(T, want in cand, f"module {name}: no matching row in the E6 JSON")
    # numbers printed in the hardware subsection (sec:hw)
    eng, front, back = mods[0][1], mods[1][1], mods[2][1]
    bmap = add(*maps)
    check(T, (eng[0], pct(eng[0], acc[0]), eng[2], front[2] + back[2], pct(bmap[3], acc[6]))
          == (146056, "81.5\\%", 512, 1110, "94.8\\%"),
          f"engine / DSP / boundary-map numbers differ from Sec. V-E: {eng} {front} {back} {bmap}")
    S = pw["summary"]
    check(T, pw["status"] == "PASS" and S["campaign_batches"] == 160 and S["campaign_status"] == "PASS",
          "PS board power capture and all 160 PER batches must pass")
    p_load, p_post = S["measured_pl_load_w"], S["measured_pl_post_idle_w"]
    p_prog = S["measured_pl_programmed_idle_w"]               # idle between configuration and the run
    # latency basis
    lat_c = lat_us = None
    for r in (dse or []):
        if r["tag"] == "pe64x64_b64":
            lat_c = int(round(fl(r["latency_cycles"])))
            lat_us = us_at_200(lat_c).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    fmt = lambda name, r: "%s & %s & %s & %s & %s/%s \\\\" % ((name,) + tuple(thousands(v) for v in r))
    rows_tex = [fmt(row[0], row[1:]) for row in scope]
    rows_tex.append("\\midrule")
    rows_tex.append("\\multicolumn{5}{@{}l}{\\emph{Accelerator modules}} \\\\")
    rows_tex.extend(fmt("\\;" + name, r) for name, r in mods)
    est, rxe = scope[1], scope[2]

    def shares(r):
        tiles = r[4] / 2.0 + r[5]
        return [pct(r[1], avail["lut"]), pct(r[2], avail["ff"]), pct(r[3], avail["dsp"]), pct(tiles, avail["tile"])]
    se, sr = shares(est), shares(rxe)
    check(T, (se[0], se[2], sr[0], sr[2]) == ("66.6\\%", "64.4\\%", "73.9\\%", "68.7\\%"),
          f"device shares differ from the numbers printed in the hardware subsection (sec:hw): {se} {sr}")
    rows_tex.append("\\midrule")
    rows_tex.append("Estimator, \\% of device & " + " & ".join(se) + " \\\\")
    rows_tex.append("Receiver + estimator, \\% of device & " + " & ".join(sr) + " \\\\")
    rows_tex.append("\\midrule")
    span = "\\multicolumn{5}{@{}p{\\dimexpr\\columnwidth-2pt\\relax}@{}}{%s} \\\\"
    rows_tex.append(span % ("Full design incl.\\ DMA: WNS %s\\,ns, WHS %s\\,ns, %d of %s setup endpoints failing."
                            % (mnum(wns, 3, plus=True), mnum(whs, 3, plus=True), tns_fail, thousands(endpoints))))
    check(T, (sval(wns, 3), sval(whs, 3), endpoints) == ("0.029", "0.006", 787266),
          "timing differs from the WNS printed in Sec. V-E / the table")
    # Cross-check the measured PL-rail figures stated in Sec. V-E.
    check(T, (sval(p_load, 2), sval(p_post, 2), sval(p_prog, 2)) == ("2.67", "2.62", "2.96")
          and pw["phases"]["load_campaign"]["samples"] == 684
          and sval(pw["run_window"]["duty_streaming_percent"], 2) == "0.25",
          "power values differ from the measurements printed in Sec. V-E")
    check(T, lat_c == 1417 and str(lat_us) == "7.09", f"core latency {lat_c} cycles / {lat_us} us differs from Sec. IV-E (1,417 / 7.09)")
    title = "Routed Implementation on the ZCU102"
    note = ("XCZU9EG, Vivado 2025.2, %s/%s\\,MHz. Estimator: accelerator plus adapter; block-RAM device share "
            "counts RAMB36 tiles; FF: flip-flops; WHS: worst hold slack; module LUTs sum to %d more than the "
            "accelerator (cross-hierarchy LUT combining)."
            % (sval(f200, 2), sval(f100, 2), lut_excess))
    check_heading(T, title, note, 55)
    out = ["% generated by tools/make_tables.py - do not edit by hand",
           "\\begin{table}[!t]", "\\centering", "\\caption{" + title + "}", "\\label{tab:impl}", "\\scriptsize",
           "\\setlength{\\tabcolsep}{6.5pt}", "\\begin{tabular}{@{}lrrrr@{}}", "\\toprule",
           "Scope & LUT & FF & DSP & RAMB18/36 \\\\", "\\midrule"]
    out.extend(rows_tex)
    out += ["\\bottomrule", "\\end{tabular}", note_block(note), "\\end{table}"]
    write_table("tab_impl.tex", "\n".join(out) + "\n")
    # cross-check 4: the scope table computed by the extraction task's own script from the same reports (g3_scopes.json)
    sj = (read_json(RES_G3 / "g3_scopes.json", T) or {}).get("g3")
    check(T, sj is not None, "extraction table g3_scopes.json missing")
    if sj:
        for name, row in (("RG-BRN accelerator", scope[0]), ("+ CDC adapter and FIFOs", scope[1]),
                          ("Receiver + estimator", scope[2])):
            r = sj["table3_rows"][name]
            check(T, (r["lut"], r["ff"], r["dsp"], r["ramb18"], r["ramb36"]) == row[1:], f"{name}: g3_scopes.json differs")
        for name, shown in (("+ CDC adapter and FIFOs", se), ("Receiver + estimator", sr)):
            p = sj["percent_of_device"][name]
            check(T, [p[k] + "\\%" for k in ("lut", "ff", "dsp", "bram")] == shown, f"{name} shares: g3_scopes.json differs")
        tn = sj["text_numbers"]
        check(T, (tn["engines_lut"], tn["engines_share_of_accelerator_lut_pct"] + "\\%", tn["engines_dsp"],
                  tn["frontend_plus_backend_dsp"], tn["boundary_map_ramb18"], tn["intermediate_map_ramb18"],
                  tn["accelerator_children_lut_sum_minus_parent"])
              == (eng[0], pct(eng[0], acc[0]), eng[2], front[2] + back[2], bmap[3], eng[3], lut_excess),
              "module numbers differ from g3_scopes.json text_numbers")
    # cross-check 5: the independent verification of the extraction (own parser, own report regeneration)
    vj = json.loads((read_text(RES_G3 / "v_numbers.json", T) or "null").lstrip("\ufeff"))
    check(T, vj is not None, "verification file v_numbers.json missing")
    if vj:
        cols = ("lut", "ff", "dsp", "ramb18", "ramb36")
        for key, row in (("acc", scope[0][1:]), ("core", scope[1][1:]), ("rx", scope[2][1:])):
            check(T, tuple(vj["scopes"][key][c] for c in cols) == row, f"{key}: v_numbers.json differs")
        want = {"engines": mods[0][1], "frontend": mods[1][1], "backend": mods[2][1]}
        for key, row in want.items():
            check(T, tuple(vj[key][c] for c in cols) == row, f"module {key}: v_numbers.json differs")
        mc = tuple(vj["maps"][c] + vj["accelerator_self"][c] for c in cols)
        check(T, mc == mods[3][1], "module maps-and-control: v_numbers.json differs")
        check(T, vj["accelerator_children_sum"]["lut"] - vj["scopes"]["acc"]["lut"] == lut_excess,
              "module LUT excess: v_numbers.json differs")
        check(T, vj["shares_pct_device_1dp"]["core"] == [s.rstrip("\\%") for s in se]
              and vj["shares_pct_device_1dp"]["rx"] == [s.rstrip("\\%") for s in sr], "shares: v_numbers.json differs")
    return dict(label="tab:impl", file="tab_impl.tex", columns=5, rows=len(scope) + len(mods) + 2 + 1,
                note_words=words(note), shares=dict(estimator=se, receiver_estimator=sr),
                modules={n: r for n, r in mods})


# --------------------------------------------------------------------------------------------------
# TABLE 4c: tab_compare
# --------------------------------------------------------------------------------------------------
def build_compare():
    T = "tab_compare"
    fx = facts()
    litrows = read_csv(DATA / "literature_comparison.csv", T, required=True)
    e6 = read_json(RES_G3 / "g3_e6_ce_share.json", T, required=True)
    pw = read_json(PS_POWER_REPORT, T, required=True)
    cx = read_json(DATA / "complexity.json", T, required=True)
    lc = read_json(DATA / "latency_constants.json", T, required=True)
    dse = read_csv(DSE_RESULTS, T)

    # ---- literature rows: the figures of data/literature_comparison.csv; every printed token is machine-checked below ----
    lit = defaultdict(dict)
    for r in litrows:
        lit[r["cite_key"]][r["quantity"]] = r

    def Lv(key, q):
        return float(lit[key][q]["value"])

    haq_tot, haq_pl = Lv("haq2024lclsdnn", "power_total"), Lv("haq2024lclsdnn", "power_pl")
    shr_p = Lv("sharma2024lsidnn", "power_total")          # Sharma's latency cell is "--" (not available), as in the manuscript
    # ---- this-work row (generated) -------------------------------------------------------------------------
    cyc = None
    for r in (dse or []):
        if r["tag"] == "pe64x64_b64":
            cyc = int(round(fl(r["latency_cycles"])))
    us = us_at_200(cyc).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) if cyc else None
    core = e6["ce_core_subtree"] if e6 else None
    p_load = pw["summary"]["measured_pl_load_w"] if pw else None
    bx = [r for r in cx["rows"] if r["method"] == "binary_pc_s1"][0]
    n_par, n_bin, n_bin_prod, n_mac = bx["trainable_parameters"], bx["binary_weight_elements"], bx["logical_binary_products"], bx["real_convolution_MACs"]
    check_close(T, 100.0 * n_bin / n_par, 95.8, 0.05, "binary parameter share: 172,032/179,544 = 95.8 %")
    rs = fx["receiver_slot"]
    ready_cyc, bound_cyc = lc["rx_slot"]["estimate_ready_rx_cycles"], lc["rx_readiness_deadline"]["rx_cycles"]
    check(T, ready_cyc == rs["ready_rx_cycles_logged"] and bound_cyc == rs["readiness_bound_rx_cycles"],
          "readiness cycles of latency_constants.json differ from data/rtl_facts.json")
    ready_us, bound_us = "%.2f" % (ready_cyc / 100.0), "%.2f" % (bound_cyc / 100.0)
    check(T, (ready_us, bound_us) == ("8.49", "17.08"), "receiver-domain us conversion")
    es = fx["engine_structure"]
    check(T, es["binary_conv_layers"] * es["channels"] * es["bins"] * es["weight_word_bits"] == n_bin_prod == 11010048 and n_mac == 124160,
          "operations per estimate: 14 x 64 x 64 x 192 binary products / 124,160 MACs differ from complexity.json")
    this = ("\\textbf{This work} & RG-BRN; 1-bit body weights and activations, 24-bit maps; %s parameters; "
            "%.1f\\,M binary products + %.2f\\,M conv.\\ MACs & XCZU9EG, %d/%d\\MHz & "
            "%s\\us{} core, isolated (S); ready %s\\us{} (S, RTL system); budget: readiness bound %s\\us & "
            "estimator + adapter, routed: %s LUT, %s FF, %s DSP, %s RAMB18 + %d RAMB36 & "
            "%s\\,W, mean over a 1,600-packet run, PL rails of the complete design incl.\\ DMA (INA226, board) & "
            "NMSE vs LS, smoothers, LMMSE; board read-back = RTL; board PER, replayed: 1,600 (TGn-B), 4,800 per set (A--F)\\\\"
            % (thousands(n_par), n_bin_prod / 1e6, n_mac / 1e6, 200, 100, us, ready_us, bound_us,
               thousands(core["total_luts"]), thousands(core["ffs"]), thousands(core["dsp"]), thousands(core["ramb18"]), core["ramb36"], sval(p_load, 2)))
    paired = read_csv(DATA / "board_af2_pooled_overall.csv", T, required=True)
    main_pts = [r for r in paired if r["scope"] == "all main points"][0]
    nb = sum(int(r["board_packets"]) for r in read_csv(DATA / "per_board.csv", T, required=True))
    check(T, (nb, int(main_pts["packets"])) == (1600, 4800), "board packet counts of the evidence cell differ from per_board.csv / board_af2")
    batches = read_csv(PS_BOARD / "power" / "board_per_batches.csv", T, required=True)
    check(T, (sum(int(r["packets"]) for r in batches), len(batches)) == (1600, int(pw["summary"]["campaign_batches"])),
          "the power run of the power cell is not 1,600 packets in the recorded batches (board_per_batches.csv / power_report.json)")
    havinga = ("Havinga et al.~\\cite{havinga2023hls} & classical CE + equalizer (openwifi) & Z-7020, 100\\MHz & "
               "1.62/1.66\\us{} worst case, CE and smoothing (S); budget 3.6\\us{} per symbol & CE + equalizer (HDL build): 5,417 LUT, 10,073 FF, 1 BRAM, 19 DSP & -- & "
               "PER against a reference; board PER, 10,000 HT packets \\\\")
    haq = ("Haq et al.~\\cite{haq2024lclsdnn} & LS + DNN (802.11p); fixed $\\langle24,8\\rangle$/$\\langle18,2\\rangle$ & ZC706, 200\\MHz & "
           "2.52\\us{}, estimator execution (B) & estimator: 86,165 LUT, 89,244 FF, 9 BRAM, 172 DSP & "
           "%s\\,W total, PL %s\\,W & NMSE, BER curves \\\\" % (sval(haq_tot, 2), sval(haq_pl, 2)))
    sharma = ("Sharma et al.~\\cite{sharma2024lsidnn} & LS + DL (3GPP comb-pilot, three channel models); fixed (26,8) & ZC706 & "
              "-- & estimator: 2,554 LUT, 3,021 FF, 8 BRAM, 6 DSP & %s\\,W total & -- \\\\"
              % sval(shr_p, 2))
    soltani = ("Soltani et al.~\\cite{soltani2022receiver} & MLP on the 802.11a L-LTF; 8-bit weights & Kintex-7 T410 (X310), 100\\MHz & "
               "0.33\\,ms, compressed MLP (B) & -- & -- & BER; over-the-air BER; latency measured on the X310 \\\\")
    # every literature figure of data/literature_comparison.csv is printed in the row of its publication (and nowhere typed twice unchecked)
    for key, row in (("havinga2023hls", havinga), ("haq2024lclsdnn", haq), ("sharma2024lsidnn", sharma), ("soltani2022receiver", soltani)):
        check(T, bool(lit.get(key)), f"data/literature_comparison.csv has no row of {key}")
        for qn, rr in lit[key].items():
            tok = rr["printed_as"]
            check(T, tok in row, f"literature figure '{tok}' ({key}, {qn}) is not printed in its table row")
    check_close(T, Lv("havinga2023hls", "latency_legacy"), 1.62, 1e-9, "Havinga legacy latency")
    check_close(T, Lv("havinga2023hls", "luts"), 5417, 0, "Havinga LUT")
    check_close(T, Lv("haq2024lclsdnn", "luts"), 86165, 0, "Haq LUT")
    title = "FPGA Channel-Estimation Hardware"
    note = ("Prior work as printed by its authors (--: not available); latency basis S: simulation, B: board measurement; "
            "resources carry their scope. CE: channel estimation; DNN: deep neural network; DL: deep learning; HDL: hardware description language; MLP: multilayer perceptron; "
            "BER: bit error rate; BRAM: block RAM; MAC: multiply-accumulate.")
    check_heading(T, title, note, 52)
    out = ["% generated by tools/make_tables.py - do not edit by hand",
           "\\begin{table*}[!t]", "\\centering", "\\caption{" + title + "}", "\\label{tab:compare}", "\\scriptsize",
           "\\setlength{\\tabcolsep}{2.4pt}",
           TINT_GUARD,
           "\\newcolumntype{Y}[1]{>{\\raggedright\\arraybackslash}p{#1}}",
           "\\begin{tabular}{Y{1.35cm}Y{2.95cm}Y{1.45cm}Y{2.9cm}Y{2.9cm}Y{2.55cm}Y{2.8cm}}",
           "\\toprule",
           "Work & Estimator, precision & Device, clock & Latency (basis; budget) & Resources as printed (scope) & Power (method) & Accuracy protocol; evidence level \\\\",
           "\\midrule", ROW_TINT, this, "\\midrule",
           havinga, "\\addlinespace[2pt]", haq, "\\addlinespace[2pt]", sharma, "\\addlinespace[2pt]", soltani, "\\bottomrule", "\\end{tabular}",
           note_block(note), "\\end{table*}"]
    write_table("tab_compare.tex", "\n".join(out) + "\n")
    return dict(label="tab:compare", file="tab_compare.tex", columns=7, rows=5, note_words=words(note))


# --------------------------------------------------------------------------------------------------
TABLES_BUILD = {"tab_acc": build_acc, "tab_abl": build_abl, "tab_dse": build_dse, "tab_per": build_per,
                "tab_impl": build_impl, "tab_compare": build_compare}
PRINTED = {"tab_acc": "Table I", "tab_abl": "Table II", "tab_impl": "Table III", "tab_dse": "Table IV", "tab_compare": "Table V",
           "tab_per": "(not printed)"}


def build_all(names):
    out = {}
    for n in names:
        PENDING.pop(n, None)
        try:
            info = TABLES_BUILD[n]()
            info["text"] = TEXT[info["file"]]
        except Exception as exc:       # report and continue, so that one broken input does not hide the others
            VERIFY_FAIL.append("[%s] %s: %s" % (n, type(exc).__name__, exc))
            continue
        info["pending_cells"] = list(PENDING.get(n, []))
        info["sources"] = list(SOURCES.get(n, []))
        info["checks_ok"] = VERIFY_OK.get(n, 0)
        out[n] = info
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--only", action="append", choices=sorted(TABLES_BUILD), help="table name (repeatable)")
    ap.add_argument("--out", type=Path, default=TABLES, help="output directory (default: 7_paper_results/tables)")
    ap.add_argument("--check", action="store_true", help="write nothing; compare the regenerated tables with tables/expected/")
    ap.add_argument("--accept", action="store_true", help="copy the regenerated tables to tables/expected/ (after a deliberate refresh of the data)")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--sources", action="store_true", help="print the files read by every table")
    ap.add_argument("-q", "--quiet", action="store_true", help="only the per-table lines")
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    if a.list:
        for k in TABLES_BUILD:
            print("%-12s %s" % (k, PRINTED[k]))
        return 0
    names = a.only or list(TABLES_BUILD)
    built = build_all(names)
    ndiff = 0
    for n in names:
        if n not in built:
            print("FAIL  %-12s not generated (see the failures below)" % n)
            continue
        info = built[n]
        text = info["text"]
        fn = info["file"]
        exp_p = EXPECTED / fn
        exp = exp_p.read_bytes() if exp_p.is_file() else None
        status = "same" if exp == text.encode("utf-8") else ("NO EXPECTED FILE" if exp is None else "DIFF")
        if a.accept:
            EXPECTED.mkdir(parents=True, exist_ok=True)
            exp_p.write_bytes(text.encode("utf-8"))
            status = "accepted"
        elif status != "same":
            ndiff += 1
        if not a.check:
            a.out.mkdir(parents=True, exist_ok=True)
            (a.out / fn).write_bytes(text.encode("utf-8"))
        print("%-8s %-12s %-14s columns=%-3s rows=%-3s pending=%d checks_ok=%d%s"
              % (status, n, PRINTED[n], info.get("columns"), info.get("rows"), len(info["pending_cells"]), info["checks_ok"],
                 "" if a.check else "  -> " + rel(a.out / fn)))
        if a.sources:
            for s in info["sources"]:
                print("           reads %s" % s)
    if not a.quiet:
        pend_ = [(built[n]["label"], p) for n in names if n in built for p in built[n]["pending_cells"]]
        if pend_:
            print("\npending cells (an input is missing; the cell fills when the recorded file is added, without a change of this program)")
            for lab, p in pend_:
                print("  %s: %s" % (lab, p))
        for n in names:
            for line in NOTES.get(n, []):
                print("note [%s]: %s" % (n, line))
        if DIFFS and "tab_acc" in built:
            print("\nestimator minus RG-BRN, dB (unrounded value rounded to 2 decimals | printed values subtracted | unrounded)")
            for label, nm, ex2, pr2, ex in DIFFS:
                print("  %-22s %-5s %6.2f | %6.2f | %.4f%s" % (label, nm, ex2, pr2, ex, "" if ex2 == pr2 else "   <-- text value differs from table subtraction"))
    if VERIFY_FAIL:
        print("\nVERIFICATION FAILURES", file=sys.stderr)
        for m in VERIFY_FAIL:
            print("  " + m, file=sys.stderr)
        return 2
    nchk = sum(VERIFY_OK.values())
    print("make_tables: %d table(s), %d machine checks passed, %d differ from tables/expected" % (len(built), nchk, ndiff))
    return 1 if ndiff else 0


if __name__ == "__main__":
    sys.exit(main())
