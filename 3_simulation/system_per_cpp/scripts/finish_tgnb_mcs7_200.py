"""Honor the user's 200-packet stop without changing the frozen 300-packet recipe.

Only stages 1 and 2 can execute. The old parent ends cancelled with a separate
completed-authorized-scope record; it is never presented as a completed 300 run.
"""
from __future__ import annotations
import argparse
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import json
from pathlib import Path
import subprocess
import sys
import time
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.prepare_tgnb_receiver_training import atomic, load, sha, stamp
from scripts.run_tgnb_receiver_training import runner_lock, process_identity
from scripts import run_tgnb_system_campaign as original
from scripts.verify_tgnb_system_campaign import verify_campaign


@contextmanager
def control_lock(parent):
    """Match the original PowerShell controller's exclusive Windows handle."""
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
        wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    path = parent / 'control.lock'
    if path.is_symlink(): raise ValueError('Linked control lock')
    handle = kernel.CreateFileW(str(path), 0xC0000000, 0, None, 4, 0x80, None)
    if handle == wintypes.HANDLE(-1).value: raise ctypes.WinError(ctypes.get_last_error())
    try: yield
    finally: kernel.CloseHandle(handle)


def assert_idle(parent):
    # This is a read-only process check. A simulator with an ambiguous relative
    # command line blocks handoff rather than risking concurrent backend use.
    escaped = str(parent).replace("'", "''")
    command = "$r='" + escaped + "'; @(Get-CimInstance Win32_Process | Where-Object { " \
        "$_.Name -match '^(xsim|xsimk|xelab|xvlog|xvhdl|xsc)\\.exe$' -or " \
        "($_.ProcessId -ne " + str(__import__('os').getpid()) + " -and $_.Name -match '^(python|pythonw)\\.exe$' " \
        "-and $_.CommandLine -and $_.CommandLine.Replace('/','\\').Contains($r)) " \
        "} | Select-Object ProcessId,Name,CommandLine) | ConvertTo-Json -Compress"
    result = subprocess.run(['powershell.exe', '-NoProfile', '-Command', command],
        capture_output=True, text=True, check=True)
    if result.stdout.strip() not in ('', '[]', 'null'):
        raise RuntimeError('Existing runner or simulator must exit before handoff: ' + result.stdout)


