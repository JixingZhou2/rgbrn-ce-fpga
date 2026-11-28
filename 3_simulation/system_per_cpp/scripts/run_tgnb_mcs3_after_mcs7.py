"""One-shot dependency queue: verify the authorized MCS7 200, then launch MCS3.

Preparation and real receiver preflight are executed only after the old bounded
runner exits. No timer may duplicate the work. Failure/pauses need review.
"""
from __future__ import annotations
import argparse
from pathlib import Path
import subprocess
import sys
import time
import traceback

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from scripts.prepare_tgnb_receiver_training import atomic,load,sha,stamp
from scripts.run_tgnb_receiver_training import runner_lock,process_identity


def stopped(folder):
    return any((folder/name).exists() for name in ('PAUSE_REQUESTED','CANCEL_REQUESTED','CANCELLED_BY_USER.json'))


def verify_files(mapping):
    for path,digest in mapping.items():
        if sha(path)!=digest: raise ValueError('Queued frozen file changed: '+path)


def protect_old(parent,handoff):
    paths={parent/'config.json',parent/'campaign_progress.json',parent/'CANCELLED_BY_USER.json',
           handoff/'request.json',handoff/'completion.json',handoff/'final_200_audit.json'}
    for number in (1,2):
        stage=parent/'stages'/f'stage{number:02d}'
        paths.update(p for p in stage.rglob('*') if p.is_file())
        record=load(stage/'stage_completion.json')
        paths.update(Path(p) for p in record['artifacts_sha256'])
        for job in (stage/'job_results').glob('*.json'):
            raw=Path(load(job)['raw_case_json'])
            # Each saved case directory contains raw logs, truth binding, guard
            # receipts and command records; never include mutable backend work.
            paths.update(p for p in raw.parent.rglob('*') if p.is_file())
    return sorted(paths)


