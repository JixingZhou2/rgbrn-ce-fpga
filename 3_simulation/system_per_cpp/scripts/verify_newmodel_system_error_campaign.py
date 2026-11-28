"""Read-only audit of the independent guarded new-model 200-packet campaign."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'scripts'))
from paper_experiments.data import file_sha256
from paper_experiments.system_error_metrics import analyze_case
from run_system_error_rate import load, _verify_raw_case, campaign_methods
import system_error_rate_backend as backend
from newmodel_guard_evidence import verify_guard_runtime, verify_guard_evidence


CPP_ONLY_DUMPS = {'ce_y_in.txt', 'ce_shadow_h.txt', 'ce_probe.txt'}


def _verify_estimator_declaration(manifest, method, config):
    """Check algorithm selection without mistaking a linked library for a call."""
    settings = manifest.get('configuration', {})
    weights = manifest.get('weights', {})
    if method == 'original_openwifi':
        if manifest.get('estimator') != 'original_openwifi':
            raise ValueError('Original estimator identity is missing or differs')
        if settings.get('CE_EN') != 0 or settings.get('HT_KEEP') != 0:
            raise ValueError('Original must disable C++ shadow CE and allow native HT-LTF updates')
        if manifest.get('weights_used') is not False or weights.get('used') is not False:
            raise ValueError('Original weights must be explicitly declared unused')
        if settings.get('dpi_linked') is not False:
            raise ValueError('Original native backend must explicitly declare no active DPI link')
        if settings.get('force_ht_smoothing') != 1 or settings.get('disable_all_smoothing') != 0:
            raise ValueError('Original native smoothing controls differ')
        required = manifest.get('required_dumps')
        if not isinstance(required, list) or set(required) != set(backend.KEEP) - CPP_ONLY_DUMPS:
            raise ValueError('Original required dumps must exclude unavailable C++ shadow probes')
        unavailable = manifest.get('not_applicable_dumps', {})
        if not CPP_ONLY_DUMPS.issubset(unavailable):
            raise ValueError('Original must identify C++ probes as not applicable')
        return {'estimator': 'original_openwifi', 'weights_applicable': False,
                'CE_EN': 0, 'HT_KEEP': 0, 'dpi_linked': False}
    # Retained pre-revision LS/BNN manifests did not carry estimator/used keys.
    if manifest.get('estimator', 'cpp') != 'cpp' or settings.get('CE_EN') != 1 or settings.get('HT_KEEP') != 1:
        raise ValueError('C++ estimator declaration differs for ' + method)
    if weights.get('source_sha256') != config['weights_sha256']:
        raise ValueError('C++ backend weight provenance differs: ' + method)
    if method == 'binary_cpp' and (manifest.get('weights_used') is False or weights.get('used') is False):
        raise ValueError('BNN cannot declare its weights unused')
    return {'estimator': 'cpp', 'weights_applicable': method == 'binary_cpp',
            'CE_EN': 1, 'HT_KEEP': 1}


def _verify_native_defines(manifest):
    matches = [row for row in manifest.get('sources', []) if Path(row['snapshot']).name == 'cosim_defs.v']
    if len(matches) != 1:
        raise ValueError('Original backend needs one hash-bound cosim_defs.v source')
    row = matches[0]
    path = Path(row['snapshot'])
    if file_sha256(path) != row['snapshot_sha256']:
        raise ValueError('Original compiled configuration source changed')
    text = path.read_text(encoding='utf-8-sig')
    for name in ('CE_EN_VAL', 'CE_HT_KEEP_VAL'):
        values = re.findall(r'^\s*`define\s+' + name + r'\s+([^\s/]+)', text, flags=re.MULTILINE)
        if values != ['0']:
            raise ValueError('Original source does not select native CE/HT update: ' + name)


def _verify_backend_manifest(manifest, method, config):
    backend._verify_snapshot(manifest)
    if manifest.get('status') != 'compiled':
        raise ValueError('Backend did not compile: ' + method)
    declaration = _verify_estimator_declaration(manifest, method, config)
    dpi_hash = manifest.get('compilation', {}).get('dpi_sha256')
    if dpi_hash:
        if file_sha256(Path(manifest['dpi']) / 'dpi.a') != dpi_hash:
            raise ValueError('Compiled C++ library changed: ' + method)
    elif method != 'original_openwifi':
        raise ValueError('C++ backend is missing compiled-library provenance: ' + method)
    if method == 'original_openwifi':
        _verify_native_defines(manifest)
    return declaration


def _verify_native_runtime(raw, packet_manifest, metrics):
    events = raw.get('native_ce_events', {})
    root = Path(raw['output_dir']).resolve()
    if not events.get('log') or not events.get('log_sha256'):
        raise ValueError('Original needs hash-bound native CE runtime events')
    path = Path(events['log']).resolve()
    if not path.is_relative_to(root) or file_sha256(path) != events['log_sha256']:
        raise ValueError('Original runtime event log changed or lies outside its case')
    text = path.read_text(encoding='utf-8', errors='replace')
    if 'SYSTEM_ESTIMATOR original_openwifi CE_EN=0 HT_KEEP=0' not in text or 'SYSTEM_CE_MODE' in text:
        raise ValueError('Original runtime did not select the native estimator exclusively')
    if CPP_ONLY_DUMPS.intersection(raw.get('dumps', {})) or any((root / name).exists() for name in CPP_ONLY_DUMPS):
        raise ValueError('Original unexpectedly produced C++ shadow observations')
    legacy = [int(x) for x in re.findall(r'SYSTEM_ORIGINAL_LEGACY_LTF_COMPLETE iq_count=(\d+)', text)]
    ht = [int(x) for x in re.findall(r'SYSTEM_ORIGINAL_HT_LTF_COMPLETE iq_count=(\d+)', text)]
    if events.get('legacy_ltf_completions') != len(legacy) or events.get('ht_ltf_completions') != len(ht):
        raise ValueError('Original native CE event counts do not reproduce from the log')
    slots = {str(p['packet_id']): (int(p['slot_start_sample']), int(p['slot_end_sample']))
             for p in packet_manifest['packets']}
    offset = int(packet_manifest.get('iq_count_offset', 0))
    successes = 0
    for packet in metrics['per_packet']:
        # Failure to reach HT training can be a legitimate receiver error. Only
        # successful HT decoding proves that this native update must have run.
        if packet['packet_success']:
            start, end = slots[packet['packet_id']]
            if not any(start <= timestamp - offset < end for timestamp in ht):
                raise ValueError('Successful Original HT packet lacks a native HT-LTF completion event')
            successes += 1
    return {'legacy_ltf_completions': len(legacy), 'ht_ltf_completions': len(ht),
            'successful_ht_packets_with_update': successes, 'log_sha256': events['log_sha256']}


def verify(run_dir, *, allow_partial=False):
    run_dir = Path(run_dir).resolve()
    from prepare_system_error_newmodel import validate_launch
    launch_check = validate_launch(run_dir)
    config, cases = load(run_dir / 'config.json'), load(run_dir / 'cases.json')
    if config['packets_per_snr_per_scenario'] != 200 or config['batch_size'] != 10 or len(cases) != 440:
        raise ValueError('The declared 200-packet / 440-case budget changed')
    expected_profile_counts = dict(Counter(config['profiles'][i % 6] for i in range(200)))
    if config['profile_counts'] != expected_profile_counts:
        raise ValueError('Expected actual 34/34/33/33/33/33 profile allocation')
    methods = campaign_methods(config)
    progress = load(run_dir / 'campaign_progress.json')
    if file_sha256(run_dir / 'cases.json') != config['cases_sha256']:
        raise ValueError('Case list changed')
    for path, expected in config['source_sha256'].items():
        if file_sha256(ROOT / path) != expected or file_sha256(run_dir / 'source_snapshot' / path) != expected:
            raise ValueError('Frozen source differs: ' + path)
    for key in ('weights', 'checkpoint', 'waveform_manifest'):
        if file_sha256(config[key]) != config[key + '_sha256']:
            raise ValueError('Frozen input differs: ' + key)
    backend_checks, pending_backends = {}, []
    for method in methods:
        path = run_dir / 'backends' / method / 'backend.json'
        manifest = load(path) if path.exists() else None
        if allow_partial and (manifest is None or manifest.get('status') != 'compiled'):
            if any(load(p).get('status') == 'completed' for p in (run_dir / 'job_results').glob(method + '__*.json')):
                raise ValueError('Completed job lacks a compiled backend: ' + method)
            pending_backends.append(method)
            continue
        if manifest is None:
            raise ValueError('Backend is absent: ' + method)
        backend_checks[method] = _verify_backend_manifest(manifest, method, config)
    done, pending, packets, groups, profiles, seen = [], [], 0, Counter(), Counter(), set()
    native_checks = {}
    guard_checks = {}
    planned_groups, planned_indices = Counter(), {}
    expected_names = {f'{m}__{c["case_id"]}' for m in methods for c in cases}
    unexpected = {p.stem for p in (run_dir / 'job_results').glob('*.json')} - expected_names
    if unexpected:
        raise ValueError('Unrecognized jobs: ' + ', '.join(sorted(unexpected)))
    for case in cases:
        for key in ('stimulus', 'manifest'):
            if file_sha256(case[key]) != case[key + '_sha256']:
                raise ValueError('Trial input differs: ' + case['case_id'])
        packet_manifest = load(case['manifest'])
        planned_key = (case['scenario'], case['mcs'], case['snr_db'])
        indices = planned_indices.setdefault(planned_key, set())
        if len(packet_manifest['packets']) != 10:
            raise ValueError('Every case must contain exactly 10 transmitted packets')
        for packet in packet_manifest['packets']:
            index = packet['packet_index']
            if index in indices or not 0 <= index < 200:
                raise ValueError('Duplicate or out-of-range new transmitted packet index')
            indices.add(index)
            expected_profile = config['profiles'][index % 6] if case['scenario'] == 'six_profile_mix' else 'awgn'
            if packet['profile'] != expected_profile:
                raise ValueError('Packet does not follow the declared profile sequence')
            planned_groups[(*planned_key, packet['profile'])] += 1
        if packet_manifest['clipped_components']:
            raise ValueError('Unexpected stimulus clipping: ' + case['case_id'])
        for method, mode in methods.items():
            job = f'{method}__{case["case_id"]}'
            path = run_dir / 'job_results' / (job + '.json')
            if not path.is_file():
                pending.append(job)
                continue
            record = load(path)
            expected = dict(status='completed', method=method, mode=mode,
                case_id=case['case_id'], snr_db=case['snr_db'], scenario=case['scenario'],
                mcs=case['mcs'], packet_count=case['packet_count'],
                packet_manifest=case['manifest'], packet_manifest_sha256=case['manifest_sha256'])
            if any(record.get(k) != v for k, v in expected.items()):
                raise ValueError('Job metadata differs: ' + job)
            raw_path = Path(record['raw_case_json'])
            if file_sha256(raw_path) != record['raw_case_sha256']:
                raise ValueError('Raw manifest changed: ' + job)
            raw = load(raw_path)
            _verify_raw_case(raw, raw_path, case, mode, config, run_dir / 'backends' / method)
            guard_checks[job] = verify_guard_evidence(raw, config, run_dir / 'backends' / method)
            _verify_estimator_declaration(raw, method, config)
            metrics = analyze_case(raw['output_dir'], packet_manifest, bootstrap_replicates=0)
            if metrics != record['metrics']:
                raise ValueError('Metrics do not reproduce from raw observations: ' + job)
            successes = sum(p['packet_success'] for p in metrics['per_packet'])
            if successes > guard_checks[job]['accepts'] or 128 * successes > guard_checks[job]['ltf_inputs']:
                raise ValueError('Successful packets lack the necessary monitored detection/L-LTF inputs: ' + job)
            if method == 'original_openwifi':
                native_checks[job] = _verify_native_runtime(raw, packet_manifest, metrics)
            if len(metrics['per_packet']) != case['packet_count']:
                raise ValueError('Transmitted packet denominator differs: ' + job)
            group = (case['scenario'], case['mcs'], case['snr_db'], method)
            for packet in metrics['per_packet']:
                identity = (*group, packet['packet_id'])
                if identity in seen:
                    raise ValueError('Duplicate transmitted packet: ' + str(identity))
                seen.add(identity)
                groups[group] += 1
                profiles[(*group, packet['profile'])] += 1
                packets += 1
            done.append(job)
    if len(planned_indices) != 22 or any(v != set(range(200)) for v in planned_indices.values()):
        raise ValueError('Expected all 200 distinct transmissions in each of 22 scenario/SNR groups')
    complete = not pending
    if complete:
        if progress['status'] != 'completed' or progress['completed_jobs'] != len(expected_names):
            raise ValueError('Final progress does not agree with completed raw jobs')
        if progress['completed_packet_trials'] != packets or progress['total_packet_trials'] != packets:
            raise ValueError('Final packet counts disagree')
        if any(n != config['packets_per_snr_per_scenario'] for n in groups.values()):
            raise ValueError('Final per-point budget differs')
        for group, n in profiles.items():
            if group[0] == 'six_profile_mix' and n != expected_profile_counts[group[-1]]:
                raise ValueError('Final profile balance differs')
        for group in groups:
            if group[0] == 'six_profile_mix':
                present = {key[-1] for key in profiles if key[:-1] == group}
                if present != set(config['profiles']):
                    raise ValueError('Final profile identities differ')
    elif not allow_partial:
        raise ValueError(f'{len(pending)} formal jobs remain unfinished')
    return dict(passed=True, complete=complete, checked_utc=datetime.now(timezone.utc).isoformat(),
        completed_jobs=len(done), planned_jobs=len(expected_names), checked_packet_trials=packets,
        pending_jobs=len(pending), groups_checked=len(groups), profiles_checked=len(profiles),
        methods=methods, backend_checks=backend_checks, pending_backends=pending_backends,
        launch_check=launch_check, profile_counts=expected_profile_counts,
        guard_runtime_checked_jobs=len(guard_checks),
        guard_rejects=sum(v['rejects'] for v in guard_checks.values()),
        guard_accepts=sum(v['accepts'] for v in guard_checks.values()),
        four_state_unknowns=sum(v['unknowns'] for v in guard_checks.values()),
        native_runtime_checked_jobs=len(native_checks),
        native_ht_ltf_completions=sum(r['ht_ltf_completions'] for r in native_checks.values()),
        native_successful_ht_packets_with_update=sum(r['successful_ht_packets_with_update'] for r in native_checks.values()),
        config_sha256=file_sha256(run_dir / 'config.json'),
        checkpoint_sha256=config['checkpoint_sha256'], weights_sha256=config['weights_sha256'],
        scope='Read-only provenance, raw-observation, reproduced-metric and denominator audit; packet errors are measured outcomes, not audit failures')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-dir', required=True)
    parser.add_argument('--out', required=True)
    parser.add_argument('--allow-partial', action='store_true')
    args = parser.parse_args()
    output = Path(args.out)
    if output.exists():
        raise FileExistsError('Select a new audit filename; evidence is never overwritten')
    try:
        result = verify(args.run_dir, allow_partial=args.allow_partial)
    except Exception as exc:
        result = dict(passed=False, complete=False, error=str(exc),
                      checked_utc=datetime.now(timezone.utc).isoformat())
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open('x', encoding='utf-8') as stream:
        json.dump(result, stream, indent=2, allow_nan=False)
        stream.write('\n')
    print(json.dumps(result, indent=2))
    return 0 if result['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
