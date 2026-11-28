#!/usr/bin/env python3
"""selftest_tables.py - offline test of the pending-cell logic and of the machine checks of make_tables.py.

    python -B 7_paper_results/tools/selftest_tables.py

A table cell whose input row is missing prints a red \\pending{...} marker instead of a number, and an input that contradicts an
independent copy stops the run (machine check). This test proves both on scratch copies of the inputs of Table II (data/ablation_*.csv,
data/ablation_af/) and Table IV (6_experiments/dse/results/results.csv); the tracked files are never modified.
Exit code 0 when every scenario behaves as stated. Standard library only; reads the repository, writes only a temporary directory.
"""
from __future__ import annotations

import csv
import io
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent                                   # 7_paper_results
sys.path.insert(0, str(ROOT))
import make_tables as mt  # noqa: E402


def read_rows(p):
    with open(p, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
        return rows, list(rows[0].keys())


def write_rows(p, rows, header):
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=header, lineterminator="\n")
    w.writeheader()
    for r in rows:
        w.writerow(r)
    Path(p).write_bytes(buf.getvalue().encode("utf-8"))


def fresh():
    """Reset the module state that accumulates between runs."""
    for d in (mt.PENDING, mt.SOURCES, mt.VERIFY_OK, mt.NOTES, mt.TEXT):
        d.clear()
    del mt.VERIFY_FAIL[:]
    del mt.DIFFS[:]
    del mt.DIFF_MISMATCH[:]


def main() -> int:
    abl_files = ("ablation_summary.csv", "ablation_variant_aggregate.csv", "ablation_phase_stress.csv")
    base = {n: read_rows(mt.ABL_DIR / n) for n in abl_files}
    af_name = "af_zero_shot_summary.csv"
    af = read_rows(mt.AF_DIR / af_name)
    dse = read_rows(mt.DSE_RESULTS)
    tmp = Path(tempfile.mkdtemp(prefix="selftest_tables_"))
    mt.EXTRA_ROOTS.append(tmp)
    real = (mt.ABL_DIR, mt.AF_DIR, mt.DSE_RESULTS)
    results = []

    def scenario(name, edit=None, expect=None, checks_must_fail=False):
        """Regenerate Tables II and IV from scratch copies (edit: {file name: function(rows) -> rows}) and evaluate
        expect(table II text, table IV text, pending II, pending IV) -> (ok, detail)."""
        fresh()
        d = tmp / name
        (d / "af").mkdir(parents=True)
        edit = edit or {}
        for n in abl_files:
            rows, header = base[n]
            write_rows(d / n, edit.get(n, lambda r: r)(rows), header)
        write_rows(d / "af" / af_name, edit.get(af_name, lambda r: r)(af[0]), af[1])
        for other in ("af_zero_shot_per_profile.csv", "check.json"):
            shutil.copyfile(real[1] / other, d / "af" / other)
        write_rows(d / "dse_results.csv", edit.get("results.csv", lambda r: r)(dse[0]), dse[1])
        mt.ABL_DIR, mt.AF_DIR, mt.DSE_RESULTS = d, d / "af", d / "dse_results.csv"
        try:
            mt.build_abl()
            mt.build_dse()
            ok, detail = expect(mt.TEXT["tab_abl.tex"], mt.TEXT["tab_dse.tex"], len(mt.PENDING["tab_abl"]), len(mt.PENDING["tab_dse"]))
            if checks_must_fail:
                ok = ok and bool(mt.VERIFY_FAIL)
                detail += "; machine check %s" % ("reported: " + mt.VERIFY_FAIL[0] if mt.VERIFY_FAIL else "MISSING")
            elif mt.VERIFY_FAIL:
                ok, detail = False, detail + "; unexpected machine check failure: " + mt.VERIFY_FAIL[0]
        except Exception as exc:
            ok, detail = False, "%s: %s" % (type(exc).__name__, exc)
        finally:
            mt.ABL_DIR, mt.AF_DIR, mt.DSE_RESULTS = real
        results.append((name, ok, detail))

    scenario("shipped_state", expect=lambda a, b, pa, pb: (pa == 0 and pb == 0 and "\\pending" not in a + b,
                                                           "%d / %d pending cells" % (pa, pb)))
    scenario("af_score_missing", edit={af_name: lambda rows: [r for r in rows if r["run"] != "bin_pc_s3"]},
             expect=lambda a, b, pa, pb: ("\\pending{A--F s3}" in a and pa == 1, "\\pending{A--F s3} printed, %d pending" % pa))
    scenario("stress_rows_missing", edit={"ablation_phase_stress.csv": lambda rows: [r for r in rows if r["run"] != "bin_pc_s2"]},
             expect=lambda a, b, pa, pb: ("\\pending{stress s2}" in a and pa == 1, "\\pending{stress s2} printed, %d pending" % pa))
    scenario("variant_missing", edit={"ablation_summary.csv": lambda rows: [r for r in rows if r["variant"] != "binary_l2gate"]},
             expect=lambda a, b, pa, pb: ("\\pending{L2 proxy run}" in a and pa >= 1, "pending row printed"), checks_must_fail=True)
    scenario("value_altered", edit={"ablation_summary.csv": lambda rows: [dict(r, macro_nmse_db=str(float(r["macro_nmse_db"]) - 0.1))
                                                                         if r["run"] == "bin_pc_s1" else r for r in rows]},
             expect=lambda a, b, pa, pb: (True, "altered macro of one run"), checks_must_fail=True)
    scenario("dse_row_not_completed",
             edit={"results.csv": lambda rows: [dict(r, status="NOT_AVAILABLE", clb_lut="", clb_ff="", dsp48e2="", ramb18="")
                                                if r["tag"] == "pe64x64_b32" else r for r in rows]},
             expect=lambda a, b, pa, pb: ("\\pending{synthesis row}" in b and pb >= 1, "\\pending{synthesis row} printed"))
    shutil.rmtree(tmp, ignore_errors=True)
    mt.EXTRA_ROOTS.remove(tmp)
    fresh()
    bad = 0
    for name, ok, detail in results:
        print("%-5s %-24s %s" % ("PASS" if ok else "FAIL", name, detail))
        bad += 0 if ok else 1
    print("selftest_tables: %d scenarios, %d failed" % (len(results), bad))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
