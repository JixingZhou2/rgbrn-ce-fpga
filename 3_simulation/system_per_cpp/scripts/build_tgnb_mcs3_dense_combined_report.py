"""Immutable combined original-grid plus dense-grid TGn-B MCS3 curves.

Existing and extension trials retain distinct SNR coordinates; never pool rates.

Public output is a small scientific allowlist. Raw receiver evidence and its
full provenance audit remain outside the public report directory.
"""
from __future__ import annotations

import argparse
from collections import Counter
import csv
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
import sys

ROOT=Path(__file__).resolve().parents[1]
for folder in (ROOT,ROOT/'scripts'):
    if str(folder) not in sys.path:sys.path.insert(0,str(folder))
import build_system_error_report as statistics
from paper_experiments.data import file_sha256
from verify_tgnb_mcs3_system_campaign import require, load
BASE_SNRS=(0.,5.,10.,15.,18.,20.,22.,25.,30.,35.,40.)
DENSE_SNRS=(7.,9.,11.,13.)
SNRS=tuple(sorted((*BASE_SNRS,*DENSE_SNRS)))

GROUP_KEYS=statistics.GROUP_KEYS
COUNT_KEYS=statistics.COUNT_KEYS
PACKET_FIELDS=(*GROUP_KEYS,'source_grid','stage_index','packet_id','profile','channel_id','cluster_id','waveform_id',
               'packet_error','packet_success','payload_bit_errors','payload_observed_bits','payload_transmitted_bits',
               'payload_ber','payload_coverage','detected','preamble_detected','header_ok','psdu_complete','psdu_matches_tx','fcs_pass',
               'input_clipped_components')
FIGURES=tuple(stem+'.'+ext for stem in ('per_vs_snr','receiver_diagnostics') for ext in ('png','pdf','svg'))
PUBLIC_FILES={'summary.csv','summary.json','per_packet.csv','failure_reasons_counts.csv','report_zh.txt',
              'report_manifest.json',*FIGURES}
PRIVATE_MARKERS=re.compile(r'(?<![A-Za-z0-9])[A-Za-z]:[\\/]|(?:/home/|/mnt/|/Users/)|'
                           r'(?:sync_long|xsim|addr1|ce_core_weights|CE_EN|HT_KEEP|raw_case_json)',re.I)


