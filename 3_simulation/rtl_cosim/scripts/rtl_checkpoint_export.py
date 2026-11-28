#!/usr/bin/env python3
"""Export one supported .pt checkpoint for the existing 64-channel RTL core.

No training dataset is read. Supported inputs are the legacy cfg/sd checkpoint
and paper_experiments model_config/sd checkpoint, with float32 parameters and
the fixed binary/PC/64-channel/7-block/circular architecture. BatchNorm epsilon
is 1e-5, as defined by both retained model implementations (not stored in sd).

The original file is loaded once into memory. A private legacy checkpoint,
floating C++ header, six MEM files and fixed C++ header share those parameters.
The header's adjacent export_cpp manifest binds the normalized checkpoint;
export_manifest.json additionally binds the original file and all products.
"""
from __future__ import annotations

import argparse
from collections.abc import Mapping
import hashlib
import importlib
import io
import json
import math
from pathlib import Path
import os
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
# Repository-layout adaptation: the release keeps the floating exporter and the
# quantized-parameter helpers under 3_simulation/ instead of the development
# workspace paths. Every location below is relative to these two roots.
REPO = ROOT.parent
CANONICAL_PARAMETERS_DIR = ROOT / "openwifi-hw-cf2r2/channel_first/model/params"
BN_EPS = 1e-5
DILS_C1 = (1, 2, 3, 4, 6, 8, 11, 16)
DILS_C2 = (2, 3, 4, 6, 8, 10, 14, 16)
PARAMETER_LAYOUT = (
    ("bnn_weights.mem", 2688, 64), ("bnn_rsign.mem", 896, 16),
    ("bnn_rprelu.mem", 896, 48), ("bnn_affine.mem", 960, 36),
    ("bnn_fp_layers.mem", 2008, 16), ("bnn_snr.mem", 128, 60),
)


def _sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _repo_relative(path: Path) -> str:
    """Portable manifest key; absolute workspace paths are never recorded."""
    for base in (REPO, ROOT.parent):
        try:
            return path.relative_to(base).as_posix()
        except ValueError:
            continue
    return path.name


def _stack():
    # Importing this module stays cheap for verify_rtl's command-line parser.
    for base in (REPO, ROOT):
        if str(base) not in sys.path:
            sys.path.insert(0, str(base))
    import numpy as np
    import torch
    from paper_experiments import export_cpp, models
    torch.set_num_threads(1)
    return np, torch, export_cpp, models


def _check_declared_metadata(container: Mapping, label: str):
    """Reject conflicting declarations even when the model factory ignores them."""
    expected = {
        "CH": 64, "channels": 64, "NBLOCK": 7, "blocks": 7,
        "NFFT": 64, "nfft": 64, "groups": 8, "GROUPS": 8,
        "K": 3, "KIO": 5, "K_IO": 5, "CPG": 8,
        "pad": "circular", "padding": "circular", "padding_mode": "circular",
        "noise_mode": "pc", "dilation": "mixed", "model": "binary",
    }
    for name, required in expected.items():
        if name in container:
            value = container[name]
            if value != required or (isinstance(required, int) and type(value) is not int):
                raise ValueError(f"{label}.{name} must be {required!r}; got {value!r}")
    for name, required in (("DILS_C1", DILS_C1), ("DILS_C2", DILS_C2),
                           ("dils_c1", DILS_C1), ("dils_c2", DILS_C2)):
        if name in container:
            value = container[name]
            if not isinstance(value, (list, tuple)) or tuple(value) != required or any(type(v) is not int for v in value):
                raise ValueError(f"{label}.{name} must be {list(required)!r}; got {value!r}")
    for name in ("bn_eps", "BN_EPS", "bn_epsilon", "batchnorm_eps", "batch_norm_eps", "batch_norm_epsilon"):
        if name in container:
            value = container[name]
            if not isinstance(value, (int, float)) or isinstance(value, bool) or value != BN_EPS:
                raise ValueError(f"{label}.{name}: BatchNorm epsilon must be {BN_EPS!r}; got {value!r}")


