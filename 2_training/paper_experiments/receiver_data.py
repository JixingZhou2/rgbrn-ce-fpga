"""Fresh receiver-domain L-LTF data with explicitly approximate frontend replay.

This is not Plane B and is not an RTL simulator. The existing sample-level
frontend chooses the noisy STF/LTF timing and integer CFO correction. Those
same decisions are replayed on the noiseless, quantized waveform for the label.
The NumPy FFT is approximate; the full receiver control state machine and
vendor pipeline are not reproduced. No old dataset or capture is read.
"""
from __future__ import annotations

import argparse
from collections import Counter
from functools import lru_cache
import importlib.util
import json
from pathlib import Path
import time

import numpy as np

from .data import (LTS_SIGN, MASK, PROFILES, _fingerprint, _rng,
                   file_sha256, sample_cir, save_dataset)
from .system_stimuli import read_iq

ROOT = Path(__file__).resolve().parents[1]
# The quantized receiver frontend and its LUTs ship with the dataset-generation
# part (1_dataset_generation/) in this split repository layout, while in the
# pre-split release they sat next to this module under data_generation/frontend/.
# Prefer the co-located copy if one is ever added, then the sibling part.
_FRONTEND_CANDIDATES = (
    ROOT / "data_generation/frontend/rtlfe_batch.py",
    ROOT.parent / "1_dataset_generation/data_generation/frontend/rtlfe_batch.py",
)
FRONTEND = next((candidate for candidate in _FRONTEND_CANDIDATES if candidate.is_file()),
                _FRONTEND_CANDIDATES[-1])
REFERENCE_PLANE = "receiver_lltf_replay_approx_v1"
TARGET_DEFINITION = (
    "Mean of two noiseless INT16 L-LTF observations, replaying the noisy "
    "sample-level frontend's window and integer CFO decisions through the same "
    "quantized LUT rotations and approximate FFT; known LTS signs removed; "
    "receiver CE integer LSB units. Not the later DATA or HT-LTF channel."
)
SNR_DEFINITION = (
    "Received active-packet time-domain signal power divided by injected "
    "complex AWGN variance; not active-tone CE SNR or Eb/N0."
)
TRAINING_WINDOW_RULE = (
    "The two 64-sample FFT windows must be entirely inside the channel-shifted "
    "160-sample cyclic L-LTF: win0 - nominal in [max_nonzero_tap - 32, "
    "min_nonzero_tap], inclusive; nominal = MATLAB LLTF start (zero-based, "
    "including pre_samples) + 32. CIR support uses exact nonzero taps. "
    "This conditional training rule does not change the actual receiver."
)
LIMITATIONS = [
    "NumPy FFT plus truncation approximates the vendor FFT; historical probes "
    "had nonzero differences up to 2 output LSB, not a universal error bound.",
    "Sample-level first-detection model, not the complete clocked dot11 state "
    "machine, restart logic, pipeline or buffer-initialization model.",
    "Invalid initial ring-buffer windows (addr1 < 10) are rejected and counted; "
    "this is a training data validity rule, not an applied receiver guard.",
    "Wide integer arithmetic does not establish every RTL intermediate-width "
    "overflow behavior. Independent fresh capture validation is required.",
    "Only the 52-tone L-LTF CE input is modeled; no HT outer-tone updates, "
    "payload decoding, BER or PER claim follows from this dataset.",
    "Training examples are conditional on a valid modeled first detection; "
    "all rejected candidates remain in the generation audit denominator.",
]


@lru_cache(maxsize=1)
def frontend_module():
    spec = importlib.util.spec_from_file_location("receiver_data_legacy_frontend", FRONTEND)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if not np.array_equal(module.LTS_K, LTS_SIGN):
        raise ValueError("Frontend LTS sequence differs from the training interface")
    return module


def quantize_iq(waveform):
    """Round-even and saturate ADC input, matching system_stimuli.py."""
    a = np.asarray(waveform)
    if a.ndim != 2 or not np.isfinite(a).all():
        raise ValueError("Expected finite complex packet array (B,L)")
    pair = np.stack([a.real, a.imag], axis=-1)
    rounded = np.rint(pair)
    counts = ((rounded < -32768) | (rounded > 32767)).sum(axis=(1, 2))
    result = np.clip(rounded, -32768, 32767).astype(np.int64)
    return result[..., 0], result[..., 1], counts


