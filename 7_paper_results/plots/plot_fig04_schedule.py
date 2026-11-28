"""Fig. 5 - two-phase cross-frame schedule as a data-driven timeline (RG-BRN channel-first engine).

Every bar is a real job interval read from the RTL-simulation trace pipeline_overlap.csv
(columns job_go / job_done / phase_admit are 9-bit hex masks: bit 0 = frontend, bit k+1 = block k,
bit 8 = backend; cycle = estimator (CE) clock cycle, 200 MHz).  Data are read from ../data only
(copies of the research-workspace traces, provenance in ../data/PROVENANCE.md).

  (a) isolated frame      : fig04_iso_*   (S-DSE iso_pe64x64_b64, frame 0 of 12 isolated frames), beside it the
                            isolated latency of the 32+32 and 64+64 PE configurations as segmented bars:
                            fig04_latency_breakdown.csv (job durations + hand-overs). Totals are cross-checked
                            against dse_results.csv and the 64+64 PE segments against the (a) trace.
  (b) saturated traffic   : fig04_sat_*   (S-SAT, 16 frames; frames 0-4 in five styles, later frames in grey)

Phase coding follows Fig. 1: phase 0 = amber fill, phase 1 = white.  Keys sit in the two heading rows
(swatches + 1-3 word labels).

Run: python -B 7_paper_results/plots/plot_fig04_schedule.py
"""
import os

import matplotlib.colors as mcolors
import matplotlib.patheffects as pe
import numpy as np
import pandas as pd
from matplotlib.patches import Rectangle

from figstyle import *   # noqa: F401,F403  (palette, DOUBLE, save, ...)

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.normpath(os.path.join(HERE, "..", "data"))

mpl.rcParams["hatch.linewidth"] = 0.3

# --------------------------------------------------------------------------- trace parsing
STAGES = 9            # bit 0 frontend, bits 1..7 blocks 0..6, bit 8 backend
ROW_OF_STAGE = {0: 0, 1: 1, 2: 1, 3: 1, 4: 1, 5: 2, 6: 2, 7: 2, 8: 3}   # 0 FE, 1 engine 0, 2 engine 1, 3 BE
ROW_NAMES = ["Frontend", "Engine 0", "Engine 1", "Backend"]


def stage_label(s):
    return "FE" if s == 0 else ("BE" if s == 8 else f"B{s - 1}")


def parse_trace(path):
    """Return jobs [(frame, stage, go, done)], SELECT windows [(cycle, phase, admit_mask)]."""
    df = pd.read_csv(path, dtype=str)
    for c in ("phase_admit", "job_go", "job_done"):
        df[c] = df[c].apply(lambda s: int(s, 16))
    df["cycle"] = df["cycle"].astype(int)
    df["phase"] = df["phase"].astype(int)
    tags = df[[f"tag{k}" for k in range(STAGES)]].astype(int).to_numpy()
    cyc = df["cycle"].to_numpy()
    go_m, done_m = df["job_go"].to_numpy(), df["job_done"].to_numpy()
    n_go = [0] * STAGES
    open_job = {}
    jobs = []
    for i in range(len(df)):
        for b in range(STAGES):
            if (go_m[i] >> b) & 1:                        # n-th launch of a stage = n-th frame (in-order pipeline)
                assert tags[i, b] == n_go[b], (cyc[i], b, tags[i, b], n_go[b])   # frame tag agrees
                open_job[b] = (n_go[b], cyc[i])
                n_go[b] += 1
            if (done_m[i] >> b) & 1:
                f, g = open_job.pop(b)
                jobs.append((f, b, g, int(cyc[i])))
    assert not open_job
    sel = df[df["phase_admit"] != 0]
    selects = [(int(r.cycle), int(r.phase), int(r.phase_admit)) for r in sel.itertuples()]
    return jobs, selects, n_go


iso_jobs, iso_sel, _ = parse_trace(os.path.join(DATA, "fig04_iso_pipeline_overlap.csv"))
sat_jobs, sat_sel, sat_n = parse_trace(os.path.join(DATA, "fig04_sat_pipeline_overlap.csv"))
iso_lat = pd.read_csv(os.path.join(DATA, "fig04_iso_latency.csv"))
sat_lat = pd.read_csv(os.path.join(DATA, "fig04_sat_latency.csv"))

