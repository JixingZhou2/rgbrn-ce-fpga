#!/usr/bin/env python3
"""H7 (parse): power-logger dump + phase marks -> per-rail and PL/PS-sum statistics per phase, duty cycle, report JSON.

parse_log() and the per-rail statistics are copied from verification/sc_power_20261124/run_sc_power_campaign2.py
(same rails, shunts and formula P = Vbus x |Vshunt| / Rshunt); added: per-sample PL and PS sums (mean, SD), duty cycle
= streamed samples x 50 ns / run window, mark checks.

usage: power_log.py --log power_log.bin --marks power_marks.csv [--run-dir <per run dir>] --out report.json
       power_log.py --log power_log.bin --phases phases.json --out report.json     (explicit sample-index ranges)
"""
from __future__ import annotations

import argparse
import csv
import json
import struct
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import pscommon as P  # noqa: E402

# run_sc_power_campaign2.py lines 20-22: name, group, I2C address, shunt resistance in milliohm
RAILS = [("VCCINT", "PL", 0x40, 2.0), ("VCCBRAM", "PL", 0x41, 5.0), ("VCCAUX", "PL", 0x42, 5.0),
         ("VCC1V2", "PL", 0x43, 5.0), ("VCC3V3", "PL", 0x44, 5.0),
         ("VCCPSINTFP", "PS", 0x40, 5.0), ("VCCPSINTLP", "PS", 0x41, 5.0), ("VCCPSAUX", "PS", 0x42, 5.0)]
NR = len(RAILS)
MAGIC = 0x504F5752
# phase definitions of the PS run (tags written by ps_campaign.tcl / ps_power.tcl)
PHASE_TAGS = [("pre_program_state", None, "before_program"),
              ("bitstream_programming", "before_program", "after_program_released"),
              ("programmed_idle", "after_program_released", "idle_end"),
              ("load_campaign", "run_start", "run_end"),
              ("post_campaign_idle", "run_end", "post_idle_end")]
PHASE_REMARKS = {"bitstream_programming": "from the mark before_program to after_program_released: includes the PS-PL "
                                          "isolation restore, JTAG programming, the LED gate (boundary scan, which "
                                          "holds the PL reset for 2 s, or the operator wait) and the release check"}


