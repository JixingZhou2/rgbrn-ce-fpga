#!/usr/bin/env python3
"""make_figures.py - regenerate the figures of the paper from 7_paper_results/data and 7_paper_results/diagrams.

    python -B 7_paper_results/make_figures.py                  # the four data plots: Figs. 5, 6, 7 and 8
    python -B 7_paper_results/make_figures.py --diagrams       # plus the four TikZ diagrams: Figs. 1, 2, 3 and 4 (needs Tectonic)
    python -B 7_paper_results/make_figures.py --only fig06     # one figure; id or prefix, repeatable, any kind (also supp_dse)
    python -B 7_paper_results/make_figures.py --out DIR        # output directory (default 7_paper_results/figures_out, git-ignored)
    python -B 7_paper_results/make_figures.py --supplementary  # plus the plot that is not in the paper (supp_dse)
    python -B 7_paper_results/make_figures.py --strict         # SKIP (no Tectonic) and WARN (page size differs) count as failures
    python -B 7_paper_results/make_figures.py --list           # ids, sources, inputs and the page size of the paper's PDF
    python -B 7_paper_results/make_figures.py --only-cached    # diagrams: Tectonic must not download anything
    python -B 7_paper_results/make_figures.py --no-verify      # do not compare the plot inputs with data/SHA256SUMS.txt

One line per figure:  PASS | WARN | FAIL | SKIP.
  plot      PASS = every input exists and matches data/SHA256SUMS.txt, the script exits 0 (it asserts the numbers it prints), the
            PDF exists and its page size equals the page size of the PDF in the manuscript (+-0.5 pt).
  diagram   PASS = Tectonic exits 0 and the PDF exists; WARN = the page size differs from the manuscript's PDF by more than 1.5 pt
            (it depends on the TeX engine and package versions); SKIP = no Tectonic (set $TECTONIC or put `tectonic` on PATH).
Exit code: 0 when nothing FAILed (with --strict also no WARN or SKIP), 1 otherwise, 2 for a usage error.

Plots are written by the scripts in plots/ (shared style: plots/figstyle.py; the palette equals diagrams/figcommon.tex); each reads its
data from data/ by a path relative to the script and writes <name>.pdf and preview/<name>.png into the directory named by
RGBRN_FIG_DIR, which this program sets from --out.  Diagrams are compiled with Tectonic from diagrams/ (same as
diagrams/build_diagrams.ps1) into --out; no build product is left next to the sources.
Needs numpy, pandas and matplotlib for the plots (7_paper_results/requirements.txt); nothing else is read or downloaded.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import platform
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, List, NamedTuple, Optional, Sequence, Tuple

HERE = Path(__file__).resolve().parent            # 7_paper_results
PLOTS = HERE / "plots"
DIAGRAMS = HERE / "diagrams"
DATA = HERE / "data"
DEFAULT_OUT = HERE / "figures_out"

PLOT_TOL_PT = 0.5          # matplotlib page sizes are fixed by figsize: they must match exactly (rounding only)
DIAGRAM_TOL_PT = 1.5       # TikZ page sizes follow the TeX engine and the package versions


class Fig(NamedTuple):
    id: str                                  # file stem of the PDF
    label: str                               # figure number in the paper ("-" = not in the paper)
    kind: str                                # "plot" | "diagram"
    source: str                              # script / TeX source, relative to this folder
    inputs: Tuple[str, ...]                  # files of data/ read by a plot
    size_pt: Optional[Tuple[float, float]]   # MediaBox of the manuscript's figure PDF, points (1 in = 72 pt); None = not in the paper
    title: str


# The page sizes are the MediaBox values of the figure PDFs that the manuscript includes (measured with PyMuPDF).
FIGURES: List[Fig] = [
    Fig("fig01_overview", "Fig. 1", "diagram", "diagrams/fig01_overview.tex", (), (512.73, 313.81),
        "overall architecture: estimator in the 802.11 receive chain, RG-BRN on the channel-first engine"),
    Fig("fig02_network", "Fig. 2", "diagram", "diagrams/fig02_network.tex", (), (524.74, 229.29),
        "RG-BRN: data path and one residual block"),
    Fig("fig03_dataflow", "Fig. 3", "diagram", "diagrams/fig03_dataflow.tex", (), (511.06, 254.42),
        "datapath of one engine: column memory, read order, binary PE, write-back"),
    Fig("fig05_relpath", "Fig. 4", "diagram", "diagrams/fig05_relpath.tex", (), (247.89, 123.13),
        "reliability path in integer hardware and its frontend timing"),
    Fig("fig04_schedule", "Fig. 5", "plot", "plots/plot_fig04_schedule.py",
        ("fig04_iso_pipeline_overlap.csv", "fig04_iso_latency.csv", "fig04_sat_pipeline_overlap.csv", "fig04_sat_latency.csv",
         "fig04_latency_breakdown.csv", "dse_results.csv"),
        (515.52, 213.811), "two-phase cross-frame schedule from RTL traces (isolated frame, saturated traffic) and isolated latency at 32+32 and 64+64 PEs (64/4 banks)"),
    Fig("fig06_nmse", "Fig. 6", "plot", "plots/plot_fig06_nmse.py",
        ("nmse_by_snr.csv", "nmse_by_snr_practical_baselines.csv", "ablation_phase_stress.csv"), (515.52, 165.60),
        "NMSE on TGn-B against SNR, the RG-BRN advantage and the common-phase stress of the retrained networks"),
    Fig("fig07_per", "Fig. 7", "plot", "plots/plot_fig07_per.py",
        ("per_cpp_methods.csv", "per_tgnb_mcs3_200_system.csv", "per_tgnb_mcs7_200_system.csv", "per_board.csv"), (515.52, 169.20),
        "packet error rate on TGn-B, MCS3 and MCS7: C++ models in the RTL receiver, and the board"),
    Fig("fig09_af", "Fig. 8", "plot", "plots/plot_fig09_af.py",
        ("af_macro_by_profile.csv", "board_af2_pooled_by_profile_mcs.csv", "board_af2_pooled_overall.csv"), (515.52, 165.60),
        "TGn A-F: macro NMSE per profile and board packet errors per profile (the file name keeps the number 09)"),
    Fig("supp_dse", "-", "plot", "plots/plot_supp_dse.py", ("dse_latency.csv", "dse_results.csv", "latency_constants.json"), None,
        "supplementary, not in the paper: design space, isolated latency against map memory"),
]
BY_ID = {f.id: f for f in FIGURES}


# ------------------------------------------------------------------------------------------------ helpers
def rel(path: Path) -> str:
    """Path for messages: relative to 7_paper_results when inside it, else as given."""
    try:
        return path.resolve().relative_to(HERE).as_posix()
    except ValueError:
        return str(path)


_MEDIABOX = re.compile(rb"/MediaBox\s*\[\s*([-+0-9.eE]+)\s+([-+0-9.eE]+)\s+([-+0-9.eE]+)\s+([-+0-9.eE]+)\s*\]")


def pdf_page_size(path: Path) -> Optional[Tuple[float, float]]:
    """(width, height) of page 1 in points: MediaBox from the file bytes, else PyMuPDF when installed, else None."""
    data = path.read_bytes()
    m = _MEDIABOX.search(data)
    if m:
        x0, y0, x1, y1 = (float(v) for v in m.groups())
        return round(x1 - x0, 3), round(y1 - y0, 3)
    for mod in ("pymupdf", "fitz"):          # page object inside a compressed object stream (some TeX engines)
        try:
            lib = __import__(mod)
            r = lib.open(str(path))[0].rect
            return round(r.width, 3), round(r.height, 3)
        except Exception:
            continue
    return None


def load_sums() -> Dict[str, str]:
    """data/SHA256SUMS.txt: 'sha256  relative/name' per line."""
    p = DATA / "SHA256SUMS.txt"
    sums: Dict[str, str] = {}
    if p.is_file():
        for ln in p.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                h, _, name = ln.strip().partition("  ")
                sums[name.strip()] = h.strip().lower()
    return sums


def check_inputs(fig: Fig, verify: bool, sums: Dict[str, str]) -> Tuple[List[str], List[str]]:
    """(errors, notes) for the data files a plot reads."""
    errors, notes = [], []
    for name in fig.inputs:
        p = DATA / name
        if not p.is_file():
            errors.append("missing data file data/%s" % name)
        elif verify:
            if name not in sums:
                notes.append("data/%s is not listed in SHA256SUMS.txt" % name)
            elif hashlib.sha256(p.read_bytes()).hexdigest() != sums[name]:
                errors.append("data/%s does not match data/SHA256SUMS.txt (modified file; --no-verify draws anyway)" % name)
    return errors, notes


def find_tectonic() -> Optional[str]:
    """$TECTONIC (the executable or the folder that holds it), else `tectonic` on PATH.  An absolute path (the diagrams
    are compiled from their own folder); a TECTONIC that names no executable is reported before PATH is searched."""
    t = os.environ.get("TECTONIC", "").strip().strip('"')
    if t:
        p = Path(t)
        if p.is_dir():
            for n in ("tectonic.exe", "tectonic"):
                if (p / n).is_file():
                    return os.path.abspath(p / n)
        elif p.is_file():
            return os.path.abspath(p)
        print("warning: TECTONIC is set to %r but no Tectonic executable was found there; looking on PATH" % t,
              file=sys.stderr)
    found = shutil.which("tectonic")
    return os.path.abspath(found) if found else None


def tail(text: str, n: int = 14) -> str:
    lines = [ln for ln in (text or "").strip().splitlines() if ln.strip()]
    return "\n".join("    " + ln for ln in lines[-n:])


def size_text(sz: Optional[Tuple[float, float]]) -> str:
    return "%.3f x %.3f in" % (sz[0] / 72, sz[1] / 72) if sz else "size unknown"


class Result(NamedTuple):
    status: str            # PASS | WARN | FAIL | SKIP
    detail: str


def clear_outputs(fig: Fig, out: Path) -> None:
    """Delete the PDF and preview of an earlier run, so that a script that exits 0 without writing cannot pass on stale files."""
    for p in (out / (fig.id + ".pdf"), out / "preview" / (fig.id + ".png")):
        if p.is_file():
            p.unlink()


def environment() -> str:
    """Versions of the interpreter and the plot libraries (read from the package metadata; nothing is imported)."""
    from importlib import metadata
    parts = ["python " + platform.python_version()]
    for pkg in ("matplotlib", "numpy", "pandas"):
        try:
            parts.append("%s %s" % (pkg, metadata.version(pkg)))
        except Exception:
            parts.append("%s not installed" % pkg)
    return "; ".join(parts)


def tectonic_version(tectonic: str) -> str:
    try:
        p = subprocess.run([tectonic, "--version"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        return (p.stdout or p.stderr).strip().splitlines()[0]
    except Exception:
        return "version unknown"


# ------------------------------------------------------------------------------------------------ one figure
def finish(fig: Fig, pdf: Path, tol: float, seconds: float, extra: str = "") -> Result:
    if not pdf.is_file() or pdf.stat().st_size == 0:
        return Result("FAIL", "finished but %s was not written" % rel(pdf))
    got = pdf_page_size(pdf)
    msg = "%s  %s" % (rel(pdf), size_text(got))
    if fig.size_pt and got:
        dw, dh = got[0] - fig.size_pt[0], got[1] - fig.size_pt[1]
        if abs(dw) <= tol and abs(dh) <= tol:
            msg += " (= paper)"
        else:
            msg += " (paper %s; difference %+.2f x %+.2f pt)" % (size_text(fig.size_pt), dw, dh)
            return Result("FAIL" if fig.kind == "plot" else "WARN", msg + extra)
    elif fig.size_pt and not got:
        msg += " (page size could not be read; PyMuPDF would help)"
        return Result("WARN", msg + extra)
    return Result("PASS", "%s  [%.1f s]%s" % (msg, seconds, extra))


def run_plot(fig: Fig, out: Path, verify: bool, sums: Dict[str, str]) -> Result:
    script = HERE / fig.source
    if not script.is_file():
        return Result("FAIL", "no script %s" % fig.source)
    errors, notes = check_inputs(fig, verify, sums)
    if errors:
        return Result("FAIL", "; ".join(errors))
    env = dict(os.environ)
    env.update(RGBRN_FIG_DIR=str(out), MPLBACKEND="Agg", PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
    clear_outputs(fig, out)
    t0 = time.time()
    try:
        p = subprocess.run([sys.executable, "-B", str(script)], cwd=str(out), env=env, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=900)
    except subprocess.TimeoutExpired:
        return Result("FAIL", "%s did not finish within 900 s" % fig.source)
    if p.returncode != 0:
        hint = "\n    (install the plot requirements: python -m pip install -r 7_paper_results/requirements.txt)" \
            if "ModuleNotFoundError" in (p.stderr or "") else ""
        return Result("FAIL", "%s exit code %d\n%s%s" % (fig.source, p.returncode, tail(p.stderr or p.stdout), hint))
    return finish(fig, out / (fig.id + ".pdf"), PLOT_TOL_PT, time.time() - t0,
                  ("  note: " + "; ".join(notes)) if notes else "")


def run_diagram(fig: Fig, out: Path, tectonic: Optional[str], only_cached: bool) -> Result:
    tex = HERE / fig.source
    if not tex.is_file():
        return Result("FAIL", "no source %s" % fig.source)
    if tectonic is None:
        return Result("SKIP", "no Tectonic: set $TECTONIC or put `tectonic` on PATH (see diagrams/build_diagrams.ps1)")
    cmd = [tectonic, "--keep-logs"] + (["--only-cached"] if only_cached else []) + ["--outdir", str(out), tex.name]
    clear_outputs(fig, out)
    t0 = time.time()
    try:
        p = subprocess.run(cmd, cwd=str(DIAGRAMS), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1800)
    except subprocess.TimeoutExpired:
        return Result("FAIL", "Tectonic did not finish within 1800 s")
    if p.returncode != 0:
        return Result("FAIL", "Tectonic exit code %d (log: %s)\n%s" % (p.returncode, rel(out / (fig.id + ".log")), tail(p.stderr or p.stdout)))
    return finish(fig, out / (fig.id + ".pdf"), DIAGRAM_TOL_PT, time.time() - t0)


# ------------------------------------------------------------------------------------------------ command line
def select(only: Optional[Sequence[str]], diagrams: bool, supplementary: bool) -> List[Fig]:
    if only:
        return [f for f in FIGURES if any(f.id.startswith(o) for o in only)]
    return [f for f in FIGURES if (f.kind == "plot" and f.label != "-") or (diagrams and f.kind == "diagram")
            or (supplementary and f.label == "-")]


def list_figures() -> None:
    print("%-15s %-7s %-8s %-30s %s" % ("id", "paper", "kind", "source", "page size of the manuscript's PDF"))
    for f in FIGURES:
        by_default = f.kind == "plot" and f.label != "-"
        flag = "" if by_default else ("   [--diagrams]" if f.kind == "diagram" else "   [--supplementary]")
        print("%-15s %-7s %-8s %-30s %s%s" % (f.id, f.label, f.kind, f.source, size_text(f.size_pt) if f.size_pt else "-", flag))
        print("%24s%s" % ("", f.title))
        if f.inputs:
            print("%24sdata: %s" % ("", ", ".join(f.inputs)))


def main(argv: Optional[Sequence[str]] = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")      # a traceback tail must never stop the report on a narrow console encoding
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", action="append", metavar="ID", help="figure id or prefix (repeatable), e.g. fig06 or fig01_overview")
    ap.add_argument("--out", type=Path, help="output directory (default: 7_paper_results/figures_out)")
    ap.add_argument("--diagrams", action="store_true", help="also compile the four TikZ diagrams (Figs. 1, 2, 3, 4) with Tectonic")
    ap.add_argument("--supplementary", action="store_true", help="also draw the plots that are not in the paper")
    ap.add_argument("--strict", action="store_true", help="SKIP and WARN make the exit code 1")
    ap.add_argument("--only-cached", action="store_true", help="diagrams: pass --only-cached to Tectonic (no downloads)")
    ap.add_argument("--no-verify", action="store_true", help="do not compare the plot inputs with data/SHA256SUMS.txt")
    ap.add_argument("--list", action="store_true", help="list the figures and exit")
    a = ap.parse_args(argv)
    if a.list:
        list_figures()
        return 0
    figs = select(a.only, a.diagrams, a.supplementary)
    if not figs:
        print("no figure matches %s; ids: %s (the file name of the manuscript's Fig. 8 is fig09_af)" % (a.only, ", ".join(BY_ID)))
        return 2
    out = (a.out.resolve() if a.out else DEFAULT_OUT)
    out.mkdir(parents=True, exist_ok=True)
    sums = {} if a.no_verify else load_sums()
    if not a.no_verify and not sums:
        print("note: data/SHA256SUMS.txt is missing or empty; the plot inputs are not verified")
    tectonic = find_tectonic() if any(f.kind == "diagram" for f in figs) else None
    if any(f.kind == "plot" for f in figs):
        print("environment: " + environment())
    if tectonic:
        print("diagrams: " + tectonic_version(tectonic) + (", downloads forbidden (--only-cached)" if a.only_cached else ""))
    results: Dict[str, Result] = {}
    for f in figs:
        r = run_plot(f, out, not a.no_verify, sums) if f.kind == "plot" else run_diagram(f, out, tectonic, a.only_cached)
        results[f.id] = r
        print("%-5s %-15s %-7s %s" % (r.status, f.id, f.label if f.label != "-" else "supp.", r.detail), flush=True)
    count = {s: sum(1 for r in results.values() if r.status == s) for s in ("PASS", "WARN", "FAIL", "SKIP")}
    print("make_figures: %d PASS, %d WARN, %d FAIL, %d SKIP -> %s" % (count["PASS"], count["WARN"], count["FAIL"], count["SKIP"], rel(out)))
    bad = count["FAIL"] + (count["WARN"] + count["SKIP"] if a.strict else 0)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