# ----- isolated frame 0
iso0 = sorted([j for j in iso_jobs if j[0] == 0], key=lambda j: j[1])
iso_launch = int(iso_lat.frontend_launch[0])
iso_out = int(iso_lat.output_valid[0])
assert iso_launch == iso0[0][2] and iso_out == iso0[-1][3] + 1
ISO_LAT = iso_out - iso_launch
assert ISO_LAT == 1417
dur = {s: [j[3] - j[2] for j in iso0 if j[1] == s][0] for s in range(STAGES)}
assert dur[0] == 410 and all(dur[s] == 129 for s in range(1, 8)) and dur[8] == 87
iso_win = [(c, p) for c, p, _ in iso_sel if c <= iso_out]
assert [p for _, p in iso_win] == [1, 0, 1, 0, 1, 0, 1, 0, 1]      # frontend = 1, B0 = 0, ..., backend = 1

# ----- saturated run
out_valid = {int(r.frame): int(r.output_valid) for r in sat_lat.itertuples()}
for f in (0, 1, 2):
    be = [j for j in sat_jobs if j[0] == f and j[1] == 8][0]
    assert be[3] + 1 == out_valid[f]
INTERVALS = [out_valid[1] - out_valid[0], out_valid[2] - out_valid[1]]
assert INTERVALS == [673, 673]
sat_win = [(c, p) for c, p, _ in sat_sel]

# frames served by the phase window that opens at cycle 2565 (phase 1): stage -> frame via completed-job count
sel_c, _, sel_mask = [s for s in sat_sel if s[0] == 2565][0]
served = []
for b in range(STAGES):
    if (sel_mask >> b) & 1:
        served.append(sum(1 for j in sat_jobs if j[1] == b and j[3] < sel_c))
assert sorted(served) == [0, 1, 2, 3, 4], served
FIVE = sorted(served, reverse=True)
assert FIVE == [4, 3, 2, 1, 0]
WIN5 = (2565, [c for c, _ in sat_win if c > 2565][0])       # the five-frame phase-1 window (2565 .. 2977)
assert WIN5 == (2565, 2977)

# ----- steady-state phase lengths
lens = {}
for (c0, p0), (c1, _) in zip(sat_win[:-1], sat_win[1:]):
    lens.setdefault(p0, set()).add(c1 - c0)
assert 412 in lens[1] and 261 in lens[0]

# phase membership of every job: the window (SELECT cycle) that contains its launch
starts = np.array([c for c, _ in sat_win])
member = {0: set(), 1: set()}
for f, s, g, d in sat_jobs:
    member[sat_win[np.searchsorted(starts, g, side="right") - 1][1]].add(s)
assert member[1] == {0, 2, 4, 6, 8} and member[0] == {1, 3, 5, 7}, member      # phase 1: FE,B1,B3,B5,BE ; phase 0: B0,B2,B4,B6

# the (b) trace window ends at a phase boundary so that every bar and every strip cell inside it is complete
XMAX_B = [c for c in starts if c > 3911][0]
assert XMAX_B - 3911 == 412 and dict(sat_win)[3911] == 1
assert all(d <= XMAX_B for f, s, g, d in sat_jobs if g < XMAX_B)             # no bar is cut by the axis end


def us(cycles):
    """cycles -> microseconds at the nominal 5 ns period, rounded half up to 2 decimals."""
    return f"{(cycles * 5 + 5) // 10 / 100:.2f}"


# ----- isolated latency for both PE counts at 64/4 banks (backend includes the output cycle)
configs = {"pe32x32_b64": "32+32 PEs", "pe64x64_b64": "64+64 PEs"}
bd = pd.read_csv(os.path.join(DATA, "fig04_latency_breakdown.csv")).set_index("tag").loc[list(configs)]
dse = pd.read_csv(os.path.join(DATA, "dse_results.csv")).set_index("tag")
DESIGNS = []            # (name, frontend segment, block segment, number of blocks, backend segment, total)
BAR_LABELS = []         # (frontend, blocks, backend) bar labels, job cycles + hand-over (backend: + output cycle)
for tag, r in bd.iterrows():
    BAR_LABELS.append((f"{int(r.fe_job_cycles)}+{int(r.handover_cycles)}",
                       f"{int(r.n_blocks)} × ({int(r.block_job_cycles)}+{int(r.handover_cycles)})",
                       f"{int(r.be_job_cycles)}+{int(r.output_cycles)}"))
    seg_fe = int(r.fe_job_cycles + r.handover_cycles)
    seg_blk = int(r.block_job_cycles + r.handover_cycles)
    seg_be = int(r.be_job_cycles + r.output_cycles)
    total = seg_fe + int(r.n_blocks) * seg_blk + seg_be
    assert total == int(r.total_cycles) == int(dse.latency_cycles[tag]), (tag, total)
    DESIGNS.append((configs[tag], seg_fe, seg_blk, int(r.n_blocks), seg_be, total))
