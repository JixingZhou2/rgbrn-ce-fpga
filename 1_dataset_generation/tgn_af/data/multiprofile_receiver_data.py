"""Resumable receiver-domain data for any TGn A-F channel bank.

Every candidate has its own independent TGn realization and AWGN draw. The
official MATLAB fractional-delay FIR is retained, including its common filter
delay. This reuses the explicitly approximate receiver front end published for
the TGn-B campaign (fxed quantization, LUT rotations, approximate FFT), not an
RTL simulator. Only the DelayProfile of the audited channel bank changes, so a
cross-profile comparison isolates the delay-spread effect.

The module is a profile-parameterized sibling of the frozen
2_training/paper_experiments/tgnb_receiver_data.py and imports the untouched
published front-end helpers from the frozen repository.
"""
from __future__ import annotations

from collections import Counter
import json
from pathlib import Path
import sys
import time
import uuid

import numpy as np
from scipy.signal import fftconvolve

HERE = Path(__file__).resolve()
SCRIPTS = HERE.parents[1]          # 1_dataset_generation/tgn_af (tgn_profiles.py)
sys.path.insert(0, str(next(p for p in HERE.parents if (p / "tools" / "repo_root.py").is_file()) / "tools"))
import repo_root as rr  # noqa: E402
REPO = rr.repo_root()              # repository root (RGBRN_ROOT overrides)
for candidate in (SCRIPTS, REPO / "2_training"):
    if str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

import tgn_profiles  # noqa: E402
from paper_experiments.data import (  # noqa: E402
    MASK, LTS_SIGN, _rng, _fingerprint, file_sha256, save_dataset, load_dataset,
)
from paper_experiments.receiver_data import (  # noqa: E402
    ROOT, FRONTEND, REFERENCE_PLANE, TARGET_DEFINITION, SNR_DEFINITION, LIMITATIONS,
    quantize_iq, observe_iq, replay_decisions, _waveforms,
)

IMPLEMENTATION = "MATLAB WLAN Toolbox wlanTGnChannel"
WINDOW_RULE = ("Window bounds use the earliest/latest physical TGn path delays, rounded outward "
               "to samples, plus the common MATLAB ChannelFilterDelay. All fractional-delay "
               "FIR coefficients are retained in both noisy inputs and noiseless replay labels; "
               "this is not an assertion of exact FIR-support cyclic isolation.")


def atomic(path, value):
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def source_hashes():
    paths = [Path(__file__), SCRIPTS / "tgn_profiles.py", tgn_profiles.PROBE,
             ROOT / "paper_experiments/receiver_data.py",
             ROOT / "paper_experiments/data.py", ROOT / "paper_experiments/system_stimuli.py", FRONTEND]
    paths += [FRONTEND.parent / n for n in ("atan_lut.npy", "rot_lut_cos.npy", "rot_lut_sin.npy")]
    # Repository-relative keys: no workstation path is written into dataset metadata.
    def key(p):
        p = Path(p).resolve()
        try:
            return p.relative_to(REPO).as_posix()
        except ValueError:
            return p.name
    return {key(p): file_sha256(p) for p in paths}