def execute(handoff):
    handoff=Path(handoff).resolve()
    plan=load(handoff/'queue_request.json')
    parent=Path(plan['mcs7_parent']).resolve(); target=Path(plan['mcs3_run']).resolve()
    with runner_lock(handoff):
        identity=process_identity();atomic(handoff/'queue_identity.json',identity)
        if (handoff/'queue_progress.json').exists():
            raise ValueError('Queue has already run; inspect its state before any explicit recovery')
        def update(status,phase,**extra):
            atomic(handoff/'queue_progress.json',dict(status=status,phase=phase,updated_utc=stamp(),**identity,**extra))
        def obey_pause():
            if stopped(handoff) or (target.exists() and stopped(target)):
                update('paused','user_control');return True
            return False
        try:
            verify_files(plan['source_sha256'])
            verify_files(plan['input_sha256'])
            update('waiting','mcs7_200_completion')
            receipt_deadline=None
            while not (handoff/'completion.json').is_file():
                if obey_pause():return 75
                progress=load(parent/'campaign_progress.json')
                if progress['status'] in ('failed','cancelled','interrupted','paused'):
                    # The bounded owner publishes terminal progress immediately
                    # before its final receipt while holding the same OS lock.
                    if progress['status']=='cancelled' and progress.get('stage')=='authorized_200_scope_completed':
                        receipt_deadline=receipt_deadline or time.monotonic()+60
                        if time.monotonic()>receipt_deadline:raise ValueError('Final MCS7 receipt was not published')
                    else:raise ValueError('MCS7 bounded run halted before authorized 200 completion: '+progress['status'])
                time.sleep(20)
            # Receipt can be written just before the bounded runner returns.
            # Probe its campaign OS lock, never infer exit from a leftover file.
            acquired=False
            for _ in range(30):
                if obey_pause():return 75
                try:
                    with runner_lock(parent): acquired=True
                except RuntimeError:time.sleep(2)
                if acquired:break
            if not acquired:raise ValueError('MCS7 runner still holds its OS lock')
            completion=load(handoff/'completion.json')
            if (completion.get('status')!='completed_authorized_200_scope' or completion.get('passed') is not True
                or completion.get('completed_jobs')!=660 or completion.get('completed_packet_trials')!=6600
                or completion.get('stage3_executed') is not False
                or sha(handoff/'request.json')!=completion['request_sha256']
                or sha(handoff/'final_200_audit.json')!=completion['final_audit_sha256']
                or sha(parent/'stages'/'stage02'/'stage_completion.json')!=completion['stage_completion_sha256']
                or sha(completion['report_manifest'])!=completion['report_manifest_sha256']):
                raise ValueError('MCS7 final scope receipt does not bind its evidence')
            terminal=load(parent/'campaign_progress.json');cancel=load(parent/'CANCELLED_BY_USER.json')
            if (terminal['status']!='cancelled' or terminal.get('stage')!='authorized_200_scope_completed'
                or cancel.get('authorized_jobs')!=660 or cancel.get('authorized_trials')!=6600
                or cancel.get('cancelled_stages')!=[3]):
                raise ValueError('MCS7 terminal scope/cancellation differs from the explicit user request')
            from scripts.verify_tgnb_system_campaign import verify_campaign
            from scripts.run_tgnb_system_campaign import verify_completion
            update('running','verify_mcs7_200')
            audit=verify_campaign(parent,through_stage=2,allow_partial=False)
            verify_completion(parent,parent/'stages'/'stage01')
            verify_completion(parent,parent/'stages'/'stage02')
            if any((parent/'stages'/'stage03'/'job_results').glob('*.json')):
                raise ValueError('MCS7 stage 3 unexpectedly executed')
            atomic(handoff/'queue_mcs7_200_audit.json',audit)
            if obey_pause():return 75
            if target.exists():raise FileExistsError('Do not overwrite or duplicate a prepared MCS3 run: '+str(target))
            protected=protect_old(parent,handoff)
            atomic(handoff/'mcs7_preservation_for_mcs3.json',{str(p):sha(p) for p in protected})
            verify_files(plan['source_sha256']);verify_files(plan['input_sha256'])
            from scripts.prepare_tgnb_mcs3_system_campaign import prepare_tgnb_mcs3_system_campaign,validate_recipe
            update('running','prepare_mcs3',preserved_files=len(protected))
            cfg=prepare_tgnb_mcs3_system_campaign(target,waveform_manifest=plan['waveform_manifest'],
                channel_bank=plan['channel_bank'],method_specs=load(plan['method_specs']),
                cases_manifest=plan['cases_manifest'],seed=20261011,preserved_paths=protected)
            validate_recipe(target)
            atomic(handoff/'mcs3_prepared.json',dict(config_sha256=sha(target/'config.json'),budget=cfg['budget']))
            if obey_pause():return 75
            update('running','mcs3_receiver_preflight')
            args=[sys.executable,'-X','utf8','-B','-u',str(ROOT/'scripts/validate_tgnb_mcs3_system_launch.py'),
                  'preflight','--run-dir',str(target)]
            with (handoff/'preflight_stdout.log').open('x',encoding='utf-8') as stdout, \
                 (handoff/'preflight_stderr.log').open('x',encoding='utf-8') as stderr:
                child=subprocess.Popen(args,cwd=ROOT,stdout=stdout,stderr=stderr)
                atomic(handoff/'preflight_process.json',dict(pid=child.pid,started_utc=stamp(),command=args))
                while child.poll() is None:
                    if stopped(handoff):
                        markers=['PAUSE_REQUESTED']
                        if (handoff/'CANCEL_REQUESTED').exists() or (handoff/'CANCELLED_BY_USER.json').exists():
                            markers.append('CANCEL_REQUESTED')
                        for name in markers:
                            try:
                                with (target/name).open('x',encoding='utf-8') as marker:
                                    marker.write('Forwarded explicit handoff stop request '+stamp()+'\n')
                            except FileExistsError:pass
                    time.sleep(1)
                result=child.returncode
            atomic(handoff/'preflight_exit.json',dict(exit_code=result,finished_utc=stamp()))
            if obey_pause():return 75
            if result:raise RuntimeError('MCS3 real receiver preflight failed; retain evidence and do not start')
            from scripts.validate_tgnb_mcs3_system_launch import validate_launch
            acceptance=validate_launch(target)
            if acceptance.get('passed') is not True:raise ValueError('MCS3 acceptance did not pass')
            validate_recipe(target)
            from scripts.verify_tgnb_mcs3_system_campaign import verify_campaign as verify_mcs3
            startup=verify_mcs3(target,allow_partial=True)
            atomic(target/'startup_audit.json',startup)
            if startup.get('passed') is not True or startup.get('completed_jobs')!=0:
                raise ValueError('New MCS3 run must start at zero verified formal jobs')
            if obey_pause():return 75
            update('running','launch_mcs3')
            args=['powershell.exe','-NoProfile','-ExecutionPolicy','Bypass','-File',
                  str(ROOT/'scripts/control_tgnb_mcs3_system_campaign.ps1'),'-Action','Start','-RunDir',str(target)]
            result=subprocess.run(args,cwd=ROOT,capture_output=True,text=True)
            atomic(handoff/'controller_start_result.json',dict(exit_code=result.returncode,stdout=result.stdout,stderr=result.stderr))
            if result.returncode:raise RuntimeError('MCS3 controller refused Start')
            launch=load(target/'launch.json')
            atomic(handoff/'mcs3_launch_receipt.json',dict(launch=launch,launch_sha256=sha(target/'launch.json'),
                config_sha256=sha(target/'config.json'),acceptance=acceptance,recorded_utc=stamp()))
            update('completed','mcs3_launched',mcs3_pid=launch['pid'],mcs3_run_dir=str(target))
            return 0
        except BaseException as exc:
            update('blocked','review_required',error=str(exc),traceback=traceback.format_exc())
            raise


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--handoff-dir',required=True)
    raise SystemExit(execute(parser.parse_args().handoff_dir))
