"""Pure helpers of the board power measurement (no hardware access, no side effects on import).

The bare-metal System Controller application (ps_app/) logs, for every sample, the INA226
bus-voltage and shunt-voltage registers of eight rails into a DDR ring buffer at 0x01000000:

    header  32 bytes  : magic 'PWOR' (0x504F5752), version, count, errors, nrails, status, 2 reserved words
    sample  36 bytes  : uint32 idx, 8 x uint16 bus (1.25 mV LSB), 8 x uint16 shunt (2.5 uV LSB)

Power of a rail = V_bus * |V_shunt / R_shunt|.  Shunt values are those of the ZCU102 device tree
(VCCINT 2 mOhm, all other monitored rails 5 mOhm).  The reported figure is the regulator-output
power of the monitored rails, not wall power.
"""
from __future__ import annotations

import struct
from pathlib import Path

MAGIC = 0x504F5752
HEADER_BYTES = 32
SAMPLE_BYTES = 36
BUS_LSB_V = 1.25e-3
SHUNT_LSB_V = 2.5e-6

# (name, category, INA226 I2C address, shunt resistance in mOhm)
RAILS = [("VCCINT", "PL", 0x40, 2.0), ("VCCBRAM", "PL", 0x41, 5.0), ("VCCAUX", "PL", 0x42, 5.0),
         ("VCC1V2", "PL", 0x43, 5.0), ("VCC3V3", "PL", 0x44, 5.0),
         ("VCCPSINTFP", "PS", 0x40, 5.0), ("VCCPSINTLP", "PS", 0x41, 5.0), ("VCCPSAUX", "PS", 0x42, 5.0)]
NR = len(RAILS)


def signed16(v: int) -> int:
    return v - 0x10000 if v & 0x8000 else v


def parse_log(path, expect=None) -> dict:
    """Parse a dumped power log; samples = [(idx, bus[8], shunt[8])]."""
    raw = Path(path).read_bytes()
    magic, version, cnt, errors, nrails, status = struct.unpack_from("<IIIIII", raw, 0)
    if magic != MAGIC:
        raise ValueError("bad magic %#x" % magic)
    cnt = min(cnt, (len(raw) - HEADER_BYTES) // SAMPLE_BYTES)
    samples = []
    for i in range(cnt):
        off = HEADER_BYTES + i * SAMPLE_BYTES
        idx, = struct.unpack_from("<I", raw, off)
        bus = struct.unpack_from("<8H", raw, off + 4)
        shunt = struct.unpack_from("<8H", raw, off + 20)
        samples.append((idx, bus, shunt))
    return {"count": cnt, "expect": expect, "errors": errors, "status": status,
            "version": version, "nrails": nrails, "samples": samples}


def stats(samples, lo: int, hi: int):
    """Per-rail mean/std/min/max power over the samples with lo <= idx < hi; PL/PS sums of the means."""
    sel = [s for s in samples if lo <= s[0] < hi]
    if not sel:
        return None
    res = {"samples": len(sel), "idx_lo": sel[0][0], "idx_hi": sel[-1][0], "rails": {}}
    pl, ps = [], []
    for k, (name, cat, _addr, mohm) in enumerate(RAILS):
        pw, bv = [], []
        for _, b, sh in sel:
            if b[k] == 0xFFFF or sh[k] == 0xFFFF:
                continue
            v = b[k] * BUS_LSB_V
            i = signed16(sh[k]) * SHUNT_LSB_V / (mohm * 1e-3)
            bv.append(v)
            pw.append(v * abs(i))
        if pw:
            n = len(pw)
            mean = sum(pw) / n
            var = sum((x - mean) ** 2 for x in pw) / max(1, n - 1)
            res["rails"][name] = {"category": cat, "mean_w": mean, "std_w": var ** 0.5,
                                  "min_w": min(pw), "max_w": max(pw), "mean_v": sum(bv) / len(bv)}
            (pl if cat == "PL" else ps).append(mean)
    res["pl_power_w"] = sum(pl) if pl else None
    res["ps_power_w"] = sum(ps) if ps else None
    return res


def phase_bounds(steps: dict, final_count: int) -> dict:
    """Sample-index windows of the five phases from the header counts read between the steps.

    boot                    -> count at the first header read (app already running, PL not programmed)
    programmed_idle_start   -> count right after the PL was programmed
    programmed_idle_end     -> count after the 20 s programmed-idle wait
    campaign_end            -> count after the 160-batch PER campaign
    """
    c0 = steps["boot"]["count"]
    c1 = steps["programmed_idle_start"]["count"]
    c2 = steps["programmed_idle_end"]["count"]
    c3 = steps["campaign_end"]["count"]
    return {"pl_unprogrammed_idle": (0, c0),
            "bitstream_programming": (c0, c1),
            "programmed_idle": (c1, c2),
            "load_campaign": (c2, c3),
            "post_campaign_idle": (c3, final_count)}


def phase_stats(log: dict, steps: dict) -> dict:
    bounds = phase_bounds(steps, log["count"])
    return {name: stats(log["samples"], lo, hi) for name, (lo, hi) in bounds.items()}


def summary_from_phases(ph: dict) -> dict:
    """The headline numbers of SC_POWER_SUMMARY.md (watts) from the phase statistics."""
    def val(name, key="pl_power_w"):
        v = ph.get(name) or {}
        return v.get(key)
    return {
        "measured_pl_unprogrammed_w": val("pl_unprogrammed_idle"),
        "measured_pl_programmed_idle_w": val("programmed_idle"),
        "measured_pl_load_w": val("load_campaign"),
        "measured_pl_post_idle_w": val("post_campaign_idle"),
        "measured_ps_idle_w": val("programmed_idle", "ps_power_w"),
        "measured_ps_load_w": val("load_campaign", "ps_power_w"),
        "measured_total_rails_idle_w": (val("programmed_idle") or 0) + (val("programmed_idle", "ps_power_w") or 0),
        "measured_total_rails_load_w": (val("load_campaign") or 0) + (val("load_campaign", "ps_power_w") or 0),
    }
