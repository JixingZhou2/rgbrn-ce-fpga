#!/usr/bin/env python3
"""check_numbers.py - recompute every number of paper_numbers.json from tracked repository files and fail on a mismatch.

    python -B 7_paper_results/tools/check_numbers.py            # check all numbers (exit 1 on any mismatch or error)
    python -B 7_paper_results/tools/check_numbers.py --sums     # also verify data/SHA256SUMS.txt first
    python -B 7_paper_results/tools/check_numbers.py --only nmse. --verbose
    python -B 7_paper_results/tools/check_numbers.py --list     # id, value, manuscript place and source of every number
    python -B 7_paper_results/tools/check_numbers.py --coverage # numbers per manuscript place and per data file
    python -B 7_paper_results/tools/check_numbers.py --json report.json
    python -B 7_paper_results/tools/check_numbers.py --write-sums   # regenerate data/SHA256SUMS.txt after refreshing data files

paper_numbers.json (schema rgbrn.paper_numbers/2) lists, for each number that the manuscript prints:
  id        stable name (area.what.condition)
  value     the number as printed in the paper (a string for text values)
  decimals  digits after the decimal point that the paper prints (the check compares at that precision)
  cmp       "eq" (default: the recomputed value, rounded half away from zero to `decimals`, equals the printed one), "lt", "le", "gt", "ge",
            "abs_le", "approx" (a value the paper prints with "about": |recomputed - printed| <= tol), or "helper" (an intermediate
            full-precision value that other entries refer to; it is not a paper number)
  unit      physical unit (documentation)
  recipe    how to recompute it (see OPS); "refs" of an expr are other ids, resolved to their full-precision recomputed values
  source    human-readable pointer: file and JSON pointer / CSV cell / formula
  paper     where the number appears (final manuscript numbering: abstract, Sec. I-VI, Tables I-V, Figs. 1-8)
  needs     optional list of Python packages the recipe needs (numpy); an entry whose package is missing is reported as SKIP
A file name is relative to 7_paper_results/data, or relative to the repository root when it starts with a top-level folder name
(6_experiments/..., 5_board/..., hardware/...). Numbers that the paper prints but that the data do not support are listed under
"known_discrepancies" (reported, never checked); "not_backed" lists the printed numbers that no tracked file backs, with the file that should hold them.

"wording_notes" records how a wording of the text was turned into a comparison; "mirrors" lists data files that must hold the same rows as a recorded
experiment result.
Standard library only (Python 3.9+; numpy for the bootstrap entries that declare it, about 10 s and below 0.5 GB for the 10^6-resample
paired channel bootstrap of the SNR-gain intervals); reads nothing outside the repository.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]          # 7_paper_results
sys.path.insert(0, str(ROOT))
import results_lib as L  # noqa: E402

NUMBERS = ROOT / "paper_numbers.json"


# --------------------------------------------------------------------------------------------
# recipe operations
# --------------------------------------------------------------------------------------------
def _isfloat(v):
    try:
        float(v)
        return True
    except (TypeError, ValueError):
        return False


def _num(x: Any) -> Any:
    if isinstance(x, bool):
        return int(x)
    if isinstance(x, (int, float)):
        return x
    if isinstance(x, str):
        try:
            return float(x)
        except ValueError:
            return x
    raise TypeError("not a number: %r" % (x,))


def _rows(r):
    rows = L.select(L.read_csv(r["file"]), r.get("where", {}))
    for col, lim in r.get("where_gt", {}).items():          # numeric lower bounds, e.g. {"snr_db": 26}: rows above 26 dB
        rows = [x for x in rows if float(x[col]) > float(lim)]
    if not rows:
        raise LookupError("no row of %s matches %r" % (r["file"], r.get("where", {})))
    return rows


def op_json(r, ctx):
    return _num(L.json_pointer(L.read_json(r["file"]), r["pointer"]))


def op_json_expr(r, ctx):
    """Arithmetic over several JSON values: vars = {name: {file, pointer}}."""
    names = {k: float(L.json_pointer(L.read_json(v["file"]), v["pointer"])) for k, v in r["vars"].items()}
    names.update({k: ctx(v) for k, v in r.get("refs", {}).items()})
    return L.safe_eval(r["expr"], names)


def op_csv_cell(r, ctx):
    row = L.one(L.read_csv(r["file"]), r["where"])
    return _num(row[r["col"]])


def op_csv_count(r, ctx):
    return len(L.select(L.read_csv(r["file"]), r.get("where", {})))


def op_csv_sum(r, ctx):
    return sum(float(x[r["col"]]) for x in L.select(L.read_csv(r["file"]), r.get("where", {})))


def op_csv_max(r, ctx):
    vals = [float(x[r["col"]]) for x in L.select(L.read_csv(r["file"]), r.get("where", {}))]
    if r.get("abs"):
        vals = [abs(v) for v in vals]
    return max(vals)


def op_csv_expr(r, ctx):
    """Arithmetic over the columns of ONE row, e.g. output_valid-frontend_launch."""
    row = L.one(L.read_csv(r["file"]), r["where"])
    return L.safe_eval(r["expr"], {k: float(v) for k, v in row.items() if _isfloat(v)})


def op_csv_agg(r, ctx):
    """min / max / mean / sum / sd (n-1) / count over the selected rows of a column or of an expression over the columns of each row."""
    rows = _rows(r)
    if "expr" in r:
        vals = [L.safe_eval(r["expr"], {k: float(v) for k, v in x.items() if _isfloat(v)}) for x in rows]
    else:
        vals = [float(x[r["col"]]) for x in rows]
    if r.get("abs"):
        vals = [abs(v) for v in vals]
    agg = r.get("agg", "max")
    fn = {"max": max, "min": min, "sum": sum, "count": len, "mean": lambda v: sum(v) / len(v), "sd": L.sample_sd}[agg]
    return fn(vals)


def op_csv_pair_count(r, ctx):
    """Number of groups (distinct values of `key`) in which row a (columns a) has a lower (cond lt) or higher (cond gt) `col` than row b."""
    base = L.select(L.read_csv(r["file"]), r.get("where", {}))
    keys = sorted({x[r["key"]] for x in base})
    n = 0
    for k in keys:
        a = L.one([x for x in base if x[r["key"]] == k], r["a"])
        b = L.one([x for x in base if x[r["key"]] == k], r["b"])
        d = float(a[r["col"]]) - float(b[r["col"]])
        n += 1 if ((d < 0) if r.get("cond", "lt") == "lt" else (d > 0)) else 0
    return n


def op_text_regex(r, ctx):
    """A number (or text) cut out of a text file by a regular expression; group `group` of match number `index`."""
    text = L.read_text(r["file"])
    ms = list(re.finditer(r["pattern"], text, re.M | re.S))
    if len(ms) <= r.get("index", 0):
        raise LookupError("pattern %r has %d match(es) in %s" % (r["pattern"], len(ms), r["file"]))
    s = ms[r.get("index", 0)].group(r.get("group", 1))
    cast = r.get("cast", "float")
    if cast == "n_items":                       # number of integers in a captured list, e.g. the eight dilations
        return len(re.findall(r"\d+", s))
    if cast == "popcount":                      # number of ones of a captured binary literal, e.g. the 52 lit tones of a mask
        if set(s) - {"0", "1"}:
            raise ValueError("popcount of a non-binary string %r" % s)
        return s.count("1")
    s = s.replace(",", "") if cast in ("float", "int") else s
    return float(s) if cast == "float" else (int(s) if cast == "int" else s)


def op_sv_struct_bits(r, ctx):
    """Bit width of a SystemVerilog 'typedef struct packed' whose fields are 'logic [msb:lsb]... name;' (all constants)."""
    text = L.read_text(r["file"])
    m = re.search(r"typedef\s+struct\s+packed\s*\{([^}]*)\}\s*%s\s*;" % re.escape(r["struct"]), text, re.S)
    if not m:
        raise LookupError("no packed struct %s in %s" % (r["struct"], r["file"]))
    total = 0
    for field in [f.strip() for f in m.group(1).split(";") if f.strip()]:
        f = re.fullmatch(r"logic\s*((?:\[\s*\d+\s*:\s*\d+\s*\]\s*)*)\w+", field)
        if not f:
            raise ValueError("field not understood: %r" % field)
        width = 1
        for msb, lsb in re.findall(r"\[\s*(\d+)\s*:\s*(\d+)\s*\]", f.group(1)):
            width *= abs(int(msb) - int(lsb)) + 1
        total += width
    return total


def op_csv_count_equal(r, ctx):
    """Number of selected rows whose columns a and b hold the same non-empty text (e.g. two stream hashes)."""
    return sum(1 for x in _rows(r) if x[r["a"]] and x[r["a"]] == x[r["b"]])


def op_record_files_identical(r, ctx):
    """Number of rows of the case table `file` whose two record files `a` and `b` ({case} = column `case_col`) hold the same bytes and have the
    SHA-256 that the row records in column `sha_col` (e.g. the board record stream and the RTL-simulation record probe of each read-back case)."""
    n = 0
    for row in _rows(r):
        a, b = (L.sha256_of(r[key].replace("{case}", row[r["case_col"]])) for key in ("a", "b"))
        n += 1 if a == b == row[r["sha_col"]] else 0
    return n


def op_file_sha_match(r, ctx):
    """Number of pairs [file, JSON pointer] for which the SHA-256 of the file equals the value at that pointer of the JSON record `record`
    (e.g. the Fig. 4 trace files against the source hashes recorded for a simulation run)."""
    rec = L.read_json(r["record"])
    return sum(1 for name, pointer in r["pairs"] if L.sha256_of(name) == L.json_pointer(rec, pointer))


def op_mem_words_match(r, ctx):
    """Number of parameter files of the map at `pointer` of the JSON record `record` (file name -> SHA-256 of its words) whose words, read
    from folder `dir`, have that SHA-256. Words: lines with // comments removed, stripped, lower case, non-empty, joined by newlines."""
    n = 0
    for name, digest in L.json_pointer(L.read_json(r["record"]), r["pointer"]).items():
        text = L.read_text("%s/%s" % (r["dir"], name))
        words = [w for w in (re.sub(r"//.*$", "", ln).strip().lower() for ln in text.splitlines()) if w]
        n += 1 if hashlib.sha256(("\n".join(words) + "\n").encode("ascii")).hexdigest() == digest else 0
    return n


