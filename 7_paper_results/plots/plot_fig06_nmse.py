"""fig06_nmse: NMSE on TGn-B (per SNR and per estimator) and under a common-phase stress (7.16 x 2.3 in, three panels).

Panel (a): NMSE (dB) vs SNR of RG-BRN, the covariance-fitted LMMSE, the openwifi smoother and LS; the legend carries the four
macro values (right-aligned); the RG-BRN / openwifi gap at 0 dB is a thin bracket.
Panel (b): NMSE advantage of RG-BRN over LS and over the openwifi smoother at each SNR (negative bars kept); the two macro
advantages are labelled reference lines and a thin bracket covers the SNR points from 25 dB.  Gray bands: SNR ranges of the
packet-error transitions measured in the PER figure (MCS3: 9-13 dB, MCS7: 18-25 dB).
Panel (c): macro NMSE against a common phase (0-60 deg) applied to the second L-LTF symbol (residual-CFO proxy; the top axis is
the equivalent CFO) for the retrained single-stage networks: 1-bit with the phase-consistent proxy (mean of 3 seeds), 1-bit with
the L2 proxy (1 seed) and the FP32 twin (mean of 2 seeds); seed means are means of the per-seed macro values in dB.
Data: ../data/nmse_by_snr.csv, ../data/nmse_by_snr_practical_baselines.csv, ../data/ablation_phase_stress.csv
(provenance in ../data/PROVENANCE.md).
Run (from the repository root): python -B 7_paper_results/make_figures.py --only fig06_nmse
"""
import csv
import os

import matplotlib as mpl
import numpy as np
from matplotlib.patches import Rectangle
from matplotlib.lines import Line2D
from matplotlib.ticker import MultipleLocator

from figstyle import *

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "..", "data", "nmse_by_snr.csv")

# ------------------------------------------------------------------ data
METHOD = {"ls": "ls", "openwifi": "openwifi_lltf", "rgbrn": "tgnb_adapted"}
rows = list(csv.DictReader(open(DATA, newline="", encoding="utf-8")))
snr = np.array(sorted({float(r["snr_db"]) for r in rows}))
assert np.allclose(snr, np.arange(0, 41, 5)), snr
nmse, lo, hi = {}, {}, {}
for key, m in METHOD.items():
    sel = {float(r["snr_db"]): r for r in rows if r["method"] == m}
    assert len(sel) == 9 and all(int(r["samples"]) == 1536 for r in sel.values()), (key, len(sel))
    nmse[key] = np.array([float(sel[s]["nmse_db"]) for s in snr])
    lo[key] = np.array([float(sel[s]["ci_low"]) for s in snr])
    hi[key] = np.array([float(sel[s]["ci_high"]) for s in snr])

# covariance-fitted LMMSE (training-split mean/covariance, noise variance estimated from the two L-LTF symbols)
DATA2 = os.path.join(HERE, "..", "data", "nmse_by_snr_practical_baselines.csv")
rows2 = [r for r in csv.DictReader(open(DATA2, newline="", encoding="utf-8")) if r["method"] == "lmmse_est_cov_est_noise"]
sel2 = {float(r["snr_db"]): r for r in rows2}
assert len(sel2) == 9 and all(int(r["count"]) == 1536 for r in sel2.values())
nmse["lmmse_est"] = np.array([float(sel2[s]["nmse_db"]) for s in snr])
lo["lmmse_est"] = np.array([float(sel2[s]["ci_low_db"]) for s in snr])
hi["lmmse_est"] = np.array([float(sel2[s]["ci_high_db"]) for s in snr])


def macro_db(v):
    """Equal-weight mean of the nine per-SNR linear NMSE values, then dB."""
    return 10 * np.log10(np.mean(10 ** (v / 10)))