def parse_log(path, expect=None):
    raw = Path(path).read_bytes()
    if len(raw) < 32 or (len(raw) - 32) % 36:
        raise SystemExit("invalid logger byte length %d" % len(raw))
    magic, version, cnt, errors, nrails, status = struct.unpack_from("<IIIIII", raw, 0)
    if magic != MAGIC or nrails != NR:
        raise SystemExit("bad log header magic=%#x nrails=%d" % (magic, nrails))
    cnt = min(cnt, (len(raw) - 32) // 36)
    samples = []
    for i in range(cnt):
        off = 32 + i * 36
        idx, = struct.unpack_from("<I", raw, off)
        bus = struct.unpack_from("<8H", raw, off + 4)
        sh = struct.unpack_from("<8H", raw, off + 20)
        samples.append((idx, bus, sh))
    if any(sample[0] != i for i, sample in enumerate(samples)):
        raise SystemExit("logger sample indices are not contiguous from zero")
    return {"count": cnt, "expect": expect if expect is not None else cnt, "errors": errors, "status": status,
            "version": version, "samples": samples, "bytes": len(raw)}


def signed16(v):
    return v - 0x10000 if v & 0x8000 else v


def rail_power(bus, sh, k):
    mpo = RAILS[k][3]
    v = bus[k] * 1.25e-3
    i = signed16(sh[k]) * 2.5e-6 / (mpo * 1e-3)
    return v, v * abs(i)


def mean_sd(x):
    n = len(x)
    m = sum(x) / n
    var = sum((v - m) ** 2 for v in x) / max(1, n - 1)
    return m, var ** 0.5


def stats(samples, lo, hi):
    sel = [s for s in samples if lo <= s[0] < hi]
    if not sel:
        return None
    res = {"samples": len(sel), "idx_lo": sel[0][0], "idx_hi": sel[-1][0], "rails": {}}
    pl, ps = [], []
    for k, (name, cat, addr, mpo) in enumerate(RAILS):
        pw, bv = [], []
        for _, b, sh in sel:
            if b[k] == 0xFFFF or sh[k] == 0xFFFF:
                continue
            v, p = rail_power(b, sh, k)
            bv.append(v)
            pw.append(p)
        if pw:
            mean, sd = mean_sd(pw)
            res["rails"][name] = {"category": cat, "mean_w": mean, "std_w": sd,
                                  "min_w": min(pw), "max_w": max(pw), "mean_v": sum(bv) / len(bv)}
            (pl if cat == "PL" else ps).append(mean)
    res["pl_power_w"] = sum(pl) if pl else None
    res["ps_power_w"] = sum(ps) if ps else None
    for cat, key in (("PL", "pl_sum"), ("PS", "ps_sum")):
        sums = []
        for _, b, sh in sel:
            idxs = [k for k, r in enumerate(RAILS) if r[1] == cat]
            if any(b[k] == 0xFFFF or sh[k] == 0xFFFF for k in idxs):
                continue
            sums.append(sum(rail_power(b, sh, k)[1] for k in idxs))
        if sums:
            m, sd = mean_sd(sums)
            res[key] = {"n": len(sums), "mean_w": m, "std_w": sd, "min_w": min(sums), "max_w": max(sums)}
    return res


def read_marks(path):
    rows = list(csv.DictReader(open(path, encoding="utf-8-sig")))
    first = {}
    for r in rows:
        tag = r["tag"]
        if tag in first and not (tag.startswith("batch_") or tag.endswith("_sample")):
            raise SystemExit("repeated phase mark '%s': use a single uninterrupted capture" % tag)
        first.setdefault(tag, r)
    return rows, first


def run_window(run_dir, first):
    if "run_start" not in first or "run_end" not in first:
        return None
    seconds = (int(first["run_end"]["host_ms"]) - int(first["run_start"]["host_ms"])) / 1000.0
    out = {"run_window_s": seconds, "definition": "host time from the mark run_start to the mark run_end"}
    if run_dir:
        run = Path(run_dir)
        rows = list(csv.DictReader(open(run / "board_per_batches.csv", encoding="utf-8-sig")))
        n = sum(int(r["samples"]) for r in rows)
        status_path = run / "status.json"
        s = P.read_json(status_path) if status_path.is_file() else {}
        out.update({"streamed_samples": n, "streaming_s": n * 50e-9, "batches": len(rows),
                    "campaign_status": s.get("status"),
                    "duty_streaming_percent": 100.0 * n * 50e-9 / seconds if seconds > 0 else None})
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--log", required=True)
    ap.add_argument("--marks", default=None)
    ap.add_argument("--phases", default=None, help="JSON {phase: [lo, hi]} instead of marks")
    ap.add_argument("--run-dir", default=None)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    if a.marks:                       # a PS run: never an earlier PS-free log
        P.assert_ps_input(a.log, "power log")
        P.assert_ps_input(a.marks, "power marks")
    log = parse_log(a.log)
    report = {"schema": "tcas1_psboard.sc_power/1", "generated": time.strftime("%Y-%m-%dT%H:%M:%S"),
              "method": ("PS System Controller bare-metal app (unchanged app_ocm image) in OCM, MMU off, on Cortex-A53 #0 "
                         "of the g3 PS design; PS I2C0 + U60 TCA9544 -> INA226 (config 0x4527); DDR log at 0x01000000 "
                         "read over JTAG (PSU target)"),
              "steps": {}, "phases": {}}
    notes = []
    if a.marks:
        rows, first = read_marks(a.marks)
        report["steps"] = {t: {"count": int(r["count"]), "errors": int(r["errors"]), "status": int(r["status"]),
                               "host_ms": int(r["host_ms"])} for t, r in first.items() if not t.endswith("_sample")}
        if any(int(r["errors"]) != 0 for r in rows):
            notes.append("logger I2C errors > 0 in at least one mark")
        if any(int(r["magic"]) != MAGIC for r in rows):
            notes.append("bad magic in at least one mark")
        if any(int(r["status"]) != 2 or int(r["version"]) != 1 or int(r["nrails"]) != NR for r in rows):
            notes.append("logger was not configured with the expected version and rail count throughout measurement")
        counts = [int(r["count"]) for r in rows]
        if any(b < a_ for a_, b in zip(counts, counts[1:])):
            notes.append("sample count decreased between marks")
        last_count, last_advance_ms = None, 0
        stalled = None
        for mark, count in zip(rows, counts):
            now = int(mark["host_ms"])
            if count != last_count:
                last_count, last_advance_ms = count, now
            elif now - last_advance_ms > 3000:
                stalled = (count, (now - last_advance_ms) / 1000.0)
        if stalled:
            notes.append("logger count stalled at %d for at least %.1f s" % stalled)
        bounds = {}
        for name, start, end in PHASE_TAGS:
            if end not in first or (start is not None and start not in first):
                notes.append("phase %s: marks missing" % name)
                continue
            bounds[name] = [0 if start is None else int(first[start]["count"]), int(first[end]["count"])]
            lo, hi = bounds[name]
            if not 0 <= lo < hi <= log["count"]:
                notes.append("phase %s outside captured samples (%d..%d; %d available)" % (name, lo, hi, log["count"]))
        report["marks_file"] = {"path": a.marks, "sha256": P.sha256_file(a.marks), "rows": len(rows)}
        win = run_window(a.run_dir, first)
        if win:
            report["run_window"] = win
        if a.run_dir:
            for tag in ("batch_start", "batch_end"):
                cases = [r["case_id"] for r in rows if r["tag"] == tag]
                if len(cases) != 160 or len(set(cases)) != 160:
                    notes.append("%s: expected 160 unique PER batch marks" % tag)
            if not win or win.get("batches") != 160 or win.get("campaign_status") != "PASS" or not win.get("duty_streaming_percent"):
                notes.append("expected a timed window containing 160 passing PER batches")
    else:
        bounds = json.loads(Path(a.phases).read_text(encoding="utf-8"))
        first = {}
    for name, (lo, hi) in bounds.items():
        report["phases"][name] = stats(log["samples"], lo, hi)
        phase = report["phases"][name]
        if phase is None:
            notes.append("phase %s empty (%d..%d)" % (name, lo, hi))
        elif a.marks and any(phase.get(k, {}).get("n") != phase["samples"] for k in ("pl_sum", "ps_sum")):
            notes.append("phase %s has incomplete per-rail samples" % name)
    load = report["phases"].get("load_campaign")
    if load and report.get("run_window"):
        s = report["run_window"]["run_window_s"]
        report["run_window"]["samples_per_s_load"] = load["samples"] / s if s > 0 else None
    report["app_log"] = {"file": str(a.log), "sha256": P.sha256_file(a.log), "count": log["count"],
                         "errors": log["errors"], "status": log["status"], "bytes": log["bytes"]}
    if log["errors"]:
        notes.append("logger reports %d errors" % log["errors"])
    if a.marks and (log["version"] != 1 or log["status"] != 2):
        notes.append("logger dump header is not configured with version 1")
    report["notes"] = notes
    if a.marks:
        report["phase_remarks"] = PHASE_REMARKS

    def val(ph, key="pl_power_w"):
        v = report["phases"].get(ph) or {}
        return v.get(key)

    idle, run_, post = val("programmed_idle"), val("load_campaign"), val("post_campaign_idle")
    psi, psl = val("programmed_idle", "ps_power_w"), val("load_campaign", "ps_power_w")
    meta_path = Path(a.run_dir) / "run_meta.json" if a.run_dir else None
    bit_sha = P.read_json(meta_path).get("bitstream_sha256") if meta_path and meta_path.is_file() else None
    report["summary"] = {
        "measured_pl_programmed_idle_w": idle, "measured_pl_load_w": run_, "measured_pl_post_idle_w": post,
        "measured_ps_idle_w": psi, "measured_ps_load_w": psl,
        "measured_total_rails_idle_w": (idle + psi) if idle is not None and psi is not None else None,
        "measured_total_rails_load_w": (run_ + psl) if run_ is not None and psl is not None else None,
        "n_programmed_idle": val("programmed_idle", "samples"), "n_load": val("load_campaign", "samples"),
        "n_post_idle": val("post_campaign_idle", "samples"),
        "campaign_batches": (report.get("run_window") or {}).get("batches"),
        "campaign_status": (report.get("run_window") or {}).get("campaign_status"),
        "bitstream_sha256": bit_sha}
    report["status"] = "PASS" if report["phases"].get("load_campaign") and not notes else "REVIEW"
    P.write_json(a.out, report)
    for name, ph in report["phases"].items():
        if ph and ph["pl_power_w"] is not None and ph["ps_power_w"] is not None:
            print("%-24s n=%6d PL=%.4f W (sum SD %.4f) PS=%.4f W" % (name, ph["samples"], ph["pl_power_w"],
                  (ph.get("pl_sum") or {}).get("std_w", float("nan")), ph["ps_power_w"]))
    if report.get("run_window"):
        print("run window %s" % report["run_window"])
    print("status", report["status"], notes)
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