def op_paired_fcs(r, ctx):
    """Packet-level agreement of the board FCS flags with the RTL simulation on the batches that both ran, as 'agreeing/compared'. The RTL rows of
    a case (vars rtl), in the order of the packet number of packet_id, are the board packet indices 0, 1, ... of that case (vars board, columns
    case_id, packet_index, fcs_ok). PS campaign exports store the case as a point and batch and include the full sweep."""
    rtl: Dict[str, List[tuple]] = {}
    for x in L.read_csv(r["vars"]["rtl"]["file"]):
        rtl.setdefault(x["case"], []).append((int(x["packet_id"].rsplit(":", 1)[1]), {"True": 1, "False": 0}[x["fcs_pass"]]))
    board: Dict[tuple, int] = {}
    source = r["vars"]["board"]
    is_ps_export = source.get("schema") == "ps-flags"
    for x in L.read_csv(source["file"]):
        if is_ps_export:
            case = "%s_b%03d" % (x["point"], int(x["batch"]))
            if case not in rtl:
                continue
            key = (case, int(x["packet_ordinal"]))
        else:
            key = (x["case_id"], int(x["packet_index"]))
        if key in board:
            raise ValueError("board packet %r listed twice" % (key,))
        board[key] = int(x["fcs_ok"])
    agree = n = 0
    for case, packets in sorted(rtl.items()):
        if len({p for p, _ in packets}) != len(packets):
            raise ValueError("RTL packet of case %s listed twice" % case)
        for i, (_, ok) in enumerate(sorted(packets)):
            if (case, i) not in board:
                raise LookupError("no board packet %d of case %s" % (i, case))
            agree += 1 if board[(case, i)] == ok else 0
            n += 1
    if n != len(board):
        raise ValueError("%d RTL packets, %d board packets" % (n, len(board)))
    return "%d/%d" % (agree, n)


