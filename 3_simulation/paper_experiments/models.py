"""Standalone research models; no dependency on implementation or deployment code.

The default binary network preserves the saved v6 parameter names and arithmetic.
The INT8 variant simulates convolution W8A8 with symmetric fake quantization. BN,
biases, residuals, nonlinearities and reliability processing remain floating point;
this is deliberately not an integer-only deployment model.
"""
from __future__ import annotations

import copy
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Any, Mapping

import numpy as np
import torch
from torch import nn
from torch.nn import functional as F


DEFAULT_DILS_1 = (1, 2, 3, 4, 6, 8, 11, 16)
DEFAULT_DILS_2 = (2, 3, 4, 6, 8, 10, 14, 16)


@dataclass(frozen=True)
class ModelConfig:
    model: str = "binary"
    gate: str = "pc"
    channels: int = 64
    blocks: int = 7
    dilation: str = "mixed"
    uniform_dilation: int = 1
    padding: str = "circular"
    fixed_gate: float = 0.5
    mlp_width: int = 128
    mlp_depth: int = 2

    def __post_init__(self):
        if self.model not in {"binary", "fp32", "int8", "optcomnet"}:
            raise ValueError("model must be binary, fp32, int8, or optcomnet")
        if self.gate not in {"pc", "l2", "fixed", "none", "oracle"}:
            raise ValueError("unsupported gate")
        if self.channels < 8 or self.channels % 8 or self.blocks < 1:
            raise ValueError("channels must be a positive multiple of 8; blocks >= 1")
        if self.dilation not in {"mixed", "uniform"} or self.uniform_dilation < 1:
            raise ValueError("invalid dilation configuration")
        if self.padding not in {"circular", "zeros"}:
            raise ValueError("padding must be circular or zeros")
        if not 0 <= self.fixed_gate <= 1:
            raise ValueError("fixed_gate must be in [0, 1]")
        if self.mlp_width < 1 or self.mlp_depth < 1:
            raise ValueError("MLP dimensions must be positive")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def tone_mask(device=None) -> torch.Tensor:
    mask = torch.zeros(64, dtype=torch.bool, device=device)
    mask[1:27] = True
    mask[38:64] = True
    return mask


class BinarizeSTE(torch.autograd.Function):
    @staticmethod
    def forward(ctx, x):
        ctx.save_for_backward(x)
        out = torch.where(x >= 0, 1.0, -1.0)
        return out.to(x.dtype)

    @staticmethod
    def backward(ctx, grad):
        (x,) = ctx.saved_tensors
        return torch.where(x.abs() <= 1, grad, 0.0)


def binarize(x):
    return BinarizeSTE.apply(x)


class RSign(nn.Module):
    def __init__(self, channels, binary=True):
        super().__init__()
        self.beta = nn.Parameter(torch.zeros(1, channels, 1))
        self.binary = binary

    def forward(self, x):
        shifted = x - self.beta
        return binarize(shifted) if self.binary else shifted


class RPReLU(nn.Module):
    def __init__(self, channels):
        super().__init__()
        self.gamma = nn.Parameter(torch.zeros(1, channels, 1))
        self.zeta = nn.Parameter(torch.zeros(1, channels, 1))
        self.slope = nn.Parameter(torch.full((1, channels, 1), 0.25))

    def forward(self, x):
        return F.prelu(x - self.gamma, self.slope.view(-1)) + self.zeta


