"""Export official static MATLAB TGn-B channels, with complete fractional delays.

This is an independent write-new generator; it does not modify existing models
or receiver datasets. Use --resume only to finish this generator's incomplete
directory with identical request and source hashes.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import numpy as np
from scipy.io import loadmat
from scipy.signal import lfilter

ROOT = Path(__file__).resolve().parents[1]
# The MATLAB generator lives in this part's matlab/ folder (the pre-split release
# kept it under paper_experiments/; both old and new copies were byte-identical).
MATLAB_SOURCE = ROOT / "matlab/tgnb_channel_bank.m"
PARAMETERS = dict(SampleRate=20_000_000, DelayProfile="Model-B", NumTransmitAntennas=1,
                  NumReceiveAntennas=1, TransmitReceiveDistance=10,
                  EnvironmentalSpeed=0, CarrierFrequency=5_250_000_000,
                  NormalizePathGains=True, NormalizeChannelOutputs=False,
                  LargeScaleFadingEffect="None", RandomStream="mt19937ar with seed",
                  ChannelFiltering=False, NumSamples=1, OutputDataType="double")
DEFAULT_COUNTS = (162000, 20736, 41472)
DEFAULT_SEEDS = (310000001, 320000001, 330000001)


def _default_matlab(explicit=None):
    """MATLAB executable: --matlab (install directory or matlab.exe), else $MATLAB / $MATLAB_ROOT / $RGBRN_MATLAB or
    PATH (tools/repo_root.py)."""
    tools = next(p for p in Path(__file__).resolve().parents if (p / "tools" / "repo_root.py").is_file()) / "tools"
    if str(tools) not in sys.path:
        sys.path.insert(0, str(tools))
    import repo_root
    return str(repo_root.resolve_matlab(explicit))


def sha256_file(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def write_json(path, value):
    with Path(path).open("x", encoding="utf-8", newline="\n") as f:
        json.dump(value, f, indent=2, allow_nan=False)
        f.write("\n")


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def make_request(out, counts=DEFAULT_COUNTS, seeds=DEFAULT_SEEDS, chunk_size=8192):
    if len(counts) != 3 or len(seeds) != 3:
        raise ValueError("Exactly train, val and test count/seed are required")
    splits = []
    for name, count, seed in zip(("train", "val", "test"), counts, seeds):
        if isinstance(count, bool) or int(count) != count or count < 1:
            raise ValueError("Counts must be positive integers")
        if isinstance(seed, bool) or int(seed) != seed or seed < 0 or seed + count > 2**32:
            raise ValueError("Seed intervals must fit uint32")
        splits.append(dict(name=name, count=int(count), seed_start=int(seed)))
    for i, a in enumerate(splits):
        for b in splits[i+1:]:
            if max(a["seed_start"], b["seed_start"]) < min(a["seed_start"]+a["count"], b["seed_start"]+b["count"]):
                raise ValueError("Independent split seed intervals overlap")
    if int(chunk_size) != chunk_size or not 1 <= chunk_size <= 65536:
        raise ValueError("chunk_size must be 1..65536")
    sources = {"matlab/tgnb_channel_bank.m": sha256_file(MATLAB_SOURCE),
               "data_generation/generate_channel_bank.py": sha256_file(__file__)}
    identity = dict(schema_version=1, model="TGn-B", parameters=PARAMETERS,
                    splits=splits, chunk_size=int(chunk_size), source_sha256=sources)
    request_hash = hashlib.sha256(json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return dict(identity, out_dir=str(Path(out).resolve()), request_identity_sha256=request_hash)


@contextmanager
def generation_lock(out):
    # OS releases this advisory lock when an interrupted process terminates.
    with (out / ".generator.lock").open("a+b") as f:
        if f.tell() == 0:
            f.write(b"0"); f.flush()
        f.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            yield
        finally:
            f.seek(0)
            if os.name == "nt":
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(f, fcntl.LOCK_UN)


def _rows(value):
    return [value] if isinstance(value, dict) else value


def package_bank(out, request):
    """Verify every MATLAB chunk and independent Python filter replay, then NPZ."""
    out = Path(out)
    m = json.loads((out / "matlab_manifest.json").read_text(encoding="utf-8"))
    if (m["status"] != "completed" or m["parameters"] != PARAMETERS
            or m["request_identity_sha256"] != request["request_identity_sha256"]
            or not m["validation"]["passed"]):
        raise ValueError("MATLAB completion/protocol validation mismatch")
    for file_key, hash_key in (("shared_filter_file", "shared_filter_sha256"), ("validation_file", "validation_sha256")):
        if sha256_file(out / m[file_key]) != m[hash_key]:
            raise ValueError("MATLAB evidence hash mismatch")
    coeff = loadmat(out / m["shared_filter_file"])["coeff"]
    if coeff.shape != (9, 17) or m["channel_filter_delay_samples"] != 7:
        raise ValueError("Unexpected fractional delay filter")
    arrays, stats = {}, {}
    chunks = _rows(m["chunks"])
    if {c["split"] for c in chunks} != {s["name"] for s in request["splits"]}:
        raise ValueError("MATLAB chunk split set differs from request")
    for split in request["splits"]:
        name, n = split["name"], split["count"]
        cir = np.zeros((n, 64), np.complex128)
        seeds = np.arange(split["seed_start"], split["seed_start"] + n, dtype=np.uint32)
        powers = np.zeros(9, np.float64)
        completed = 0
        for chunk in sorted((c for c in chunks if c["split"] == name), key=lambda c: c["offset"]):
            file = out / chunk["file"]
            if file.parent != out or sha256_file(file) != chunk["sha256"]:
                raise ValueError("Unsafe or altered MATLAB chunk")
            d = loadmat(file)
            k = chunk["count"]
            if chunk["offset"] != completed or k < 1 or completed + k > n:
                raise ValueError("Missing, overlapping or excessive chunk")
            g, h = d["path_gains"], d["fir"]
            if (h.shape != (k, 17) or g.shape != (k, 9) or h.dtype != np.complex128
                    or not np.isfinite(h).all() or not np.isfinite(g).all()
                    or not np.array_equal(d["seeds"].ravel(), seeds[completed:completed+k])):
                raise ValueError("Bad chunk values, shape, precision or seed identities")
            if not np.allclose(h, g @ coeff, atol=1e-13, rtol=1e-13):
                raise ValueError("Export FIR does not match complete official fractional-delay filters")
            cir[completed:completed+k, :17] = h
            powers += (np.abs(g)**2).sum(axis=0)
            completed += k
        if completed != n:
            raise ValueError("Incomplete split")
        energy = (np.abs(cir[:, :17])**2).sum(axis=1)
        target = 10 ** (np.asarray(m["average_path_gains_db"]) / 10)
        target /= target.sum()
        actual = powers / n
        stats[name] = dict(count=n, per_path_mean_power=actual.tolist(),
                           expected_normalized_path_power=target.tolist(),
                           relative_per_path_power_error=(actual/target-1).tolist(),
                           summed_mean_path_power=float(actual.sum()),
                           fir_energy_min=float(energy.min()), fir_energy_mean=float(energy.mean()),
                           fir_energy_max=float(energy.max()),
                           fir_energy_quantiles=dict(zip(("p01", "p05", "p50", "p95", "p99"), map(float, np.quantile(energy, [.01, .05, .5, .95, .99])))))
        arrays[f"cir_{name}"] = cir
        arrays[f"seed_{name}"] = seeds
    evidence = loadmat(out / m["validation_file"])
    expected_seeds = {s["seed_start"]+i for s in request["splits"]
                      for i in (0, (s["count"]-1)//2, s["count"]-1)}
    if set(map(int, evidence["validation_seeds"].ravel())) != expected_seeds:
        raise ValueError("Missing first/middle/last validation evidence")
    x = evidence["validation_input"].ravel()
    python_checks = []
    for index, seed in enumerate(evidence["validation_seeds"].ravel()):
        h = evidence["validation_fir"][index]
        y = evidence["validation_output"][:, index]
        replay = lfilter(h, [1.0], x)
        error = float(np.max(np.abs(y-replay)))
        relative = float(np.linalg.norm(y-replay)/np.linalg.norm(y))
        matches = []
        for split in request["splits"]:
            if split["seed_start"] <= seed < split["seed_start"] + split["count"]:
                matches.append(arrays[f"cir_{split['name']}"][int(seed)-split["seed_start"], :17])
        bank_error = float(np.max(np.abs(matches[0]-h))) if len(matches) == 1 else float("inf")
        if len(matches) != 1 or bank_error >= 1e-13 or error >= 1e-11 or relative >= 1e-12:
            raise ValueError("Independent Python full-filter equality or split binding failed")
        python_checks.append(dict(seed=int(seed), maximum_absolute_error=error, relative_l2_error=relative,
                                  bank_fir_maximum_absolute_error=bank_error, passed=True))
    npz = out / "bank.npz"
    if npz.exists():
        with np.load(npz, allow_pickle=False) as existing:
            if set(existing.files) != set(arrays) or any(not np.array_equal(existing[k], v) for k, v in arrays.items()):
                raise ValueError("Existing interrupted NPZ differs from verified MATLAB bank")
    else:
        with (out / "bank.npz.partial").open("wb") as f:
            np.savez_compressed(f, **arrays)
        (out / "bank.npz.partial").rename(npz)
    with np.load(npz, allow_pickle=False) as check:
        if set(check.files) != set(arrays) or any(not np.array_equal(check[k], v) for k, v in arrays.items()):
            raise ValueError("NPZ round-trip mismatch")
    manifest = dict(schema_version=1, status="completed", model="TGn-B",
                    implementation="MATLAB WLAN Toolbox wlanTGnChannel", data_file="bank.npz",
                    data_sha256=sha256_file(npz), parameters=PARAMETERS, splits=request["splits"],
                    matlab_version=m["matlab_version"], wlan_version=m["wlan_version"],
                    path_delays_seconds=m["path_delays_seconds"], average_path_gains_db=m["average_path_gains_db"],
                    channel_filter_delay_samples=m["channel_filter_delay_samples"],
                    channel_filter_coefficient_shape=[9,17], fir_length=17, padded_length=64,
                    npz_dtype="complex128 FIR and uint32 seed", per_realization_normalization=False,
                    static_fading=True, nlos=True,
                    waveform_filtering="Use entire causal 17-tap FIR; retain 7-sample filter delay; zero padding to 64 changes no samples",
                    validation=dict(passed=True, matlab_checks=m["validation"]["checks"], python_checks=python_checks,
                                    npz_roundtrip_exact=True, unique_disjoint_seed_intervals=True),
                    pdp_statistics=stats, source_sha256=request["source_sha256"],
                    request_identity_sha256=request["request_identity_sha256"], completed_at=utc_now())
    manifest["artifacts_sha256"] = {p.relative_to(out).as_posix(): sha256_file(p)
                                    for p in sorted(out.iterdir()) if p.is_file()
                                    and p.suffix in (".mat", ".json", ".log", ".npz")
                                    and p.name not in ("manifest.json", "generation_progress.json")}
    write_json(out / "manifest.json", manifest)
    return manifest


def generate_bank(out_dir, *, counts=DEFAULT_COUNTS, seeds=DEFAULT_SEEDS,
                  chunk_size=8192, matlab=None, resume=False):
    if matlab is None:
        raise ValueError("Supply the MATLAB executable path")
    out = Path(out_dir).resolve()
    request = make_request(out, counts, seeds, chunk_size)
    if out.exists():
        if not resume or (out / "manifest.json").exists():
            raise FileExistsError(f"Refusing existing output: {out}")
        if json.loads((out / "request.json").read_text(encoding="utf-8")) != request:
            raise ValueError("Resume request/source hashes changed")
    else:
        out.mkdir(parents=True)
        write_json(out / "request.json", request)
    with generation_lock(out):
        started = time.monotonic()
        attempt = len(list(out.glob("launch_*.json"))) + 1
        launch = dict(started_at=utc_now(), python_pid=os.getpid(), status="running",
                      request_identity_sha256=request["request_identity_sha256"])
        if not (out / "matlab_manifest.json").exists():
            quote = lambda s: str(s).replace("'", "''")
            expression = f"addpath('{quote(MATLAB_SOURCE.parent.as_posix())}'); tgnb_channel_bank('{quote((out/'request.json').as_posix())}');"
            command = [str(matlab), "-batch", expression]
            with (out / f"matlab_{attempt:03d}.stdout.log").open("x", encoding="utf-8") as stdout, (out / f"matlab_{attempt:03d}.stderr.log").open("x", encoding="utf-8") as stderr:
                process = subprocess.Popen(command, cwd=ROOT, stdout=stdout, stderr=stderr,
                                           creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
                launch["matlab_pid"] = process.pid
                write_json(out / f"launch_{attempt:03d}.json", launch)
                print(json.dumps(dict(status="running", python_pid=os.getpid(), matlab_pid=process.pid, out_dir=str(out))), flush=True)
                code = process.wait()
            if code:
                raise RuntimeError(f"MATLAB failed with exit code {code}; inspect new output logs")
        else:
            write_json(out / f"launch_{attempt:03d}.json", launch)
        if make_request(out, counts, seeds, chunk_size) != request:
            raise ValueError("Generator source changed during generation")
        result = package_bank(out, request)
        print(json.dumps(dict(status="completed", counts={s["name"]:s["count"] for s in request["splits"]},
                              elapsed_seconds=time.monotonic()-started, data_sha256=result["data_sha256"],
                              manifest=str(out / "manifest.json"))), flush=True)
        return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", required=True)
    p.add_argument("--counts", nargs=3, type=int, default=DEFAULT_COUNTS, metavar=("TRAIN", "VAL", "TEST"))
    p.add_argument("--seed-starts", nargs=3, type=int, default=DEFAULT_SEEDS, metavar=("TRAIN", "VAL", "TEST"))
    p.add_argument("--chunk-size", type=int, default=8192)
    p.add_argument("--matlab", default=None,
                   help="MATLAB install directory or matlab.exe (WLAN Toolbox required); default: $MATLAB / "
                        "$MATLAB_ROOT / matlab on PATH (see tools/repo_root.py)")
    p.add_argument("--resume", action="store_true")
    a = p.parse_args()
    try:        # once, before any output directory exists
        a.matlab = _default_matlab(a.matlab)
    except RuntimeError as exc:
        p.error(str(exc))
    generate_bank(a.out, counts=a.counts, seeds=a.seed_starts, chunk_size=a.chunk_size,
                  matlab=a.matlab, resume=a.resume)


if __name__ == "__main__":
    main()
