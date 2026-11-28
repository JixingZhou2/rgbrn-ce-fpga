#!/usr/bin/env python
"""board_case.py -- full-design board case runner for the PS-free ZCU102
JTAG-to-AXI design.

What it does:
  1. reads a JSON case file (stimulus path, bitstream/probes paths, address
     overrides, register overrides, timeouts),
  2. parses the stimulus (each line with two integers 'I Q' -> one 32-bit word
     (I16 << 16) | Q16, exactly like board_zcu102/sim/tb_system.sv),
  3. writes the IQ word file and a resolved job JSON for the Tcl side,
  4. runs board_case_hwaxi.tcl in batch Vivado with a HARD timeout (a hung
     hw_axi transaction becomes RESULT: TIMEOUT instead of blocking the lab),
  5. validates the produced records file and writes board_result.json.

Case file schema (all fields optional except "stimulus"):
{
  "schema": "board.case/1",
  "name": "case1",
  "stimulus": "board_stim.txt",              # 'I Q' per line, decimal int16
  "max_samples": 32768,                      # default: IQ BRAM capacity / 4
  "bit": "...zcu102_jtag_full.bit",          # default 5_board/bitstreams/ (own build); a file named in
  "ltx": "...zcu102_jtag_full.ltx",          # that folder is looked up like the default (RGBRN_BITSTREAM_DIR first)
  "outdir": "...",
  "timeout_s": 1800,
  "verify_iq_full": 1,                       # full IQ-buffer readback compare
  "expect": { "pkts": 10, "fcs_ok": 8, "drops": 0, "underflow": 0,
              "records": 2701, "s2mm_length": 21608, "samples": 16200 },
  "compare_case": "m7_snr22_b000",           # golden comparator + expectations
  "addresses": {
      "iq_base": "0x00000000", "rec_base": "0x00040000",
      "bridge_base": "0x00080000", "dma_base": "0x00090000",
      "rx_base": "0x000A0000", "status_base": "0x000B0000"
  },
  "rec_bytes": 262144,                       # S2MM record buffer bytes
  "settle_ms": 5,                            # >= 2 ms
  "end_timeout_ms": 120000,
  "dma_timeout_ms": 120000,
  "poll_interval_ms": 20,
  "verify_iq_words": 16,
  "end_record_check": 1,
  "overrides": {                             # register-sequence knobs
      "drain_cycles": 20000, "rec_mask": 190,
      "bridge_ctrl_reset": 2, "bridge_ctrl_run": 1,
      "dma_dmacr": 4097, "s2mm_mask": false
  },
  "sequence": [ {"name": "...", "addr": "0x...", "value": "0x..."} ],
  "read_regs": [ {"name": "...", "addr": "0x..."} ]
}

Usage:
  python board_case.py --case case1.json [--bit X.bit] [--ltx X.ltx]
         [--outdir DIR] [--name NAME] [--timeout-s 1800] [--dry] [--no-run]
         [--no-program] [--url localhost:3121] [--cable <serial>]
         [--device 'xczu9*'] [--vivado PATH] [--max-beats 256]

Exit codes: 0 PASS, 1 FAIL/ERROR, 2 TIMEOUT, 3 PREPARED/DRY (no hardware).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import hwaxi_run as H  # noqa: E402

# Repository root (5_board/harness/../..); $RGBRN_ROOT overrides.  Relative paths of case
# files (stimulus, bit, ltx, comparator script) are resolved against the case file
# directory, then this root, then the harness directory.  "WORKSPACE" is the historic
# name of this variable; it is the repository root in this repository.
REPO = os.path.abspath(os.environ.get("RGBRN_ROOT") or os.path.join(HERE, "..", ".."))
WORKSPACE = REPO
BITSTREAM_DIR = os.path.join(REPO, "5_board", "bitstreams")     # own builds are placed here


def default_bitstream(name: str) -> str:
    """Path of a bitstream or probe file (not distributed, own build): $RGBRN_BITSTREAM_DIR, 5_board/bitstreams, release/."""
    cands = [os.path.join(d, name) for d in
             (os.environ.get("RGBRN_BITSTREAM_DIR"), BITSTREAM_DIR, os.path.join(REPO, "release")) if d]
    for c in cands:
        if os.path.isfile(c):
            return c
    return cands[0]


DEFAULT_BIT = default_bitstream("zcu102_jtag_full.bit")
DEFAULT_LTX = default_bitstream("zcu102_jtag_full.ltx")
# run products (job JSON, IQ word files, records, logs) are never tracked: <repo>/work is git-ignored
HARNESS_RUNS = os.path.join(REPO, "work", "board_runs")

IQ_BRAM_BYTES = 262144          # 256 KB, 32-bit words
REC_BRAM_BYTES = 262144         # 256 KB, 32-bit words (64-bit record beats)
IQ_MAX_WORDS = IQ_BRAM_BYTES // 4
DMA_MAX_BYTES = 67108863        # C_SG_LENGTH_WIDTH = 26 in the board BD

ADDRESS_DEFAULTS = {
    "iq_base": "0x00000000",
    "rec_base": "0x00040000",
    "bridge_base": "0x00080000",
    "dma_base": "0x00090000",
    "rx_base": "0x000A0000",
    "status_base": "0x000B0000",
}

# Register offsets
BR_CTRL, BR_STATUS, BR_STROBE_DIV, BR_RSSI = 0x00, 0x04, 0x08, 0x0C
BR_FC_MHZ, BR_TRIG, BR_REC_MASK, BR_DRAIN = 0x10, 0x14, 0x18, 0x1C
BR_TAIL, BR_SAMPLES, BR_UNDERFLOW, BR_RECORDS = 0x20, 0x24, 0x28, 0x2C
BR_DROPS, BR_PKTS, BR_FCS_OK, BR_ID = 0x30, 0x34, 0x38, 0x3C
DM_MM2S_DMACR, DM_MM2S_DMASR, DM_MM2S_SA, DM_MM2S_SA_MSB = 0x00, 0x04, 0x18, 0x1C
DM_MM2S_LENGTH = 0x28
DM_S2MM_DMACR, DM_S2MM_DMASR, DM_S2MM_DA, DM_S2MM_DA_MSB = 0x30, 0x34, 0x48, 0x4C
DM_S2MM_LENGTH = 0x58
RX_START, RX_REV = 0x00, 0x7C
ST_CTRL, ST_SYS_CNT, ST_CE_CNT, ST_SCRATCH, ST_WR_CNT, ST_ID = 0x00, 0x04, 0x08, 0x0C, 0x10, 0x3C

BRIDGE_ID = 0x0FD12409
STATUS_ID = 0x50534652
DMA_DMACR_RS_IOC = 0x00001001


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _as_int(v, default=None):
    if v is None:
        return default
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, int):
        return v
    s = str(v).strip()
    if s == "":
        return default
    if s.lower().startswith("0x"):
        return int(s, 16)
    return int(s, 0)


def _hex32(v: int) -> str:
    return "0x%08x" % (v & 0xFFFFFFFF)


def _resolve(path: str, base_dirs, fallback=None) -> str:
    if not path:
        return ""
    if os.path.isabs(path):
        return os.path.abspath(path)
    for base in base_dirs:
        cand = os.path.abspath(os.path.join(base, path))
        if os.path.exists(cand):
            return cand
    base = fallback if fallback else base_dirs[0]
    return os.path.abspath(os.path.join(base, path))


def _case_bitstream(value: str, base_dirs) -> str:
    """The 'bit' / 'ltx' entry of a case file.  A file of 5_board/bitstreams/ (the shipped cases) stands for the
    default lookup, so $RGBRN_BITSTREAM_DIR and release/ apply to it; any other path is used as written."""
    if not value:
        return ""
    path = _resolve(value, base_dirs, WORKSPACE)
    if os.path.normcase(os.path.dirname(path)) == os.path.normcase(os.path.abspath(BITSTREAM_DIR)):
        return default_bitstream(os.path.basename(path))
    return path


def load_case(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as fh:
        case = json.load(fh)
    if not isinstance(case, dict):
        raise ValueError("case file must contain a JSON object: %s" % path)
    return case


_INT_RE = re.compile(r"^[+-]?[0-9]+$")


def parse_stimulus(path: str, max_samples: int | None = None) -> list[tuple[int, int]]:
    """Parse a board_stim.txt stimulus exactly like tb_system.sv convert_stimulus.

    A line is a sample when $sscanf(line, '%d %d %d') returns exactly 2, i.e.
    the first two whitespace-separated items are decimal integers and a third
    integer is NOT present (extra non-integer trailing tokens are ignored, the
    same way $sscanf stops at the first non-integer item).
    """
    samples: list[tuple[int, int]] = []
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        for lineno, raw in enumerate(fh, 1):
            line = raw.strip()
            if not line:
                continue
            toks = line.split()
            if len(toks) < 2:
                continue
            if not (_INT_RE.match(toks[0]) and _INT_RE.match(toks[1])):
                continue
            if len(toks) >= 3 and _INT_RE.match(toks[2]):
                continue  # sscanf would have returned 3 items -> not a sample
            i = int(toks[0])
            q = int(toks[1])
            if not (-32768 <= i <= 32767) or not (-32768 <= q <= 32767):
                raise ValueError(
                    "stimulus line %d: sample (%d, %d) does not fit signed I16/Q16" % (lineno, i, q)
                )
            samples.append((i, q))
            if max_samples is not None and len(samples) >= max_samples:
                break
    return samples


def iq_word(i: int, q: int) -> int:
    return ((i & 0xFFFF) << 16) | (q & 0xFFFF)


def write_iq_hex(path: str, samples) -> list[int]:
    words = []
    with open(path, "w", encoding="ascii", newline="\n") as fh:
        for i, q in samples:
            w = iq_word(i, q)
            words.append(w)
            fh.write("%08x\n" % w)
    return words


def reg(base: int, off: int) -> int:
    return (base + off) & 0xFFFFFFFF


def build_sequence(addrs: dict, samples: int, rec_bytes: int, overrides: dict) -> list[dict]:
    """Default register sequence, exactly mirroring tb_system.sv lines 362-393.

    Order is the tb_system.sv order (RX configuration block first, then the
    bridge, then DMA S2MM, then DMA MM2S), so the list can be diffed 1:1 against
    the authoritative simulation sequence.

    openofdm_rx register meaning (tb_system.sv:362-370, constants of dot11_tb):
      +0x04 = slv_reg1 = 0x00000001  -> bit0 force_ht_smoothing = 1 (!), NOT
             0x00400000 (that would set bit22 only, i.e. smoothing OFF, and
             would legitimately change PER / CSI records vs the golden RTL run)
      +0x08 = slv_reg2 = 0x00400000  -> dc_running_sum_th[23:16]=0x40
      +0x0C = 100, +0x10 = 0x06A4E001, +0x14 = 0x00000304, +0x48 = 22
    Overrides: case "overrides" -> "rx_config" with keys start, slv_reg1,
    slv_reg2, rxsensitivity, fc, trigger, sym (legacy key "cfgfreq" is rejected).
    """
    br = addrs["bridge_base"]
    dm = addrs["dma_base"]
    rx = addrs["rx_base"]
    rec = addrs["rec_base"]
    iq = addrs["iq_base"]
    drain_cycles = int(overrides.get("drain_cycles", 20000))
    rec_mask = int(overrides.get("rec_mask", 0xBE))
    ctrl_reset = int(overrides.get("bridge_ctrl_reset", 0x00000002))
    dmacr = int(overrides.get("dma_dmacr", DMA_DMACR_RS_IOC))
    rx_cfg = {
        "start": 1,           # tb_system.sv:369,370 (+0x00 = 1 then 0)
        "slv_reg1": 0x00000001,   # tb_system.sv:363 (+0x04) force_ht_smoothing
        "slv_reg2": 0x00400000,   # tb_system.sv:364 (+0x08) dc_running_sum_th
        "rxsensitivity": 100,     # tb_system.sv:365 (+0x0C)
        "fc": 0x06A4E001,         # tb_system.sv:366 (+0x10)
        "trigger": 0x00000304,    # tb_system.sv:367 (+0x14)
        "sym": 22,                # tb_system.sv:368 (+0x48)
    }
    rx_ov = overrides.get("rx_config", {}) or {}
    if "cfgfreq" in rx_ov:
        raise ValueError(
            "overrides.rx_config.cfgfreq is obsolete/ambiguous: openofdm_rx +0x04 "
            "must be 0x00000001 (slv_reg1, force_ht_smoothing). Use 'slv_reg1'."
        )
    unknown = [k for k in rx_ov if k not in rx_cfg]
    if unknown:
        raise ValueError("unknown overrides.rx_config keys: %s" % unknown)
    rx_cfg.update(rx_ov)

    seq = [
        # ---- openofdm_rx configuration = dot11_tb constants (tb_system.sv:362-370) ----
        ("rx_slv_reg1_smoothing", reg(rx, 0x04), rx_cfg["slv_reg1"]),
        ("rx_slv_reg2", reg(rx, 0x08), rx_cfg["slv_reg2"]),
        ("rx_sensitivity", reg(rx, 0x0C), rx_cfg["rxsensitivity"]),
        ("rx_fc", reg(rx, 0x10), rx_cfg["fc"]),
        ("rx_trigger", reg(rx, 0x14), rx_cfg["trigger"]),
        ("rx_sym", reg(rx, 0x48), rx_cfg["sym"]),
        ("rx_start_1", reg(rx, RX_START), rx_cfg["start"]),
        ("rx_start_0", reg(rx, RX_START), 0),
        # ---- bridge: soft reset, records all but EQ, configurable drain (tb_system.sv:372-375) ----
        ("bridge_ctrl_reset", reg(br, BR_CTRL), ctrl_reset),
        ("bridge_rec_mask", reg(br, BR_REC_MASK), rec_mask),
        ("bridge_drain", reg(br, BR_DRAIN), drain_cycles),
        # ---- AXI DMA: S2MM armed first (tb_system.sv:377-381) ----
        ("dma_s2mm_dmacr", reg(dm, DM_S2MM_DMACR), dmacr),
        ("dma_s2mm_da", reg(dm, DM_S2MM_DA), rec),
        ("dma_s2mm_da_msb", reg(dm, DM_S2MM_DA_MSB), 0),
        ("dma_s2mm_length", reg(dm, DM_S2MM_LENGTH), rec_bytes),
        # ---- then MM2S (tb_system.sv:382-385) ----
        ("dma_mm2s_dmacr", reg(dm, DM_MM2S_DMACR), dmacr),
        ("dma_mm2s_sa", reg(dm, DM_MM2S_SA), iq),
        ("dma_mm2s_sa_msb", reg(dm, DM_MM2S_SA_MSB), 0),
        ("dma_mm2s_length", reg(dm, DM_MM2S_LENGTH), 4 * samples),
    ]
    return [{"name": n, "addr": _hex32(a), "value": _hex32(v)} for n, a, v in seq]


def build_read_regs(addrs: dict) -> list[dict]:
    br = addrs["bridge_base"]
    dm = addrs["dma_base"]
    rx = addrs["rx_base"]
    st = addrs["status_base"]
    entries = [
        ("bridge_ctrl", br, BR_CTRL),
        ("bridge_status", br, BR_STATUS),
        ("bridge_strobe_div", br, BR_STROBE_DIV),
        ("bridge_rssi", br, BR_RSSI),
        ("bridge_fc_mhz", br, BR_FC_MHZ),
        ("bridge_trig", br, BR_TRIG),
        ("bridge_rec_mask", br, BR_REC_MASK),
        ("bridge_drain", br, BR_DRAIN),
        ("bridge_tail", br, BR_TAIL),
        ("bridge_samples", br, BR_SAMPLES),
        ("bridge_underflow", br, BR_UNDERFLOW),
        ("bridge_records", br, BR_RECORDS),
        ("bridge_drops", br, BR_DROPS),
        ("bridge_pkts", br, BR_PKTS),
        ("bridge_fcs_ok", br, BR_FCS_OK),
        ("bridge_id", br, BR_ID),
        ("dma_mm2s_dmacr", dm, DM_MM2S_DMACR),
        ("dma_mm2s_dmasr", dm, DM_MM2S_DMASR),
        ("dma_mm2s_length", dm, DM_MM2S_LENGTH),
        ("dma_s2mm_dmacr", dm, DM_S2MM_DMACR),
        ("dma_s2mm_dmasr", dm, DM_S2MM_DMASR),
        ("dma_s2mm_length", dm, DM_S2MM_LENGTH),
        ("rx_start", rx, RX_START),
        ("rx_rev", rx, RX_REV),
        ("status_ctrl", st, ST_CTRL),
        ("status_sys_cnt", st, ST_SYS_CNT),
        ("status_ce_cnt", st, ST_CE_CNT),
        ("status_scratch", st, ST_SCRATCH),
        ("status_wr_cnt", st, ST_WR_CNT),
        ("status_id", st, ST_ID),
    ]
    return [{"name": n, "addr": _hex32(a + o)} for n, a, o in entries]


def build_job(args, case: dict, case_path: str, samples, words_file: str, words: list[int]) -> dict:
    base_dirs = [os.path.dirname(case_path), WORKSPACE, HERE]
    addrs = dict(ADDRESS_DEFAULTS)
    for k, v in (case.get("addresses") or {}).items():
        if k not in addrs:
            raise ValueError("unknown address key in case file: %s" % k)
        addrs[k] = _hex32(_as_int(v))
    addr_i = {k: _as_int(v) for k, v in addrs.items()}

    rec_bytes = _as_int(case.get("rec_bytes"), REC_BRAM_BYTES)
    settle_ms = _as_int(case.get("settle_ms"), 5)
    end_timeout_ms = _as_int(case.get("end_timeout_ms"), 120000)
    dma_timeout_ms = _as_int(case.get("dma_timeout_ms"), 120000)
    poll_ms = _as_int(case.get("poll_interval_ms"), 20)
    overrides = case.get("overrides") or {}

    if rec_bytes <= 0 or rec_bytes % 8 or rec_bytes > REC_BRAM_BYTES:
        raise ValueError("rec_bytes must be a positive multiple of 8 <= %d, got %r" % (REC_BRAM_BYTES, rec_bytes))
    if len(words) < 1:
        raise ValueError("no IQ samples parsed from stimulus")
    if len(words) > IQ_MAX_WORDS:
        raise ValueError(
            "stimulus has %d samples (%d bytes), the IQ BRAM holds at most %d samples; set max_samples"
            % (len(words), 4 * len(words), IQ_MAX_WORDS)
        )
    mm2s_bytes = 4 * len(words)
    if mm2s_bytes > DMA_MAX_BYTES:
        raise ValueError("MM2S length %d exceeds the DMA 26-bit length field" % mm2s_bytes)

    if case.get("sequence"):
        reg_writes = []
        for e in case["sequence"]:
            reg_writes.append(
                {"name": e.get("name", ""), "addr": _hex32(_as_int(e["addr"])), "value": _hex32(_as_int(e["value"]))}
            )
    else:
        reg_writes = build_sequence(addr_i, len(words), rec_bytes, overrides)
    read_regs = case.get("read_regs") or build_read_regs(addr_i)

    records_file = case.get("records_file") or ""
    records_file = _resolve(records_file, base_dirs) if records_file else ""

    job = {
        "schema": "hwaxi.case/1",
        "name": args.name,
        "bit": args.bit,
        "ltx": args.ltx,
        "iq_words_file": os.path.abspath(words_file),
        "iq_base": addrs["iq_base"],
        "rec_base": addrs["rec_base"],
        "rec_bytes": rec_bytes,
        "reg_writes": reg_writes,
        "run_write": {
            "name": "bridge_run",
            "addr": _hex32(addr_i["bridge_base"] + BR_CTRL),
            "value": _hex32(int(overrides.get("bridge_ctrl_run", 0x00000001))),
        },
        "settle_ms": settle_ms,
        "end_poll": {
            "addr": _hex32(addr_i["bridge_base"] + BR_STATUS),
            "mask": "0x10",
            "value": "0x10",
            "timeout_ms": end_timeout_ms,
            "interval_ms": poll_ms,
        },
        "dma_idle_poll": {
            "addr": _hex32(addr_i["dma_base"] + DM_S2MM_DMASR),
            "mask": "0x1002",
            "value": "0x1002",
            "timeout_ms": dma_timeout_ms,
            "interval_ms": poll_ms,
        },
        "s2mm_length_addr": _hex32(addr_i["dma_base"] + DM_S2MM_LENGTH),
        "read_regs": read_regs,
        "verify_iq_words": _as_int(case.get("verify_iq_words"), 16),
        "verify_iq_full": 1 if case.get("verify_iq_full", 1) else 0,
        "sample_count": len(words),
        "end_record_check": 1 if case.get("end_record_check", 1) else 0,
        "dma_mm2s_length_bytes": mm2s_bytes,
        "iq_bytes": 4 * len(words),
    }
    if records_file:
        job["records_file"] = os.path.abspath(records_file)
    return job


# case "expect" key -> hwaxi.result field, human description, fact encoding.
# The Tcl side prints register facts as 8-digit hex from ::hwaxi::hex32 WITHOUT
# an 0x prefix (e.g. "0000000a"); the numeric facts are plain decimal integers.
EXPECT_FIELDS = [
    ("samples", "sample_count", "samples presented", "dec"),
    ("pkts", "reg_bridge_pkts", "bridge PKTS", "hex32"),
    ("fcs_ok", "reg_bridge_fcs_ok", "bridge FCS_OK", "hex32"),
    ("drops", "reg_bridge_drops", "bridge DROPS", "hex32"),
    ("underflow", "reg_bridge_underflow", "bridge UNDERFLOW", "hex32"),
    ("records", "records", "record count", "dec"),
    ("s2mm_length", "s2mm_length", "S2MM_LENGTH bytes", "dec"),
]
_HEX_RE = re.compile(r"^[0-9a-fA-F]{1,8}$")


def parse_fact(raw, kind: str):
    """Parse a hwaxi.result fact: 'hex32' = Tcl hex32 string (no 0x), 'dec' = decimal."""
    if raw is None:
        return None
    s = str(raw).strip()
    if s == "":
        return None
    if kind == "hex32":
        if s.lower().startswith("0x"):
            try:
                return int(s, 16)
            except ValueError:
                return None
        if _HEX_RE.match(s):
            return int(s, 16)
        return None
    try:
        return _as_int(raw)
    except (TypeError, ValueError):
        return None


def validate_expectations(expect: dict, tcl_result: dict) -> tuple[list, list]:
    """Compare case 'expect' values against the fact fields of the Tcl result."""
    checks = []
    failures = []
    for ekey, tkey, desc, kind in EXPECT_FIELDS:
        if ekey not in expect or tcl_result is None:
            continue
        want = _as_int(expect[ekey])
        raw = tcl_result.get(tkey)
        got = parse_fact(raw, kind)
        ok = got == want
        checks.append({
            "id": "expect_" + ekey,
            "status": "PASS" if ok else "FAIL",
            "detail": "%s expected %d got %s" % (desc, want, raw),
        })
        if not ok:
            failures.append("%s expected %d got %s" % (desc, want, raw))
    return checks, failures


DEFAULT_COMPARE_SCRIPT = os.path.join(REPO, "5_board", "golden", "compare_records.py")


def run_comparator(case: dict, case_path: str, records_file: str, samples: int,
                   tcl_result: dict, outdir: str):
    """Run the golden record comparator (`5_board/golden/compare_records.py`) on the records file."""
    cfg = case.get("compare") or {}
    compare_case = cfg.get("case") or case.get("compare_case") or ""
    if not compare_case:
        return None
    script = cfg.get("script") or DEFAULT_COMPARE_SCRIPT
    script = _resolve(script, [os.path.dirname(case_path), WORKSPACE, HERE])
    drops = _as_int(tcl_result.get("reg_bridge_drops"), 0) if tcl_result else 0
    underflow = _as_int(tcl_result.get("reg_bridge_underflow"), 0) if tcl_result else 0
    json_path = os.path.join(outdir, "compare_result.json")
    info = {
        "enabled": True,
        "case": compare_case,
        "script": script,
        "command": [],
        "exit_code": None,
        "verdict": "ERROR",
        "json": json_path,
        "stdout_tail": "",
        "stderr_tail": "",
        "error": "",
    }
    if not os.path.isfile(script):
        info["error"] = "comparator script not found: %s" % script
        return info
    if not os.path.isfile(records_file):
        info["error"] = "records file missing: %s" % records_file
        return info
    cmd = [
        sys.executable, script,
        "--case", compare_case,
        "--board", records_file,
        "--samples-written", str(samples),
        "--drops", str(drops),
        "--underflow", str(underflow),
        "--json", json_path,
    ]
    info["command"] = cmd
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    except subprocess.TimeoutExpired:
        info["error"] = "comparator timeout after 300 s"
        return info
    info["exit_code"] = proc.returncode
    info["stdout_tail"] = "\n".join((proc.stdout or "").splitlines()[-30:])
    info["stderr_tail"] = "\n".join((proc.stderr or "").splitlines()[-10:])
    if os.path.isfile(json_path):
        try:
            with open(json_path, "r", encoding="utf-8") as fh:
                cj = json.load(fh)
            info["verdict"] = str(cj.get("verdict", "") or "")
            for key in ("mandatory_failures", "optional_failures", "mismatches"):
                if key in cj:
                    info[key] = cj[key]
            info["golden_file"] = (cj.get("golden_file") or {}).get("path", "")
        except (OSError, ValueError) as exc:
            info["error"] = "cannot read comparator JSON: %s" % exc
    else:
        info["error"] = "comparator did not write %s" % json_path
    if proc.returncode == 0:
        info["verdict"] = info["verdict"] or "PASS"
    elif proc.returncode == 1:
        info["verdict"] = "FAIL"
    elif proc.returncode == 2:
        info["verdict"] = "ERROR"
        if not info["error"]:
            info["error"] = "comparator usage/input error (exit 2)"
    return info


def validate_records_file(path: str, expected_count: int, samples: int, check_end: bool) -> dict:
    out = {"file": os.path.abspath(path), "exists": os.path.isfile(path), "count": 0,
           "sha256": "", "first": [], "last": "", "end_record_ok": None, "error": ""}
    if not out["exists"]:
        out["error"] = "records file missing"
        return out
    recs = []
    with open(path, "r", encoding="ascii", errors="replace") as fh:
        for lineno, line in enumerate(fh, 1):
            s = line.strip()
            if not s:
                continue
            if not re.match(r"^[0-9a-fA-F]{16}$", s):
                out["error"] = "line %d is not 16 hex digits: %r" % (lineno, s)
                return out
            recs.append(int(s, 16))
    out["count"] = len(recs)
    out["sha256"] = H.sha256_file(path)
    out["first"] = ["%016x" % r for r in recs[:8]]
    out["last"] = "%016x" % recs[-1] if recs else ""
    if len(recs) != expected_count:
        out["error"] = "records file has %d lines, expected %d" % (len(recs), expected_count)
        return out
    if check_end and samples and recs:
        want = ((0xF0) << 56) | ((samples & 0xFFFFFF) << 32) | (samples & 0xFFFFFFFF)
        out["end_record_ok"] = bool(recs[-1] == want)
        if not out["end_record_ok"]:
            out["error"] = "final record is not the tb_system END record: got %016x expected %016x" % (recs[-1], want)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Run one full-design board case over JTAG-to-AXI.")
    ap.add_argument("--case", required=True, help="case JSON file")
    ap.add_argument("--bit", default=None, help="bitstream (.bit) override")
    ap.add_argument("--ltx", default=None, help="probes (.ltx) override")
    ap.add_argument("--outdir", default=None)
    ap.add_argument("--name", default=None)
    ap.add_argument("--timeout-s", type=float, default=None, help="hard wall-clock timeout for the Vivado run")
    ap.add_argument("--dry", action="store_true", help="Tcl dry run: parse/validate only, no hardware access")
    ap.add_argument("--no-run", action="store_true", help="prepare files only, do not start Vivado")
    ap.add_argument("--no-program", action="store_true", help="keep the current PL configuration")
    ap.add_argument("--no-compare", action="store_true", help="skip the golden record comparator")
    ap.add_argument("--url", default="localhost:3121")
    ap.add_argument("--cable", default=os.environ.get("RGBRN_JTAG_SERIAL", ""),
                    help="JTAG cable serial substring (default: $RGBRN_JTAG_SERIAL, "
                         "empty = first/only cable)")
    ap.add_argument("--device", default="xczu9*")
    ap.add_argument("--max-beats", default="256")
    ap.add_argument("--vivado", default=None)
    args = ap.parse_args(argv)

    started = now_iso()
    t0 = time.time()
    case_path = os.path.abspath(args.case)
    case = load_case(case_path)
    base_dirs = [os.path.dirname(case_path), WORKSPACE, HERE]

    name = args.name or case.get("name") or "board_case"
    stamp = time.strftime("%Y%m%d_%H%M%S")
    outdir = args.outdir or case.get("outdir") or os.path.join(HARNESS_RUNS, name + "_" + stamp)
    outdir = os.path.abspath(outdir)
    os.makedirs(outdir, exist_ok=True)

    # bitstream / probes: CLI > case file > default full-design location
    bit = _resolve(args.bit, base_dirs, WORKSPACE) if args.bit else _case_bitstream(case.get("bit"), base_dirs)
    ltx = _resolve(args.ltx, base_dirs, WORKSPACE) if args.ltx else _case_bitstream(case.get("ltx"), base_dirs)
    bit = bit or DEFAULT_BIT
    ltx = ltx or DEFAULT_LTX
    args.bit = bit
    args.ltx = ltx

    stim = case.get("stimulus")
    if not stim:
        print("ERROR: case file has no 'stimulus' field: %s" % case_path)
        return 1
    stim = _resolve(stim, base_dirs)
    max_samples = _as_int(case.get("max_samples"), None)
    if max_samples is None:
        max_samples = IQ_MAX_WORDS
    if max_samples > IQ_MAX_WORDS:
        print("ERROR: max_samples %d exceeds IQ BRAM capacity %d" % (max_samples, IQ_MAX_WORDS))
        return 1

    samples = parse_stimulus(stim, max_samples)
    if not samples:
        print("ERROR: no IQ samples parsed from %s" % stim)
        return 1
    iq_words_file = os.path.join(outdir, name + "_iq_words.hex")
    words = write_iq_hex(iq_words_file, samples)
    job = build_job(args, case, case_path, samples, iq_words_file, words)
    records_file = job.get("records_file") or os.path.join(outdir, name + "_records.txt")
    job["records_file"] = records_file
    job_path = os.path.join(outdir, name + "_job.json")
    H.write_json(job_path, job)

    print("stimulus : %s" % stim)
    print("samples  : %d (%d IQ bytes)" % (len(samples), 4 * len(samples)))
    print("iq words : %s" % iq_words_file)
    print("job      : %s" % job_path)
    print("bit      : %s" % bit)
    print("ltx      : %s" % ltx)

    result = {
        "schema": "board.result/1",
        "name": name,
        "case_file": case_path,
        "job_file": job_path,
        "outdir": outdir,
        "started": started,
        "stimulus": stim,
        "stimulus_sha256": H.sha256_file(stim),
        "samples": len(samples),
        "iq_bytes": 4 * len(samples),
        "iq_words_file": iq_words_file,
        "iq_words_sha256": H.sha256_file(iq_words_file),
        "max_samples": max_samples,
        "bit": bit,
        "bit_exists": os.path.isfile(bit),
        "bit_bytes": os.path.getsize(bit) if os.path.isfile(bit) else 0,
        "ltx": ltx,
        "ltx_exists": os.path.isfile(ltx),
        "records_file": records_file,
        "mode": "dry" if args.dry else ("prepare" if args.no_run else "hardware"),
        "status": "PREPARED",
        "error": "",
        "checks": [],
        "tcl_result": None,
    }

    if case.get("expect"):
        result["expected"] = case["expect"]
    result["burst_len_words"] = _as_int(args.max_beats, 256)
    result["verify_iq_full"] = 1 if case.get("verify_iq_full", 1) else 0

    if args.no_run:
        result["status"] = "PREPARED"
        H.write_json(os.path.join(outdir, "board_result.json"), result)
        print("PREPARED: no Vivado run requested (--no-run); files in %s" % outdir)
        return 3

    try:
        vivado = H.find_vivado(args.vivado)
    except FileNotFoundError as exc:
        result["status"] = "ERROR"
        result["error"] = str(exc)
        H.write_json(os.path.join(outdir, "board_result.json"), result)
        print("ERROR: %s" % exc)
        return 1

    timeout_s = args.timeout_s if args.timeout_s is not None else _as_int(case.get("timeout_s"), 1800)
    tcl_script = os.path.join(HERE, "board_case_hwaxi.tcl")
    log_path = os.path.join(outdir, name + "_vivado.log")
    tcl_args = [
        "-case", job_path,
        "-outdir", outdir,
        "-name", name,
        "-bit", bit,
        "-ltx", ltx,
        "-url", args.url,
        "-device", args.device,
        "-max-beats", str(args.max_beats),
    ]
    if args.dry:
        tcl_args += ["-dry", "1"]
    if args.no_program:
        tcl_args += ["-no-program", "1"]
    if args.cable:
        tcl_args += ["-cable", args.cable]

    launcher = H.write_launcher(
        vivado=vivado, tcl_script=tcl_script, tcl_args=tcl_args,
        outdir=outdir, name=name, log_path=log_path,
    )
    print("launcher : %s" % launcher)
    print("running batch Vivado (hard timeout %.0f s) ..." % timeout_s)
    run = H.run_launcher(launcher, timeout_s, log_path)
    log_text = H.read_text(log_path)
    tcl_result = H.parse_result_json(log_text)
    checks = H.parse_check_lines(log_text)
    result["tcl_result"] = tcl_result
    result["checks"] = checks
    result["vivado"] = {
        "vivado": vivado,
        "launcher": launcher,
        "log": log_path,
        "log_bytes": os.path.getsize(log_path) if os.path.isfile(log_path) else 0,
        "exit_code": run["exit_code"],
        "timed_out": run["timed_out"],
        "elapsed_s": run["elapsed_s"],
        "timeout_s": timeout_s,
    }

    status = "ERROR"
    error = ""
    if run["timed_out"]:
        status = "TIMEOUT"
        error = "batch Vivado exceeded the hard timeout of %.0f s and was killed (taskkill /T)" % timeout_s
    elif tcl_result is None:
        status = "ERROR"
        error = "no RESULT_JSON line in the Vivado log (exit code %r)" % (run["exit_code"],)
    else:
        status = str(tcl_result.get("status", "ERROR"))
        error = str(tcl_result.get("error", ""))
        if status not in ("PASS", "FAIL", "ERROR", "DRY_RUN"):
            status = "ERROR"

    # validate the records file when the hardware run claims success
    records_info = None
    if tcl_result is not None and tcl_result.get("status") == "PASS":
        nrec = _as_int(tcl_result.get("records"), 0)
        records_info = validate_records_file(
            records_file, nrec, len(samples), bool(job.get("end_record_check", 1))
        )
        result["records"] = records_info
        if records_info.get("error"):
            if status == "PASS":
                status = "FAIL"
            error = (error + "; " if error else "") + records_info["error"]
        # cross-check S2MM_LENGTH vs record count and sample count
        s2mm_len = _as_int(tcl_result.get("s2mm_length"), -1)
        if records_info.get("count") is not None and s2mm_len >= 0 and s2mm_len // 8 != records_info.get("count", -1):
            status = "FAIL"
            error = (error + "; " if error else "") + "S2MM_LENGTH/8 != records file line count"
        try:
            bridge_samples = _as_int(tcl_result.get("reg_bridge_samples"), -1)
        except Exception:
            bridge_samples = -1
        if bridge_samples >= 0 and bridge_samples != len(samples):
            status = "FAIL"
            error = (error + "; " if error else "") + (
                "bridge SAMPLES=%d but stimulus has %d samples" % (bridge_samples, len(samples))
            )
        underflow = _as_int(tcl_result.get("reg_bridge_underflow"), 0)
        drops = _as_int(tcl_result.get("reg_bridge_drops"), 0)
        if underflow or drops:
            error = (error + "; " if error else "") + "bridge underflow=%d drops=%d" % (underflow, drops)

    # ---- expectations from the case file ("expect": PKTS/FCS_OK/records/...) ----
    expect = case.get("expect") or {}
    expect_checks = []
    if tcl_result is not None and expect:
        expect_checks, expect_failures = validate_expectations(expect, tcl_result)
        result["expected"] = expect
        if expect_failures:
            if status == "PASS":
                status = "FAIL"
            error = (error + "; " if error else "") + "expectation mismatch: " + "; ".join(expect_failures)

    # ---- golden record comparator (`5_board/golden/compare_records.py`) ----
    comparator = None
    if tcl_result is not None and tcl_result.get("status") == "PASS" and records_info is not None \
            and not records_info.get("error") and not args.no_compare:
        comparator = run_comparator(case, case_path, records_file, len(samples), tcl_result, outdir)
        if comparator is not None:
            result["comparator"] = comparator
            if comparator.get("verdict") != "PASS":
                status = "FAIL" if comparator.get("exit_code") == 1 else "ERROR"
                error = (error + "; " if error else "") + (
                    "record comparator %s: %s" % (comparator.get("verdict"), comparator.get("error") or "see compare_result.json")
                )

    result["checks"] = checks + expect_checks

    # ---- per-phase timings, burst length and IQ readback-verification facts ----
    def _tfield(key):
        return tcl_result.get(key) if tcl_result is not None else None

    result["timings"] = {
        "program_ms": _tfield("program_ms"),
        "iq_write_ms": _tfield("iq_write_ms"),
        "iq_verify_ms": _tfield("iq_verify_ms"),
        "reg_writes_ms": _tfield("reg_writes_ms"),
        "settle_ms": _tfield("settle_ms"),
        "end_wait_ms": _tfield("end_wait_ms"),
        "dma_wait_ms": _tfield("dma_wait_ms"),
        "records_read_ms": _tfield("records_read_ms"),
        "tcl_elapsed_s": _tfield("elapsed_s"),
        "vivado_wall_s": run["elapsed_s"],
    }
    result["burst_len_words"] = _tfield("burst_len_words") or _tfield("max_burst_beats")
    result["iq_verify"] = {
        "mode": _tfield("iq_verify_mode"),
        "words_checked": _tfield("iq_verify_words"),
        "head_words": _tfield("iq_verify_head_words"),
        "tail_words": _tfield("iq_verify_tail_words"),
        "mismatches": _tfield("iq_verify_mismatches"),
        "ok": _tfield("iq_verify_ok"),
        "ms": _tfield("iq_verify_ms"),
    }
    result["status"] = status
    result["error"] = error
    result["finished"] = now_iso()
    result["elapsed_s"] = round(time.time() - t0, 2)
    H.write_json(os.path.join(outdir, "board_result.json"), result)

    print("")
    print("RESULT: %s   (%s)" % (status, result["elapsed_s"]))
    if tcl_result is not None:
        for key in (
            "end_status", "dma_status", "s2mm_length", "records", "sample_count",
            "bridge_samples", "reg_bridge_samples", "reg_bridge_status",
            "reg_bridge_records", "reg_bridge_underflow", "reg_bridge_drops",
            "reg_bridge_pkts", "reg_bridge_fcs_ok", "reg_bridge_id",
            "reg_dma_s2mm_dmasr", "reg_status_id",
        ):
            if key in tcl_result:
                print("  %-22s %s" % (key, tcl_result[key]))
    if records_info:
        print("  records file           %s (%s lines)" % (records_info["file"], records_info["count"]))
    for c in result.get("checks") or []:
        print("  CHECK %-16s %-8s %s" % (c["id"], c["status"], c["detail"][:120]))
    if result.get("iq_verify"):
        iv = result["iq_verify"]
        print("  IQ verify              mode=%s words=%s mismatches=%s (%s ms)" % (
            iv.get("mode"), iv.get("words_checked"), iv.get("mismatches"), iv.get("ms")))
    if result.get("timings"):
        tm = result["timings"]
        print("  timings ms             program=%s iq_write=%s iq_verify=%s regs=%s end_wait=%s dma_wait=%s records_read=%s burst=%s" % (
            tm.get("program_ms"), tm.get("iq_write_ms"), tm.get("iq_verify_ms"), tm.get("reg_writes_ms"),
            tm.get("end_wait_ms"), tm.get("dma_wait_ms"), tm.get("records_read_ms"), result.get("burst_len_words")))
    if comparator is not None:
        print("  comparator             case=%s verdict=%s json=%s" % (
            comparator.get("case"), comparator.get("verdict"), comparator.get("json")))
    if status in ("PASS", "DRY_RUN"):
        print("board_result.json: %s" % os.path.join(outdir, "board_result.json"))
        return 0 if status == "PASS" else 3
    print("result json: %s" % os.path.join(outdir, "board_result.json"))
    print("---- last 30 lines of %s ----" % log_path)
    for line in H.tail(log_path, 30).splitlines():
        print("  " + line)
    return 2 if status == "TIMEOUT" else 1


if __name__ == "__main__":
    sys.exit(main())
