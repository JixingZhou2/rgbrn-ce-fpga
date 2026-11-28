"""results_lib.py - shared, dependency-free helpers of tools/check_numbers.py (Python standard library only, 3.9+).

A file name is relative to 7_paper_results/data, or - when it starts with the name of a top-level folder of the repository (for example
6_experiments/ablation/recorded/ablation_summary.csv) - relative to the repository root. Every file read lies inside the repository.
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import os
import re
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

HERE = Path(os.path.dirname(os.path.abspath(__file__)))
DATA = HERE / "data"
REPO = HERE.parent
REPO_PREFIXES = ("1_dataset_generation/", "2_training/", "3_simulation/", "4_fpga/", "5_board/", "6_experiments/", "7_paper_results/",
                 "docs/", "hardware/", "tools/", "release/")

_csv_cache: Dict[str, List[dict]] = {}
_json_cache: Dict[str, Any] = {}
_text_cache: Dict[str, str] = {}
FILES_READ: set = set()          # repository-relative names of every file read (reported by check_numbers.py)


# --------------------------------------------------------------------------------------------
# file access (cached; paths are relative to data/ unless they start with a top-level folder of the repository)
# --------------------------------------------------------------------------------------------
def data_path(name: str, data_dir: Optional[Path] = None) -> Path:
    p = Path(name)
    if p.is_absolute():
        return p
    if name.replace("\\", "/").startswith(REPO_PREFIXES):
        return REPO / p
    return (data_dir or DATA) / p


def _note(p: Path) -> None:
    try:
        FILES_READ.add(p.resolve().relative_to(REPO.resolve()).as_posix())
    except ValueError:
        FILES_READ.add(str(p))


def read_text(name: str, data_dir: Optional[Path] = None) -> str:
    p = data_path(name, data_dir)
    key = str(p)
    if key not in _text_cache:
        _note(p)
        _text_cache[key] = p.read_text(encoding="utf-8", errors="replace")
    return _text_cache[key]


def read_csv(name: str, data_dir: Optional[Path] = None) -> List[dict]:
    p = data_path(name, data_dir)
    key = str(p)
    if key not in _csv_cache:
        _note(p)
        with open(p, newline="", encoding="utf-8") as fh:
            _csv_cache[key] = list(csv.DictReader(fh))
    return _csv_cache[key]


def read_json(name: str, data_dir: Optional[Path] = None) -> Any:
    p = data_path(name, data_dir)
    key = str(p)
    if key not in _json_cache:
        _note(p)
        with open(p, encoding="utf-8") as fh:
            _json_cache[key] = json.load(fh)
    return _json_cache[key]


def exists(name: str, data_dir: Optional[Path] = None) -> bool:
    return data_path(name, data_dir).is_file()


def sha256_of(name: str, data_dir: Optional[Path] = None) -> str:
    """SHA-256 of the bytes of a file (counted as a file read)."""
    p = data_path(name, data_dir)
    _note(p)
    return hashlib.sha256(p.read_bytes()).hexdigest()


def fnum(x: Any) -> float:
    """float() that also accepts '', None (-> nan) and the strings True/False."""
    if x is None or x == "":
        return float("nan")
    if isinstance(x, str) and x in ("True", "False"):
        return 1.0 if x == "True" else 0.0
    return float(x)


def match(row: dict, where: Dict[str, Any]) -> bool:
    """Row matches when every column equals the wanted value (numeric columns compare as numbers); a list of values matches any of them."""
    for k, v in where.items():
        cell = row.get(k)
        if cell is None:
            return False
        if isinstance(v, list):
            if not any(match(row, {k: x}) for x in v):
                return False
            continue
        try:
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                if abs(float(cell) - float(v)) > 1e-9:
                    return False
                continue
        except ValueError:
            return False
        if str(cell) != str(v):
            return False
    return True


def select(rows: Iterable[dict], where: Dict[str, Any]) -> List[dict]:
    return [r for r in rows if match(r, where)]


def one(rows: Iterable[dict], where: Dict[str, Any]) -> dict:
    sel = select(rows, where)
    if len(sel) != 1:
        raise LookupError("expected exactly one row for %r, found %d" % (where, len(sel)))
    return sel[0]


def json_pointer(doc: Any, pointer: str) -> Any:
    """RFC 6901 pointer with one extension: a segment '@key=value' selects the unique list element whose
    field 'key' equals 'value' (used for the hierarchy rows of e6_ce_share.json)."""
    cur = doc
    if pointer in ("", "/"):
        return cur
    for seg in pointer.lstrip("/").split("/"):
        seg = seg.replace("~1", "/").replace("~0", "~")
        if seg.startswith("@"):
            k, v = seg[1:].split("=", 1)
            hits = [e for e in cur if str(e.get(k)) == v]
            if len(hits) != 1:
                raise LookupError("selector %s matched %d elements" % (seg, len(hits)))
            cur = hits[0]
        elif isinstance(cur, list):
            cur = cur[int(seg)]
        else:
            cur = cur[seg]
    return cur


# --------------------------------------------------------------------------------------------
# numbers
# --------------------------------------------------------------------------------------------
def round_half_up(x: float, ndigits: int) -> Decimal:
    """Round the shortest decimal representation of x half away from zero (what a human does)."""
    q = Decimal(1).scaleb(-ndigits)
    return Decimal(repr(float(x))).quantize(q, rounding=ROUND_HALF_UP)


def fmt(x: float, nd: int = 2, thousands: bool = False) -> str:
    d = round_half_up(x, nd)
    s = format(d, ",f") if thousands else format(d, "f")
    if d == 0:
        s = s.lstrip("-")
    return s


def tex_num(x: float, nd: int = 2, bold: bool = False, plus: bool = False) -> str:
    """LaTeX math-mode number with a real minus sign: $-22.57$ / $\\mathbf{-22.57}$."""
    s = fmt(x, nd)
    if plus and not s.startswith("-"):
        s = "+" + s
    return "$\\mathbf{%s}$" % s if bold else "$%s$" % s


def db_mean_linear(vals_db: Sequence[float]) -> float:
    return 10.0 * math.log10(sum(10 ** (v / 10.0) for v in vals_db) / len(vals_db))


# --------------------------------------------------------------------------------------------
# NMSE
# --------------------------------------------------------------------------------------------
NMSE_METHODS = {"ls": "ls", "openwifi": "openwifi_lltf", "rgbrn": "tgnb_adapted"}
NMSE_LABEL = {"ls": "LS (dual L-LTF)", "openwifi": "openwifi estimator", "rgbrn": "RG-BRN"}


def nmse_curve(key: str) -> Dict[float, float]:
    m = NMSE_METHODS.get(key, key)
    rows = select(read_csv("nmse_by_snr.csv"), {"method": m})
    return {float(r["snr_db"]): float(r["nmse_db"]) for r in rows}


def nmse_macro_db(key: str) -> float:
    """Equal-weight mean of the per-SNR linear NMSE values, then dB (paper protocol)."""
    return db_mean_linear(list(nmse_curve(key).values()))


def interp_snr_equiv(curve: Dict[float, float], nmse_db: float) -> float:
    """SNR at which a (monotonically falling) curve reaches nmse_db; linear interpolation in dB/dB."""
    xs = sorted(curve)
    for a, b in zip(xs[:-1], xs[1:]):
        ya, yb = curve[a], curve[b]
        if ya >= nmse_db >= yb:
            return a + (ya - nmse_db) / (ya - yb) * (b - a)
    raise ValueError("NMSE %.3f dB outside the curve" % nmse_db)


# --------------------------------------------------------------------------------------------
# PER
# --------------------------------------------------------------------------------------------
def wilson(k: int, n: int, z: float = 1.959963984540054) -> Tuple[float, float]:
    p = k / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return c - h, c + h


def per_rows_all() -> List[dict]:
    """C++-system PER rows (MCS3 + MCS7 tables incl. the shared rows), unified column names and method keys."""
    out = []
    for name in ("per_tgnb_mcs3_200_system.csv", "per_tgnb_mcs7_200_system.csv"):
        for r in read_csv(name):
            out.append({"mcs": int(r["mcs"]), "snr_db": float(r["snr_db"]),
                        "method": {"binary_cpp": "rgbrn", "original_openwifi": "openwifi"}.get(r["method"], r["method"]),
                        "packets": int(r["transmitted_packets"]), "err": int(r["packet_errors"]),
                        "per": float(r["per"]), "lo": float(r["per_wilson95_lower"]),
                        "hi": float(r["per_wilson95_upper"])})
    return out


def per_curve(mcs: int, method: str) -> List[Tuple[float, float, int, int]]:
    rows = [r for r in per_rows_all() if r["mcs"] == mcs and r["method"] == method]
    rows.sort(key=lambda r: r["snr_db"])
    return [(r["snr_db"], r["per"], r["err"], r["packets"]) for r in rows]


def crossing(curve: Sequence[Tuple[float, float, int, int]], level: float = 0.5) -> float:
    """First downward crossing of `level`, linear interpolation in PER."""
    for (x0, y0, *_), (x1, y1, *_) in zip(curve[:-1], curve[1:]):
        if y0 > level >= y1:
            return x0 + (y0 - level) / (y0 - y1) * (x1 - x0)
    raise ValueError("no crossing of %.2f" % level)


def snr_gain_50(mcs: int, comparator: str, level: float = 0.5) -> float:
    return crossing(per_curve(mcs, comparator), level) - crossing(per_curve(mcs, "rgbrn"), level)


WATERFALL = [(3, 9.0), (3, 10.0), (3, 11.0), (7, 20.0), (7, 22.0)]


def pooled_errors(method: str, points: Sequence[Tuple[int, float]] = WATERFALL) -> int:
    rows = per_rows_all()
    tot = 0
    for m, s in points:
        tot += one([r for r in rows if r["method"] == method], {"mcs": m, "snr_db": s})["err"]
    return tot


def binom_two_sided_p(b: int, c: int) -> float:
    """Exact two-sided McNemar p-value (binomial test, p = 0.5) from the discordant counts."""
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    tail = sum(math.comb(n, i) for i in range(k + 1))
    return min(1.0, float(Fraction(2 * tail, 2 ** n)))


def mcnemar(mcs: int, snr: float, ref: str) -> Tuple[int, int, int, float]:
    """(n, b, c, p): b = RG-BRN errs & ref ok, c = RG-BRN ok & ref errs, paired by waveform id."""
    rows = read_csv("per_packet_outcomes.csv")
    key = {}
    for r in rows:
        if int(r["mcs"]) == mcs and abs(float(r["snr_db"]) - snr) < 1e-9:
            key[(r["method"], r["waveform_id"])] = int(r["packet_error"])
    refm = {"openwifi": "original_openwifi", "ls": "ls"}[ref]
    waves = sorted({w for (m, w) in key if m == "binary_cpp"})
    n = b = c = 0
    for w in waves:
        a = key.get(("binary_cpp", w))
        o = key.get((refm, w))
        if a is None or o is None:
            continue
        n += 1
        if a == 1 and o == 0:
            b += 1
        if a == 0 and o == 1:
            c += 1
    return n, b, c, binom_two_sided_p(b, c)


def holm_adjust(pvals: Sequence[float]) -> List[float]:
    """Holm step-down adjusted p-values (same order as the input)."""
    order = sorted(range(len(pvals)), key=lambda i: pvals[i])
    m = len(pvals)
    adj = [0.0] * m
    run = 0.0
    for rank, i in enumerate(order):
        run = max(run, min(1.0, (m - rank) * pvals[i]))
        adj[i] = run
    return adj


def waterfall_tests() -> List[Tuple[int, float, str]]:
    """The ten paired tests of the PER section: five waterfall points x (openwifi, LS), in the order of the table."""
    return [(m, s, ref) for (m, s) in WATERFALL for ref in ("openwifi", "ls")]


def holm_waterfall(mcs: int, snr: float, ref: str) -> float:
    tests = waterfall_tests()
    adj = holm_adjust([mcnemar(m, s, r)[3] for (m, s, r) in tests])
    return adj[tests.index((mcs, float(snr), ref))]


def sample_sd(vals: Sequence[float]) -> float:
    n = len(vals)
    m = sum(vals) / n
    return math.sqrt(sum((v - m) ** 2 for v in vals) / (n - 1))


# --------------------------------------------------------------------------------------------
# NMSE curves of any estimator of a per-SNR file
# --------------------------------------------------------------------------------------------
def nmse_curve_file(file: str, method: str) -> Dict[float, float]:
    rows = select(read_csv(file), {"method": method})
    return {float(r["snr_db"]): float(r["nmse_db"]) for r in rows}


# --------------------------------------------------------------------------------------------
# power
# --------------------------------------------------------------------------------------------
def power_phase(phase: str, which: str = "pl_power_w") -> float:
    return float(read_json("sc_power_measurement.json")["phases"][phase][which])


# --------------------------------------------------------------------------------------------
# safe arithmetic for derived numbers in paper_numbers.json
# --------------------------------------------------------------------------------------------
import ast  # noqa: E402
import operator  # noqa: E402

_BIN = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.Pow: operator.pow, ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod}
_UN = {ast.USub: operator.neg, ast.UAdd: operator.pos}
_FN = {"abs": abs, "log10": math.log10, "min": min, "max": max, "sqrt": math.sqrt, "round": round}


def safe_eval(expr: str, names: Dict[str, float]) -> float:
    def ev(n: ast.AST) -> float:
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return n.value
        if isinstance(n, ast.Name):
            return names[n.id]
        if isinstance(n, ast.BinOp) and type(n.op) in _BIN:
            return _BIN[type(n.op)](ev(n.left), ev(n.right))
        if isinstance(n, ast.UnaryOp) and type(n.op) in _UN:
            return _UN[type(n.op)](ev(n.operand))
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in _FN and not n.keywords:
            return _FN[n.func.id](*[ev(a) for a in n.args])
        raise ValueError("unsupported expression element: %s" % ast.dump(n))
    return ev(ast.parse(expr, mode="eval"))
