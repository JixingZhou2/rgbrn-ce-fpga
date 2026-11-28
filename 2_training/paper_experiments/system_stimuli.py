"""Fresh, paired packet/channel/noise realizations for the actual cesim receiver.

This generator filters complete transmitted packets. It does not substitute a
known-timing receiver. SNR is received, active-packet time-domain signal power
over injected complex AWGN variance, not the earlier paper's active-tone SNR.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import zlib

import numpy as np

from .data import PROFILES, sample_cir, _rng, _fingerprint, file_sha256


def read_iq(path):
    headers, samples = [], []
    for line in Path(path).read_text(encoding='utf-8-sig').splitlines():
        fields=line.split()
        if not fields:
            continue
        if len(fields)==2:
            samples.append([int(x) for x in fields])
        else:
            headers.append(line)
    if not samples or not headers:
        raise ValueError('Expected openOFDM header and integer I/Q samples')
    a=np.asarray(samples,dtype=np.float64)
    return headers, a[:,0]+1j*a[:,1]


def write_json(path, value):
    Path(path).write_text(json.dumps(value,indent=2,allow_nan=False)+'\n',encoding='utf-8')


def build_case(out_dir, *, waveform_records, snr_db, channel_seed, packet_indices,
               profiles=PROFILES, gap_samples=200, receiver_reset_samples=20,
               scenario='six_profile_mix'):
    """Each record is an independent payload; noise/channel keys do not depend on method.

    packet_indices index a balanced interleaved profile sequence, so complete
    six-profile batches preserve equal profile weights. Channels are reused
    across SNR points; AWGN streams are independently keyed by SNR and packet.
    """
    out_dir=Path(out_dir).resolve()
    if out_dir.exists():
        raise FileExistsError(out_dir)
    if len(waveform_records)!=len(packet_indices) or not waveform_records:
        raise ValueError('one waveform record per packet index is required')
    if any(int(i)!=i or i<0 for i in packet_indices) or len(set(packet_indices))!=len(packet_indices):
        raise ValueError('packet_indices must be unique nonnegative integers')
    if int(gap_samples)!=gap_samples or gap_samples<0 or receiver_reset_samples<0:
        raise ValueError('guard/reset sample counts must be nonnegative integers')
    if scenario not in ('awgn','six_profile_mix') or not profiles or any(p not in PROFILES for p in profiles):
        raise ValueError('Unknown scenario or channel profile')
    snr_db=None if snr_db is None else float(snr_db)
    if snr_db is not None and not np.isfinite(snr_db):
        raise ValueError('SNR must be finite, or None for zero injected noise')
    out_dir.mkdir(parents=True)
    headers=None
    length=None
    chunks=[]
    packets=[]
    for rec,index in zip(waveform_records,packet_indices):
        p=Path(rec['iq_file']).resolve()
        head,x=read_iq(p)
        if np.any(np.abs(x.real)>32768) or np.any(np.abs(x.imag)>32768) or np.any(x.real>32767) or np.any(x.imag>32767):
            raise ValueError('Source I/Q samples must fit signed INT16')
        if rec.get('n_samples',len(x))!=len(x):
            raise ValueError('Waveform metadata sample count differs from I/Q source')
        payload,psdu=bytes.fromhex(rec['payload_hex']),bytes.fromhex(rec['psdu_hex'])
        if not payload or psdu!=payload+zlib.crc32(payload).to_bytes(4,'little'):
            raise ValueError('Independent transmitter PSDU/CRC32 validation failed')
        mcs=int(rec['mcs'])
        if not 0<=mcs<=7:
            raise ValueError('Only single-stream HT MCS0--7 waveform records are supported')
        if headers is None:headers=head
        if head!=headers:raise ValueError('Mixed stimulus headers within one receiver run')
        if length is None:length=len(x)
        if len(x)!=length:raise ValueError('Packets in a run must have equal slot lengths')
        if int(rec.get('pre_samples',100)) < receiver_reset_samples+40:
            raise ValueError('Not enough guard after receiver reset')
        nz=np.flatnonzero(np.abs(x)>0)
        if not len(nz):raise ValueError('zero packet energy')
        if nz[0]<receiver_reset_samples+40:
            raise ValueError('Actual I/Q waveform starts inside the receiver reset/guard interval')
        if nz[-1]+15>=len(x):
            raise ValueError('Actual trailing guard cannot retain the complete 15-sample channel tail')
        if scenario=='awgn':
            profile='awgn'; cir=np.r_[1.+0j,np.zeros(63)]
        elif scenario=='six_profile_mix':
            profile=profiles[index%len(profiles)]
            cir=sample_cir(profile,_rng(channel_seed,'full-packet-test',profile,index,'cir'))
        else:
            raise ValueError('Unknown scenario')
        # All nonzero CIR taps lie within 0..15; the stored post-guard is long
        # enough to retain the complete convolution tail without truncation.
        convolution=np.convolve(x,cir)
        if np.any(convolution[len(x):]!=0):
            raise ValueError('Filtering would discard a nonzero convolution tail')
        filtered=convolution[:len(x)]
        # A common interval includes 15 samples after the last nonzero source
        # sample, including zeros when the realized channel has a shorter tail.
        active=slice(int(nz[0]),int(nz[-1])+16)
        ps=float(np.mean(np.abs(filtered[active])**2))
        if ps<=0:raise ValueError('zero packet energy')
        clean=np.r_[filtered,np.zeros(gap_samples,dtype=complex)]
        rng=_rng(channel_seed,'full-packet-test',scenario,index,snr_db,'noise')
        variance=0. if snr_db is None else ps/(10.**(float(snr_db)/10))
        noise=np.sqrt(variance/2)*(rng.normal(size=len(clean))+1j*rng.normal(size=len(clean)))
        before=np.stack([(clean+noise).real,(clean+noise).imag],axis=1)
        rounded=np.rint(before)
        clipped=(rounded < -32768)|(rounded > 32767)
        encoded=np.clip(rounded,-32768,32767).astype(np.int16)
        chunks.append(encoded)
        slot=len(packets)
        stride=length+gap_samples
        represented=encoded[:,0].astype(float)+1j*encoded[:,1].astype(float)
        error_power=float(np.mean(np.abs(represented[active]-clean[active])**2))
        effective_snr=None if error_power==0 else float(10*np.log10(ps/error_power))
        packets.append(dict(packet_id=f'{scenario}:{index}',slot_index=slot,
                            slot_start_sample=slot*stride,slot_end_sample=(slot+1)*stride,
                            packet_index=int(index),profile=profile,channel_id=f'{channel_seed}:packet:{scenario}:{index}',
                            channel_fingerprint=_fingerprint(cir),cir_real=cir.real.tolist(),cir_imag=cir.imag.tolist(),
                            waveform_id=rec.get('waveform_id',rec.get('packet_id')),iq_source_sha256=file_sha256(p),
                            payload_hex=rec['payload_hex'],psdu_hex=rec['psdu_hex'],mcs=int(rec['mcs']),
                            bits_per_subcarrier=int(rec.get('bits_per_subcarrier',(1,2,2,4,4,6,6,6)[int(rec['mcs'])])),
                            injected_snr_db=snr_db,received_signal_power=ps,noise_variance=variance,
                            injected_noise_power=float(np.mean(np.abs(noise[active])**2)),
                            noise_realization_sha256=hashlib.sha256(np.asarray(noise,dtype='<c16').tobytes()).hexdigest(),
                            power_interval_start=int(active.start),power_interval_stop=int(active.stop),
                            measured_input_snr_db=effective_snr,clipped_components=int(clipped.sum()),
                            quantization='round-to-nearest-even, saturate signed int16'))
    iq_path=out_dir/'stimulus.txt'
    with iq_path.open('w',encoding='ascii',newline='\n') as f:
        f.write('\n'.join(headers)+'\n')
        np.savetxt(f,np.concatenate(chunks),fmt='%d %d')
    manifest=dict(schema_version=1,scenario=scenario,snr_db=snr_db,seed=int(channel_seed),
                  sampling_rate_hz=20_000_000,stride_samples=length+gap_samples,
                  receiver_reset_samples=receiver_reset_samples,isolated_packet_trials=True,
                  iq_count_offset=0,packets=packets,stimulus_file=str(iq_path),stimulus_sha256=file_sha256(iq_path),
                  snr_definition='Received active-packet time-domain signal power divided by injected complex AWGN variance; not Eb/N0 or the earlier active-tone channel-estimation SNR.',
                  noise_on_guards=True,channel_reused_across_snr=True,noise_paired_across_estimators=True,
                  power_interval_definition='First through last nonzero source-packet sample, extended by the common maximum channel delay of 15 samples; shorter-channel zero tail samples are retained in the mean.',
                  added_cfo_hz=0,added_phase_noise=False,added_iq_imbalance=False,
                  clipped_components=sum(p['clipped_components'] for p in packets))
    write_json(out_dir/'packet_manifest.json',manifest)
    return manifest