def op_schedule_trace(r, ctx):
    """Concurrency of the RTL schedule trace (Fig. 4 data): 'max_running' = most jobs executing in one cycle (ones of the hex mask
    `running`); 'max_frames' = most different frame tags among the jobs reserved in one cycle (hex mask `active`, columns tag0..tag8)."""
    key = ("trace", r["file"])
    if key not in _BOOT:
        run = frames = 0
        for x in L.read_csv(r["file"]):
            run = max(run, bin(int(x["running"], 16)).count("1"))
            act = int(x["active"], 16)
            frames = max(frames, len({x["tag%d" % k] for k in range(9) if (act >> k) & 1}))
        _BOOT[key] = {"max_running": run, "max_frames": frames}
    return _BOOT[key][r["which"]]


def _macro_from(r):
    file, method = r.get("file", "nmse_by_snr.csv"), r.get("method") or L.NMSE_METHODS.get(r["key"], r.get("key"))
    curve = L.nmse_curve_file(file, method)
    snrs = sorted(s for s in curve if s <= float(r.get("snr_max", 1e9)) and s >= float(r.get("snr_min", -1e9)))
    return L.db_mean_linear([curve[s] for s in snrs])


def op_nmse_macro(r, ctx):
    """Equal-weight mean of the per-SNR linear NMSE values of one estimator, in dB (snr_min / snr_max select a band)."""
    return _macro_from(r)


def op_nmse_at(r, ctx):
    file, method = r.get("file", "nmse_by_snr.csv"), r.get("method") or L.NMSE_METHODS.get(r["key"], r.get("key"))
    return L.nmse_curve_file(file, method)[float(r["snr_db"])]


def op_nmse_max_over(r, ctx):
    return max(v for k in r["keys"] for s, v in L.nmse_curve(k).items() if s >= float(r["snr_min"]))


def op_snr_equiv(r, ctx):
    """SNR at which curve `key` reaches the NMSE that curve `ref_key` has at snr_db."""
    target = L.nmse_curve(r["ref_key"])[float(r["snr_db"])]
    return L.interp_snr_equiv(L.nmse_curve(r["key"]), target)


def op_expr(r, ctx):
    names = {k: ctx(v) for k, v in r.get("refs", {}).items()}
    return L.safe_eval(r["expr"], names)


def op_per_gain50(r, ctx):
    return L.snr_gain_50(int(r["mcs"]), r["comparator"])


_BOOT: Dict[Any, Any] = {}
_PKT_METHODS = {"binary_cpp": "rgbrn", "original_openwifi": "openwifi", "ls": "ls"}


def _outcome_table():
    """{(mcs, snr_db, method): {channel index: packet_error}}. The channel index is the number at the end of the waveform id; waveform i of every
    SNR point of both MCS replays the same channel realization i (Sec. VI-A: the same 200 channels at every SNR point)."""
    if "tab" not in _BOOT:
        tab: Dict[tuple, Dict[int, int]] = {}
        for r in L.read_csv("per_packet_outcomes.csv"):
            if r["method"] in _PKT_METHODS:
                key = (int(r["mcs"]), float(r["snr_db"]), _PKT_METHODS[r["method"]])
                tab.setdefault(key, {})[int(r["waveform_id"].rsplit("_", 1)[1])] = int(r["packet_error"])
        _BOOT["tab"] = tab
    return _BOOT["tab"]