class SymmetricFakeQuant(nn.Module):
    """Signed [-127,127], max-abs observer; weights can be per output channel.

    Ranges update only in training mode with observe_enabled=True. Eval rejects
    uncalibrated observers instead of silently deriving ranges from test inputs.
    Training/calibration data therefore determine all evaluation quantizers.
    """
    def __init__(self, channels: int | None = None):
        super().__init__()
        self.channels = channels
        self.register_buffer("observed_max", torch.zeros(channels or 1))
        self.register_buffer("initialized", torch.tensor(False))
        self.register_buffer("observe_enabled", torch.tensor(True))

    def forward(self, x):
        if self.training and bool(self.observe_enabled):
            with torch.no_grad():
                if self.channels is None:
                    observed = x.detach().abs().amax().reshape(1)
                else:
                    observed = x.detach().abs().flatten(1).amax(1)
                self.observed_max.copy_(torch.maximum(self.observed_max, observed))
                self.initialized.fill_(True)
        if not bool(self.initialized):
            raise RuntimeError("INT8 quantizer is uncalibrated; use training/calibration data first")
        scale = self.observed_max.clamp_min(1e-8) / 127.0
        shape = (self.channels,) + (1,) * (x.ndim - 1) if self.channels else (1,) * x.ndim
        scale = scale.reshape(shape).to(dtype=x.dtype)
        clipped = (x / scale).clamp(-127, 127)
        rounded = clipped + (clipped.round() - clipped).detach()
        return rounded * scale


class QATConv1d(nn.Conv1d):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.activation_quant = SymmetricFakeQuant()
        self.weight_quant = SymmetricFakeQuant(self.out_channels)

    def forward(self, x):
        return self._conv_forward(self.activation_quant(x), self.weight_quant(self.weight), self.bias)


def _pad(x, pad, mode):
    if not pad:
        return x
    if mode == "zeros":
        return F.pad(x, (pad, pad))
    # index_select also supports a dilation larger than the signal length.
    index = torch.arange(-pad, x.shape[-1] + pad, device=x.device) % x.shape[-1]
    return x.index_select(2, index)


class ConvBranch(nn.Module):
    def __init__(self, cin, cout, dilation, config):
        super().__init__()
        self.weight = nn.Parameter(torch.randn(cout, cin, 3) * 0.05)
        self.d = dilation
        self.pad = dilation
        self.kind = config.model
        self.padding_mode = config.padding
        if self.kind == "int8":
            self.activation_quant = SymmetricFakeQuant()
            self.weight_quant = SymmetricFakeQuant(cout)

    def convolve(self, padded):
        if self.kind == "binary":
            alpha = self.weight.abs().mean(dim=(1, 2), keepdim=True)
            weight = binarize(self.weight) * alpha
        elif self.kind == "int8":
            weight = self.weight_quant(self.weight)
            padded = self.activation_quant(padded)
        else:
            weight = self.weight
        return F.conv1d(padded, weight, dilation=self.d)

    def forward(self, x):
        return self.convolve(_pad(x, self.pad, self.padding_mode))


