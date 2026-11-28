"""Reproduction check of the fixed-point experiment: a stratified subset of the integer model against the recorded outputs.

For each of the nine SNR points the script picks --per-snr evenly spaced test pairs (default 32, 288 pairs), runs the
independent integer model (check_integer_model.infer, the reference of the RTL verification) on them, and compares the
result with the recorded per-sample integer outputs (per_sample.npz, same sample ids):

  * sample ids of the dataset rows equal the recorded ids                 (inputs are the recorded ones)
  * integer H (52 active tones, 64 bins) identical, component by component (max deviation in LSB; expected 0)
  * integer scalars noise, snr_q4, g_q15, rms_q identical                 (expected 0 differing)
  * per-sample NMSE of the integer estimate equals the recorded NMSE      (max |difference| in dB)
  * the six MEM files parse to the word arrays the RTL verification used  (counts reported)
With --float the PyTorch fp32 estimate of the repository checkpoint is also computed on the subset (1 thread) and its
per-sample NMSE compared with the recorded fp32 NMSE; the subset macro of (integer - float) is printed.

usage (repository root):
  python -B 6_experiments/fixedpoint/check_subset.py [--per-snr 32] [--float] [--out work/fixedpoint/check_subset]
  python -B 6_experiments/fixedpoint/check_subset.py --dry      # list the selection, check inputs, run nothing

Exit status 0 only if every integer output is bit-identical. Cost: about 0.24 s per pair (about 75 s for the default).
"""
import argparse
import json
import platform
import sys
import time
sys.dont_write_bytecode = True
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (DEFAULT_CKPT, DEFAULT_DATA, DEFAULT_OUT, DEFAULT_PARAMS, RECORDED, ROOT, check_out,  # noqa: E402
                    load_params, load_test, nmse_ratio, raw_int16, rel, run_integer_rows, sha256_file)


def select_rows(snr, per_snr):
    rows = []
    for s in np.unique(snr):
        idx = np.flatnonzero(snr == s)
        pick = np.unique(np.round(np.linspace(0, len(idx) - 1, per_snr)).astype(int))
        rows.append(idx[pick])
    return np.concatenate(rows)


def macro_db(ratio, snr):
    return float(10 * np.log10(np.mean([ratio[snr == s].mean() for s in np.unique(snr)])))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--per-snr", type=int, default=32)
    ap.add_argument("--data", default=str(DEFAULT_DATA))
    ap.add_argument("--params", default=str(DEFAULT_PARAMS))
    ap.add_argument("--recorded", default=str(RECORDED / "per_sample.npz"))
    ap.add_argument("--checkpoint", default=str(DEFAULT_CKPT))
    ap.add_argument("--float", dest="do_float", action="store_true", help="also check the PyTorch fp32 estimate")
    ap.add_argument("--out", default=str(DEFAULT_OUT / "check_subset"))
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args(argv)
    cmd = "python -B 6_experiments/fixedpoint/check_subset.py " + " ".join(argv if argv is not None else sys.argv[1:])

    rec = np.load(a.recorded, allow_pickle=False)
    d = load_test(a.data)
    N = len(d["h1"])
    if len(rec["sample_id"]) != N:
        raise SystemExit("recorded per_sample.npz and dataset differ in length")
    rows = select_rows(d["snr_db"], a.per_snr)
    ids_equal = bool(np.array_equal(d["sample_id"][rows], rec["sample_id"][rows]))
    print(f"dataset {rel(a.data)}  pairs {N}  selected {len(rows)} ({a.per_snr} per SNR)  sample ids equal to recorded: {ids_equal}")
    if a.dry:
        print("rows:", rows.tolist())
        print("dry run: nothing executed")
        return 0 if ids_equal else 1
    out = check_out(a.out)

    params = load_params(a.params)
    raw = raw_int16(d)
    h, sc, secs = run_integer_rows(raw, rows, params, progress=48)
    rec_h = rec["integer_h"][rows].astype(np.complex128)
    dh = np.abs(h - rec_h)
    max_dev_lsb = float(max(np.abs((h - rec_h).real).max(), np.abs((h - rec_h).imag).max()))
    identical_samples = int(np.sum(dh.max(axis=1) == 0))
    scalar_diff = {k: int(np.sum(sc[k] != rec[f"int_{k}"][rows])) for k in sc}

    from paper_experiments.data import subset
    sub = subset(d, rows)
    ratio_int = nmse_ratio(h, sub)
    nmse_dev_db = float(np.abs(10 * np.log10(ratio_int) - 10 * np.log10(rec["nmse_integer_fixed_point"][rows])).max())
    snr = d["snr_db"][rows]
    result = {
        "command": cmd.strip(), "cwd": "repository root", "pairs": int(len(rows)), "per_snr": a.per_snr,
        "sample_ids_equal_recorded": ids_equal,
        "integer_seconds": secs, "integer_seconds_per_pair": secs / len(rows),
        "max_deviation_integer_h_lsb": max_dev_lsb, "samples_bit_identical": identical_samples,
        "integer_scalar_mismatches": scalar_diff,
        "max_abs_nmse_deviation_db": nmse_dev_db,
        "subset_macro_nmse_db": {"integer_recomputed": macro_db(ratio_int, snr),
                                 "integer_recorded": macro_db(rec["nmse_integer_fixed_point"][rows], snr),
                                 "float_fp32_recorded": macro_db(rec["nmse_float_pytorch_fp32"][rows], snr)},
        "mem_files": {name: len(words) for name, words in params.items()},
        "dataset_sha256": sha256_file(a.data),
        "python": platform.python_version(), "numpy": np.__version__,
    }
    if a.do_float:
        import torch
        torch.set_num_threads(1)
        from paper_experiments.models import load_checkpoint, predict
        model, _, _ = load_checkpoint(a.checkpoint, device="cpu")
        t = time.perf_counter()
        p32 = predict(model, sub, batch_size=128, device="cpu")
        ratio_f = nmse_ratio(p32, sub)
        dev_f = np.abs(10 * np.log10(ratio_f) - 10 * np.log10(rec["nmse_float_pytorch_fp32"][rows]))
        result["float_fp32"] = {"seconds": time.perf_counter() - t, "torch": torch.__version__,
                                "checkpoint": rel(a.checkpoint), "checkpoint_sha256": sha256_file(a.checkpoint),
                                "max_abs_nmse_deviation_db": float(dev_f.max()),
                                "subset_macro_float_recomputed_db": macro_db(ratio_f, snr),
                                "subset_macro_integer_minus_float_db": macro_db(ratio_int, snr) - macro_db(ratio_f, snr)}
    result["verdict"] = "PASS" if (ids_equal and max_dev_lsb == 0 and identical_samples == len(rows)
                                    and not any(scalar_diff.values())) else "FAIL"
    (out / "check_subset.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))
    return 0 if result["verdict"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
