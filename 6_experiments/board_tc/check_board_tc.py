#!/usr/bin/env python3
"""Check of the recorded board run on the timing-closed mixture-weight bitstream (standard library only, under 1 s;
no Vivado, no board).

The results of README.md are recomputed from recorded files: recorded/ of this folder, ../timing_closure/ (build record),
../board_af2/ (stage-M and sanity sessions of the first mixture build and of the TGn-B weights) and ../mixed_weights/
(mixed-weight RTL capture, CSI read-back of the first mixture build, sanity reference).

  1. RECORDED.sha256 lists every file of recorded/ with its SHA-256; the files read from ../board_af2/ and
     ../timing_closure/recorded/ match the RECORDED.sha256 of those folders.
  2. Bitstream: the build record of ../timing_closure/ (bitstream_record.json, result.json, flow log, routed timing excerpt)
     describes a build that meets all timing constraints; every SHA-256, path and size recorded by the board run equals that
     record; the hash differs from those of the first mixture build and of the TGn-B build.
  3. Sanity: 5 batches, FCS_OK per batch equal to ../mixed_weights/per_mixed/, per-packet flags equal to the sanity session
     of the first mixture build.
  4. Stage M: 4,800 per-packet FCS flags equal to those of the first mixture build, per-batch counters equal except the
     elapsed time, same case list; error totals, discordant packets, per-profile changes and Holm-adjusted exact McNemar
     tests against the TGn-B weights.
  5. CSI read-back: 3 x 1,280 words equal to the mixed-weight RTL capture (recomputed from the record streams), stream
     digests; each full record file byte-identical to the mixed-weight RTL record probe (its SHA-256 equals
     model_records_sha256 of ../mixed_weights/rtl_mixed_support.json) and to the read-back of the first mixture build.
  6. recorded/tc_result.json, tc_vs_functional.csv and run_log.txt agree with the recomputed values.

    python -B 6_experiments/board_tc/check_board_tc.py
Exit status 0 = every check passed, 1 = a check failed.
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import re
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
REC = HERE / "recorded"
EXP = HERE.parent
TC = EXP / "timing_closure"
AF2 = EXP / "board_af2"
MW = EXP / "mixed_weights"

SANITY_IDS = ("m3_snr11_b000", "m3_snr11_b001", "m3_snr11_b002", "m7_snr22_b000", "m7_snr22_b001")
CE_CASES = ("m7_snr22_b000", "m3_snr11_b000", "m3_snr13_b000")
TYPE_FCS, TYPE_CSI, TYPE_END = 2, 5, 15        # record types of the bridge stream (5_board/golden/compare_records.py)

fails = []


def check(ok, msg):
    if not ok:
        fails.append(msg)
    return bool(ok)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def text(path):
    return Path(path).read_bytes().decode("utf-8-sig").replace("\r\n", "\n")


def load(path):
    return json.loads(text(path))


def rows(path):
    with open(path, encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def listing(folder):
    """{relative name: digest} of folder/RECORDED.sha256"""
    out = {}
    for ln in text(folder / "RECORDED.sha256").split("\n"):
        if ln.strip():
            digest, name = ln.split(None, 1)
            out[name.strip()] = digest.lower()
    return out


def bound(folder, name):
    """folder/name, after comparing its SHA-256 with the listing of that folder"""
    path = folder / name
    want = listing(folder).get(name)
    check(want is not None and path.is_file() and sha(path) == want,
          "%s/%s: missing or different from %s/RECORDED.sha256" % (folder.name, name, folder.name))
    return path


def flags(path):
    """{(point, batch, packet ordinal): (fcs_ok, sample index)}"""
    data = rows(path)
    out = {(r["point"], int(r["batch"]), int(r["packet_ordinal"])): (int(r["fcs_ok"]), int(r["sample_index"])) for r in data}
    check(len(out) == len(data), "%s: repeated packet keys" % path.name)
    return out


def errors(m):
    return sum(1 - v[0] for v in m.values())


def mcnemar(b, c):
    n = b + c
    if n == 0:
        return 1.0
    return min(1.0, 2 * sum(math.comb(n, i) for i in range(min(b, c) + 1)) / 2 ** n)


def holm(p):
    out, running = {}, 0.0
    for i, k in enumerate(sorted(p, key=p.get)):
        running = max(running, min(1.0, (len(p) - i) * p[k]))
        out[k] = running
    return out


def check_files():
    want = listing(HERE)
    have = {p.relative_to(HERE).as_posix() for p in REC.rglob("*") if p.is_file()}
    for name, digest in sorted(want.items()):
        f = HERE / name
        check(f.is_file() and sha(f) == digest, "recorded file missing or changed: " + name)
    check(have == set(want), "files of recorded/ that RECORDED.sha256 does not list, or the reverse: %s" % sorted(have ^ set(want)))
    print("RECORDED.sha256: %d files" % len(want))


def check_bitstream():
    rec = load(TC / "bitstream_record.json")
    bit, ltx = rec["bitstream"], rec["ltx"]
    att = "recorded/%s/" % rec["attempt"]
    res = load(bound(TC, att + "result.json"))
    flow = text(bound(TC, att + "flow_log.txt"))
    routed = text(bound(TC, att + "timing_routed.txt"))
    check(res["closed"] == 1 and res["wns_ns"] >= 0 and res["whs_ns"] >= 0 and res["wpws_ns"] >= 0
          and res["tns_ns"] == 0 and res["ths_ns"] == 0 and res["tpws_ns"] == 0, "build record: timing not closed")
    check("All user specified timing constraints are met." in routed and "200.020" in routed and "100.010" in routed,
          "routed timing excerpt")
    m = re.search(r"^(\S+ \S+) \(\+\d+s\) bitstream (\S+) \((\d+) B\)", flow, re.M)
    check(m is not None and "CLOSED=1" in flow, "flow log: no closed attempt with a bitstream")
    check(m is not None and m.group(2) == bit["path"] == res["bitstream"] and int(m.group(3)) == bit["bytes"],
          "bitstream record differs from the flow log / result.json (path or size)")

    for s in ("sanity_mixed_tc", "M_campaign_mixed_tc"):
        j = load(REC / s / "summary.json")
        t = j["tcl_result"]
        check(j["bitstream_sha256"] == t["bitstream_sha256"] == bit["sha256"], s + ": bitstream SHA-256 differs from the build record")
        check(j["bitstream"] == t["bitstream"] == t["bit"] == bit["path"], s + ": bitstream path")
        check(j["ltx_sha256"] == ltx["sha256"] and j["ltx"] == t["ltx"] == ltx["path"], s + ": probe file")
    run = load(REC / "tc_result.json")
    check(run["bit_sha256"] == bit["sha256"] and run["ltx_sha256"] == ltx["sha256"] and run["bit"] == bit["path"],
          "tc_result.json: bitstream or probe file differs from the build record")
    log = text(REC / "run_log.txt")
    first = re.match(r"(\S+) bit (\S+) sha256 ([0-9a-f]{64})\n", log)
    check(first is not None and first.group(2) == bit["path"] and first.group(3) == bit["sha256"], "run_log.txt: bitstream line")
    check(m is not None and first is not None and m.group(1) < first.group(1).replace("T", " "),
          "the board run does not start after the bitstream was written")
    for case in CE_CASES:
        b = load(REC / "ce" / (case + "_board_result.json"))
        check(b["bit"] == b["tcl_result"]["bit"] == bit["path"] and b["bit_bytes"] == bit["bytes"]
              and b["ltx"] == ltx["path"], "CE %s: bitstream path or size" % case)

    first_build = load(MW / "mixed_build_provenance.json")["bitstream"]["sha256"]
    other = {first_build,
             load(bound(AF2, "raw/M_campaign_mixed/summary.json"))["bitstream_sha256"],
             load(bound(AF2, "raw/M_campaign_v3/summary.json"))["bitstream_sha256"]}
    check(bit["sha256"] not in other and len(other) == 2, "bitstream hashes of the three builds")
    print("bitstream: %s...%s (%d bytes), attempt %s: WNS %+.3f ns, WHS %+.3f ns, WPWS %+.3f ns; same hash in the board run records"
          % (bit["sha256"][:8], bit["sha256"][-4:], bit["bytes"], rec["attempt"], res["wns_ns"], res["whs_ns"], res["wpws_ns"]))


def check_session(name, ref_session):
    """counters and summary of one per-batch session; returns (batch rows, per-packet flags)"""
    d = REC / name
    b = rows(d / "board_per_batches.csv")
    f = flags(d / "fcs_flags.csv")
    j = load(d / "summary.json")
    t = j["tcl_result"]
    ref = load(bound(AF2, "raw/%s/summary.json" % ref_session))
    check(all(int(r["packets"]) == 10 and int(r["underflow"]) == 0 and int(r["drops"]) == 0 and r["status"] == "PASS" for r in b),
          name + ": packets / UNDERFLOW / DROPS / status")
    per_batch, size = Counter(), Counter()
    for (point, batch, _), v in f.items():
        per_batch[point, batch] += v[0]
        size[point, batch] += 1
    check(len(size) == len(b) and len(f) == 10 * len(b) and
          all(size[r["point"], int(r["batch"])] == 10 and per_batch[r["point"], int(r["batch"])] == int(r["fcs_ok"]) for r in b),
          name + ": per-packet flags disagree with the per-batch counters")
    check(j["status"] == t["status"] == "PASS" and j["batches_planned"] == j["csv_rows"] == t["batches_passed"] == len(b)
          and t["batches_failed"] == 0 and t["checks_failed"] == 0 and t["fcs_rows"] == len(f), name + ": summary.json")
    check(j["csv_sha256"] == sha(d / "board_per_batches.csv") and j["fcs_flags_sha256"] == sha(d / "fcs_flags.csv"),
          name + ": CSV hashes of summary.json")
    check(j["cases_sha256"] == ref["cases_sha256"] and j["rec_mask"] == ref["rec_mask"],
          name + ": case list or record mask differs from " + ref_session)
    return b, f


def check_sanity():
    b, f = check_session("sanity_mixed_tc", "M_sanity_mixed")
    ref = {r["case_id"]: r for r in rows(MW / "per_mixed" / "board_per_batches.csv")}
    check(tuple(r["case_id"] for r in b) == SANITY_IDS, "sanity: batches")
    want = [{"case_id": r["case_id"], "fcs_ok_now": int(r["fcs_ok"]), "pkts_now": int(r["packets"]),
             "underflow": int(r["underflow"]), "drops": int(r["drops"]), "fcs_ok_reference": int(ref[r["case_id"]]["fcs_ok"]),
             "match": r["fcs_ok"] == ref[r["case_id"]]["fcs_ok"]} for r in b]
    check(all(w["match"] for w in want), "sanity: FCS_OK differs from ../mixed_weights/per_mixed")
    chk = load(REC / "sanity_mixed_tc" / "sanity_check.json")
    check(chk["weights"] == "mixed" and chk["all_match"] is True and chk["batches"] == want, "sanity_check.json")
    run = load(REC / "tc_result.json")["sanity"]
    check(run["exit"] == 0 and run["all_match"] is True and run["batches"] == want, "tc_result.json: sanity")
    check(f == flags(bound(AF2, "raw/M_sanity_mixed/fcs_flags.csv")), "sanity: per-packet flags differ from the first mixture build")
    print("sanity: %d batches, %d packets, FCS_OK %s: equal to the earlier mixture-weight outcomes (per batch and per packet)"
          % (len(b), len(f), ", ".join(r["fcs_ok"] for r in b)))
    return want


def check_stage_m():
    b, new = check_session("M_campaign_mixed_tc", "M_campaign_mixed")
    old_path = bound(AF2, "raw/M_campaign_mixed/fcs_flags.csv")
    old = flags(old_path)
    v3 = flags(bound(AF2, "raw/M_campaign_v3/fcs_flags.csv"))
    check(load(bound(AF2, "raw/M_campaign_v3/summary.json"))["cases_sha256"]
          == load(REC / "M_campaign_mixed_tc" / "summary.json")["cases_sha256"], "stage M: TGn-B session used another case list")
    plan = load(bound(AF2, "plans/stageM_cases.json"))
    check(len(b) == plan["total_batches"] == 480 and len(new) == plan["total_packets"] == 4800
          and sorted({k[0] for k in new}) == sorted(plan["point_list"]) and len(plan["point_list"]) == 24
          and {(r["point"], int(r["batch"])) for r in b} == {(c["point"], c["batch"]) for c in plan["cases"]},
          "stage M: batches / packets / points of the case list")
    check(set(new) == set(old) == set(v3), "stage M: packet keys of the three sessions")
    diff = [k for k in sorted(old) if new.get(k) != old[k]]
    check(not diff, "stage M: %d packets differ from the first mixture build (flag or sample index)" % len(diff))
    check(sha(REC / "M_campaign_mixed_tc" / "fcs_flags.csv") == sha(old_path), "stage M: fcs_flags.csv is not byte-identical")
    old_b = rows(bound(AF2, "raw/M_campaign_mixed/board_per_batches.csv"))

    def counters(r):
        return {k: v for k, v in r.items() if k != "elapsed_ms"}

    check([counters(r) for r in b] == [counters(r) for r in old_b], "stage M: per-batch counters differ from the first mixture build")
    e_new, e_old, e_v3 = errors(new), errors(old), errors(v3)
    check((e_new, e_old, e_v3) == (1909, 1909, 2207), "stage M: errors %d / %d / %d (1909 / 1909 / 2207)" % (e_new, e_old, e_v3))
    check(sum(int(r["fcs_ok"]) for r in b) == len(new) - e_new, "stage M: FCS_OK total")
    reduction = 100.0 * (e_v3 - e_new) / e_v3
    check("%.1f" % reduction == "13.5", "stage M: reduction %.3f %% (13.5)" % reduction)
    print("stage M: %d batches, %d packets, %d differ from the first mixture build; errors %d (first build %d, TGn-B weights %d), %.1f %% fewer"
          % (len(b), len(new), len(diff), e_new, e_old, e_v3, reduction))

    def discordant(keys):
        only_mix = sum(1 for k in keys if new[k][0] and not v3[k][0])
        only_v3 = sum(1 for k in keys if v3[k][0] and not new[k][0])
        return only_mix, only_v3

    only_mix, only_v3 = discordant(sorted(new))
    pooled_p = mcnemar(only_mix, only_v3)
    check((only_mix, only_v3) == (418, 120) and abs(pooled_p / 1.31e-39 - 1.0) < 0.01,
          "stage M: discordant packets %d / %d, p %.3g (418 / 120, 1.31e-39)" % (only_mix, only_v3, pooled_p))
    change = {}
    for prof in "ABCDEF":
        keys = [k for k in new if k[0].startswith(prof + "_")]
        a = sum(1 - new[k][0] for k in keys)
        t = sum(1 - v3[k][0] for k in keys)
        change[prof] = "%+.1f" % (100.0 * (a - t) / t)
    check(change == {"A": "-4.6", "B": "+5.1", "C": "-2.4", "D": "-7.6", "E": "-16.7", "F": "-33.8"},
          "stage M: per-profile change %s" % change)
    points = {p: discordant([k for k in new if k[0] == p]) for p in sorted({k[0] for k in new})}
    adj = holm({p: mcnemar(*d) for p, d in points.items()})
    sig = sorted(p for p in adj if adj[p] < 0.05)
    check(len(sig) == 8 and all(p[0] in "EF" and points[p][0] > points[p][1] and adj[p] < 0.005 for p in sig),
          "stage M: Holm-significant points %s" % [(p, adj[p]) for p in sig])
    print("against the TGn-B weights: %d packets decoded only with the mixture weights, %d only with the TGn-B weights (exact McNemar p = %.2e)"
          % (only_mix, only_v3, pooled_p))
    print("  change of errors per profile: " + ", ".join("%s %s %%" % kv for kv in change.items()))
    print("  %d points significant after Holm adjustment over %d (largest adjusted p %.4f): %s"
          % (len(sig), len(points), max((adj[p] for p in sig), default=float("nan")), ", ".join(sig)))

    out = rows(REC / "tc_vs_functional.csv")
    got = {(r["point"], int(r["batch"]), int(r["packet_ordinal"])):
           (int(r["fcs_ok_functional"]), int(r["fcs_ok_timing_closed"]), int(r["fcs_ok_v3"])) for r in out}
    check(len(out) == len(got) == len(new) and got == {k: (old[k][0], new[k][0], v3[k][0]) for k in new},
          "tc_vs_functional.csv differs from the three per-packet files")
    run = load(REC / "tc_result.json")["main"]
    check(run == dict(exit=0, packets_planned=4800, packets_functional=len(old), packets_timing_closed=len(new),
                      differences_vs_functional=len(diff), errors_functional=e_old, errors_timing_closed=e_new, errors_v3=e_v3,
                      difference_keys=[]), "tc_result.json: main")
    return len(diff), e_new, e_old, e_v3


def csi_stream(words):
    return [((w >> 32) & 0xFFFFFF, w & 0xFFFFFFFF) for w in words if w >> 60 == TYPE_CSI]


def rtl_stream(path):
    out = []
    for ln in text(path).split("\n"):
        if ln.strip():
            iq, i, q = (int(x) for x in ln.split())
            out.append((iq, ((i & 0xFFFF) << 16) | (q & 0xFFFF)))
    return out


def digest(stream):
    return hashlib.sha256(("\n".join("%06x %08x" % s for s in stream) + "\n").encode("ascii")).hexdigest()


def check_ce():
    first = load(MW / "ce_mixed_summary.json")["new_cases"]
    probe = {c["case"]: c["model_records_sha256"] for c in load(MW / "rtl_mixed_support.json")["cases"]}
    run = load(REC / "tc_result.json")["ce"]
    check(sorted(run) == sorted(CE_CASES), "tc_result.json: CE cases")
    total = 0
    for case in CE_CASES:
        rec = REC / "ce" / (case + "_records.txt")
        lines = text(rec).split()
        check(all(re.fullmatch(r"[0-9a-f]{16}", x) for x in lines), "CE %s: record format" % case)
        words = [int(x, 16) for x in lines]
        kinds = Counter(w >> 60 for w in words)
        board = csi_stream(words)
        rtl_path = MW / "rtl_mixed_run_20261124" / "cases" / case / "new_lts.txt"
        rtl = rtl_stream(rtl_path)
        bad = sum(1 for x, y in zip(board, rtl) if x != y) + abs(len(board) - len(rtl))
        check(len(words) == 2701 and len(board) == len(rtl) == 1280 and bad == 0,
              "CE %s: %d records, %d / %d CSI words, %d differences" % (case, len(words), len(board), len(rtl), bad))
        d = digest(board)
        h = load(REC / "ce" / (case + "_ce_h.json"))
        check(h["case"] == case and h["status"] == "PASS" and h["board_csi_words"] == h["compared_words"] == len(board)
              and h["payload_mismatches"] == 0 and h["sample_index_mismatches"] == 0 and h["full_stream_identical"] is True
              and h["board_stream_sha256"] == h["rtl_stream_sha256"] == d == digest(rtl), "CE %s: comparator result" % case)
        check(h["board_records_sha256"] == sha(rec) and h["rtl_reference_sha256"] == sha(rtl_path), "CE %s: input hashes" % case)
        as_probe = check(sha(rec) == probe.get(case),
                         "CE %s: record file differs from the mixed-weight RTL record probe (model_records_sha256)" % case)
        as_first = check(rec.read_bytes() == (MW / "board_ce_mixed" / (case + "_records.txt")).read_bytes(),
                         "CE %s: record stream differs from the read-back of the first mixture build" % case)
        b = load(REC / "ce" / (case + "_board_result.json"))
        t = b["tcl_result"]
        end = words[-1] if words else 0
        check(b["name"] == case and b["status"] == "PASS" and all(c["status"] == "PASS" for c in b["checks"])
              and b["records"]["sha256"] == sha(rec) and b["records"]["count"] == t["records"] == len(words), "CE %s: board result" % case)
        check(b["stimulus_sha256"] == load(MW / "cases_mixed" / (case + ".json"))["stimulus_sha256"], "CE %s: stimulus hash" % case)
        check(kinds[TYPE_END] == 1 and end >> 60 == TYPE_END and (end & 0xFFFFFFFF) == b["samples"] and t["end_record"] == lines[-1],
              "CE %s: END record" % case)
        fcs_ok = sum(w & 1 for w in words if w >> 60 == TYPE_FCS)
        check(kinds[TYPE_FCS] == int(t["reg_bridge_pkts"], 16) == 10 and fcs_ok == int(t["reg_bridge_fcs_ok"], 16)
              == int(first[case]["tcl_summary"]["reg_bridge_fcs_ok"], 16), "CE %s: packet counters" % case)
        check(int(t["reg_bridge_drops"], 16) == 0 and int(t["reg_bridge_underflow"], 16) == 0 and t["iq_verify_mismatches"] == 0,
              "CE %s: drops / underflow / IQ read-back" % case)
        want = dict(board_exit=0, compare_exit=0, status=h["status"], board_csi_words=len(board), payload_mismatches=0,
                    sample_index_mismatches=0, full_stream_identical=True, board_stream_sha256=d, rtl_stream_sha256=d)
        check(run.get(case) == want, "tc_result.json: CE " + case)
        total += len(board)
        print("CSI read-back %s: %d words, %d differences to the mixed-weight RTL capture, FCS_OK %d / %d, stream %s...; "
              "record file equals the RTL record probe: %s, the first build: %s"
              % (case, len(board), bad, fcs_ok, kinds[TYPE_FCS], d[:8], "yes" if as_probe else "NO", "yes" if as_first else "NO"))
    check(total == 3840, "CSI words in total: %d (3840)" % total)


def check_log(main_result):
    log = text(REC / "run_log.txt")
    steps = [ln.split(" ", 1)[1] for ln in log.split("\n") if ln.strip()]
    diff, e_new, e_old, e_v3 = main_result
    want = [r"bit .*", r"sanity exit=0 wall=[\d.]+s", r"sanity all_match=True", r"main exit=0 wall=[\d.]+s",
            r"main: planned 4800 old=4800 new=4800 differences=%d errors old=%d new=%d v3=%d" % (diff, e_old, e_new, e_v3)]
    for case in CE_CASES:
        want += [r"ce_%s exit=0 wall=[\d.]+s" % case, r"CE %s status=PASS words=1280 mismatches=0" % case]
    want.append(r"done -> analysis/tc_result\.json")
    check(len(steps) == len(want) and all(re.fullmatch(w, s) for w, s in zip(want, steps)), "run_log.txt: steps or results")
    run = load(REC / "tc_result.json")
    check(log.startswith(run["started"] + " bit ") and log.rstrip("\n").split("\n")[-1].startswith(run["finished"] + " done"),
          "run_log.txt: start / end time differ from tc_result.json")
    print("run log: %d lines, %s to %s, agrees with tc_result.json" % (len(steps), run["started"], run["finished"]))


def main():
    try:
        check_files()
        check_bitstream()
        check_sanity()
        result = check_stage_m()
        check_ce()
        check_log(result)
    except (OSError, KeyError, ValueError, IndexError, TypeError, ZeroDivisionError) as exc:
        fails.append("check aborted: %s: %s" % (type(exc).__name__, exc))
    if fails:
        print("FAIL")
        for f in fails:
            print("  -", f)
        return 1
    print("PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
