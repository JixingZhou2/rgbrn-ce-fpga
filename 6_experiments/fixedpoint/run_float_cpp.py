"""Floating-point references on all test pairs: PyTorch fp32 (headline code path) and fp64, C++ double and float.

Single process, torch threads = 1. Outputs go to <out>/float_cpp/ (default work/fixedpoint/float_cpp); a C++ g++
(C++11) is needed unless --skip-cpp is given (search order: --compiler, $CXX, g++ on PATH, then the MinGW of Vivado:
$VIVADO, $CF_VIVADO, $HWAXI_VIVADO, $VIVADO_HOME or the vivado on PATH).
Cost on the paper run: fp32 107 s, fp64 218 s, C++ double / float 29 s each (compile + 10.8 s inference), 1 core.
The C++ inputs are the exact integer observations y (scale 1; the dataset values are integer valued).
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
from common import DEFAULT_CKPT, DEFAULT_DATA, DEFAULT_OUT, DEFAULT_WEIGHTS, check_out, load_test, rel, sha256_file  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=str(DEFAULT_OUT), help="output directory (never the tracked folder)")
    ap.add_argument("--data", default=str(DEFAULT_DATA))
    ap.add_argument("--checkpoint", default=str(DEFAULT_CKPT))
    ap.add_argument("--weights", default=str(DEFAULT_WEIGHTS), help="C++ weight header bound to --checkpoint")
    ap.add_argument("--compiler", default=None)
    ap.add_argument("--skip-cpp", action="store_true", help="PyTorch only")
    ap.add_argument("--limit", type=int, default=0, help="smoke test: only the first N pairs (not usable by analyze.py)")
    a = ap.parse_args(argv)
    import torch
    torch.set_num_threads(1)
    out = check_out(a.out) / "float_cpp"
    if out.exists():
        raise SystemExit(f"{out} exists; results are never overwritten")
    out.mkdir()
    d = load_test(a.data)
    if a.limit:
        from paper_experiments.data import subset
        d = subset(d, np.arange(a.limit))
    N = len(d["h1"])
    res = {"n": N, "checkpoint": rel(a.checkpoint), "checkpoint_sha256": sha256_file(a.checkpoint)}

    from paper_experiments.models import load_checkpoint, predict, predict_precision
    model, cfg, _ = load_checkpoint(a.checkpoint, device="cpu")
    t = time.perf_counter()
    p32 = predict(model, d, batch_size=128, device="cpu")          # the code path of the headline evaluation
    res["torch_fp32_headline_path_seconds"] = time.perf_counter() - t
    print("fp32 done", res["torch_fp32_headline_path_seconds"], flush=True)
    t = time.perf_counter()
    p64 = predict_precision(model, d, precision="double", batch_size=128, device="cpu")
    res["torch_fp64_seconds"] = time.perf_counter() - t
    print("fp64 done", res["torch_fp64_seconds"], flush=True)
    np.savez_compressed(out / "predictions_torch.npz", torch_fp32=p32, torch_fp64=p64)
    if a.skip_cpp:
        res["torch"], res["numpy"], res["python"] = torch.__version__, np.__version__, platform.python_version()
        (out / "float_cpp_meta.json").write_text(json.dumps(res, indent=2, default=str), encoding="utf-8")
        print("saved (PyTorch only)")
        return

    from paper_experiments.cpp_reference import run_reference
    from paper_experiments.export_cpp import verify_export
    res["weight_binding"] = verify_export(a.weights, a.checkpoint)
    res["weights_header_sha256"] = sha256_file(a.weights)
    cp = {}
    for prec in ("double", "float"):
        t = time.perf_counter()
        r = run_reference(d, out / "cpp", precision=prec, scale=1.0, compiler=a.compiler, weights=a.weights)
        cp[prec] = r
        res[f"cpp_{prec}_wall_seconds"] = time.perf_counter() - t
        res[f"cpp_{prec}_real_us_per_sample"] = r["diagnostics"]["real_mean_us_per_sample"]
        res[f"cpp_{prec}_compiler"] = r["diagnostics"]["build"]["compiler"]
        res[f"cpp_{prec}_compiler_version"] = r["diagnostics"]["build"]["compiler_version"]
        res[f"cpp_{prec}_command"] = r["diagnostics"]["build"]["command"]
        res[f"cpp_{prec}_input_sat"] = r["diagnostics"]["input_clipped_scalars"]
        print(prec, "done", res[f"cpp_{prec}_wall_seconds"], flush=True)
    np.savez_compressed(out / "predictions.npz", torch_fp32=p32, torch_fp64=p64,
                        cpp_double=cp["double"]["predictions"]["real"], cpp_float=cp["float"]["predictions"]["real"],
                        cpp_double_io16=cp["double"]["predictions"]["int16_io"],
                        cpp_float_io16=cp["float"]["predictions"]["int16_io"])
    res["torch"], res["numpy"], res["python"] = torch.__version__, np.__version__, platform.python_version()
    (out / "float_cpp_meta.json").write_text(json.dumps(res, indent=2, default=str), encoding="utf-8")
    print("saved")


if __name__ == "__main__":
    main()