macro = {k: macro_db(v) for k, v in nmse.items()}
# values quoted in the brief / F1 section 12
for k, ref in {"rgbrn": -22.566, "openwifi": -16.336, "ls": -11.906, "lmmse_est": -22.754}.items():
    assert abs(macro[k] - ref) < 0.002, (k, macro[k], ref)
adv_ls = nmse["ls"] - nmse["rgbrn"]
adv_ow = nmse["openwifi"] - nmse["rgbrn"]
adv_ls_macro = macro["ls"] - macro["rgbrn"]
adv_ow_macro = macro["openwifi"] - macro["rgbrn"]
assert abs(adv_ow_macro - 6.230) < 0.002 and abs(adv_ls_macro - 10.660) < 0.002
for got, ref in zip(adv_ow[:5], [6.829, 6.060, 4.957, 3.257, 0.988]):
    assert abs(got - ref) < 0.002
for got, ref in zip(adv_ls[:7], [11.256, 10.527, 9.406, 7.680, 5.285, 3.097, 1.228]):
    assert abs(got - ref) < 0.002
# every bar vs F1 section 12 (all nine SNR points and macro)
F1_OW = [6.829, 6.060, 4.957, 3.257, 0.988, -0.777, -1.427, -0.717, 0.829]
F1_LS = [11.256, 10.527, 9.406, 7.680, 5.285, 3.097, 1.228, -0.039, -1.074]
assert np.allclose(adv_ow, F1_OW, atol=0.002) and np.allclose(adv_ls, F1_LS, atol=0.002), (adv_ow, adv_ls)
print("bars (LS, openwifi):", [f"{a:+.3f}/{b:+.3f}" for a, b in zip(adv_ls, adv_ow)], f"macro {adv_ls_macro:+.3f}/{adv_ow_macro:+.3f}")
ci_width_max = max(float(np.max(hi[k] - lo[k])) for k in METHOD)
print("max 95%% CI width over all curves: %.2f dB" % ci_width_max)
# bracket label of panel (b): LS, the smoother and RG-BRN all lie below this value from 25 dB
HIGH_ALL_BELOW = -28.9
worst_high = max(float(np.max(nmse[k][snr >= 25])) for k in ("ls", "openwifi", "rgbrn"))
assert worst_high < HIGH_ALL_BELOW and HIGH_ALL_BELOW - worst_high < 0.1, worst_high

# common-phase stress of the retrained networks (panel c): per-seed macro NMSE (dB) -> seed mean at every phase
DATA3 = os.path.join(HERE, "..", "data", "ablation_phase_stress.csv")
rows3 = list(csv.DictReader(open(DATA3, newline="", encoding="utf-8")))
CTL = {"rgbrn": ("binary_gated_pc", (1, 2, 3)), "ctl_l2": ("binary_l2gate", (1,)), "ctl_fp32": ("fp32_gated_pc", (1, 2))}
phase = np.array(sorted({float(r["phase_deg"]) for r in rows3}))
assert phase[0] == 0 and phase[-1] == 60, phase
ps = {}
for key, (variant, seeds) in CTL.items():
    per_seed = []
    for s in seeds:
        sel = {float(r["phase_deg"]): float(r["macro_nmse_db"]) for r in rows3 if r["variant"] == variant and int(r["seed"]) == s}
        assert len(sel) == len(phase), (variant, s, len(sel))
        per_seed.append([sel[p] for p in phase])
    assert {int(r["seed"]) for r in rows3 if r["variant"] == variant} == set(seeds), (variant, "unexpected seeds in the CSV")
    ps[key] = np.mean(np.array(per_seed), axis=0)
cfo = {float(r["phase_deg"]): float(r["equivalent_cfo_khz"]) for r in rows3}
KHZ_PER_DEG = cfo[60.0] / 60.0
assert abs(cfo[60.0] - 52.083) < 0.001 and all(abs(cfo[p] - p * KHZ_PER_DEG) < 0.001 for p in phase)
for key, ref0, ref60 in (("rgbrn", -22.859, -21.413), ("ctl_l2", -22.845, -20.532), ("ctl_fp32", -23.367, -19.248)):
    assert abs(ps[key][0] - ref0) < 0.001 and abs(ps[key][-1] - ref60) < 0.001, (key, ps[key][0], ps[key][-1])
