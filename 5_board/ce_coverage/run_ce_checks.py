#!/usr/bin/env python3
"""run_ce_checks.py -- run the CE bit-exact comparator for every board record export that appears
and refresh summary.json.  This is the automation hook for new board cases (e.g. m7_snr25_b000
exported by the harness into board_records/).

Discovery:
  * board record files (names containing 'records' and '.txt') are searched recursively below
    5_board/ce_coverage/board_records/ (the recorded exports) and <repo>/work/ce_runs/ (new runs);
  * the case name is parsed from the file name (m<MCS>_snr<SNR>_b<BATCH>, e.g. m7_snr25_b000);
  * the newest file per case is used (unless --records CASE=PATH is given).
For each case the RTL reference must exist under
5_board/ce_coverage/rtl_reference/<case>/new_lts.txt; otherwise the case is reported
as SKIPPED_NO_RTL_REFERENCE and no per-case JSON is written.

Outputs, in --out-dir (default <repo>/work/ce_checks, so the recorded ce_h/*.json and
summary.json of this directory are never overwritten):
  <case>_ce_h.json          (compare_ce_h.py result, one per case)
  summary.json              (make_summary.py aggregates every m7_*_ce_h.json, so a new case is
                             picked up automatically)
Exit code 0 only when at least one case ran and every compared case is PASS.

Usage:
  python run_ce_checks.py [--records CASE=PATH]... [--list-only] [--skip-summary] [--out-dir DIR]
"""
import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
CAMPAIGN_CASES = HERE / "rtl_reference"
COMPARE = HERE / "compare_ce_h.py"
MAKE_SUMMARY = HERE / "make_summary.py"
CASE_RE = re.compile(r"(m\d+_snr[0-9]+_b[0-9]{3})")
PYTHON = sys.executable


def sha256(path):
    with open(path, "rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def discover(extra_records):
    found = {}
    roots = [HERE / "board_records", REPO / "work" / "ce_runs"]
    for root in roots:
        if not root.is_dir():
            continue
        for path in root.rglob("*"):
            if not path.is_file() or path.suffix.lower() != ".txt":
                continue
            if "records" not in path.name.lower():
                continue
            match = CASE_RE.search(path.name)
            if not match:
                continue
            case = match.group(1)
            mtime = path.stat().st_mtime
            cur = found.get(case)
            if cur is None or mtime > cur[0]:
                found[case] = (mtime, path)
    discovered = {case: path for case, (_mtime, path) in found.items()}
    explicit = {}
    for item in extra_records or []:
        case, sep, path = item.partition("=")
        if not sep:
            raise SystemExit("--records expects CASE=PATH, got " + item)
        explicit[case] = Path(path)
    discovered.update(explicit)
    return dict(sorted(discovered.items()))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--records", action="append", default=[], help="CASE=PATH explicit board file")
    ap.add_argument("--list-only", action="store_true")
    ap.add_argument("--skip-summary", action="store_true")
    ap.add_argument("--out-dir", default=str(REPO / "work" / "ce_checks"))
    args = ap.parse_args(argv)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    boards = discover(args.records)
    if not boards:
        print("NO_BOARD_RECORDS_FOUND: searched %s/board_records and work/ce_runs" % HERE)
        return 2
    print("discovered %d board record file(s):" % len(boards))
    for case, path in boards.items():
        ref = CAMPAIGN_CASES / case / "new_lts.txt"
        print("  %-16s %s  (sha256 %s)  rtl_ref=%s" % (
            case, path, sha256(path)[:16], "yes" if ref.is_file() else "MISSING"))
    if args.list_only:
        return 0
    ran = []
    failures = []
    for case, path in boards.items():
        ref = CAMPAIGN_CASES / case / "new_lts.txt"
        out_json = out_dir / (case + "_ce_h.json")
        if not ref.is_file():
            print("%-16s SKIPPED_NO_RTL_REFERENCE (%s)" % (case, ref))
            continue
        cmd = [PYTHON, "-B", str(COMPARE), "--case", case, "--board", str(path),
               "--json", str(out_json)]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        doc = json.loads(out_json.read_text(encoding="utf-8")) if out_json.is_file() else {}
        status = doc.get("status", "ERROR")
        print("%-16s %s  words=%s payload_mismatches=%s sample_mismatches=%s board_sha=%s" % (
            case, status, doc.get("board_csi_words"), doc.get("payload_mismatches"),
            doc.get("sample_index_mismatches"), (doc.get("board_stream_sha256") or "")[:16]))
        if proc.returncode != 0 or status != "PASS":
            failures.append({"case": case, "status": status, "stderr": proc.stderr[-800:]})
        ran.append(case)
    if not ran:
        print("NO_CASE_COMPARED: no board record file had an RTL reference")
        return 2
    if not args.skip_summary:
        proc = subprocess.run([PYTHON, "-B", str(MAKE_SUMMARY), "--ce-h-dir", str(out_dir),
                               "--out", str(out_dir / "summary.json")], capture_output=True, text=True)
        print(proc.stdout.strip())
        if proc.returncode != 0:
            print(proc.stderr[-1200:], file=sys.stderr)
            return 1
    print(json.dumps({"cases_compared": ran, "failures": failures,
                      "status": "PASS" if not failures else "FAIL"}, indent=1))
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