assert [d[1:] for d in DESIGNS] == [(412, 195, 7, 88, 1865), (412, 131, 7, 88, 1417)]
# The 64+64 PE segments are exactly the intervals of the trace drawn in panel (a).
iso_go = {j[1]: j[2] for j in iso0}
assert DESIGNS[1][1] == iso_go[1] - iso_launch and DESIGNS[1][4] == iso_out - iso_go[8]
assert all(iso_go[s + 1] - iso_go[s] == DESIGNS[1][2] for s in range(1, 8))
row = bd.loc["pe64x64_b64"]
assert (row.fe_job_cycles, row.block_job_cycles, row.be_job_cycles) == (dur[0], dur[1], dur[8])
SAVED_CYCLES = DESIGNS[0][5] - DESIGNS[1][5]
assert SAVED_CYCLES == 7 * (193 - 129) == 448

# --------------------------------------------------------------------------- drawing helpers
XMAX_A = 1560.0
PITCH = 0.176           # inch per row
LEFT, RIGHT = 0.64, 0.04
W = DOUBLE
AXW_B = W - LEFT - RIGHT
SCALE = AXW_B / XMAX_B                  # inch per cycle, identical in both panels
AXW_A = SCALE * XMAX_A
Y_ROWS = 4.0
Y_STRIP = (4.14, 4.82)
Y_TOP = 6.05            # axes top in row units (strip + dimension region above the 4 rows)
AX_H = Y_TOP * PITCH
ROW_CY = {r: Y_ROWS - r - 0.5 for r in range(4)}      # frontend on top
BAR_H = 0.74

TYPE_COL = {"bin": BLUE, "real": PURPLE}
PH0 = LIGHT["amber"]    # row-band tint of a phase-0 window (phase 1: white), as in Fig. 1


def mix(color, w):
    """Mix colour with white: w = share of the colour."""
    rgb = np.array(mcolors.to_rgb(color))
    return tuple(w * rgb + (1 - w) * np.ones(3))


FRAME_STYLE = {   # frame -> (fill share of the type colour, hatch)
    0: (0.45, None),
    1: (0.10, "////"),
    2: (0.10, "xxxx"),
    3: (0.10, "...."),
    4: (0.10, "\\\\\\\\"),
}
assert set(FRAME_STYLE) == set(FIVE)                        # every frame of the five-frame window has its own style
OTHER_FC = LIGHT["grey"]
PH0_CELL = mix(AMBER, 0.55)                                 # strip cell of phase 0 (Fig. 1: cAmber!55)


def stype(s):
    return "real" if s in (0, 8) else "bin"


def bar(ax, x0, y0, w, h, col, share, hatch, real, z, inx, iny):
    """Filled bar: type colour tint + optional light hatch + crisp outline; real-valued blocks get a second (inner)
    outline so that binary vs real-valued survives grayscale."""
    ax.add_patch(Rectangle((x0, y0), w, h, facecolor=mix(col, share), edgecolor=mix(col, 0.60) if hatch else "none",
                           hatch=hatch, linewidth=0, zorder=z))
    ax.add_patch(Rectangle((x0, y0), w, h, fill=False, edgecolor=col, linewidth=1.25 if real else 0.5,
                           zorder=z + 0.05))


INX, INY = 0.020 / SCALE, 0.020 / PITCH       # 0.020 in inset of the inner outline (cycles / row units)
HALO = [pe.withStroke(linewidth=1.5, foreground="white")]


