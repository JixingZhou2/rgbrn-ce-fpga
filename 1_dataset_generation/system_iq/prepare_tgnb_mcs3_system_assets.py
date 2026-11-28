"""Prepare MCS3 TGn-B assets paired to the first200 prior MCS7 CIRs/PSDU.
No old receiver trial is reused; modulation/coding creates fresh waveforms and
noise is independently seeded. This never launches a full-PHY receiver case.
"""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import numpy as np
import _paths  # noqa: F401  (sets sys.path; repository-relative)
from _paths import ROOT
from _binding import declared_input_files
from data_generation.generate_waveforms import generate_waveforms,packet_truth,DEFAULT_REFERENCE
from paper_experiments.data import file_sha256,_fingerprint
from tgnb_mcs3_system_stimuli import build_case,load_channel_bank,write_json,SCENARIO
from paper_experiments.system_stimuli import read_iq
SNRS=(0,5,10,15,18,20,22,25,30,35,40)
# The MCS3 assets are paired with the first 200 CIRs/PSDUs of the MCS7 asset library produced by
# prepare_tgnb_system_assets.py (default output folder below).
DEFAULT_PAIRED_ASSETS=ROOT/"work/system_tgnb300_assets"
# SHA-256 of manifest.json of the MCS7 library that the paper used. That manifest embeds the absolute path
# of the machine that generated it, so a regenerated library has another digest: the check is therefore
# opt-in (--paired-assets-sha256) and the original value is kept here as the documented reference.
PAIRED_ASSET_SHA256="953e5d2389914a0fd09f618ed29da59ab9304633b0da75470fac95874a820b6b"

def _load(p):return json.loads(Path(p).read_text(encoding="utf-8-sig"))

def source_hashes():
    names=("1_dataset_generation/system_iq/prepare_tgnb_mcs3_system_assets.py",
           "1_dataset_generation/system_iq/tgnb_mcs3_system_stimuli.py",
           "1_dataset_generation/data_generation/generate_waveforms.py","1_dataset_generation/matlab/system_waveforms.m",
           "1_dataset_generation/system_iq/_binding.py","2_training/paper_experiments/system_stimuli.py",
           "2_training/paper_experiments/data.py")
    return {name:file_sha256(ROOT/name) for name in names}

def paired_inputs(folder,expected_sha256=None):
    folder=Path(folder).resolve();path=folder/"manifest.json"
    if expected_sha256 and file_sha256(path)!=expected_sha256:raise ValueError("The exact prior MCS7 asset manifest is required")
    manifest=_load(path)
    evidence=declared_input_files(path)
    if manifest.get("status")!="completed" or manifest.get("mcs")!=7 or manifest.get("packet_count")!=300:
        raise ValueError("Expected completed frozen MCS7/300 asset library")
    old_wf=Path(manifest["waveform_manifest"]);waveforms=_load(old_wf)
    if file_sha256(old_wf)!=manifest["waveform_manifest_sha256"] or waveforms.get("status")!="completed":
        raise ValueError("Prior waveform binding changed")
    records=_load(folder/"waveform_records.json")
    if len(records)!=300 or [r["packet_index"] for r in records]!=list(range(300)):
        raise ValueError("Prior waveform identities differ")
    bank=load_channel_bank(manifest["channel_bank"])
    if len(bank["cirs"])!=300 or bank["manifest_sha256"]!=manifest["channel_bank_sha256"]:
        raise ValueError("Prior channel bank differs")
    audit=_load(folder/manifest["independence_audit"])
    if audit.get("passed") is not True:raise ValueError("Prior train/test exclusion audit did not pass")
    for raw,digest in audit["evidence_sha256"].items():
        if file_sha256(raw)!=digest:raise ValueError("Prior exclusion evidence changed: "+raw)
        evidence[raw]=digest
    return manifest,records[:200],bank,evidence

