"""fig07_per: packet error rate vs SNR, 802.11 MCS3 and MCS7 on TGn-B (C++ system level + board).

Data (copied into ../data, provenance in ../data/PROVENANCE.md):
  per_cpp_methods.csv            C++ PER, 3 methods, 8 waterfall points, 200 packets, Wilson 95%
  per_tgnb_mcs3_200_system.csv   manuscript tables: adds MCS3 15 dB (and verifies the shared rows)
  per_tgnb_mcs7_200_system.csv   manuscript tables: adds MCS7 30/35/40 dB
  per_board.csv                  g3 PS-design board measurement, 8 points x 200 packets, Wilson 95%
"""
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from figstyle import *  # noqa: F401,F403
import matplotlib.pyplot as plt
import matplotlib.patheffects as pe

DATA = DATA_DIR

# ------------------------------------------------------------------ data
cpp = pd.read_csv(os.path.join(DATA, "per_cpp_methods.csv"))
cpp = cpp.rename(columns={"wilson95_low": "lo", "wilson95_high": "hi", "errors": "err"})
cpp["method"] = cpp["method"].replace({"binary_cpp": "rgbrn", "original_openwifi": "openwifi"})
cpp = cpp[["mcs", "snr_db", "method", "packets", "err", "per", "lo", "hi"]]

full = pd.concat([pd.read_csv(os.path.join(DATA, "per_tgnb_mcs3_200_system.csv")),
                  pd.read_csv(os.path.join(DATA, "per_tgnb_mcs7_200_system.csv"))], ignore_index=True)
full = full.rename(columns={"transmitted_packets": "packets", "packet_errors": "err",
                            "per_wilson95_lower": "lo", "per_wilson95_upper": "hi"})
full["method"] = full["method"].replace({"binary_cpp": "rgbrn", "original_openwifi": "openwifi"})
full = full[["mcs", "snr_db", "method", "packets", "err", "per", "lo", "hi"]]

# the 24 shared rows must be identical in both sources
chk = cpp.merge(full, on=["mcs", "snr_db", "method"], suffixes=("_a", "_b"))
assert len(chk) == 24
for c in ("packets", "err", "per", "lo", "hi"):
    assert np.allclose(chk[c + "_a"], chk[c + "_b"], atol=1e-12), c

extra = [(3, 15.0), (7, 30.0), (7, 35.0), (7, 40.0)]
add = pd.concat([full[(full.mcs == m) & (full.snr_db == s)] for m, s in extra], ignore_index=True)
per = pd.concat([cpp, add], ignore_index=True).sort_values(["mcs", "method", "snr_db"])

board = pd.read_csv(os.path.join(DATA, "per_board.csv"))
assert len(board) == 8
assert board["board_packets"].sum() == 1600 and board["board_errors"].sum() == 619
# the legend's "x/8 inside C++ 95% intervals", recomputed against the simulation rows that are plotted
n_inside = 0
for r in board.itertuples():
    s = per[(per.mcs == r.mcs) & (per.snr_db == r.snr_db) & (per.method == "rgbrn")].iloc[0]
    n_inside += int(s.lo <= r.board_per <= s.hi)
assert n_inside == int(board["inside_cpp_wilson_ci"].sum()) == 8, n_inside


def curve(m, method):
    d = per[(per.mcs == m) & (per.method == method)].sort_values("snr_db")
    return d.snr_db.values, d.per.values, d.lo.values, d.hi.values, d.err.values


def cross(x, y, level=0.5):
    """first downward crossing of `level`, linear interpolation in PER (F6 section 3.4 method)."""
    for i in range(len(x) - 1):
        if y[i] > level >= y[i + 1]:
            return x[i] + (y[i] - level) / (y[i] - y[i + 1]) * (x[i + 1] - x[i])
    raise ValueError