def draw_job(ax, frame, stage, go, done, xmax, label=None):
    """One bar; frames 0-4 get type colour + distinct hatch; every later frame is a grey outline."""
    x0, x1 = go, min(done, xmax)
    if x1 <= x0:
        return
    row = ROW_OF_STAGE[stage]
    y0 = ROW_CY[row] - BAR_H / 2
    if frame in FRAME_STYLE:
        share, hatch = FRAME_STYLE[frame]
        bar(ax, x0, y0, x1 - x0, BAR_H, TYPE_COL[stype(stage)], share, hatch, stype(stage) == "real", 4, INX, INY)
        if done <= xmax:
            t = ax.text((x0 + x1) / 2, ROW_CY[row] - 0.02, label or stage_label(stage), ha="center", va="center",
                        fontsize=6.3, color=INK, zorder=5)
            if hatch:
                t.set_path_effects(HALO)
    else:
        ax.add_patch(Rectangle((x0, y0), x1 - x0, BAR_H, facecolor=OTHER_FC, edgecolor=GREY, linewidth=0.35, zorder=3))
        if done <= xmax:
            ax.text((x0 + x1) / 2, ROW_CY[row] - 0.02, stage_label(stage), ha="center", va="center", fontsize=6.3,
                    color=INK, alpha=0.78, zorder=3.5)


def frame_panel(ax, xmax):
    ax.set_xlim(0, xmax)
    ax.set_ylim(0, Y_TOP)
    ax.set_yticks([ROW_CY[r] for r in range(4)] + [sum(Y_STRIP) / 2])
    ax.set_yticklabels(ROW_NAMES + ["Phase\n(cycles)"], fontsize=6.5, linespacing=0.95)
    ax.tick_params(axis="y", length=0, pad=2)
    ax.grid(False)
    ax.xaxis.grid(True, color=GRID, linewidth=0.4)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    ax.spines["left"].set_linewidth(0.5)
    ax.spines["bottom"].set_linewidth(0.5)
    ticks = np.arange(0, xmax + 1, 500)
    ax.set_xticks(ticks)
    ax.set_xticklabels([f"{int(v):,}" for v in ticks])
    ax.tick_params(axis="x", length=2.2, width=0.5, labelsize=6.5, pad=1.5)
    for r in range(1, 4):                                   # faint row separators
        ax.axhline(Y_ROWS - r, color=GRID, linewidth=0.4, zorder=0.5)


def phase_overlay(ax, windows, end_cycle, xmax):
    """Phase windows: tinted band behind the rows (phase 0), strip with phase name and window length, fence lines.
    Phase 0 = amber fill, phase 1 = white (the coding of Fig. 1)."""
    bounds = [c for c, _ in windows] + [end_cycle]
    for i, (c0, p) in enumerate(windows):
        c1 = min(bounds[i + 1], xmax)
        if c0 >= xmax:
            break
        if p == 0:
            ax.add_patch(Rectangle((c0, 0), c1 - c0, Y_ROWS, facecolor=PH0, alpha=0.75, linewidth=0, zorder=0.2))
        ax.add_patch(Rectangle((c0, Y_STRIP[0]), c1 - c0, Y_STRIP[1] - Y_STRIP[0],
                               facecolor=PH0_CELL if p == 0 else "white", edgecolor=AMBER, linewidth=0.6, zorder=2))
        width = bounds[i + 1] - c0
        if c1 - c0 >= 60:
            txt = f"P{p}: {width}" if (width >= 250 and c1 - c0 >= width) else f"P{p}"
            ax.text((c0 + c1) / 2, sum(Y_STRIP) / 2 - 0.03, txt, ha="center", va="center", fontsize=6.3, color=INK,
                    zorder=5)
        if i > 0 and c0 < xmax:                             # global fence at every phase switch
            ax.plot([c0, c0], [0, Y_STRIP[1]], color=AMBER, linewidth=0.7, linestyle=(0, (3, 2)), zorder=1.2)


# --------------------------------------------------------------------------- figure
GAP_AB = 0.36
FIG_H = 0.05 + 0.15 + AX_H + GAP_AB + AX_H + 0.28
fig = plt.figure(figsize=(W, FIG_H))


def axes_at(bottom, width):
    return fig.add_axes([LEFT / W, bottom / FIG_H, width / W, AX_H / FIG_H])