def read_channel_bank(path, split, letter):
    spec = tgn_profiles.model(letter)
    path = Path(path).resolve()
    m = json.loads(path.read_text(encoding="utf-8"))
    # MATLAB jsonencode collapses single-element arrays to scalars (Model-A has
    # one path); normalise to plain lists so every profile follows one code path.
    m["path_delays_seconds"] = np.atleast_1d(np.asarray(m["path_delays_seconds"], float)).tolist()
    m["average_path_gains_db"] = np.atleast_1d(np.asarray(m["average_path_gains_db"], float)).tolist()
    if (m.get("status") != "completed" or m.get("model") != spec["model"]
            or m.get("delay_profile") != spec["delay_profile"]
            or m.get("implementation") != IMPLEMENTATION):
        raise ValueError("Expected audited completed " + spec["model"] + " bank")
    p = Path(m["data_file"])
    if p.is_absolute() or ".." in p.parts:
        raise ValueError("Unsafe bank data file")
    p = path.parent / p
    if file_sha256(p) != m["data_sha256"]:
        raise ValueError("Channel bank data binding differs")
    if not m.get("validation", {}).get("passed"):
        raise ValueError("MATLAB channel/filter validation must pass")
    for rel, sha in m.get("artifacts_sha256", {}).items():
        item = Path(rel)
        if item.is_absolute() or ".." in item.parts or file_sha256(path.parent / item) != sha:
            raise ValueError("Bank evidence binding differs: " + rel)
    with np.load(p, allow_pickle=False) as f:
        cirs = f["cir_" + split].copy()
        seeds = f["seed_" + split].copy()
    if cirs.ndim != 2 or cirs.shape[1] != 64 or not np.iscomplexobj(cirs) or not np.isfinite(cirs).all():
        raise ValueError("Bank requires finite complex padded CIRs (N,64)")
    if seeds.shape != (len(cirs),) or len(np.unique(seeds)) != len(seeds):
        raise ValueError("Bank seed identities must be unique")
    params = m["parameters"]
    if params["DelayProfile"] != spec["delay_profile"] or params["SampleRate"] != 20_000_000:
        raise ValueError("Unexpected channel specification")
    if params["NumTransmitAntennas"] != 1 or params["NumReceiveAntennas"] != 1 or params["TransmitReceiveDistance"] <= 5:
        raise ValueError("This recipe requires SISO NLOS TGn")
    return m, cirs, seeds


def physical_window_bounds(record, bank):
    first, last = record["field_indices_matlab_one_based"]["LLTF"]
    if last - first + 1 != 160:
        raise ValueError("Expected full cyclic L-LTF")
    nominal = int(record["pre_samples"]) + int(first) - 1 + 32
    delays = np.asarray(bank["path_delays_seconds"], float) * bank["parameters"]["SampleRate"]
    bulk = int(bank["channel_filter_delay_samples"])
    return nominal + bulk, nominal + bulk + int(np.ceil(delays.max())) - 32, nominal + bulk + int(np.floor(delays.min()))