def summarize_cumulative(config, records, jobs, *, through_stage, bootstrap_replicates=2000, seed=20261011):
    """Pure aggregation; no per-job rate is used in any combined numerator or denominator."""
    require(type(through_stage) is int and 1<=through_stage<=2, 'Invalid cumulative stage')
    require(tuple(map(float,config['snrs']))==SNRS and len(config['methods'])==3, 'Unexpected scientific grid')
    require(set(config['method_labels'])==set(config['methods']), 'Missing configured labels')
    n=100*through_stage;expected={(method,snr) for method in config['methods'] for snr in SNRS}
    require(len(jobs)==450*through_stage and len({j['job_id'] for j in jobs})==len(jobs), 'Cumulative job budget or identity differs')
    by_job={j['job_id']:j for j in jobs};seen=set();counts=Counter();job_counts=Counter();cohorts={}
    for row in records:
        require(row['job_id'] in by_job, 'Unknown per-packet job')
        job=by_job[row['job_id']]
        require(job['status']=='completed' and job['planned_packets']==job['completed_packets']==10, 'Incomplete stage job')
        require(row['method'] in config['methods'] and row['mode']==config['methods'][row['method']], 'Method/mode mismatch')
        require(row['scenario']=='tgn_b' and row['profile']=='tgn_b_nlos' and row['mcs']==3, 'Unexpected physical scenario')
        require(all(row[k]==job[k] for k in (*GROUP_KEYS,'mode','stage_index','case_id')), 'Packet/job grouping differs')
        require(1<=row['stage_index']<=through_stage, 'Future or missing stage in cumulative curve')
        key=(row['method'],float(row['snr_db']));require(key in expected,'Unexpected SNR/method')
        require(row.get('source_grid')==('base_grid' if key[1] in BASE_SNRS else 'dense_grid'),'Wrong source grid')
        identity=(*key,str(row['packet_id']));require(identity not in seen,'Duplicate transmitted packet identity')
        seen.add(identity);counts[key]+=1;job_counts[row['job_id']]+=1
        for field in COUNT_KEYS:statistics._int_count(row[field],field)
        require(row['packet_error'] in (0,1) and row['payload_transmitted_bits']==992, 'Wrong PER/payload denominator')
        require(0<=row['payload_bit_errors']<=row['payload_observed_bits']<=992 and row['payload_observed_bits']%8==0,
                'Invalid observed payload bit counts')
        require(bool(row['packet_success']) != bool(row['packet_error']), 'Success/error indicators disagree')
        require(row['packet_error'] or row['payload_bit_errors']==0 and row['payload_observed_bits']==992, 'Success lacks complete correct payload')
        require(row['cluster_id']==row['channel_id'] and bool(row['waveform_id']), 'Missing actual channel cluster/waveform identity')
        statistics._int_count(row['input_clipped_components'],'input clipping')
        cohort=cohorts.setdefault((row['method'],row['stage_index']),{})
        frozen=(row['channel_id'],row['waveform_id'])
        require(row['packet_id'] not in cohort or cohort[row['packet_id']]==frozen, 'Identity changed across SNR')
        cohort[row['packet_id']]=frozen
        observed=row['payload_observed_bits']
        row['payload_ber']=row['payload_bit_errors']/observed if observed else None
        row['payload_coverage']=observed/992
    require(set(counts)==expected and set(counts.values())=={n}, 'Every plotted point requires the full cumulative denominator')
    require(set(job_counts)==set(by_job) and set(job_counts.values())=={10}, 'Every completed job must retain ten slots')
    reference=config['methods'].__iter__().__next__()
    for stage in range(1,through_stage+1):
        first=cohorts[(reference,stage)];require(len(first)==100,'Each stage must retain 100 identities')
        for method in config['methods']:
            require(cohorts[(method,stage)]==first,'Methods were not evaluated on identical packet/CIR realizations')
    for field in (0,1):
        values=[v[field] for stage in range(1,through_stage+1) for v in cohorts[(reference,stage)].values()]
        require(len(set(values))==n,'Independent stage cohorts share channel/waveform identities')
    summary=statistics.summarize_counts(records,jobs,bootstrap_replicates=bootstrap_replicates,seed=seed)
    for row in summary:
        require(row['transmitted_packets']==row['planned_packets']==n and row['status']=='complete','Incomplete cumulative point')
        selected=[p for p in records if all(p[k]==row[k] for k in GROUP_KEYS)]
        row.update(method_label=config['method_labels'][row['method']],cumulative_stages=through_stage,
                   input_clipped_components=sum(p['input_clipped_components'] for p in selected),
                   input_clipped_packets=sum(p['input_clipped_components']>0 for p in selected),
                   per_denominator='all independently transmitted packet slots; no detection-success selection',
                   ber_denominator='observed, aligned payload bits only; missing bits not imputed')
    return summary


