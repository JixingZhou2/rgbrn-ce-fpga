#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""extract_impl_numbers.py - Vivado implementation reports -> CSV (numbers only).

Vivado utilization, timing-summary and power reports start with lines that name the host, the
user's directories (the "Command" line) and the date.  Those reports must not be published.  This
tool reads the reports of a finished build, keeps only the numbers and a few neutral meta items
(tool version, device, design state), and writes them as CSV; host, command, date and path lines
are never read into the output, and the output is refused if a drive-letter path still shows up.

Recognised reports (by content, not by file name)
    report_utilization                     flat tables: CLB logic, BLOCKRAM, ARITHMETIC, I/O, primitives, ...
    report_utilization -hierarchical       instance table (--hier-depth levels, default 2)
    report_timing_summary                  design timing summary, clock summary, intra/inter clock tables
    report_power                           summary, on-chip components, power supply, hierarchy

Usage
    python -B extract_impl_numbers.py REPORT_OR_DIR... --out impl_numbers.csv
                  [--summary impl_summary.csv] [--label NAME] [--hier-depth N] [--json FILE] [--quiet]

    REPORT_OR_DIR   report files, or directories searched (not recursively) for *.rpt / *.rpt.txt / *.txt
                    files that look like one of the report kinds above
    --out           long CSV: source,kind,section,item,metric,value   (one row per number)
    --summary       one-row CSV with the headline numbers (LUT, FF, DSP48E2, RAMB36, RAMB18, WNS, WHS,
                    power, and the WNS of every clock domain as wns_clk_<MHz>mhz_ns)
    --label         value of the "label" column of the summary row (default: the directory name)
    --json          the summary row as JSON

Exit codes: 0 ok, 2 usage / no recognisable report / output refused.
Python 3.9+, standard library only.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import re
import sys
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

KINDS = ("utilization", "utilization_hier", "timing", "power")
MAX_REPORT_BYTES = 64 * 1024 * 1024
NO_VALUE = {"", "-", "_", "NA", "---", "Unspecified", "Unspecified*"}
RENAME = {"util": "util_percent", "utilization": "util_percent", "power_w": "power_w"}
DRIVE_PATH = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z]:[\\/]")


class ReportError(Exception):
    pass


# ------------------------------------------------------------------------------------------
# classification and meta
# ------------------------------------------------------------------------------------------
def classify(text: str) -> Optional[str]:
    head = text[:6000]
    if "Utilization Design Information" in head:
        return "utilization_hier" if "Utilization by Hierarchy" in head else "utilization"
    if "Timing Summary Report" in head:
        return "timing"
    if re.search(r"^Power Report\s*$", head, re.M):
        return "power"
    return None


def read_text(path: Path) -> str:
    if path.stat().st_size > MAX_REPORT_BYTES:
        raise ReportError("%s: larger than %d bytes" % (path.name, MAX_REPORT_BYTES))
    return path.read_bytes().decode("utf-8", errors="replace")


def meta_items(lines: Sequence[str]) -> List[Tuple[str, str]]:
    """Neutral meta data only; the Host, Command and Date lines are skipped on purpose."""
    out: List[Tuple[str, str]] = []
    for ln in lines[:40]:
        m = re.match(r"^\|\s*(Tool Version|Device|Design State|Speed File)\s*:\s*(.*?)\s*$", ln)
        if not m:
            continue
        key, val = m.group(1), m.group(2)
        if key == "Tool Version":
            v = re.search(r"Vivado v\.[\d.]+ \([^)]*\) Build \d+", val)
            out.append(("tool_version", v.group(0) if v else "Vivado"))
        elif key == "Design State":
            out.append(("design_state", val))
        elif key == "Device":
            out.append(("device", val))
        elif key == "Speed File":
            out.append(("speed_grade", val.split()[0] if val.split() else val))
    return out


# ------------------------------------------------------------------------------------------
# '+---+' bordered tables (utilization, power)
# ------------------------------------------------------------------------------------------
def _cells(line: str) -> List[str]:
    parts = line.rstrip("\n").split("|")
    return parts[1:-1] if len(parts) >= 3 else []


