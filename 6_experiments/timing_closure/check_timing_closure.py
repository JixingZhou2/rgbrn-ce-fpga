#!/usr/bin/env python3
"""Check of the recorded timing-closure attempts (standard library only, under 1 s).

Verifies RECORDED.sha256, that every TIMING line of a recorded flow log agrees with the status record and with the
recorded timing excerpt of the same stage, that "timing closed" is claimed only for an attempt whose result.json meets
every slack condition, that an attempt whose flow log requested the incremental flow has the hash-listed Vivado messages
about that request (incremental_messages.txt), and prints the state of each attempt.

    python -B 6_experiments/timing_closure/check_timing_closure.py
Exit status 0 = records consistent (it does not mean that timing is closed), 1 = inconsistent.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REC = HERE / "recorded"


def main():
    fails = []

    def check(ok, msg):
        if not ok:
            fails.append(msg)

    listed = set()
    for ln in (HERE / "RECORDED.sha256").read_text(encoding="utf-8").splitlines():
        if ln.strip():
            digest, name = ln.split(None, 1)
            listed.add(name.strip())
            f = HERE / name.strip()
            check(f.is_file() and hashlib.sha256(f.read_bytes()).hexdigest() == digest, "recorded file missing or changed: " + name.strip())
    print("RECORDED.sha256: %d files" % len(listed))
    status = json.loads((REC / "STATUS.json").read_text(encoding="utf-8"))
    print("recorded %s UTC" % status["recorded_utc"])
    closed_any = False
    for s in status["attempts"]:
        d = REC / s["attempt"]
        print("attempt %-18s %s" % (s["attempt"], s["state"]))
        flow = (d / "flow_log.txt").read_text(encoding="utf-8") if (d / "flow_log.txt").is_file() else ""
        found = re.findall(r"TIMING (\S+): WNS=(\S+) TNS=(\S+) fail=\d+ WHS=(\S+)", flow)
        check(len(found) == len(s["timing_lines"]), s["attempt"] + ": number of TIMING lines")
        for (stage, wns, tns, whs), t in zip(found, s["timing_lines"]):
            check(stage == t["stage"] and float(wns) == t["wns_ns"] and float(whs) == t["whs_ns"], s["attempt"] + ": TIMING line " + stage)
            print("    after %-8s WNS %+.3f ns  TNS %.3f ns  WHS %+.3f ns  constraints met: %s"
                  % (stage, float(wns), float(tns), float(whs), t["constraints_met"]))
            ex = d / ("timing_%s.txt" % stage)
            if ex.is_file():
                lines = ex.read_text(encoding="utf-8").split("\n")
                i = next((k for k, x in enumerate(lines) if "WNS(ns)" in x), None)
                if i is None:
                    check(False, ex.name + ": no summary table")
                else:
                    vals = lines[i + 2].split()
                    check(float(vals[0]) == float(wns) and float(vals[4]) == float(whs), ex.name + " differs from the flow log")
        if (d / "messages.txt").is_file():
            for ln in (d / "messages.txt").read_text(encoding="utf-8").splitlines():
                print("    " + ln)
        if "read_checkpoint -incremental" in flow:
            name = "recorded/%s/incremental_messages.txt" % s["attempt"]
            if (HERE / name).is_file() and name in listed:
                text = (HERE / name).read_text(encoding="utf-8")
                for ln in text.splitlines():
                    print("    " + ln)
                if "Flow is switching to default flow" in text:
                    print("    incremental flow requested and rejected by Vivado: place_design ran in the default flow")
            else:
                check(False, s["attempt"] + ": incremental flow requested, but %s is missing or not in RECORDED.sha256" % name)
        r = s["result"]
        if r is not None:
            j = json.loads((d / "result.json").read_text(encoding="utf-8"))
            ok = j["wns_ns"] >= 0 and j["tns_ns"] == 0 and j["whs_ns"] >= 0 and j["ths_ns"] == 0 and j["wpws_ns"] >= 0 and j["tpws_ns"] == 0
            check(bool(j["closed"]) == bool(ok) == bool(r["closed"]), s["attempt"] + ": closed flag differs from the slacks")
            closed_any |= bool(ok)
            print("    result: WNS %+.3f ns, WHS %+.3f ns, closed: %s" % (j["wns_ns"], j["whs_ns"], j["closed"]))
    check(closed_any == status["timing_closed"], "timing_closed flag of STATUS.json")
    print("timing closed by a recorded attempt: %s%s" % (status["timing_closed"],
          "" if status["all_attempts_ended"] else "  (at least one attempt had not ended when recorded: PENDING)"))
    if fails:
        print("FAIL")
        for f in fails:
            print("  -", f)
        return 1
    print("PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