def verify_mcs3_tx_record(row):
    config=row.get("configuration",{})
    expected=dict(MCS=3,PSDULength=128,ChannelBandwidth="CBW20",GuardInterval="Long",
                  AggregatedMPDU=False,NumTransmitAntennas=1,NumSpaceTimeStreams=1,sample_rate_hz=20000000)
    if any(config.get(k)!=v for k,v in expected.items()):raise ValueError("Actual MATLAB MCS3 transmitter configuration differs")
    if row.get("mcs")!=3 or row.get("bits_per_subcarrier")!=4:raise ValueError("MCS3/16-QAM metadata differs")
    # 16 SERVICE +1024 PSDU +6 tail bits => ceil(1046/104)=11 DATA symbols.
    if (row.get("samples_packet")!=1600 or row.get("samples_total")!=1900 or row.get("n_samples")!=1900
        or row.get("pre_samples")!=100 or row.get("post_samples")!=200
        or row.get("field_indices_matlab_one_based",{}).get("HTData")!=[721,1600]):
        raise ValueError("MCS3 packet must contain 11 long-GI DATA symbols and complete idle margins")

def audit_pairing(old_records,records,bank,evidence):
    if len(records)!=200 or len({r["psdu_sha256"] for r in records})!=200:
        raise ValueError("Exactly200 unique PSDUs required")
    rows=[]
    for i,(old,new) in enumerate(zip(old_records,records)):
        if new["packet_index"]!=i or new["mcs"]!=3 or old["mcs"]!=7 or new["psdu_hex"]!=old["psdu_hex"]:
            raise ValueError("Cross-MCS payload pairing differs")
        if new["iq_sha256"]==old["iq_sha256"]:raise ValueError("MCS3 must have a newly modulated waveform")
        rows.append(dict(packet_index=i,stage=1+i//100,psdu_sha256=new["psdu_sha256"],
            channel_seed=int(bank["seeds"][i]),channel_fingerprint=_fingerprint(bank["cirs"][i]),
            prior_mcs7_waveform_sha256=old["iq_sha256"],new_mcs3_waveform_sha256=new["iq_sha256"]))
    return dict(passed=True,selected_by_receiver=False,paired_prior_mcs7=True,
        reused_prior_receiver_trials=0,noise_paired_across_mcs=False,independent_from_training=True,
        evidence_sha256=evidence,rows=rows,system_payloads=200,unique_channels=200,
        system_packet_index_ranges=[[0,99],[100,199]],
        scope="Same first200 CIRs and PSDUs as prior MCS7 for paired channel/payload comparison; fresh MCS3 transmitter IQ and fresh noise; prior train/validation/test exclusion evidence reverified. No old receiver outcomes reused.")

def validate_full_packet_filter(out, bank, records, matlab):
    """Independent actual-packet official MATLAB versus Python convolution."""
    from scipy.io import savemat, loadmat
    out=Path(out);out.mkdir(parents=True,exist_ok=False)
    indices=[0,99,199]
    x=np.column_stack([read_iq(records[i]["iq_file"])[1] for i in indices])
    h=bank["cirs"][indices]
    seeds=bank["seeds"][indices]
    savemat(out/"input.mat",dict(inputs=x,firs=h,seeds=seeds,packet_indices=np.array(indices)),do_compression=True)
    # A generated validation artifact, not a replacement channel implementation.
    code="""function official_packet_filter_validation(folder)
s=load(fullfile(folder,'input.mat')); outputs=complex(zeros(size(s.inputs)));
maximum=zeros(1,size(s.inputs,2)); relative=maximum; variations=maximum;
for k=1:size(s.inputs,2)
 ch=wlanTGnChannel('SampleRate',20e6,'DelayProfile','Model-B', ...
  'NumTransmitAntennas',1,'NumReceiveAntennas',1,'TransmitReceiveDistance',10, ...
  'EnvironmentalSpeed',0,'NormalizePathGains',true,'NormalizeChannelOutputs',false, ...
  'LargeScaleFadingEffect','None','RandomStream','mt19937ar with seed', ...
  'Seed',double(s.seeds(k)),'PathGainsOutputPort',true);
 [y,g]=ch(s.inputs(:,k)); outputs(:,k)=y;
 z=filter(s.firs(k,:),1,s.inputs(:,k));
 maximum(k)=max(abs(y-z)); relative(k)=norm(y-z)/norm(y);
 variations(k)=max(abs(g-g(1,:)),[],'all');
 assert(maximum(k)<1e-8 && relative(k)<1e-12 && variations(k)==0,'Official full-packet mismatch');
end
save(fullfile(folder,'output.mat'),'outputs','maximum','relative','variations','-v7');
fprintf('OFFICIAL_FULL_PACKET_FILTER_PASS max %.17g\\n',max(maximum));
end
"""
    (out/"official_packet_filter_validation.m").write_text(code,encoding="utf-8")
    q=lambda s:str(s).replace("'","''")
    expr=f"addpath('{q(out.resolve().as_posix())}'); official_packet_filter_validation('{q(out.resolve().as_posix())}');"
    with (out/"stdout.log").open("x") as stdout,(out/"stderr.log").open("x") as stderr:
        result=subprocess.run([str(matlab),"-batch",expr],cwd=ROOT,stdout=stdout,stderr=stderr,
                              creationflags=subprocess.CREATE_NO_WINDOW if sys.platform=="win32" else 0)
    if result.returncode:raise RuntimeError("Official actual-packet validation failed")
    actual=loadmat(out/"output.mat")["outputs"]
    rows=[]
    for j,index in enumerate(indices):
        expected=np.convolve(x[:,j],h[j])[:len(x)]
        error=float(np.max(abs(actual[:,j]-expected)))
        relative=float(np.linalg.norm(actual[:,j]-expected)/np.linalg.norm(actual[:,j]))
        integer_exact=bool(np.array_equal(np.rint(actual[:,j].real),np.rint(expected.real)) and
                           np.array_equal(np.rint(actual[:,j].imag),np.rint(expected.imag)))
        if error>=1e-8 or relative>=1e-12:raise ValueError("Python full packet differs from official MATLAB channel")
        rows.append(dict(packet_index=index,channel_seed=int(seeds[j]),maximum_absolute_error=error,
                         relative_l2_error=relative,adc_rounding_equal=integer_exact,
                         waveform_sha256=records[index]["iq_sha256"]))
    audit=dict(passed=True,scope="Three actual full-packet official TGn-B filter comparisons; no receiver or PER assertion",
               rows=rows,bank_manifest_sha256=bank["manifest_sha256"],
               artifacts_sha256={p.name:file_sha256(p) for p in out.iterdir() if p.is_file()})
    write_json(out/"audit.json",audit)
    return audit


