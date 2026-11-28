"""fig09_af: RG-BRN on the TGn delay profiles A-F, in floating point and on the board (7.16 x 2.3 in, three panels).

Panel (a): macro NMSE per profile of both estimators fitted on TGn-B (RG-BRN: in its last training stage; neither has seen
TGn A or C-F data; zero-shot on those profiles) next to LS.
Panel (b): macro NMSE per profile of the estimators without profile information (one mixture-trained weight set / one pooled
covariance) next to LS.  Panels (a) and (b) share the y range; the legend rows carry the A-F macro NMSE; one bracket per panel
marks the largest lead of RG-BRN over the covariance-fitted LMMSE.
Panel (c): board packet errors per profile (both MCS pooled) of the TGn-B weights and of the mixture weights on the same
packets; the packet count is printed under each profile, the legend carries the totals, D-F carry the relative change.
Data: ../data/af_macro_by_profile.csv, ../data/board_af2_pooled_by_profile_mcs.csv and ../data/board_af2_pooled_overall.csv
(copies of the retained analysis files, see data/PROVENANCE.md).
Run (from the repository root): python -B 7_paper_results/make_figures.py --only fig09_af
"""
import csv
import os

import matplotlib as mpl
import numpy as np
from matplotlib.lines import Line2D
from matplotlib.patches import Rectangle
from matplotlib.ticker import MultipleLocator

from figstyle import *

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "..", "data", "af_macro_by_profile.csv")
BOARD = os.path.join(HERE, "..", "data", "board_af2_pooled_by_profile_mcs.csv")   # per-MCS rows (cross-check)
BOARD_ALL = os.path.join(HERE, "..", "data", "board_af2_pooled_overall.csv")
MINUS = "\u2212"

PROFILES = ["A", "B", "C", "D", "E", "F"]
SIGMA = [0.0, 15.6, 33.4, 50.0, 99.0, 148.9]          # RMS delay spread (ns) of TGn A-F
rows = list(csv.DictReader(open(DATA, newline="", encoding="utf-8")))
val = {(r["scope"], r["method"]): float(r["macro_db"]) for r in rows}
for m in ("ls", "lmmse_zs", "lmmse_pooled", "rgbrn_zs", "rgbrn_mixed"):
    for s in PROFILES + ["A-F"]:
        assert (s, m) in val, (s, m)
# values quoted in the README / DECISIONS 5c-bis
for m, ref in {"ls": -11.921, "rgbrn_zs": -17.581, "rgbrn_mixed": -19.970, "lmmse_zs": -11.68, "lmmse_pooled": -18.62}.items():
    assert abs(val[("A-F", m)] - ref) < 0.01, (m, val[("A-F", m)], ref)
# largest lead of RG-BRN over the LMMSE in each panel (bracketed profile)
lead_a = {p: val[(p, "lmmse_zs")] - val[(p, "rgbrn_zs")] for p in PROFILES}
lead_b = {p: val[(p, "lmmse_pooled")] - val[(p, "rgbrn_mixed")] for p in PROFILES}
assert max(lead_a, key=lead_a.get) == "F" and abs(lead_a["F"] - 7.25) < 0.005, lead_a
assert max(lead_b, key=lead_b.get) == "A" and abs(lead_b["A"] - 5.19) < 0.005, lead_b
print("lead over LMMSE (a):", {p: round(v, 3) for p, v in lead_a.items()})
print("lead over LMMSE (b):", {p: round(v, 3) for p, v in lead_b.items()})

# board packet errors per profile, both MCS pooled: the 'profile, both MCS' rows of the pooled table; every value is
# cross-checked against the sum of the per-MCS rows ('profile x MCS') of the second file
pooled = list(csv.DictReader(open(BOARD_ALL, newline="", encoding="utf-8-sig")))
board = {r["profile"]: r for r in pooled if r["scope"] == "profile, both MCS"}
assert sorted(board) == PROFILES, sorted(board)
n_pk = np.array([int(board[p]["packets"]) for p in PROFILES])
err_b = np.array([int(board[p]["v3_errors"]) for p in PROFILES])        # TGn-B weights (deployed build)
err_m = np.array([int(board[p]["mixed_errors"]) for p in PROFILES])     # mixture weights
per_mcs = [r for r in csv.DictReader(open(BOARD, newline="", encoding="utf-8-sig")) if r["scope"] == "profile x MCS"]
assert len(per_mcs) == 12
for i, p in enumerate(PROFILES):
    part = [r for r in per_mcs if r["profile"] == p and int(r["packets"]) > 0]
    got = tuple(sum(int(r[k]) for r in part) for k in ("packets", "v3_errors", "mixed_errors"))
    assert got == (n_pk[i], err_b[i], err_m[i]), (p, got)