def replay_decisions(xr, xi, win0, ltf):
    """Replay supplied controls, with no redetection and no clipped indexing.

    Returns raw y1/y2 in CE INT16 units, before removing the known LTS sign.
    """
    fe = frontend_module()
    xr, xi = np.asarray(xr, np.int64), np.asarray(xi, np.int64)
    win0, ltf = np.asarray(win0, np.int64), np.asarray(ltf, np.int64)
    if xr.ndim != 2 or xi.shape != xr.shape or win0.shape != (len(xr),) or ltf.shape != win0.shape:
        raise ValueError("Malformed replay inputs or controls")
    if np.any(win0 < 0) or np.any(win0 + 128 > xr.shape[1]):
        raise ValueError("Replay window outside recorded waveform")
    indices = win0[:, None] + np.arange(128)[None, :]
    rr, ri = np.take_along_axis(xr, indices, 1), np.take_along_axis(xi, indices, 1)
    phase = fe.wrap_pi_seq(ltf, 128 + fe.PHASE_M0)[:, fe.PHASE_M0:fe.PHASE_M0 + 128]
    rr, ri = fe.rotate_batch(rr, ri, phase)
    fr, fi = fe.fft_in_bitshift(rr), fe.fft_in_bitshift(ri)
    result = []
    for start in (0, 64):
        r, i = fe.fft_rtl_batch(fr[:, start:start + 64], fi[:, start:start + 64])
        r, i = fe.rot_after_fft_ce_batch(r, i)
        result.append((r + 1j * i).astype(np.complex64))
    return result[0], result[1]


def observe_iq(xr, xi, *, receiver_reset_samples=20, frontend_samples=640):
    """Observe independent slots; return modeled decisions, values and validity.

    Invalid values are NaN, never made into apparently valid all-zero vectors.
    This callable can compare new captured stimuli against CE y1/y2 dumps.
    """
    xr, xi = np.asarray(xr), np.asarray(xi)
    if xr.ndim == 1:
        xr, xi = xr[None, :], xi[None, :]
    if xr.ndim != 2 or xi.shape != xr.shape or not np.isfinite(xr).all() or not np.isfinite(xi).all():
        raise ValueError("Expected finite I/Q arrays with shape (B,L)")
    if np.any(xr != np.rint(xr)) or np.any(xi != np.rint(xi)) or np.any(xr < -32768) or np.any(xr > 32767) or np.any(xi < -32768) or np.any(xi > 32767):
        raise ValueError("Receiver input must be signed INT16 samples")
    if frontend_samples < 480 or receiver_reset_samples < 0 or receiver_reset_samples + 128 >= frontend_samples:
        raise ValueError("Invalid observation/reset window")
    length = min(xr.shape[1], int(frontend_samples))
    if length < 480:
        raise ValueError("Insufficient packet prefix")
    fe = frontend_module()
    xr, xi = xr[:, :length].astype(np.int64), xi[:, :length].astype(np.int64)
    r = fe.front_end_batch(xr, xi, j_start=int(receiver_reset_samples))
    # The underlying model clips waveform indices and does not model unfilled
    # circular RAM. Reject both cases explicitly before using its observations.
    valid = r["ok"] & (r["addr1"] >= 32 - fe.NUM_ADD_SP_TO_SKIP) & (r["win0"] >= 0) & (r["win0"] + 128 <= length)
    reasons = np.full(len(xr), "accepted", dtype="U64")
    reasons[~r["ok"]] = "no_short_detection"
    reasons[r["ok"] & (r["addr1"] < 32 - fe.NUM_ADD_SP_TO_SKIP)] = "unwritten_initial_window"
    reasons[r["ok"] & (r["addr1"] >= 32 - fe.NUM_ADD_SP_TO_SKIP) & ((r["win0"] < 0) | (r["win0"] + 128 > length))] = "window_out_of_record"
    y1 = (r["y1"][0] + 1j * r["y1"][1]).astype(np.complex64)
    y2 = (r["y2"][0] + 1j * r["y2"][1]).astype(np.complex64)
    y1[~valid], y2[~valid] = complex(np.nan, np.nan), complex(np.nan, np.nan)
    result = {key: np.asarray(r[key]) for key in ("det", "nr", "addr1", "win0", "ib", "ltf", "phase_out")}
    result.update(y1=y1, y2=y2, h1=y1 * LTS_SIGN, h2=y2 * LTS_SIGN,
                  valid=valid, reasons=reasons)
    return result