gap_fp32_60 = ps["ctl_fp32"][-1] - ps["rgbrn"][-1]
gap_l2_60 = ps["ctl_l2"][-1] - ps["rgbrn"][-1]
print("phase (deg):", phase.tolist())
for key in CTL:
    print(f"  {key:9s}", [f"{v:.3f}" for v in ps[key]])
print(f"at 60 deg: 1-bit PC ahead of FP32 by {gap_fp32_60:.3f} dB, of L2 by {gap_l2_60:.3f} dB; top-axis end {cfo[60.0]:.4f} kHz")
print("1-bit PC minus FP32 per phase:", [f"{v:+.3f}" for v in ps["rgbrn"] - ps["ctl_fp32"]])
print("1-bit PC minus L2   per phase:", [f"{v:+.3f}" for v in ps["rgbrn"] - ps["ctl_l2"]])

PER_BANDS = [(9, 13, "MCS3"), (18, 25, "MCS7")]   # packet-error transitions measured in the PER figure
BAND_C = GREY
BAND_A = 0.16
SWATCH = (0.435, 0.467, 0.510, 0.30)   # GREY at 30% alpha, so the swatch stays visible on top of a band
MINUS = "\u2212"


def fmt(v, plus=False):
    s = f"{abs(v):.2f}"
    return ("+" if v >= 0 else MINUS) + s if plus else (MINUS if v < 0 else "") + s


def bands(ax, ytxt, va="top"):
    """Shade the PER-transition SNR ranges (edges exactly at the stated SNR values)."""
    for a, b, name in PER_BANDS:
        ax.axvspan(a, b, facecolor=BAND_C, alpha=BAND_A, linewidth=0, zorder=0.6)
        ax.text((a + b) / 2, ytxt, name, ha="center", va=va, fontsize=6.2, color=INK, zorder=3)


def legend_rows(ax, keys, names, values, head, x_in, y_top_in, name_in, val_in, bold_key="rgbrn", dy_in=0.104,
                unit=" dB"):
    """Compact legend with a right-aligned value column, laid out in inches from the lower-left corner of the axes."""
    box = ax.get_window_extent()
    w_in, h_in = box.width / ax.figure.dpi, box.height / ax.figure.dpi

    def fx(v):
        return v / w_in

    def fy(v):
        return v / h_in

    x0, x1, xt = x_in, x_in + 0.17, x_in + 0.205
    xr = xt + name_in + val_in
    ax.text(fx(xr), fy(y_top_in), head, transform=ax.transAxes, ha="right", va="center", fontsize=6.2, color=INK, zorder=6)
    for i, k in enumerate(keys):
        y = fy(y_top_in - (i + 1) * dy_in)
        st = style(k)
        st.pop("label", None)
        ax.add_line(Line2D([fx(x0), fx(x1)], [y, y], transform=ax.transAxes, color=st["color"], linestyle=st["linestyle"],
                           lw=1.0, zorder=5))
        if st.get("marker"):   # one marker at the middle of the handle
            ax.plot([fx((x0 + x1) / 2)], [y], transform=ax.transAxes, color=st["color"], marker=st["marker"],
                    markersize=3.6, markerfacecolor=st["markerfacecolor"], markeredgecolor=st["markeredgecolor"],
                    markeredgewidth=0.6, linestyle="none", zorder=6, clip_on=False)
        weight = "bold" if k == bold_key else "normal"
        ax.text(fx(xt), y, names[k], transform=ax.transAxes, ha="left", va="center", fontsize=6.3, fontweight=weight, zorder=6)
        ax.text(fx(xr), y, f"{fmt(values[k])}{unit}", transform=ax.transAxes, ha="right", va="center", fontsize=6.3,
                fontweight=weight, zorder=6)


