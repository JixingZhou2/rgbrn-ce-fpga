"""One-shot queue: finish the frozen MCS3 grid, then launch four extra SNRs.

This file never modifies the running base experiment. Every successor action
is gated by the completed base audit, process exit, and explicit user controls.
"""
from __future__ import annotations
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.prepare_tgnb_receiver_training import atomic, load, sha, stamp
from scripts.run_tgnb_receiver_training import runner_lock, process_identity

MARKERS = ('PAUSE_REQUESTED', 'CANCEL_REQUESTED', 'CANCELLED_BY_USER.json')


def stopped(folder):
    return control_state(folder) is not None


def control_state(folder):
    folder = Path(folder)
    if any((folder/name).exists() for name in ('CANCEL_REQUESTED', 'CANCELLED_BY_USER.json')):
        return 'cancelled'
    statuses = [load(folder/name).get('status') for name in ('campaign_progress.json', 'queue_progress.json')
                if (folder/name).is_file()]
    if 'cancelled' in statuses:
        return 'cancelled'
    if (folder/'PAUSE_REQUESTED').exists() or 'paused' in statuses:
        return 'paused'
    return None


def forward_stop(folders, target):
    states = [control_state(d) for d in folders]
    state = 'cancelled' if 'cancelled' in states else 'paused' if 'paused' in states else None
    if state and Path(target).is_dir():
        names = ['PAUSE_REQUESTED'] + (['CANCEL_REQUESTED'] if state == 'cancelled' else [])
        for name in names:
            try:
                with (Path(target)/name).open('x', encoding='utf-8') as f:
                    f.write('Forwarded explicit dependency stop request ' + stamp())
            except FileExistsError:
                pass
    return state


def verify_files(mapping):
    for path, digest in mapping.items():
        if sha(path) != digest:
            raise ValueError('Queued frozen file changed: ' + path)


def assert_terminal(progress):
    expected = dict(status='completed', completed_stages=2, completed_jobs=660,
                    completed_packet_trials=6600, total_jobs=660, total_packet_trials=6600)
    if any(progress.get(k) != v for k, v in expected.items()):
        raise ValueError('Base MCS3 must be terminal completed at exactly 660 jobs / 6600 trials')
    if progress.get('failures') or progress.get('active'):
        raise ValueError('Base completion retains failures or active work')


