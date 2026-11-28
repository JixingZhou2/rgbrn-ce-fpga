"""Independent channel IDs, explicitly defined reference planes, and safe NPZ I/O.

The synthetic profiles are research stress models, NOT implementations of TGax.
Plane A is a diagonal, CP-valid OFDM channel. Plane B is a two-LTF waveform
simulation with known timing, residual CFO, phase noise and receiver IQ leakage.
It is not a packet synchronizer or a full WLAN receiver.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np

NFFT = 64
MASK = np.zeros(NFFT, dtype=bool)
MASK[1:27] = True
MASK[38:] = True
PROFILES = ("flat", "exponential", "two_cluster", "sparse", "deepfade", "uniform")
SPLITS = ("train", "calibration", "val", "test")
# Standard legacy long-training sequence in natural FFT order.
LTS_SIGN = np.array([0, 1, -1, -1, 1, 1, -1, 1, -1, 1, -1, -1, -1, -1, -1, 1,
                     1, -1, -1, 1, -1, 1, -1, 1, 1, 1, 1, 0, 0, 0, 0, 0,
                     0, 0, 0, 0, 0, 0, 1, 1, -1, -1, 1, 1, -1, 1, -1, 1,
                     1, 1, 1, 1, 1, -1, -1, 1, 1, -1, 1, -1, 1, 1, 1, 1], dtype=np.float64)


def file_sha256(path):
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _rng(seed, *labels):
    encoded = json.dumps([int(seed), *labels], separators=(",", ":")).encode()
    words = np.frombuffer(hashlib.sha256(encoded).digest(), dtype="<u4")
    return np.random.default_rng(np.random.SeedSequence(words))


def _fingerprint(cir):
    return hashlib.sha256(np.asarray(cir, dtype="<c8").tobytes()).hexdigest()


def validate_dataset(data):
    required = ("h1", "h2", "href", "mask", "snr_db", "channel_id", "sample_id", "profile", "metadata")
    missing = [key for key in required if key not in data]
    if missing:
        raise ValueError(f"Missing dataset fields: {missing}")
    n = len(data["h1"])
    if n == 0:
        raise ValueError("Empty datasets are not accepted")
    if np.asarray(data["mask"]).shape != (64,) or not np.array_equal(data["mask"], MASK):
        raise ValueError("Expected exactly the 52 legacy LTF tones in natural FFT order")
    for key in ("h1", "h2", "href"):
        x = np.asarray(data[key])
        if x.shape != (n, 64) or not np.iscomplexobj(x) or not np.isfinite(x).all():
            raise ValueError(f"Invalid {key}: expected finite complex (N,64)")
    for key in ("snr_db", "channel_id", "sample_id", "profile"):
        if np.asarray(data[key]).shape != (n,):
            raise ValueError(f"{key} must have shape (N,)")
    if not np.isfinite(data["snr_db"]).all():
        raise ValueError("Non-finite SNR")
    if len(np.unique(data["sample_id"])) != n:
        raise ValueError("Duplicate sample IDs")
    if np.any(np.sum(np.abs(data["href"][:, MASK].astype(np.complex128)) ** 2, axis=1) <= 1e-20):
        raise ValueError("Undefined NMSE: zero or negligible reference energy")
    if "noise_var" in data and (np.asarray(data["noise_var"]).shape != (n,) or
                                not np.isfinite(data["noise_var"]).all() or np.any(data["noise_var"] < 0)):
        raise ValueError("noise_var must be finite nonnegative per-observation complex variance")
    metadata = data["metadata"]
    if not isinstance(metadata, dict) or not metadata.get("split") or not metadata.get("reference_plane"):
        raise ValueError("metadata must define split and reference_plane")
    for key, value in data.items():
        if key in ("mask", "metadata"):
            continue
        a = np.asarray(value)
        if a.ndim == 0 or len(a) != n:
            raise ValueError(f"Sample field {key} must have first dimension N")
    return data


def save_dataset(data, path):
    validate_dataset(data)
    path = Path(path)
    if path.suffix.lower() != ".npz":
        raise ValueError("Dataset path must end in .npz")
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {k: v for k, v in data.items() if k != "metadata"}
    payload["metadata_json"] = np.array(json.dumps(data["metadata"], sort_keys=True, allow_nan=False))
    with path.open("xb") as stream:
        np.savez_compressed(stream, **payload)
    return path


def load_dataset(path):
    path = Path(path)
    with np.load(path, allow_pickle=False) as archive:
        data = {k: archive[k] for k in archive.files if k != "metadata_json"}
        data["metadata"] = json.loads(str(archive["metadata_json"].item()))
    validate_dataset(data)
    data["metadata"] = dict(data["metadata"], file_sha256=file_sha256(path))
    return data


def subset(data, index):
    index = np.asarray(index)
    if index.ndim == 0:
        index = index.reshape(1)
    return {k: dict(v) if k == "metadata" else v.copy() if k == "mask" else np.asarray(v)[index]
            for k, v in data.items()}


def assert_disjoint(*datasets):
    """Check IDs AND physical-CIR fingerprints, including across noise/SNR copies."""
    for i, left in enumerate(datasets):
        for right in datasets[i + 1:]:
            for key in ("channel_id", "sample_id", "channel_fingerprint"):
                if key in left and key in right:
                    if np.intersect1d(np.unique(left[key]), np.unique(right[key])).size:
                        raise ValueError(f"Data leakage: overlapping {key}")


def normalize_observations(data):
    """Return x(N,4,64), y(N,2,64), RMS(N), matching the existing BNN input."""
    mask = np.asarray(data["mask"], bool)
    h1 = np.where(mask, data["h1"], 0).astype(np.complex64)
    h2 = np.where(mask, data["h2"], 0).astype(np.complex64)
    mean = (h1 + h2) * 0.5
    rms = np.maximum(np.sqrt(np.mean(np.abs(mean[:, mask]) ** 2, axis=1)), 1e-6).astype(np.float32)
    a, b, y = h1 / rms[:, None], h2 / rms[:, None], data["href"] / rms[:, None]
    x = np.stack([a.real, a.imag, b.real, b.imag], axis=1).astype(np.float32)
    y = np.stack([y.real, y.imag], axis=1).astype(np.float32)
    y[:, :, ~mask] = 0
    return x, y, rms


def sample_cir(profile, rng, max_delay=15, delay_scale=3.0):
    """Return a 64-tap CIR; maximum delay <= 15 is CP16-valid."""
    if profile not in PROFILES or not 1 <= max_delay <= 47 or delay_scale <= 0:
        raise ValueError("Unknown profile or invalid delay parameters")
    c = np.zeros(64, dtype=np.complex128)
    def cn(n):
        return (rng.normal(size=n) + 1j * rng.normal(size=n)) / np.sqrt(2)
    if profile == "flat":
        c[0] = cn(1)[0]
    elif profile == "exponential":
        c[:max_delay + 1] = cn(max_delay + 1) * np.exp(-np.arange(max_delay + 1) / (2 * delay_scale))
    elif profile == "two_cluster":
        delays = np.unique([0, 1, min(2, max_delay), max(0, max_delay - 2), max_delay - 1, max_delay])
        c[delays] = cn(len(delays))
    elif profile == "sparse":
        delays = rng.choice(max_delay + 1, size=min(4, max_delay + 1), replace=False)
        c[delays] = cn(len(delays))
    elif profile == "deepfade":
        delay = int(rng.integers(1, max_delay + 1))
        tone = int(rng.choice(np.flatnonzero(MASK)))
        c[0] = np.exp(1j * rng.uniform(-np.pi, np.pi))
        c[delay] = -c[0] * rng.uniform(0.9, 1.1) * np.exp(2j * np.pi * tone * delay / 64)
    else:
        c[:max_delay + 1] = cn(max_delay + 1)
    norm = np.sqrt(np.mean(np.abs(np.fft.fft(c)[MASK]) ** 2))
    return c / max(norm, 1e-15)


def _waveform_pair(cir, rng, snr, cfo_hz, pn_std_deg, irr_db, amplitude):
    symbol = np.fft.ifft(LTS_SIGN)
    tx = np.r_[symbol[-32:], symbol, symbol]
    clean = np.convolve(tx, cir)[:len(tx)] * amplitude
    n = np.arange(len(clean))
    phase = 2 * np.pi * cfo_hz * n / 20e6
    if pn_std_deg:
        phase += np.cumsum(rng.normal(0, np.deg2rad(pn_std_deg), len(clean)))
    clean *= np.exp(1j * phase)
    if irr_db is not None:
        nu = 10 ** (-irr_db / 20) * np.exp(1j * rng.uniform(-np.pi, np.pi))
        clean += nu * clean.conj()
    def demod(y):
        return np.stack([np.fft.fft(y[32:96]), np.fft.fft(y[96:160])]) * LTS_SIGN
    clean_pair = demod(clean)
    # Match Plane A's active-tone SNR. NumPy's unnormalised FFT multiplies
    # complex AWGN variance by NFFT; using total time power here would introduce
    # an artificial 52/64 advantage for the waveform benchmark.
    variance_frequency = np.mean(np.abs(clean_pair[:, MASK]) ** 2) / 10 ** (snr / 10)
    variance_time = variance_frequency / 64
    noisy = clean + np.sqrt(variance_time / 2) * (rng.normal(size=len(clean)) + 1j * rng.normal(size=len(clean)))
    return demod(noisy), clean_pair, float(variance_frequency)


def generate_dataset(*, split="test", seed=20261002, profiles=PROFILES, channels_per_profile=1000,
                     snrs=tuple(range(0, 36, 5)), reference_plane="A", max_delay=15,
                     delay_scale=3.0, cfo_hz=0.0, pn_std_deg=0.0, irr_db=None,
                     amplitude=1.0, scenario="nominal"):
    if split not in SPLITS or reference_plane not in ("A", "B"):
        raise ValueError("split must be train/calibration/val/test; plane must be A or B")
    profiles, snrs = tuple(profiles), tuple(float(x) for x in snrs)
    if channels_per_profile < 1 or not profiles or len(set(profiles)) != len(profiles) or not snrs or len(set(snrs)) != len(snrs):
        raise ValueError("Need positive channel count and unique nonempty profiles/SNRs")
    if not np.isfinite(snrs).all() or not np.isfinite([cfo_hz, pn_std_deg, amplitude, delay_scale]).all() or amplitude <= 0 or pn_std_deg < 0:
        raise ValueError("Invalid numeric generator configuration")
    if irr_db is not None and not np.isfinite(irr_db):
        raise ValueError("Use irr_db=None for no IQ imbalance")
    if reference_plane == "A" and (max_delay > 15 or cfo_hz or pn_std_deg or irr_db is not None):
        raise ValueError("Plane A requires CP16-valid max_delay<=15 and no receiver impairments")
    n = channels_per_profile * len(profiles) * len(snrs)
    data = {k: np.zeros((n, 64), np.complex64) for k in ("h1", "h2", "href", "clean_h1", "clean_h2")}
    ids, fingerprints, samples, labels, levels, variances = [], [], [], [], [], []
    index = 0
    for profile in profiles:
        for number in range(channels_per_profile):
            cir = sample_cir(profile, _rng(seed, split, profile, number, "cir"), max_delay, delay_scale)
            fingerprint = _fingerprint(cir)
            channel_id = f"{seed}:{split}:{profile}:{number}:{fingerprint[:12]}"
            ideal = np.fft.fft(cir) * MASK * amplitude
            for snr in snrs:
                rng = _rng(seed, split, profile, number, snr, "observation")
                if reference_plane == "A":
                    clean = np.stack([ideal, ideal])
                    variance = float(np.mean(np.abs(ideal[MASK]) ** 2) / 10 ** (snr / 10))
                    noise = np.sqrt(variance / 2) * (rng.normal(size=(2, 64)) + 1j * rng.normal(size=(2, 64)))
                    observed = (clean + noise) * MASK
                else:
                    observed, clean, variance = _waveform_pair(cir, rng, snr, cfo_hz, pn_std_deg, irr_db, amplitude)
                for key, value in (("h1", observed[0]), ("h2", observed[1]), ("href", clean.mean(0)),
                                   ("clean_h1", clean[0]), ("clean_h2", clean[1])):
                    data[key][index] = value
                ids.append(channel_id); fingerprints.append(fingerprint)
                samples.append(f"{channel_id}:snr={snr:g}:{scenario}")
                labels.append(profile); levels.append(snr); variances.append(variance)
                index += 1
    data.update(mask=MASK.copy(), snr_db=np.array(levels, np.float32), channel_id=np.array(ids),
                channel_fingerprint=np.array(fingerprints), sample_id=np.array(samples), profile=np.array(labels),
                noise_var=np.array(variances, np.float64), detected=np.ones(n, bool))
    data["metadata"] = dict(schema_version=1, split=split, reference_plane=reference_plane,
        target_definition="noiseless_two_observation_mean", phase_reference="pair_average", seed=int(seed),
        profiles=list(profiles), channels_per_profile=channels_per_profile, snr_grid=list(snrs),
        max_delay_samples=max_delay, delay_scale_samples=delay_scale, amplitude=amplitude,
        sample_rate_hz=20000000, nfft=64, n_active=52, frame_channel="static",
        snr_definition="mean_noiseless_active_tone_power_across_both_LTFs/per_LTF_complex_noise_variance",
        synchronization="known_timing_no_detector", cfo_hz=cfo_hz, pn_std_deg=pn_std_deg, irr_db=irr_db,
        scenario=scenario, attempted=n, accepted=n, rejected=0, profiles_are_standard_models=False,
        noise_var_definition="complex_variance_per_LTF_active_tone_before_average",
        cp16_valid=max_delay <= 15, independence_audit="generated_from_split_specific_physical_channel_seeds")
    return validate_dataset(data)


def phase_transform(data, phase_deg):
    """Controlled feature diagnostic; rebuild the target in the pair-average plane."""
    if "clean_h1" not in data or "clean_h2" not in data or not np.isfinite(phase_deg):
        raise ValueError("Phase performance diagnostics require both clean observations and a finite angle")
    result = {k: dict(v) if k == "metadata" else np.asarray(v).copy() for k, v in data.items()}
    rotation = np.exp(1j * np.deg2rad(phase_deg))
    result["h2"] *= rotation
    result["clean_h2"] *= rotation
    result["href"] = (result["clean_h1"] + result["clean_h2"]) * 0.5
    result["sample_id"] = np.array([f"{s}:phase={phase_deg:g}" for s in result["sample_id"]])
    result["metadata"].update(reference_plane="B", phase_reference="pair_average", second_ltf_phase_deg=float(phase_deg),
                              scenario=f"phase_{phase_deg:g}", phase_test="controlled_frequency_domain_rotation_not_full_CFO")
    return validate_dataset(result)


def import_legacy_mat(path, *, limit=None):
    """Import historical data for EVALUATION, without asserting new holdout status."""
    import h5py
    with h5py.File(path, "r") as f:
        count = f["snr_db"].size
        n = count if limit is None else min(int(limit), count)
        if n < 1:
            raise ValueError("Positive import limit required")
        def read(name):
            d = f[name]
            return np.array(d[:, :n]).T if d.shape[0] == 64 else np.array(d[:n, :])
        x1 = read("X1_re") + 1j * read("X1_im")
        x2 = read("X2_re") + 1j * read("X2_im")
        href = read("Href_re") + 1j * read("Href_im")
        t1 = (np.array(f["T1_re"]) + 1j * np.array(f["T1_im"])).ravel()
        t2 = (np.array(f["T2_re"]) + 1j * np.array(f["T2_im"])).ravel()
        mask = (np.abs(t1 + t2) > .1 * np.abs(t1 + t2).max())
        h1, h2 = np.zeros_like(x1), np.zeros_like(x2)
        h1[:, mask], h2[:, mask] = x1[:, mask] / t1[mask], x2[:, mask] / t2[mask]
        snr = np.array(f["snr_db"]).ravel()[:n]
        source_key = "src_index" if "src_index" in f else "meta/src_index"
        profile_key = "profile_id" if "profile_id" in f else "meta/profile_id"
        source = np.array(f[source_key]).ravel()[:n] if source_key in f else np.arange(n)
        profile = np.array(f[profile_key]).ravel()[:n].astype(str) if profile_key in f else np.full(n, "legacy_unspecified")
    origin = file_sha256(path)
    result = dict(h1=h1.astype(np.complex64), h2=h2.astype(np.complex64), href=href.astype(np.complex64),
                  mask=mask, snr_db=snr.astype(np.float32), profile=profile,
                  channel_id=np.array([f"legacy:{origin}:{i}" for i in source]),
                  sample_id=np.array([f"legacy:{origin}:row={i}" for i in range(n)]),
                  metadata=dict(schema_version=1, split="historical_test", reference_plane="legacy_effective",
                    target_definition="source_Href_see_original_generation_protocol", source_sha256=origin,
                    source_samples=count, imported_samples=n, independence_audit="unverified_legacy",
                    synchronization="conditioned_on_original_frontend_acceptance"))
    return validate_dataset(result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--seed", type=int, default=20261002)
    parser.add_argument("--split", choices=SPLITS, default="test")
    parser.add_argument("--profiles", nargs="+", choices=PROFILES, default=list(PROFILES))
    parser.add_argument("--channels-per-profile", type=int, default=1000)
    parser.add_argument("--snrs", nargs="+", type=float, default=list(range(0, 36, 5)))
    parser.add_argument("--plane", choices=["A", "B"], default="A")
    parser.add_argument("--max-delay", type=int, default=15)
    parser.add_argument("--delay-scale", type=float, default=3.)
    parser.add_argument("--cfo-hz", type=float, default=0.)
    parser.add_argument("--pn-std-deg", type=float, default=0.)
    parser.add_argument("--irr-db", type=float)
    parser.add_argument("--legacy-mat", type=Path)
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    if args.out.exists():
        parser.error("Output exists; select a new path")
    if args.legacy_mat:
        data = import_legacy_mat(args.legacy_mat, limit=args.limit)
    else:
        data = generate_dataset(split=args.split, seed=args.seed, profiles=args.profiles,
            channels_per_profile=args.channels_per_profile, snrs=args.snrs, reference_plane=args.plane,
            max_delay=args.max_delay, delay_scale=args.delay_scale, cfo_hz=args.cfo_hz,
            pn_std_deg=args.pn_std_deg, irr_db=args.irr_db)
    save_dataset(data, args.out)
    print(json.dumps(dict(path=str(args.out), samples=len(data["h1"]),
                         unique_channels=len(np.unique(data["channel_id"])), sha256=file_sha256(args.out))))


if __name__ == "__main__":
    main()