def _plots(summary, config, out):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.ticker import PercentFormatter
    styles={'font.size':9,'svg.fonttype':'none','pdf.fonttype':42,'axes.spines.top':False,'axes.spines.right':False}
    colors=('#444444','#B66A15','#2468B4');markers=('o','s','^')
    n=summary[0]['transmitted_packets']
    prefix='ARTIFICIAL COUNTING FIXTURE\n' if config.get('test_fixture') is True else ''
    def draw(ax,field):
        for method,color,marker in zip(config['methods'],colors,markers):
            rows=sorted((r for r in summary if r['method']==method),key=lambda r:r['snr_db'])
            x=[r['snr_db'] for r in rows];y=[float('nan') if r[field] is None else r[field] for r in rows]
            ax.plot(x,y,color=color,marker=marker,ms=4,lw=1.5,label=config['method_labels'][method])
            if field=='per':lo,hi='per_wilson95_lower','per_wilson95_upper'
            elif field=='payload_ber':lo,hi='payload_ber_ci95_lower','payload_ber_ci95_upper'
            else:continue
            low=[float('nan') if r[lo] is None else r[lo] for r in rows]
            high=[float('nan') if r[hi] is None else r[hi] for r in rows]
            ax.fill_between(x,low,high,color=color,alpha=.14)
        ax.grid(alpha=.25);ax.set_xlim(0,40);ax.set_xticks((0,5,10,15,20,25,30,35,40))
        ax.set_xlabel('Received active-packet time-domain SNR (dB)')
        ax.yaxis.set_major_formatter(PercentFormatter(xmax=1))
    with plt.rc_context(styles):
        fig,ax=plt.subplots(figsize=(6.8,4.4));draw(ax,'per');ax.set_ylim(-.02,1.02)
        ax.set_ylabel('Packet error rate');ax.set_title(prefix+f'TGn-B SISO, MCS3; {n} packets per SNR and method')
        ax.legend(fontsize=8)
        fig.text(.5,.025,'Shading: 95% Wilson intervals. All transmitted slots are counted.\nOriginal: native HT-LTF update + smoothing; LS/BNN: paired L-LTF.',ha='center',fontsize=8)
        fig.tight_layout(rect=(0,.09,1,1))
        for ext in ('png','pdf','svg'):fig.savefig(out/('per_vs_snr.'+ext),dpi=300)
        plt.close(fig)
        fig,axes=plt.subplots(1,3,figsize=(12.4,3.8))
        if prefix:fig.suptitle(prefix.strip(),fontsize=10)
        for ax,field,title in zip(axes,('per','payload_ber','payload_coverage'),('Packet error rate','Observed payload BER','Observed payload coverage')):
            draw(ax,field);ax.set_title(title)
            upper=1.02
            if field=='payload_ber':
                values=[r[k] for r in summary for k in ('payload_ber','payload_ber_ci95_upper') if r[k] is not None]
                upper=min(1.02,max(.05,max(values,default=1.)*1.12))
            ax.set_ylim(-upper*.02,upper)
        axes[0].legend(fontsize=7)
        fig.text(.5,.02,f'TGn-B MCS3, n={n}/point. BER counts only observed aligned payload bits; absent observations are gaps.\nPER: Wilson 95%; BER: packet/channel bootstrap 95% when estimable; coverage uses all sent payload bits.',ha='center',fontsize=8)
        fig.tight_layout(rect=(0,.12,1,1))
        for ext in ('png','pdf','svg'):fig.savefig(out/('receiver_diagnostics.'+ext),dpi=300)
        plt.close(fig)