# ------------------------------------------------------------------ derived numbers (checked against F6)
gains = {}
for m in (3, 7):
    xc = {k: cross(*curve(m, k)[:2]) for k in ("rgbrn", "openwifi", "ls")}
    gains[m] = xc
    print(f"MCS{m} 50% crossings", {k: round(v, 2) for k, v in xc.items()},
          "gain ow %.2f  ls %.2f" % (xc["openwifi"] - xc["rgbrn"], xc["ls"] - xc["rgbrn"]))
ref = {3: (0.45, 0.93), 7: (0.51, 1.30)}
for m in (3, 7):
    assert abs(gains[m]["openwifi"] - gains[m]["rgbrn"] - ref[m][0]) < 0.006
    assert abs(gains[m]["ls"] - gains[m]["rgbrn"] - ref[m][1]) < 0.006

wf = [(3, 9.0), (3, 10.0), (3, 11.0), (7, 20.0), (7, 22.0)]
tot = {k: sum(int(per[(per.mcs == m) & (per.snr_db == s) & (per.method == k)].err.iloc[0]) for m, s in wf)
       for k in ("rgbrn", "openwifi", "ls")}
red_ow = 1 - tot["rgbrn"] / tot["openwifi"]
red_ls = 1 - tot["rgbrn"] / tot["ls"]
print("pooled errors", tot, "reduction vs openwifi %.1f%%, vs LS %.1f%%" % (100 * red_ow, 100 * red_ls))
assert round(100 * red_ow, 1) == 20.2 and round(100 * red_ls, 1) == 38.3

# ------------------------------------------------------------------ figure
# Three axes: (a) MCS3 | (b) MCS7 waterfall | continuation of (b) behind an axis break.  (a) and the first part of
# (b) have the same inches per dB, so the SNR-gain brackets compare directly across the panels.
PANEL_MCS = (3, 7, 7)
XL = {0: (8.55, 15.45), 1: (17.5, 26.0), 2: (28.5, 41.5)}
XT = {0: [9, 10, 11, 12, 13, 14, 15], 1: [18, 20, 22, 25], 2: [30, 35, 40]}
WIDTHS = [XL[0][1] - XL[0][0], XL[1][1] - XL[1][0], 2.6]     # the 30-40 dB continuation is drawn compressed
YL = (-0.045, 1.065)
ORDER = [("ls", 0.6), ("openwifi", 0.7), ("rgbrn", 0.8)]   # draw order (zorder base); RG-BRN on top
BR_Y = (0.27, 0.17)                                         # bracket rows (PER) for openwifi / LS gains
MS = {"rgbrn": 3.6, "openwifi": 4.4, "ls": 4.6}             # open markers a little larger -> rings stay visible
# horizontal offsets (inches) of the interval bars only; markers always sit at the true SNR
DODGE_IN = {"ls": -0.022, "openwifi": -0.011, "rgbrn": 0.0, "board": 0.012}
TICK_KW = dict(marker="|", markersize=8.0, markeredgewidth=1.1, linestyle="none")
VS = {"openwifi": "openwifi", "ls": "LS"}                   # comparator names in the gain key
# every point of every curve lies inside one of the drawn x ranges (the break hides no data)
for m in (3, 7):
    for k in ("rgbrn", "openwifi", "ls"):
        for v in curve(m, k)[0]:
            assert any(XL[i][0] < v < XL[i][1] for i in range(3) if PANEL_MCS[i] == m), (m, k, v)