def observe_stimulus(stimulus_path, *, stride_samples=None, receiver_reset_samples=20, frontend_samples=640):
    """Read an openOFDM stimulus; use a separate model reset in every slot."""
    _, values = read_iq(stimulus_path)
    stride = len(values) if stride_samples is None else int(stride_samples)
    if stride < 480 or len(values) % stride:
        raise ValueError("Stimulus must contain a whole number of complete slots")
    values = values.reshape(-1, stride)
    return observe_iq(values.real, values.imag, receiver_reset_samples=receiver_reset_samples,
                      frontend_samples=frontend_samples)


def _waveforms(manifest_path, split, waveform_ids=None):
    path = Path(manifest_path).resolve()
    manifest = json.loads(path.read_text(encoding="utf-8-sig"))
    if manifest.get("status") != "completed":
        raise ValueError("Waveform generation must have completed")
    ids = set(waveform_ids) if waveform_ids is not None else None
    selected = [r for r in manifest["packets"] if r["packet_id"] in ids] if ids is not None else [
        r for r in manifest["packets"] if r["packet_id"].startswith(f"rxv2_{split}_")]
    if not selected or (ids is not None and {r["packet_id"] for r in selected} != ids):
        raise ValueError("No matching split-specific waveform records")
    result = []
    for record in selected:
        source = Path(record["iq_file"])
        source = source if source.is_absolute() else path.parent / source
        _, x = read_iq(source)
        if np.any(x.real < -32768) or np.any(x.real > 32767) or np.any(x.imag < -32768) or np.any(x.imag > 32767):
            raise ValueError("Transmitter samples exceed INT16")
        nonzero = np.flatnonzero(x)
        if not len(nonzero) or nonzero[0] < 60 or nonzero[-1] + 15 >= len(x):
            raise ValueError("Waveform requires a safe prefix and full 15-sample channel tail")
        digest = file_sha256(source)
        expected = manifest.get("artifacts", {}).get(source.name)
        if expected is not None and digest != expected:
            raise ValueError("Transmitter source hash differs from manifest")
        # Validate the reference interval before creating any dataset output.
        lltf_window_bounds(record, np.r_[1.0 + 0j, np.zeros(63)][None, :])
        result.append(dict(record=record, x=x, source=str(source.resolve()), sha256=digest,
                           active_start=int(nonzero[0]), active_stop=int(nonzero[-1]) + 16))
    if len({len(w["x"]) for w in result}) != 1:
        raise ValueError("Selected transmitter templates need equal packet lengths")
    return result


def lltf_window_bounds(record, cirs):
    """Exact support bounds for both FFT windows to avoid STF/L-SIG mixing.

    The transmitted samples needed for [win, win+127] span
    [win-max_delay, win+127-min_delay]. Containment in the 160-sample
    L-LTF including its 32-sample cyclic prefix yields these inclusive bounds.
    """
    first, last = record["field_indices_matlab_one_based"]["LLTF"]
    if int(first) != first or int(last) != last or first < 1 or last - first + 1 != 160:
        raise ValueError("Expected MATLAB one-based inclusive 160-sample LLTF field")
    nominal = int(record["pre_samples"]) + int(first) - 1 + 32
    cirs = np.asarray(cirs)
    if cirs.ndim != 2 or cirs.shape[1] != 64 or not np.isfinite(cirs).all():
        raise ValueError("Expected finite CIRs (B,64)")
    support = cirs != 0
    if np.any(~support.any(axis=1)):
        raise ValueError("A zero channel has no valid L-LTF reference interval")
    minimum = np.argmax(support, axis=1)
    maximum = 63 - np.argmax(support[:, ::-1], axis=1)
    return nominal, nominal + maximum - 32, nominal + minimum


