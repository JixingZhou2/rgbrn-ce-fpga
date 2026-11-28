#!/usr/bin/env python3
"""Maintainer step: stage the small records of the timing-closure attempts into recorded/ (scrubbed text only).

usage (repository root):
  python -B 6_experiments/timing_closure/collect_records.py --source <campaign or work/timing_closure directory> [--force]

For every attempt directory <source>/att*/ it records
  wrapper.txt                  start line, arguments, exit code (non-ASCII locale characters removed)
  flow_log.txt                 flow.log (the .log file type is not tracked)
  result.json, mixed_rebuild_r2.json   when present
  timing_<stage>.txt           from ts_<stage>.rpt / timing_summary_impl.rpt: only the report date, design state, the
                               "Design Timing Summary", "Clock Summary" and "Intra Clock Table" sections
  messages.txt                 the ERROR lines of vivado.log
  incremental_messages.txt     Vivado's answer to an incremental request: the lines of vivado.log that report its
                               rejection (message ids 12-12053, 12-23581, 4-1062; one copy of each), or, when there is
                               no such line, the line that starts the incremental flow (12-9151)
plus <source>/gate.log (as gate_log.txt) when present, rewrites recorded/STATUS.json and RECORDED.sha256, and runs
tools/scrub_paths.py (--write, then --check) over recorded/.  No checkpoint, report file or bitstream is copied.
An existing recorded/ is replaced only with --force (the old one is moved to work/backups/).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
REC = HERE / "recorded"
INCREMENTAL_REJECTED = ("[Vivado 12-12053]", "[Vivado 12-23581]", "[Vivado_Tcl 4-1062]")   # cell matching, default flow, disabled
INCREMENTAL_STARTED = ("[Vivado 12-9151]",)                                                # incremental flow is being run


def text_of(path):
    return Path(path).read_bytes().decode("utf-8-sig", errors="replace").replace("\r\n", "\n")


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((text.rstrip("\n") + "\n").encode("utf-8"))


def ascii_only(text):
    return "".join(c for c in text if ord(c) < 128)


def timing_excerpt(path):
    lines = text_of(path).split("\n")
    keep = [ln for ln in lines[:20] if re.match(r"\|\s*(Tool Version|Date|Design State|Device|Speed File)", ln)]
    out = ["excerpt of %s" % Path(path).name] + keep + [""]
    wanted = ("Design Timing Summary", "Clock Summary", "Intra Clock Table")
    ends = ("Inter Clock Table", "Other Path Groups Table", "User Ignored Path Table", "Unconstrained Path Table", "Timing Details", "Clock Summary",
            "Intra Clock Table", "Design Timing Summary")
    for name in wanted:
        for i, ln in enumerate(lines):
            if ln.startswith("| " + name):
                out.append("== " + name)
                for sub in lines[i + 3:]:
                    if any(sub.startswith("| " + e) for e in ends):
                        break
                    if sub.startswith("---------------------------------------------------------------------"):
                        continue
                    if sub.strip():
                        out.append(sub.rstrip())
                out.append("")
                break
    return "\n".join(out)


def attempt_state(d):
    wrapper = ascii_only(text_of(d / "wrapper.txt")) if (d / "wrapper.txt").is_file() else ""
    flow = text_of(d / "flow.log") if (d / "flow.log").is_file() else ""
    ended = re.search(r"^exit=(-?\d+)", wrapper, re.M)
    timing = [dict(stage=m.group(1), wns_ns=float(m.group(2)), tns_ns=float(m.group(3)), whs_ns=float(m.group(5)),
                   ths_ns=float(m.group(6)), constraints_met=bool(int(m.group(8))))
              for m in re.finditer(r"TIMING (\S+): WNS=(\S+) TNS=(\S+) fail=(\d+) WHS=(\S+) THS=(\S+) WPWS=(\S+) met=(\d)", flow)]
    result = json.loads((d / "result.json").read_text(encoding="utf-8")) if (d / "result.json").is_file() else None
    if result is not None:
        state = "finished, timing closed" if result["closed"] else "finished, timing not closed"
    elif ended:
        state = "ended without result.json"
    else:
        state = "no exit line and no result.json when recorded (running or interrupted)"
    last = flow.strip().split("\n")[-1] if flow.strip() else ""
    return dict(attempt=d.name, state=state, wrapper_exit_code=int(ended.group(1)) if ended else None,
                timing_lines=timing, last_flow_log_line=last,
                result=None if result is None else {k: result[k] for k in ("closed", "wns_ns", "tns_ns", "whs_ns", "ths_ns", "wpws_ns")})


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", type=Path, required=True)
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args(argv)
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(REPO / "tools"))
    import scrub_paths  # noqa: E402  (checked before anything is moved or written)
    if not scrub_paths.load_private_rules().loaded:
        raise SystemExit("private scrub rules not loaded: set %s (tools/README.md); nothing was changed" % scrub_paths.RULES_ENV)
    attempts = sorted(d for d in a.source.glob("att*") if d.is_dir())
    if not attempts:
        raise SystemExit("no att* directory below %s" % a.source)
    if REC.exists():
        if not a.force:
            raise SystemExit("recorded/ exists; use --force (the old folder is moved to work/backups/)")
        backup = REPO / "work" / "backups" / ("timing_closure_recorded_" + time.strftime("%Y%m%d_%H%M%S"))
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(REC), str(backup))
    states = []
    for d in attempts:
        out = REC / d.name
        if (d / "wrapper.txt").is_file():
            write(out / "wrapper.txt", ascii_only(text_of(d / "wrapper.txt")))
        if (d / "flow.log").is_file():
            write(out / "flow_log.txt", text_of(d / "flow.log"))
        for name in ("result.json", "mixed_rebuild_r2.json"):
            if (d / name).is_file():
                write(out / name, text_of(d / name))
        for rpt in sorted(list(d.glob("ts_*.rpt")) + list(d.glob("timing_summary_impl.rpt"))):
            write(out / ("timing_%s.txt" % rpt.stem.replace("ts_", "")), timing_excerpt(rpt))
        if (d / "vivado.log").is_file():
            log = text_of(d / "vivado.log").split("\n")
            errors = [ln for ln in log if ln.startswith("ERROR:")]
            if errors:
                write(out / "messages.txt", "\n".join(errors))
            for ids in (INCREMENTAL_REJECTED, INCREMENTAL_STARTED):
                found = dict.fromkeys(ln.rstrip() for ln in log if ln.startswith(("INFO:", "WARNING:"))
                                      and any(i in ln for i in ids))      # first occurrence of each line
                if found:
                    write(out / "incremental_messages.txt", "\n".join(found))
                    break
        states.append(attempt_state(d))
    if (a.source / "gate.log").is_file():
        write(REC / "gate_log.txt", text_of(a.source / "gate.log"))
    scrub = [sys.executable, "-B", str(REPO / "tools" / "scrub_paths.py")]
    files = [str(p) for p in sorted(REC.rglob("*")) if p.is_file()]
    scrub_write = scrub + ["--require-private-rules", "--write", "--quiet"]     # maintainer step: needs $RGBRN_PRIVATE_RULES
    subprocess.run(scrub_write + files, check=True)
    status = dict(schema="rgbrn.timing_closure.status/1", recorded_utc=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                  attempts=states,
                  timing_closed=any(s["result"] and s["result"]["closed"] for s in states),
                  all_attempts_ended=all(s["wrapper_exit_code"] is not None or s["result"] is not None for s in states))
    write(REC / "STATUS.json", json.dumps(status, indent=1))
    subprocess.run(scrub_write + [str(REC / "STATUS.json")], check=True)
    subprocess.run(scrub + ["--check", "--quiet", str(REC)], check=True)
    lines = []
    for p in sorted((p for p in REC.rglob("*") if p.is_file()), key=lambda p: p.relative_to(HERE).as_posix()):
        lines.append("%s  %s" % (hashlib.sha256(p.read_bytes()).hexdigest(), p.relative_to(HERE).as_posix()))
    write(HERE / "RECORDED.sha256", "\n".join(lines))
    print("recorded %d files; timing closed: %s; all attempts ended: %s" % (len(lines), status["timing_closed"], status["all_attempts_ended"]))


if __name__ == "__main__":
    main()
