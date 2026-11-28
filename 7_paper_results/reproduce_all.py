#!/usr/bin/env python3
"""reproduce_all.py - one command for the result chain of the paper: data -> numbers -> tables -> figures.

    python -B 7_paper_results/reproduce_all.py                 # verify data, recompute numbers, check tables, draw Figs. 4, 6, 7, 8
    python -B 7_paper_results/reproduce_all.py --diagrams      # also compile the TikZ diagrams, Figs. 1, 2, 3, 5 (Tectonic)
    python -B 7_paper_results/reproduce_all.py --isolated      # same, but every file read outside the repository is refused
    python -B 7_paper_results/reproduce_all.py --strict        # a SKIP (missing package or TeX engine) or a WARN fails the run
    python -B 7_paper_results/reproduce_all.py --out DIR       # figures and regenerated tables to DIR (default: figures to
                                                               # 7_paper_results/figures_out, tables compared only)
    python -B 7_paper_results/reproduce_all.py --write-tables  # rewrite 7_paper_results/tables/ (after a data refresh)

Steps (all of them run; the exit code is 1 when any of them fails):
  numbers   tools/check_numbers.py --sums   data bundle intact; every number of paper_numbers.json recomputed
  selftest  tools/selftest_tables.py        pending-cell logic and machine checks of the table generator
  tables    make_tables.py --check          Tables I-V (and tab_per) byte-identical to tables/expected/
  figures   make_figures.py                 Figs. 5, 6, 7, 8 (and 1, 2, 3, 4 with --diagrams), page size equal to the paper's
Nothing here starts Vivado, MATLAB, training or the board.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--isolated", action="store_true", help="refuse every file read outside the repository (tools/run_isolated.py)")
    ap.add_argument("--write-tables", action="store_true", help="rewrite tables/ instead of only comparing with tables/expected/")
    ap.add_argument("--out", type=Path, help="output directory for figures (and for the regenerated tables, in <DIR>/tables)")
    ap.add_argument("--diagrams", action="store_true", help="also compile the TikZ diagrams (needs Tectonic: $TECTONIC or on PATH)")
    ap.add_argument("--only-cached", action="store_true", help="diagrams: Tectonic must not download anything")
    ap.add_argument("--strict", action="store_true", help="a skipped number, a SKIP or a WARN of a figure fails the run")
    a = ap.parse_args()
    out = a.out.resolve() if a.out else None
    wrap = [sys.executable, "-B"]
    if a.isolated:
        wrap += [str(HERE / "tools" / "run_isolated.py")]
        # allowed besides the repository: the output directory chosen by the caller and the folder of the TeX engine
        for extra in (str(out) if out else None, _tectonic_dir() if a.diagrams else None):
            if extra:
                wrap += ["--allow", extra]
    tables = [str(HERE / "make_tables.py"), "-q"]
    if out:
        tables += ["--out", str(out / "tables")]
    elif not a.write_tables:
        tables += ["--check"]
    figures = [str(HERE / "make_figures.py")]
    if out:
        figures += ["--out", str(out)]
    for flag, on in (("--diagrams", a.diagrams), ("--only-cached", a.only_cached), ("--strict", a.strict)):
        if on:
            figures.append(flag)
    steps = [("numbers", [str(HERE / "tools" / "check_numbers.py"), "--sums"] + (["--strict"] if a.strict else [])),
             ("selftest", [str(HERE / "tools" / "selftest_tables.py")]),
             ("tables", tables),
             ("figures", figures)]
    results = []
    for name, cmd in steps:
        print("=== %s" % name, flush=True)
        t0 = time.time()
        rc = subprocess.run(wrap + cmd).returncode
        results.append((name, rc, time.time() - t0))
    print("=== summary")
    for name, rc, sec in results:
        print("%-4s %-9s exit %d  %.1f s" % ("PASS" if rc == 0 else "FAIL", name, rc, sec))
    bad = [n for n, rc, _ in results if rc]
    print("reproduce_all: %s%s" % ("all steps passed" if not bad else "FAILED: " + ", ".join(bad),
                                   " (isolated: reads outside the repository refused)" if a.isolated else ""))
    return 1 if bad else 0


def _tectonic_dir():
    """Folder of the Tectonic executable (allowed to be read in the isolated run)."""
    sys.path.insert(0, str(HERE))
    import make_figures
    t = make_figures.find_tectonic()
    return str(Path(t).resolve().parent) if t else None


if __name__ == "__main__":
    sys.exit(main())
