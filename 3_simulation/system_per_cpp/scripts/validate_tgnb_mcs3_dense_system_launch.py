"""Execute and verify real TGn-B/V3 receiver preflight, excluded from PER counts."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'scripts'))
from scripts.prepare_tgnb_receiver_training import atomic, load, sha, stamp
from scripts.prepare_tgnb_mcs3_dense_system_campaign import validate_recipe,dependency_halt
from scripts import system_error_rate_backend as backend
from scripts.run_system_error_rate import _verify_raw_case
from scripts.newmodel_guard_evidence import bind_guard_evidence, verify_guard_evidence

HISTORY = ROOT / 'results/iscas2027_system_newmodel200_20261007/launch_acceptance.json'
GUARD_AUDIT = ROOT / 'results/system_window_guard_validation_20261007/guard_validation_audit.json'


def check_preflight_truth(manifest):
    """Reject an old MCS7 diagnostic even if its receiver logs look valid."""
    import zlib
    packets=manifest.get('packets', [])
    if (len(packets)!=1 or manifest.get('preflight_only') is not True or
        manifest.get('formal_trials')!=0 or manifest.get('scenario')!='tgn_b'):
        raise ValueError('Expected one explicitly excluded TGn-B diagnostic transmission')
    packet=packets[0]
    payload=bytes.fromhex(packet['payload_hex']);psdu=bytes.fromhex(packet['psdu_hex'])
    if (packet.get('mcs')!=3 or len(payload)!=124 or
        psdu!=payload+zlib.crc32(payload).to_bytes(4,'little') or
        packet.get('n_streams',1)!=1 or packet.get('aggregated',False)):
        raise ValueError('MCS3/SISO/PSDU truth differs')


def check_receiver_acceptance(rows):
    """Require the predeclared new-grid executions, never successful decoding."""
    methods={'ls','original_openwifi','binary_cpp'}
    if len(rows)!=9 or {(r['method'],r['snr_db']) for r in rows}!={(m,s) for m in methods for s in (7,11,13)}:
        raise ValueError('Missing three-method MCS3 dense diagnostic grid')
    for row in rows:
        packets=row['metrics']['per_packet']
        if len(packets)!=1 or packets[0].get('mcs')!=3:
            raise ValueError('Dense diagnostic must retain its one transmitted MCS3 slot')


def check_shared_receiver(old, new, old_worker, new_worker):
    """Exact frozen source/configuration equality permits reuse of old interface tests."""
    from scripts.receiver_snapshot_equivalence import compare_receiver_snapshot_sources
    compare_receiver_snapshot_sources(old,new,old_worker,new_worker)
    for field in ('configuration','estimator','weights_used','retained_dumps','required_dumps','not_applicable_dumps'):
        if old.get(field)!=new.get(field):raise ValueError('Dense receiver configuration differs: '+field)
    def commands(manifest, worker):
        root=Path(worker).resolve()
        result={}
        for name,args in manifest.get('commands', {}).items():
            normalized=[]
            for argument in args:
                path=Path(argument)
                if path.is_absolute() and path.resolve().is_relative_to(root):
                    normalized.append('<backend>/'+path.resolve().relative_to(root).as_posix())
                else:normalized.append(argument)
            result[name]=normalized
        return result
    if commands(old,old_worker)!=commands(new,new_worker):
        raise ValueError('Dense receiver compilation commands differ beyond backend location')
    for field in ('source_sha256','checkpoint_binding','used'):
        if old['weights'].get(field)!=new['weights'].get(field):
            raise ValueError('Dense receiver model/interface binding differs: '+field)


def historical_mcs3_evidence(cfg):
    """Bind prior successful actual MCS3 decode/INT16 checks to identical receivers.

    New 7/11/13 dB packets still execute for all methods, but packet success and
    CE invocation are not acceptance gates in these noise-limited conditions.
    """
    from scripts.prepare_tgnb_mcs3_dense_system_campaign import BASE_RUN
    from scripts.validate_tgnb_mcs3_system_launch import validate_launch as validate_base_launch
    base=BASE_RUN.resolve();oldcfg=load(base/'config.json')
    progress=load(base/'campaign_progress.json')
    if progress.get('status')!='completed' or progress.get('completed_jobs')!=660 or progress.get('completed_packet_trials')!=6600:
        raise ValueError('Original MCS3 200-packet campaign has not completed')
    validate_base_launch(base)
    acceptance=load(base/'launch_acceptance.json')
    evidence=dict(acceptance['evidence_sha256'])
    for path in (base/'launch_acceptance.json',base/'config.json',base/'stages/stage02/stage_completion.json'):
        evidence[str(path)]=sha(path)
    for method in cfg['methods']:
        old_worker=Path(oldcfg['backend_paths'][method]);new_worker=Path(cfg['backend_paths'][method])
        old=load(old_worker/'backend.json');new=load(new_worker/'backend.json')
        check_shared_receiver(old,new,old_worker,new_worker)
        for field in ('checkpoint_sha256','weights_sha256','cpp_report_sha256'):
            if oldcfg['method_bindings'][method][field]!=cfg['method_bindings'][method][field]:
                raise ValueError('Historical MCS3 model acceptance belongs to another model')
        for worker,manifest in ((old_worker,old),(new_worker,new)):
            evidence[str(worker/'backend.json')]=sha(worker/'backend.json')
            for row in manifest['sources']:evidence[row['snapshot']]=row['snapshot_sha256']
    checked_hashes(evidence)
    return evidence


def checked_hashes(files):
    if not files:
        raise ValueError('Missing file evidence')
    for path, digest in files.items():
        if sha(path) != digest:
            raise ValueError('Evidence changed: ' + str(path))


def check_backend(cfg, method):
    worker = Path(cfg['backend_paths'][method]).resolve()
    manifest = load(worker / 'backend.json')
    binding = cfg['method_bindings'][method]
    mode = cfg['methods'][method]
    if worker.name != method:
        raise ValueError('Backend/method identity differs')
    backend._verify_snapshot(manifest)
    receipt_record = cfg['backend_guards'][method]
    if Path(receipt_record['receipt']).resolve() != worker / 'window_guard.json':
        raise ValueError('Guard receipt is outside assigned backend')
    checked_hashes({receipt_record['receipt']:receipt_record['receipt_sha256']})
    receipt = load(receipt_record['receipt'])
    if (receipt['guard_source_sha256'] != cfg['guard_script_sha256'] or
        receipt['guard_algorithm_id'] != 'initial_fft_history_window_v2' or
        manifest['window_guard']['sha256'] != receipt_record['receipt_sha256'] or
        manifest['configuration'].get('four_state_fft_ltf_checks') is not True):
        raise ValueError('Guard or four-state monitoring binding differs')
    if {Path(r['path']).name for r in receipt['patched_files']} != {'sync_long.v', 'dot11_tb.v'}:
        raise ValueError('Missing guard or testbench patch')
    for row in receipt['patched_files']:
        if not Path(row['path']).resolve().is_relative_to(worker / 'source'):
            raise ValueError('Guard patch is outside isolated receiver')
        checked_hashes({row['path']:row['after_sha256']})
    weights = manifest['weights']
    snapshot = weights.get('compiled_snapshot') or weights.get('provenance_snapshot')
    if weights['source_sha256'] != binding['weights_sha256'] or sha(snapshot) != binding['weights_sha256']:
        raise ValueError('Backend uses different weights')
    expected_estimator = 'original_openwifi' if mode == -1 else 'cpp'
    if manifest['estimator'] != expected_estimator:
        raise ValueError('Unexpected receiver estimator')
    config = manifest['configuration']
    if mode == -1:
        if weights.get('used') is not False or config.get('dpi_linked') is not False or config.get('CE_EN') != 0 or config.get('HT_KEEP') != 0:
            raise ValueError('Original openwifi CE must retain native CE without DPI')
    elif config.get('CE_arithmetic') != 'C++ double with INT16 interfaces':
        raise ValueError('The declared double implementation is required')
    if manifest.get('status') != 'compiled' or manifest.get('compilation',{}).get('status') != 'passed':
        raise ValueError('Backend has not actually compiled')
    from scripts.verify_newmodel_system_error_campaign import _verify_backend_manifest
    _verify_backend_manifest(manifest,method,dict(cfg,**binding))
    return manifest


def historical_guard_evidence(cfg):
    """Reuse actual directed guard tests only when the receiver sources match."""
    history, audit = load(HISTORY), load(GUARD_AUDIT)
    checked_hashes(history['evidence_sha256'])
    if history.get('passed') is not True or audit.get('passed') is not True:
        raise ValueError('Historical receiver tests did not pass')
    boundary = audit['boundary']
    if boundary['cases'] != [[0,1],[7,1],[9,1],[10,0],[11,0]] or not all(audit['normal_original_raw_equivalence'].values()):
        raise ValueError('Historical boundary or clean-equivalence tests incomplete')
    if audit['guard_script_sha256'] != cfg['guard_script_sha256']:
        raise ValueError('Directed tests refer to another guard')
    checked_hashes({cfg['guard_script']:cfg['guard_script_sha256'], boundary['source']:boundary['source_sha256']})
    for method in cfg['methods']:
        worker = Path(cfg['backend_paths'][method])
        if sha(worker / 'source/verilog/sync_long.v') != boundary['dut_sha256']:
            raise ValueError('Directed guard DUT and new receiver differ')
        # Monitor source must match the real, previously exercised method class.
        old = ROOT / 'results/iscas2027_system_newmodel200_20261007/backends' / method
        if sha(worker / 'source/verilog/dot11_tb.v') != sha(old / 'source/verilog/dot11_tb.v'):
            raise ValueError('Receiver monitoring/protocol source differs from validated version')
    return {**history['evidence_sha256'], str(HISTORY):sha(HISTORY), str(GUARD_AUDIT):sha(GUARD_AUDIT)}


def compare_captured_cpp(raw, binding, out):
    """Compare captured receiver INT16 inputs/outputs with independent C++ double."""
    import numpy as np
    from paper_experiments.cpp_reference import run_reference
    from paper_experiments.data import LTS_SIGN, MASK
    directory = Path(raw['output_dir'])
    yi = np.loadtxt(directory / 'ce_y_in.txt', dtype=np.int64, ndmin=2)
    hi = np.loadtxt(directory / 'ce_shadow_h.txt', dtype=np.int64, ndmin=2)
    if yi.size == 0 or hi.size == 0 or yi.shape[1] != 6 or hi.shape[1] != 4:
        raise ValueError('No complete actual receiver CE capture for interface validation')
    ids = np.unique(yi[:,0])
    if not np.array_equal(ids, np.unique(hi[:,0])):
        raise ValueError('CE capture call identities differ')
    y, h = [], []
    for call in ids:
        a, b = yi[yi[:,0] == call], hi[hi[:,0] == call]
        if not np.array_equal(a[:,1], np.arange(64)) or not np.array_equal(b[:,1], np.arange(64)):
            raise ValueError('Missing or duplicate CE capture bins')
        y.append(a[:,2:]); h.append(b[:,2] + 1j*b[:,3])
    y, observed = np.asarray(y), np.asarray(h)
    dataset = dict(h1=(y[:,:,0]+1j*y[:,:,1])*LTS_SIGN,
                   h2=(y[:,:,2]+1j*y[:,:,3])*LTS_SIGN, mask=MASK)
    ref = run_reference(dataset, out, precision='double', scale=1.0, weights=binding['weights'])
    expected = ref['predictions']['int16_io']
    equal = np.array_equal(observed, expected)
    result = dict(passed=bool(equal), calls=len(ids), bins_per_call=64,
        maximum_absolute_difference=float(np.max(np.abs(observed-expected))),
        checkpoint_sha256=binding['checkpoint_sha256'], weights_sha256=binding['weights_sha256'],
        precision='double', scope='Actual receiver capture, INT16 I/O; independent standalone C++ double',
        input_sha256=sha(directory/'ce_y_in.txt'), output_sha256=sha(directory/'ce_shadow_h.txt'))
    atomic(Path(out)/'interface_audit.json', result)
    if not equal: raise ValueError('Actual receiver C++ interface differs from standalone reference')
    return result


def _preflight_method(parent, cfg, method):
    """One worker uses its backend sequentially; methods may execute concurrently."""
    from paper_experiments.system_error_metrics import analyze_case
    worker = Path(cfg['backend_paths'][method])
    backend.compile_backend(worker)
    check_backend(cfg, method)
    results = []
    for snr in (7,11,13):
        if dependency_halt(cfg) or any((parent/name).exists() for name in ('PAUSE_REQUESTED','CANCEL_REQUESTED','CANCELLED_BY_USER.json')):
            raise ValueError('Campaign is paused or cancelled during preflight')
        manifest_path = parent / 'preflight' / f'input_snr{snr}' / 'packet_manifest.json'
        manifest = load(manifest_path)
        check_preflight_truth(manifest)
        case = dict(stimulus=manifest['stimulus_file'], stimulus_sha256=manifest['stimulus_sha256'],
                    stride_samples=manifest['stride_samples'], manifest=str(manifest_path))
        name = f'tgnb_mcs3_dense_v3_preflight_snr{snr}'
        raw = backend.run_case(worker, stimulus=case['stimulus'], case_name=name,
                    mode=cfg['methods'][method], packet_stride_samples=case['stride_samples'])
        raw = bind_guard_evidence(raw, worker)
        raw_path = Path(raw['output_dir']) / 'case.json'
        local_cfg = dict(cfg, **{k:cfg['method_bindings'][method][k] for k in ('weights_sha256','checkpoint_sha256')})
        _verify_raw_case(raw, raw_path, case, cfg['methods'][method], local_cfg, worker)
        counts = verify_guard_evidence(raw, cfg, worker)
        metrics = analyze_case(Path(raw['output_dir']), manifest, bootstrap_replicates=0)
        if cfg['methods'][method]==-1:
            from scripts.verify_newmodel_system_error_campaign import _verify_native_runtime
            _verify_native_runtime(raw,manifest,metrics)
        row = dict(method=method, snr_db=snr, raw_case_json=str(raw_path), raw_case_sha256=sha(raw_path),
                   packet_manifest=str(manifest_path), packet_manifest_sha256=sha(manifest_path),
                   guard_counts=counts, metrics=metrics)
        if cfg['methods'][method] == 1 and snr in (7,11,13):
            out = parent/'preflight'/f'cpp_same_input_snr{snr}'
            if (Path(raw['output_dir'])/'ce_y_in.txt').read_text().strip():
                row['interface_audit'] = compare_captured_cpp(raw, cfg['method_bindings'][method], out)
                row['interface_audit_file'] = str(out/'interface_audit.json')
            else:
                # A legitimate missed packet cannot be a numerical mismatch.
                row['interface_unavailable_reason'] = 'No CE invocation in this predetermined diagnostic packet'
        results.append(row)
    return results


def execute_preflight(parent):
    """Run once, preserving every actual diagnostic output; never alters formal trials."""
    from copy import deepcopy
    parent = Path(parent).resolve()
    cfg = validate_recipe(parent)
    if dependency_halt(cfg) or any((parent/name).exists() for name in ('PAUSE_REQUESTED','CANCEL_REQUESTED','CANCELLED_BY_USER.json')):
        raise ValueError('Campaign is paused or cancelled')
    folder = parent/'preflight'
    folder.mkdir(exist_ok=False)
    evidence = historical_guard_evidence(cfg)
    stage = Path(cfg['stages'][0]['run_dir'])
    cases = load(stage/'cases.json')
    # The first packet in a frozen ten-packet stimulus is a complete isolated
    # slot. The three diagnostic SNRs are predeclared, never selected by PER.
    for snr in (7,11,13):
        case = next(c for c in cases if c['snr_db'] == snr)
        full = load(case['manifest'])
        manifest = deepcopy(full)
        manifest['packets'] = full['packets'][:1]
        destination = folder/f'input_snr{snr}'
        destination.mkdir()
        lines = Path(case['stimulus']).read_text(encoding='utf-8').splitlines(keepends=True)
        stride = full['stride_samples']
        header_lines = [line for line in lines if len(line.split()) != 2]
        sample_lines = [line for line in lines if len(line.split()) == 2]
        if len(sample_lines) < stride: raise ValueError('Cannot select one complete receiver slot')
        stimulus = destination/'stimulus.txt'
        stimulus.write_text(''.join(header_lines+sample_lines[:stride]),encoding='utf-8')
        manifest.update(stimulus_file=str(stimulus),stimulus_sha256=sha(stimulus),
            packet_count=1,preflight_only=True,formal_trials=0,
            clipped_components=sum(p['clipped_components'] for p in manifest['packets']),
            source_packet_manifest=case['manifest'],source_packet_manifest_sha256=sha(case['manifest']))
        atomic(destination/'packet_manifest.json',manifest)
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = [pool.submit(_preflight_method,parent,cfg,m) for m in cfg['methods']]
        records = [row for future in futures for row in future.result()]
    if dependency_halt(cfg) or any((parent/name).exists() for name in ('PAUSE_REQUESTED','CANCEL_REQUESTED','CANCELLED_BY_USER.json')):
        raise ValueError('Campaign or dependency paused/cancelled during preflight')
    check_receiver_acceptance(records)
    evidence.update(historical_mcs3_evidence(cfg))
    atomic(folder/'preflight_results.json',dict(passed=True,records=records,formal_trials=0,
        scope='Predeclared 7/11/13 dB diagnostics without a PER gate; exact-source prior MCS3 decode/INT16 evidence also bound'))
    for path in folder.rglob('*'):
        if path.is_file(): evidence[str(path.resolve())]=sha(path)
    for row in records:
        raw = load(row['raw_case_json'])
        for path in Path(raw['output_dir']).iterdir():
            if path.is_file(): evidence[str(path.resolve())]=sha(path)
    acceptance = dict(passed=True,created_utc=stamp(),config_sha256=sha(parent/'config.json'),
        guard_script_sha256=cfg['guard_script_sha256'],evidence_sha256=evidence,
        preflight_results=str(folder/'preflight_results.json'),
        scope='Nine real one-packet diagnostic receiver executions, excluded from 2400 formal trials; no PER performance gate')
    atomic(parent/'launch_acceptance.json',acceptance)
    return validate_launch(parent)


def validate_launch(parent):
    parent = Path(parent).resolve()
    cfg = validate_recipe(parent)
    if cfg['methods'] != {'ls':0,'original_openwifi':-1,'binary_cpp':1}:
        raise ValueError('The user-confirmed three methods are required')
    for method in cfg['methods']: check_backend(cfg,method)
    historical_guard_evidence(cfg)
    historical_mcs3_evidence(cfg)
    acceptance = load(parent/'launch_acceptance.json')
    if (acceptance.get('passed') is not True or acceptance.get('config_sha256') != sha(parent/'config.json') or
        acceptance.get('guard_script_sha256') != cfg['guard_script_sha256']):
        raise ValueError('Launch acceptance is missing or stale')
    checked_hashes(acceptance['evidence_sha256'])
    results = load(acceptance['preflight_results'])
    rows = results['records']
    if len(rows)!=9 or {(r['method'],r['snr_db']) for r in rows} != {(m,s) for m in cfg['methods'] for s in (7,11,13)}:
        raise ValueError('Missing or duplicate actual three-method/SNR preflight')
    compared_calls = 0
    for row in rows:
        method = row['method']; worker = Path(cfg['backend_paths'][method])
        checked_hashes({row['raw_case_json']:row['raw_case_sha256'], row['packet_manifest']:row['packet_manifest_sha256']})
        raw, manifest = load(row['raw_case_json']), load(row['packet_manifest'])
        check_preflight_truth(manifest)
        case=dict(stimulus_sha256=manifest['stimulus_sha256'],stride_samples=manifest['stride_samples'])
        _verify_raw_case(raw,Path(row['raw_case_json']),case,cfg['methods'][method],
                         dict(cfg,weights_sha256=cfg['method_bindings'][method]['weights_sha256']),worker)
        if verify_guard_evidence(raw,cfg,worker) != row['guard_counts']:
            raise ValueError('Preflight guard counter summary differs from actual log')
        from paper_experiments.system_error_metrics import analyze_case
        if analyze_case(raw['output_dir'],manifest,bootstrap_replicates=0) != row['metrics']:
            raise ValueError('Preflight metric summary differs from actual observations')
        if cfg['methods'][method]==-1:
            from scripts.verify_newmodel_system_error_campaign import _verify_native_runtime
            _verify_native_runtime(raw,manifest,row['metrics'])
        if cfg['methods'][method]==1 and row['snr_db'] in (7,11,13):
            if 'interface_audit' not in row:
                if (Path(raw['output_dir'])/'ce_y_in.txt').read_text().strip() or not row.get('interface_unavailable_reason'):
                    raise ValueError('CE capture was omitted from numerical validation')
                continue
            interface=row['interface_audit']; binding=cfg['method_bindings'][method]
            if (not interface['passed'] or interface['calls']<1 or interface['maximum_absolute_difference']!=0 or
                interface['checkpoint_sha256']!=binding['checkpoint_sha256'] or interface['weights_sha256']!=binding['weights_sha256']):
                raise ValueError('Actual receiver interface did not match the new double model')
            if (interface['input_sha256']!=sha(Path(raw['output_dir'])/'ce_y_in.txt') or
                interface['output_sha256']!=sha(Path(raw['output_dir'])/'ce_shadow_h.txt')):
                raise ValueError('C++ interface comparison is bound to different receiver inputs')
            if load(row['interface_audit_file']) != interface:
                raise ValueError('Numerical comparison summary differs from its persisted report')
            compared_calls += interface['calls']
    # Missing CE at the fixed noisy points is not a numerical failure. Identical
    # receiver/model historical evidence above still proves the MCS3 interface.
    check_receiver_acceptance(rows)
    return dict(passed=True,config_sha256=sha(parent/'config.json'),planned_jobs=240,planned_trials=2400,
                diagnostic_trials_excluded=9,new_grid_compared_calls=compared_calls,
                inherited_exact_receiver_mcs3_acceptance=True,method_labels=cfg['method_labels'])


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('preflight','validate'))
    parser.add_argument('--run-dir',required=True)
    args=parser.parse_args()
    result=execute_preflight(args.run_dir) if args.action=='preflight' else validate_launch(args.run_dir)
    print(json.dumps(result,indent=2))


if __name__=='__main__': main()
