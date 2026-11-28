"""Resumable full-receiver error-rate campaign; isolated snapshots, immutable trials."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import sys
import threading
import time
import traceback
import uuid

ROOT=Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:sys.path.insert(0,str(ROOT))
if str(ROOT/'scripts') not in sys.path:sys.path.insert(0,str(ROOT/'scripts'))
from paper_experiments.data import PROFILES, file_sha256
from paper_experiments.system_stimuli import build_case
import system_error_rate_backend as backend

METHODS={'ls':0,'original_openwifi':-1,'binary_cpp':1}
METHOD_MODES={**METHODS,'ls_smooth':3}
DEFAULT_WEIGHTS=ROOT/'results/iscas2027_full_20261002/cpp_reference/reference_check_dyjbst2e/checkpoint_weights.h'
DEFAULT_CHECKPOINT=ROOT/'results/iscas2027_full_20261002/suite/models/binary_pc_s1/best.pt'


def utc():return datetime.now(timezone.utc).isoformat()


def save(path,obj):
    path=Path(path)
    temp=path.with_name(path.name+'.tmp')
    temp.write_text(json.dumps(obj,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    temp.replace(path)


def load(path):return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def campaign_methods(config):
    """Read explicit estimator identities; never relabel a historical mode."""
    methods=config.get('methods')
    if not isinstance(methods,dict) or not methods:
        raise RuntimeError('Campaign must declare its estimator methods')
    for method,mode in methods.items():
        if method not in METHOD_MODES or type(mode) is not int or mode!=METHOD_MODES[method]:
            raise RuntimeError('Campaign estimator identity/mode mismatch: '+str(method))
    return methods


def pause_token(path):
    """Identify the pause request that existed when Resume was requested."""
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except FileNotFoundError:
        return 'absent'


def request_pause(path):
    """Publish a fresh complete marker atomically, even if already paused."""
    path=Path(path)
    temporary=path.with_name('.'+path.name+'.write.'+uuid.uuid4().hex)
    try:
        with temporary.open('x',encoding='ascii') as stream:
            stream.write(utc()+' '+uuid.uuid4().hex+'\n')
        # A short-lived Windows reader may temporarily deny replacement.
        for attempt in range(50):
            try:
                os.replace(temporary,path)
                return
            except PermissionError:
                if attempt==49:raise
                time.sleep(.01)
    finally:
        temporary.unlink(missing_ok=True)


def clear_resumed_pause(path, token):
    """Consume only the originally observed request, preserving every new Pause.

    Rename claims one marker atomically. Only that private claim is hashed and
    deleted: a new marker at the public path can never be deleted by this call.
    A mismatched claim is restored by exclusive creation unless a still newer
    request already occupies the public path. On restoration failure the claim
    is retained and the exception stops the runner before any worker starts.
    """
    path=Path(path)
    if token=='absent':return 'no_old_request_to_clear'
    claim=path.with_name('.'+path.name+'.claim.'+uuid.uuid4().hex)
    try:
        path.rename(claim)
    except FileNotFoundError:
        return 'old_request_already_absent'
    content=claim.read_bytes()
    if hashlib.sha256(content).hexdigest()==token:
        claim.unlink()
        return 'old_request_cleared'
    try:
        with path.open('xb') as stream:
            stream.write(content)
    except FileExistsError:
        pass  # Never overwrite the newer request that won the race.
    claim.unlink()
    return 'new_request_preserved'


def request_packets(out,*,seed=20261005,mcsl=(7,),count=120,payload_length=124):
    from generate_system_waveforms import generate_waveforms,resolve_matlab
    records=[dict(packet_id=f'{scenario}_mcs{mcs}_{i:04d}',mcs=mcs,payload_length=payload_length)
             for mcs in mcsl for scenario in ('awgn','six_profile_mix') for i in range(count)]
    return generate_waveforms(out,seed=seed,packets=records,matlab=resolve_matlab())


def prepare(out,*,waveforms,checkpoint,weights,snrs,packet_count=120,batch_size=12,seed=20261005):
    out=Path(out).resolve()
    if out.exists():raise FileExistsError('New campaign directory required')
    if packet_count<=0 or batch_size<=0 or packet_count%6 or batch_size%6 or packet_count%batch_size:
        raise ValueError('Counts must preserve complete balanced six-profile batches')
    snrs=[float(s) for s in snrs]
    if not snrs or len(set(snrs))!=len(snrs) or any(not math.isfinite(s) for s in snrs):
        raise ValueError('SNR list must contain unique finite levels')
    wf=load(waveforms)
    if wf['status']!='completed':raise ValueError('Waveform generation is incomplete')
    for rec in wf['packets']:
        if not Path(rec['iq_file']).is_absolute():
            rec['iq_file']=str((Path(waveforms).resolve().parent/rec['iq_file']).resolve())
        recorded_hash=wf.get('artifacts',{}).get(Path(rec['iq_file']).name)
        if not recorded_hash or file_sha256(rec['iq_file'])!=recorded_hash:
            raise ValueError('Waveform source differs from generation manifest: '+rec['iq_file'])
    from paper_experiments.export_cpp import verify_export
    binding=verify_export(weights,checkpoint)
    out.mkdir(parents=True)
    groups={}
    for rec in wf['packets']:
        if not rec['packet_id'].startswith(('six_profile_mix_','awgn_')):
            raise ValueError('Waveform packet_id must explicitly identify awgn_ or six_profile_mix_')
        key=(int(rec['mcs']),'six_profile_mix' if rec['packet_id'].startswith('six_profile_mix_') else 'awgn')
        groups.setdefault(key,[]).append(rec)
    if not groups or any(len(v)!=packet_count for v in groups.values()):
        raise ValueError('Expected the predeclared packet count in every scenario/MCS group')
    for key in groups:groups[key].sort(key=lambda r:r['packet_id'])
    source_files=['scripts/run_system_error_rate.py','scripts/system_error_rate_backend.py',
                  'scripts/generate_system_waveforms.py','paper_experiments/system_stimuli.py',
                  'paper_experiments/system_waveforms.m','paper_experiments/system_error_metrics.py',
                  'paper_experiments/data.py','paper_experiments/models.py','paper_experiments/export_cpp.py']
    source_hashes={p:file_sha256(ROOT/p) for p in source_files}
    snapshot_hashes={}
    for p,h in source_hashes.items():
        target=out/'source_snapshot'/p
        target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(ROOT/p,target)
        if file_sha256(target)!=h:
            raise RuntimeError('Source changed while creating archive: '+p)
        snapshot_hashes[p]=h
    config=dict(schema_version=1,created_utc=utc(),seed=seed,snrs=snrs,
                methods=METHODS,packets_per_snr_per_scenario=packet_count,batch_size=batch_size,
                waveform_manifest=str(Path(waveforms).resolve()),waveform_manifest_sha256=file_sha256(waveforms),
                checkpoint=str(Path(checkpoint).resolve()),checkpoint_sha256=file_sha256(checkpoint),
                weights=str(Path(weights).resolve()),weights_sha256=file_sha256(weights),weight_binding=binding,
                profiles=list(PROFILES),isolated_packet_trials=True,receiver_reset_samples=20,
                receiver='Existing openOFDM complete receive chain with native original CE or C++ CE substitution; functional simulation, not hardware measurement',
                equal_information='LS and BNN retain two legacy LTF observations; Original openwifi CE uses native HT-LTF re-estimation and native smoothing. System baselines have different training observations, not a same-observation algorithm ablation.',
                source_sha256=source_hashes,source_snapshot_sha256=snapshot_hashes,
                snr_definition='Received active-packet time-domain SNR; different reference plane from standalone NMSE study',
                scenarios=[dict(mcs=mcs,scenario=scenario,count=len(recs)) for (mcs,scenario),recs in groups.items()])
    save(out/'config.json',config)
    save(out/'campaign_progress.json',dict(status='preparing',created_utc=utc(),updated_utc=utc(),completed_jobs=0))
    cases=[]
    for snr in snrs:
        for (mcs,scenario),recs in sorted(groups.items()):
            for start in range(0,packet_count,batch_size):
                key=f'{scenario}_mcs{mcs}_snr{snr:g}_b{start//batch_size:03d}'.replace('.','p').replace('-','m')
                case_out=out/'stimuli'/key
                manifest=build_case(case_out,waveform_records=recs[start:start+batch_size],snr_db=snr,
                    channel_seed=seed,packet_indices=list(range(start,start+batch_size)),scenario=scenario)
                cases.append(dict(case_id=key,mcs=mcs,scenario=scenario,snr_db=snr,
                    stimulus=manifest['stimulus_file'],stimulus_sha256=manifest['stimulus_sha256'],
                    manifest=str(case_out/'packet_manifest.json'),manifest_sha256=file_sha256(case_out/'packet_manifest.json'),
                    packet_count=batch_size,stride_samples=manifest['stride_samples']))
    save(out/'cases.json',cases)
    config['cases_sha256']=file_sha256(out/'cases.json')
    save(out/'config.json',config)
    save(out/'campaign_progress.json',dict(status='ready',updated_utc=utc(),completed_jobs=0,
         total_jobs=len(cases)*len(METHODS),total_packet_trials=len(cases)*batch_size*len(METHODS)))
    return config


def _verify_raw_case(raw, raw_path, case, mode, config, worker_dir):
    """Bind a recovered raw result to the exact mode, weights and packet input."""
    raw_path=Path(raw_path).resolve()
    output=Path(raw['output_dir']).resolve()
    allowed=(Path(worker_dir)/'cases').resolve()
    if output!=raw_path.parent or not output.is_relative_to(allowed):
        raise RuntimeError('Raw case directory is outside its assigned worker')
    if raw.get('status')!='completed' or raw.get('stimulus_sha256')!=case['stimulus_sha256'] or raw.get('mode')!=mode:
        raise RuntimeError('Raw case stimulus/mode/completion binding mismatch')
    if raw.get('weights',{}).get('source_sha256')!=config['weights_sha256']:
        raise RuntimeError('Raw case weights differ from frozen campaign')
    if raw.get('packet_stride_samples')!=case['stride_samples'] or not raw.get('isolated_packet_trials'):
        raise RuntimeError('Raw case receiver isolation differs from packet manifest')
    if file_sha256(output/'stimulus.txt')!=case['stimulus_sha256']:
        raise RuntimeError('Saved raw stimulus changed')
    estimator='original_openwifi' if mode==-1 else 'cpp'
    if raw.get('estimator','cpp')!=estimator:
        raise RuntimeError('Raw estimator provenance differs from campaign method')
    if mode==-1:
        configuration=raw.get('configuration',{})
        if configuration.get('CE_EN')!=0 or configuration.get('HT_KEEP')!=0:
            raise RuntimeError('Original openwifi must use native CE and HT-LTF update')
        if (configuration.get('dpi_linked') is not False or
                configuration.get('force_ht_smoothing')!=1 or configuration.get('disable_all_smoothing')!=0):
            raise RuntimeError('Original openwifi native receiver configuration differs')
        if raw.get('weights_used') is not False or raw.get('weights',{}).get('used') is not False:
            raise RuntimeError('Original openwifi must not use C++ network weights')
        events=raw.get('native_ce_events',{})
        event_log=Path(events.get('log','')).resolve()
        if event_log!=output/'simulate.console.log' or file_sha256(event_log)!=events.get('log_sha256'):
            raise RuntimeError('Original openwifi native CE event log changed')
    required=set(backend.KEEP)-(set(backend.CPP_ONLY_DUMPS) if mode==-1 else set())
    if required-set(raw.get('dumps',{})):
        raise RuntimeError('Raw case is missing required receiver observations')
    for name,record in raw['dumps'].items():
        path=Path(record['path']).resolve()
        if path!=output/name or file_sha256(path)!=record['sha256']:
            raise RuntimeError('Raw receiver observation changed: '+name)


def run(out,*,resume=False,case_timeout=7200,resume_pause_sha256=None):
    out=Path(out).resolve()
    pause=out/'PAUSE_REQUESTED'
    # Capture before imports, provenance checks or recovery work. A controller
    # can pass an earlier token captured before process startup/validation.
    token=pause_token(pause) if resume_pause_sha256 is None else str(resume_pause_sha256).lower()
    if token!='absent' and (len(token)!=64 or any(c not in '0123456789abcdef' for c in token)):
        raise ValueError('resume_pause_sha256 must be a SHA256 hex digest or absent')
    if resume_pause_sha256 is not None and not resume:
        raise ValueError('resume_pause_sha256 requires explicit resume=True')
    from paper_experiments.system_error_metrics import analyze_case
    config=load(out/'config.json'); cases=load(out/'cases.json')
    methods=campaign_methods(config)
    previous=load(out/'campaign_progress.json')
    if (pause.exists() or previous['status']=='paused') and not resume:
        raise RuntimeError('Paused; resume must be explicitly requested')
    if previous['status'] not in ('ready','completed') and not resume:
        raise RuntimeError('Interrupted or failed campaign requires explicit --resume')
    if file_sha256(out/'cases.json')!=config.get('cases_sha256'):
        raise RuntimeError('Frozen case list differs')
    if file_sha256(config['waveform_manifest'])!=config['waveform_manifest_sha256']:
        raise RuntimeError('Original waveform manifest differs')
    for p,h in config['source_sha256'].items():
        if file_sha256(ROOT/p)!=h:raise RuntimeError('Frozen campaign source differs: '+p)
        if file_sha256(out/'source_snapshot'/p)!=config['source_snapshot_sha256'][p]:
            raise RuntimeError('Archived campaign source differs: '+p)
    if file_sha256(config['checkpoint'])!=config['checkpoint_sha256'] or file_sha256(config['weights'])!=config['weights_sha256']:
        raise RuntimeError('Checkpoint/weights changed')
    lock=out/'.runner.lock'
    try:fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY)
    except FileExistsError:raise RuntimeError('Runner lock exists; verify old parent and child processes have exited before recovering')
    os.write(fd,json.dumps(dict(pid=os.getpid(),started_utc=utc())).encode());os.close(fd)
    report_dir=out/'job_results';report_dir.mkdir(exist_ok=True)
    mutex=threading.Lock();abort=threading.Event();active={};failures=[]
    began=time.monotonic()
    expected={f'{method}__{c["case_id"]}' for method in methods for c in cases}
    verified_completed={}

    def completed():
        return list(verified_completed.values())

    def verify_inputs_and_recovered_results():
        unexpected={p.stem for p in report_dir.glob('*.json')}-expected
        if unexpected:
            raise RuntimeError('Unexpected estimator/case results must be archived before Resume: '+', '.join(sorted(unexpected)))
        for c in cases:
            if file_sha256(c['stimulus'])!=c['stimulus_sha256'] or file_sha256(c['manifest'])!=c['manifest_sha256']:
                raise RuntimeError('Trial stimulus or manifest changed: '+c['case_id'])
            for method,mode in methods.items():
                job=f'{method}__{c["case_id"]}'
                path=report_dir/(job+'.json')
                if not path.exists():continue
                result=load(path)
                if result.get('status')!='completed':continue
                expected_fields=dict(method=method,mode=mode,case_id=c['case_id'],snr_db=c['snr_db'],
                    scenario=c['scenario'],mcs=c['mcs'],packet_count=c['packet_count'],
                    packet_manifest=c['manifest'],packet_manifest_sha256=c['manifest_sha256'])
                if any(result.get(key)!=value for key,value in expected_fields.items()):
                    raise RuntimeError('Completed job configuration binding differs: '+job)
                raw_path=Path(result['raw_case_json'])
                if file_sha256(raw_path)!=result['raw_case_sha256']:
                    raise RuntimeError('Completed job raw manifest changed: '+job)
                raw=load(raw_path)
                _verify_raw_case(raw,raw_path,c,mode,config,out/'backends'/method)
                recalculated=analyze_case(raw['output_dir'],load(c['manifest']),bootstrap_replicates=0)
                if recalculated!=result['metrics']:
                    raise RuntimeError('Completed metrics disagree with bound raw observations: '+job)
                verified_completed[job]=result

    def update(status='running'):
        done=completed()
        sec=sum(r.get('wall_seconds',0) for r in done)
        n=sum(r['packet_count'] for r in done)
        # The native worker may have more jobs left after a baseline revision.
        # Estimate the slowest remaining worker instead of equalizing its backlog.
        eta=max((sum(r.get('wall_seconds',0) for r in done if r['method']==m) /
                 max(1,sum(r['method']==m for r in done)) *
                 (len(cases)-sum(r['method']==m for r in done))
                 if any(r['method']==m for r in done) else
                 sec/max(1,len(done))*len(cases)) for m in methods) if n else None
        save(out/'campaign_progress.json',dict(status=status,updated_utc=utc(),pid=os.getpid(),
             completed_jobs=len(done),total_jobs=len(expected),completed_packet_trials=n,
             total_packet_trials=len(expected)*config['batch_size'],active=active.copy(),failures=failures[:],
             estimated_remaining_seconds=eta,elapsed_current_session_seconds=time.monotonic()-began,
             scope='Full receiver simulation; payload BER is conditional on received bits; PER includes every transmitted trial'))

    def worker(method,mode):
        worker_dir=out/'backends'/method
        try:
            if pause.exists() or abort.is_set():return
            with mutex:active[method]='prepare / compile';update()
            estimator='original_openwifi' if mode==-1 else 'cpp'
            if not (worker_dir/'backend.json').exists():
                backend.prepare_backend(worker_dir,weights_header=config['weights'],estimator=estimator)
            snapshot=load(worker_dir/'backend.json')
            if snapshot.get('estimator','cpp')!=estimator:
                raise RuntimeError('Backend estimator differs from campaign method')
            backend.compile_backend(worker_dir)
            for c in cases:
                job=f'{method}__{c["case_id"]}'
                result_path=report_dir/(job+'.json')
                if job in verified_completed:continue
                if pause.exists() or abort.is_set():break
                if file_sha256(c['stimulus'])!=c['stimulus_sha256'] or file_sha256(c['manifest'])!=c['manifest_sha256']:
                    raise RuntimeError('Trial stimulus or manifest changed: '+c['case_id'])
                with mutex:active[method]=c['case_id'];update()
                # A failed attempt remains intact. A resume creates a fresh
                # attempt; completed raw output is reused for report recovery.
                raw_candidates=sorted(p for p in (worker_dir/'cases').glob(c['case_id']+'__a*') if p.is_dir()) if (worker_dir/'cases').exists() else []
                successful=[load(p/'case.json') for p in raw_candidates if (p/'case.json').exists() and load(p/'case.json').get('status')=='completed']
                if successful:
                    raw=successful[-1]
                else:
                    attempt_number=max((int(p.name.rsplit('__a',1)[1]) for p in raw_candidates),default=0)+1
                    attempt=c['case_id']+f'__a{attempt_number:02d}'
                    raw=backend.run_case(worker_dir,stimulus=c['stimulus'],case_name=attempt,mode=mode,
                                         timeout_seconds=case_timeout,packet_stride_samples=c['stride_samples'])
                _verify_raw_case(raw,Path(raw['output_dir'])/'case.json',c,mode,config,worker_dir)
                metrics=analyze_case(raw['output_dir'],load(c['manifest']),bootstrap_replicates=0)
                result=dict(status='completed',method=method,mode=mode,case_id=c['case_id'],
                    snr_db=c['snr_db'],scenario=c['scenario'],mcs=c['mcs'],packet_count=c['packet_count'],
                    raw_case_json=str(Path(raw['output_dir'])/'case.json'),raw_case_sha256=file_sha256(Path(raw['output_dir'])/'case.json'),
                    packet_manifest=c['manifest'],packet_manifest_sha256=c['manifest_sha256'],
                    wall_seconds=raw['wall_seconds'],metrics=metrics)
                with mutex:
                    save(result_path,result);verified_completed[job]=result;update()
                    print(f'{utc()} {job}: completed',flush=True)
        except Exception as exc:
            abort.set()
            with mutex:
                failures.append(dict(method=method,error=str(exc),traceback=traceback.format_exc()))
                update('failed')
        finally:
            with mutex:active.pop(method,None)

    try:
        if resume:clear_resumed_pause(pause,token)
        verify_inputs_and_recovered_results()
        update()
        with ThreadPoolExecutor(max_workers=len(methods)) as pool:
            list(pool.map(lambda item:worker(*item),methods.items()))
        status='failed' if failures else 'paused' if pause.exists() else 'completed' if len(completed())==len(expected) else 'incomplete'
        update(status)
        return status
    finally:
        lock.unlink(missing_ok=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='action',required=True)
    p=sub.add_parser('waveforms');p.add_argument('--out',required=True);p.add_argument('--count',type=int,default=120)
    p.add_argument('--mcs',type=int,nargs='+',default=[7]);p.add_argument('--payload-length',type=int,default=124)
    p=sub.add_parser('prepare');p.add_argument('--run-dir',required=True);p.add_argument('--waveforms',required=True)
    p.add_argument('--checkpoint',default=str(DEFAULT_CHECKPOINT));p.add_argument('--weights',default=str(DEFAULT_WEIGHTS))
    p.add_argument('--snrs',type=float,nargs='+',default=[0,5,10,15,18,20,22,25,30,35,40]);p.add_argument('--count',type=int,default=120)
    p.add_argument('--batch-size',type=int,default=12)
    p=sub.add_parser('run');p.add_argument('--run-dir',required=True);p.add_argument('--resume',action='store_true')
    p.add_argument('--case-timeout',type=float,default=7200)
    p.add_argument('--resume-pause-sha256',help='pause token captured by Resume controller: SHA256 or absent')
    p=sub.add_parser('pause');p.add_argument('--run-dir',required=True)
    args=parser.parse_args()
    if args.action=='waveforms':request_packets(args.out,mcsl=args.mcs,count=args.count,payload_length=args.payload_length)
    elif args.action=='prepare':prepare(args.run_dir,waveforms=args.waveforms,checkpoint=args.checkpoint,weights=args.weights,snrs=args.snrs,packet_count=args.count,batch_size=args.batch_size)
    elif args.action=='pause':request_pause(Path(args.run_dir)/'PAUSE_REQUESTED')
    else:return 0 if run(args.run_dir,resume=args.resume,case_timeout=args.case_timeout,
                        resume_pause_sha256=args.resume_pause_sha256) in ('completed','paused') else 1
    return 0


if __name__=='__main__':raise SystemExit(main())
