"""Prepare 300 independent TGn-B packet assets and 330 shared receiver cases.

This creates stimuli and official MATLAB validation evidence only. It never
starts a receiver simulation or modifies historical results or model weights.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time

import numpy as np

import _paths  # noqa: F401  (sets sys.path; repository-relative)
from _paths import ROOT
from data_generation.generate_waveforms import generate_waveforms, packet_truth, DEFAULT_REFERENCE
from data_generation.generate_channel_bank import PARAMETERS, MATLAB_SOURCE, package_bank
from paper_experiments.data import file_sha256, _fingerprint
from tgnb_system_stimuli import build_case, load_channel_bank, write_json, SCENARIO
from paper_experiments.system_stimuli import read_iq

SNRS = (0,5,10,15,18,20,22,25,30,35,40)
# Exclusion evidence. The TGn-B training bank and the training waveform library are the ones produced by
# steps 1-2 of 1_dataset_generation/README.md (default output folders below, override with the CLI).
# Earlier exploratory system campaigns of the research workspace are not shipped, so no prior campaign is
# compared by default; pass --prior-campaign DIR (each with config.json + cases.json) to add some.
TRAINING_BANK = ROOT/"work/channel_bank/manifest.json"
DEFAULT_WAVEFORM_EXCLUSIONS = (ROOT/"work/training_waveforms/manifest.json",)
PRIOR_CAMPAIGNS = ()


def source_hashes():
    # Keys are repository-relative file names (the same names declared_input_files() re-binds).
    names = ("1_dataset_generation/system_iq/prepare_tgnb_system_assets.py",
             "1_dataset_generation/system_iq/tgnb_system_stimuli.py",
             "1_dataset_generation/data_generation/generate_channel_bank.py",
             "1_dataset_generation/matlab/tgnb_channel_bank.m",
             "1_dataset_generation/data_generation/generate_waveforms.py",
             "1_dataset_generation/matlab/system_waveforms.m",
             "2_training/paper_experiments/system_stimuli.py", "2_training/paper_experiments/data.py")
    return {name:file_sha256(ROOT/name) for name in names}


def _load(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def system_bank(out, *, seed_start=340000001, count=300, matlab=None):
    matlab = _paths.resolve_matlab(matlab)
    out = Path(out).resolve()
    if out.exists(): raise FileExistsError(out)
    if count != 300 or seed_start < 0 or seed_start+count > 2**32:
        raise ValueError("Declared system bank requires exactly 300 valid seeds")
    out.mkdir(parents=True)
    identity = dict(schema_version=1, model="TGn-B", parameters=PARAMETERS,
        splits=[dict(name="system", count=count, seed_start=seed_start)], chunk_size=300,
        source_sha256=source_hashes())
    digest = hashlib.sha256(json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    request = dict(identity, out_dir=str(out), request_identity_sha256=digest)
    write_json(out/"request.json", request)
    quote = lambda s: str(s).replace("'", "''")
    expression = f"addpath('{quote(MATLAB_SOURCE.parent.as_posix())}'); tgnb_channel_bank('{quote((out/'request.json').as_posix())}');"
    with (out/"matlab.stdout.log").open("x", encoding="utf-8") as stdout, (out/"matlab.stderr.log").open("x", encoding="utf-8") as stderr:
        proc = subprocess.Popen([str(matlab), "-batch", expression], cwd=ROOT, stdout=stdout, stderr=stderr,
                                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform=="win32" else 0)
        write_json(out/"launch.json", dict(matlab_pid=proc.pid, started_unix_seconds=time.time()))
        if proc.wait(): raise RuntimeError("Official MATLAB bank generation failed; inspect retained logs")
    if source_hashes() != request["source_sha256"]:
        raise ValueError("Source changed during official bank generation")
    return package_bank(out, request)


def audit_independence(bank, records, *, training_bank=TRAINING_BANK,
                       waveform_exclusions=DEFAULT_WAVEFORM_EXCLUSIONS, prior_campaigns=PRIOR_CAMPAIGNS):
    """Compare actual seed/CIR/payload identities against prior frozen evidence."""
    new_seeds = set(map(int, bank["seeds"]))
    new_fingerprints = {_fingerprint(h) for h in bank["cirs"]}
    new_psdus = {hashlib.sha256(bytes.fromhex(r["psdu_hex"])).hexdigest() for r in records}
    new_ids = {r["packet_id"] for r in records}
    if len(new_psdus) != 300 or len(new_ids) != 300:
        raise ValueError("New system payloads/identities must be unique")
    evidence, compared = {}, {}
    tp = Path(training_bank).resolve(); tm = _load(tp)
    data = tp.parent/tm["data_file"]
    if tm.get("status") != "completed" or file_sha256(data) != tm["data_sha256"]:
        raise ValueError("Training-bank exclusion evidence incomplete or altered")
    evidence[str(tp)] = file_sha256(tp); evidence[str(data)] = tm["data_sha256"]
    with np.load(data, allow_pickle=False) as f:
        for split in ("train", "val", "test"):
            seeds, cirs = f["seed_"+split], f["cir_"+split]
            if new_seeds.intersection(map(int,seeds)):
                raise ValueError("System MATLAB seeds overlap training/validation/test bank")
            if any(_fingerprint(h) in new_fingerprints for h in cirs):
                raise ValueError("System CIR overlaps a training/validation/test realization")
            compared["tgnb_"+split+"_channels"] = len(cirs)
    waveform_paths = {Path(p).resolve() for p in waveform_exclusions}
    for directory in prior_campaigns:
        directory = Path(directory).resolve(); cfg = _load(directory/"config.json")
        if cfg.get("seed") == 20261010:
            raise ValueError("System noise seed was already used by a preserved campaign")
        waveform_paths.add(Path(cfg["waveform_manifest"]).resolve())
        evidence[str(directory/"config.json")] = file_sha256(directory/"config.json")
        cases_file = directory/"cases.json"; cases = _load(cases_file)
        if file_sha256(cases_file) != cfg["cases_sha256"]:
            raise ValueError("Preserved campaign case index changed")
        evidence[str(cases_file)] = file_sha256(cases_file)
        prior_channels = set()
        for c in cases:
            mp = Path(c["manifest"])
            if file_sha256(mp) != c["manifest_sha256"]:
                raise ValueError("Prior case manifest changed")
            evidence[str(mp)] = c["manifest_sha256"]
            prior_channels.update(p["channel_fingerprint"] for p in _load(mp)["packets"])
        if new_fingerprints & prior_channels:
            raise ValueError("System CIR overlaps a preserved receiver test channel")
        compared[directory.name+"_channels"] = len(prior_channels)
    for path in sorted(waveform_paths):
        m = _load(path)
        if m.get("status") != "completed": raise ValueError("Prior waveform evidence incomplete")
        old = m["packets"]
        old_psdus = {hashlib.sha256(bytes.fromhex(r["psdu_hex"])).hexdigest() for r in old}
        if new_psdus & old_psdus or new_ids & {r["packet_id"] for r in old}:
            raise ValueError("System payload or packet identity overlaps an earlier exposure")
        evidence[str(path)] = file_sha256(path)
        compared[str(path)] = len(old)
    return dict(passed=True, selected_by_receiver=False, compared=compared, evidence_sha256=evidence,
                system_seeds=300, system_payloads=300, unique_channels=300,
                system_packet_index_ranges=[[0,99],[100,199],[200,299]],
                scope="Fresh official TGn bank disjoint from all V3 candidate splits and preserved system CIRs; fresh PSDUs disjoint from V3/V2 waveform libraries and preserved receiver tests")


def validate_full_packet_filter(out, bank, records, matlab):
    """Independent actual-packet official MATLAB versus Python convolution."""
    from scipy.io import savemat, loadmat
    out=Path(out);out.mkdir(parents=True,exist_ok=False)
    indices=[0,149,299]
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


def prepare_assets(out_dir, *, seed=20261010, channel_seed_start=340000001,
                   matlab=None, reference=DEFAULT_REFERENCE, training_bank=TRAINING_BANK,
                   waveform_exclusions=DEFAULT_WAVEFORM_EXCLUSIONS, prior_campaigns=PRIOR_CAMPAIGNS):
    matlab = _paths.resolve_matlab(matlab)
    for needed in (training_bank, *waveform_exclusions):
        if not Path(needed).is_file():
            raise FileNotFoundError("exclusion evidence missing: %s (generate steps 1-2 of "
                                    "1_dataset_generation/README.md first, or pass --training-bank / "
                                    "--waveform-exclusion)" % needed)
    out = Path(out_dir).resolve()
    if out.exists(): raise FileExistsError(out)
    if seed != 20261010 or channel_seed_start != 340000001:
        raise ValueError("Use the predeclared fresh experiment seeds")
    out.mkdir(parents=True)
    sources = source_hashes()
    plan = dict(schema_version=1, packet_count=300, stage_size=100, stages=3, batch_size=10,
                snrs=list(SNRS), seed=seed, matlab_seed_start=channel_seed_start,
                mcs=7, psdu_bytes=128, payload_bytes=124, fcs_bytes=4, guard_interval="Long",
                channel_bandwidth="CBW20", aggregation=False, channel_model="TGn-B",
                source_sha256=sources, no_receiver_selection=True,
                scope="New independent system experiment; no old trials pooled and no BER/PER result generated during preparation")
    write_json(out/"plan.json", plan)
    request = [dict(packet_id=f"tgn_b_mcs7_system300_{i:04d}", mcs=7, payload_length=124) for i in range(300)]
    wf = generate_waveforms(out/"waveforms", seed=seed, packets=request, matlab=matlab, reference=reference)
    print("TGNB_ASSETS waveforms completed", flush=True)
    system_bank(out/"channel_bank", seed_start=channel_seed_start, matlab=matlab)
    bank = load_channel_bank(out/"channel_bank/manifest.json")
    records = []
    for r in wf["packets"]:
        index = int(r["packet_id"].rsplit("_",1)[1])
        truth = packet_truth(request[index], seed)
        if any(r[k] != truth[k] for k in ("payload_hex","psdu_hex","psdu_sha256","mcs")):
            raise ValueError("Fresh waveform payload differs from seeded request")
        p = Path(r["iq_file"]); p = p if p.is_absolute() else out/"waveforms"/p
        if file_sha256(p) != wf["artifacts"][p.name]: raise ValueError("Waveform hash changed")
        records.append(dict(r, iq_file=str(p.resolve()), iq_sha256=file_sha256(p), packet_index=index, stage=1+index//100))
    records.sort(key=lambda r:r["packet_index"])
    if [r["packet_index"] for r in records] != list(range(300)):
        raise ValueError("Incomplete system packet identity set")
    write_json(out/"waveform_records.json", records)
    audit = audit_independence(bank, records, training_bank=training_bank,
                               waveform_exclusions=waveform_exclusions, prior_campaigns=prior_campaigns)
    write_json(out/"independence_audit.json", audit)
    full_filter=validate_full_packet_filter(out/"official_packet_filter",bank,records,matlab)
    print("TGNB_ASSETS official bank and independence audit passed", flush=True)
    cases = []
    for stage in (1,2,3):
        for snr in SNRS:
            for first in range((stage-1)*100, stage*100, 10):
                indices = list(range(first,first+10))
                case_id=f"stage{stage:02d}_tgn_b_mcs7_snr{snr:g}_b{first//10:03d}"
                directory=out/"stimuli"/case_id
                m=build_case(directory, waveform_records=[records[i] for i in indices], snr_db=snr,
                             channel_seed=seed, packet_indices=indices, channel_bank=bank)
                cases.append(dict(case_id=case_id,stage=stage,mcs=7,scenario=SCENARIO,snr_db=float(snr),
                    stimulus=m["stimulus_file"],stimulus_sha256=m["stimulus_sha256"],
                    manifest=str(directory/"packet_manifest.json"),manifest_sha256=file_sha256(directory/"packet_manifest.json"),
                    packet_count=10,packet_indices=indices,stride_samples=m["stride_samples"],clipped_components=m["clipped_components"]))
            print(f"TGNB_ASSETS stage={stage} SNR={snr} cases={len(cases)}/330",flush=True)
    write_json(out/"cases.json", cases)
    if source_hashes()!=sources: raise ValueError("Preparation source changed during asset generation")
    # All frozen input files are explicit, excluding mutable process state.
    artifacts={p.relative_to(out).as_posix():file_sha256(p) for p in sorted(out.rglob("*")) if p.is_file()}
    result=dict(plan,status="completed",test_fixture=False,scenario=SCENARIO,profile="tgn_b_nlos",
        waveform_manifest=str(out/"waveforms/manifest.json"),waveform_manifest_sha256=file_sha256(out/"waveforms/manifest.json"),
        channel_bank=str(out/"channel_bank/manifest.json"),channel_bank_sha256=bank["manifest_sha256"],
        channel_bank_data_sha256=bank["data_sha256"],cases_file="cases.json",cases_sha256=file_sha256(out/"cases.json"),
        waveform_count=300,case_count=330,packet_snr_inputs=3300,method_count=None,
        independence_audit="independence_audit.json",independence_passed=True,
        official_full_packet_filter_audit="official_packet_filter/audit.json",official_filter_passed=full_filter["passed"],
        clipped_components=sum(c["clipped_components"] for c in cases),
        clipped_case_count=sum(c["clipped_components"]>0 for c in cases),artifacts_sha256=artifacts)
    write_json(out/"manifest.json",result)
    print(json.dumps({k:result[k] for k in ("status","waveform_count","case_count","packet_snr_inputs","clipped_case_count")}),flush=True)
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out",required=True)
    p.add_argument("--matlab",default=None,help="MATLAB install directory or matlab.exe (default: $MATLAB / PATH, see tools/repo_root.py)")
    p.add_argument("--reference",default=str(DEFAULT_REFERENCE))
    p.add_argument("--training-bank",default=str(TRAINING_BANK),
                   help="manifest.json of the TGn-B training channel bank (step 2 of 1_dataset_generation/README.md)")
    p.add_argument("--waveform-exclusion",action="append",default=None,metavar="MANIFEST",
                   help="waveform manifest whose PSDUs/ids must not recur (repeatable; default: work/training_waveforms)")
    p.add_argument("--prior-campaign",action="append",default=None,metavar="DIR",
                   help="earlier system campaign directory (config.json, cases.json) to exclude (repeatable; default: none)")
    a=p.parse_args()
    try:
        a.matlab=_paths.resolve_matlab(a.matlab)
    except RuntimeError as exc:
        p.error(str(exc))
    prepare_assets(a.out,matlab=a.matlab,reference=a.reference,training_bank=a.training_bank,
                   waveform_exclusions=tuple(a.waveform_exclusion or DEFAULT_WAVEFORM_EXCLUSIONS),
                   prior_campaigns=tuple(a.prior_campaign or PRIOR_CAMPAIGNS))


if __name__=="__main__":main()