def _require_quantizable(np, values, frac: int, bits: int, name: str):
    # Check rounded floating values BEFORE int64 conversion. The historical
    # exporter saturates and its int64 cast alone cannot detect huge inputs.
    with np.errstate(over="ignore", invalid="ignore"):
        rounded = np.rint(np.asarray(values, dtype=np.float64) * (1 << frac))
    low, high = -(1 << (bits - 1)), (1 << (bits - 1)) - 1
    invalid = ~np.isfinite(rounded) | (rounded < low) | (rounded > high)
    if np.any(invalid):
        raise ValueError(f"quantization overflow in {name}: {int(np.count_nonzero(invalid))} value(s) "
                         f"cannot fit signed {bits}-bit with {frac} fractional bits (round-half-even)")


def _validate_quantization(np, state):
    def q(value, frac, bits, name):
        _require_quantizable(np, value, frac, bits, name)

    def fold(prefix):
        with np.errstate(over="ignore", invalid="ignore"):
            scale = state[prefix + ".weight"] / np.sqrt(state[prefix + ".running_var"] + BN_EPS)
            bias = state[prefix + ".bias"] - state[prefix + ".running_mean"] * scale
        return scale, bias

    for block in range(7):
        for conv in (1, 2):
            base = f"blocks.{block}"
            q(state[f"{base}.rs{conv}.beta"], 10, 16, f"{base}.rs{conv}.beta")
            activation = f"{base}.{'act1' if conv == 1 else 'act_out'}"
            for name, frac in (("gamma", 10), ("zeta", 10), ("slope", 11)):
                q(state[f"{activation}.{name}"], frac, 16, f"{activation}.{name}")
            alpha = np.concatenate([np.abs(state[f"{base}.conv{conv}.branches.{group}.weight"]).mean(axis=(1, 2))
                                    for group in range(8)])
            scale, bias = fold(f"{base}.bn{conv}")
            q(alpha * scale, 16, 20, f"{base}.conv{conv}/bn{conv} folded scale")
            q(bias, 10, 16, f"{base}.bn{conv} folded bias")
    scale, bias = fold("bn_out")
    q(scale, 16, 20, "bn_out folded scale")
    q(bias, 10, 16, "bn_out folded bias")
    for layer in ("stem", "head"):
        q(state[layer + ".weight"], 12, 16, layer + ".weight")
        q(state[layer + ".bias"], 10, 16, layer + ".bias")
    mu, s_raw = float(state["mu"]), float(state["s_raw"])
    gate_s = (s_raw if s_raw > 20 else math.log1p(math.exp(s_raw))) + 0.1
    if not math.isfinite(gate_s) or gate_s <= 0.1:
        raise ValueError("gate_s = softplus(s_raw) + 0.1 must be finite and strictly greater than 0.1 for the RTL SNR ROM")
    q([mu, gate_s], 10, 16, "gate mu/gate_s")
    # These are also asserted by the existing high-precision SNR ROM exporter.
    if abs(mu) >= 400 or gate_s * math.log(2) >= 32:
        raise ValueError("gate parameters exceed the RTL SNR saturation-compare range")