bot_b = 0.28
bot_a = bot_b + AX_H + GAP_AB
axb = axes_at(bot_b, AXW_B)
axa = axes_at(bot_a, AXW_A)
frame_panel(axa, XMAX_A)
frame_panel(axb, XMAX_B)


def heading(x_in, ax, text):
    """Bold 8-pt heading above an axes row (the panel-title style of Figs. 2, 3 and 5); returns (baseline y, right
    edge) in inches."""
    y = ax.get_position().y1 * FIG_H + 0.025
    h = fig.text(x_in / W, y / FIG_H, text, fontsize=8.0, fontweight="bold", color=INK, ha="left", va="bottom")
    return y, h.get_window_extent(fig.canvas.get_renderer()).x1 / fig.dpi


CMP_X0 = LEFT + AXW_A + 0.16                      # left edge (inch) of the latency comparison beside panel (a)
HEAD_A, _ = heading(0.015, axa, "(a) Isolated frame")
_, END_CMP = heading(CMP_X0, axa, "Isolated latency (cycles)")
HEAD_B, END_B = heading(0.015, axb, "(b) Saturated traffic")

DOT = (0, (1, 1.6))
# ---------------------------------------------------------------- panel (a)
phase_overlay(axa, iso_win, iso_out, XMAX_A)
for f, s, g, d in iso0:
    draw_job(axa, 0, s, g, d, XMAX_A, label=f"FE {dur[0]}" if s == 0 else None)
y_dim = 5.3
for xv in (iso_launch, iso_out):
    axa.plot([xv, xv], [0, y_dim], color=EMPH, linewidth=0.5, linestyle=DOT, zorder=1.5)
axa.annotate("", xy=(iso_out, y_dim), xytext=(iso_launch, y_dim),
             arrowprops=dict(arrowstyle="<|-|>", color=EMPH, lw=0.7, shrinkA=0, shrinkB=0, mutation_scale=5))
axa.text((iso_launch + iso_out) / 2, y_dim + 0.12, f"{ISO_LAT:,} cycles = {us(ISO_LAT)} \u00b5s",
         ha="center", va="bottom", fontsize=6.3, color=EMPH, fontweight="bold")
# block cycles: bracket over the seven block intervals in the (empty) frontend row, backend cycles beside its bar
blk0 = min(j[2] for j in iso0 if j[1] == 1)
blk6 = max(j[3] for j in iso0 if j[1] == 7)
yk = ROW_CY[0] - 0.30
axa.plot([blk0, blk0, blk6, blk6], [yk - 0.13, yk, yk, yk - 0.13], color=INK, linewidth=0.6, zorder=5,
         solid_capstyle="butt")
axa.text((blk0 + blk6) / 2, yk + 0.35, f"7 blocks \u00d7 {dur[1]}", ha="center", va="center", fontsize=6.3, color=INK,
         zorder=5.5, bbox=dict(boxstyle="square,pad=0.12", facecolor="white", edgecolor="none"))
axa.text(iso_out + 22, ROW_CY[3] - 0.02, f"{dur[8]}", ha="left", va="center", fontsize=6.3, color=INK, zorder=5)

# ---------------------------------------------------------------- latency comparison (own axes in inch units)
CMP_W = W - RIGHT - CMP_X0
CMP_Y0 = bot_a - 0.11
CMP_H = bot_a + AX_H - CMP_Y0
axc = fig.add_axes([CMP_X0 / W, CMP_Y0 / FIG_H, CMP_W / W, CMP_H / FIG_H])
axc.set_xlim(0, CMP_W)
axc.set_ylim(0, CMP_H)
axc.axis("off")
CX0 = 1.03                                  # bar origin (inch)
CSC = (CMP_W - CX0 - 0.24) / DESIGNS[0][5]  # inch per cycle (the longest bar leaves room for its backend label)
CBH = 0.168                                 # bar height (inch)
CY = [CMP_H - 0.250, CMP_H - 0.790]          # bar centres: 32+32 and 64+64 PEs


def cx(cycles):
    return CX0 + cycles * CSC


