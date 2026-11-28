#!/usr/bin/env python3
"""Audit the released PS board evidence without Vivado, an IQ archive, or a board."""
import csv
import math
import struct
from collections import Counter, defaultdict

from pscommon import HERE, read_json, sha256_file
from power_log import PHASE_TAGS, parse_log, read_marks, stats

EVIDENCE = HERE / "evidence"
STRIDE = {3: 2100, 7: 1620}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def replay(path, first):
    import hashlib

    result = {}
    missing = 0
    flags = defaultdict(list)
    for flag in rows(path / "fcs_flags.csv"):
        flags[flag["point"], int(flag["batch"])].append((int(flag["sample_index"]), int(flag["fcs_ok"])))
    raw = (path / "fcs_records.bin").read_bytes()
    status = read_json(path / "status.json")
    table = rows(path / "board_per_batches.csv")
    require(status["acceptable"] and not status["dry"] and not status["aborted"]
            and status["batches_total"] == status["batches_done"] == len(table), f"invalid run status {path}")
    next_offset = 0
    for index, batch in zip(rows(path / "fcs_records_index.csv"), table, strict=True):
        case = batch["case_id"]
        offset, size = int(index["offset_bytes"]), int(index["length_bytes"])
        data = raw[offset:offset + size]
        require(case == index["case_id"] and offset == next_offset and len(data) == size
                and hashlib.sha256(data).hexdigest() == index["raw_sha256"], f"bad record block {case}")
        next_offset += size
        words = [value for (value,) in struct.iter_unpack("<Q", data)]
        n = int(batch["samples"])
        require(size == int(batch["s2mm_length"]) and len(words) == int(batch["records"])
                and words[-1] == (15 << 60) | (n << 32) | n
                and int(batch["underflow"]) == int(batch["drops"]) == 0, f"bad counters {case}")
        point, b = batch["point"], int(batch["batch"])
        emitted = [((w >> 32) & 0xffffff, w & 1) for w in words[:-1]]
        require(all(w >> 60 == 2 for w in words[:-1]) and emitted == flags[point, b]
                and len(emitted) == int(batch["packets"])
                and sum(ok for _, ok in emitted) == int(batch["fcs_ok"]), f"FCS mismatch {case}")
        stride = STRIDE[int(batch["mcs"])]
        slots = {sample // stride: ok for sample, ok in emitted}
        require(len(slots) == len(emitted) and set(slots) <= set(range(10)), f"bad packet slots {case}")
        missing += 10 - len(slots)
        result.update({(point, first + 10*b + i): slots.get(i,0) for i in range(10)})
    require(next_offset == len(raw) and len(result) == 10*len(table) and len(flags) == len(table), f"bad total {path}")
    return result, missing


def wilson(errors, n):
    p, z = errors / n, 1.959964
    d = 1 + z*z/n
    mid = (p + z*z/(2*n))/d
    half = z*math.sqrt(p*(1-p)/n + z*z/(4*n*n))/d
    return max(0,mid-half), min(1,mid+half)


def checked_per():
    path = EVIDENCE / "tgn_b_per"
    actual, missing = replay(path,0)
    require(len(actual) == 1600 and not missing, "TGn-B run did not cover 1,600 packets")
    cpp = read_json(path / "cpp_per_reference.json")["points"]
    for r in rows(path / "per_board.csv"):
        p = r["point"]
        values = [win for (q,_),win in actual.items() if q == p]
        errors = len(values)-sum(values)
        lo, hi = wilson(cpp[p]["packet_errors"],200)
        require(len(values) == 200 and errors == int(r["board_errors"]) and lo <= errors/200 <= hi,
                f"incorrect TGn-B PER or C++ interval {p}")
    rtl = defaultdict(list)
    for r in rows(path / "rtl_packet_outcomes.csv"):
        rtl[r["case"]].append(int(r["fcs_pass"] == "True"))
    for name, win in actual.items():
        p,i = name
        if i < 20:
            require(rtl[f"{p}_b{i//10:03d}"][i%10] == win, f"RTL paired mismatch {p} {i}")
    require(len(cpp) == 8 and 1600 - sum(actual.values()) == 619, "different TGn-B totals")
    print("TGn-B PER: 619 / 1,600 errors, 8 / 8 inside C++ Wilson intervals, 160 / 160 paired flags")


def checked_csi(folder, n):
    path = EVIDENCE / folder
    records = sorted((path / "board_records").glob("*_records.txt"))
    require(len(records) == n, f"missing CSI cases in {folder}")
    for item in records:
        name = item.name.removesuffix("_records.txt")
        ref = path / "rtl_reference" / name
        board = item.read_bytes()
        words = [w for (w,) in struct.iter_unpack("<Q", item.with_suffix(".bin").read_bytes())]
        require(words == [int(line,16) for line in board.splitlines()]
                and board == (ref / "model_records.txt").read_bytes(), f"different record stream {name}")
        got = [((w >> 32) & 0xffffff, w & 0xffffffff) for w in words if w >> 60 == 5]
        expected = []
        for line in (ref / "new_lts.txt").read_text().splitlines():
            if len(line.split()) == 3:
                i, x, y = map(int, line.split())
                expected.append((i, (x & 0xffff) << 16 | (y & 0xffff)))
        require(len(got) == 1280 and got == expected, f"CSI payload or sample index differs for {name}")
    require(read_json(path / "sanity_close" / "status.json")["status"] == "PASS", f"failed closing sanity {folder}")
    print(f"{folder}: {n} complete streams and {1280*n:,} CSI words match RTL")


def pick_screening(a, b):
    wins = [defaultdict(int), defaultdict(int)]
    for counts, replayed in zip(wins,(a,b),strict=True):
        for (p,_),win in replayed.items():
            counts[p] += win
    selected = []
    for profile in "ABCDEF":
        for mcs, grid in ((3,range(8,21,2)), (7,range(20,37,4))):
            data = [(f"{profile}_m{mcs}_snr{snr}", snr) for snr in grid]
            per = [(pt,snr,1-wins[0][pt]/40,1-wins[1][pt]/40) for pt,snr in data]
            qualified = [r for r in per if all(.08 <= p <= .92 for p in r[2:])]
            if len(qualified) >= 2:
                best = sorted(qualified,key=lambda r:(abs((r[2]+r[3])/2-.5),r[1]))[:3]
                selected.extend(r[0] for r in best)
            else:
                for a0,b0 in zip(per,per[1:]):
                    if sum(a0[2:]) >= 1 > sum(b0[2:]):
                        selected.extend((a0[0],b0[0]))
                        break
    return sorted(selected)


def paired_mcnemar(pairs):
    n = sum(pairs)
    return min(1.0, math.ldexp(sum(math.comb(n,k) for k in range(min(pairs)+1)),1-n))


def checked_af():
    import numpy as np

    path = EVIDENCE / "af"
    screening = [replay(path / f"S_{w}",0) for w in ("v3","mixed")]
    require(all(len(r) == 2880 and miss == 5 for r,miss in screening), "screening coverage changed")
    selected = pick_screening(screening[0][0], screening[1][0])
    expected = read_json(path / "selection_vs_stage_M_plan.json")["selected_points"]
    require(len(selected) == 24 and selected == expected, "screening selection differs")
    a, ma = replay(path / "M_v3",40)
    b, mb = replay(path / "M_mixed",40)
    require(not (ma or mb) and a.keys() == b.keys() and len(a) == 4800, "paired main-stage coverage differs")
    require(set(selected) == {p for p,_ in a} and all(len([1 for q,_ in a if p==q]) == 200 for p in selected),
            "main-stage points differ from the screening selection")
    pairs = defaultdict(Counter)
    clusters = defaultdict(lambda: [0,0])
    for p,i in a:
        pair = a[p,i],b[p,i]
        pairs[p][pair] += 1
        counts = clusters[p[0],i]
        for idx, win in enumerate(pair):
            counts[idx] += 1-win
    for row in rows(path / "M_packet_outcomes.csv"):
        k = row["point"], int(row["packet_index"])
        require((a[k],b[k]) == (int(row["v3_ok"]),int(row["mixed_ok"])), f"paired result mismatch {k}")
    pvals = {p:paired_mcnemar((c[1,0],c[0,1])) for p,c in pairs.items()}
    adj, max_seen = {}, 0.
    for rank,p in enumerate(sorted(pvals,key=pvals.get)):
        max_seen = max(max_seen, pvals[p]*(len(pvals)-rank))
        adj[p] = min(1.,max_seen)
    for row in rows(path / "M_paired_by_point.csv"):
        require(math.isclose(adj[row["point"]], float(row["holm_p_all_main_points"]),rel_tol=5e-6),
                f"adjusted p-value mismatch {row['point']}")
    sig = [p for p in adj if adj[p] < .005]
    require(len(sig) == 8 and {p[0] for p in sig} == {"E","F"}, "different significant points")
    err = [4800-sum(r.values()) for r in (a,b)]
    require(err == [2207,1909] and sum(c[1,0] for c in pairs.values()) == 120
            and sum(c[0,1] for c in pairs.values()) == 418, "different pooled totals")
    rng = np.random.default_rng(20261125)
    c = np.asarray([clusters[k] for k in sorted(clusters)])
    draws = rng.integers(0, len(c), size=(20000,len(c)))
    # Separate the two sums to avoid materializing both sampled columns together.
    lo,hi = np.percentile(100*(1 - c[:,1][draws].sum(1)/c[:,0][draws].sum(1)), [2.5,97.5])
    ci = [round(float(lo),2),round(float(hi),2)]
    require(len(c) == 1200 and ci == read_json(path / "M_bootstrap.json")["all"]["ci95_pct"], "bootstrap mismatch")
    print(f"A-F: 24 points, 4,800 pairs, {err[0]} to {err[1]} errors, 95% bootstrap {ci}")


def checked_power():
    path = EVIDENCE / "power"
    log = parse_log(path / "power_log.bin")
    _, first = read_marks(path / "power_marks.csv")
    doc = read_json(path / "power_report.json")
    require(doc["status"] == "PASS" and log["errors"] == 0, "logger failed")
    for name, begin, end in PHASE_TAGS:
        low = int(first[begin]["count"]) if begin else 0
        high = int(first[end]["count"])
        s = stats(log["samples"],low,high)
        r = doc["phases"][name]
        require(s["samples"] == r["samples"] and math.isclose(s["pl_power_w"],r["pl_power_w"],abs_tol=1e-12),
                f"power discrepancy in {name}")
    n = sum(int(r["samples"]) for r in rows(path / "board_per_batches.csv"))
    seconds = (int(first["run_end"]["host_ms"])-int(first["run_start"]["host_ms"]))/1000
    require(math.isclose(100*n*50e-9/seconds,doc["run_window"]["duty_streaming_percent"]), "duty discrepancy")
    print(f"Power: {doc['summary']['measured_pl_load_w']:.4f} W, {doc['summary']['n_load']} samples")


def main():
    try:
        for row in rows(HERE / "SOURCES.csv"):
            require(sha256_file(HERE / row["path"]) == row["published_sha256"], f"hash mismatch {row['path']}")
        checked_csi("tgn_b_csi",6)
        checked_per()
        checked_power()
        checked_af()
        checked_csi("mixed_csi",3)
        report = read_json(EVIDENCE / "build" / "g3m_results.json")
        require(report["verification"]["passed"] and all(report["verification"]["checks"].values()), "mixture build did not close")
    except (ValueError, OSError, KeyError, TypeError) as e:
        raise SystemExit(str(e)) from e
    print("PS BOARD EVIDENCE PASS")


if __name__ == "__main__":
    main()
