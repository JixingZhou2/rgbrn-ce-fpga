#!/usr/bin/env python3
"""Channel-cluster bootstrap of the pooled packet-error reductions (the intervals the manuscript prints, Sec. VI-C).

MCS3 and MCS7 replay the SAME 200 channel realisations, so all packets of one channel (every SNR point of both MCS) form
one cluster: 200 clusters.  per_cluster_bootstrap.py clusters by (MCS, waveform id), 400 clusters, which treats the two MCS
as independent; this script is the version the manuscript uses.  Percentile intervals; clusters are taken in the sorted
order of their channel identifiers.  Two resample counts are computed:
  * the manuscript's intervals: 10^6 resamples, numpy default_rng(1), drawn as 50 chunks of 20,000
    (20.2 % [14.8, 25.6] against the openwifi estimator, 38.3 % [33.7, 43.0] against LS);
  * the recorded run: 20,000 resamples, numpy default_rng(1) (recorded/channel_cluster_result.json; the upper end against
    the openwifi estimator rounds to 25.5 there).

Input (default): recorded/per_packet_cpp.csv and recorded/channel_ids.csv (mcs, waveform_id, channel_id).  With
--campaign-root DIR the three campaign per_packet.csv files of the asset cpp_per_results are read instead.

    python -B 6_experiments/per_bootstrap/per_cluster_bootstrap_channel.py                    # prints the result
    python -B 6_experiments/per_bootstrap/per_cluster_bootstrap_channel.py --out work/per_bootstrap/channel_cluster_result.json
    python -B 6_experiments/per_bootstrap/per_cluster_bootstrap_channel.py --campaign-root work/cpp_per_results --write-map work/per_bootstrap/channel_ids.csv

The recorded output (recorded/channel_cluster_result.json) also holds a second set named "eight_board_points" whose point
list is MCS3 9/10/11/13/15 dB and MCS7 20/22/25 dB.  That is NOT the eight-point board set of the manuscript (MCS3
9/10/11/13, MCS7 18/20/22/25 dB: 609 / 707 / 869 errors, see per_cluster_bootstrap.py); the manuscript quotes nothing from
it.  It is reproduced here only so that the recorded file can be compared as a whole.

Differences to the script of the recorded run (same clusters; the 20,000-resample numbers are identical): compact input
table instead of the campaign files in a fixed directory; options --out / --write-map; the 10^6-resample intervals are
printed in addition.  --out writes the 20,000-resample record in the recorded layout.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from math import comb
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import per_cluster_bootstrap as pcb  # noqa: E402

DEFAULT_MAP = HERE / "recorded" / "channel_ids.csv"
RECORD_SECOND_SET = [(3, 9.0), (3, 10.0), (3, 11.0), (3, 13.0), (3, 15.0), (7, 20.0), (7, 22.0), (7, 25.0)]
SETS = (("waterfall_5_points", pcb.WF), ("eight_board_points", RECORD_SECOND_SET))


def load_map(path):
    with open(path, encoding="utf-8-sig", newline="") as fh:
        return {(int(r["mcs"]), r["waveform_id"]): r["channel_id"] for r in csv.DictReader(fh)}


def map_from_campaigns(root):
    out = {}
    for rel in pcb.CAMPAIGN_FILES:
        with open(Path(root) / rel, encoding="utf-8-sig", newline="") as fh:
            for r in csv.DictReader(fh):
                out[(int(r["mcs"]), r["waveform_id"])] = r["channel_id"]
    return out


def build(V, CH, points):
    clus = {}
    for (m, s) in points:
        waves = sorted({k[2] for k in V if k[0] == m and k[1] == s and k[3] == "binary_cpp"})
        for w in waves:
            vec = clus.setdefault(CH[(m, w)], np.zeros(3))
            for i, mm in enumerate(pcb.METHODS.values()):
                v = V.get((m, s, w, mm))
                if v is not None:
                    vec[i] += v
    return np.array([clus[k] for k in sorted(clus)])


def sign_p(d):
    pos, neg = int((d > 0).sum()), int((d < 0).sum())
    m = pos + neg
    k = max(pos, neg)
    return pos, neg, min(1.0, 2.0 * sum(comb(m, i) for i in range(k, m + 1)) / 2.0 ** m)


def intervals(M, B=20000, seed=1):
    """Unrounded percent values: (reduction, [lo, hi]) against the openwifi estimator and against LS."""
    tot = M.sum(0)
    rng = np.random.default_rng(seed)
    n = len(M)
    idx = rng.integers(0, n, size=(B, n))
    t = M[idx].sum(1)                                   # B x 3
    out = []
    for col in (1, 2):
        r = 1 - t[:, 0] / t[:, col]
        out.append((float(100 * (1 - tot[0] / tot[col])),
                    [float(100 * np.percentile(r, 2.5)), float(100 * np.percentile(r, 97.5))]))
    return out


def manuscript_intervals(M, chunks=50, size=20000, seed=1):
    """intervals() with chunks * size = 10^6 resamples, drawn chunk by chunk from one generator (memory below 0.2 GB)."""
    tot = M.sum(0)
    rng = np.random.default_rng(seed)
    n = len(M)
    red = {1: [], 2: []}
    for _ in range(chunks):
        t = M[rng.integers(0, n, size=(size, n))].sum(1)
        for col in (1, 2):
            red[col].append(1 - t[:, 0] / t[:, col])
    out = []
    for col in (1, 2):
        r = np.concatenate(red[col])
        out.append((float(100 * (1 - tot[0] / tot[col])),
                    [float(100 * np.percentile(r, 2.5)), float(100 * np.percentile(r, 97.5))]))
    return out


def boot(V, CH, points, B=20000, seed=1):
    M = build(V, CH, points)
    tot = M.sum(0)
    (red_ow, ci_ow), (red_ls, ci_ls) = intervals(M, B, seed)
    pos, neg, p = sign_p(M[:, 1] - M[:, 0])
    posl, negl, pl = sign_p(M[:, 2] - M[:, 0])
    return {"clusters": int(len(M)), "errors_rg_ow_ls": [int(x) for x in tot],
            "reduction_vs_openwifi_pct": round(red_ow, 2), "ci95_vs_openwifi_pct": [round(x, 2) for x in ci_ow],
            "reduction_vs_ls_pct": round(red_ls, 2), "ci95_vs_ls_pct": [round(x, 2) for x in ci_ls],
            "channels_rg_fewer_vs_openwifi": pos, "channels_rg_more_vs_openwifi": neg, "sign_test_p_vs_openwifi": p,
            "channels_rg_fewer_vs_ls": posl, "channels_rg_more_vs_ls": negl, "sign_test_p_vs_ls": pl}


def compute(V, CH, B=20000, seed=1):
    out = {"resamples": B, "seed": seed}
    for name, pts in SETS:
        out[name] = boot(V, CH, pts, B, seed)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--table", type=Path, default=pcb.DEFAULT_TABLE)
    ap.add_argument("--map", type=Path, default=DEFAULT_MAP)
    ap.add_argument("--campaign-root", type=Path, default=None)
    ap.add_argument("--out", type=Path, default=None, help="write the JSON result here (must not exist)")
    ap.add_argument("--write-map", type=Path, default=None, help="with --campaign-root: write the channel-id table (must not exist)")
    a = ap.parse_args(argv)
    for p in (a.out, a.write_map):
        if p is not None and p.exists():
            raise SystemExit("refusing to overwrite " + str(p))
    if a.campaign_root:
        V, CH = pcb.load_campaigns(a.campaign_root), map_from_campaigns(a.campaign_root)
    else:
        V, CH = pcb.load_table(a.table), load_map(a.map)
    if a.write_map is not None:
        a.write_map.parent.mkdir(parents=True, exist_ok=True)
        with open(a.write_map, "w", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh, lineterminator="\n")
            w.writerow(["mcs", "waveform_id", "channel_id"])
            for (m, wave) in sorted(CH):
                w.writerow([m, wave, CH[(m, wave)]])
    out = compute(V, CH)
    print("distinct channel ids: %d | distinct (mcs, waveform) ids: %d" % (len(set(CH.values())), len(CH)))
    o = out["waterfall_5_points"]
    for label, fn in (("10^6 resamples (manuscript)", manuscript_intervals), ("20,000 resamples (recorded run)", intervals)):
        (red_ow, ci_ow), (red_ls, ci_ls) = fn(build(V, CH, pcb.WF))           # unrounded, so that each number is rounded once
        print("waterfall 5 points, %s | clusters %d | errors rg/ow/ls %s | vs openwifi %.1f%% [%.1f, %.1f] | vs LS %.1f%% [%.1f, %.1f]"
              % (label, o["clusters"], o["errors_rg_ow_ls"], red_ow, *ci_ow, red_ls, *ci_ls))
    print("  channels with fewer / more RG-BRN errors: vs openwifi %d / %d (sign test p = %.2g), vs LS %d / %d (p = %.2g)"
          % (o["channels_rg_fewer_vs_openwifi"], o["channels_rg_more_vs_openwifi"], o["sign_test_p_vs_openwifi"],
             o["channels_rg_fewer_vs_ls"], o["channels_rg_more_vs_ls"], o["sign_test_p_vs_ls"]))
    if a.out is not None:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