bar_text = []                               # (label artist, bar width in inch or None for the backend label)
for (name, s_fe, s_blk, n_blk, s_be, total), (l_fe, l_blk, l_be), yc in zip(DESIGNS, BAR_LABELS, CY):
    deployed = name == configs["pe64x64_b64"]
    share = 0.45 if deployed else 0.22
    fw = "bold" if deployed else "normal"
    axc.text(0.0, yc, name, ha="left", va="center", fontsize=6.5, color=INK, fontweight=fw)
    axc.text(CX0 - 0.05, yc, f"{total:,}", ha="right", va="center", fontsize=6.8, color=INK, fontweight="bold")
    start = 0
    for width, kind, lab in ((s_fe, "real", l_fe), (n_blk * s_blk, "bin", l_blk), (s_be, "real", None)):
        bar(axc, cx(start), yc - CBH / 2, width * CSC, CBH, TYPE_COL[kind], share, None, kind == "real", 3, 0.018,
            0.018)
        if lab:
            bar_text.append((axc.text(cx(start + width / 2), yc - 0.003, lab, ha="center", va="center", fontsize=6.3,
                                      color=INK, zorder=5), width * CSC))
        start += width
    assert start == total
    bar_text.append((axc.text(cx(total) + 0.03, yc - 0.003, l_be, ha="left", va="center", fontsize=6.3, color=INK,
                              zorder=5), None))
for t, room in bar_text:                    # every label fits its bar; every backend label stays inside the figure
    box = t.get_window_extent(fig.canvas.get_renderer())
    if room is None:
        assert box.x1 / fig.dpi <= W - 0.005, (t.get_text(), box.x1 / fig.dpi, W)
    else:
        assert box.width / fig.dpi <= room - 0.02, (t.get_text(), box.width / fig.dpi, room)
    print(f"bar label {t.get_text()!r}: {box.width / fig.dpi:.3f} in, "
          + (f"right edge {box.x1 / fig.dpi:.3f} of {W} in" if room is None else f"bar {room:.3f} in"))


T32, T64 = (d[5] for d in DESIGNS)
y_reduction = sum(CY) / 2
guide = dict(color=GREY, linewidth=0.5, linestyle=DOT, zorder=1)
axc.plot([cx(T32)] * 2, [y_reduction, CY[0] - CBH / 2], **guide)
axc.plot([cx(T64)] * 2, [CY[1] + CBH / 2, y_reduction], **guide)
axc.annotate("", xy=(cx(T64), y_reduction), xytext=(cx(T32), y_reduction),
             arrowprops=dict(arrowstyle="-|>", color=INK, lw=0.8, shrinkA=0, shrinkB=0, mutation_scale=6))
axc.text(cx(T64) - 0.045, y_reduction, f"\u2212{SAVED_CYCLES} cycles: 64-channel arrays",
         ha="right", va="center", fontsize=6.3, color=INK, zorder=5)

# ---------------------------------------------------------------- keys in the two heading rows (inch units)
axk = fig.add_axes([0, 0, 1, 1])
axk.set_xlim(0, W)
axk.set_ylim(0, FIG_H)
axk.axis("off")
SWW, SWH = 0.20, 0.090


def key_row(items, y_base, x_right, gap=0.15):
    """Right-aligned row of keys: items = [(kind, frame, label)]; returns the left edge (inch)."""
    renderer = fig.canvas.get_renderer()
    texts = [axk.text(0, y_base + 0.055, lab, ha="left", va="center", fontsize=6.3, color=INK) for _, _, lab in items]
    symw = [0.07 if kind in ("dot", "fence") else SWW for kind, _, _ in items]
    widths = [s + 0.05 + t.get_window_extent(renderer).width / fig.dpi for s, t in zip(symw, texts)]
    x = x_right - sum(widths) - gap * (len(items) - 1)
    left = x
    yc = y_base + 0.055
    for (kind, fr, _), t, s, wd in zip(items, texts, symw, widths):
        if kind in ("bin", "real"):
            bar(axk, x, yc - SWH / 2, s, SWH, TYPE_COL[kind], 0.45, None, kind == "real", 4, 0.018, 0.018)
        elif kind == "frame":                       # neutral swatch: the hatch alone identifies the frame
            share, hatch = FRAME_STYLE[fr]
            bar(axk, x, yc - SWH / 2, s, SWH, INK, share, hatch, False, 4, 0.018, 0.018)
        elif kind == "other":
            axk.add_patch(Rectangle((x, yc - SWH / 2), s, SWH, facecolor=OTHER_FC, edgecolor=GREY, linewidth=0.35))
        elif kind == "dot":
            axk.plot([x + s / 2] * 2, [yc - 0.06, yc + 0.06], color=EMPH, linewidth=0.7, linestyle=DOT)
        elif kind == "fence":
            axk.plot([x + s / 2] * 2, [yc - 0.06, yc + 0.06], color=AMBER, linewidth=0.7, linestyle=(0, (3, 2)))
        t.set_position((x + s + 0.05, yc))
        x += wd + gap
    return left