def _is_border(line: str) -> bool:
    return line.startswith("+-") and set(line.strip()) <= set("+-")


def _depth(raw_cell: str) -> int:
    lead = len(raw_cell) - len(raw_cell.lstrip(" "))
    return max(0, (lead - 1) // 2)


def _key(header: str) -> str:
    k = re.sub(r"[^a-z0-9]+", "_", header.strip().lower()).strip("_")
    return RENAME.get(k, k)


def _section_titles(lines: Sequence[str]) -> Dict[int, str]:
    """Line index of a table border -> title of the closest preceding numbered section."""
    titles: Dict[int, str] = {}
    current = ""
    for i, ln in enumerate(lines):
        if i + 1 < len(lines) and re.match(r"^\d+(\.\d+)*\.?\s+\S", ln) and re.match(r"^-{3,}\s*$", lines[i + 1]):
            current = re.sub(r"^\d+(\.\d+)*\.?\s+", "", ln).strip()
        if _is_border(ln):
            titles[i] = current
    return titles


def parse_bordered(lines: Sequence[str]) -> List[dict]:
    """All '+---+' tables: {'section', 'header' (list or None), 'rows': [[raw cells]]}."""
    titles = _section_titles(lines)
    tables: List[dict] = []
    i, n = 0, len(lines)
    while i < n:
        if not _is_border(lines[i]):
            i += 1
            continue
        start = i
        groups: List[List[List[str]]] = [[]]
        i += 1
        while i < n and (_is_border(lines[i]) or lines[i].startswith("|")):
            if _is_border(lines[i]):
                groups.append([])
            else:
                groups[-1].append(_cells(lines[i]))
            i += 1
        groups = [g for g in groups if g]
        if not groups:
            continue
        if len(groups) >= 2 and len(groups[0]) == 1:
            tables.append({"section": titles.get(start, ""), "header": [c.strip() for c in groups[0][0]],
                           "rows": [r for g in groups[1:] for r in g]})
        else:
            tables.append({"section": titles.get(start, ""), "header": None,
                           "rows": [r for g in groups for r in g]})
    return tables


def _clean_value(v: str) -> Optional[str]:
    v = v.strip()
    return None if v in NO_VALUE else v


def bordered_rows(kind: str, lines: Sequence[str], hier_depth: int) -> List[Tuple[str, str, str, str]]:
    """-> list of (section, item, metric, value)."""
    out: List[Tuple[str, str, str, str]] = []
    for tab in parse_bordered(lines):
        hdr, rows, section = tab["header"], tab["rows"], tab["section"]
        if hdr is None:
            # key/value table (power summary): first cell is the name
            for r in rows:
                if len(r) < 2:
                    continue
                name = r[0].strip()
                val = _clean_value(r[1])
                if name and val is not None:
                    out.append((section, name, "value", val))
            continue
        keys = [_key(h) for h in hdr]
        if len(keys) < 2 or keys[0] == "total":   # 'Summary of Registers by Type' has no item column
            continue
        hierarchical = keys[0] in ("instance", "name")
        stack: List[str] = []
        for r in rows:
            if len(r) != len(hdr) or not r[0].strip():
                continue
            name = r[0].strip()
            depth = _depth(r[0])
            stack = stack[:depth] + [name]
            if hierarchical and depth > hier_depth:
                continue
            item = "/".join(stack) if hierarchical else " > ".join(stack)
            for k, cell in zip(keys[1:], r[1:]):
                val = _clean_value(cell)
                if val is None:
                    continue
                # numbers (also '<0.001' of the power report) and the two descriptive columns only
                if k in ("module", "functional_category") or re.fullmatch(r"[<>]?-?\d+(\.\d+)?", val):
                    out.append((section, item, k, val))
    return out


# ------------------------------------------------------------------------------------------
# plain-text timing tables
# ------------------------------------------------------------------------------------------
TIMING_SECTIONS = ("Design Timing Summary", "Clock Summary", "Intra Clock Table", "Inter Clock Table",
                   "Other Path Groups Table")
_NUM = re.compile(r"^-?\d+(\.\d+)?$")


def _timing_blocks(lines: Sequence[str]) -> Dict[str, List[str]]:
    blocks: Dict[str, List[str]] = {}
    i, n = 0, len(lines)
    while i < n:
        m = re.match(r"^\|\s*(%s)\s*$" % "|".join(re.escape(t) for t in TIMING_SECTIONS), lines[i])
        if not m:
            i += 1
            continue
        title = m.group(1)
        j = i + 1
        seen_dash = 0
        while j < n and seen_dash < 1:           # '| ---' line, then a long dash rule
            if re.match(r"^-{20,}\s*$", lines[j]):
                seen_dash += 1
            j += 1
        while j < n and not lines[j].strip():
            j += 1
        block: List[str] = []
        while j < n and lines[j].strip():
            block.append(lines[j])
            j += 1
        blocks[title] = block
        i = j
    return blocks


def _spans(rule: str) -> List[Tuple[int, int]]:
    return [(m.start(), m.end()) for m in re.finditer(r"-+", rule)]


def _headers(header_line: str, spans: Sequence[Tuple[int, int]]) -> List[str]:
    names = []
    for k, (s, e) in enumerate(spans):
        lo = s
        hi = spans[k + 1][0] if k + 1 < len(spans) else len(header_line)
        names.append(header_line[lo:hi].strip())
    return names


def timing_rows(lines: Sequence[str]) -> Tuple[List[Tuple[str, str, str, str]], Dict[str, float]]:
    """-> (rows (section,item,metric,value), {clock name: period ns})."""
    blocks = _timing_blocks(lines)
    out: List[Tuple[str, str, str, str]] = []
    periods: Dict[str, float] = {}

    def ruled(title: str) -> Tuple[List[str], List[Tuple[int, int]], List[str]]:
        blk = blocks.get(title, [])
        if len(blk) < 3 or not re.match(r"^\s*-+[\s-]*$", blk[1]):
            return [], [], []
        spans = _spans(blk[1])
        return _headers(blk[0], spans), spans, blk[2:]

    def metric(name: str) -> str:
        m = re.match(r"^([A-Za-z]+)\(ns\)$", name)
        if m:
            return m.group(1).lower() + "_ns"
        return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")

    def split_row(row: str, spans: Sequence[Tuple[int, int]], nname: int) -> Tuple[List[str], Dict[int, str]]:
        # The dashes under a name column are as wide as its heading only; the name text runs on
        # to the start of the next column.  Numbers are right-aligned under their dashes.
        edge = spans[nname][0] if nname < len(spans) else len(row)
        names = [row[spans[k][0]:spans[k + 1][0]].strip() for k in range(nname)]
        vals: Dict[int, str] = {}
        for m in re.finditer(r"\S+", row[edge:]):
            tok_end = edge + m.end()
            for k in range(nname, len(spans)):
                s, e = spans[k]
                if s - 1 <= tok_end <= e + 1:
                    vals[k] = m.group(0)
                    break
        return names, vals

    # design timing summary: one row of numbers
    blk = blocks.get("Design Timing Summary", [])
    if len(blk) >= 3:
        head = re.split(r"\s{2,}", blk[0].strip())
        vals = blk[2].split()
        if len(head) == len(vals):
            for h, v in zip(head, vals):
                out.append(("Design Timing Summary", "all clocks", metric(h), v))

    # clock summary
    for ln in blocks.get("Clock Summary", [])[2:]:
        m = re.match(r"^\s*(\S+)\s+(\{[^}]*\})\s+(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\s*$", ln)
        if m:
            out.append(("Clock Summary", m.group(1), "waveform_ns", m.group(2)))
            out.append(("Clock Summary", m.group(1), "period_ns", m.group(3)))
            out.append(("Clock Summary", m.group(1), "frequency_mhz", m.group(4)))
            periods[m.group(1)] = float(m.group(3))

    for title, nname in (("Intra Clock Table", 1), ("Inter Clock Table", 2), ("Other Path Groups Table", 3)):
        hdr, spans, rows = ruled(title)
        if not hdr:
            continue
        nn = nname
        for row in rows:
            names, vals = split_row(row, spans, nn)
            item = " -> ".join(x for x in names if x)
            if not item:
                continue
            for k, v in vals.items():
                if _NUM.match(v):
                    out.append((title, item, metric(hdr[k]), v))
    return out, periods


# ------------------------------------------------------------------------------------------
# driver
# ------------------------------------------------------------------------------------------
Row = Tuple[str, str, str, str, str, str]   # source, kind, section, item, metric, value


def extract(path: Path, hier_depth: int = 2) -> List[Row]:
    text = read_text(path)
    kind = classify(text)
    if kind is None:
        raise ReportError("%s: not a recognised Vivado utilization / timing / power report" % path.name)
    lines = text.splitlines()
    src = path.name
    rows: List[Row] = [(src, kind, "meta", "-", k, v) for k, v in meta_items(lines)]
    if kind == "timing":
        body, _ = timing_rows(lines)
    else:
        body = bordered_rows(kind, lines, hier_depth)
    rows.extend((src, kind, sec, item, met, val) for sec, item, met, val in body)
    return rows


def find_reports(inputs: Iterable[Path]) -> List[Path]:
    found: List[Path] = []
    for p in inputs:
        if p.is_dir():
            for f in sorted(p.iterdir()):
                if f.is_file() and f.suffix.lower() in (".rpt", ".txt") and f.stat().st_size <= MAX_REPORT_BYTES:
                    head = f.read_bytes()[:6000].decode("utf-8", errors="replace")
                    if classify(head):
                        found.append(f)
        elif p.is_file():
            found.append(p)
        else:
            raise ReportError("not found: %s" % p)
    return found


def _first(rows: Sequence[Row], kind: str, last: Sequence[str], metric: str, section: Optional[str] = None) -> str:
    for r in rows:
        if r[1] != kind or r[4] != metric:
            continue
        if section is not None and r[2] != section:
            continue
        if r[3].split(" > ")[-1] in last:
            return r[5]
    return ""


def summary_row(rows: Sequence[Row], label: str, periods_by_kind: Dict[str, float]) -> Dict[str, str]:
    s: Dict[str, str] = {"label": label}
    for r in rows:
        if r[2] == "meta" and r[4] not in s:
            s[r[4]] = r[5]
    u = "utilization"
    s["lut"] = _first(rows, u, ("CLB LUTs", "Slice LUTs"), "used")
    s["lut_logic"] = _first(rows, u, ("LUT as Logic",), "used")
    s["lut_memory"] = _first(rows, u, ("LUT as Memory",), "used")
    s["ff"] = _first(rows, u, ("CLB Registers", "Slice Registers"), "used")
    s["carry8"] = _first(rows, u, ("CARRY8",), "used")
    s["bram_tiles"] = _first(rows, u, ("Block RAM Tile",), "used")
    s["ramb36"] = _first(rows, u, ("RAMB36/FIFO*",), "used")
    s["ramb18"] = _first(rows, u, ("RAMB18",), "used")
    s["dsp"] = _first(rows, u, ("DSPs",), "used")
    s["lut_util_percent"] = _first(rows, u, ("CLB LUTs", "Slice LUTs"), "util_percent")
    t = "timing"
    for m in ("wns_ns", "tns_ns", "tns_failing_endpoints", "whs_ns", "ths_ns", "ths_failing_endpoints",
              "wpws_ns", "tpws_ns"):
        s[m] = _first(rows, t, ("all clocks",), m, "Design Timing Summary")
    # WNS per clock domain, named by the clock frequency (MHz, rounded)
    freqs: Dict[str, float] = {}
    for r in rows:
        if r[1] == t and r[2] == "Clock Summary" and r[4] == "frequency_mhz":
            freqs[r[3]] = float(r[5])
    for r in rows:
        if r[1] == t and r[2] == "Intra Clock Table" and r[4] == "wns_ns" and r[3] in freqs:
            s["wns_clk_%dmhz_ns" % round(freqs[r[3]])] = r[5]
    p = "power"
    s["power_total_w"] = _first(rows, p, ("Total On-Chip Power (W)",), "value")
    s["power_dynamic_w"] = _first(rows, p, ("Dynamic (W)",), "value")
    s["power_static_w"] = _first(rows, p, ("Device Static (W)",), "value")
    s["power_junction_c"] = _first(rows, p, ("Junction Temperature (C)",), "value")
    s["power_confidence"] = _first(rows, p, ("Confidence Level",), "value")
    return s


def check_clean(text: str, what: str) -> None:
    m = DRIVE_PATH.search(text)
    if m:
        raise ReportError("refusing to write %s: it contains a drive-letter path near %r"
                          % (what, text[max(0, m.start() - 10): m.end() + 20]))


def write_long_csv(path: Path, rows: Sequence[Row]) -> None:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["source", "kind", "section", "item", "metric", "value"])
    for r in rows:
        w.writerow(r)
    check_clean(buf.getvalue(), str(path.name))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(buf.getvalue().encode("utf-8"))


