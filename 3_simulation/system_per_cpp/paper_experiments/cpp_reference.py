"""Run a supported floating BNN as a standalone C++ numerical reference.

The software kernel is cesim_min/ce_dpi (the same C++ model that the full-receiver backend links through
DPI); its default weights are the early v6 export kept in cesim_min/ce_dpi.
Optional paper exports replace that header. Int16 I/O does not turn floating
internal arithmetic into a fixed-point network. cpp_check additionally verifies
the exported header's checkpoint binding before comparing Python and C++.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import time

import numpy as np

from .data import LTS_SIGN, MASK as MASK52

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "cesim_min" / "ce_dpi"
WEIGHTS = CORE / "ce_core_weights_s16mr_pc.h"
RUNNER = Path(__file__).resolve().parent / "cpp" / "runner.cpp"


def sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _vivado_mingw():
    """g++ of the MinGW that ships with Vivado: install directory of $VIVADO / $CF_VIVADO / $HWAXI_VIVADO /
    $VIVADO_HOME (the path of vivado.bat or of its bin folder is accepted too), else of the vivado on PATH.  A set
    variable without such a MinGW is reported when another one is used."""
    values = [(name, os.environ.get(name, "")) for name in ("VIVADO", "CF_VIVADO", "HWAXI_VIVADO", "VIVADO_HOME")]
    values.append(("", shutil.which("vivado") or ""))
    passed = []
    for name, value in values:
        value = value.strip().strip('"')
        if not value:
            continue
        install = Path(value)
        if install.is_file():
            install = install.parent.parent
        elif install.name.lower() == "bin":
            install = install.parent
        matches = sorted(install.glob("tps/mingw/*/win64.o/nt/bin/g++.exe"), reverse=True)
        if matches:
            if passed:
                print("warning: no MinGW g++ below %s; using %s" % ("; ".join(passed), matches[0]), file=sys.stderr)
            return matches[0].resolve()
        if name:
            passed.append("%s=%s" % (name, value))
    return None


def find_compiler(compiler=None):
    """Prefer an explicit compiler, then CXX, g++ on PATH and the MinGW of Vivado."""
    requested = compiler or os.environ.get("CXX")
    if requested:
        candidate = shutil.which(str(requested)) or str(requested)
        if not Path(candidate).is_file():
            raise FileNotFoundError(f"C++ compiler does not exist: {requested}")
        return Path(candidate).resolve()
    candidate = shutil.which("g++")
    if candidate:
        return Path(candidate).resolve()
    candidate = _vivado_mingw()
    if candidate:
        return candidate
    raise FileNotFoundError("No g++ found. Supply --compiler with an existing g++ executable (or set CXX, or VIVADO "
                            "for the MinGW that ships with Vivado).")


def _compiler_env(compiler):
    env = os.environ.copy()
    env["PATH"] = str(compiler.parent) + os.pathsep + env.get("PATH", "")
    return env


def build_reference(out_dir, precision="double", compiler=None, weights=None):
    """Build in a fresh child of out_dir, never overwrite existing artifacts."""
    if precision not in ("float", "double"):
        raise ValueError("precision must be 'float' or 'double'; fixed mode is outside this wrapper")
    weights = Path(weights or WEIGHTS).resolve()
    if not weights.is_file():
        raise FileNotFoundError(f"Floating weight header does not exist: {weights}")
    compiler = find_compiler(compiler)
    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    build = Path(tempfile.mkdtemp(prefix=f"cpp_{precision}_", dir=out))
    executable = build / ("ce_reference.exe" if os.name == "nt" else "ce_reference")
    # Pass arguments directly, not through a shell. Forward slashes make the
    # preprocessor's quoted include path portable even when the path has spaces.
    command = [str(compiler), "-O2", "-std=c++11", "-fno-fast-math",
               f'-DCE_WEIGHTS_H="{weights.as_posix()}"', f"-DCE_REAL={precision}",
               "-I", str(CORE), str(RUNNER), str(CORE / "ce_core_model.cpp"),
               "-o", str(executable)]
    if os.name == "nt":
        command[1:1] = ["-static", "-static-libgcc", "-static-libstdc++"]
    env = _compiler_env(compiler)
    version = subprocess.run([str(compiler), "--version"], capture_output=True, text=True,
                             check=True, env=env, timeout=30).stdout.strip()
    compiled = subprocess.run(command, cwd=build, capture_output=True, text=True, env=env, timeout=180)
    (build / "compile.stdout.txt").write_text(compiled.stdout, encoding="utf-8")
    (build / "compile.stderr.txt").write_text(compiled.stderr, encoding="utf-8")
    provenance = {"precision": precision, "compiler": str(compiler), "compiler_version": version,
                  "compiler_sha256": sha256_file(compiler), "command": command,
                  "build_dir": str(build), "weights": str(weights), "source_hashes": {
                      str(path): sha256_file(path) for path in
                      (RUNNER, CORE / "ce_core_model.cpp", CORE / "ce_core.h", weights)},
                  "host": {"platform": platform.platform(), "machine": platform.machine(),
                           "processor": platform.processor()},
                  "scope": "CPU floating BNN reference; int16 interface; no fixed network or hardware timing"}
    if compiled.returncode:
        provenance["compile_returncode"] = compiled.returncode
        (build / "build_manifest.json").write_text(json.dumps(provenance, indent=2), encoding="utf-8")
        raise RuntimeError(f"C++ build failed; inspect {build / 'compile.stderr.txt'}")
    provenance["executable_sha256"] = sha256_file(executable)
    (build / "build_manifest.json").write_text(json.dumps(provenance, indent=2), encoding="utf-8")
    return executable, provenance


def quantize_observations(dataset, scale=256.0):
    """Channel-domain H1/H2 -> sign-corrected y, round-to-even, saturate int16.

    Returns the exact integer inputs and a dataset reconstructed from these same
    inputs. Compare Python and C++ using that reconstructed dataset, never using
    unquantized observations on the Python side.
    """
    if not np.isfinite(scale) or scale <= 0:
        raise ValueError("scale must be finite and positive")
    h1, h2 = np.asarray(dataset["h1"]), np.asarray(dataset["h2"])
    if h1.ndim != 2 or h1.shape[1:] != (64,) or h1.shape != h2.shape or not len(h1):
        raise ValueError("h1 and h2 must have the same nonempty (N,64) shape")
    if not np.isfinite(h1).all() or not np.isfinite(h2).all():
        raise ValueError("Observations must be finite")
    mask = np.asarray(dataset.get("mask", dataset.get("mask52", MASK52)), dtype=bool)
    if mask.shape != (64,) or not np.array_equal(mask, MASK52):
        raise ValueError("The existing C++ reference requires its fixed 52-tone legacy mask")
    y1 = h1.astype(np.complex128) * LTS_SIGN * scale
    y2 = h2.astype(np.complex128) * LTS_SIGN * scale
    rounded = np.rint(np.stack((y1.real, y1.imag, y2.real, y2.imag), axis=1))
    active = rounded[:, :, MASK52]
    clipped = (active < -32768) | (active > 32767)
    values = np.clip(rounded, -32768, 32767).astype("<i2")
    quantized = dict(dataset)
    # complex128 preserves the physical values for arbitrary non-power-of-two scales.
    quantized["h1"] = (values[:, 0].astype(float) + 1j * values[:, 1]) * LTS_SIGN / scale
    quantized["h2"] = (values[:, 2].astype(float) + 1j * values[:, 3]) * LTS_SIGN / scale
    quantized["metadata"] = dict(dataset.get("metadata", {}))
    quantized["metadata"]["cpp_input_quantization"] = {"scale": float(scale), "rounding": "ties-to-even",
                                                       "range": [-32768, 32767]}
    diagnostics = {"scale": float(scale), "input_clipped_scalars": int(clipped.sum()),
                   "input_active_scalars": int(active.size),
                   "input_saturation_rate": float(clipped.mean()),
                   "input_saturated_samples": int(clipped.any(axis=(1, 2)).sum()),
                   "rounding": "ties-to-even", "inactive_tones": "zeroed"}
    return values, quantized, diagnostics


def run_reference(dataset, out_dir, precision="double", scale=256.0, compiler=None, weights=None):
    """Return predictions, same-input quantized dataset, and auditable diagnostics."""
    values, quantized, quantization = quantize_observations(dataset, scale)
    executable, build = build_reference(out_dir, precision, compiler, weights=weights)
    directory = executable.parent
    paths = [directory / name for name in ("input.i16", "real.f64", "io.i16", "diagnostics.f64")]
    values.tofile(paths[0])
    command = [str(executable), *map(str, paths)]
    started = time.perf_counter()
    process = subprocess.run(command, cwd=directory, capture_output=True, text=True, check=True,
                             env=_compiler_env(Path(build["compiler"])), timeout=max(120, len(values) * 0.2))
    elapsed = time.perf_counter() - started
    (directory / "run.stdout.txt").write_text(process.stdout, encoding="utf-8")
    (directory / "run.stderr.txt").write_text(process.stderr, encoding="utf-8")
    runtime = json.loads(process.stdout)
    real = np.fromfile(paths[1], dtype="<f8").reshape(len(values), 2, 64)
    io = np.fromfile(paths[2], dtype="<i2").reshape(len(values), 2, 64)
    features = np.fromfile(paths[3], dtype="<f8").reshape(len(values), 4)
    predictions = {"real": (real[:, 0] + 1j * real[:, 1]) / scale,
                   "int16_io": (io[:, 0].astype(float) + 1j * io[:, 1]) / scale}
    diagnostics = {**quantization, **runtime, "build": build, "run_command": command,
                   "process_wall_seconds": elapsed, "input_sha256": sha256_file(paths[0]),
                   "real_mean_us_per_sample": runtime["real_inference_seconds"] * 1e6 / len(values),
                   "timing_scope": "single-process CPU calls after one warmup, excludes file I/O; not hardware latency",
                   "output_clip_rate": float(((np.rint(real[:, :, MASK52]) < -32768) |
                                              (np.rint(real[:, :, MASK52]) > 32767)).mean())}
    np.savez_compressed(directory / "predictions.npz", real=predictions["real"], int16_io=predictions["int16_io"],
                        h1_quantized=quantized["h1"], h2_quantized=quantized["h2"],
                        noise_est=features[:, 0], snr_feature_db=features[:, 1], gate=features[:, 2], rms=features[:, 3])
    (directory / "run_manifest.json").write_text(json.dumps(diagnostics, indent=2), encoding="utf-8")
    return {"predictions": predictions, "quantized_dataset": quantized, "diagnostics": diagnostics,
            "features": {"noise_est": features[:, 0], "snr_feature_db": features[:, 1],
                         "gate": features[:, 2], "rms": features[:, 3]}, "output_dir": str(directory)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--precision", choices=("double", "float"), default="double")
    parser.add_argument("--scale", type=float, default=256.0)
    parser.add_argument("--compiler")
    parser.add_argument("--weights", help="optional exported floating weight header; defaults to the retained v6 header")
    args = parser.parse_args(argv)
    from .data import load_dataset
    result = run_reference(load_dataset(args.data), args.out, args.precision, args.scale, args.compiler, weights=args.weights)
    print(json.dumps({"output_dir": result["output_dir"], "diagnostics": result["diagnostics"]}, indent=2))


if __name__ == "__main__":
    main()