left_a = key_row([("bin", 0, "binary blocks"), ("real", 0, "real-valued FE, BE")], HEAD_A, W - RIGHT - 0.02)
left_b = key_row([("frame", f, f"frame {f}") for f in sorted(FRAME_STYLE)] +
                 [("other", 0, "later frames"), ("dot", 0, "launch / output"), ("fence", 0, "global fence")],
                 HEAD_B, W - RIGHT - 0.02)
print(f"heading ends {END_CMP:.3f}, {END_B:.3f} in; key rows start {left_a:.3f}, {left_b:.3f} in")
assert left_a > END_CMP + 0.12 and left_b > END_B + 0.12, (left_a, END_CMP, left_b, END_B)   # keys clear the headings

# ---------------------------------------------------------------- panel (b)
phase_overlay(axb, sat_win, XMAX_B, XMAX_B)
for f, s, g, d in sat_jobs:
    if f not in FRAME_STYLE and g < XMAX_B:
        draw_job(axb, f, s, g, d, XMAX_B)
for f, s, g, d in sat_jobs:
    if f in FRAME_STYLE:
        draw_job(axb, f, s, g, d, XMAX_B)
# output markers and the measured intervals
y_dim = 5.3
Y_GAP = 5.12                       # the output lines skip the strip / bracket band (Y_ROWS .. Y_GAP)
outs = [out_valid[f] for f in (0, 1, 2)]
for f, xv in zip((0, 1, 2), outs):
    for span in ((0, Y_ROWS), (Y_GAP, y_dim)):
        axb.plot([xv, xv], span, color=EMPH, linewidth=0.5, linestyle=DOT, zorder=1.5)
    axb.text(xv + 45, ROW_CY[3] - 0.02, f"out {f}", ha="left", va="center", fontsize=6.3, color=EMPH, zorder=5)
for xa, xb, iv in zip(outs[:-1], outs[1:], INTERVALS):
    axb.annotate("", xy=(xb, y_dim), xytext=(xa, y_dim),
                 arrowprops=dict(arrowstyle="<|-|>", color=EMPH, lw=0.7, shrinkA=0, shrinkB=0, mutation_scale=5))
    axb.text((xa + xb) / 2, y_dim + 0.12, f"{iv} cycles = {us(iv)} \u00b5s", ha="center", va="bottom",
             fontsize=6.3, color=EMPH, fontweight="bold")
# five frames in flight: bracket over the phase-1 window that holds FE, B1, B3, B5, BE of five different frames
yb = 5.06
axa.set_xlabel("Cycle", fontsize=6.8, labelpad=0.5)   # time-axis label of panel (a)
axb.plot([WIN5[0] + 8, WIN5[0] + 8, WIN5[1] - 8, WIN5[1] - 8], [yb - 0.10, yb, yb, yb - 0.10], color=INK, linewidth=0.7,
         zorder=5, solid_capstyle="butt")
axb.text(WIN5[0] - 30, yb + 0.03, "5 frames in flight", ha="right", va="center", fontsize=6.3, color=INK)
axb.set_xlabel("Estimator clock cycle (200 MHz; 1,000 cycles = 5 \u00b5s)", fontsize=6.8, labelpad=1.5)

save(fig, "fig04_schedule")
w, h = fig.get_size_inches()
print(f"size {w:.3f} x {h:.3f} in; iso latency {ISO_LAT}; sat intervals {INTERVALS}; frames in flight {FIVE}; XMAX_B {XMAX_B}")
print("phase lengths seen:", {k: sorted(v) for k, v in lens.items()})
print("latency segments:", DESIGNS, f"32+32 to 64+64 PEs: {SAVED_CYCLES} fewer cycles")
print("sat windows to XMAX:", [(c, p) for c, p in sat_win if c <= XMAX_B])
