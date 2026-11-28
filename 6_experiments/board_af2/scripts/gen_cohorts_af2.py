#!/usr/bin/env python3
"""Generate the stage S (screening, packets 0..39) or stage M (main, packets 40..239) board cohorts of campaign 2.

Imports af_stimuli.py UNCHANGED from the A-F PER pilot folder (6_experiments/af_per/scripts).  One board batch = 10 consecutive packets = one stimulus file.
MCS3 stride 2100 samples (21,000 per batch), MCS7 stride 1620 samples (16,200 per batch).
MCS3 has 200 waveform templates only; main indices 200..239 reuse templates 0..39 (the records list handed to build_case is
extended by records[:40]; build_case itself is untouched).  Disclosed in the design and README.

usage: gen_cohorts_af2.py S    [--root work/board_af2]
       gen_cohorts_af2.py M analysis/selected_points.json    [--root work/board_af2]
Output: <root>/stimuli/<stage>/<case_id>/{stimulus.txt,packet_manifest.json}, <root>/plans/stage<stage>_cases.json
Needs the A-F banks (release asset tgn_af_banks) and the two MATLAB-generated waveform libraries (see ../README.md); about 20-35 s for either stage as recorded.
The recorded case lists are plans/stage{S,M}_cases.json of this folder: the stimulus SHA-256 values in them are the yardstick for a regeneration.
"""
import argparse
import gc
import hashlib
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(next(p for p in HERE.parents if (p / "tools" / "repo_root.py").is_file()) / "tools"))
import repo_root as rr  # noqa: E402

REPO = rr.repo_root(HERE)
sys.path.insert(0, str(REPO / "6_experiments" / "af_per" / "scripts"))
import af_stimuli as S  # noqa: E402

BATCH = 10
PROFILES = ["A", "B", "C", "D", "E", "F"]
GRID = {3: [8, 10, 12, 14, 16, 18, 20], 7: [20, 24, 28, 32, 36]}
STRIDE = {3: 2100, 7: 1620}


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def rel_path(p):
    """Repository-relative POSIX path (the recorded case lists carry such paths below work/board_af2); an absolute path only outside the repository."""
    try:
        return Path(p).resolve().relative_to(REPO).as_posix()
    except ValueError:
        return str(Path(p).resolve())


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("stage", choices=["S", "M"])
    ap.add_argument("selected", nargs="?", default=None, help="stage M: analysis/selected_points.json written by select_points.py")
    ap.add_argument("--root", type=Path, default=REPO / "work" / "board_af2")
    a = ap.parse_args()
    OUT = a.root.resolve()
    stage = a.stage
    t0 = time.time()
    if stage == "S":
        base, nbatch = 0, 4
        points = [(p, m, s) for p in PROFILES for m in (3, 7) for s in GRID[m]]
    else:
        if a.selected is None:
            raise SystemExit("stage M needs the selected_points.json of select_points.py")
        base, nbatch = 40, 20
        sel = json.loads(Path(a.selected).read_text(encoding="utf-8"))
        points = [(r["profile"], int(r["mcs"]), float(s)) for r in sel["groups"] for s in r["main_snr_db"]]
        points = [(p, m, int(s) if float(s).is_integer() else s) for p, m, s in points]
    records, wsha = {}, {}
    for m in (3, 7):
        rec, wsha[m] = S.waveform_records(m)
        records[m] = rec + rec[:40] if m == 3 else rec   # MCS3: 200 templates -> 240 (indices 200..239 reuse 0..39)
        assert len(records[m]) >= base + nbatch * BATCH
    cases = []
    for profile in PROFILES:
        pts = [(m, s) for p, m, s in points if p == profile]
        if not pts:
            continue
        bank = S.load_test_bank(profile)
        for k in ("train_cir", "val_cir", "train_seed", "val_seed"):
            bank.pop(k, None)
        for mcs, snr in pts:
            for b in range(nbatch):
                cid = f"{stage}_{profile}_m{mcs}_snr{snr:g}_b{b:03d}"
                dest = OUT / "stimuli" / stage / cid
                idx = list(range(base + b * BATCH, base + (b + 1) * BATCH))
                if not dest.exists():
                    S.build_case(dest, profile=profile, mcs=mcs, segments=[(float(snr), idx)], bank=bank,
                                 records=records[mcs], set_name="main")
                man = dest / "packet_manifest.json"
                m = json.loads(man.read_text(encoding="utf-8"))
                lines = sum(1 for ln in (dest / "stimulus.txt").read_text().splitlines() if len(ln.split()) == 2)
                assert len(m["packets"]) == BATCH and m["stride_samples"] == STRIDE[mcs] and lines == BATCH * STRIDE[mcs], (cid, lines)
                assert [p["packet_index"] for p in m["packets"]] == idx
                cases.append(dict(case_id=cid, point=f"{profile}_m{mcs}_snr{snr:g}", stage=stage, profile=profile, mcs=mcs,
                                  snr_db=float(snr), batch=b, first_packet_index=idx[0],
                                  stimulus=rel_path(dest / "stimulus.txt"), stimulus_sha256=m["stimulus_sha256"],
                                  manifest=rel_path(man), manifest_sha256=sha(man), samples=lines, expected_pkts=BATCH,
                                  iq_bytes=4 * lines, packet_ids=[p["packet_id"] for p in m["packets"]],
                                  waveform_ids=[p["waveform_id"] for p in m["packets"]],
                                  channel_ids=[p["channel_id"] for p in m["packets"]],
                                  clipped_components=m["clipped_components"]))
        print(f"{stage} profile {profile}: {len(pts)} points done, t={time.time() - t0:.0f}s", flush=True)
        del bank
        gc.collect()
    doc = dict(schema="p0_2.board_per_cases/1", purpose=f"campaign 2 stage {stage}", stage=stage,
               generator="6_experiments/af_per/scripts/af_stimuli.py (unchanged)",
               first_packet_index=base, batches_per_point=nbatch, packets_per_batch=BATCH,
               waveform_manifest_sha256={str(k): v for k, v in wsha.items()}, total_batches=len(cases),
               total_packets=len(cases) * BATCH,
               point_list=sorted({c["point"] for c in cases}), cases=cases)
    out = OUT / "plans" / f"stage{stage}_cases.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
    print("cases:", len(cases), "sha256", sha(out), "wall", round(time.time() - t0), "s")


if __name__ == "__main__":
    main()
