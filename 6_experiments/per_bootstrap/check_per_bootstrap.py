#!/usr/bin/env python3
"""CPU check of the pooled packet-error reductions of the manuscript (Sec. VI-C): about 5 s, numpy only.

What it does
  1. verifies every file of RECORDED.sha256 (sha-256 of the recorded results of this folder);
  2. recomputes the three point sets from the recorded per-packet table with the same code and seed as the recorded run;
  3. compares with the recorded `recorded/result.txt`: error counts equal, point reductions within 0.05 percentage points
     (the printed rounding), interval ends within 0.3 percentage points (Monte-Carlo tolerance: the intervals are percentiles of
     20,000 resamples, identical for the numpy version of the recorded run, a few tenths of a point apart for another random stream);
  4. recomputes the channel-cluster bootstrap (per_cluster_bootstrap_channel.py, 200 clusters, 20,000 resamples) and
     compares it with recorded/channel_cluster_result.json;
  5. compares with the numbers the manuscript prints: 387 / 485 / 627 errors, 20.2 % [14.8, 25.6] and 38.3 % [33.7, 43.0]
     (waterfall points, channel clusters, 10^6 resamples), and 609 / 707 / 869 errors, 13.9 % and 29.9 % (eight board points;
     point estimates).
With --campaign-root DIR the compact table and the channel-id table are rebuilt from the three campaign files below DIR and
compared with the recorded tables.  Exit status 0 = all checks inside tolerance, 1 = a check failed.

    python -B 6_experiments/per_bootstrap/check_per_bootstrap.py
    python -B 6_experiments/per_bootstrap/check_per_bootstrap.py --campaign-root work/cpp_per_results     # asset cpp_per_results
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import per_cluster_bootstrap as pcb  # noqa: E402
import per_cluster_bootstrap_channel as pcc  # noqa: E402

TOL_POINT = 0.05        # percentage points (printed with one decimal)
TOL_INTERVAL = 0.3      # percentage points (Monte-Carlo tolerance of the percentile ends)
# printed intervals of the manuscript: channel clusters, 10^6 resamples
CHANNEL = dict(errors=(387, 485, 627), ow=20.2, ow_ci=(14.8, 25.6), ls=38.3, ls_ci=(33.7, 43.0))
MANUSCRIPT = {
    "waterfall 5 points": dict(errors=(387, 485, 627), ow=20.2, ls=38.3),
    "eight points that the board also ran (point estimates, no interval)": dict(errors=(609, 707, 869), ow=13.9, ls=29.9),
}
PARSE = re.compile(r"^(?P<name>.+?) \| clusters (?P<n>\d+) \| errors rg/ow/ls \[(?P<e>[\d ]+)\] \| reduction vs openwifi "
                   r"(?P<ow>[\d.]+)%(?: \[(?P<owlo>[\d.]+), (?P<owhi>[\d.]+)\])? \| vs LS (?P<ls>[\d.]+)%(?: \[(?P<lslo>[\d.]+), (?P<lshi>[\d.]+)\])?\s*$")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for blk in iter(lambda: fh.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()


def verify_recorded() -> list:
    bad = []
    listing = HERE / "RECORDED.sha256"
    if not listing.is_file():
        return ["RECORDED.sha256 missing"]
    n = 0
    for ln in listing.read_text(encoding="utf-8").splitlines():
        if not ln.strip():
            continue
        digest, rel = ln.split(None, 1)
        f = HERE / rel.strip()
        n += 1
        if not f.is_file():
            bad.append("missing " + rel.strip())
        elif sha256_file(f) != digest.lower():
            bad.append("hash differs " + rel.strip())
    print("RECORDED.sha256: %d files %s" % (n, "all match" if not bad else "PROBLEMS"))
    return bad


def parse_lines(text: str) -> dict:
    out = {}
    for ln in text.splitlines():
        m = PARSE.match(ln)
        if m:
            d = m.groupdict()
            out[d["name"]] = dict(n=int(d["n"]), errors=tuple(int(x) for x in d["e"].split()), ow=float(d["ow"]), ls=float(d["ls"]),
                                  ow_ci=None if d["owlo"] is None else (float(d["owlo"]), float(d["owhi"])),
                                  ls_ci=None if d["lslo"] is None else (float(d["lslo"]), float(d["lshi"])))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--campaign-root", type=Path, default=None, help="rebuild the compact table from the campaign files below DIR and compare")
    a = ap.parse_args(argv)
    fails = verify_recorded()

    table = HERE / "recorded" / "per_packet_cpp.csv"
    V = pcb.load_table(table)
    res = {name: pcb.line(name, r) for name, r in pcb.run(V)}
    got = parse_lines("\n".join(res.values()))
    rec = parse_lines((HERE / "recorded" / "result.txt").read_text(encoding="utf-8"))
    worst_point = worst_int = 0.0
    for name, r in rec.items():
        g = got.get(name)
        if g is None:
            fails.append("point set missing in the recomputation: " + name)
            continue
        if g["errors"] != r["errors"] or g["n"] != r["n"]:
            fails.append("%s: errors %s clusters %d (recorded %s, %d)" % (name, g["errors"], g["n"], r["errors"], r["n"]))
        for key in ("ow", "ls"):
            d = abs(g[key] - r[key])
            worst_point = max(worst_point, d)
            if d > TOL_POINT + 1e-9:
                fails.append("%s: %s reduction %.1f vs recorded %.1f" % (name, key, g[key], r[key]))
            for end in range(2):
                d = abs(g[key + "_ci"][end] - r[key + "_ci"][end])
                worst_int = max(worst_int, d)
                if d > TOL_INTERVAL + 1e-9:
                    fails.append("%s: %s interval end %d %.1f vs recorded %.1f" % (name, key, end, g[key + "_ci"][end], r[key + "_ci"][end]))
    print("recorded result.txt: %d point sets compared; worst point deviation %.2f points, worst interval-end deviation %.2f points"
          % (len(rec), worst_point, worst_int))
    for name, want in MANUSCRIPT.items():
        g = got.get(name)
        if g is None or g["errors"] != want["errors"]:
            fails.append("manuscript errors for '%s': %s vs %s" % (name, None if g is None else g["errors"], want["errors"]))
            continue
        for key in ("ow", "ls"):
            if abs(g[key] - want[key]) > TOL_POINT + 1e-9:
                fails.append("manuscript %s reduction for '%s': %.1f vs %.1f" % (key, name, g[key], want[key]))
            if key + "_ci" in want:
                for end in range(2):
                    if abs(g[key + "_ci"][end] - want[key + "_ci"][end]) > TOL_INTERVAL + 1e-9:
                        fails.append("manuscript %s interval end for '%s'" % (key, name))
        print("manuscript Sec. VI-C '%s': errors %s, reductions %.1f %% / %.1f %%  -> %s" % (
            name, g["errors"], g["ow"], g["ls"], "inside tolerance"))

    # channel-cluster bootstrap: the printed intervals
    CH = pcc.load_map(HERE / "recorded" / "channel_ids.csv")
    out = pcc.compute(V, CH)
    old = json.loads((HERE / "recorded" / "channel_cluster_result.json").read_text(encoding="utf-8"))
    for name, _ in pcc.SETS:
        g, r = out[name], old[name]
        if g["errors_rg_ow_ls"] != r["errors_rg_ow_ls"] or g["clusters"] != r["clusters"]:
            fails.append("channel clusters %s: errors / clusters differ from the recorded file" % name)
        for key in ("ci95_vs_openwifi_pct", "ci95_vs_ls_pct"):
            if max(abs(x - y) for x, y in zip(g[key], r[key])) > TOL_INTERVAL:
                fails.append("channel clusters %s: %s %s vs recorded %s" % (name, key, g[key], r[key]))
    (red_ow, ci_ow), (red_ls, ci_ls) = pcc.manuscript_intervals(pcc.build(V, CH, pcb.WF))
    w = out["waterfall_5_points"]
    if w["clusters"] != 200 or tuple(w["errors_rg_ow_ls"]) != CHANNEL["errors"]:
        fails.append("channel clusters: %d clusters, errors %s" % (w["clusters"], w["errors_rg_ow_ls"]))
    for label, got_v, want_v, tol in (("openwifi reduction", [red_ow], [CHANNEL["ow"]], TOL_POINT),
                                      ("LS reduction", [red_ls], [CHANNEL["ls"]], TOL_POINT),
                                      ("openwifi interval", ci_ow, CHANNEL["ow_ci"], TOL_INTERVAL),
                                      ("LS interval", ci_ls, CHANNEL["ls_ci"], TOL_INTERVAL)):
        if max(abs(x - y) for x, y in zip(got_v, want_v)) > tol + 1e-9:
            fails.append("manuscript %s: %s vs printed %s" % (label, got_v, want_v))
    print("manuscript Sec. VI-C, 200 channel clusters, 10^6 resamples: vs openwifi %.1f %% [%.1f, %.1f]; vs LS %.1f %% [%.1f, %.1f]"
          % (red_ow, *ci_ow, red_ls, *ci_ls))

    if a.campaign_root is not None:
        if pcc.map_from_campaigns(a.campaign_root) != CH:
            fails.append("the channel ids of %s differ from recorded/channel_ids.csv" % a.campaign_root)
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "per_packet_cpp.csv"
            rc = subprocess.run([sys.executable, "-B", str(HERE / "extract_per_packet.py"), "--campaign-root", str(a.campaign_root),
                                 "--out", str(out)], capture_output=True, text=True)
            if rc.returncode != 0:
                fails.append("extract_per_packet.py failed: " + rc.stderr.strip()[-300:])
            elif out.read_bytes() != table.read_bytes():
                fails.append("the table rebuilt from %s differs from recorded/per_packet_cpp.csv" % a.campaign_root)
            else:
                print("compact table rebuilt from the campaign files: identical to recorded/per_packet_cpp.csv")

    if fails:
        print("FAIL")
        for f in fails:
            print("  -", f)
        return 1
    print("PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
