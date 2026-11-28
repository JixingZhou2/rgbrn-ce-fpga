"""TGn A-F full-packet receiver stimuli drawn from the TEST split of the A-F channel banks.

Adapted from paper_experiments/tgnb_system_stimuli.py (frozen TGn-B system campaign): same
waveform templates, same FIR convolution, same SNR definition (active-packet received power over
injected complex AWGN variance before INT16 quantization), same ADC rounding/saturation, same
slot/stride accounting.  Only the channel source differs: the A-F campaign bank
(work/tgn_af/banks/TGn-X/bank.npz, split `cir_test`; release asset tgn_af_banks).

No receiver decision is used anywhere here; every packet identity stays in the PER denominator.

Inputs (all below the git-ignored work/ directory of the repository root):
  A-F banks            $RGBRN_TGN_AF_BANKS, else work/tgn_af/banks            (asset tgn_af_banks)
  waveform libraries   $RGBRN_SYSTEM_IQ_ROOT, else work                       (MATLAB outputs of 1_dataset_generation/system_iq:
                       work/system_tgnb_mcs3_200_assets/waveforms/manifest.json (MCS3) and
                       work/system_tgnb300_assets/waveforms/manifest.json (MCS7))
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sys
import zlib

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(next(p for p in HERE.parents if (p / "tools" / "repo_root.py").is_file()) / "tools"))
import repo_root as rr  # noqa: E402

REPO = rr.repo_root(HERE)
# the campaign root of the TGn-B system-PER back end holds the same data.py / system_stimuli.py bytes as 3_simulation/paper_experiments
# and, in addition, system_error_metrics.py, which af_per.py imports from the same package
sys.path.insert(0, str(REPO / "3_simulation" / "system_per_cpp"))
from paper_experiments.data import _rng, _fingerprint, file_sha256  # noqa: E402
from paper_experiments.system_stimuli import read_iq  # noqa: E402

BANKS = Path(os.environ.get("RGBRN_TGN_AF_BANKS") or (REPO / "work" / "tgn_af" / "banks"))
SYSTEM_IQ = Path(os.environ.get("RGBRN_SYSTEM_IQ_ROOT") or (REPO / "work"))
B_ONLY_RUN_CONFIG = REPO / "6_experiments" / "tgn_af" / "runs" / "b_only_control" / "run_config.json"
PROFILES = ["A", "B", "C", "D", "E", "F"]
PROFILE_INDEX = {p: i for i, p in enumerate(PROFILES)}
BASE_SEED = 20261125
NAMESPACE = "tgn-af-per-v1"
SNR_DEFINITION = ("Received active-packet time-domain signal power before ADC quantization "
                  "divided by injected complex AWGN variance; not Eb/N0 or active-tone CE SNR")
WAVEFORM_MANIFESTS = {
    3: SYSTEM_IQ / "system_tgnb_mcs3_200_assets" / "waveforms" / "manifest.json",
    7: SYSTEM_IQ / "system_tgnb300_assets" / "waveforms" / "manifest.json",
}
BITS = {3: 4, 7: 6}
PILOT_OFFSET = 1000       # permutation positions >= 1000 are reserved for pilot packets
MAIN_LIMIT = 1000


def write_json(path, value):
    with Path(path).open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(value, stream, indent=2, allow_nan=False)
        stream.write("\n")


def fir_sha256(cir):
    return hashlib.sha256(np.asarray(cir, dtype="<c16").tobytes()).hexdigest()


def load_test_bank(profile):
    """Validated TEST split of one A-F bank (never the train/val splits)."""
    directory = BANKS / f"TGn-{profile}"
    manifest_path = directory / "manifest.json"
    m = json.loads(manifest_path.read_text(encoding="utf-8"))
    if m.get("status") != "completed" or m.get("model") != f"TGn-{profile}" or m["validation"]["passed"] is not True:
        raise ValueError("Completed, validated A-F bank required")
    p = m["parameters"]
    expected = dict(SampleRate=20_000_000, DelayProfile=f"Model-{profile}", NumTransmitAntennas=1,
                    NumReceiveAntennas=1, TransmitReceiveDistance=10, EnvironmentalSpeed=0,
                    NormalizePathGains=True, NormalizeChannelOutputs=False, LargeScaleFadingEffect="None")
    if any(p.get(k) != v for k, v in expected.items()):
        raise ValueError("Bank does not match the declared static NLOS TGn protocol")
    fir_len = int(m["fir_length"])
    if m.get("channel_filter_delay_samples") != (0 if profile == "A" else 7):
        raise ValueError("Unexpected channel-filter delay (A: 0, B-F: 7)")
    data = directory / m["data_file"]
    if file_sha256(data) != m["data_sha256"]:
        raise ValueError("Bank data hash differs")
    with np.load(data, allow_pickle=False) as f:
        out = {k: f[k].copy() for k in f.files}
    cir, seed = out["cir_test"], out["seed_test"]
    if (cir.ndim != 2 or cir.shape[1] != 64 or cir.dtype != np.complex128 or not np.isfinite(cir).all()
            or np.any(cir[:, fir_len:] != 0) or np.any(np.sum(abs(cir) ** 2, axis=1) == 0)):
        raise ValueError("Finite, nonzero, complete double FIRs padded to 64 required")
    split = {s["name"]: s for s in m["splits"]}["test"]
    if len(cir) != split["count"] or len(np.unique(seed)) != len(seed):
        raise ValueError("Test split identity mismatch")
    return dict(manifest=m, cir=cir, seed=seed, fir_len=fir_len, manifest_path=str(manifest_path),
                manifest_sha256=file_sha256(manifest_path), data_sha256=m["data_sha256"],
                train_seed=out["seed_train"], val_seed=out["seed_val"],
                train_cir=out["cir_train"], val_cir=out["cir_val"])


def channel_order(profile):
    """Seeded permutation of the TEST bank; main packets use positions 0..999, pilot >= 1000."""
    rng = np.random.default_rng(np.random.SeedSequence([BASE_SEED, 0xC4A11, PROFILE_INDEX[profile]]))
    return rng.permutation(11520)


def waveform_records(mcs):
    path = WAVEFORM_MANIFESTS[mcs]
    m = json.loads(path.read_text(encoding="utf-8"))
    if m.get("status") != "completed":
        raise ValueError("Completed waveform manifest required")
    records = []
    for r in m["packets"]:
        r = dict(r)
        src = Path(r["iq_file"])
        r["iq_file"] = str((src if src.is_absolute() else path.parent / src).resolve())
        r["packet_index"] = int(r["packet_id"].rsplit("_", 1)[1])
        records.append(r)
    records.sort(key=lambda r: r["packet_index"])
    return records, file_sha256(path)


def build_case(out_dir, *, profile, mcs, segments, bank, records, set_name="main",
               gap_samples=200, receiver_reset_samples=20):
    """One stimulus (shared by every estimator) made of consecutive (snr_db, packet_indices) segments.

    Packet index i (0-based within the set) always maps to the same TEST-bank channel, waveform/payload and
    -- per SNR -- the same noise stream, whatever the grouping into cases/segments."""
    out = Path(out_dir).resolve()
    if out.exists():
        raise FileExistsError(out)
    order = channel_order(profile)
    base = PILOT_OFFSET if set_name == "pilot" else 0
    fir_len = bank["fir_len"]
    work = [(float(snr), int(i)) for snr, idxs in segments for i in idxs]
    headers, length, chunks, packets, cache = None, None, [], [], {}
    for snr, index in work:
        if not 0 <= index < (MAIN_LIMIT if set_name == "main" else 300):
            raise ValueError("packet index outside reserved range")
        rec = records[index % len(records)]
        if set_name == "main" and index >= len(records):
            raise ValueError("main packets are limited to the available waveform templates")
        bank_index = int(order[base + index])
        source = Path(rec["iq_file"])
        if source not in cache:
            cache[source] = (read_iq(source), file_sha256(source))
        (header, x), digest = cache[source]
        if rec.get("iq_sha256") is not None and digest != rec["iq_sha256"]:
            raise ValueError("Waveform source hash differs")
        if np.any(x.real < -32768) or np.any(x.real > 32767) or np.any(x.imag < -32768) or np.any(x.imag > 32767):
            raise ValueError("Source must be signed INT16")
        payload, psdu = bytes.fromhex(rec["payload_hex"]), bytes.fromhex(rec["psdu_hex"])
        if len(payload) != 124 or len(psdu) != 128 or psdu != payload + zlib.crc32(payload).to_bytes(4, "little"):
            raise ValueError("Expected 124-byte payload plus valid CRC32 FCS")
        if int(rec["mcs"]) != mcs or int(rec.get("bits_per_subcarrier", BITS[mcs])) != BITS[mcs]:
            raise ValueError("Waveform MCS mismatch")
        if headers is None:
            headers, length = header, len(x)
        if header != headers or len(x) != length:
            raise ValueError("Mixed packet lengths or stimulus headers")
        nz = np.flatnonzero(x)
        if not len(nz) or nz[0] < receiver_reset_samples + 40:
            raise ValueError("Insufficient idle prefix after receiver reset")
        if nz[-1] + fir_len - 1 >= len(x):
            raise ValueError("Trailing guard cannot retain the full FIR")
        h = bank["cir"][bank_index]
        convolution = np.convolve(x, h)
        if np.any(convolution[len(x):] != 0):
            raise ValueError("A nonzero channel-filter tail would be discarded")
        clean = np.r_[convolution[:len(x)], np.zeros(gap_samples, np.complex128)]
        active = slice(int(nz[0]), int(nz[-1]) + fir_len)
        power = float(np.mean(abs(clean[active]) ** 2))
        if not np.isfinite(power) or power <= 0:
            raise ValueError("Invalid channel output power")
        variance = power / 10 ** (snr / 10)
        rng = _rng(BASE_SEED, NAMESPACE, set_name, profile, mcs, int(index), snr, "noise")
        noise = np.sqrt(variance / 2) * (rng.normal(size=len(clean)) + 1j * rng.normal(size=len(clean)))
        before = np.stack(((clean + noise).real, (clean + noise).imag), axis=1)
        rounded = np.rint(before)
        clipping = int(((rounded < -32768) | (rounded > 32767)).sum())
        encoded = np.clip(rounded, -32768, 32767).astype(np.int16)
        chunks.append(encoded)
        represented = encoded[:, 0].astype(float) + 1j * encoded[:, 1].astype(float)
        error = float(np.mean(abs(represented[active] - clean[active]) ** 2))
        slot, stride = len(packets), length + gap_samples
        pid = f"tgn_{profile.lower()}_mcs{mcs}_{set_name}:{index}@{snr:g}dB"
        packets.append(dict(packet_id=pid, packet_index=int(index), set=set_name, slot_index=slot,
            slot_start_sample=slot * stride, slot_end_sample=(slot + 1) * stride, profile=f"tgn_{profile.lower()}",
            channel_id=f"tgn_{profile.lower()}:test:{int(bank['seed'][bank_index])}",
            channel_seed=int(bank["seed"][bank_index]), bank_index=bank_index, bank_split="test",
            channel_bank_manifest_sha256=bank["manifest_sha256"], channel_bank_data_sha256=bank["data_sha256"],
            channel_fingerprint=_fingerprint(h), cir_double_sha256=fir_sha256(h),
            waveform_id=rec["waveform_id"], iq_source_sha256=digest,
            payload_hex=payload.hex(), psdu_hex=psdu.hex(), psdu_sha256=hashlib.sha256(psdu).hexdigest(),
            mcs=mcs, bits_per_subcarrier=BITS[mcs], injected_snr_db=snr, received_signal_power=power,
            noise_variance=variance, injected_noise_power=float(np.mean(abs(noise[active]) ** 2)),
            noise_realization_sha256=hashlib.sha256(np.asarray(noise, dtype="<c16").tobytes()).hexdigest(),
            power_interval_start=active.start, power_interval_stop=active.stop,
            measured_input_snr_db=None if error == 0 else float(10 * np.log10(power / error)),
            clipped_components=clipping, quantization="round-to-nearest-even, saturate signed int16"))
    out.mkdir(parents=True)
    stimulus = out / "stimulus.txt"
    with stimulus.open("x", encoding="ascii", newline="\n") as stream:
        stream.write("\n".join(headers) + "\n")
        np.savetxt(stream, np.concatenate(chunks), fmt="%d %d")
    result = dict(schema_version=1, scenario=f"tgn_{profile.lower()}", snr_db=sorted({s for s, _ in work}), seed=BASE_SEED,
        sampling_rate_hz=20_000_000, stride_samples=length + gap_samples,
        receiver_reset_samples=receiver_reset_samples, isolated_packet_trials=True, iq_count_offset=0,
        packets=packets, stimulus_file=str(stimulus), stimulus_sha256=file_sha256(stimulus),
        channel_model=f"TGn-{profile}", channel_implementation="MATLAB WLAN Toolbox wlanTGnChannel",
        profile=f"tgn_{profile.lower()}", channel_parameters=bank["manifest"]["parameters"],
        channel_bank=bank["manifest_path"], channel_bank_manifest_sha256=bank["manifest_sha256"],
        channel_bank_data_sha256=bank["data_sha256"], path_delays_seconds=bank["manifest"]["path_delays_seconds"],
        channel_filter_delay_samples=bank["manifest"]["channel_filter_delay_samples"], full_fractional_delay_fir_length=fir_len,
        fir_storage="complex128 padded to 64; full causal FIR retained",
        per_realization_normalization=False, packet_static_channel=True,
        receiver_selection_applied=False, detection_selection_applied=False,
        snr_definition=SNR_DEFINITION, noise_on_guards=True, channel_reused_across_snr=True,
        payload_reused_across_snr=True, noise_paired_across_estimators=True,
        noise_independent_across_snr=True, noise_namespace=NAMESPACE,
        power_interval_definition="First through last nonzero source sample, extended by the full FIR tail, before ADC quantization; no idle inter-packet gap",
        added_cfo_hz=0, added_phase_noise=False, added_iq_imbalance=False,
        clipped_components=sum(p["clipped_components"] for p in packets),
        clipping_policy="Keep every trial and record ADC saturation; never resample or renormalize")
    write_json(out / "packet_manifest.json", result)
    return result