fig, (ax, bx, cx) = new_fig(DOUBLE, 2.3, ncols=3, gridspec_kw=dict(width_ratios=[1.08, 1.06, 0.96]))

# ================================================================== (a) axes
for k in ["ls", "openwifi", "lmmse_est", "rgbrn"]:        # draw proposed last (on top)
    st = style(k)
    st["label"] = None
    ax.plot(snr, nmse[k], zorder=4 if k == "rgbrn" else 3, **st)
ax.set_xlim(-8.5, 42.0)
ax.set_ylim(-47, 2)
ax.set_xticks(np.arange(0, 41, 5))
ax.yaxis.set_major_locator(MultipleLocator(10))
minor_ticks(ax, x=False, y=True)
ax.set_xlabel("SNR (dB)")
ax.set_ylabel("NMSE (dB)")
# graphic gap marker: thin bracket between RG-BRN and openwifi at 0 dB (value label below it)
bxp, tk = -1.7, 0.7
y_lo, y_hi = nmse["rgbrn"][0], nmse["openwifi"][0]
ax.plot([bxp + tk, bxp, bxp, bxp + tk], [y_lo, y_lo, y_hi, y_hi], color=INK, lw=0.55, solid_capstyle="butt", zorder=5)
ax.plot([bxp + tk, -0.9], [y_lo, y_lo], color=INK, lw=0.45, zorder=5)
ax.plot([bxp + tk, -0.9], [y_hi, y_hi], color=INK, lw=0.45, zorder=5)
ax.text(bxp - 2.1, y_lo - 1.5, f"{adv_ow[0]:.1f} dB\nat 0 dB", ha="center", va="top", fontsize=6.2, color=INK,
        linespacing=1.05, zorder=6)
panel_label(ax, "(a)")

# ================================================================== (b)
bands(bx, -2.35, va="bottom")
w = 2.1
dx = 1.1
bx.axhline(0, color=INK, lw=0.5, zorder=2.5)
mpl.rcParams["hatch.linewidth"] = 0.35
HATCH = "//////"
ls_kw = dict(facecolor=GREY, edgecolor=INK, linewidth=0.4, zorder=3)
ow_kw = dict(facecolor=AMBER, edgecolor=INK, linewidth=0.4, hatch=HATCH, zorder=3)
bx.bar(snr - dx, adv_ls, width=w, **ls_kw)
bx.bar(snr + dx, adv_ow, width=w, **ow_kw)
# the two macro advantages (equal-weight linear means) as labelled reference lines, not as bars
for val, col, txt in ((adv_ls_macro, GREY, "macro"), (adv_ow_macro, AMBER, "macro")):
    bx.axhline(val, color=col, lw=0.8, ls=(0, (3.0, 1.6)), zorder=2.2)
    bx.text(44.4, val + 0.25, f"{txt} {fmt(val, plus=True)} dB", ha="right", va="bottom", fontsize=6.3, color=INK,
            fontweight="bold", zorder=5)
# from 25 dB every one of the three estimators is already accurate
bx.plot([22.8, 22.8, 42.2, 42.2], [3.55, 3.9, 3.9, 3.55], color=INK, lw=0.5, solid_capstyle="butt", zorder=4)
bx.text(32.8, 4.05, f"\u226525 dB: all below {fmt(HIGH_ALL_BELOW)[:-1]} dB", ha="center", va="bottom", fontsize=6.2,
        color=INK, zorder=5)
bx.set_xlim(-4, 45.0)
bx.set_ylim(-3, 17.5)
bx.set_xticks(list(np.arange(0, 41, 5)))
bx.yaxis.set_major_locator(MultipleLocator(4))
bx.yaxis.set_minor_locator(MultipleLocator(2))
bx.set_xlabel("SNR (dB)")
bx.set_ylabel("RG-BRN NMSE advantage (dB)")

