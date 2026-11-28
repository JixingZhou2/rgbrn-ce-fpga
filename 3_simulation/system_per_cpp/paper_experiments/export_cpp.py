"""Export supported paper binary checkpoints to the standalone floating C++ core.

Supported: pc gate, 64 channels, mixed dilation, circular padding, one or more
residual blocks. All real-valued parameters remain real-valued. This exports a
software numerical reference; it defines neither an integer network nor a
hardware parameter layout.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import torch

from .data import LTS_SIGN, MASK, file_sha256
from .models import DEFAULT_DILS_1, DEFAULT_DILS_2, ModelConfig, load_checkpoint


def require_supported(config: ModelConfig):
    required = {"model": "binary", "gate": "pc", "channels": 64,
                "dilation": "mixed", "padding": "circular"}
    wrong = {key: getattr(config, key) for key, expected in required.items() if getattr(config, key) != expected}
    if wrong or config.blocks < 1:
        raise ValueError(f"C++ export supports binary/pc/64 channels/mixed/circular with blocks >= 1; incompatible {wrong}")


def manifest_path(weights):
    return Path(weights).with_suffix(".manifest.json")


def _array(name, value, ctype="double"):
    value = np.asarray(value)
    dimensions = "".join(f"[{size}]" for size in value.shape)
    values = value.reshape(-1)
    if ctype == "uint64_t":
        formatted = [f"0x{int(item):016x}ULL" for item in values]
    elif ctype == "int":
        formatted = [str(int(item)) for item in values]
    else:
        if not np.isfinite(values).all():
            raise ValueError(f"nonfinite exported tensor {name}")
        formatted = [repr(float(item)) for item in values]
    lines = [f"static const {ctype} {name}{dimensions} = {{"]
    lines.extend("  " + ", ".join(formatted[start:start + 8]) + "," for start in range(0, len(formatted), 8))
    return "\n".join([*lines, "};", ""])


def _pack_signs(weights):
    """(8,64,3) -> (8,3), bit c denotes latent weight >= 0."""
    if weights.shape != (8, 64, 3):
        raise ValueError(f"unexpected binary branch shape {weights.shape}")
    bit_values = np.left_shift(np.uint64(1), np.arange(64, dtype=np.uint64))
    return ((weights >= 0).astype(np.uint64) * bit_values[None, :, None]).sum(axis=1, dtype=np.uint64)


def export_checkpoint(checkpoint, weights):
    """Write new header and adjacent manifest; refuse either existing output."""
    checkpoint, weights = Path(checkpoint).resolve(), Path(weights).resolve()
    if weights.suffix.lower() not in {".h", ".hpp"}:
        raise ValueError("weights output must be a .h or .hpp file")
    manifest_file = manifest_path(weights)
    if weights.exists() or manifest_file.exists():
        raise FileExistsError("weight header or its manifest already exists; choose a new output path")
    model, config, _ = load_checkpoint(checkpoint, device="cpu")
    require_supported(config)
    state = {key: value.detach().cpu().numpy() for key, value in model.state_dict().items()}
    for key, value in state.items():
        if not np.isfinite(value).all():
            raise ValueError(f"checkpoint contains nonfinite tensor {key}")
        if key.endswith("running_var") and np.any(value < 0):
            raise ValueError(f"checkpoint has negative BatchNorm variance {key}")
    eps_values = {module.eps for module in model.modules() if isinstance(module, torch.nn.BatchNorm1d)}
    if len(eps_values) != 1:
        raise ValueError("standalone C++ core requires a shared BatchNorm epsilon")
    epsilon = eps_values.pop()
    digest = file_sha256(checkpoint)
    blocks = config.blocks
    header = [
        "// Standalone floating numerical model, generated from a paper checkpoint.\n"
        "// Binary signs use bit c = (w[o,c,t] >= 0); alpha is mean(abs(w)) in float64.\n"
        f"// checkpoint_sha256: {digest}\n#pragma once\n#include <stdint.h>\n",
        f'#define CE_TAG "paper_{digest[:12]}"\n#define CE_NOISE_MODE 2\n'
        f"#define CE_NBLOCK {blocks}\n#define CE_CH 64\n#define CE_NFFT 64\n"
        "#define CE_GROUPS 8\n#define CE_CPG 8\n#define CE_K 3\n#define CE_KIO 5\n"
        f"#define CE_BN_EPS {epsilon!r}\n#define CE_MU {float(state['mu'])!r}\n"
        f"#define CE_S_RAW {float(state['s_raw'])!r}\n",
        _array("CE_DILS_C1", DEFAULT_DILS_1, "int"), _array("CE_DILS_C2", DEFAULT_DILS_2, "int"),
        _array("CE_TONE_MASK", MASK.astype(int), "int"), _array("CE_LTS_SIGN", LTS_SIGN.astype(int), "int"),
        _array("CE_STEM_W", state["stem.weight"]), _array("CE_STEM_B", state["stem.bias"]),
    ]
    for exported, key in (("RS1_BETA", "rs1.beta"), ("RS2_BETA", "rs2.beta")):
        header.append(_array("CE_" + exported, np.stack([state[f"blocks.{b}.{key}"].reshape(-1) for b in range(blocks)])))
    for conv in (1, 2):
        masks = np.zeros((blocks, 8, 8, 3), dtype=np.uint64)
        alphas = np.zeros((blocks, 8, 8), dtype=np.float64)
        for block in range(blocks):
            for branch in range(8):
                weight = state[f"blocks.{block}.conv{conv}.branches.{branch}.weight"]
                masks[block, branch] = _pack_signs(weight)
                alphas[block, branch] = np.abs(weight.astype(np.float64)).mean(axis=(1, 2))
        header.extend([_array(f"CE_C{conv}_W", masks, "uint64_t"), _array(f"CE_C{conv}_ALPHA", alphas)])
    for exported, key in (("BN1", "bn1"), ("BN2", "bn2")):
        for attr in ("weight", "bias", "running_mean", "running_var"):
            header.append(_array(f"CE_{exported}_{attr.upper()}",
                                 np.stack([state[f"blocks.{b}.{key}.{attr}"] for b in range(blocks)])))
    for exported, key in (("ACT1", "act1"), ("ACTO", "act_out")):
        for attr in ("gamma", "zeta", "slope"):
            header.append(_array(f"CE_{exported}_{attr.upper()}",
                                 np.stack([state[f"blocks.{b}.{key}.{attr}"].reshape(-1) for b in range(blocks)])))
    for attr in ("weight", "bias", "running_mean", "running_var"):
        header.append(_array(f"CE_BNOUT_{attr.upper()}", state[f"bn_out.{attr}"]))
    header.extend([_array("CE_HEAD_W", state["head.weight"]), _array("CE_HEAD_B", state["head.bias"])])
    weights.parent.mkdir(parents=True, exist_ok=True)
    with weights.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write("\n".join(header))
    manifest = dict(
        schema_version=1, format="paper_float_cpp_header_v1", checkpoint=str(checkpoint),
        checkpoint_sha256=digest, weights_file=weights.name, weights_sha256=file_sha256(weights),
        model_config=config.to_dict(), exporter_sha256=file_sha256(__file__),
        source_hashes={"models.py": file_sha256(Path(__file__).with_name("models.py")),
                       "data.py": file_sha256(Path(__file__).with_name("data.py"))},
        real_parameter_encoding="round-trip double literals of stored parameters; per-output binary alpha calculated in float64",
        binary_sign_encoding="uint64 bit c is (latent_weight[o,c,t] >= 0)",
        scope="standalone floating C++ behavioral reference; no integer network or hardware implementation",
    )
    with manifest_file.open("x", encoding="utf-8") as stream:
        json.dump(manifest, stream, indent=2, allow_nan=False)
    return dict(weights=str(weights), manifest=str(manifest_file), **manifest)


def verify_export(weights, checkpoint):
    """Require a valid header/checkpoint binding before comparing implementations."""
    weights, checkpoint = Path(weights).resolve(), Path(checkpoint).resolve()
    metadata_file = manifest_path(weights)
    if not weights.is_file() or not metadata_file.is_file():
        raise ValueError("explicit --weights requires a header and adjacent export_cpp manifest")
    metadata = json.loads(metadata_file.read_text(encoding="utf-8"))
    if metadata.get("format") != "paper_float_cpp_header_v1":
        raise ValueError("unsupported or missing weight manifest format")
    if metadata.get("weights_sha256") != file_sha256(weights):
        raise ValueError("exported weight header hash mismatch")
    if metadata.get("checkpoint_sha256") != file_sha256(checkpoint):
        raise ValueError("weight header belongs to a different checkpoint")
    _, config, _ = load_checkpoint(checkpoint, device="cpu")
    require_supported(config)
    if metadata.get("model_config") != config.to_dict():
        raise ValueError("weight header model configuration mismatch")
    return metadata


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint", required=True)
    parser.add_argument("--out", required=True, help="new .h file; adjacent manifest is also created")
    args = parser.parse_args(argv)
    result = export_checkpoint(args.checkpoint, args.out)
    print(json.dumps({key: result[key] for key in ("weights", "manifest", "checkpoint_sha256", "weights_sha256")}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