def _per_gain_bootstrap(draws: int):
    """Paired channel bootstrap of the SNR gain of RG-BRN at 50 % PER (Sec. VI-C): per MCS the 200 channel ids are resampled with replacement
    once per draw, the same ids for every SNR point and estimator; every PER curve is recomputed on the grid 0-20 dB (MCS3) / 0-30 dB (MCS7);
    the first downward 50 % crossing is interpolated linearly in PER; gain = comparator minus RG-BRN; 95 % percentile interval. Seed 20261125."""
    key = ("gain", draws)
    if key in _BOOT:
        return _BOOT[key]
    import numpy as np
    tab = _outcome_table()

    def cross(snr, per, level=0.5):
        out = np.full(per.shape[0], np.nan)
        done = np.zeros(per.shape[0], bool)
        for i in range(len(snr) - 1):
            hit = (~done) & (per[:, i] > level) & (per[:, i + 1] <= level)
            den = np.where(per[:, i] == per[:, i + 1], 1.0, per[:, i] - per[:, i + 1])
            out[hit] = (snr[i] + (per[:, i] - level) / den * (snr[i + 1] - snr[i]))[hit]
            done |= hit
        return out

    rng = np.random.default_rng(20261125)
    res = {}
    for mcs, lim in ((3, 20.0), (7, 30.0)):
        mats = {}
        for m in ("rgbrn", "openwifi", "ls"):
            snr = sorted({s for (c, s, mm) in tab if c == mcs and mm == m and s <= lim})
            ids = sorted(tab[(mcs, snr[0], m)])
            if len(ids) != 200 or any(sorted(tab[(mcs, s, m)]) != ids for s in snr):
                raise ValueError("per-packet outcomes of MCS%d %s are not 200 paired channels at every SNR point" % (mcs, m))
            mats[m] = (np.array(snr), np.array([[tab[(mcs, s, m)][c] for s in snr] for c in ids], float))
        gains: Dict[str, list] = {"openwifi": [], "ls": []}
        left = draws
        while left:
            n = min(20000, left)
            left -= n
            idx = rng.integers(0, 200, (n, 200))
            cnt = np.bincount((idx + 200 * np.arange(n)[:, None]).ravel(), minlength=200 * n).reshape(n, 200).astype(float)
            xs = {m: cross(s, cnt @ e / 200.0) for m, (s, e) in mats.items()}
            for ref in gains:
                gains[ref].append(xs[ref] - xs["rgbrn"])
        for ref in gains:
            g = np.concatenate(gains[ref])
            ok = np.isfinite(g)
            lo, hi = np.percentile(g[ok], [2.5, 97.5])
            res[(mcs, ref)] = {"lo": float(lo), "hi": float(hi), "missing": int((~ok).sum())}
    _BOOT[key] = res
    return res


def op_per_gain_ci(r, ctx):
    return _per_gain_bootstrap(int(r.get("draws", 1000000)))[(int(r["mcs"]), r["comparator"])][r["which"]]


def op_per_pooled_ci(r, ctx):
    """95 % interval of the pooled packet-error reduction of RG-BRN over the five waterfall points: bootstrap over the 200 channels (one cluster
    holds the packets of one channel at every point of both MCS), 10^6 resamples (numpy default_rng(1), 50 chunks of 20,000), percentile
    interval, in percent."""
    key = ("pooled", r["comparator"])
    if key not in _BOOT:
        import numpy as np
        tab = _outcome_table()
        M = np.zeros((200, 2))
        for mcs, snr in L.WATERFALL:
            for j, m in enumerate(("rgbrn", r["comparator"])):
                for c, e in tab[(mcs, snr, m)].items():
                    M[c, j] += e
        rng = np.random.default_rng(1)
        parts = []
        for _ in range(50):                     # chunked to keep the memory below 0.2 GB
            t = M[rng.integers(0, 200, size=(20000, 200))].sum(1)
            parts.append(100.0 * (1 - t[:, 0] / t[:, 1]))
        red = np.concatenate(parts)
        _BOOT[key] = {"lo": float(np.percentile(red, 2.5)), "hi": float(np.percentile(red, 97.5)),
                      "point": float(100.0 * (1 - M[:, 0].sum() / M[:, 1].sum()))}
    return _BOOT[key][r["which"]]


def op_board_cluster_ci(r, ctx):
    """95 % interval of the error reduction of the mixture weights in the A-F board campaign: bootstrap over the clusters (profile, packet index),
    which share a channel across SNR points and MCS (1,200 clusters, 20,000 resamples, seed 20261125, percentile interval), in percent."""
    key = ("board_af", r["file"])
    if key not in _BOOT:
        import numpy as np
        cl: Dict[tuple, List[int]] = {}
        for x in L.read_csv(r["file"]):
            c = cl.setdefault((x["point"][0], int(x["packet_index"])), [0, 0])
            c[0] += 1 - int(x["v3_ok"])
            c[1] += 1 - int(x["mixed_ok"])
        M = np.array([cl[k] for k in sorted(cl)], float)
        n = len(M)
        rng = np.random.default_rng(20261125)
        idx = rng.integers(0, n, size=(20000, n))
        red = 100.0 * (1.0 - M[:, 1][idx].sum(1) / M[:, 0][idx].sum(1))
        _BOOT[key] = {"lo": float(np.percentile(red, 2.5)), "hi": float(np.percentile(red, 97.5)), "clusters": n,
                      "point": float(100.0 * (1.0 - M[:, 1].sum() / M[:, 0].sum()))}
    return _BOOT[key][r["which"]]


