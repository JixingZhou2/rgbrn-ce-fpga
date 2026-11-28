"""Shared matplotlib style for every data plot of the TCAS-I manuscript (RG-BRN).

Usage in a plot script (placed next to this file, in 7_paper_results/plots/):

    from figstyle import *
    fig, ax = new_fig(SINGLE, 2.25)            # width in inches, height in inches
    ax.plot(x, y, **style('rgbrn'))
    panel_label(ax, '(a)')
    save(fig, 'fig05_nmse')                    # -> <FIG_DIR>/fig06_nmse.pdf + <FIG_DIR>/preview/fig06_nmse.png

Rules (see ../diagrams/FIGURE_GUIDE.md): plots are drawn at 1:1 print size (SINGLE = 3.5 in column,
DOUBLE = 7.16 in page width); text >= 6 pt at final size; no title inside the artwork; vector PDF with
embedded TrueType fonts; the palette below is identical to the TikZ palette in ../diagrams/figcommon.tex so
diagrams and plots form one family.  Colours never carry meaning alone: every series also has its own
marker or line style so the figure survives grayscale printing.
"""
from __future__ import annotations

import os

import matplotlib as mpl
import matplotlib.pyplot as plt
from matplotlib.ticker import AutoMinorLocator

# ---------------------------------------------------------------- palette (== figcommon.tex)
INK = "#1F2A37"      # text and outlines
BLUE = "#2457A6"     # compute / proposed network (RG-BRN)
TEAL = "#15867B"     # memory / board measurement
AMBER = "#D98A1D"    # control / the receiver's own (openwifi) estimator
RED = "#B63A2B"      # pending board values in draft plots
EMPH = INK           # deadline / emphasis (ink, so that red in the manuscript marks only pending board values)
PURPLE = "#6B4C9A"   # reference / LMMSE
GREY = "#6F7782"     # neutral / baseline (least squares)
GRID = "#E3E6EA"     # thin light grid
LIGHT = {"blue": "#DCE5F3", "teal": "#D9EEEB", "amber": "#F8EBD5", "red": "#F5DEDA",
         "purple": "#E6E0F0", "grey": "#E4E6E9"}

# series -> (colour, marker, linestyle, label)
# The proposed network is always the solid blue circle (legends name the weight set); a dashed line is the covariance-based
# reference; the diamond belongs to the board measurement only.
SERIES = {
    "rgbrn":    dict(color=BLUE,   marker="o", linestyle="-",  label="RG-BRN (proposed)"),
    "rgbrn_af": dict(color=BLUE,   marker="o", linestyle="-",  label="RG-BRN, mixed A-F weights"),
    "openwifi": dict(color=AMBER,  marker="s", linestyle="-",  label="openwifi estimator"),
    "ls":       dict(color=GREY,   marker="^", linestyle="-",  label="LS"),
    "lmmse":    dict(color=PURPLE, marker=None, linestyle="--", label="reference LMMSE"),
    "lmmse_est": dict(color=PURPLE, marker="v", linestyle="--", label="covariance-fitted LMMSE"),
    # retrained single-stage controls (common-phase stress): 1-bit body = blue, real-valued twin = ink
    "ctl_l2":   dict(color=BLUE,   marker="X", linestyle=":",  label="1-bit, L2 proxy"),
    "ctl_fp32": dict(color=INK,    marker="p", linestyle="-.", label="FP32 twin"),
    "board":    dict(color=TEAL,   marker="D", linestyle="none", label="board measurement"),
    "rtl":      dict(color=INK,    marker="x", linestyle="none", label="RTL simulation"),
    "deadline": dict(color=EMPH,   marker=None, linestyle="-.", label="deadline"),
}

_OPEN_MARKERS = ("openwifi", "ls", "lmmse_est", "ctl_l2", "ctl_fp32")   # drawn with a white marker face

SINGLE = 3.5     # inches, one IEEE column
DOUBLE = 7.16    # inches, full text width

_HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.normpath(os.path.join(_HERE, "..", "data"))
FIG_DIR = os.path.normpath(os.environ.get("RGBRN_FIG_DIR") or os.path.join(_HERE, "..", "figures_out"))
PREVIEW_DIR = os.path.join(FIG_DIR, "preview")


