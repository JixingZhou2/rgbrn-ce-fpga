"""LSDNN topology of Haq et al. (PROTOCOL.md Sec. 3), adapted to the RG-BRN data interface.

Input: normalised average of the two L-LTF LS observations on the 52 active tones, flattened to 104
values (52 real parts, then 52 imaginary parts; FFT bins 1..26 and 38..63).  The 104 outputs are the
estimate itself in the same normalised units.  No residual, gate, SNR input, batch norm or dropout.
FP32, PyTorch default nn.Linear initialisation.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

import torch
from torch import nn

from paper_experiments.models import tone_mask


@dataclass(frozen=True)
class MLPConfig:
    # JSON-native field types only: training.py compares run_config.json with the object kept in last.pt.
    model: str
    hidden_layers: int
    hidden_width: int
    inputs: int = 104
    outputs: int = 104
    hidden_activation: str = "relu"
    output_activation: str = "linear"
    gate: str = "none"

    def to_dict(self):
        return asdict(self)


VARIANTS = {
    "lsdnn1": dict(label="A", hidden_layers=1, hidden_width=52, params=10972, macs=10816, fp32_bytes=43888),
    "lsdnn2": dict(label="B", hidden_layers=2, hidden_width=104, params=32760, macs=32448, fp32_bytes=131040),
}


def variant_config(name: str) -> MLPConfig:
    spec = VARIANTS[name]
    return MLPConfig(model=name, hidden_layers=spec["hidden_layers"], hidden_width=spec["hidden_width"])


class LSDNN(nn.Module):
    def __init__(self, config: MLPConfig):
        super().__init__()
        self.config = config
        layers, previous = [], config.inputs
        for _ in range(config.hidden_layers):
            layers.extend([nn.Linear(previous, config.hidden_width), nn.ReLU()])
            previous = config.hidden_width
        layers.append(nn.Linear(previous, config.outputs))
        self.mlp = nn.Sequential(*layers)
        self.register_buffer("mask", tone_mask(), persistent=False)

    def forward(self, x, snr_db=None):  # snr_db is accepted for the common interface and ignored
        if x.ndim != 3 or tuple(x.shape[1:]) != (4, 64):
            raise ValueError("expected normalized input [N,4,64]")
        base = (x[:, :2] + x[:, 2:]) * 0.5
        compact = base[:, :, self.mask].reshape(-1, 104)
        output = torch.zeros_like(base)
        output[:, :, self.mask] = self.mlp(compact).reshape(-1, 2, 52)
        return output


def build_mlp(config) -> LSDNN:
    if not isinstance(config, MLPConfig):
        config = MLPConfig(**dict(config))
    expected = variant_config(config.model)
    if config != expected:
        raise ValueError(f"configuration differs from the protocol variant: {config} != {expected}")
    return LSDNN(config)


def count_parameters(model) -> int:
    return sum(p.numel() for p in model.parameters())


def count_macs(model) -> int:
    return sum(m.in_features * m.out_features for m in model.modules() if isinstance(m, nn.Linear))


def check_variant_counts(name: str) -> dict:
    model = build_mlp(variant_config(name))
    got = dict(params=count_parameters(model), macs=count_macs(model),
               fp32_bytes=sum(p.numel() * p.element_size() for p in model.parameters()))
    for key, value in got.items():
        if value != VARIANTS[name][key]:
            raise ValueError(f"{name}: {key} = {value}, protocol states {VARIANTS[name][key]}")
    if any(p.dtype != torch.float32 for p in model.parameters()):
        raise ValueError("model is not FP32")
    return got
