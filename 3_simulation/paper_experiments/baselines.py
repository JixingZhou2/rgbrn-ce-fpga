"""Training-only classical estimators for the dual-LTF paper experiments.

All predictors consume observed ``h1``/``h2`` only, except the explicitly
labelled oracle, which also consumes the simulator's per-observation complex
noise variance. ``href`` is needed exclusively for fitting and validation.
Models and validation choices are serialized without pickle.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any, Mapping

import numpy as np


BASELINE_NAMES = (
    "ls", "smooth", "dft", "linear_lmmse", "practical_lmmse", "oracle_lmmse",
    "gate_smooth", "gate_dft",
)
DEFAULT_CONFIG = {
    "smooth_spans": [3, 5, 7],
    "dft_lengths": [4, 8, 12, 16],
    "dft_ridges": [0.0, 1e-4, 1e-2, 0.1, 1.0],
    "linear_ridges": [1e-6, 1e-4, 1e-2, 0.1, 1.0, 10.0],
    "practical_noise_estimators": ["phasepc", "l2"],
    "practical_noise_scales": [0.5, 1.0, 2.0],
    "gate_mu_db": [5.0, 10.0, 15.0, 20.0],
    "gate_s_db": [2.0, 5.0, 10.0],
    "gate_feature": "phasepc",
}


def _observations(dataset: Mapping[str, Any]):
    h1 = np.asarray(dataset["h1"], dtype=np.complex128)
    h2 = np.asarray(dataset["h2"], dtype=np.complex128)
    mask = np.asarray(dataset["mask"], dtype=bool)
    if h1.ndim != 2 or h1.shape != h2.shape or h1.shape[1] != 64:
        raise ValueError("h1 and h2 must have matching [N, 64] shapes")
    if not len(h1) or mask.shape != (64,) or not np.any(mask):
        raise ValueError("A nonempty dataset and a [64] active-tone mask are required")
    if not np.all(np.isfinite(h1)) or not np.all(np.isfinite(h2)):
        raise ValueError("Observations must be finite")
    return h1, h2, mask


def _reference(dataset: Mapping[str, Any]):
    h1, _, _ = _observations(dataset)
    reference = np.asarray(dataset["href"], dtype=np.complex128)
    if reference.shape != h1.shape or not np.all(np.isfinite(reference)):
        raise ValueError("href must be a finite [N, 64] array")
    return reference


def _plane(dataset: Mapping[str, Any]) -> str:
    metadata = dataset.get("metadata", {})
    if not isinstance(metadata, Mapping) or not metadata.get("reference_plane"):
        raise ValueError("metadata.reference_plane is required")
    return str(metadata["reference_plane"])


def _ideal_plane(dataset: Mapping[str, Any]) -> bool:
    return _plane(dataset).lower().replace("_", "").replace("-", "") in {
        "a", "planea", "ideal", "idealchannel", "idealfft", "idealfftchannel",
    }


def _validate_fit_data(train: Mapping[str, Any], val: Mapping[str, Any]):
    _reference(train)
    _reference(val)
    for dataset, split in ((train, "train"), (val, "val")):
        if dataset.get("metadata", {}).get("split") != split:
            raise ValueError(f"Fitting requires metadata.split={split!r}")
        for key in ("sample_id", "channel_id"):
            values = np.asarray(dataset.get(key, []))
            if values.ndim != 1 or len(values) != len(dataset["h1"]):
                raise ValueError(f"{split}.{key} must identify every sample")
            if any(not str(v).strip() for v in values):
                raise ValueError(f"{split}.{key} contains an empty identity")
        if len(set(map(str, dataset["sample_id"]))) != len(dataset["h1"]):
            raise ValueError(f"Duplicate sample_id in {split}")
    if _plane(train) != _plane(val):
        raise ValueError("Train/validation reference planes must match")
    for field in ("target_definition", "snr_definition"):
        train_value = train["metadata"].get(field)
        val_value = val["metadata"].get(field)
        if train_value is not None and val_value is not None and train_value != val_value:
            raise ValueError(f"Train/validation {field} must match")
    if not np.array_equal(train["mask"], val["mask"]):
        raise ValueError("Train/validation masks must match")
    for key in ("sample_id", "channel_id", "channel_fingerprint"):
        if key not in train or key not in val:
            continue
        if set(map(str, train[key])) & set(map(str, val[key])):
            raise ValueError(f"Train/validation {key} overlap: data leakage")


def _content_sha256(dataset):
    digest = hashlib.sha256()
    for key in ("h1", "h2", "href", "mask", "sample_id", "channel_id"):
        array = np.ascontiguousarray(dataset[key])
        digest.update(key.encode())
        digest.update(str(array.dtype).encode())
        digest.update(str(array.shape).encode())
        if array.dtype.hasobject:
            digest.update(json.dumps(array.tolist(), ensure_ascii=False).encode())
        else:
            digest.update(array.tobytes())
    digest.update(json.dumps(dataset["metadata"], sort_keys=True, default=str).encode())
    return digest.hexdigest()


def assert_evaluation_disjoint(dataset, state):
    """Reject evaluation samples/channels seen by fitting or model selection."""
    provenance = state["provenance"]
    for split in ("train", "val"):
        for field, plural in (("sample_id", "sample_ids"), ("channel_id", "channel_ids"), ("channel_fingerprint", "channel_fingerprints")):
            fitted = provenance.get(f"{split}_{plural}", [])
            if fitted and field in dataset and set(map(str, dataset[field])) & set(fitted):
                raise ValueError(f"Evaluation leakage: {field} overlap with {split}")


def estimate_noise_features(h1, h2=None, mask=None, eps_relative=1e-12):
    """Return scale-invariant dual-LTF SNRs and per-observation noise powers.

    ``phasepc`` uses |sum(h1*conj(h2))| and is invariant to a common relative
    phase; ``l2`` uses the unaligned difference. Neither changes the reference
    phase of the channel predictions. Absolute noise powers scale with |gain|².
    A dataset dictionary can be supplied as the first argument.
    """
    if isinstance(h1, Mapping):
        h1, h2, mask = _observations(h1)
    else:
        h1 = np.asarray(h1, dtype=np.complex128)
        h2 = np.asarray(h2, dtype=np.complex128)
        if h1.ndim != 2 or h1.shape != h2.shape:
            raise ValueError("Noise features require matching [N, K] observations")
        if mask is None:
            mask = np.ones(h1.shape[1], dtype=bool)
        mask = np.asarray(mask, dtype=bool)
        if mask.shape != (h1.shape[1],) or not np.any(mask):
            raise ValueError("Invalid noise-feature mask")
        if not np.all(np.isfinite(h1)) or not np.all(np.isfinite(h2)):
            raise ValueError("Noise features require finite observations")
    if not 0 < eps_relative < 1:
        raise ValueError("eps_relative must be between zero and one")
    a, b = h1[:, mask], h2[:, mask]
    count = a.shape[1]
    power = np.sum(np.abs(a) ** 2 + np.abs(b) ** 2, axis=1)
    correlation = np.sum(a * b.conj(), axis=1)
    difference_pc = np.maximum(power - 2 * np.abs(correlation), 0)
    difference_l2 = np.sum(np.abs(a - b) ** 2, axis=1)
    floor = np.maximum(power * eps_relative, np.finfo(np.float64).tiny)

    def snr_db(signal, difference):
        ratio = np.maximum(signal, 0) / np.maximum(difference, floor)
        return 10 * np.log10(np.clip(ratio, eps_relative, 1 / eps_relative))

    return {
        "snr_phasepc_db": snr_db(2 * np.abs(correlation), difference_pc),
        "snr_l2_db": snr_db(power - difference_l2, difference_l2),
        "noise_var_phasepc": difference_pc / (2 * count),
        "noise_var_l2": difference_l2 / (2 * count),
        "observed_power": power / (2 * count),
        "phase_h2_to_h1_rad": np.angle(correlation),
    }


# A short alias is useful to experiment scripts and keeps the public API clear.
noise_features = estimate_noise_features


def partial_dft_matrix(mask, length: int):
    """Unnormalised 64-point DFT columns observed at the active subcarriers."""
    mask = np.asarray(mask, dtype=bool)
    if mask.shape != (64,) or not 1 <= int(length) <= int(mask.sum()):
        raise ValueError("DFT length must be positive and no larger than active tones")
    full = np.exp(-2j * np.pi * np.arange(64)[:, None] * np.arange(int(length))[None, :] / 64)
    return full[mask], full


def _dft_operator(mask, length, ridge):
    if not np.isfinite(ridge) or ridge < 0:
        raise ValueError("DFT ridge must be nonnegative and finite")
    observed, full = partial_dft_matrix(mask, length)
    # Scaling ridge by the average diagonal of A^H A makes the grid portable.
    gram = observed.conj().T @ observed
    regularizer = float(ridge) * float(np.trace(gram).real / length)
    inverse = np.linalg.solve(gram + regularizer * np.eye(length), observed.conj().T)
    return full @ inverse


def _ls(h1, h2, mask):
    result = np.zeros_like(h1)
    result[:, mask] = (h1[:, mask] + h2[:, mask]) / 2
    return result


def _smooth(ls, mask, span):
    if int(span) != span or span < 1 or span % 2 != 1:
        raise ValueError("Smoothing span must be a positive odd integer")
    indices = np.flatnonzero(mask)
    groups = np.split(indices, np.flatnonzero(np.diff(indices) != 1) + 1)
    result = np.zeros_like(ls)
    half = int(span) // 2
    for group in groups:
        # Renormalize the available window at band edges, without guard/DC data.
        for offset, tone in enumerate(group):
            neighbors = group[max(0, offset - half): min(len(group), offset + half + 1)]
            result[:, tone] = np.mean(ls[:, neighbors], axis=1)
    return result


def _augmented(h1, h2, mask):
    a, b = h1[:, mask], h2[:, mask]
    return np.concatenate((a.real, a.imag, b.real, b.imag), axis=1)


def _score(prediction, reference, mask):
    error = np.sum(np.abs(prediction[:, mask] - reference[:, mask]) ** 2, axis=1)
    power = np.sum(np.abs(reference[:, mask]) ** 2, axis=1)
    if np.any(power <= 1e-20):
        raise ValueError("Zero reference energy: NMSE is undefined")
    return float(np.mean(error / power))


def _covariance_lmmse(ls, mask, model, per_observation_noise):
    """Column-covariance LMMSE, evaluated as row vectors; two-LTF noise / 2."""
    noise = np.asarray(per_observation_noise, dtype=float)
    if noise.shape != (len(ls),) or np.any(noise < 0) or not np.all(np.isfinite(noise)):
        raise ValueError("LMMSE noise must be finite nonnegative per-observation complex variance")
    values, vectors = model["eigenvalues"], model["eigenvectors"]
    denominator = values[None, :] + noise[:, None] / 2
    weights = np.divide(values[None, :], denominator, out=np.zeros_like(denominator), where=denominator > 0)
    centered = ls[:, mask] - model["mean"]
    result = np.zeros_like(ls)
    result[:, mask] = ((centered @ vectors.conj()) * weights) @ vectors.T + model["mean"]
    return result


def _gate(ls, base, snr_db, mu, scale):
    if not np.isfinite(scale) or scale <= 0:
        raise ValueError("Gate scale must be positive and finite")
    denoise_weight = 1 / (1 + np.exp(np.clip((snr_db - mu) / scale, -60, 60)))
    return ls + denoise_weight[:, None] * (base - ls)


def fit_baselines(train, val, config=None):
    """Fit statistics on train; select every tunable hyperparameter on val.

    The returned plain dictionary holds small metadata plus NumPy arrays.
    ``oracle_lmmse`` is fitted only for the ideal Plane A reference and is
    explicitly excluded from practical-estimator claims.
    """
    _validate_fit_data(train, val)
    cfg = {**DEFAULT_CONFIG, **(config or {})}
    unknown = set(cfg) - set(DEFAULT_CONFIG)
    if unknown:
        raise ValueError(f"Unknown baseline configuration keys: {sorted(unknown)}")
    for key in DEFAULT_CONFIG:
        if key != "gate_feature" and not len(cfg[key]):
            raise ValueError(f"{key} must not be empty")
    if cfg["gate_feature"] not in ("phasepc", "l2"):
        raise ValueError("gate_feature must be phasepc or l2")
    if any(mode not in ("phasepc", "l2") for mode in cfg["practical_noise_estimators"]):
        raise ValueError("practical_noise_estimators must contain phasepc or l2")
    if any(not np.isfinite(scale) or scale <= 0 for scale in cfg["practical_noise_scales"]):
        raise ValueError("practical_noise_scales must be finite and positive")
    a, b, mask = _observations(train)
    va, vb, _ = _observations(val)
    target, vtarget = _reference(train), _reference(val)
    vls = _ls(va, vb, mask)
    state = {
        "schema_version": 1,
        "reference_plane": _plane(train),
        "training_domain": {field: train["metadata"].get(field) for field in ("reference_plane", "target_definition", "snr_definition")},
        "mask": mask,
        "config": cfg,
        "validation_objective": "mean of per-sample linear NMSE, active tones only",
        "provenance": {
            "fit_split": "train", "tune_split": "val",
            "train_samples": len(a), "val_samples": len(va),
            "identity_checks": [key for key in ("sample_id", "channel_id", "channel_fingerprint") if key in train and key in val],
        },
        "models": {"ls": {"kind": "ls", "oracle": False}},
    }

    for split, dataset in (("train", train), ("val", val)):
        for field, plural in (("sample_id", "sample_ids"), ("channel_id", "channel_ids"), ("channel_fingerprint", "channel_fingerprints")):
            state["provenance"][f"{split}_{plural}"] = sorted(set(map(str, dataset.get(field, []))))
        state["provenance"][f"{split}_file_sha256"] = dataset["metadata"].get("file_sha256")
        state["provenance"][f"{split}_content_sha256"] = _content_sha256(dataset)

    def select(name, candidates):
        results, best, best_score = [], None, float("inf")
        for description, prediction in candidates:
            score = _score(prediction, vtarget, mask)
            results.append({**{k: v for k, v in description.items() if not isinstance(v, np.ndarray)}, "val_nmse": score})
            if score < best_score:
                best, best_score = description, score
        if best is None:
            raise ValueError(f"No finite candidate for {name}")
        state["models"][name] = {
            **best, "oracle": False, "selected_val_nmse": best_score,
            "validation_search": results,
        }

    select("smooth", (({"kind": "smooth", "span": int(span)}, _smooth(vls, mask, span)) for span in cfg["smooth_spans"]))

    def dft_candidates():
        for length in cfg["dft_lengths"]:
            if int(length) != length:
                raise ValueError("DFT length must be an integer")
            for ridge in cfg["dft_ridges"]:
                operator = _dft_operator(mask, int(length), float(ridge))
                yield {"kind": "dft", "length": int(length), "ridge": float(ridge), "operator": operator}, vls[:, mask] @ operator.T

    select("dft", dft_candidates())
    x = _augmented(a, b, mask)
    y = np.concatenate((target[:, mask].real, target[:, mask].imag), axis=1)
    xmean, ymean = x.mean(axis=0), y.mean(axis=0)
    xc, yc = x - xmean, y - ymean
    covariance = xc.T @ xc / len(x)
    cross = xc.T @ yc / len(x)
    eigenvalues, eigenvectors = np.linalg.eigh(covariance)
    eigenvalues = np.maximum(eigenvalues, 0)
    scale = max(float(np.trace(covariance) / len(covariance)), np.finfo(float).tiny)
    vx = _augmented(va, vb, mask) - xmean

    def linear_candidates():
        for ridge in cfg["linear_ridges"]:
            if not np.isfinite(ridge) or ridge < 0:
                raise ValueError("Linear ridge must be nonnegative and finite")
            denominator = eigenvalues + float(ridge) * scale
            weights = np.divide(1.0, denominator, out=np.zeros_like(denominator), where=denominator > scale * 1e-12)
            coefficient = (eigenvectors * weights[None, :]) @ (eigenvectors.T @ cross)
            output = vx @ coefficient + ymean
            result = np.zeros_like(va)
            count = int(mask.sum())
            result[:, mask] = output[:, :count] + 1j * output[:, count:]
            yield {"kind": "linear_lmmse", "ridge": float(ridge), "x_mean": xmean, "y_mean": ymean, "coefficient": coefficient}, result

    select("linear_lmmse", linear_candidates())
    if _ideal_plane(train):
        channel = target[:, mask]
        mean = channel.mean(axis=0)
        centered = channel - mean
        # Column-vector covariance E[(h-mu)(h-mu)^H], not its conjugate.
        covariance_complex = centered.T @ centered.conj() / len(channel)
        values, vectors = np.linalg.eigh(covariance_complex)
        covariance_model = {"mean": mean, "eigenvalues": np.maximum(values, 0), "eigenvectors": vectors}
        state["models"]["oracle_lmmse"] = {
            "kind": "oracle_lmmse", "oracle": True,
            "label": "Oracle noise variance; training channel covariance; ideal Plane A only",
            **covariance_model,
        }
        validation_noise = estimate_noise_features(val)

        def practical_candidates():
            for estimator in cfg["practical_noise_estimators"]:
                for noise_scale in cfg["practical_noise_scales"]:
                    noise = float(noise_scale) * validation_noise[f"noise_var_{estimator}"]
                    description = {
                        "kind": "practical_lmmse", "noise_estimator": estimator,
                        "noise_scale": float(noise_scale), **covariance_model,
                        "label": "Adaptive estimated-noise LMMSE; training channel covariance; ideal Plane A only",
                        "assumptions": "common channel for both LTFs; independent equal-variance circular AWGN; same reference plane",
                        "formula": "mu + R(R + noise_scale * estimated_per_LTF_complex_noise_variance / 2 * I)^(-1)(LS-mu)",
                    }
                    yield description, _covariance_lmmse(vls, mask, covariance_model, noise)

        select("practical_lmmse", practical_candidates())
    feature = estimate_noise_features(val)[f"snr_{cfg['gate_feature']}_db"]
    for base_name in ("smooth", "dft"):
        base = predict_baseline(base_name, val, state)
        select(f"gate_{base_name}", (({
            "kind": "gate", "base": base_name, "feature": cfg["gate_feature"],
            "mu_db": float(mu), "s_db": float(scale_db),
        }, _gate(vls, base, feature, mu, scale_db)) for mu in cfg["gate_mu_db"] for scale_db in cfg["gate_s_db"]))
    return state


def predict_baseline(name, dataset, state, *, allow_domain_shift=False):
    """Predict [N,64] without reading href, true SNR, IDs, or split labels."""
    h1, h2, mask = _observations(dataset)
    if not np.array_equal(mask, state["mask"]):
        raise ValueError("Prediction mask differs from fitted mask")
    if name not in state["models"]:
        raise ValueError(f"Baseline {name!r} not available; choices: {list(state['models'])}")
    model = state["models"][name]
    if _plane(dataset) != state["reference_plane"] and (not allow_domain_shift or model.get("oracle", False)):
        raise ValueError("Prediction reference plane differs from the fitted model")
    ls = _ls(h1, h2, mask)
    if model["kind"] == "ls":
        return ls
    if model["kind"] == "smooth":
        return _smooth(ls, mask, model["span"])
    if model["kind"] == "dft":
        return ls[:, mask] @ model["operator"].T
    if model["kind"] == "linear_lmmse":
        output = (_augmented(h1, h2, mask) - model["x_mean"]) @ model["coefficient"] + model["y_mean"]
        count = int(mask.sum())
        result = np.zeros_like(ls)
        result[:, mask] = output[:, :count] + 1j * output[:, count:]
        return result
    if model["kind"] == "practical_lmmse":
        if not _ideal_plane(dataset):
            raise ValueError("Practical adaptive LMMSE is defined only for ideal Plane A")
        estimated = estimate_noise_features(dataset)[f"noise_var_{model['noise_estimator']}"]
        return _covariance_lmmse(ls, mask, model, model["noise_scale"] * estimated)
    if model["kind"] == "oracle_lmmse":
        if not _ideal_plane(dataset):
            raise ValueError("Oracle LMMSE is defined only for ideal Plane A")
        noise = np.asarray(dataset.get("noise_var", []), dtype=float)
        if noise.shape != (len(h1),) or np.any(noise < 0) or not np.all(np.isfinite(noise)):
            raise ValueError("Oracle needs finite noise_var[N], per-observation complex variance")
        return _covariance_lmmse(ls, mask, model, noise)
    if model["kind"] == "gate":
        base = predict_baseline(model["base"], dataset, state, allow_domain_shift=allow_domain_shift)
        feature = estimate_noise_features(dataset)[f"snr_{model['feature']}_db"]
        return _gate(ls, base, feature, model["mu_db"], model["s_db"])
    raise ValueError(f"Unknown baseline kind {model['kind']!r}")


def _paths(path):
    path = Path(path)
    if path.suffix.lower() in (".json", ".npz"):
        path = path.with_suffix("")
    return Path(str(path) + ".json"), Path(str(path) + ".npz")


def save_baselines(state, path):
    """Write readable JSON metadata and a companion NPZ; return both paths."""
    json_path, npz_path = _paths(path)
    if json_path.exists() or npz_path.exists():
        raise FileExistsError(f"Use a new output prefix; artifact exists: {path}")
    json_path.parent.mkdir(parents=True, exist_ok=True)
    arrays = {}

    def encode(value):
        if isinstance(value, np.ndarray):
            key = f"array_{len(arrays):04d}"
            arrays[key] = value
            return {"__npz_array__": key}
        if isinstance(value, np.generic):
            return value.item()
        if isinstance(value, dict):
            return {str(key): encode(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [encode(item) for item in value]
        return value

    metadata = encode(state)
    text = json.dumps(metadata, indent=2, ensure_ascii=False, allow_nan=False)
    with npz_path.open("xb") as stream:
        np.savez_compressed(stream, **arrays)
    with json_path.open("x", encoding="utf-8") as stream:
        stream.write(text)
    return json_path, npz_path


def load_baselines(path):
    """Load a state written by save_baselines, explicitly disabling pickle."""
    json_path, npz_path = _paths(path)
    metadata = json.loads(json_path.read_text(encoding="utf-8"))
    with np.load(npz_path, allow_pickle=False) as arrays:
        def decode(value):
            if isinstance(value, dict):
                if set(value) == {"__npz_array__"}:
                    return arrays[value["__npz_array__"]].copy()
                return {key: decode(item) for key, item in value.items()}
            if isinstance(value, list):
                return [decode(item) for item in value]
            return value
        state = decode(metadata)
    if state.get("schema_version") != 1:
        raise ValueError("Unsupported baseline state version")
    return state


def main(argv=None):
    parser = argparse.ArgumentParser(description="Fit classical baselines on train and tune on validation only")
    parser.add_argument("--train", required=True, help="Training dataset .npz")
    parser.add_argument("--val", required=True, help="Independent validation dataset .npz")
    parser.add_argument("--out", required=True, help="New artifact prefix (.json + .npz)")
    parser.add_argument("--config", help="Optional JSON file overriding the search grids")
    args = parser.parse_args(argv)
    if any(path.exists() for path in _paths(args.out)):
        parser.error("Output prefix already exists; choose a new --out")
    from .data import load_dataset
    config = json.loads(Path(args.config).read_text(encoding="utf-8")) if args.config else None
    state = fit_baselines(load_dataset(args.train), load_dataset(args.val), config)
    paths = save_baselines(state, args.out)
    print(json.dumps({"artifacts": [str(path.resolve()) for path in paths], "models": list(state["models"])}))


if __name__ == "__main__":
    main()