def _row_values(r):
    rows = L.select(L.read_csv(r["file"]), r.get("where", {}))
    return [L.safe_eval(r["expr"], {k: float(v) for k, v in x.items() if _isfloat(v)}) for x in rows]


def op_csv_count_expr(r, ctx):
    """Number of selected rows whose expression over the columns is <= max."""
    return sum(1 for v in _row_values(r) if v <= float(r["max"]))


def op_csv_spare(r, ctx):
    """Smallest margin max - value over the selected rows whose expression is <= max (spare cycles of the configurations that meet a bound)."""
    vals = [v for v in _row_values(r) if v <= float(r["max"])]
    if not vals:
        raise LookupError("no row meets the bound %s" % r["max"])
    return float(r["max"]) - max(vals)


def op_phase_stress_lead(r, ctx):
    """Extreme per-SNR lead of the phase-consistent 1-bit body over FP32 at 60 degrees, from seed means in dB."""
    rows = L.select(L.read_csv(r["file"]), {"phase_deg": 60})
    binary = L.select(rows, {"variant": "binary_gated_pc"})
    fp32 = L.select(rows, {"variant": "fp32_gated_pc"})
    if len(binary) != 3 or len(fp32) != 2:
        raise ValueError("60-degree stress must contain three 1-bit and two FP32 seeds")
    leads = []
    for snr in range(0, 41, 5):
        col = f"nmse_db_snr{snr}"
        means = [math.fsum(float(row[col]) for row in group) / len(group) for group in (fp32, binary)]
        leads.append(means[0] - means[1])
    return {"min": min, "max": max}[r["which"]](leads)


def op_ce_words(r, ctx):
    """Classes of the channel-memory words of the six board read-back cases, counted from the recorded RTL streams (new_lts.txt: 10 packets of
    128 words; words 0-63 early LS, words 64-127 the refined window): refined lit tones (the 52 bins of the lit-tone mask, non-zero), edge tones
    (bins 27, 28, 36, 37), null bins (DC and guard, zero), early LS words."""
    mask = "1111111111111111111111111100000000000111111111111111111111111110"
    lit = {k for k in range(64) if mask[63 - k] == "1"}
    edge = {27, 28, 36, 37}
    n = {"early": 0, "lit_nonzero": 0, "edge_nonzero": 0, "null_zero": 0, "total": 0, "packets": 0}
    for case in r["cases"]:
        rows = [ln.split() for ln in L.read_text("%s/%s/new_lts.txt" % (r["dir"], case)).splitlines() if ln.strip()]
        if len(rows) != 1280:
            raise ValueError("%s: %d words, expected 1280" % (case, len(rows)))
        for p in range(10):
            n["packets"] += 1
            wb = rows[128 * p + 64:128 * p + 128]
            n["early"] += 64
            n["total"] += 128
            for k in range(64):
                v = (int(wb[k][1]), int(wb[k][2]))
                if k in lit:
                    n["lit_nonzero"] += v != (0, 0)
                elif k in edge:
                    n["edge_nonzero"] += v != (0, 0)
                else:
                    n["null_zero"] += v == (0, 0)
    return n[r["which"]]


def op_pooled_errors(r, ctx):
    if r.get("points") == "all":
        return sum(x["err"] for x in L.per_rows_all() if x["method"] == r["method"] and (x["mcs"], x["snr_db"]) in
                   {(int(v["mcs"]), float(v["snr_db"])) for v in L.read_csv("per_cpp_methods.csv")})
    return L.pooled_errors(r["method"])


def op_mcnemar_p(r, ctx):
    return L.mcnemar(int(r["mcs"]), float(r["snr_db"]), r["ref"])[3]


def op_mcnemar_count(r, ctx):
    """Number of waterfall points whose paired McNemar p-value is below `threshold`."""
    return sum(1 for m, s in L.WATERFALL if L.mcnemar(m, s, r["ref"])[3] < float(r["threshold"]))


def op_mcnemar_pooled(r, ctx):
    """Discordant counts (b: RG-BRN errs alone, c: comparator errs alone) summed over the five waterfall points; `which` = b | c | n | p."""
    n = b = c = 0
    for m, s in L.WATERFALL:
        nn, bb, cc, _ = L.mcnemar(m, s, r["ref"])
        n, b, c = n + nn, b + bb, c + cc
    return {"n": n, "b": b, "c": c, "p": L.binom_two_sided_p(b, c)}[r["which"]]


def op_per_waterfall_count(r, ctx):
    """Number of measured points at which the openwifi receiver estimator's PER lies in (0.1, 0.9): the a-priori waterfall rule of the PER section."""
    return sum(1 for x in L.read_csv("per_cpp_methods.csv") if x["method"] == "original_openwifi" and 0.1 < float(x["per"]) < 0.9)


def op_holm_p_max(r, ctx):
    """Largest Holm-adjusted p-value (over the ten waterfall tests) among the named points."""
    return max(L.holm_waterfall(int(m), float(s), r["ref"]) for m, s in r["points"])