def _validate_checkpoint(document):
    np, torch, _, models = _stack()
    if not isinstance(document, Mapping):
        raise ValueError("checkpoint must be a mapping containing sd and cfg or model_config")
    _check_declared_metadata(document, "checkpoint")
    if "model_config" in document:
        config_values = document["model_config"]
        if not isinstance(config_values, Mapping):
            raise ValueError("model_config must be a mapping")
        _check_declared_metadata(config_values, "model_config")
        required = {"model", "gate", "channels", "blocks", "dilation", "padding"}
        if missing := required - config_values.keys():
            raise ValueError(f"model_config is missing architecture fields: {sorted(missing)}")
        if config_values.get("gate") != "pc":
            raise ValueError(f"model_config.gate must be 'pc'; got {config_values.get('gate')!r}")
        try:
            config = models.ModelConfig(**dict(config_values))
        except (TypeError, ValueError) as error:
            raise ValueError(f"unsupported model_config: {error}") from error
        source_format = "paper_model_config"
    else:
        cfg = document.get("cfg")
        if not isinstance(cfg, Mapping):
            raise ValueError("legacy checkpoint requires a cfg mapping; a bare state dict is ambiguous")
        required = {"CH", "NBLOCK", "DILS_C1", "DILS_C2", "pad", "groups", "noise_mode"}
        if missing := required - cfg.keys():
            raise ValueError(f"legacy cfg is missing architecture fields: {sorted(missing)}")
        config = models.ModelConfig()
        source_format = "legacy_cfg_sd"
    if "cfg" in document:
        if not isinstance(document["cfg"], Mapping):
            raise ValueError("cfg must be a mapping when supplied")
        _check_declared_metadata(document["cfg"], "cfg")
        if isinstance(document["cfg"].get("gate"), str) and document["cfg"]["gate"] != "pc":
            raise ValueError("cfg.gate must be 'pc' when it declares a gate mode")
    if isinstance(document.get("run_config"), Mapping):
        _check_declared_metadata(document["run_config"], "run_config")

    # Building a model here reads no data and validates the exact state schema.
    # fork_rng prevents validation from changing the caller's random sequence.
    with torch.random.fork_rng(devices=[]):
        model = models.build_model(config)
    if tuple(models.DEFAULT_DILS_1) != DILS_C1 or tuple(models.DEFAULT_DILS_2) != DILS_C2:
        raise ValueError("model implementation dilation schedules do not match the fixed RTL architecture")
    eps = {module.eps for module in model.modules() if isinstance(module, torch.nn.BatchNorm1d)}
    if eps != {BN_EPS}:
        raise ValueError(f"model implementation BatchNorm epsilon changed: expected {BN_EPS}, got {sorted(eps)}")
    expected = model.state_dict()
    state = document.get("sd")
    if not isinstance(state, Mapping) or any(not isinstance(key, str) for key in state):
        raise ValueError("checkpoint sd must map parameter names to tensors")
    missing, unexpected = sorted(expected.keys() - state.keys()), sorted(state.keys() - expected.keys())
    if missing or unexpected:
        raise ValueError(f"checkpoint state keys mismatch: missing={missing}, unexpected={unexpected}")
    normalized = {}
    for key, template in expected.items():
        value = state[key]
        if not isinstance(value, torch.Tensor) or value.layout != torch.strided:
            raise ValueError(f"state {key} must be a dense torch.Tensor")
        if tuple(value.shape) != tuple(template.shape):
            raise ValueError(f"state {key} shape must be {tuple(template.shape)}, got {tuple(value.shape)}")
        if value.dtype != template.dtype:
            raise ValueError(f"state {key} dtype must be {template.dtype}, got {value.dtype}; implicit precision conversion is not supported")
        if not bool(torch.isfinite(value).all()):
            raise ValueError(f"checkpoint contains nonfinite tensor {key}")
        if key.endswith(("running_var", "num_batches_tracked")) and bool((value < 0).any()):
            raise ValueError(f"checkpoint contains negative BatchNorm statistic {key}")
        normalized[key] = value.detach().cpu().contiguous().clone()
    _validate_quantization(np, {key: value.numpy().astype(np.float64) for key, value in normalized.items()})
    return normalized, config.to_dict(), source_format


def _read_mem(path: Path, depth: int, width: int) -> list[int]:
    """Strict readmemh parser: require every address exactly once, within width."""
    words = [None] * depth
    address = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        for token in line.split("//", 1)[0].split():
            if token.startswith("@"):
                address = int(token[1:], 16)
                continue
            value = int(token, 16)
            if not 0 <= address < depth or words[address] is not None or not 0 <= value < (1 << width):
                raise ValueError(f"invalid or duplicate MEM word/address in {path.name} at {address}: {token}")
            words[address] = value
            address += 1
    if any(word is None for word in words):
        raise ValueError(f"incomplete MEM file {path.name}: expected {depth} initialized words")
    return words