def generate_tgn_dataset(waveform_manifest, channel_bank, out_dir, *, letter, split, n_samples,
                         seed, snr_grid=tuple(range(0, 41, 5)), pause_file=None,
                         resume=False, batch_size=128):
    spec = tgn_profiles.model(letter)
    profile = spec["profile"]
    if split not in ("train", "val", "test"):
        raise ValueError("Unknown split")
    snrs = [float(x) for x in snr_grid]
    if not snrs or len(set(snrs)) != len(snrs) or not np.isfinite(snrs).all():
        raise ValueError("SNR grid must be finite and unique")
    if n_samples < len(snrs) or n_samples % len(snrs) or batch_size < 1:
        raise ValueError("Equal positive accepted quotas required")
    quota = n_samples // len(snrs)
    bank_path = Path(channel_bank).resolve()
    bank, cirs, seeds = read_channel_bank(bank_path, split, letter)
    wm = json.loads(Path(waveform_manifest).read_text(encoding="utf-8-sig"))
    ids = [r["packet_id"] for r in wm["packets"] if r["packet_id"].startswith("rxtgnb_" + split + "_")]
    templates = _waveforms(waveform_manifest, split, waveform_ids=ids)
    support_end = int(np.max(np.flatnonzero(np.any(cirs != 0, axis=0))))
    for w in templates:
        nz = np.flatnonzero(w["x"])
        if nz[-1] + support_end >= len(w["x"]):
            raise ValueError("Insufficient trailing transmitter guard for full TGn FIR")
        # Consistent with system SNR: all nonzero transmitted samples and
        # the actual causal channel-filter tail, excluding the idle gap.
        w["active_stop"] = int(nz[-1]) + support_end + 1
    max_delay_samples = int(np.ceil(max(bank["path_delays_seconds"]) * bank["parameters"]["SampleRate"]))
    metadata = dict(
        schema_version=1, split=split, seed=int(seed),
        reference_plane=REFERENCE_PLANE, target_definition=TARGET_DEFINITION, snr_definition=SNR_DEFINITION,
        channel_model=spec["model"], channel_implementation=IMPLEMENTATION, profiles=[profile],
        channel_parameters=bank["parameters"], channel_bank_sha256=file_sha256(bank_path),
        channel_bank_data_sha256=bank["data_sha256"], channel_bank=str(bank_path),
        path_delays_seconds=bank["path_delays_seconds"],
        channel_filter_delay_samples=bank["channel_filter_delay_samples"],
        fractional_delay_filter="All official MATLAB coefficients retained; no rounding of physical delays to integer taps",
        channel_normalization="Official ensemble path-gain normalization; no per-realization CIR normalization",
        cpp_scale=1.0, units="receiver CE integer LSB after removing known LTS signs",
        input_quantization="Receiver INT16 ADC round-even saturation followed by quantized LUT rotations and approximate FFT",
        sampling_rate_hz=20_000_000, snr_grid=snrs, added_cfo_hz=0.0, added_phase_noise=False,
        added_iq_imbalance=False, max_delay=max_delay_samples, delay_scale=None,
        receiver_reset_samples=20, frontend_samples=640, fft_win_shift=4, min_plateau=100,
        normalization="Existing normalize_observations: RMS of the noisy dual-LTF mean on 52 active tones",
        label_adc_quantized=True, label_control_source="noisy observation; no clean redetection",
        training_window_rule=WINDOW_RULE, source_hashes=source_hashes(),
        waveform_manifest=str(Path(waveform_manifest).resolve()),
        waveform_manifest_sha256=file_sha256(waveform_manifest),
        waveforms=[{k: w[k] for k in ("source", "sha256")} | {"packet_id": w["record"]["packet_id"]} for w in templates],
        limitations=LIMITATIONS + [
            "TGn " + spec["model"] + " fractional-delay filtering changes the window-validity rule; previous 24-packet synthetic-channel comparison is not TGn-specific validation.",
            "Packet-static " + spec["model"] + " spatial/path statistics at NLOS 10 m; no within-packet Doppler is claimed.",
            "Generated specifically for the multi-profile generalization campaign; not part of the frozen TGn-B paper dataset.",
        ],
        independent_actual_capture_validation="not performed for TGn " + spec["model"] + "; approximate receiver training only",
        requested_samples=int(n_samples), accepted_quota_per_profile_snr=quota,
        generation_batch_size=int(batch_size),
        channel_namespace="receiver-tgn-generalization-v1",
        rms_delay_spread_ns=spec["rms_delay_spread_ns"], max_delay_ns=spec["max_delay_ns"],
        old_test_data_used=False, bit_exact_receiver_claim=False,
    )
    out = Path(out_dir).resolve()
    if out.exists() and not resume:
        raise FileExistsError(out)
    if resume:
        cfg = json.loads((out / "generation_config.json").read_text())
        if cfg != metadata:
            raise ValueError("Dataset resume configuration/source binding differs")
        state = json.loads((out / "progress.json").read_text())
        for chunk in state["commits"]:
            for rel, sha in chunk["files"].items():
                if file_sha256(out / rel) != sha:
                    raise ValueError("Committed dataset artifact changed")
        if state["status"] == "completed":
            m = json.loads((out / "manifest.json").read_text())
            if file_sha256(out / "dataset.npz") != m["dataset_sha256"]:
                raise ValueError("Completed dataset hash differs")
            return m
    else:
        out.mkdir(parents=True, exist_ok=False)
        (out / "chunks").mkdir()
        atomic(out / "generation_config.json", metadata)
        state = dict(status="ready", split=split, target_samples=int(n_samples), accepted=0, candidates=0,
                     bank_cursor=0, cell_index=0, cell_accepted=0, cell_candidates=0, cell_reasons={},
                     completed_cells=0, total_cells=len(snrs), cells=[], commits=[], elapsed_seconds=0.0)
        atomic(out / "progress.json", state)
    previous_elapsed = float(state["elapsed_seconds"])
    started = time.monotonic()

    def publish(**update):
        state.update(update, elapsed_seconds=previous_elapsed + time.monotonic() - started)
        atomic(out / "progress.json", state)

    def paused():
        return pause_file is not None and Path(pause_file).exists()
    publish(status="running")
    while state["cell_index"] < len(snrs):
        if paused():
            publish(status="paused")
            return dict(status="paused", accepted=state["accepted"])
        cell = state["cell_index"]
        snr = snrs[cell]
        count = min(batch_size, quota - state["cell_accepted"], len(cirs) - state["bank_cursor"])
        if count <= 0:
            publish(status="failed", error="Independent channel candidate bank exhausted")
            raise RuntimeError("Independent channel candidate bank exhausted; preserve this evidence")
        indices = np.arange(state["bank_cursor"], state["bank_cursor"] + count)
        hs = cirs[indices]
        identities = ["tgngenv1:%s:%d:%s:matlab=%d:candidate=%d" % (letter, seed, split, int(seeds[i]), int(i)) for i in indices]
        ws = [templates[int(_rng(seed, ident, "waveform").integers(len(templates)))] for ident in identities]
        x = np.stack([w["x"] for w in ws])
        clean_full = fftconvolve(x, hs, axes=1)
        # FFT convolution can produce roundoff outside exact mathematical support.
        # Retain the complete recorded slot; guard capacity is checked above.
        clean = clean_full[:, :x.shape[1]]
        powers = np.array([np.mean(np.abs(y[w["active_start"]:w["active_stop"]]) ** 2) for y, w in zip(clean, ws)])
        if np.any(powers <= 0):
            raise ValueError("Zero channel energy")
        variances = powers / 10 ** (snr / 10)
        noisy = clean.copy()
        for i, ident in enumerate(identities):
            rng = _rng(seed, ident, snr, "noise")
            noisy[i] += np.sqrt(variances[i] / 2) * (rng.normal(size=len(clean[i])) + 1j * rng.normal(size=len(clean[i])))
        xr, xi, clips = quantize_iq(noisy)
        cr, ci, clean_clips = quantize_iq(clean)
        observed = observe_iq(xr, xi)
        bounds = np.array([physical_window_bounds(w["record"], bank) for w in ws])
        outside = (observed["win0"] < bounds[:, 1]) | (observed["win0"] > bounds[:, 2])
        tau = observed["win0"] - (bounds[:, 0] - int(bank["channel_filter_delay_samples"]))
        taps = np.arange(64)[None, :]
        crossing = np.clip(-32 - tau[:, None] + taps, 0, 128) + np.clip(tau[:, None] - taps, 0, 128)
        leakage = np.sum(np.abs(hs) ** 2 * crossing, axis=1) / (128 * np.sum(np.abs(hs) ** 2, axis=1))
        observed["reasons"][observed["valid"] & outside] = "timing_outside_tgn_physical_support"
        observed["valid"] &= ~outside
        keep = np.flatnonzero(observed["valid"])
        href = np.zeros((count, 64), np.complex64)
        if len(keep):
            h1, h2 = replay_decisions(cr[keep], ci[keep], observed["win0"][keep], observed["ltf"][keep])
            href[keep] = (h1 + h2) * 0.5 * LTS_SIGN
            zero = np.sum(np.abs(href[keep, :][:, MASK].astype(np.complex128)) ** 2, axis=1) <= 1e-20
            observed["valid"][keep[zero]] = False
            observed["reasons"][keep[zero]] = "zero_reference_energy"
            keep = np.flatnonzero(observed["valid"])
        fps = np.array([_fingerprint(h) for h in hs])
        candidate_rows = [dict(candidate_id=identities[i], channel_seed=int(seeds[indices[i]]),
                               bank_index=int(indices[i]), accepted=bool(observed["valid"][i]),
                               reason=str(observed["reasons"][i]), channel_fingerprint=str(fps[i]),
                               waveform_id=ws[i]["record"]["packet_id"], snr_db=snr, profile=profile,
                               input_clipped_components=int(clips[i]),
                               clean_clipped_components=int(clean_clips[i]),
                               boundary_tap_power_leakage_proxy=float(leakage[i]),
                               nominal_lltf_start=int(bounds[i, 0]), window_low=int(bounds[i, 1]),
                               window_high=int(bounds[i, 2]),
                               **{k: int(observed[k][i]) for k in ("det", "addr1", "win0", "ltf", "phase_out")})
                          for i in range(count)]
        values = dict(h1=observed["h1"], h2=observed["h2"], href=href,
                      snr_db=np.full(count, snr, np.float32),
                      profile=np.full(count, profile),
                      channel_id=np.array(identities),
                      sample_id=np.array([i + ":obs" for i in identities]),
                      channel_fingerprint=fps,
                      waveform_id=np.array([w["record"]["packet_id"] for w in ws]),
                      cir=hs.astype(np.complex64), channel_seed=seeds[indices], bank_index=indices,
                      injected_noise_variance=variances, received_packet_power=powers,
                      input_clipped_components=clips,
                      boundary_tap_power_leakage_proxy=leakage,
                      clean_clipped_components=clean_clips, nominal_lltf_start=bounds[:, 0],
                      window_low=bounds[:, 1], window_high=bounds[:, 2],
                      lltf_offset=observed["win0"] - bounds[:, 0],
                      **{k: observed[k] for k in ("det", "addr1", "win0", "ltf", "phase_out")})
        token = "chunks/batch_%06d_%s" % (len(state["commits"]), uuid.uuid4().hex[:8])
        npz = out / (token + ".npz")
        evidence = out / (token + ".json")
        with npz.open("xb") as f:
            np.savez_compressed(f, **{k: v[keep] for k, v in values.items()})
        evidence.write_text(json.dumps(candidate_rows, separators=(",", ":")), encoding="utf-8")
        state["commits"].append(dict(files={str(p.relative_to(out)): file_sha256(p) for p in (npz, evidence)},
                                     arrays=str(npz.relative_to(out)), accepted=len(keep),
                                     candidates=count, snr_db=snr))
        state["accepted"] += len(keep)
        state["candidates"] += count
        state["bank_cursor"] += count
        state["cell_accepted"] += len(keep)
        state["cell_candidates"] += count
        rc = Counter(state["cell_reasons"])
        rc.update(str(v) for v in observed["reasons"])
        state["cell_reasons"] = dict(rc)
        if state["cell_accepted"] == quota:
            state["cells"].append(dict(profile=profile, snr_db=snr, accepted=quota,
                                       attempted=state["cell_candidates"],
                                       rejected=state["cell_candidates"] - quota,
                                       reasons=state["cell_reasons"]))
            state.update(cell_index=cell + 1, completed_cells=cell + 1, cell_accepted=0,
                         cell_candidates=0, cell_reasons={})
            print("%s %s: %s SNR=%g; total accepted=%d/%d" % (spec["model"], split, profile, snr,
                                                              state["accepted"], n_samples), flush=True)
        publish(profile=profile, snr_db=snr)
    if paused():
        publish(status="paused")
        return dict(status="paused", accepted=state["accepted"])
    arrays = {}
    for commit in state["commits"]:
        with np.load(out / commit["arrays"], allow_pickle=False) as a:
            for key in a.files:
                arrays.setdefault(key, []).append(a[key])
    metadata.update(generation_cells=state["cells"], candidate_count=state["candidates"])
    data = {k: np.concatenate(v) for k, v in arrays.items()}
    data.update(mask=MASK.copy(), metadata=metadata)
    final = out / "dataset.npz"
    if final.exists():
        saved = load_dataset(final)
        oldmeta = dict(saved["metadata"])
        oldmeta.pop("file_sha256", None)
        if oldmeta != metadata or any(not np.array_equal(saved[k], v) for k, v in data.items() if k != "metadata"):
            raise ValueError("Uncommitted final dataset differs; preserve for investigation")
    else:
        save_dataset(data, final)
    m = dict(status="completed", dataset=str(final), dataset_sha256=file_sha256(final),
             samples=len(data["h1"]), metadata=metadata, source_hashes=metadata["source_hashes"],
             cells=state["cells"], elapsed_seconds=previous_elapsed + time.monotonic() - started,
             committed_evidence_files={rel: sha for c in state["commits"] for rel, sha in c["files"].items()})
    atomic(out / "manifest.json", m)
    publish(status="completed", dataset=str(final), dataset_sha256=m["dataset_sha256"])
    return m
