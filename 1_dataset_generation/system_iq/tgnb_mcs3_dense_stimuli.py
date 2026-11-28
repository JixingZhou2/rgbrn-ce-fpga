"""Dense-SNR extension of the frozen MCS3 full-packet stimulus generator.

Only the noise namespace differs from tgnb_mcs3_system_stimuli.py; the
channel, waveform, ADC, packet accounting and scientific processing are identical.
Unselected, full-packet TGn-B receiver stimuli with independent test channels.

No receiver decisions are used here. All 200 packet identities remain in the
PER denominator, including detection failures and ADC-clipped observations.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import zlib

import numpy as np

import _paths  # noqa: F401  (repository-relative sys.path)
from paper_experiments.data import _rng, _fingerprint, file_sha256
from paper_experiments.system_stimuli import read_iq

SCENARIO = "tgn_b"
PROFILE = "tgn_b_nlos"
IMPLEMENTATION = "MATLAB WLAN Toolbox wlanTGnChannel"
SNR_DEFINITION = ("Received active-packet time-domain signal power before ADC quantization "
                  "divided by injected complex AWGN variance; not Eb/N0 or active-tone CE SNR")


def write_json(path, value):
    with Path(path).open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(value, stream, indent=2, allow_nan=False)
        stream.write("\n")


def fir_sha256(cir):
    return hashlib.sha256(np.asarray(cir, dtype="<c16").tobytes()).hexdigest()


def load_channel_bank(manifest_path):
    path = Path(manifest_path).resolve()
    m = json.loads(path.read_text(encoding="utf-8"))
    if (m.get("status") != "completed" or m.get("model") != "TGn-B"
            or m.get("implementation") != IMPLEMENTATION or m.get("validation", {}).get("passed") is not True):
        raise ValueError("Completed, validated official TGn-B bank required")
    p = m["parameters"]
    expected = dict(SampleRate=20_000_000, DelayProfile="Model-B", NumTransmitAntennas=1,
                    NumReceiveAntennas=1, TransmitReceiveDistance=10, EnvironmentalSpeed=0,
                    NormalizePathGains=True, NormalizeChannelOutputs=False, LargeScaleFadingEffect="None")
    if any(p.get(k) != v for k, v in expected.items()):
        raise ValueError("System channel must match the declared static NLOS TGn-B protocol")
    if m.get("channel_filter_delay_samples") != 7 or m.get("fir_length") != 17:
        raise ValueError("Expected complete 17-tap fractional-delay FIR and delay 7")
    if not np.allclose(m["path_delays_seconds"], np.arange(9)*1e-8, rtol=0, atol=1e-20):
        raise ValueError("TGn-B physical path delays differ")
    data = Path(m["data_file"])
    if data.is_absolute() or ".." in data.parts:
        raise ValueError("Unsafe bank data path")
    data = path.parent/data
    if file_sha256(data) != m["data_sha256"]:
        raise ValueError("Bank data hash differs")
    for name, digest in m.get("artifacts_sha256", {}).items():
        rel = Path(name)
        if rel.is_absolute() or ".." in rel.parts or file_sha256(path.parent/rel) != digest:
            raise ValueError("Bank evidence hash differs")
    with np.load(data, allow_pickle=False) as f:
        if set(f.files) != {"cir_system", "seed_system"}:
            raise ValueError("Independent system split required")
        cirs, seeds = f["cir_system"].copy(), f["seed_system"].copy()
    if (cirs.ndim != 2 or cirs.shape[1] != 64 or cirs.dtype != np.complex128
            or not np.isfinite(cirs).all() or np.any(cirs[:, 17:] != 0)
            or np.any(np.sum(abs(cirs)**2, axis=1) == 0)):
        raise ValueError("Finite, nonzero, complete double FIRs padded to 64 required")
    if seeds.shape != (len(cirs),) or seeds.dtype != np.uint32 or len(np.unique(seeds)) != len(seeds):
        raise ValueError("Unique uint32 MATLAB seed identities required")
    if len({fir_sha256(c) for c in cirs}) != len(cirs):
        raise ValueError("Repeated system FIR realization")
    cirs.flags.writeable = False; seeds.flags.writeable = False
    return dict(manifest=m, cirs=cirs, seeds=seeds, path=str(path),
                manifest_sha256=file_sha256(path), data_sha256=m["data_sha256"])


def build_case(out_dir, *, waveform_records, snr_db, channel_seed, packet_indices,
               channel_bank, gap_samples=200, receiver_reset_samples=20, scenario=SCENARIO):
    """Old runner packet-manifest schema, plus explicit TGn/source-bank binding."""
    out = Path(out_dir).resolve()
    if out.exists():
        raise FileExistsError(out)
    bank = load_channel_bank(channel_bank) if isinstance(channel_bank, (str, Path)) else channel_bank
    indices = list(packet_indices)
    if (not indices or len(indices) != len(waveform_records) or len(set(indices)) != len(indices)
            or any(type(i) is not int or i < 0 or i >= len(bank["cirs"]) for i in indices)):
        raise ValueError("Unique valid packet indices and matching waveform records required")
    if scenario != SCENARIO or type(channel_seed) is not int or channel_seed < 0:
        raise ValueError("Declared TGn-B scenario and nonnegative noise seed required")
    if type(gap_samples) is not int or gap_samples < 0 or type(receiver_reset_samples) is not int or receiver_reset_samples < 0:
        raise ValueError("Integer nonnegative gap/reset lengths required")
    snr = None if snr_db is None else float(snr_db)
    if snr is not None and not np.isfinite(snr):
        raise ValueError("Finite SNR or None for a clean preflight required")
    headers, length, chunks, packets = None, None, [], []
    for rec, index in zip(waveform_records, indices):
        source = Path(rec["iq_file"]).resolve()
        header, x = read_iq(source)
        digest = file_sha256(source)
        if rec.get("iq_sha256") is not None and digest != rec["iq_sha256"]:
            raise ValueError("Waveform source hash differs")
        if rec.get("packet_index", index) != index:
            raise ValueError("Waveform packet index mismatch")
        if rec.get("n_samples", len(x)) != len(x) or np.any(x.real < -32768) or np.any(x.real > 32767) or np.any(x.imag < -32768) or np.any(x.imag > 32767):
            raise ValueError("Source must be signed INT16 with matching length")
        payload, psdu = bytes.fromhex(rec["payload_hex"]), bytes.fromhex(rec["psdu_hex"])
        if len(payload) != 124 or len(psdu) != 128 or psdu != payload+zlib.crc32(payload).to_bytes(4, "little"):
            raise ValueError("Expected independent 124-byte payload plus valid CRC32 FCS")
        if rec["mcs"] != 3 or rec.get("bits_per_subcarrier", 4) != 4:
            raise ValueError("MCS3 single-stream 16-QAM is required")
        if headers is None:
            headers, length = header, len(x)
        if header != headers or len(x) != length:
            raise ValueError("Mixed packet lengths or stimulus headers")
        nz = np.flatnonzero(x)
        if not len(nz) or nz[0] < receiver_reset_samples+40:
            raise ValueError("Insufficient idle prefix after receiver reset")
        if nz[-1]+16 >= len(x):
            raise ValueError("Trailing guard cannot retain full 17-tap FIR")
        h = bank["cirs"][index]
        convolution = np.convolve(x, h)
        if np.any(convolution[len(x):] != 0):
            raise ValueError("A nonzero channel-filter tail would be discarded")
        clean = np.r_[convolution[:len(x)], np.zeros(gap_samples, np.complex128)]
        active = slice(int(nz[0]), int(nz[-1])+17)
        power = float(np.mean(abs(clean[active])**2))
        if not np.isfinite(power) or power <= 0:
            raise ValueError("Invalid channel output power")
        variance = 0.0 if snr is None else power/10**(snr/10)
        rng = _rng(channel_seed, "tgnb-mcs3-dense-system-v1", index, snr, "noise")
        noise = np.sqrt(variance/2)*(rng.normal(size=len(clean))+1j*rng.normal(size=len(clean)))
        before = np.stack(((clean+noise).real, (clean+noise).imag), axis=1)
        rounded = np.rint(before)
        clipping = int(((rounded < -32768) | (rounded > 32767)).sum())
        encoded = np.clip(rounded, -32768, 32767).astype(np.int16)
        chunks.append(encoded)
        represented = encoded[:, 0].astype(float)+1j*encoded[:, 1].astype(float)
        error = float(np.mean(abs(represented[active]-clean[active])**2))
        slot, stride = len(packets), length+gap_samples
        packets.append(dict(packet_id=f"{SCENARIO}:{index}", packet_index=index, stage=1+index//100,
            slot_index=slot, slot_start_sample=slot*stride, slot_end_sample=(slot+1)*stride,
            profile=PROFILE, channel_id=f"tgnb300:matlab:{int(bank['seeds'][index])}",
            channel_seed=int(bank["seeds"][index]), bank_index=index, bank_split="system",
            channel_bank_manifest_sha256=bank["manifest_sha256"], channel_bank_data_sha256=bank["data_sha256"],
            channel_fingerprint=_fingerprint(h), cir_double_sha256=fir_sha256(h),
            cir_real=h.real.tolist(), cir_imag=h.imag.tolist(),
            waveform_id=rec.get("waveform_id", rec["packet_id"]), iq_source_sha256=digest,
            payload_hex=payload.hex(), psdu_hex=psdu.hex(), psdu_sha256=hashlib.sha256(psdu).hexdigest(),
            mcs=3, bits_per_subcarrier=4, injected_snr_db=snr, received_signal_power=power,
            noise_variance=variance, injected_noise_power=float(np.mean(abs(noise[active])**2)),
            noise_realization_sha256=hashlib.sha256(np.asarray(noise, dtype="<c16").tobytes()).hexdigest(),
            power_interval_start=active.start, power_interval_stop=active.stop,
            measured_input_snr_db=None if error == 0 else float(10*np.log10(power/error)),
            clipped_components=clipping, quantization="round-to-nearest-even, saturate signed int16"))
    out.mkdir(parents=True)
    stimulus = out/"stimulus.txt"
    with stimulus.open("x", encoding="ascii", newline="\n") as stream:
        stream.write("\n".join(headers)+"\n")
        np.savetxt(stream, np.concatenate(chunks), fmt="%d %d")
    result = dict(schema_version=1, scenario=SCENARIO, snr_db=snr, seed=channel_seed,
        sampling_rate_hz=20_000_000, stride_samples=length+gap_samples,
        receiver_reset_samples=receiver_reset_samples, isolated_packet_trials=True,
        iq_count_offset=0, packets=packets, stimulus_file=str(stimulus), stimulus_sha256=file_sha256(stimulus),
        channel_model="TGn-B", channel_implementation=IMPLEMENTATION, profile=PROFILE,
        channel_parameters=bank["manifest"]["parameters"], channel_bank=bank["path"],
        channel_bank_manifest_sha256=bank["manifest_sha256"], channel_bank_data_sha256=bank["data_sha256"],
        path_delays_seconds=bank["manifest"]["path_delays_seconds"], channel_filter_delay_samples=7,
        full_fractional_delay_fir_length=17, fir_storage="complex128 padded to64; full causal FIR retained",
        per_realization_normalization=False, packet_static_channel=True,
        receiver_selection_applied=False, detection_selection_applied=False,
        test_fixture=bool(bank["manifest"].get("test_fixture", False)),
        snr_definition=SNR_DEFINITION, noise_on_guards=True, channel_reused_across_snr=True,
        payload_reused_across_snr=True, noise_paired_across_estimators=True,
        noise_independent_across_snr=True, noise_namespace="tgnb-mcs3-dense-system-v1",
        power_interval_definition="First through last nonzero source sample, extended by the full 16-sample FIR tail, before ADC quantization; no idle inter-packet gap",
        added_cfo_hz=0, added_phase_noise=False, added_iq_imbalance=False,
        clipped_components=sum(p["clipped_components"] for p in packets),
        clipping_policy="Keep every trial and record ADC saturation; never resample or renormalize")
    write_json(out/"packet_manifest.json", result)
    return result