class MixedDilConv(nn.Module):
    def __init__(self, channels, dils, config):
        super().__init__()
        self.branches = nn.ModuleList([ConvBranch(channels, channels // 8, d, config) for d in dils])
        self.padding_mode = config.padding

    def forward(self, x):
        if self.padding_mode != "circular":
            return torch.cat([branch(x) for branch in self.branches], dim=1)
        # Match the legacy shared circular padding/cropping arithmetic exactly.
        length = x.shape[2]
        largest = max(branch.pad for branch in self.branches)
        padded = _pad(x, largest, "circular")
        result = []
        for branch in self.branches:
            output = branch.convolve(padded)
            offset = largest - branch.pad
            result.append(output[:, :, offset:offset + length] if offset else output)
        return torch.cat(result, dim=1)


class ResidualBlock(nn.Module):
    def __init__(self, config):
        super().__init__()
        ch = config.channels
        first = DEFAULT_DILS_1 if config.dilation == "mixed" else (config.uniform_dilation,) * 8
        second = DEFAULT_DILS_2 if config.dilation == "mixed" else (config.uniform_dilation,) * 8
        self.rs1, self.conv1 = RSign(ch, config.model == "binary"), MixedDilConv(ch, first, config)
        self.bn1, self.act1 = nn.BatchNorm1d(ch), RPReLU(ch)
        self.rs2, self.conv2 = RSign(ch, config.model == "binary"), MixedDilConv(ch, second, config)
        self.bn2, self.act_out = nn.BatchNorm1d(ch), RPReLU(ch)

    def forward(self, x):
        hidden = self.act1(self.bn1(self.conv1(self.rs1(x))))
        hidden = self.bn2(self.conv2(self.rs2(hidden)))
        return self.act_out(x + hidden)


def reliability_db(x, mode="pc", *, force_fp32=True):
    # Float32 here is intentional for exact compatibility with the v6 model.
    if force_fp32:
        x = x.float()
    mask = tone_mask(x.device)
    h1 = torch.complex(x[:, 0], x[:, 1])[:, mask]
    h2 = torch.complex(x[:, 2], x[:, 3])[:, mask]
    if mode == "pc":
        power = (h1.abs() ** 2).sum(1) + (h2.abs() ** 2).sum(1)
        corr = (h1 * h2.conj()).sum(1).abs()
        difference = (power - 2 * corr).clamp_min(1e-9)
        return 10 * torch.log10((2 * corr / difference).clamp(1e-3, 1e6))
    if mode == "l2":
        difference = h1 - h2
        noise = (difference.real ** 2).sum(1) + (difference.imag ** 2).sum(1)
        power = (((h1 + h2) * 0.5).abs() ** 2).sum(1)
        return 10 * torch.log10((power / noise.clamp_min(1e-9)).clamp(1e-3, 1e6))
    raise ValueError(f"unsupported reliability feature {mode}")


class BinaryResidualEstimator(nn.Module):
    def __init__(self, config: ModelConfig):
        super().__init__()
        self.config = config
        self.reference_precision = None
        conv = QATConv1d if config.model == "int8" else nn.Conv1d
        self.stem = conv(4, config.channels, 5, padding=2, padding_mode=config.padding)
        self.blocks = nn.Sequential(*[ResidualBlock(config) for _ in range(config.blocks)])
        self.bn_out = nn.BatchNorm1d(config.channels)
        self.head = conv(config.channels + 2, 2, 5, padding=2, padding_mode=config.padding)
        self.mu = nn.Parameter(torch.tensor(10.0))
        self.s_raw = nn.Parameter(torch.tensor(8.0))

    def gate_value(self, x, snr_db=None):
        mode = self.config.gate
        if mode in {"none", "fixed"}:
            value = 0.0 if mode == "none" else self.config.fixed_gate
            return x.new_full((x.shape[0], 1, 1), value)
        if mode == "oracle":
            if snr_db is None:
                raise ValueError("oracle gate requires explicitly supplied SNR labels")
            feature = torch.as_tensor(snr_db, device=x.device, dtype=torch.float32)
            if feature.numel() != x.shape[0] or not torch.isfinite(feature).all():
                raise ValueError("oracle gate expects one finite SNR label per sample")
        else:
            feature = reliability_db(x, mode, force_fp32=self.reference_precision != "double")
        return torch.sigmoid((feature.reshape(-1, 1, 1) - self.mu) / (F.softplus(self.s_raw) + 0.1))

    def forward(self, x, snr_db=None):
        if x.ndim != 3 or tuple(x.shape[1:]) != (4, 64):
            raise ValueError("expected normalized input [N,4,64]")
        base = torch.stack([(x[:, 0] + x[:, 2]) * 0.5, (x[:, 1] + x[:, 3]) * 0.5], dim=1)
        gate = self.gate_value(x, snr_db)
        features = self.bn_out(self.blocks(self.stem(x)))
        # No-gate ablation retains the LS head input and applies the full residual.
        head_base = base if self.config.gate == "none" else gate * base
        delta = self.head(torch.cat([features, head_base], dim=1))
        return base + (1.0 - gate) * delta


class OptComNetAdapted(nn.Module):
    """OptComNet-inspired task adaptation, not an exact published reproduction.

    Input is the real/imaginary LS average on 52 tones (104 scalars); a compact
    ReLU MLP predicts a residual on those tones. It uses no oracle SNR or gate.
    """
    def __init__(self, config: ModelConfig):
        super().__init__()
        self.config = config
        layers = []
        previous = 104
        for _ in range(config.mlp_depth):
            layers.extend([nn.Linear(previous, config.mlp_width), nn.ReLU()])
            previous = config.mlp_width
        layers.append(nn.Linear(previous, 104))
        self.mlp = nn.Sequential(*layers)
        self.register_buffer("mask", tone_mask(), persistent=False)

    def forward(self, x, snr_db=None):
        if x.ndim != 3 or tuple(x.shape[1:]) != (4, 64):
            raise ValueError("expected normalized input [N,4,64]")
        base = (x[:, :2] + x[:, 2:]) * 0.5
        compact = base[:, :, self.mask].reshape(-1, 104)
        output = torch.zeros_like(base)
        output[:, :, self.mask] = (compact + self.mlp(compact)).reshape(-1, 2, 52)
        return output


def build_model(config: ModelConfig | Mapping[str, Any] | None = None) -> nn.Module:
    if config is None:
        config = ModelConfig()
    elif not isinstance(config, ModelConfig):
        config = ModelConfig(**dict(config))
    return OptComNetAdapted(config) if config.model == "optcomnet" else BinaryResidualEstimator(config)


def clamp_binary_weights(model):
    with torch.no_grad():
        for module in model.modules():
            if isinstance(module, ConvBranch) and module.kind == "binary":
                module.weight.clamp_(-1, 1)


def set_observers_enabled(model, enabled: bool):
    for module in model.modules():
        if isinstance(module, SymmetricFakeQuant):
            module.observe_enabled.fill_(enabled)


def initialize_from_checkpoint(model, path):
    """Load trusted local weights; only missing QAT observer buffers are allowed.

    A FP32 checkpoint may initialize QAT. Architecture/shape mismatches and every
    missing trainable tensor are errors. Legacy binary default loading is strict.
    """
    checkpoint = torch.load(Path(path), map_location="cpu", weights_only=False)
    state = checkpoint.get("sd", checkpoint.get("state_dict"))
    if state is None:
        raise ValueError("checkpoint has neither sd nor state_dict")
    qat = getattr(model, "config", ModelConfig()).model == "int8"
    incompatible = model.load_state_dict(state, strict=not qat)
    if qat:
        observer_suffixes = (".observed_max", ".initialized", ".observe_enabled")
        if incompatible.unexpected_keys or any(not k.endswith(observer_suffixes) for k in incompatible.missing_keys):
            raise ValueError(f"incompatible pretrained weights: {incompatible}")
    return checkpoint


def load_checkpoint(path, device="cpu"):
    checkpoint = torch.load(Path(path), map_location="cpu", weights_only=False)
    config_values = checkpoint.get("model_config")
    if config_values is None:
        # The retained legacy checkpoint is a binary, pc-gated v6 model.
        legacy = checkpoint.get("cfg", {})
        if legacy.get("noise_mode", "pc") != "pc":
            raise ValueError("legacy checkpoints with a non-pc feature require an explicit configuration")
        config = ModelConfig()
    else:
        allowed = {field.name for field in fields(ModelConfig)}
        unexpected = set(config_values) - allowed
        if unexpected:
            raise ValueError(f"unknown model configuration keys: {sorted(unexpected)}")
        config = ModelConfig(**config_values)
    model = build_model(config)
    model.load_state_dict(checkpoint["sd"], strict=True)
    return model.to(device).eval(), config, checkpoint


@torch.inference_mode()
def predict(model, dataset, batch_size=128, device="cpu"):
    """Return denormalized complex [N,64] estimates; evaluation never fits ranges."""
    from .data import normalize_observations
    if batch_size < 1:
        raise ValueError("batch_size must be positive")
    x, _, rms = normalize_observations(dataset)
    model = model.to(device).eval()
    predictions = np.zeros((len(x), 64), dtype=np.complex64)
    mask = np.asarray(dataset["mask"], dtype=bool)
    for start in range(0, len(x), batch_size):
        stop = min(start + batch_size, len(x))
        xb = torch.as_tensor(x[start:stop], device=device, dtype=next(model.parameters()).dtype)
        snr = torch.as_tensor(dataset["snr_db"][start:stop], device=device)
        output = model(xb, snr).cpu().numpy()
        predictions[start:stop] = (output[:, 0] + 1j * output[:, 1]) * rms[start:stop, None]
    predictions[:, ~mask] = 0
    return predictions


predict_model = predict


@torch.inference_mode()
def predict_precision(model, dataset, precision="double", batch_size=128, device="cpu", rms_floor=1e-6):
    """Independent floating reference, including normalization and reliability.

    Uses a model copy so default legacy FP32 feature arithmetic and training state
    are unchanged. This is an algorithmic precision reference, not a new trained
    model. Double returns complex128; float returns complex64.
    """
    if precision not in {"double", "float"} or batch_size < 1 or not np.isfinite(rms_floor) or rms_floor <= 0:
        raise ValueError("precision must be double or float and batch_size positive")
    if getattr(model, "config", ModelConfig()).model == "int8":
        raise ValueError("floating reference precision comparison excludes the QAT model")
    dtype = torch.float64 if precision == "double" else torch.float32
    ctype = np.complex128 if precision == "double" else np.complex64
    rtype = np.float64 if precision == "double" else np.float32
    ref = copy.deepcopy(model).to(device=device, dtype=dtype).eval()
    if isinstance(ref, BinaryResidualEstimator):
        ref.reference_precision = precision
    mask = np.asarray(dataset["mask"], dtype=bool)
    h1 = np.where(mask, dataset["h1"], 0).astype(ctype)
    h2 = np.where(mask, dataset["h2"], 0).astype(ctype)
    base = (h1 + h2) * 0.5
    rms = np.sqrt((base.real[:, mask] ** 2 + base.imag[:, mask] ** 2).mean(axis=1)).clip(rms_floor)
    x = np.stack([h1.real, h1.imag, h2.real, h2.imag], axis=1) / rms[:, None, None]
    predictions = np.zeros((len(h1), 64), dtype=ctype)
    for start in range(0, len(h1), batch_size):
        stop = min(start + batch_size, len(h1))
        xb = torch.as_tensor(x[start:stop].astype(rtype, copy=False), device=device, dtype=dtype)
        snr = torch.as_tensor(dataset["snr_db"][start:stop], device=device, dtype=dtype)
        output = ref(xb, snr).cpu().numpy()
        predictions[start:stop] = (output[:, 0] + 1j * output[:, 1]) * rms[start:stop, None]
    predictions[:, ~mask] = 0
    return predictions


@torch.inference_mode()
def calibrate_quantizers(model, dataset, batch_size=128, device="cpu"):
    """Fit QAT ranges only on explicitly labelled train/calibration data.

    BN statistics and trainable parameters are frozen. The caller's module modes
    and observation-enable flags are restored even if calibration fails.
    """
    from .data import normalize_observations
    if dataset.get("metadata", {}).get("split") not in {"train", "calibration"}:
        raise ValueError("quantizer calibration accepts only train or calibration split")
    if batch_size < 1:
        raise ValueError("batch_size must be positive")
    modes = {module: module.training for module in model.modules()}
    quantizers = [module for module in model.modules() if isinstance(module, SymmetricFakeQuant)]
    enabled = [bool(module.observe_enabled) for module in quantizers]
    if not quantizers:
        raise ValueError("model has no QAT quantizers")
    x, _, _ = normalize_observations(dataset)
    model.to(device).eval()
    try:
        for module in quantizers:
            module.train()
            module.observe_enabled.fill_(True)
        for start in range(0, len(x), batch_size):
            stop = min(start + batch_size, len(x))
            model(torch.as_tensor(x[start:stop], device=device),
                  torch.as_tensor(dataset["snr_db"][start:stop], device=device))
    finally:
        for module, was_training in modes.items():
            module.training = was_training
        for module, was_enabled in zip(quantizers, enabled):
            module.observe_enabled.fill_(was_enabled)
    return model
