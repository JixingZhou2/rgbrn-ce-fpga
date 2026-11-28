"""Strict read-only audits for two independent 100-packet TGn-B stages."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import zlib

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
for folder in (ROOT, ROOT / 'scripts'):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
from paper_experiments.data import file_sha256, _fingerprint
from paper_experiments.tgnb_mcs3_dense_stimuli import load_channel_bank, fir_sha256, IMPLEMENTATION, SNR_DEFINITION
from paper_experiments.system_error_metrics import analyze_case
from run_system_error_rate import load, _verify_raw_case
from newmodel_guard_evidence import verify_guard_evidence
from verify_newmodel_system_error_campaign import _verify_backend_manifest, _verify_native_runtime

SNRS = (7., 9., 11., 13.)
REQUIRED_METHODS = {'ls': 0, 'original_openwifi': -1, 'binary_cpp': 1}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def _hashes(config):
    snapshots = Path(config['source_snapshot_root']).resolve()
    require(bool(config['source_sha256']), 'Missing frozen implementation inventory')
    require(set(config['source_sha256']) == set(config['source_snapshot_sha256']), 'Source inventory differs from snapshot')
    for relative, digest in config['source_sha256'].items():
        rel = Path(relative)
        require(not rel.is_absolute() and '..' not in rel.parts, 'Unsafe source snapshot path')
        require(file_sha256(ROOT / rel) == digest == config['source_snapshot_sha256'][relative]
                == file_sha256(snapshots / rel), 'Frozen implementation changed: ' + relative)
    require(bool(config['input_sha256']), 'Missing frozen input inventory')
    for path, digest in config['input_sha256'].items():
        require(file_sha256(path) == digest, 'Frozen input changed: ' + path)


def validate_method_bindings(config):
    """Keep method labels and model identities separate from runtime DPI modes."""
    methods = config['methods']
    require(methods == REQUIRED_METHODS, 'Expected LS, native Original, and new TGn-B BNN')
    require(set(config['method_labels']) == set(methods) == set(config['method_bindings']), 'Method declarations differ')
    require(len(set(config['method_labels'].values())) == len(methods), 'Method labels must be distinct')
    for name, mode in methods.items():
        spec = config['method_bindings'][name]
        require(spec.get('mode', mode) == mode, 'Method-specific runtime mode differs')
        for kind in ('checkpoint', 'weights'):
            require(file_sha256(spec[kind]) == spec[kind+'_sha256'], 'Method-specific ' + kind + ' changed: ' + name)
        if mode == 1:
            require(spec.get('cpp_reference_precision', config.get('cpp_reference_precision')) == 'double',
                    'BNN receiver must use the declared FP64 C++ implementation')
            binding = spec['weight_binding']
            require(binding['checkpoint_sha256'] == spec['checkpoint_sha256']
                    and binding['weights_sha256'] == spec['weights_sha256'], 'Header/checkpoint binding differs')
            require(file_sha256(spec['cpp_report']) == spec['cpp_report_sha256'], 'C++ validation report changed')
            cpp = load(spec['cpp_report'])
            require(cpp['checkpoint_sha256'] == spec['checkpoint_sha256'] and cpp['weight_binding'] == binding,
                    'Numerical validation belongs to another model')
            for check in ('double_pointwise', 'int16_io_round_clip_double', 'all_predictions_finite'):
                require(cpp['checks'].get(check) is True, 'Required FP64 numerical check failed: ' + check)
    return methods


def method_config(config, method):
    return {**config, **config['method_bindings'][method]}


def planned_packets(config, cases):
    """Validate actual immutable transmitted identities, never infer denominators from received headers."""
    index_start, index_stop = config['packet_index_start'], config['packet_index_stop']
    require(index_stop-index_start == 100 and index_start in (0,100), 'Each stage requires its own 100 packet indices')
    require(config['stage_index'] == index_start//100+1, 'Stage/index allocation differs')
    require(config['packets_per_snr_per_scenario'] == 100 and config['batch_size'] == 10, 'Stage packet budget differs')
    require(tuple(map(float,config['snrs'])) == SNRS and config['scenarios'] == [{'scenario':'tgn_b','mcs':3,'count':100}],
            'Expected the declared TGn-B MCS3 four-SNR grid')
    require(config['profiles'] == ['tgn_b_nlos'], 'TGn-B may not be relabeled synthetic profiles')
    require(len(cases) == 40 and len({c['case_id'] for c in cases}) == 40, 'Expected 40 distinct ten-packet cases')
    require(config.get('isolated_packet_trials') is True, 'Packet trials require independent receiver resets')
    bank=load_channel_bank(config['channel_bank'])
    require(len(bank['cirs'])==300 and bank['manifest_sha256']==config['channel_bank_sha256'], 'Independent system bank differs')
    by_snr, stable, manifests = {}, {}, {}
    for case in cases:
        require(case['case_id'].startswith(f"stage{config['stage_index']:02d}"), 'Shared backend case names require stage prefixes')
        require(case['scenario']=='tgn_b' and case['mcs']==3 and float(case['snr_db']) in SNRS, 'Case outside TGn-B grid')
        require(case['packet_count']==10, 'Each simulation must contain exactly ten transmissions')
        for kind in ('stimulus','manifest'):
            require(file_sha256(case[kind]) == case[kind+'_sha256'], 'Trial input changed: ' + case['case_id'])
        manifest = load(case['manifest'])
        manifests[case['case_id']] = manifest
        require(manifest.get('seed')==20261012 and manifest.get('noise_namespace')=='tgnb-mcs3-dense-system-v1',
                'Dense noise seed or namespace differs')
        require(manifest.get('scenario') == 'tgn_b' and float(manifest['snr_db']) == float(case['snr_db']), 'Manifest condition differs')
        require(manifest.get('channel_model')=='TGn-B' and manifest.get('channel_implementation')==IMPLEMENTATION,
                'Manifest is not the declared official TGn-B channel')
        require(manifest.get('channel_bank_manifest_sha256')==bank['manifest_sha256']
                and manifest.get('channel_bank_data_sha256')==bank['data_sha256'], 'Manifest channel bank binding differs')
        require(manifest.get('receiver_selection_applied') is False and manifest.get('detection_selection_applied') is False,
                'System trials may not be selected using receiver success')
        require(manifest.get('snr_definition')==SNR_DEFINITION, 'System SNR reference differs')
        require(manifest.get('isolated_packet_trials') is True and manifest['stride_samples']==case['stride_samples']
                and manifest.get('receiver_reset_samples')==20, 'Packet isolation protocol differs')
        require(type(manifest.get('clipped_components')) is int and manifest['clipped_components']>=0
                and manifest['clipped_components']==sum(p['clipped_components'] for p in manifest['packets']),
                'ADC clipping totals disagree; clipped trials must remain in the experiment')
        require(len(manifest['packets'])==10, 'Packet manifest omits transmitted slots')
        require({p['slot_index'] for p in manifest['packets']}==set(range(10)), 'Transmitted slot indices duplicate or have gaps')
        ids=by_snr.setdefault(float(case['snr_db']),{})
        for packet in manifest['packets']:
            i=packet['packet_index']
            require(type(i) is int and index_start<=i<index_stop and i not in ids, 'Duplicated/out-of-range transmitted index')
            require(packet['profile']=='tgn_b_nlos' and packet['mcs']==3, 'Packet channel/MCS differs')
            require(type(packet['clipped_components']) is int and packet['clipped_components']>=0, 'Invalid ADC clipping count')
            require(packet.get('stage')==config['stage_index'] and packet.get('bank_index')==i and packet.get('bank_split')=='system',
                    'Packet belongs to another stage/channel bank split')
            require(packet.get('channel_seed')==int(bank['seeds'][i]) and packet.get('channel_id')==f"tgnb300:matlab:{int(bank['seeds'][i])}",
                    'Packet is not bound to its independent MATLAB realization')
            require(packet.get('channel_bank_manifest_sha256')==bank['manifest_sha256']
                    and packet.get('channel_bank_data_sha256')==bank['data_sha256'], 'Packet channel bank binding differs')
            actual_cir=np.asarray(packet['cir_real'])+1j*np.asarray(packet['cir_imag'])
            require(np.array_equal(actual_cir,bank['cirs'][i]) and packet.get('cir_double_sha256')==fir_sha256(bank['cirs'][i])
                    and packet.get('channel_fingerprint')==_fingerprint(bank['cirs'][i]), 'Actual FIR differs from official independent bank')
            for field in ('packet_id','waveform_id','channel_id','channel_fingerprint'):
                require(bool(packet.get(field)), 'Missing independent transmitted identity: '+field)
            payload,psdu=bytes.fromhex(packet['payload_hex']),bytes.fromhex(packet['psdu_hex'])
            require(len(payload)==124 and psdu==payload+zlib.crc32(payload).to_bytes(4,'little'), 'Expected payload124 + valid FCS4 truth')
            slot=packet['slot_index'];stride=case['stride_samples']
            require(packet['slot_start_sample']==slot*stride and packet['slot_end_sample']==(slot+1)*stride and 0<=slot<10,
                    'Invalid transmitted slot')
            frozen={k:packet[k] for k in ('packet_id','waveform_id','channel_id','channel_fingerprint','profile','payload_hex','psdu_hex')}
            require(i not in stable or stable[i]==frozen, 'Packet/CIR/PSDU identity changes across SNR')
            stable[i]=frozen;ids[i]=frozen
    require(set(by_snr)==set(SNRS) and all(set(d)==set(range(index_start,index_stop)) for d in by_snr.values()),
            'Each SNR must contain all 100 independent stage transmissions')
    for field in ('packet_id','waveform_id','channel_id','channel_fingerprint','psdu_hex'):
        require(len({d[field] for d in stable.values()})==100, 'Repeated independent '+field+' within stage')
    return manifests,stable


def _stage_parent(run, config):
    parent=Path(config['parent_run_dir']).resolve();p=load(parent/'config.json')
    from prepare_tgnb_mcs3_dense_system_campaign import validate_recipe
    validate_recipe(parent)
    require(file_sha256(parent/'config.json')==config['parent_config_sha256'], 'Parent recipe changed')
    require(p.get('pipeline')=='tgnb_mcs3_dense_system_campaign_v1', 'Unexpected parent campaign')
    rows=[s for s in p['stages'] if s['stage_index']==config['stage_index']]
    require(len(rows)==1 and Path(rows[0]['run_dir']).resolve()==run, 'Stage belongs to another parent')
    for key in ('packet_index_start','packet_index_stop'):
        require(rows[0][key]==config[key], 'Parent/child transmitted index range differs')
    for key in ('methods','method_labels','method_bindings','backend_paths','backend_guards','guard_script_sha256',
                'source_sha256','source_snapshot_sha256','source_snapshot_root','input_sha256','snrs','profiles',
                'channel_bank','channel_bank_sha256','channel_bank_data_sha256','waveform_manifest','waveform_manifest_sha256'):
        require(config[key]==p[key], 'Parent/child identity differs: '+key)
    return parent,p


def verify_stage(run_dir, *, allow_partial=False):
    run=Path(run_dir).resolve();config=load(run/'config.json');cases=load(run/'cases.json')
    parent,_=_stage_parent(run,config)
    from validate_tgnb_mcs3_dense_system_launch import validate_launch
    launch_check=validate_launch(parent)
    _hashes(config);methods=validate_method_bindings(config)
    require(file_sha256(run/'cases.json')==config['cases_sha256'], 'Stage cases changed')
    manifests,identities=planned_packets(config,cases)
    backend_checks={}
    for method,mode in methods.items():
        worker=Path(config['backend_paths'][method]).resolve()
        require(worker==parent/'backends'/method, 'Backend belongs to another method or campaign')
        manifest=load(worker/'backend.json')
        backend_checks[method]=_verify_backend_manifest(manifest,method,method_config(config,method))
        require(manifest['weights']['source_sha256']==config['method_bindings'][method]['weights_sha256'], 'Compiled header provenance differs')
        if mode==1:
            require(manifest['weights']['checkpoint_binding']==config['method_bindings'][method]['weight_binding'], 'Compiled BNN has another checkpoint')
            require(manifest['configuration'].get('CE_arithmetic')=='C++ double with INT16 interfaces', 'Compiled arithmetic differs')
    expected={f'{m}__{c["case_id"]}' for m in methods for c in cases}
    actual={p.stem for p in (run/'job_results').glob('*.json')}
    require(actual<=expected, 'Unrecognized job results')
    missing=[];jobs={};groups=Counter();guard=Counter();native=Counter();seen=set()
    for case in cases:
        plan=manifests[case['case_id']]
        packet_truth={str(p['packet_id']):p for p in plan['packets']}
        for method,mode in methods.items():
            name=f'{method}__{case["case_id"]}';path=run/'job_results'/(name+'.json')
            if not path.exists():missing.append(name);continue
            result=load(path)
            for key,value in dict(status='completed',method=method,mode=mode,case_id=case['case_id'],scenario=case['scenario'],
                                  mcs=case['mcs'],snr_db=case['snr_db'],packet_count=10,packet_manifest=case['manifest'],
                                  packet_manifest_sha256=case['manifest_sha256']).items():
                require(result.get(key)==value, 'Completed job metadata differs: '+name+':'+key)
            raw_path=Path(result['raw_case_json']).resolve()
            require(file_sha256(raw_path)==result['raw_case_sha256'], 'Raw result manifest changed')
            raw=load(raw_path);worker=Path(config['backend_paths'][method]).resolve()
            _verify_raw_case(raw,raw_path,case,mode,method_config(config,method),worker)
            require(raw.get('execution',{}).get('exit_code')==0, 'Receiver execution did not exit successfully')
            counts=verify_guard_evidence(raw,config,worker);guard.update(counts)
            if mode==1:
                require(raw['weights']['checkpoint_binding']==config['method_bindings'][method]['weight_binding'], 'Raw BNN checkpoint binding differs')
            metrics=analyze_case(raw['output_dir'],plan,bootstrap_replicates=0)
            require(metrics==result['metrics'], 'Metrics do not reproduce from raw receiver observations')
            require(len(metrics['per_packet'])==10, 'Every transmitted slot must remain in PER denominator')
            success=sum(bool(p['packet_success']) for p in metrics['per_packet'])
            require(success<=counts['accepts'] and success*128<=counts['ltf_inputs'], 'Successful packets lack monitored LTF evidence')
            if mode==-1:
                n=_verify_native_runtime(raw,plan,metrics)
                native.update({k:v for k,v in n.items() if isinstance(v,int)})
            for packet in metrics['per_packet']:
                identity=(method,float(case['snr_db']),str(packet['packet_id']))
                require(identity not in seen and identity[-1] in packet_truth, 'Duplicated/unplanned observed packet')
                truth=packet_truth[identity[-1]]
                for field in ('channel_id','waveform_id','profile','mcs'):
                    require(packet[field]==truth[field], 'Observed packet identity differs: '+field)
                seen.add(identity);groups[(method,float(case['snr_db']))]+=1
            jobs[name]=file_sha256(path)
    complete=not missing;progress=load(run/'campaign_progress.json')
    if complete:
        require(progress['status']=='completed' and progress['completed_jobs']==120
                and progress['completed_packet_trials']==1200 and progress['total_packet_trials']==1200,
                'Completed stage progress differs from strict trial counts')
        require(len(groups)==12 and set(groups.values())=={100}, 'Final stage per-point denominator differs')
    else:
        require(allow_partial, f'{len(missing)} stage jobs remain unfinished')
    return dict(passed=True,complete=complete,stage_index=config['stage_index'],checked_utc=datetime.now(timezone.utc).isoformat(),
                run_dir=str(run),config_sha256=file_sha256(run/'config.json'),cases_sha256=config['cases_sha256'],
                completed_jobs=len(jobs),planned_jobs=120,checked_packet_trials=sum(groups.values()),pending_jobs=len(missing),
                methods=methods,method_labels=config['method_labels'],backend_checks=backend_checks,launch_check=launch_check,
                guard_counts=dict(guard),native_counts=dict(native),job_sha256=jobs,
                transmitted_identities={str(k):v for k,v in identities.items()},
                scope='Raw receiver observations reproduced; errors are outcomes, not audit failures; no pre-FEC metric')


def verify_campaign(parent_dir, *, through_stage=None, allow_partial=False):
    parent=Path(parent_dir).resolve();config=load(parent/'config.json')
    require(config.get('pipeline')=='tgnb_mcs3_dense_system_campaign_v1', 'Unexpected parent pipeline')
    stages=sorted(config['stages'],key=lambda s:s['stage_index'])
    require([s['stage_index'] for s in stages]==[1,2], 'Exactly two consecutive stages required')
    require(all(s['packet_index_start']==100*(s['stage_index']-1) and s['packet_index_stop']==100*s['stage_index']
                and s['packet_count']==100 for s in stages), 'Parent stage quotas overlap or leave gaps')
    last=2 if through_stage is None else through_stage
    require(type(last) is int and 1<=last<=2, 'through_stage must be 1 or 2')
    audits=[];seen={k:set() for k in ('packet_id','waveform_id','channel_id','channel_fingerprint','psdu_hex')}
    for stage in stages[:last]:
        audit=verify_stage(stage['run_dir'],allow_partial=allow_partial)
        for field,used in seen.items():
            values={r[field] for r in audit['transmitted_identities'].values()}
            require(not values & used, 'Independent stages share '+field)
            used.update(values)
        audits.append(audit)
    complete=all(a['complete'] for a in audits)
    return dict(passed=True,complete=complete,checked_utc=datetime.now(timezone.utc).isoformat(),
                parent_config_sha256=file_sha256(parent/'config.json'),through_stage=last,
                packets_per_point=last*100 if complete else None,completed_jobs=sum(a['completed_jobs'] for a in audits),
                checked_packet_trials=sum(a['checked_packet_trials'] for a in audits),stage_audits=audits,
                disjoint_stage_identities={k:len(v) for k,v in seen.items()},
                scope='Dense MCS3 only; same prior 200 CIRs, PSDUs and clean waveforms, independent noise and fresh receiver executions')


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--run-dir',required=True);p.add_argument('--out',required=True)
    p.add_argument('--stage',action='store_true',help='Audit one child stage rather than its parent')
    p.add_argument('--through-stage',type=int);p.add_argument('--allow-partial',action='store_true')
    a=p.parse_args(argv);out=Path(a.out)
    if out.exists():raise FileExistsError(out)
    try:
        result=verify_stage(a.run_dir,allow_partial=a.allow_partial) if a.stage else verify_campaign(a.run_dir,through_stage=a.through_stage,allow_partial=a.allow_partial)
    except Exception as exc:
        result=dict(passed=False,complete=False,error=str(exc),checked_utc=datetime.now(timezone.utc).isoformat())
    out.parent.mkdir(parents=True,exist_ok=True)
    with out.open('x',encoding='utf-8') as f:json.dump(result,f,indent=2,allow_nan=False);f.write('\n')
    print(json.dumps({k:v for k,v in result.items() if k not in ('stage_audits','transmitted_identities','job_sha256')},indent=2))
    return 0 if result['passed'] else 1


if __name__=='__main__':raise SystemExit(main())