total = [r for r in pooled if r["scope"] == "all main points"]
assert len(total) == 1
assert (int(total[0]["packets"]), int(total[0]["v3_errors"]), int(total[0]["mixed_errors"])) == (
    int(n_pk.sum()), int(err_b.sum()), int(err_m.sum()))
change = 100.0 * (err_m - err_b) / err_b
for p, v in zip(PROFILES, change):
    assert abs(v - float(board[p]["pct_change_errors"])) < 1e-3, (p, v)
print("board change in errors (%):", {p: round(float(v), 3) for p, v in zip(PROFILES, change)},
      f"total {100.0 * (err_m.sum() - err_b.sum()) / err_b.sum():.3f}")


def curve(m):
    return np.array([val[(p, m)] for p in PROFILES])


def fmt(v):
    return (MINUS if v < 0 else "") + f"{abs(v):.2f}"


X = np.arange(6)
YLIM = (-30.5, -0.5)
XLAB = [f"{p}\n{s:g}" for p, s in zip(PROFILES, SIGMA)]

SER = {
    "ls": dict(style=style("ls"), label="LS"),
    "lmmse_b": dict(style=style("lmmse_est"), label="covariance LMMSE (TGn-B)"),
    "rgbrn_b": dict(style=style("rgbrn"), label="RG-BRN (TGn-B weights)"),
    "lmmse_pool": dict(style=style("lmmse_est"), label="covariance LMMSE (pooled)"),
    "rgbrn_mix": dict(style=style("rgbrn_af"), label="RG-BRN (mixture weights)"),
}
SRC = {"ls": "ls", "lmmse_b": "lmmse_zs", "rgbrn_b": "rgbrn_zs", "lmmse_pool": "lmmse_pooled", "rgbrn_mix": "rgbrn_mixed"}


def axes_inches(ax):
    box = ax.get_window_extent()
    return box.width / ax.figure.dpi, box.height / ax.figure.dpi


def legend_table(ax, keys, x_in=0.05, name_in=1.12, val_in=0.31, dy_in=0.104, head="A\u2013F macro (dB)"):
    """Legend with a right-aligned A-F macro column in the upper-left corner, laid out in inches."""
    w_in, h_in = axes_inches(ax)
    x0, x1, xt = x_in, x_in + 0.17, x_in + 0.205
    xr = (xt + name_in + val_in) / w_in
    y_head = h_in - 0.075
    ax.text(xr, y_head / h_in, head, transform=ax.transAxes, ha="right", va="center", fontsize=6.2, color=INK)
    for i, k in enumerate(keys):
        y = (y_head - (i + 1) * dy_in) / h_in
        st = dict(SER[k]["style"])
        st.pop("label", None)
        ax.add_line(Line2D([x0 / w_in, x1 / w_in], [y, y], transform=ax.transAxes, color=st["color"],
                           linestyle=st["linestyle"], lw=1.0, zorder=5))
        if st.get("marker"):
            ax.plot([(x0 + x1) / 2 / w_in], [y], transform=ax.transAxes, color=st["color"], marker=st["marker"],
                    markersize=3.6, markerfacecolor=st.get("markerfacecolor", st["color"]),
                    markeredgecolor=st.get("markeredgecolor", st["color"]),
                    markeredgewidth=0.6, linestyle="none", zorder=6, clip_on=False)
        weight = "bold" if k.startswith("rgbrn") else "normal"
        ax.text(xt / w_in, y, SER[k]["label"], transform=ax.transAxes, ha="left", va="center", fontsize=6.3, fontweight=weight)
        ax.text(xr, y, fmt(val[("A-F", SRC[k])]), transform=ax.transAxes, ha="right", va="center", fontsize=6.3,
                fontweight=weight)


def draw(ax, keys):
    for k in keys:
        st = dict(SER[k]["style"])
        st["label"] = None
        ax.plot(X, curve(SRC[k]), zorder=4 if k.startswith("rgbrn") else 3, **st)
    ax.set_ylim(*YLIM)
    ax.set_xticks(X)
    ax.set_xticklabels(XLAB)
    ax.yaxis.set_major_locator(MultipleLocator(5))
    minor_ticks(ax, x=False, y=True)
    ax.set_xlabel("TGn profile / RMS delay spread (ns)")
    ax.grid(axis="x", visible=False)


def bracket(ax, x, y1, y2, tick):
    """Thin gap bracket at x between y1 and y2; the end ticks reach 'tick' data units toward the markers."""
    ax.plot([x + tick, x, x, x + tick], [y1, y1, y2, y2], color=INK, lw=0.55, solid_capstyle="butt", zorder=5)


fig, (ax, bx, cx) = new_fig(DOUBLE, 2.3, ncols=3, gridspec_kw=dict(width_ratios=[1.04, 1.0, 1.0]))