def apply_style() -> None:
    mpl.rcParams.update({
        "font.family": "serif",
        "font.serif": ["Times New Roman", "STIXGeneral", "DejaVu Serif"],
        "mathtext.fontset": "stix",
        "font.size": 7.0,
        "axes.labelsize": 7.0,
        "axes.titlesize": 7.5,
        "xtick.labelsize": 6.5,
        "ytick.labelsize": 6.5,
        "legend.fontsize": 6.3,
        "legend.frameon": False,
        "legend.handlelength": 1.8,
        "legend.handletextpad": 0.5,
        "legend.borderaxespad": 0.3,
        "legend.labelspacing": 0.30,
        "axes.edgecolor": INK,
        "axes.labelcolor": INK,
        "text.color": INK,
        "xtick.color": INK,
        "ytick.color": INK,
        "axes.linewidth": 0.6,
        "xtick.major.width": 0.5,
        "ytick.major.width": 0.5,
        "xtick.minor.width": 0.35,
        "ytick.minor.width": 0.35,
        "xtick.major.size": 2.6,
        "ytick.major.size": 2.6,
        "xtick.minor.size": 1.4,
        "ytick.minor.size": 1.4,
        "xtick.direction": "in",
        "ytick.direction": "in",
        "axes.grid": True,
        "grid.color": GRID,
        "grid.linewidth": 0.4,
        "axes.axisbelow": True,
        "lines.linewidth": 1.0,
        "lines.markersize": 3.6,
        "lines.markeredgewidth": 0.6,
        "errorbar.capsize": 1.6,
        "figure.dpi": 150,
        "savefig.dpi": 300,
        "pdf.fonttype": 42,
        "ps.fonttype": 42,
        "axes.spines.top": True,
        "axes.spines.right": True,
    })


apply_style()


def style(name: str, **over) -> dict:
    """Matplotlib kwargs for a named series (color, marker, linestyle, label); override freely."""
    s = dict(SERIES[name])
    s.update(over)
    if s.get("marker"):
        s.setdefault("markerfacecolor", "white" if name in _OPEN_MARKERS else s["color"])
        s.setdefault("markeredgecolor", s["color"])
    return s


def new_fig(width: float = SINGLE, height: float = 2.3, nrows: int = 1, ncols: int = 1, **kw):
    """Figure at exact print size.  Uses constrained layout so nothing needs bbox_inches='tight'."""
    fig, axes = plt.subplots(nrows, ncols, figsize=(width, height), layout="constrained", **kw)
    fig.get_layout_engine().set(w_pad=2 / 72, h_pad=2 / 72, wspace=0.04, hspace=0.04)
    return fig, axes


def minor_ticks(ax, x: bool = True, y: bool = True) -> None:
    if x:
        ax.xaxis.set_minor_locator(AutoMinorLocator(2))
    if y:
        ax.yaxis.set_minor_locator(AutoMinorLocator(2))


def panel_label(ax, text: str, dx: float = 0.0, dy: float = 1.015, **kw) -> None:
    """'(a)' style label above the top-left corner of an axes (axes-fraction coordinates)."""
    ax.text(dx, dy, text, transform=ax.transAxes, ha="left", va="bottom",
            fontsize=7.5, fontweight="bold", color=INK, **kw)


def callout(ax, text: str, xy, xytext, color: str = INK, **kw) -> None:
    """Short annotation with a thin arrow (use to mark the one thing the reader should notice)."""
    ax.annotate(text, xy=xy, xytext=xytext, fontsize=6.3, color=color,
                arrowprops=dict(arrowstyle="-|>", color=color, lw=0.6, shrinkA=1, shrinkB=1,
                                mutation_scale=6), **kw)


def save(fig, name: str, preview_dpi: int = 220) -> str:
    """Write <FIG_DIR>/<name>.pdf and a PNG preview; print the physical size."""
    os.makedirs(PREVIEW_DIR, exist_ok=True)
    pdf = os.path.join(FIG_DIR, name + ".pdf")
    png = os.path.join(PREVIEW_DIR, name + ".png")
    fig.savefig(pdf, format="pdf")
    fig.savefig(png, format="png", dpi=preview_dpi)
    w, h = fig.get_size_inches()
    print(f"saved {pdf}  ({w:.2f} x {h:.2f} in); preview {png}")
    return pdf


__all__ = [n for n in dir() if not n.startswith("_") and n not in ("annotations", "os")]