# legend (axes coordinates, left-aligned handles): one column to the right of both bands, above the macro label
sw, xs = 0.05, 0.625
for y, txt, kw in ((0.935, "over LS", dict(facecolor=GREY, edgecolor=INK, linewidth=0.4)),
                   (0.855, "over smoother", dict(facecolor=AMBER, edgecolor=INK, linewidth=0.4, hatch=HATCH)),
                   (0.775, "PER transition", dict(facecolor=SWATCH, edgecolor=GREY, linewidth=0.35))):
    bx.add_patch(Rectangle((xs, y - 0.025), sw, 0.050, transform=bx.transAxes, zorder=5, **kw))
    bx.text(xs + sw + 0.02, y, txt, transform=bx.transAxes, ha="left", va="center", fontsize=6.3, zorder=5)
panel_label(bx, "(b)")

# ================================================================== (c) common-phase stress
for k in ["ctl_fp32", "ctl_l2", "rgbrn"]:                  # draw proposed last (on top)
    st = style(k)
    st["label"] = None
    cx.plot(phase, ps[k], zorder=4 if k == "rgbrn" else 3, **st)
cx.set_xlim(-3, 74.5)
cx.set_ylim(-24.0, -16.8)
cx.set_xticks(np.arange(0, 61, 10))
cx.yaxis.set_major_locator(MultipleLocator(1))
cx.set_xlabel("Common phase (\u00b0)")
cx.set_ylabel("Macro NMSE (dB)")
top = cx.secondary_xaxis("top", functions=(lambda d: d * KHZ_PER_DEG, lambda f: f / KHZ_PER_DEG))
top.set_xticks(np.arange(0, 51, 10))
top.tick_params(direction="in", pad=1.0)
top.set_xlabel("Equivalent CFO (kHz)", labelpad=2.0)
# gap bracket at 60 deg between the 1-bit network and its FP32 twin
bxc, tkc = 63.4, 1.2
yb, yf = ps["rgbrn"][-1], ps["ctl_fp32"][-1]
cx.plot([bxc - tkc, bxc, bxc, bxc - tkc], [yb, yb, yf, yf], color=INK, lw=0.55, solid_capstyle="butt", zorder=5)
cx.text(bxc + 0.9, (yb + yf) / 2, f"{gap_fp32_60:.1f} dB", ha="left", va="center", fontsize=6.2, color=INK, zorder=6)

# ------------------------------------------------------------------ legends (placed once the layout is known)
fig.canvas.draw()
NAMES_A = {"rgbrn": "RG-BRN", "lmmse_est": "covariance LMMSE", "openwifi": "openwifi smoother", "ls": "LS"}
box_a = ax.get_window_extent()
w_a, h_a = box_a.width / fig.dpi, box_a.height / fig.dpi
NAME_A, VAL_A = 0.73, 0.33                # inches: name column and value column
legend_rows(ax, ["rgbrn", "lmmse_est", "openwifi", "ls"], NAMES_A, macro, "macro (dB)",
            x_in=w_a - (0.205 + NAME_A + VAL_A) - 0.04, y_top_in=h_a - 0.075, name_in=NAME_A, val_in=VAL_A, unit="")
NAMES_C = {"rgbrn": "1-bit, phase-consistent", "ctl_l2": "1-bit, L2 proxy", "ctl_fp32": "FP32 twin"}
h_c = cx.get_window_extent().height / fig.dpi
legend_rows(cx, ["rgbrn", "ctl_l2", "ctl_fp32"], NAMES_C, {k: ps[k][-1] for k in NAMES_C}, "at 60\u00b0",
            x_in=0.05, y_top_in=h_c - 0.09, name_in=0.91, val_in=0.46)
panel_label(cx, "(c)", dx=-0.19)

save(fig, "fig06_nmse")