# (a) fitted on TGn-B, zero-shot on A and C-F
draw(ax, ["ls", "lmmse_b", "rgbrn_b"])
ax.set_xlim(-0.35, 5.75)
ax.set_ylabel("Macro NMSE (dB)")
bracket(ax, 5.34, val[("F", "rgbrn_zs")], val[("F", "lmmse_zs")], -0.17)
ax.text(5.55, (val[("F", "rgbrn_zs")] + val[("F", "lmmse_zs")]) / 2, f"{lead_a['F']:.2f} dB", rotation=90,
        ha="center", va="center", fontsize=6.2, color=INK, zorder=6)
panel_label(ax, "(a)")
ax.text(0.015, 0.035, "fitted without TGn A, C–F", transform=ax.transAxes, ha="left", va="bottom", fontsize=6.2,
        color=INK)

# (b) no profile information (same y range as (a), tick labels shown once)
draw(bx, ["ls", "lmmse_pool", "rgbrn_mix"])
bx.set_xlim(-0.45, 5.35)
bx.tick_params(axis="y", labelleft=False)
bracket(bx, -0.27, val[("A", "rgbrn_mixed")], val[("A", "lmmse_pooled")], 0.15)
bx.text(0.08, -21.0, f"{lead_b['A']:.2f} dB", ha="left", va="center", fontsize=6.2, color=INK, zorder=6)
panel_label(bx, "(b)")
bx.text(0.985, 0.035, "one weight set / one covariance", transform=bx.transAxes, ha="right", va="bottom", fontsize=6.2,
        color=INK)

# (c) board packet errors per profile
mpl.rcParams["hatch.linewidth"] = 0.35
HATCH = "//////"
W = 0.40
BOARD_INK = INK
kw_b = dict(facecolor=LIGHT["blue"], edgecolor=BOARD_INK, linewidth=0.4, hatch=HATCH, zorder=3)
kw_m = dict(facecolor=BLUE, edgecolor=BOARD_INK, linewidth=0.4, zorder=3)
cx.bar(X - W / 2, err_b, width=W, **kw_b)
cx.bar(X + W / 2, err_m, width=W, **kw_m)
cx.set_xlim(-0.6, 5.65)
cx.set_ylim(0, 720)
cx.set_xticks(X)
cx.set_xticklabels([f"{p}\n " for p in PROFILES])
for i, n in enumerate(n_pk):                    # packet counts: second tick-label line in the board colour
    cx.annotate(f"{n:,}", xy=(i, 0), xycoords=("data", "axes fraction"), xytext=(0, -10.8), textcoords="offset points",
                ha="center", va="top", fontsize=6.5, color=BOARD_INK, annotation_clip=False).set_in_layout(False)
cx.yaxis.set_major_locator(MultipleLocator(100))
cx.set_xlabel("TGn profile / board packets")
cx.set_ylabel("Board packet errors")
cx.grid(axis="x", visible=False)
for i, p in enumerate(PROFILES):
    if p in ("D", "E", "F"):
        sign = MINUS if change[i] < 0 else "+"
        cx.text(i + 0.04, max(err_b[i], err_m[i]) + 9, f"{sign}{abs(change[i]):.1f}%", ha="center", va="bottom",
                fontsize=6.2, color=BOARD_INK, fontweight="bold", zorder=5)
panel_label(cx, "(c)")

# legends (placed once the layout is known)
fig.canvas.draw()
legend_table(ax, ["rgbrn_b", "lmmse_b", "ls"])
legend_table(bx, ["rgbrn_mix", "lmmse_pool", "ls"])
w_in, h_in = axes_inches(cx)
x_in, y_top = 0.06, h_in - 0.075
NAME_C, VAL_C = 0.85, 0.27
xr = (x_in + 0.215 + NAME_C + VAL_C) / w_in
cx.text(xr, y_top / h_in, f"errors in {int(n_pk.sum()):,} packets", transform=cx.transAxes, ha="right", va="center",
        fontsize=6.2, color=BOARD_INK)
for i, (txt, tot, kw, weight) in enumerate((("TGn-B weights", int(err_b.sum()), kw_b, "normal"),
                                            ("mixture weights", int(err_m.sum()), kw_m, "bold"))):
    y = y_top - (i + 1) * 0.110
    cx.add_patch(Rectangle((x_in / w_in, (y - 0.036) / h_in), 0.17 / w_in, 0.072 / h_in, transform=cx.transAxes,
                           **dict(kw, zorder=5)))
    cx.text((x_in + 0.215) / w_in, y / h_in, txt, transform=cx.transAxes, ha="left", va="center", fontsize=6.3,
            fontweight=weight)
    cx.text(xr, y / h_in, f"{tot:,}", transform=cx.transAxes, ha="right", va="center", fontsize=6.3, fontweight=weight,
            color=BOARD_INK)

save(fig, "fig09_af")
print("A-F macro:", {k: round(val[("A-F", m)], 2) for k, m in SRC.items()})