def _run_helper(script: Path, arguments: list[str], log: Path):
    environment = dict(os.environ, PYTHONIOENCODING="utf-8", OMP_NUM_THREADS="1", MKL_NUM_THREADS="1")
    result = subprocess.run([sys.executable, "-B", str(script), *arguments], cwd=REPO,
                            env=environment, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    with log.open("a", encoding="utf-8") as stream:
        stream.write(f"{_repo_relative(script)}\n{result.stdout}{result.stderr}\n")
    if result.returncode:
        raise ValueError(f"parameter conversion failed in {script.name}: {result.stderr.strip() or result.stdout.strip()}; see {log}")


def export_checkpoint(checkpoint: Path, out: Path) -> dict:
    """Validate and export to a NEW directory; return absolute paths and evidence.

    Raises ValueError for incompatible checkpoints and FileExistsError when out
    exists. Invalid model/quantization values are rejected before creating out.
    A later tool failure leaves its log and partial outputs for diagnosis; no
    source, canonical parameter, paper source or release file is modified.
    """
    checkpoint, out = Path(checkpoint).resolve(), Path(out).resolve()
    if out.exists():
        raise FileExistsError(f"export output already exists; choose a new directory: {out}")
    if checkpoint.suffix.lower() != ".pt" or not checkpoint.is_file():
        raise ValueError(f"checkpoint must be an existing .pt file: {checkpoint}")
    payload = checkpoint.read_bytes()
    checkpoint_sha256 = hashlib.sha256(payload).hexdigest()
    np, torch, export_cpp, _ = _stack()
    try:
        # The paper checkpoint contains NumPy scalar validation metadata. Allow
        # only their primitive dtype constructors, not arbitrary pickled code.
        scalar = importlib.import_module("numpy._core.multiarray" if hasattr(np, "_core") else "numpy.core.multiarray").scalar
        dtype_types = {type(np.dtype(code)) for code in ("?", "i1", "i2", "i4", "i8", "u1", "u2", "u4", "u8", "f2", "f4", "f8", "U", "S")}
        safe_globals = [np.dtype, *dtype_types, (scalar, "numpy._core.multiarray.scalar"), (scalar, "numpy.core.multiarray.scalar")]
        with torch.serialization.safe_globals(safe_globals):
            document = torch.load(io.BytesIO(payload), map_location="cpu", weights_only=True)
    except Exception as error:
        raise ValueError(f"cannot load checkpoint tensor/metadata mapping: {error}") from error
    state, model_config, source_format = _validate_checkpoint(document)

    helper_dir = REPO / "tools/rtl_export"
    helpers = [helper_dir / "export_rtl_params.py", helper_dir / "export_snr_params.py",
               helper_dir / "mem2hdr.py"]
    source_paths = [Path(__file__).resolve(), REPO / "paper_experiments/export_cpp.py",
                    REPO / "paper_experiments/models.py", REPO / "paper_experiments/data.py",
                    helper_dir / "hdrparse.py", *helpers]
    source_hashes = {_repo_relative(path): _sha256(path) for path in source_paths}
    canonical_words = {name: _read_mem(CANONICAL_PARAMETERS_DIR / name, depth, width)
                       for name, depth, width in PARAMETER_LAYOUT}
    canonical_hashes = {name: _sha256(CANONICAL_PARAMETERS_DIR / name) for name, _, _ in PARAMETER_LAYOUT}
    out.mkdir(parents=True, exist_ok=False)
    normalized = out / "normalized_checkpoint.pt"
    header = out / "ce_core_weights_s16mr_pc.h"
    parameters = out / "params"
    fixed_header = parameters / "ce_core_params_fx.h"
    manifest_path = out / "export_manifest.json"
    legacy_cfg = {"CH": 64, "NBLOCK": 7, "DILS_C1": list(DILS_C1), "DILS_C2": list(DILS_C2),
                  "pad": "circular", "groups": 8, "noise_mode": "pc", "bn_eps": BN_EPS}
    torch.save({"sd": state, "cfg": legacy_cfg, "tag": "rtl_checkpoint_export",
                "source_checkpoint_sha256": checkpoint_sha256, "source_format": source_format}, normalized)
    # Reuse the data-independent exporter. It loads the normalized private
    # checkpoint, never the external input a second time.
    export_cpp.export_checkpoint(normalized, header)
    log = out / "export.log"
    _run_helper(helpers[0], [str(header), str(parameters), "--tag", "checkpoint_" + checkpoint_sha256[:12]], log)
    parameter_json = json.loads((parameters / "bnn_params.json").read_text(encoding="utf-8"))
    if parameter_json.get("saturated"):
        raise ValueError(f"parameter exporter reported quantization saturation: {parameter_json['saturated']}")
    _run_helper(helpers[1], [str(header), str(parameters), "--tag", "checkpoint_" + checkpoint_sha256[:12]], log)
    _run_helper(helpers[2], [str(parameters), str(fixed_header)], log)
    comparisons = {}
    for name, depth, width in PARAMETER_LAYOUT:
        words = _read_mem(parameters / name, depth, width)
        mismatches = [index for index, (left, right) in enumerate(zip(words, canonical_words[name])) if left != right]
        comparisons[name] = {
            "words": depth, "width": width, "mismatched_words": len(mismatches),
            "first_mismatched_addresses": mismatches[:8],
            "words_sha256": hashlib.sha256("".join(f"{word:0{(width + 3) // 4}x}\n" for word in words).encode("ascii")).hexdigest(),
            "canonical_file_sha256": canonical_hashes[name],
        }
    matches = all(item["mismatched_words"] == 0 for item in comparisons.values())
    artifacts = [header, header.with_suffix(".manifest.json"), normalized, fixed_header,
                 parameters / "bnn_params.json", *(parameters / name for name, _, _ in PARAMETER_LAYOUT)]
    result = {
        "schema_version": 1, "format": "rtl_checkpoint_export_v1", "status": "PASS",
        "checkpoint": str(checkpoint), "checkpoint_sha256": checkpoint_sha256, "source_format": source_format,
        "parameters_dir": str(parameters), "float_header": str(header), "fixed_header": str(fixed_header),
        "normalized_checkpoint": str(normalized), "manifest": str(manifest_path),
        "normalized_checkpoint_sha256": _sha256(normalized), "model_config": model_config,
        "batchnorm_epsilon": BN_EPS, "state_tensor_count": len(state),
        "parameter_word_count": sum(depth for _, depth, _ in PARAMETER_LAYOUT), "saturation_count": 0,
        "matches_canonical_parameters": matches, "canonical_parameters_dir": str(CANONICAL_PARAMETERS_DIR),
        "parameter_comparison": comparisons, "source_sha256": source_hashes,
        "artifact_sha256": {path.relative_to(out).as_posix(): _sha256(path) for path in artifacts},
        "normalization": "Stored float32/int64 tensors copied exactly; cfg records the validated RTL architecture. No training dataset used.",
        "float_header_binding": "Adjacent export_cpp manifest binds normalized_checkpoint.pt; this manifest binds original input and every artifact.",
    }
    manifest_path.write_text(json.dumps(result, indent=2, ensure_ascii=True, allow_nan=False) + "\n", encoding="utf-8")
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path, help="new output directory (normally verification/<run>/model)")
    arguments = parser.parse_args(argv)
    try:
        result = export_checkpoint(arguments.checkpoint, arguments.out)
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        parser.exit(2, f"checkpoint export failed: {error}\n")
    print(json.dumps(result, indent=2, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