def run(parent, handoff):
    parent, handoff = Path(parent).resolve(), Path(handoff).resolve()
    revision = load(handoff / 'request.json')
    if (revision['parent_run_dir'] != str(parent) or revision['through_stage'] != 2
        or revision['authorized_jobs'] != 660 or revision['authorized_trials'] != 6600
        or sha(parent / 'config.json') != revision['parent_config_sha256']
        or sha(__file__) != revision['bounded_runner_sha256']):
        raise ValueError('Handoff request binding differs')
    stage3 = parent / 'stages' / 'stage03'
    if any((stage3 / 'job_results').glob('*.json')) or (stage3 / 'stage_completion.json').exists():
        raise ValueError('Stage 3 already started; preserve evidence and review the stop')
    with runner_lock(parent):
        with control_lock(parent):
            assert_idle(parent)
            marker = parent / 'PAUSE_REQUESTED'
            if (parent / 'CANCEL_REQUESTED').exists(): raise ValueError('Cancellation is already present')
            if not marker.is_file() or sha(marker) != revision['transition_pause_sha256']:
                raise ValueError('Pause marker changed or absent; no automatic resume is authorized')
            if load(parent / 'campaign_progress.json')['status'] != 'paused':
                raise ValueError('Original runner has not reached its safe pause')
            original.validate_recipe(parent)
            original._launch_gate(parent)
            audit = verify_campaign(parent, through_stage=2, allow_partial=True)
            atomic(handoff / 'pre_handoff_audit.json', audit)
            preserved = {str(p): sha(p) for p in parent.glob('stages/stage0[12]/job_results/*.json')}
            for p in [parent/'config.json', stage3/'config.json', stage3/'cases.json',
                      stage3/'campaign_progress.json']:
                preserved[str(p)] = sha(p)
            atomic(handoff/'preserved_at_handoff.json', preserved)
            (handoff/'transition_pause_preserved.txt').write_bytes(marker.read_bytes())
            atomic(handoff/'original_progress.json', load(parent/'campaign_progress.json'))
            atomic(handoff/'original_runner_identity.json', load(parent/'runner_identity.json'))
            if sha(marker) != revision['transition_pause_sha256']: raise ValueError('New pause request')
            marker.unlink()  # Only the exact operator-created transition marker.
            identity = process_identity()
            atomic(parent/'runner_identity.json', identity)
            atomic(handoff/'runner_identity.json', identity)
        previous = load(parent/'campaign_progress.json')
        started = time.monotonic()
        def update(status, stage, **extra):
            record = dict(previous, **identity)
            record.update(status=status, stage=stage, updated_utc=stamp(), current_stage=2,
                total_jobs=990, total_packet_trials=9900, authorized_total_jobs=660,
                authorized_total_packet_trials=6600, scope_revision=str(handoff/'request.json'),
                elapsed_seconds=previous.get('elapsed_seconds',0)+time.monotonic()-started, **extra)
            atomic(parent/'campaign_progress.json', record)
            atomic(handoff/'progress.json', record)
        try:
            original.verify_completion(parent, parent/'stages'/'stage01')
            stage = parent/'stages'/'stage02'
            def on_progress(child):
                update(child['status'] if child['status'] != 'completed' else 'running', 'simulation',
                    completed_jobs=330+child['completed_jobs'], completed_packet_trials=3300+child['completed_packet_trials'],
                    active=child['active'], failures=child['failures'],
                    estimated_remaining_seconds=child['estimated_remaining_seconds'])
            status = original.run_stage(parent, stage, on_progress=on_progress)
            if status != 'completed':
                update(status, 'simulation', active={})
                return 75 if status == 'paused' else 1
            if original._halt(parent):
                update(original._halt(parent), 'before_stage_audit', active={})
                return 75
            update('running', 'stage_audit_and_report', active={})
            barrier = original.commit_stage_barrier(parent, stage, 2)
            audit = verify_campaign(parent, through_stage=2, allow_partial=False)
            atomic(handoff/'final_200_audit.json', audit)
            for path,digest in preserved.items():
                if sha(path) != digest: raise ValueError('Preserved artifact changed: '+path)
            if any((stage3/'job_results').glob('*.json')): raise ValueError('Stage 3 unexpectedly executed')
            with control_lock(parent):
                if original._halt(parent):
                    update(original._halt(parent), 'after_stage_audit', active={})
                    return 75
                cancellation = dict(created_utc=stamp(), reason='User ended MCS7 at 200 packets per point',
                    cancelled_stages=[3], completed_stages=[1,2], authorized_jobs=660, authorized_trials=6600)
                atomic(parent/'CANCELLED_BY_USER.json', cancellation)
                for name in ('CANCEL_REQUESTED','PAUSE_REQUESTED'):
                    with (parent/name).open('x', encoding='utf-8') as stream:
                        stream.write('User-authorized end after 200 packets; remaining stage 3 cancelled.\n')
                update('cancelled', 'authorized_200_scope_completed', completed_stages=2,
                    completed_jobs=660, completed_packet_trials=6600, active={}, failures=[], estimated_remaining_seconds=0)
                atomic(handoff/'completion.json', dict(status='completed_authorized_200_scope', passed=True,
                    completed_utc=stamp(), completed_jobs=660, completed_packet_trials=6600,
                    original_300_campaign_status='cancelled', stage3_executed=False,
                    request_sha256=sha(handoff/'request.json'), final_audit_sha256=sha(handoff/'final_200_audit.json'),
                    stage_completion_sha256=sha(stage/'stage_completion.json'),
                    report_manifest=barrier['report_manifest'], report_manifest_sha256=sha(barrier['report_manifest'])))
            return 0
        except BaseException as exc:
            update('failed', 'bounded_handoff_exception', error=str(exc), traceback=traceback.format_exc())
            raise


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-dir', required=True)
    parser.add_argument('--handoff-dir', required=True)
    args=parser.parse_args()
    raise SystemExit(run(args.run_dir,args.handoff_dir))