def _write_json(path, value):
    with Path(path).open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, allow_nan=False)
        stream.write("\n")


def _progress(out, value):
    """Replace only this new generation's own progress record atomically."""
    temporary = out / "progress.json.tmp"
    with temporary.open("w", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, allow_nan=False)
        stream.write("\n")
    temporary.replace(out / "progress.json")


def generate_receiver_dataset(waveform_manifest, out_dir, *, split, n_samples,
                              seed=20261007, batch_size=256,
                              snr_grid=tuple(range(0, 41, 5)), profiles=PROFILES,
                              waveform_ids=None, receiver_reset_samples=20,
                              frontend_samples=640, max_candidate_factor=30):
    """Write a NEW split directory: dataset.npz, candidates.jsonl and manifest.

    Exact accepted quotas per profile/SNR; failures are logged and replenished
    by independent candidates. Consequently the retained CIR distribution is
    conditional on detector validity, rather than the unconditional prior.
    """
    if split not in ("train", "calibration", "val", "test"):
        raise ValueError("Unknown split")
    snrs = tuple(float(v) for v in snr_grid)
    profiles = tuple(profiles)
    if not profiles or len(set(profiles)) != len(profiles) or any(p not in PROFILES for p in profiles):
        raise ValueError("Invalid profiles")
    if not snrs or len(set(snrs)) != len(snrs) or not np.isfinite(snrs).all():
        raise ValueError("Invalid SNR grid")
    cells = len(snrs) * len(profiles)
    if int(n_samples) != n_samples or n_samples < cells or n_samples % cells or batch_size < 1 or max_candidate_factor < 1:
        raise ValueError("Samples must be a positive multiple of profile/SNR cells")
    templates = _waveforms(waveform_manifest, split, waveform_ids)
    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=False)
    started = time.time()
    quota = int(n_samples) // cells
    arrays, cell_rows = {}, []
    provenance_files = [Path(__file__), FRONTEND, ROOT / "paper_experiments/data.py",
                        ROOT / "paper_experiments/system_stimuli.py"]
    provenance_files += [FRONTEND.parent / name for name in ("atan_lut.npy", "rot_lut_cos.npy", "rot_lut_sin.npy")]
    metadata = dict(schema_version=1, split=split, seed=int(seed), reference_plane=REFERENCE_PLANE,
                    target_definition=TARGET_DEFINITION, snr_definition=SNR_DEFINITION,
                    cpp_scale=1.0, units="receiver CE integer LSB after removing known LTS signs",
                    input_quantization="Receiver INT16 ADC round-even saturation followed by quantized LUT rotations and approximate FFT",
                    sampling_rate_hz=20_000_000, profiles=list(profiles), snr_grid=list(snrs),
                    added_cfo_hz=0.0, added_phase_noise=False, added_iq_imbalance=False,
                    max_delay=15, delay_scale=3.0, receiver_reset_samples=int(receiver_reset_samples),
                    frontend_samples=int(frontend_samples), fft_win_shift=4, min_plateau=100,
                    normalization="Existing normalize_observations: RMS of the noisy dual-LTF mean on 52 active tones",
                    label_adc_quantized=True, label_control_source="noisy observation; no clean redetection",
                    training_window_rule=TRAINING_WINDOW_RULE,
                    source_hashes={str(p.resolve()): file_sha256(p) for p in provenance_files},
                    waveform_manifest=str(Path(waveform_manifest).resolve()), waveform_manifest_sha256=file_sha256(waveform_manifest),
                    waveforms=[{k: w[k] for k in ("source", "sha256")} | {"packet_id": w["record"]["packet_id"]} for w in templates],
                    limitations=LIMITATIONS, independent_actual_capture_validation="required; not asserted by generation",
                    channel_namespace="receiver-aligned-v2-independent", accepted_quota_per_profile_snr=quota,
                    requested_samples=int(n_samples), generation_batch_size=int(batch_size),
                    max_candidate_factor=int(max_candidate_factor),
                    old_test_data_used=False, bit_exact_receiver_claim=False)
    _write_json(out / "generation_config.json", metadata)
    _progress(out, dict(status="running", split=split, target_samples=int(n_samples),
                        completed_cells=0, total_cells=cells, accepted=0, candidates=0))
    with (out / "candidates.jsonl").open("x", encoding="utf-8") as log:
        for profile in profiles:
            for snr in snrs:
                accepted, attempted, reason_counts = 0, 0, Counter()
                while accepted < quota:
                    if attempted >= quota * max_candidate_factor:
                        raise RuntimeError(f"Candidate budget exhausted for {profile}/{snr}; evidence retained")
                    count = min(int(batch_size), quota - accepted, quota * max_candidate_factor - attempted)
                    identities, cirs, clean_rows, noisy_rows, variances, powers, waveform_labels, fingerprints = [], [], [], [], [], [], [], []
                    nominal_starts, window_lows, window_highs = [], [], []
                    for offset in range(count):
                        candidate = attempted + offset
                        key = ("receiver-aligned-v2-independent", split, profile, snr, candidate)
                        identity = f"rxv2:{seed}:{split}:{profile}:{snr:g}:{candidate}"
                        cir = sample_cir(profile, _rng(seed, *key, "cir"))
                        record_index = int(_rng(seed, *key, "waveform").integers(len(templates)))
                        waveform = templates[record_index]
                        nominal, low, high = lltf_window_bounds(waveform["record"], cir[None, :])
                        nominal_starts.append(nominal); window_lows.append(int(low[0])); window_highs.append(int(high[0]))
                        filtered = np.convolve(waveform["x"], cir)
                        if np.any(filtered[len(waveform["x"]):] != 0):
                            raise ValueError("Insufficient tail guard")
                        clean = filtered[:len(waveform["x"])]
                        power = float(np.mean(np.abs(clean[waveform["active_start"]:waveform["active_stop"]]) ** 2))
                        variance = power / 10 ** (snr / 10)
                        rng = _rng(seed, *key, "noise")
                        noise = np.sqrt(variance / 2) * (rng.normal(size=len(clean)) + 1j * rng.normal(size=len(clean)))
                        identities.append(identity); cirs.append(cir); clean_rows.append(clean); noisy_rows.append(clean + noise)
                        variances.append(variance); powers.append(power); waveform_labels.append(waveform["record"]["packet_id"])
                        fingerprints.append(_fingerprint(cir))
                    clean, noisy = np.asarray(clean_rows), np.asarray(noisy_rows)
                    xr, xi, clips = quantize_iq(noisy)
                    cr, ci, clean_clips = quantize_iq(clean)
                    observed = observe_iq(xr, xi, receiver_reset_samples=receiver_reset_samples, frontend_samples=frontend_samples)
                    out_of_lltf = (observed["win0"] < np.asarray(window_lows)) | (observed["win0"] > np.asarray(window_highs))
                    observed["reasons"][observed["valid"] & out_of_lltf] = "timing_outside_lltf_cyclic_support"
                    observed["valid"] &= ~out_of_lltf
                    keep = np.flatnonzero(observed["valid"])
                    href = np.zeros((count, 64), np.complex64)
                    if len(keep):
                        y1, y2 = replay_decisions(cr[keep], ci[keep], observed["win0"][keep], observed["ltf"][keep])
                        href[keep] = (y1 + y2) * 0.5 * LTS_SIGN
                        zero = np.sum(np.abs(href[keep, :][:, MASK].astype(np.complex128)) ** 2, axis=1) <= 1e-20
                        observed["valid"][keep[zero]] = False
                        observed["reasons"][keep[zero]] = "zero_reference_energy"
                        keep = np.flatnonzero(observed["valid"])
                    for index, identity in enumerate(identities):
                        reason = str(observed["reasons"][index]); reason_counts[reason] += 1
                        row = dict(candidate_id=identity, accepted=bool(observed["valid"][index]), reason=reason,
                                   channel_fingerprint=fingerprints[index], waveform_id=waveform_labels[index],
                                   snr_db=snr, profile=profile, clipped_components=int(clips[index]),
                                   clean_clipped_components=int(clean_clips[index]))
                        row.update(nominal_lltf_start=nominal_starts[index], window_low=window_lows[index], window_high=window_highs[index],
                                   lltf_offset=int(observed["win0"][index]) - nominal_starts[index])
                        row.update({k: int(observed[k][index]) for k in ("det", "addr1", "win0", "ltf", "phase_out")})
                        log.write(json.dumps(row, separators=(",", ":")) + "\n")
                    if len(keep):
                        values = dict(h1=observed["h1"].astype(np.complex64), h2=observed["h2"].astype(np.complex64), href=href,
                                      snr_db=np.full(count, snr, np.float32), profile=np.asarray([profile] * count),
                                      channel_id=np.asarray(identities), sample_id=np.asarray([i + ":obs" for i in identities]),
                                      channel_fingerprint=np.asarray(fingerprints), waveform_id=np.asarray(waveform_labels),
                                      cir=np.asarray(cirs, np.complex64), injected_noise_variance=np.asarray(variances),
                                      received_packet_power=np.asarray(powers), input_clipped_components=clips,
                                      clean_clipped_components=clean_clips,
                                      nominal_lltf_start=np.asarray(nominal_starts), window_low=np.asarray(window_lows),
                                      window_high=np.asarray(window_highs), lltf_offset=observed["win0"] - np.asarray(nominal_starts),
                                      **{k: observed[k] for k in ("det", "addr1", "win0", "ltf", "phase_out")})
                        for key, value in values.items():
                            arrays.setdefault(key, []).append(value[keep])
                    attempted += count; accepted += len(keep)
                    log.flush()
                    _progress(out, dict(status="running", split=split, target_samples=int(n_samples),
                                        completed_cells=len(cell_rows), total_cells=cells, profile=profile,
                                        snr_db=snr, cell_accepted=accepted, cell_candidates=attempted,
                                        accepted=sum(c["accepted"] for c in cell_rows) + accepted,
                                        candidates=sum(c["attempted"] for c in cell_rows) + attempted,
                                        elapsed_seconds=time.time() - started))
                cell_rows.append(dict(profile=profile, snr_db=snr, attempted=attempted, accepted=accepted,
                                      rejected=attempted - accepted, reasons=dict(reason_counts)))
                print(f"{split}: {profile} SNR={snr:g} accepted={accepted}/{attempted}", flush=True)
    metadata.update(generation_cells=cell_rows, candidate_count=sum(c["attempted"] for c in cell_rows))
    dataset = {key: np.concatenate(value) for key, value in arrays.items()}
    dataset.update(mask=MASK.copy(), metadata=metadata)
    data_path = save_dataset(dataset, out / "dataset.npz")
    report = dict(status="completed", dataset=str(data_path), dataset_sha256=file_sha256(data_path),
                  candidate_log_sha256=file_sha256(out / "candidates.jsonl"), samples=len(dataset["h1"]),
                  elapsed_seconds=time.time() - started, cells=cell_rows, metadata=metadata,
                  source_hashes=metadata["source_hashes"])
    _write_json(out / "manifest.json", report)
    _progress(out, dict(status="completed", split=split, target_samples=int(n_samples),
                        completed_cells=cells, total_cells=cells, accepted=len(dataset["h1"]),
                        candidates=metadata["candidate_count"], elapsed_seconds=report["elapsed_seconds"],
                        dataset=str(data_path), dataset_sha256=report["dataset_sha256"]))
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--waveform-manifest", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--split", required=True, choices=("train", "calibration", "val", "test"))
    parser.add_argument("--samples", type=int, required=True)
    parser.add_argument("--seed", type=int, default=20261007)
    parser.add_argument("--batch-size", type=int, default=256)
    parser.add_argument("--snrs", nargs="+", type=float, default=list(range(0, 41, 5)))
    args = parser.parse_args(argv)
    result = generate_receiver_dataset(args.waveform_manifest, args.out, split=args.split,
                                      n_samples=args.samples, seed=args.seed, batch_size=args.batch_size,
                                      snr_grid=args.snrs)
    print(json.dumps({k: result[k] for k in ("status", "dataset", "samples", "elapsed_seconds")}))


if __name__ == "__main__":
    main()