def write_summary_csv(path: Path, s: Dict[str, str]) -> None:
    lead = ["label", "tool_version", "device", "design_state", "lut", "lut_logic", "lut_memory", "ff",
            "carry8", "bram_tiles", "ramb36", "ramb18", "dsp", "lut_util_percent", "wns_ns", "tns_ns",
            "tns_failing_endpoints", "whs_ns", "ths_ns", "ths_failing_endpoints", "wpws_ns", "tpws_ns"]
    clocks = sorted((k for k in s if k.startswith("wns_clk_")), key=lambda k: int(re.findall(r"\d+", k)[0]))
    tail = ["power_total_w", "power_dynamic_w", "power_static_w", "power_junction_c", "power_confidence"]
    cols = [c for c in lead + clocks + tail]
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(cols)
    w.writerow([s.get(c, "") for c in cols])
    check_clean(buf.getvalue(), str(path.name))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(buf.getvalue().encode("utf-8"))


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("inputs", nargs="+", type=Path, help="report files or directories")
    ap.add_argument("--out", type=Path, help="long CSV (one row per number)")
    ap.add_argument("--summary", type=Path, help="one-row CSV with the headline numbers")
    ap.add_argument("--json", type=Path, help="headline numbers as JSON")
    ap.add_argument("--label", default=None, help="label of the summary row")
    ap.add_argument("--hier-depth", type=int, default=2, help="levels of the instance hierarchy kept (default 2)")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)
    try:
        reports = find_reports(args.inputs)
        if not reports:
            raise ReportError("no utilization / timing / power report found in the inputs")
        rows: List[Row] = []
        for rp in reports:
            rows.extend(extract(rp, args.hier_depth))
        label = args.label
        if label is None:
            first = args.inputs[0]
            label = (first if first.is_dir() else first.parent).resolve().name
        s = summary_row(rows, label, {})
        if args.out:
            write_long_csv(args.out, rows)
        if args.summary:
            write_summary_csv(args.summary, s)
        if args.json:
            txt = json.dumps(s, indent=2, sort_keys=True) + "\n"
            check_clean(txt, args.json.name)
            args.json.parent.mkdir(parents=True, exist_ok=True)
            args.json.write_bytes(txt.encode("utf-8"))
        if not args.quiet:
            print("reports : %s" % ", ".join(r.name for r in reports))
            print("rows    : %d" % len(rows))
            for k in ("lut", "ff", "dsp", "ramb36", "ramb18", "wns_ns", "whs_ns", "power_total_w"):
                if s.get(k):
                    print("%-14s %s" % (k, s[k]))
        return 0
    except ReportError as exc:
        print("extract_impl_numbers: %s" % exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