def process_snapshot(pwsh):
    command = ('@(Get-CimInstance Win32_Process | Select-Object ProcessId,ParentProcessId,Name,'
               'CommandLine,@{n="CreatedUtc";e={$_.CreationDate.ToUniversalTime().ToString("o")}}) '
               '| ConvertTo-Json -Depth 3 -Compress')
    result = subprocess.run([str(pwsh), '-NoProfile', '-Command', command],
                            capture_output=True, text=True, encoding='utf-8', check=True,
                            creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
    rows = json.loads(result.stdout)
    return rows if isinstance(rows, list) else [rows]


def relevant_live_processes(parent, rows, identities=(), command_pids=()):
    """Detect exact runner identity, commands naming the run, and descendants."""
    token = str(Path(parent).resolve()).replace('/', '\\').lower()
    by_pid = {int(r['ProcessId']): r for r in rows}
    selected = set()
    for r in rows:
        command = (r.get('CommandLine') or '').replace('/', '\\').lower()
        name = (r.get('Name') or '').lower()
        if token in command and name in ('python.exe', 'pythonw.exe', 'cmd.exe', 'xsim.exe',
                                         'xsimk.exe', 'xelab.exe', 'xvlog.exe', 'xvhdl.exe', 'xsc.exe'):
            selected.add(int(r['ProcessId']))
    for identity in identities:
        pid = identity.get('pid')
        row = by_pid.get(pid)
        if row and identity.get('process_started_utc'):
            try:
                expected = datetime.fromisoformat(identity['process_started_utc'].replace('Z', '+00:00'))
                actual = datetime.fromisoformat(row['CreatedUtc'].replace('Z', '+00:00'))
                if abs((actual - expected).total_seconds()) < .02:
                    selected.add(pid)
            except (ValueError, TypeError):
                raise ValueError('Cannot verify base process birth time')
    # Unfinished command PIDs are conservative evidence, even after their parent
    # has exited. An ambiguous reused PID blocks for review rather than launching.
    frontier = set(command_pids) | selected
    visited = set()
    while frontier:
        pid = frontier.pop()
        if pid in visited:
            continue
        visited.add(pid)
        if pid in by_pid:
            selected.add(pid)
        frontier.update(int(r['ProcessId']) for r in rows if int(r['ParentProcessId']) == pid)
    return [by_pid[p] for p in sorted(selected)]


def assert_exited(parent, pwsh):
    identities = [load(parent / name) for name in ('runner_identity.json', 'launch.json', 'campaign_progress.json')
                  if (parent / name).is_file()]
    unfinished = []
    for p in (parent / 'backends').glob('*/**/*.command.json'):
        row = load(p)
        if row.get('pid') and not row.get('finished_at'):
            unfinished.append(row['pid'])
    rows = process_snapshot(pwsh)
    live = relevant_live_processes(parent, rows, identities, unfinished)
    if live:
        raise RuntimeError('Base runner or child is still alive: ' + json.dumps(live, ensure_ascii=False))
    if unfinished and any((r.get('Name') or '').lower() in
                          ('xsim.exe', 'xsimk.exe', 'xelab.exe', 'xvlog.exe', 'xvhdl.exe', 'xsc.exe') for r in rows):
        raise RuntimeError('Ambiguous unfinished base commands coexist with simulator processes')
    with runner_lock(parent):
        pass
    return dict(passed=True, checked_utc=stamp(), live_processes=[],
                unfinished_command_records=len(unfinished), os_campaign_lock_released=True)


def protect_base(parent):
    paths = {parent / name for name in ('config.json', 'campaign_progress.json', 'runner_identity.json',
                                       'launch.json', 'launch_acceptance.json', 'preservation_manifest.json')}
    for name in ('final_audit.json', 'startup_audit.json'):
        if (parent / name).is_file():
            paths.add(parent / name)
    paths.update(parent.glob('*.json'))
    paths.update(p for p in (parent / 'logs').glob('*') if p.is_file())
    for number in (1, 2):
        stage = parent / 'stages' / f'stage{number:02d}'
        paths.update(p for p in stage.rglob('*') if p.is_file())
        record = load(stage / 'stage_completion.json')
        paths.update(Path(p) for p in record['artifacts_sha256'])
        for job in (stage / 'job_results').glob('*.json'):
            raw = Path(load(job)['raw_case_json'])
            paths.update(p for p in raw.parent.rglob('*') if p.is_file())
    paths.update((parent / 'reports').glob('*_public.zip'))
    return sorted(paths)


def execute(handoff):
    handoff = Path(handoff).resolve()
    plan = load(handoff / 'queue_request.json')
    parent = Path(plan['base_run']).resolve()
    target = Path(plan['dense_run']).resolve()
    pwsh = Path(plan['powershell7']).resolve()
    with runner_lock(handoff):
        if (handoff / 'queue_progress.json').exists():
            raise ValueError('Queue already ran; retain evidence and review before recovery')
        identity = process_identity()
        atomic(handoff / 'queue_identity.json', identity)

        def update(status, phase, **extra):
            atomic(handoff / 'queue_progress.json', dict(status=status, phase=phase, updated_utc=stamp(), **identity, **extra))

        def obey_stop():
            state = forward_stop((handoff, parent, target), target)
            if state:
                update(state, 'user_control')
                return True
            return False

        try:
            verify_files(plan['source_sha256'])
            verify_files(plan['input_sha256'])
            if not pwsh.is_file() or pwsh.name.lower() != 'pwsh.exe' or sha(pwsh) != plan['powershell7_sha256']:
                raise ValueError('The bound PowerShell 7 host changed')
            update('waiting', 'base_mcs3_200_completion')
            while True:
                if obey_stop():
                    return 75
                progress = load(parent / 'campaign_progress.json')
                if progress.get('status') == 'completed':
                    assert_terminal(progress)
                    break
                if progress.get('status') in ('failed', 'interrupted'):
                    raise ValueError('Base MCS3 stopped unexpectedly; no successor launched')
                time.sleep(20)
            # The completion record can precede the runner's final exit slightly.
            for attempt in range(30):
                if obey_stop():
                    return 75
                try:
                    exit_audit = assert_exited(parent, pwsh)
                    break
                except RuntimeError:
                    if attempt == 29:
                        raise
                    time.sleep(2)
            atomic(handoff / 'base_process_exit_audit.json', exit_audit)
            from scripts.verify_tgnb_mcs3_system_campaign import verify_campaign
            from scripts.run_tgnb_mcs3_system_campaign import verify_completion
            update('running', 'verify_base_mcs3_200')
            audit = verify_campaign(parent, through_stage=2, allow_partial=False)
            if not (audit.get('passed') and audit.get('complete') and audit.get('completed_jobs') == 660
                    and audit.get('checked_packet_trials') == 6600):
                raise ValueError('Base independent full audit failed')
            for number in (1, 2):
                verify_completion(parent, parent / 'stages' / f'stage{number:02d}')
            atomic(handoff / 'base_final_200_audit.json', audit)
            assert_terminal(load(parent / 'campaign_progress.json'))
            assert_exited(parent, pwsh)
            if obey_stop():
                return 75
            if target.exists():
                raise FileExistsError('Successor directory already exists; do not overwrite or repeat preparation')
            protected = protect_base(parent)
            preserved = {str(p): sha(p) for p in protected}
            atomic(handoff / 'base_preservation_for_dense.json', preserved)
            verify_files(plan['source_sha256']); verify_files(plan['input_sha256'])
            from scripts.prepare_tgnb_mcs3_dense_system_campaign import prepare_tgnb_mcs3_dense_system_campaign, validate_recipe
            update('running', 'prepare_dense', preserved_files=len(protected))
            cfg = prepare_tgnb_mcs3_dense_system_campaign(target, waveform_manifest=plan['waveform_manifest'],
                channel_bank=plan['channel_bank'], method_specs=load(plan['method_specs']),
                cases_manifest=plan['cases_manifest'], seed=20261012, preserved_paths=protected,
                extra_sources=['scripts/run_tgnb_mcs3_dense_after_base.py'], dependency_dirs=(parent, handoff))
            validate_recipe(target)
            atomic(handoff / 'dense_prepared.json', dict(config_sha256=sha(target / 'config.json'), budget=cfg['budget']))
            if obey_stop():
                return 75
            update('running', 'dense_receiver_preflight')
            args = [sys.executable, '-X', 'utf8', '-B', '-u', str(ROOT / 'scripts/validate_tgnb_mcs3_dense_system_launch.py'),
                    'preflight', '--run-dir', str(target)]
            with (handoff / 'preflight_stdout.log').open('x', encoding='utf-8') as stdout, \
                 (handoff / 'preflight_stderr.log').open('x', encoding='utf-8') as stderr:
                child = subprocess.Popen(args, cwd=ROOT, stdout=stdout, stderr=stderr,
                                         creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
                atomic(handoff / 'preflight_process.json', dict(pid=child.pid, started_utc=stamp(), command=args))
                while child.poll() is None:
                    forward_stop((handoff, parent, target), target)
                    time.sleep(1)
                result = child.returncode
            atomic(handoff / 'preflight_exit.json', dict(exit_code=result, finished_utc=stamp()))
            if obey_stop():
                return 75
            if result:
                raise RuntimeError('Dense receiver preflight failed; preserve evidence, do not launch')
            from scripts.validate_tgnb_mcs3_dense_system_launch import validate_launch
            from scripts.verify_tgnb_mcs3_dense_system_campaign import verify_campaign as verify_dense
            acceptance = validate_launch(target)
            validate_recipe(target)
            startup = verify_dense(target, allow_partial=True)
            atomic(target / 'startup_audit.json', startup)
            if not acceptance.get('passed') or not startup.get('passed') or startup.get('completed_jobs') != 0:
                raise ValueError('Dense launch requires actual preflight and zero-job verified startup')
            verify_files(preserved)
            if obey_stop():
                return 75
            assert_exited(parent, pwsh)
            if obey_stop():
                return 75
            update('running', 'launch_dense')
            args = [str(pwsh), '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File',
                    str(ROOT / 'scripts/control_tgnb_mcs3_dense_system_campaign.ps1'), '-Action', 'Start', '-RunDir', str(target)]
            with (handoff/'controller_stdout.log').open('x', encoding='utf-8') as stdout, \
                 (handoff/'controller_stderr.log').open('x', encoding='utf-8') as stderr:
                controller = subprocess.Popen(args, cwd=ROOT, stdout=stdout, stderr=stderr,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
                atomic(handoff/'controller_process.json', dict(pid=controller.pid, command=args, started_utc=stamp()))
                while controller.poll() is None:
                    forward_stop((handoff, parent, target), target)
                    time.sleep(.1)
            atomic(handoff / 'controller_start_result.json', dict(exit_code=controller.returncode,
                stdout=(handoff/'controller_stdout.log').read_text(encoding='utf-8-sig'),
                stderr=(handoff/'controller_stderr.log').read_text(encoding='utf-8-sig')))
            if controller.returncode:
                if obey_stop():
                    return 75
                raise RuntimeError('Dense controller refused Start; no automatic retry')
            launch = load(target / 'launch.json')
            atomic(handoff / 'dense_launch_receipt.json', dict(launch=launch, launch_sha256=sha(target / 'launch.json'),
                config_sha256=sha(target / 'config.json'), acceptance=acceptance, recorded_utc=stamp()))
            if obey_stop():
                return 75
            update('completed', 'dense_launched', dense_pid=launch['pid'], dense_run_dir=str(target))
            return 0
        except BaseException as exc:
            update('blocked', 'review_required', error=str(exc), traceback=traceback.format_exc())
            raise


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--handoff-dir', required=True)
    raise SystemExit(execute(parser.parse_args().handoff_dir))
