"""Immutable cumulative TGn-B receiver curves from audited integer counts.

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
from verify_tgnb_mcs3_system_campaign import verify_campaign, require, load, SNRS

GROUP_KEYS=statistics.GROUP_KEYS
COUNT_KEYS=statistics.COUNT_KEYS
PACKET_FIELDS=(*GROUP_KEYS,'stage_index','packet_id','profile','channel_id','cluster_id','waveform_id',
               'packet_error','packet_success','payload_bit_errors','payload_observed_bits','payload_transmitted_bits',
               'payload_ber','payload_coverage','detected','preamble_detected','header_ok','psdu_complete','psdu_matches_tx','fcs_pass',
               'input_clipped_components')
FIGURES=tuple(stem+'.'+ext for stem in ('per_vs_snr','receiver_diagnostics') for ext in ('png','pdf','svg'))
PUBLIC_FILES={'summary.csv','summary.json','per_packet.csv','failure_reasons_counts.csv','report_zh.txt',
              'report_manifest.json',*FIGURES}
PRIVATE_MARKERS=re.compile(r'(?<![A-Za-z0-9])[A-Za-z]:[\\/]|(?:/home/|/mnt/|/Users/)|'
                           r'(?:sync_long|xsim|addr1|ce_core_weights|CE_EN|HT_KEEP|raw_case_json)',re.I)


def collect_audited_counts(parent, config, audit):
    records,jobs=[],[]
    for stage in audit['stage_audits']:
        run=Path(stage['run_dir']);child=load(run/'config.json');cases=load(run/'cases.json')
        require(file_sha256(run/'config.json')==stage['config_sha256'] and file_sha256(run/'cases.json')==stage['cases_sha256'],
                'Stage recipe changed after audit')
        for case in cases:
            require(file_sha256(case['manifest'])==case['manifest_sha256'],'Packet manifest changed after audit')
            truth={str(p['packet_id']):p for p in load(case['manifest'])['packets']}
            for method,mode in child['methods'].items():
                job_id=f'{method}__{case["case_id"]}';path=run/'job_results'/(job_id+'.json')
                require(file_sha256(path)==stage['job_sha256'][job_id], 'Job result changed after strict audit')
                result=load(path)
                jobs.append(dict(job_id=job_id,stage_index=stage['stage_index'],method=method,mode=mode,case_id=case['case_id'],
                                 scenario=case['scenario'],mcs=case['mcs'],snr_db=case['snr_db'],status='completed',
                                 planned_packets=10,completed_packets=10))
                for row in result['metrics']['per_packet']:
                    p=truth[str(row['packet_id'])]
                    records.append(dict(row,stage_index=stage['stage_index'],method=method,mode=mode,job_id=job_id,
                                        case_id=case['case_id'],scenario=case['scenario'],snr_db=case['snr_db'],
                                        input_clipped_components=p['clipped_components']))
    return records,jobs


def summarize_cumulative(config, records, jobs, *, through_stage, bootstrap_replicates=2000, seed=20261011):
    """Pure aggregation; no per-job rate is used in any combined numerator or denominator."""
    require(type(through_stage) is int and 1<=through_stage<=2, 'Invalid cumulative stage')
    require(tuple(map(float,config['snrs']))==SNRS and len(config['methods'])==3, 'Unexpected scientific grid')
    require(set(config['method_labels'])==set(config['methods']), 'Missing configured labels')
    n=100*through_stage;expected={(method,snr) for method in config['methods'] for snr in SNRS}
    require(len(jobs)==330*through_stage and len({j['job_id'] for j in jobs})==len(jobs), 'Cumulative job budget or identity differs')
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
    require(tuple(map(float,manifest['snrs']))==SNRS and manifest['points']==33
            and manifest['completed_jobs']==330*stage and manifest['transmitted_trials']==3300*stage,'Public scientific counts differ')
    with (root/'per_packet.csv').open(encoding='utf-8-sig',newline='') as f:packets=list(csv.DictReader(f))
    with (root/'summary.csv').open(encoding='utf-8-sig',newline='') as f:summary=list(csv.DictReader(f))
    require(len(packets)==3300*stage and len(summary)==33,'Public per-packet/table row count differs')
    grouped={};identities=set();cohorts={}
    for row in packets:
        key=(row['scenario'],int(row['mcs']),float(row['snr_db']),row['method'])
        require(key[0]=='tgn_b' and key[1]==3 and key[2] in SNRS and key[3] in methods,'Public packet outside declared grid')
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
    require(set(grouped)==indexed and len(indexed)==33,'Incomplete public condition grid')
    return dict(passed=True,files=len(actual),packets_per_point=manifest['packets_per_point'])


def build_report(parent_dir, out_dir, *, through_stage, bootstrap_replicates=2000, seed=20261011):
    parent,out=Path(parent_dir).resolve(),Path(out_dir).resolve()
    private=out.parent/(out.name+'_audit.json')
    require(not out.exists() and not private.exists(),'Choose new immutable report and audit paths')
    audit=verify_campaign(parent,through_stage=through_stage)
    require(audit['passed'] and audit['complete'],'Only strictly completed stages can be plotted')
    config=load(parent/'config.json')
    require(file_sha256(parent/'config.json')==audit['parent_config_sha256'],'Parent recipe changed after audit')
    records,jobs=collect_audited_counts(parent,config,audit)
    summary=summarize_cumulative(config,records,jobs,through_stage=through_stage,
                                 bootstrap_replicates=bootstrap_replicates,seed=seed)
    out.mkdir(parents=True,exist_ok=False)
    statistics.write_json(private,audit)
    statistics.write_csv(out/'summary.csv',summary,(*GROUP_KEYS,'method_label','transmitted_packets','packet_errors','per',
                                                  'payload_bit_errors','payload_observed_bits','payload_transmitted_bits','payload_ber','payload_coverage'))
    statistics.write_json(out/'summary.json',summary)
    statistics.write_csv(out/'per_packet.csv',[{k:r.get(k) for k in PACKET_FIELDS} for r in records],PACKET_FIELDS)
    failures=statistics.failure_reason_counts(records,summary)
    statistics.write_csv(out/'failure_reasons_counts.csv',failures,(*GROUP_KEYS,'transmitted_packets','packet_errors'))
    _plots(summary,config,out)
    n=through_stage*100
    lines=[('人工计数功能测试，不属于实验结果。' if config.get('test_fixture') is True else ''),f'TGn-B 完整接收链累计 {n} 包/每SNR/每方法结果','',
           f'已严格核验前 {through_stage} 个独立阶段；{len(jobs)} 个完成仿真任务，{len(records)} 次发送包试验。',
           '11个SNR：0/5/10/15/18/20/22/25/30/35/40 dB；SISO MCS3，124字节实验载荷加4字节FCS。',
           '信道采用官方 MATLAB WLAN Toolbox TGn-B、静态NLOS 10m；保持完整分数时延滤波，不按解码成功筛选。',
           '本结果来自完整接收器的联合功能仿真，不是板级硬件实测。',
           'SNR 为ADC前有效整包接收功率/所加复高斯噪声方差，不是Eb/N0或CE有效子载波SNR。',
           'Original openwifi CE使用原生HT-LTF重估和工程平滑；LS与新BNN使用双L-LTF。该比较不是相同训练观测下的估计器替换。',
           'PER分母为全部发送包；检测缺失、错误报头、缺失或错误载荷/FCS均保留。',
           '载荷BER仅在实际收到并能按字节索引对齐的载荷位上计算，必须结合观察覆盖率阅读；不报告译码前BER。',
           '累计结果重新求和错包数/发送包数和误比特数/观察位数，不平均阶段率；本实验两个阶段的包、信道和载荷身份无重复。',
           '本次MCS3沿用既有MCS7前200个信道和载荷身份以便比较；波形、噪声与全部接收执行重新生成，不把MCS7接收结果并入统计。',
           '阴影：PER为95% Wilson区间；BER为包/信道自助法95%区间，零误差或缺失观察可能无法估计。',
           f'零错包点的单侧95%二项上限为 {statistics.zero_error_upper(n):.4%}（n={n}）；零错包不等于真实错误概率为零。',
           '这是单个训练权重与有限信道样本的结果，不代表训练种子不确定性。','',
           'SNR | 方法 | 错包/发送 | PER | 误位/观察位 | 条件载荷BER | 覆盖率']
    for r in sorted(summary,key=lambda x:(x['snr_db'],list(config['methods']).index(x['method']))):
        ber='无可观察位' if r['payload_ber'] is None else f"{r['payload_ber']:.6g}"
        lines.append(f"{r['snr_db']:g} | {r['method_label']} | {r['packet_errors']}/{r['transmitted_packets']} | {r['per']:.4%} | "
                     f"{r['payload_bit_errors']}/{r['payload_observed_bits']} | {ber} | {r['payload_coverage']:.4%}")
    lines.extend(['','输入ADC饱和仍计入试验，不重采样：'])
    for method in config['methods']:
        selected=[r for r in summary if r['method']==method]
        lines.append(f"{config['method_labels'][method]}：{sum(r['input_clipped_packets'] for r in selected)} 个发送包含饱和，"
                     f"共 {sum(r['input_clipped_components'] for r in selected)} 个I/Q分量。")
    (out/'report_zh.txt').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    manifest=dict(schema_version=1,passed=True,status='complete',test_fixture=config.get('test_fixture') is True,
                  scope='New MCS3 receiver executions; channel and payload identities paired to MCS7, historical receiver trials excluded',
                  created_utc=datetime.now(timezone.utc).isoformat(),through_stage=through_stage,packets_per_point=n,
                  methods=config['methods'],method_labels=config['method_labels'],snrs=list(SNRS),scenario='tgn_b',mcs=3,
                  completed_jobs=len(jobs),transmitted_trials=len(records),points=len(summary),
                  strict_audit_sha256=file_sha256(private),bootstrap_replicates=bootstrap_replicates,bootstrap_seed=seed,
                  public_allowlist_only=True,artifacts_sha256={p.name:file_sha256(p) for p in out.iterdir() if p.is_file()})
    statistics.write_json(out/'report_manifest.json',manifest)
    checked=verify_public_report(out)
    # Completed input evidence must remain unchanged throughout plotting.
    require(file_sha256(parent/'config.json')==audit['parent_config_sha256'],'Recipe changed during report creation')
    for stage in audit['stage_audits']:
        for name,digest in stage['job_sha256'].items():
            require(file_sha256(Path(stage['run_dir'])/'job_results'/(name+'.json'))==digest,'Job changed during report creation')
    return dict(passed=True,through_stage=through_stage,packets_per_point=n,output_dir=str(out),
                manifest=str(out/'report_manifest.json'),private_audit=str(private),verification=checked)


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--run-dir',required=True);p.add_argument('--out',required=True);p.add_argument('--through-stage',type=int,required=True)
    p.add_argument('--bootstrap',type=int,default=2000);p.add_argument('--seed',type=int,default=20261011)
    a=p.parse_args(argv)
    print(json.dumps(build_report(a.run_dir,a.out,through_stage=a.through_stage,bootstrap_replicates=a.bootstrap,seed=a.seed),indent=2))


if __name__=='__main__':main()
