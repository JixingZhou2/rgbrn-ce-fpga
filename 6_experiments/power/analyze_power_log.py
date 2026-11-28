#!/usr/bin/env python3
"""Recompute the measured board power from the recorded INA226 log (no hardware needed).

Inputs (tracked): sc_run2/power_log.bin (the dumped DDR ring buffer of the System Controller app)
                  sc_power_measurement.json (the header counts read between the campaign steps)
The phase windows are the sample-index ranges between those header reads; per phase the mean power
of every monitored rail is V_bus * |V_shunt / R_shunt| and the PL / PS figures are the sums of the
rail means (power_lib.py documents the log format and the shunt values).

    python 6_experiments/power/analyze_power_log.py                 # print + compare with the recorded numbers
    python 6_experiments/power/analyze_power_log.py --out phases.json

Exit code 0 when every recomputed headline number equals the recorded one (relative tolerance 1e-9).
"""
import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import power_lib as pl  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--log", type=Path, default=HERE / "sc_run2" / "power_log.bin")
    ap.add_argument("--measurement", type=Path, default=HERE / "sc_power_measurement.json")
    ap.add_argument("--out", type=Path, default=None, help="write the recomputed phase statistics as JSON")
    args = ap.parse_args(argv)

    rec = json.loads(args.measurement.read_text(encoding="utf-8"))
    log = pl.parse_log(args.log)
    phases = pl.phase_stats(log, rec["steps"])
    summary = pl.summary_from_phases(phases)

    print("log: %d samples, errors=%d, status=%d" % (log["count"], log["errors"], log["status"]))
    for name, st in phases.items():
        if st:
            print("%-24s n=%5d  PL=%s W  PS=%s W" % (
                name, st["samples"],
                "%.4f" % st["pl_power_w"] if st["pl_power_w"] is not None else "-",
                "%.4f" % st["ps_power_w"] if st["ps_power_w"] is not None else "-"))
    recorded = rec.get("summary", {})
    ok = True
    print("\nheadline numbers (recomputed vs recorded in sc_power_measurement.json)")
    for key, value in summary.items():
        ref = recorded.get(key)
        same = ref is not None and abs(value - ref) <= 1e-9 * max(1.0, abs(ref))
        ok &= same
        print("  %-32s %.6f  %s" % (key, value, "== recorded" if same else "DIFFERS (recorded %r)" % ref))
    ok &= log["errors"] == 0 and log["count"] == rec.get("app_log", {}).get("count")
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps({"phases": phases, "summary": summary}, indent=1), encoding="utf-8")
    print("\nRESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