def op_holm_count(r, ctx):
    """Number of waterfall points whose Holm-adjusted p-value (over the ten waterfall tests) is below `threshold`."""
    return sum(1 for m, s in L.WATERFALL if L.holm_waterfall(m, s, r["ref"]) < float(r["threshold"]))


def op_waterfall_snr(r, ctx):
    """Over the complete PER tables: the SNR points of one MCS where the openwifi receiver estimator's PER lies in (0.1, 0.9)
    (the rule of the PER section); which = min | max | count."""
    snr = sorted(x["snr_db"] for x in L.per_rows_all() if x["method"] == "openwifi" and x["mcs"] == int(r["mcs"]) and 0.1 < x["per"] < 0.9)
    return {"min": min, "max": max, "count": len}[r["which"]](snr)


def op_wilson_maxdiff(r, ctx):
    d = 0.0
    for row in L.read_csv(r["file"]):
        lo, hi = L.wilson(int(float(row[r["k_col"]])), int(float(row[r["n_col"]])))
        d = max(d, abs(lo - float(row[r["lo_col"]])), abs(hi - float(row[r["hi_col"]])))
    return d


def op_per_tables_mismatch(r, ctx):
    """Rows of per_cpp_methods.csv that differ from the full MCS3/MCS7 tables (count of mismatching rows)."""
    full = {(x["mcs"], x["snr_db"], x["method"]): x for x in L.per_rows_all()}
    bad = 0
    for row in L.read_csv("per_cpp_methods.csv"):
        m = {"binary_cpp": "rgbrn", "original_openwifi": "openwifi"}.get(row["method"], row["method"])
        o = full.get((int(row["mcs"]), float(row["snr_db"]), m))
        if (o is None or o["packets"] != int(row["packets"]) or o["err"] != int(row["errors"])
                or abs(o["lo"] - float(row["wilson95_low"])) > 1e-12 or abs(o["hi"] - float(row["wilson95_high"])) > 1e-12):
            bad += 1
    return bad


def op_outcomes_mismatch(r, ctx):
    """(mcs, snr, method) groups whose per-packet error count differs from the summary tables."""
    cnt: Dict[tuple, List[int]] = {}
    for row in L.read_csv("per_packet_outcomes.csv"):
        k = (int(row["mcs"]), float(row["snr_db"]), row["method"])
        c = cnt.setdefault(k, [0, 0])
        c[0] += 1
        c[1] += int(row["packet_error"])
    bad = 0
    for row in L.read_csv("per_cpp_methods.csv"):
        k = (int(row["mcs"]), float(row["snr_db"]), row["method"])
        if cnt.get(k) != [int(row["packets"]), int(row["errors"])]:
            bad += 1
    return bad


def op_const_sum(r, ctx):
    return sum(float(v) for v in r["terms"])


OPS: Dict[str, Callable] = {
    "json": op_json, "json_expr": op_json_expr, "csv_cell": op_csv_cell, "csv_count": op_csv_count, "csv_sum": op_csv_sum, "csv_max": op_csv_max,
    "csv_expr": op_csv_expr, "csv_agg": op_csv_agg, "csv_pair_count": op_csv_pair_count, "text_regex": op_text_regex,
    "nmse_macro": op_nmse_macro, "nmse_at": op_nmse_at, "nmse_max_over": op_nmse_max_over, "snr_equiv": op_snr_equiv, "expr": op_expr,
    "per_gain50": op_per_gain50, "per_gain_ci": op_per_gain_ci, "per_pooled_ci": op_per_pooled_ci,
    "board_cluster_ci": op_board_cluster_ci, "ce_words": op_ce_words, "csv_count_expr": op_csv_count_expr, "csv_spare": op_csv_spare,
    "phase_stress_lead": op_phase_stress_lead,
    "pooled_errors": op_pooled_errors, "mcnemar_p": op_mcnemar_p,
    "mcnemar_count": op_mcnemar_count, "mcnemar_pooled": op_mcnemar_pooled, "holm_p_max": op_holm_p_max, "per_waterfall_count": op_per_waterfall_count, "wilson_maxdiff": op_wilson_maxdiff,
    "per_tables_mismatch": op_per_tables_mismatch, "outcomes_mismatch": op_outcomes_mismatch, "const_sum": op_const_sum,
    "sv_struct_bits": op_sv_struct_bits, "csv_count_equal": op_csv_count_equal, "schedule_trace": op_schedule_trace,
    "holm_count": op_holm_count, "waterfall_snr": op_waterfall_snr,
    "record_files_identical": op_record_files_identical, "paired_fcs": op_paired_fcs,
    "file_sha_match": op_file_sha_match, "mem_words_match": op_mem_words_match,
}


# --------------------------------------------------------------------------------------------
# evaluation
# --------------------------------------------------------------------------------------------
def _have(pkg: str) -> bool:
    try:
        __import__(pkg)
        return True
    except ImportError:
        return False