def prepare_assets(out_dir, *, seed=20261011, paired_assets=DEFAULT_PAIRED_ASSETS,
                   matlab=None, reference=DEFAULT_REFERENCE, paired_assets_sha256=None):
    matlab=_paths.resolve_matlab(matlab)
    out=Path(out_dir).resolve()
    if out.exists():raise FileExistsError(out)
    if seed!=20261011:raise ValueError("Use the declared new noise seed20261011")
    old_manifest,old_records,bank,evidence=paired_inputs(paired_assets,paired_assets_sha256)
    out.mkdir(parents=True)
    sources=source_hashes()
    plan=dict(schema_version=1,packet_count=200,stage_size=100,stages=2,batch_size=10,
        snrs=list(SNRS),seed=seed,mcs=3,psdu_bytes=128,payload_bytes=124,fcs_bytes=4,
        guard_interval="Long",channel_bandwidth="CBW20",aggregation=False,channel_model="TGn-B",
        source_sha256=sources,no_receiver_selection=True,paired_prior_mcs7=True,
        paired_assets=str(Path(paired_assets).resolve()),paired_assets_sha256=file_sha256(Path(paired_assets)/"manifest.json"),
        paper_reference_paired_assets_sha256=PAIRED_ASSET_SHA256,
        scope="New MCS3 receiver experiment with same first200 prior MCS7 CIR/PSDU, independent noise, no pooled prior receiver trials")
    write_json(out/"plan.json",plan)
    request=[dict(packet_id=f"tgn_b_mcs3_system200_{i:04d}",mcs=3,payload_hex=r["payload_hex"]) for i,r in enumerate(old_records)]
    wf=generate_waveforms(out/"waveforms",seed=seed,packets=request,matlab=matlab,reference=reference)
    print("MCS3_ASSETS waveforms completed",flush=True)
    records=[]
    for r in wf["packets"]:
        verify_mcs3_tx_record(r)
        i=int(r["packet_id"].rsplit("_",1)[1]);truth=packet_truth(request[i],seed)
        if any(r[k]!=truth[k] for k in ("payload_hex","psdu_hex","psdu_sha256","mcs")):
            raise ValueError("MCS3 waveform truth differs")
        p=Path(r["iq_file"]);p=p if p.is_absolute() else out/"waveforms"/p
        if file_sha256(p)!=wf["artifacts"][p.name]:raise ValueError("Waveform hash changed")
        records.append(dict(r,iq_file=str(p.resolve()),iq_sha256=file_sha256(p),packet_index=i,stage=1+i//100))
    records.sort(key=lambda r:r["packet_index"])
    if [r["packet_index"] for r in records]!=list(range(200)):raise ValueError("Incomplete MCS3 identities")
    write_json(out/"waveform_records.json",records)
    audit=audit_pairing(old_records,records,bank,evidence)
    write_json(out/"pairing_independence_audit.json",audit)
    full_filter=validate_full_packet_filter(out/"official_packet_filter",bank,records,matlab)
    print("MCS3_ASSETS pairing and official filter passed",flush=True)
    cases=[]
    for stage in (1,2):
        for snr in SNRS:
            for first in range((stage-1)*100,stage*100,10):
                indices=list(range(first,first+10));case_id=f"stage{stage:02d}_tgn_b_mcs3_snr{snr:g}_b{first//10:03d}"
                directory=out/"stimuli"/case_id
                m=build_case(directory,waveform_records=[records[i] for i in indices],snr_db=snr,
                    channel_seed=seed,packet_indices=indices,channel_bank=bank)
                cases.append(dict(case_id=case_id,stage=stage,mcs=3,scenario=SCENARIO,snr_db=float(snr),
                    stimulus=m["stimulus_file"],stimulus_sha256=m["stimulus_sha256"],
                    manifest=str(directory/"packet_manifest.json"),manifest_sha256=file_sha256(directory/"packet_manifest.json"),
                    packet_count=10,packet_indices=indices,stride_samples=m["stride_samples"],clipped_components=m["clipped_components"]))
            print(f"MCS3_ASSETS stage={stage} SNR={snr} cases={len(cases)}/220",flush=True)
    write_json(out/"cases.json",cases)
    if source_hashes()!=sources:raise ValueError("Source changed during preparation")
    # Reverify the immutable paired inputs after generation as well.
    for p,digest in evidence.items():
        if file_sha256(p)!=digest:raise ValueError("Paired old evidence changed during preparation")
    artifacts={p.relative_to(out).as_posix():file_sha256(p) for p in sorted(out.rglob("*")) if p.is_file()}
    result=dict(plan,status="completed",test_fixture=False,scenario=SCENARIO,profile="tgn_b_nlos",
        waveform_manifest=str(out/"waveforms/manifest.json"),waveform_manifest_sha256=file_sha256(out/"waveforms/manifest.json"),
        channel_bank=bank["path"],channel_bank_sha256=bank["manifest_sha256"],channel_bank_data_sha256=bank["data_sha256"],
        cases_file="cases.json",cases_sha256=file_sha256(out/"cases.json"),waveform_count=200,case_count=220,packet_snr_inputs=2200,
        independence_audit="pairing_independence_audit.json",independence_passed=True,paired_prior_mcs7_cir_psdu=True,
        official_full_packet_filter_audit="official_packet_filter/audit.json",official_filter_passed=full_filter["passed"],
        clipped_components=sum(c["clipped_components"] for c in cases),clipped_case_count=sum(c["clipped_components"]>0 for c in cases),
        artifacts_sha256=artifacts,evidence_sha256=evidence)
    write_json(out/"manifest.json",result)
    print(json.dumps({k:result[k] for k in ("status","waveform_count","case_count","packet_snr_inputs","clipped_case_count")}),flush=True)
    return result

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out",required=True);p.add_argument("--paired-assets",default=str(DEFAULT_PAIRED_ASSETS))
    p.add_argument("--matlab",default=None,help="MATLAB install directory or matlab.exe (default: $MATLAB / PATH, see tools/repo_root.py)")
    p.add_argument("--reference",default=str(DEFAULT_REFERENCE))
    p.add_argument("--paired-assets-sha256",default=None,
                   help="optional: required SHA-256 of the paired MCS7 manifest.json (paper reference value: %s)"%PAIRED_ASSET_SHA256)
    p.add_argument("--seed",type=int,default=20261011);a=p.parse_args()
    try:
        a.matlab=_paths.resolve_matlab(a.matlab)
    except RuntimeError as exc:
        p.error(str(exc))
    prepare_assets(a.out,seed=a.seed,paired_assets=a.paired_assets,matlab=a.matlab,reference=a.reference,
                   paired_assets_sha256=a.paired_assets_sha256)
if __name__=="__main__":main()