def verify_public_report(directory):
    root=Path(directory).resolve();manifest=load(root/'report_manifest.json')
    actual={p.relative_to(root).as_posix() for p in root.rglob('*') if p.is_file()}
    require(actual==PUBLIC_FILES,'Public report contains missing or unapproved files')
    require(set(manifest['artifacts_sha256'])==PUBLIC_FILES-{'report_manifest.json'},'Public artifact inventory differs')
    for name,digest in manifest['artifacts_sha256'].items():
        require(file_sha256(root/name)==digest,'Public report artifact changed')
    for name in PUBLIC_FILES:
        if Path(name).suffix in ('.json','.csv','.txt','.svg'):
            require(not PRIVATE_MARKERS.search((root/name).read_text(encoding='utf-8-sig')), 'Private implementation/path leakage in '+name)
    require(manifest.get('passed') is True and manifest.get('status')=='complete','Report completion audit is missing')
    require(manifest.get('scenario')=='tgn_b' and manifest.get('mcs')==3,'Public MCS3 experiment identity differs')
    stage=manifest['through_stage'];n=manifest['packets_per_point']
    require(type(stage) is int and 1<=stage<=2 and n==100*stage,'Public cumulative stage budget differs')
    methods=manifest['methods'];require(len(methods)==3 and set(methods)==set(manifest['method_labels']),'Public methods differ')
    require(tuple(map(float,manifest['snrs']))==SNRS and manifest['points']==45
            and manifest['completed_jobs']==450*stage and manifest['transmitted_trials']==4500*stage,'Public scientific counts differ')
    with (root/'per_packet.csv').open(encoding='utf-8-sig',newline='') as f:
        reader=csv.DictReader(f)
        require(set(reader.fieldnames)==set(PACKET_FIELDS),'Public packet field whitelist differs')
        packets=list(reader)
    with (root/'summary.csv').open(encoding='utf-8-sig',newline='') as f:summary=list(csv.DictReader(f))
    require(len(packets)==4500*stage and len(summary)==45,'Public per-packet/table row count differs')
    grouped={};identities=set();cohorts={}
    for row in packets:
        key=(row['scenario'],int(row['mcs']),float(row['snr_db']),row['method'])
        require(key[0]=='tgn_b' and key[1]==3 and key[2] in SNRS and key[3] in methods,'Public packet outside declared grid')
        require(row.get('source_grid')==('base_grid' if key[2] in BASE_SNRS else 'dense_grid'),'Public source grid differs')
        row['mcs']=key[1];row['snr_db']=key[2]
        for field in (*COUNT_KEYS,'stage_index','input_clipped_components'):row[field]=int(row[field])
        for field in ('packet_success','detected','preamble_detected','header_ok','psdu_complete','psdu_matches_tx','fcs_pass'):
            require(row[field] in ('True','False'),'Invalid public boolean')
            row[field]=row[field]=='True'
        require(1<=row['stage_index']<=stage and row['packet_error'] in (0,1) and row['payload_transmitted_bits']==992,
                'Public packet denominator differs')
        require(0<=row['payload_bit_errors']<=row['payload_observed_bits']<=992 and row['payload_observed_bits']%8==0,
                'Public bit counts differ')
        require(row['packet_success'] != bool(row['packet_error']) and (row['packet_error'] or row['payload_observed_bits']==992 and row['payload_bit_errors']==0),
                'Public success/payload contradicts PER')
        require(row['cluster_id']==row['channel_id'] and row['profile']=='tgn_b_nlos','Public channel identity differs')
        identity=(*key,row['packet_id']);require(identity not in identities,'Duplicate public transmitted identity');identities.add(identity)
        grouped.setdefault(key,[]).append(row)
        cell=cohorts.setdefault((key[2],key[3]),{})
        cell[row['packet_id']]=(row['stage_index'],row['channel_id'],row['waveform_id'])
    first=next(iter(cohorts.values()))
    require(all(cell==first for cell in cohorts.values()),'Public methods/SNR points do not share the same independent cohort')
    require(len({x[1] for x in first.values()})==n and len({x[2] for x in first.values()})==n,'Public stages reuse channel/waveform identities')
    require(Counter(x[0] for x in first.values())=={i:100 for i in range(1,stage+1)},'Public stage allocation differs')
    indexed=set()
    for row in summary:
        key=(row['scenario'],int(row['mcs']),float(row['snr_db']),row['method'])
        require(key in grouped and key not in indexed,'Duplicate/missing public summary group');indexed.add(key)
        samples=grouped[key];require(len(samples)==n,'Public point does not contain the declared packet budget')
        counts={'transmitted_packets':len(samples),'packet_errors':sum(p['packet_error'] for p in samples),
                **{k:sum(p[k] for p in samples) for k in ('payload_bit_errors','payload_observed_bits','payload_transmitted_bits')}}
        require(all(int(row[k])==v for k,v in counts.items()),'Public summary differs from integer per-packet counts')
        ratios=dict(per=counts['packet_errors']/n,payload_coverage=counts['payload_observed_bits']/counts['payload_transmitted_bits'],
                    payload_ber=counts['payload_bit_errors']/counts['payload_observed_bits'] if counts['payload_observed_bits'] else None)
        ci=statistics.wilson_interval(counts['packet_errors'],n)
        ratios.update(per_wilson95_lower=ci['lower'],per_wilson95_upper=ci['upper'])
        for field,expected in ratios.items():
            require(row[field]=='' if expected is None else math.isclose(float(row[field]),expected,rel_tol=1e-12,abs_tol=1e-15),
                    'Public rate/interval differs from integer counts: '+field)
    require(set(grouped)==indexed and len(indexed)==45,'Incomplete public condition grid')
    summary_json=load(root/'summary.json')
    require(len(summary_json)==len(summary),'Summary JSON row budget differs')
    for csv_row,json_row in zip(summary,summary_json):
        require(set(csv_row)==set(json_row) and all(csv_row[k]==('' if v is None else str(v)) for k,v in json_row.items()),
                'Summary JSON/CSV values disagree')
    with (root/'failure_reasons_counts.csv').open(encoding='utf-8-sig',newline='') as f:failures=list(csv.DictReader(f))
    expected_failures=public_failure_counts(packets,summary_json)
    require(len(failures)==len(expected_failures),'Failure count grid differs')
    for csv_row,expected in zip(failures,expected_failures):
        require(set(csv_row)==set(expected) and all(csv_row[k]==('' if v is None else str(v)) for k,v in expected.items()),
                'Failure counts do not reproduce from public packet observations')
    return dict(passed=True,files=len(actual),packets_per_point=manifest['packets_per_point'])