class Checker:
    def __init__(self, doc: dict):
        self.items = {n["id"]: n for n in doc["numbers"]}
        if len(self.items) != len(doc["numbers"]):
            dup = [k for k, v in Counter(n["id"] for n in doc["numbers"]).items() if v > 1]
            raise SystemExit("duplicate ids in paper_numbers.json: %s" % ", ".join(dup))
        self.cache: Dict[str, Any] = {}
        self.stack: List[str] = []

    def recompute(self, nid: str) -> Any:
        if nid in self.cache:
            return self.cache[nid]
        if nid in self.stack:
            raise RuntimeError("circular reference: %s" % " -> ".join(self.stack + [nid]))
        if nid not in self.items:
            raise KeyError("unknown id %s" % nid)
        self.stack.append(nid)
        try:
            rec = self.items[nid]["recipe"]
            fn = OPS.get(rec["op"])
            if fn is None:
                raise KeyError("unknown op %r" % rec["op"])
            val = fn(rec, self.recompute)
        finally:
            self.stack.pop()
        self.cache[nid] = val
        return val

    def verdict(self, nid: str) -> dict:
        n = self.items[nid]
        out = {"id": nid, "paper": n["value"], "decimals": n.get("decimals"), "unit": n.get("unit", ""), "cmp": n.get("cmp", "eq"),
               "where": n.get("paper", "")}
        missing = [p for p in n.get("needs", []) if not _have(p)]
        if missing:
            out.update(status="SKIP", got=None, message="needs %s" % ", ".join(missing))
            return out
        try:
            got = self.recompute(nid)
        except Exception as exc:  # a broken recipe or a missing file is a failure, not a crash
            out.update(status="ERROR", got=None, message="%s: %s" % (type(exc).__name__, exc))
            return out
        out["got"] = got
        want = n["value"]
        cmp_ = n.get("cmp", "eq")
        if isinstance(want, str):
            ok = str(got) == want
        elif cmp_ == "eq":
            dec = n.get("decimals", 0)
            tol = 0.5 * 10 ** (-dec) + 1e-9 * max(1.0, abs(want))
            ok = abs(float(got) - float(want)) <= tol and _rounds_to(float(got), float(want), dec)
        elif cmp_ == "lt":
            ok = float(got) < float(want)
        elif cmp_ == "le":
            ok = float(got) <= float(want)
        elif cmp_ == "gt":
            ok = float(got) > float(want)
        elif cmp_ == "ge":
            ok = float(got) >= float(want)
        elif cmp_ == "abs_le":
            ok = abs(float(got)) <= float(want)
        elif cmp_ == "approx":
            ok = abs(float(got) - float(want)) <= float(n["tol"]) + 1e-9 * max(1.0, abs(float(want)))
        else:
            raise SystemExit("unknown cmp %r in %s" % (cmp_, nid))
        out["status"] = "ok" if ok else "MISMATCH"
        return out


def _rounds_to(got: float, want: float, dec: int) -> bool:
    """The recomputed value must round (half away from zero) to the printed value."""
    return abs(float(L.round_half_up(got, dec)) - want) <= 10 ** (-dec) * 1e-6 + 1e-12


def check_sums(data_dir: Path) -> int:
    sums = data_dir / "SHA256SUMS.txt"
    bad = 0
    listed = set()
    for ln in sums.read_text(encoding="utf-8").splitlines():
        if not ln.strip():
            continue
        h, name = ln.split("  ", 1)
        listed.add(name)
        p = data_dir / name
        if not p.is_file():
            print("MISSING %s" % name)
            bad += 1
            continue
        if hashlib.sha256(p.read_bytes()).hexdigest() != h:
            print("CHANGED %s" % name)
            bad += 1
    extra = sorted(p.relative_to(data_dir).as_posix() for p in data_dir.rglob("*")
                   if p.is_file() and p.name not in ("SHA256SUMS.txt", ".gitkeep") and p.relative_to(data_dir).as_posix() not in listed)
    for e in extra:
        print("UNLISTED %s" % e)
    print("SHA256SUMS: %d files listed, %d mismatched/missing, %d unlisted" % (len(listed), bad, len(extra)))
    return bad + len(extra)


def write_sums(data_dir: Path) -> int:
    """Regenerate data/SHA256SUMS.txt (after a data refresh); sorted, LF, 'sha256  relative/path'."""
    files = sorted(p for p in data_dir.rglob("*") if p.is_file() and p.name not in ("SHA256SUMS.txt", ".gitkeep"))
    lines = ["%s  %s" % (hashlib.sha256(p.read_bytes()).hexdigest(), p.relative_to(data_dir).as_posix()) for p in files]
    (data_dir / "SHA256SUMS.txt").write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
    print("wrote %s (%d files)" % (data_dir / "SHA256SUMS.txt", len(lines)))
    return 0


def check_mirrors(doc: dict) -> int:
    """The data files that are copies of recorded experiment results must hold the same rows: for every key column the source and the copy
    share, row by row. A mirror can retain a declared subset of the source rows and omit directory pointers."""
    bad = n = 0
    for m in doc.get("mirrors", []):
        a, b = L.data_path(m["data"]), L.data_path(m["source"])
        if not b.is_file():
            print("mirror    %s: source %s not present, not compared" % (m["data"], m["source"]))
            continue
        n += 1
        ra = L.read_csv(m["data"])
        rb = L.select(L.read_csv(m["source"]), m.get("source_where", {}))
        cols = [k for k in ra[0] if k in rb[0] and k not in ("sim_dir", "synth_dir")] if ra and rb else []
        if len(ra) != len(rb) or not cols or any(x[k] != y[k] for x, y in zip(ra, rb) for k in cols):
            print("DIFFERENT %s differs from %s" % (m["data"], m["source"]))
            bad += 1
    if n:
        print("mirrors: %d data files compared with their experiment records, %d differ" % (n, bad))
    return bad