def build(ipd):
    """ipd: inches per dB of each axes (measured from a first pass, used to dodge the bars)."""
    fig, axes = plt.subplots(1, 3, figsize=(DOUBLE, 2.35), layout="constrained",
                             gridspec_kw=dict(width_ratios=WIDTHS))
    fig.get_layout_engine().set(w_pad=2 / 72, h_pad=2 / 72, wspace=0.02, hspace=0.04)
    handles = {}
    for i, (ax, m) in enumerate(zip(axes, PANEL_MCS)):
        dd = {k: v / ipd[i] for k, v in DODGE_IN.items()}      # inches -> dB
        clip = m == 7                                           # the two MCS7 axes share the curves
        ax.axhline(0.5, color=GREY, lw=0.45, ls=(0, (1.5, 2.0)), zorder=1)
        for k, z in ORDER:
            x, y, lo, hi, _ = curve(m, k)
            st = style(k)
            st.pop("label")
            ln, = ax.plot(x, y, zorder=z + 2, clip_on=clip, markersize=MS[k], **st)
            handles[k] = ln
            _, caps, bars = ax.errorbar(x + dd[k], y, yerr=[np.clip(y - lo, 0, None), np.clip(hi - y, 0, None)],
                                        fmt="none", ecolor=st["color"], elinewidth=0.45, capsize=1.1, capthick=0.45,
                                        alpha=0.75, zorder=z + 1)
            for art in (*caps, *bars):
                art.set_clip_on(clip)
        # open markers of the two comparators re-drawn as rings above RG-BRN so coinciding points stay visible
        for k in ("openwifi", "ls"):
            x, y = curve(m, k)[:2]
            st = style(k)
            ax.plot(x, y, linestyle="none", marker=st["marker"], markerfacecolor="none", markersize=MS[k],
                    markeredgecolor=st["color"], zorder=5, clip_on=clip)
        # board measurement (true SNR) on top of the RG-BRN C++ curve
        b = board[(board.mcs == m) & (board.snr_db > XL[i][0]) & (board.snr_db < XL[i][1])]
        if len(b):
            bst = style("board", markerfacecolor=TEAL)
            bst.pop("label")
            bst.update(markersize=3.0, markeredgecolor="white", markeredgewidth=0.35)
            bd = ax.errorbar(b.snr_db.values + dd["board"], b.board_per.values,
                             yerr=[b.board_per.values - b.board_wilson95_low.values,
                                   b.board_wilson95_high.values - b.board_per.values],
                             ecolor=TEAL, elinewidth=0.6, capsize=1.4, capthick=0.6, zorder=6, **bst)
            for art in (bd.lines[0], *bd.lines[1], *bd.lines[2]):
                art.set_clip_on(clip)
            handles["board"] = bd
        ax.set_xlim(*XL[i])
        ax.set_ylim(*YL)
        ax.set_xticks(XT[i])
        ax.set_yticks([0, 0.25, 0.5, 0.75, 1.0])
        ax.set_yticklabels(["0", "0.25", "0.50", "0.75", "1.00"])
        ax.xaxis.set_minor_locator(plt.NullLocator())
        ax.yaxis.set_minor_locator(plt.NullLocator())
        if i == 2:
            continue                                            # continuation axes: no gains, labels or title
        # ---- SNR-gain brackets: dimension lines below the 50 % line, one per comparator, tied to the crossings by
        #      leaders; the comparator's marker closes each bracket and reappears in the key
        xr = gains[m]["rgbrn"]
        halo = [pe.withStroke(linewidth=2.2, foreground="white")]
        lvl = {"openwifi": BR_Y[0], "ls": BR_Y[1]}
        ax.plot([xr, xr], [0.5, lvl["ls"]], color=BLUE, lw=0.65, ls=(0, (1.3, 1.1)), zorder=2.2, path_effects=halo[:1])
        ax.text(0.975, 0.955, "SNR gain at 50% PER", transform=ax.transAxes, ha="right", va="top", fontsize=6.3,
                color=INK)
        for row, k in enumerate(("openwifi", "ls")):
            xc, yb, col = gains[m][k], lvl[k], style(k)["color"]
            ax.plot([xc, xc], [0.5, yb], color=col, lw=0.65, ls=(0, (1.3, 1.1)), zorder=2.2, path_effects=halo[:1])
            ax.plot([xr, xc], [yb, yb], color=col, lw=1.1, marker="|", markersize=4.4, markeredgewidth=0.9,
                    solid_capstyle="butt", zorder=2.6, path_effects=halo, clip_on=False)
            mk = dict(linestyle="none", marker=style(k)["marker"], markersize=3.6, markerfacecolor="white",
                      markeredgecolor=col, markeredgewidth=0.7)
            ax.plot([xc], [yb], zorder=2.7, **mk)
            ky = 0.845 - 0.088 * row
            ax.plot([KEY_X[i]], [ky], transform=ax.transAxes, zorder=2.7, **mk)
            ax.text(KEY_X[i] + KEY_DX[i], ky - 0.004, f"{ref[m][row]:.2f} dB vs {VS[k]}", transform=ax.transAxes,
                    ha="left", va="center", fontsize=6.3, fontweight="bold", color=INK, zorder=7)
        # 50 % crossing ticks: beneath every marker, thin white halo
        for k, xc in gains[m].items():
            ax.plot([xc], [0.5], color=style(k)["color"], zorder=2.5,
                    path_effects=[pe.withStroke(linewidth=1.8, foreground="white")], **TICK_KW)
        ax.set_xlabel("SNR (dB)")
        panel_label(ax, f"({'ab'[i]}) MCS{m}")
    axes[0].set_ylabel("Packet error rate")

    # ---- axis break between the two MCS7 axes
    axes[1].spines["right"].set_visible(False)
    axes[2].spines["left"].set_visible(False)
    axes[2].tick_params(axis="y", which="both", left=False, right=False, labelleft=False)
    brk = dict(marker=[(-1, -2), (1, 2)], markersize=5, linestyle="none", color=INK, markeredgewidth=0.6,
               clip_on=False, zorder=10)
    axes[1].plot([1, 1], [0, 1], transform=axes[1].transAxes, **brk)
    axes[2].plot([0, 0], [0, 1], transform=axes[2].transAxes, **brk)

    # ---- legend (one row above both panels, off the data); the proposed method in bold as in the other plots
    labs = [("rgbrn", "RG-BRN, simulation"), ("openwifi", "openwifi receiver estimator, simulation"),
            ("ls", "LS, simulation"),
            ("board", f"RG-BRN, ZCU102 board ({n_inside}/{len(board)} inside C++ 95% intervals)")]
    leg = fig.legend([handles[k] for k, _ in labs], [l for _, l in labs], loc="outside upper center", ncol=4,
                     fontsize=6.4, handlelength=2.0, handletextpad=0.5, columnspacing=1.5, frameon=False)
    for j in (0, 3):
        leg.get_texts()[j].set_fontweight("bold")
    return fig, axes, leg


# key position (axes fraction) in the empty upper right of (a) and (b): marker x and text offset
KEY_X = {0: 0.655, 1: 0.665}
KEY_DX = {0: 0.030, 1: 0.026}

# pass 1 measures the axes widths, pass 2 draws with the bars dodged by a fixed physical distance
ipd = {0: 0.37, 1: 0.37, 2: 0.08}
fig, axes, leg = build(ipd)
fig.canvas.draw()
ipd = {i: ax.get_window_extent().width / fig.dpi / (XL[i][1] - XL[i][0]) for i, ax in enumerate(axes)}
plt.close(fig)
print("inches per dB: (a) %.4f, (b) %.4f, (b) continuation %.4f" % (ipd[0], ipd[1], ipd[2]))
assert abs(ipd[0] / ipd[1] - 1) < 0.01, ipd                  # equal dB scale of the two waterfall panels
fig, axes, leg = build(ipd)
fig.canvas.draw()
bb = leg.get_window_extent(fig.canvas.get_renderer())
print("legend width %.3f in of %.2f in" % (bb.width / fig.dpi, DOUBLE))
assert bb.x0 >= 0 and bb.x1 <= fig.bbox.width, (bb.x0, bb.x1, fig.bbox.width)
save(fig, "fig07_per")