def verify_compatible_inputs(base, extension):
    """Require unchanged physical processing and identical clean packet identities."""
    from scripts.prepare_tgnb_mcs3_dense_assets import PAIRED_FIELDS
    fields=('methods','method_labels','batch_size','profiles','channel_model','cpp_reference_precision',
            'waveform_manifest_sha256','channel_bank_sha256','channel_bank_data_sha256',
            'guard_script_sha256','isolated_packet_trials','receiver_reset_samples','snr_definition',
            'equal_information','packets_per_snr_per_scenario','scenarios')
    require(all(k in base and k in extension and base[k]==extension[k] for k in fields),
            'Base/dense scientific protocol differs')
    require(tuple(base['snrs'])==BASE_SNRS and tuple(extension['snrs'])==DENSE_SNRS,'Two declared SNR grids required')
    require(base['seed']==20261011 and extension['seed']==20261012,'Distinct declared noise seeds required')
    require(base['method_bindings']==extension['method_bindings'],'Model/estimator/observation binding differs')
    scientific_sources=('scripts/system_error_rate_backend.py','scripts/system_error_window_guard.py',
                        'scripts/newmodel_guard_evidence.py','paper_experiments/system_error_metrics.py',
                        'paper_experiments/models.py','paper_experiments/cpp_reference.py',
                        'cesim_min/ce_dpi/ce_core.h','cesim_min/ce_dpi/ce_core_model.cpp')
    for name in scientific_sources:
        require(name in base['source_sha256'] and name in extension['source_sha256']
                and base['source_sha256'][name]==extension['source_sha256'][name],
                'Receiver scientific source differs: '+name)
    from scripts.receiver_snapshot_equivalence import compare_receiver_snapshot_sources
    backend_checks={}
    for method in base['methods']:
        left=Path(base['backend_paths'][method]).resolve()
        right=Path(extension['backend_paths'][method]).resolve()
        old_metadata=load(left/'backend.json');new_metadata=load(right/'backend.json')
        require(old_metadata['configuration']==new_metadata['configuration'],
                'Compiled receiver configuration differs')
        backend_checks[method]=compare_receiver_snapshot_sources(old_metadata,new_metadata,left,right)
    paired=[];noise_sets=[];artifact_hashes={}
    for cfg,snrs,seed,namespace in ((base,BASE_SNRS,20261011,'tgnb-mcs3-system-v1'),
                                   (extension,DENSE_SNRS,20261012,'tgnb-mcs3-dense-system-v1')):
        path=Path(cfg['prepared_cases_manifest']);require(file_sha256(path)==cfg['prepared_cases_manifest_sha256'],
                                                       'Prepared cases binding changed')
        artifact_hashes[str(path)]=file_sha256(path)
        identities={};noise=set();seen=set()
        for case in load(path):
            require(case['snr_db'] in snrs,'Input belongs to wrong SNR grid')
            require(file_sha256(case['manifest'])==case['manifest_sha256'],'Input manifest hash differs')
            manifest=load(case['manifest']);artifact_hashes[case['manifest']]=case['manifest_sha256']
            require(manifest['seed']==seed and manifest['noise_namespace']==namespace,'Noise namespace differs')
            for packet in manifest['packets']:
                index=packet['packet_index'];key=(case['snr_db'],index)
                require(key not in seen,'Duplicate input packet/SNR identity');seen.add(key)
                require(case['stage']==packet['stage']==1+index//100 and 0<=index<200,'Cohort allocation differs')
                identity={k:packet[k] for k in PAIRED_FIELDS}
                require(index not in identities or identities[index]==identity,'Clean identity changes across SNR')
                identities[index]=identity
                digest=packet['noise_realization_sha256']
                require(digest not in noise,'Within-grid repeated noise identity');noise.add(digest)
        require(seen=={(s,i) for s in snrs for i in range(200)},'Input grid incomplete')
        paired.append(identities);noise_sets.append(noise)
    require(paired[0]==paired[1] and len(paired[0])==200,'CIR/PSDU/clean waveform or power reference changed')
    require(not noise_sets[0]&noise_sets[1],'Base/dense noise identities overlap')
    return dict(passed=True,identical_clean_packet_identities=200,base_noise_identities=len(noise_sets[0]),
                dense_noise_identities=len(noise_sets[1]),noise_overlap=0,backend_checks=backend_checks,
                input_manifest_sha256=artifact_hashes,
                scope='Same receiver, model, CIR, payload and clean MCS3 waveform; four new SNR coordinates with independent noise')


def public_failure_counts(records,summary):
    # Keep reproducible scientific categories; raw internal tag dictionaries are
    # neither needed nor exported with the public packet-field whitelist.
    return [{k:v for k,v in row.items() if k!='raw_failure_reason_counts'}
            for row in statistics.failure_reason_counts(records,summary)]


def _verified_sources(base_dir,dense_dir):
    from scripts import verify_tgnb_mcs3_system_campaign as base_verify
    from scripts import verify_tgnb_mcs3_dense_system_campaign as dense_verify
    from scripts import run_tgnb_mcs3_system_campaign as base_runner
    from scripts import run_tgnb_mcs3_dense_system_campaign as dense_runner
    from scripts import build_tgnb_mcs3_system_report as base_report
    from scripts import build_tgnb_mcs3_dense_system_report as dense_report
    configs=[];audits=[];all_records=[];all_jobs=[];completions=[]
    for root,verifier,runner,report,grid,expected_jobs in (
            (Path(base_dir),base_verify,base_runner,base_report,'base_grid',660),
            (Path(dense_dir),dense_verify,dense_runner,dense_report,'dense_grid',240)):
        cfg=load(root/'config.json');progress=load(root/'campaign_progress.json')
        require(progress.get('status')=='completed' and progress.get('completed_jobs')==expected_jobs
                and progress.get('completed_packet_trials')==10*expected_jobs,'Only fully completed base and dense campaigns may be combined')
        audit=verifier.verify_campaign(root,through_stage=2)
        require(audit['passed'] and audit['complete'] and audit['completed_jobs']==expected_jobs
                and audit['checked_packet_trials']==expected_jobs*10,'Strict source audit did not prove complete budget')
        for stage in cfg['stages']:
            record=runner.verify_completion(root,stage['run_dir'])
            report.verify_public_report(Path(record['report_manifest']).parent)
            completions.append(dict(source_grid=grid,stage_index=stage['stage_index'],
                stage_completion=str(Path(stage['run_dir'])/'stage_completion.json'),
                stage_completion_sha256=file_sha256(Path(stage['run_dir'])/'stage_completion.json'),
                report_manifest_sha256=file_sha256(record['report_manifest'])))
        records,jobs=report.collect_audited_counts(root,cfg,audit)
        for row in records:row['source_grid']=grid
        configs.append(cfg);audits.append(audit);all_records.extend(records);all_jobs.extend(jobs)
    paired=verify_compatible_inputs(*configs)
    config=dict(configs[0],snrs=list(SNRS))
    audit=dict(passed=True,complete=True,source_audits=audits,stage_completions=completions,
               compatibility=paired,completed_jobs=900,checked_packet_trials=9000,
               scope='A union of two disjoint SNR grids, not additional packets pooled into an existing point')
    return config,all_records,all_jobs,audit


def build_report(base_run,dense_run,out_dir,*,bootstrap_replicates=2000,seed=20261012):
    out=Path(out_dir).resolve();private=out.parent/(out.name+'_audit.json')
    require(not out.exists() and not private.exists(),'Choose new immutable report and audit paths')
    config,records,jobs,audit=_verified_sources(base_run,dense_run)
    summary=summarize_cumulative(config,records,jobs,through_stage=2,
                                 bootstrap_replicates=bootstrap_replicates,seed=seed)
    require(len(summary)==45 and len(records)==9000 and len(jobs)==900,'Combined budget differs')
    out.mkdir(parents=True,exist_ok=False)
    statistics.write_json(private,audit)
    statistics.write_csv(out/'summary.csv',summary,(*GROUP_KEYS,'method_label','transmitted_packets','packet_errors','per',
        'payload_bit_errors','payload_observed_bits','payload_transmitted_bits','payload_ber','payload_coverage'))
    statistics.write_json(out/'summary.json',summary)
    statistics.write_csv(out/'per_packet.csv',[{k:r.get(k) for k in PACKET_FIELDS} for r in records],PACKET_FIELDS)
    statistics.write_csv(out/'failure_reasons_counts.csv',public_failure_counts(records,summary),
                         (*GROUP_KEYS,'transmitted_packets','packet_errors'))
    _plots(summary,config,out)
    lines=[('ARTIFICIAL COUNTING FIXTURE；人工计数测试，不是实验结果。' if config.get('test_fixture') else ''),
        'TGn-B MCS3 完整接收链：原网格与新增7/9/11/13 dB合并曲线',
        '共15个SNR、3种方法、每点200包；900个真实完成任务、9000次接收试验。',
        '这是两个互不重叠SNR网格的合并；各点仍为200包，没有平均旧/新PER，也没有复用接收试验。',
        '同一200个CIR、PSDU、MCS3干净波形及模型保持一致；新增网格噪声使用独立种子与命名空间。',
        'SISO、20MHz、Long GI、16-QAM、BCC 1/2（26Mbps），128字节PSDU含124字节载荷与4字节FCS。',
        '信道为官方MATLAB TGn-B静态NLOS 10m，保留完整分数时延FIR，不筛选成功接收包。',
        'SNR为ADC前活动整包接收功率/注入复高斯噪声方差；不是Eb/N0或CE有效子载波SNR。',
        'Original openwifi CE使用原生HT-LTF重估和自身平滑；LS/BNN使用双L-LTF，属于不同观测协议的系统对照。',
        'PER统计全部发送包；BER为BCC/Viterbi译码及解扰后可对齐观察载荷位，排除头和FCS，必须结合coverage。',
        '缺失观察不填零BER，不报告未验证的译码前BER。图中PER阴影为Wilson 95%，BER为包/信道bootstrap 95%。',
        '零错200包的单侧95%上界约1.49%，不能声称真实零错；功能联合仿真不等于硬件实测。',
        '保留所有SNR及不利结果；科学CSV中的source_grid区分原网格和新增网格。','',
        'SNR | 方法 | 错包/发送 | PER | 误位/观察位 | BER | coverage']
    for row in sorted(summary,key=lambda r:(r['snr_db'],list(config['methods']).index(r['method']))):
        ber='无观察' if row['payload_ber'] is None else f"{row['payload_ber']:.6g}"
        lines.append(f"{row['snr_db']:g} | {row['method_label']} | {row['packet_errors']}/200 | {row['per']:.4%} | "
                     f"{row['payload_bit_errors']}/{row['payload_observed_bits']} | {ber} | {row['payload_coverage']:.4%}")
    (out/'report_zh.txt').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    manifest=dict(schema_version=1,passed=True,status='complete',test_fixture=config.get('test_fixture') is True,
        scope='Union of verified base_grid and dense_grid at disjoint SNR values; exactly 200 transmitted packets per point',
        created_utc=datetime.now(timezone.utc).isoformat(),through_stage=2,packets_per_point=200,
        methods=config['methods'],method_labels=config['method_labels'],snrs=list(SNRS),scenario='tgn_b',mcs=3,
        completed_jobs=900,transmitted_trials=9000,points=45,strict_audit_sha256=file_sha256(private),
        bootstrap_replicates=bootstrap_replicates,bootstrap_seed=seed,public_allowlist_only=True,
        artifacts_sha256={p.name:file_sha256(p) for p in out.iterdir() if p.is_file()})
    statistics.write_json(out/'report_manifest.json',manifest)
    checked=verify_public_report(out)
    # Recheck immutable counts/recipes after plotting without rerunning receivers.
    for root,source in zip((Path(base_run),Path(dense_run)),audit['source_audits']):
        require(file_sha256(root/'config.json')==source['parent_config_sha256'],'Source recipe changed while reporting')
        for stage in source['stage_audits']:
            for name,digest in stage['job_sha256'].items():
                require(file_sha256(Path(stage['run_dir'])/'job_results'/(name+'.json'))==digest,'Source result changed while reporting')
    for path,digest in audit['compatibility']['input_manifest_sha256'].items():
        require(file_sha256(path)==digest,'Source input changed while reporting')
    return dict(passed=True,output_dir=str(out),manifest=str(out/'report_manifest.json'),private_audit=str(private),verification=checked)


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base-run',required=True);parser.add_argument('--dense-run',required=True)
    parser.add_argument('--out',required=True);parser.add_argument('--bootstrap',type=int,default=2000)
    parser.add_argument('--seed',type=int,default=20261012);args=parser.parse_args(argv)
    print(json.dumps(build_report(args.base_run,args.dense_run,args.out,
        bootstrap_replicates=args.bootstrap,seed=args.seed),indent=2))


if __name__=='__main__':main()