def coverage(doc: dict) -> None:
    items = [n for n in doc["numbers"] if n.get("cmp") != "helper"]
    print("%d numbers (+ %d helper values)" % (len(items), len(doc["numbers"]) - len(items)))
    places: Counter = Counter()
    files: Counter = Counter()
    for n in items:
        for p in str(n.get("paper", "")).split(";"):
            places[p.strip().split(" (")[0]] += 1
        rec = n["recipe"]
        fs = [rec["file"]] if "file" in rec else [v["file"] for v in rec.get("vars", {}).values()]
        if not fs:
            fs = ["(derived from other entries)"]
        for f in fs:
            files[f] += 1
    print("\nby manuscript place:")
    for k, v in sorted(places.items(), key=lambda kv: (-kv[1], kv[0])):
        print("  %4d  %s" % (v, k))
    print("\nby data file:")
    for k, v in sorted(files.items(), key=lambda kv: (-kv[1], kv[0])):
        print("  %4d  %s" % (v, k))
    nb = doc.get("not_backed", [])
    print("\nprinted numbers that no tracked file backs: %d" % len(nb))


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Recompute the numbers printed in the paper from the tracked repository files.")
    ap.add_argument("--write-sums", action="store_true", help="regenerate data/SHA256SUMS.txt and exit (after refreshing data files)")
    ap.add_argument("--numbers", type=Path, default=NUMBERS)
    ap.add_argument("--data-dir", type=Path, default=None, help="data directory (default: 7_paper_results/data)")
    ap.add_argument("--only", action="append", help="check only ids that start with this prefix (repeatable)")
    ap.add_argument("--sums", action="store_true", help="verify data/SHA256SUMS.txt before checking")
    ap.add_argument("--list", action="store_true", help="list the numbers and their sources, then exit")
    ap.add_argument("--coverage", action="store_true", help="count the numbers per manuscript place and per data file, then exit")
    ap.add_argument("--strict", action="store_true", help="a SKIP (missing package) counts as a failure")
    ap.add_argument("--verbose", action="store_true", help="print every number (default: failures and the summary)")
    ap.add_argument("--json", type=Path, help="write the full verdict list as JSON")
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    if a.data_dir:
        L.DATA = a.data_dir.resolve()
    if a.write_sums:
        return write_sums(L.DATA)
    doc = json.loads(a.numbers.read_text(encoding="utf-8"))
    # entries with cmp == "helper" are intermediate full-precision values that other numbers refer to; they are not paper numbers
    ids = [n["id"] for n in doc["numbers"] if n.get("cmp") != "helper" and (not a.only or any(n["id"].startswith(p) for p in a.only))]
    if a.coverage:
        coverage(doc)
        return 0
    if a.list:
        for i in ids:
            n = next(x for x in doc["numbers"] if x["id"] == i)
            print("%-40s %-12s %-6s %-34s %s" % (i, n["value"], n.get("unit", ""), n.get("paper", ""), n.get("source", "")))
        return 0
    rc = 0
    if a.sums:
        rc |= 1 if check_sums(L.DATA) else 0
    if not a.only:
        rc |= 1 if check_mirrors(doc) else 0
    chk = Checker(doc)
    res = [chk.verdict(i) for i in ids]
    for v in res:
        if a.verbose or v["status"] != "ok":
            got = v["got"]
            gs = ("%.6g" % got) if isinstance(got, (int, float)) else repr(got)
            print("%-9s %-40s paper %-12s data %-14s %s" % (v["status"], v["id"], v["paper"], gs, v.get("message", "")))
    nbad = sum(1 for v in res if v["status"] in ("MISMATCH", "ERROR"))
    nskip = sum(1 for v in res if v["status"] == "SKIP")
    ok = sum(1 for v in res if v["status"] == "ok")
    print("check_numbers: %d numbers, %d ok, %d failed%s" % (len(res), ok, nbad, (", %d skipped (package missing)" % nskip) if nskip else ""))
    outside = sorted(f for f in L.FILES_READ if not f.startswith("7_paper_results/data/"))
    print("files read outside data/: %d (%s)" % (len(outside), ", ".join(sorted({f.split("/")[1] if "/" in f else f for f in outside}))))
    kd = doc.get("known_discrepancies", [])
    print("known discrepancies between the manuscript text and the data: %d" % len(kd))
    for d in kd:
        print("  - %s: text says %s, data say %s (%s)" % (d["id"], d["text"], d["data"], d["fix"]))
    for d in doc.get("wording_notes", []):
        print("note on wording: %s: %s" % (d["id"], d["note"]))
    nb = doc.get("not_backed", [])
    if nb:
        print("printed numbers that no tracked file backs (listed in paper_numbers.json, not checked): %d" % len(nb))
        for d in nb:
            print("  - %s (%s): %s" % (d["value"], d["paper"], d["reason"]))
    if a.json:
        a.json.write_text(json.dumps({"results": res, "known_discrepancies": kd, "files_read": sorted(L.FILES_READ)}, indent=1, default=str) + "\n",
                          encoding="utf-8")
    return 1 if (nbad or rc or (a.strict and nskip)) else 0


if __name__ == "__main__":
    sys.exit(main())
