"""Fail-closed audit of routed Vivado OOC implementation evidence.

Reads reports only. PASS_OOC means the checks in this report passed under the
stated OOC interface constraints; it never means board/CDC/radio signoff.
Unknown formats and missing reports are INCOMPLETE, not successful checks.
"""
from __future__ import annotations
import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re

TIMING_FIELDS = ('WNS','TNS','setup_failing_endpoints','setup_total_endpoints',
                 'WHS','THS','hold_failing_endpoints','hold_total_endpoints',
                 'WPWS','TPWS','pulse_failing_endpoints','pulse_total_endpoints')
CHECKS = ('no_clock','constant_clock','pulse_width_clock','unconstrained_internal_endpoints',
          'no_input_delay','no_output_delay','multiple_clock','generated_clocks','loops',
          'partial_input_delay','partial_output_delay','latch_loops')
BOARD_ONLY_RULES = {'NSTD-1','UCIO-1'}


class ReportError(ValueError):
    pass


def number(value):
    try:
        result=float(str(value).replace(',',''))
    except (ValueError,TypeError) as exc:
        raise ReportError('Invalid numeric value: '+str(value)) from exc
    if not math.isfinite(result):
        raise ReportError('Nonfinite numeric value: '+str(value))
    return result


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()


def metadata(text):
    return {key.strip():value.strip() for key,value in
            re.findall(r'^\|\s*(Design State|Design|Device|Command|Tool Version)\s*:\s*(.+)$',text,re.M)}


def parse_check_timing(text):
    values={}
    for name,count in re.findall(r'^\s*\d+\. checking ([a-z_]+)\s*\((\d+)\)',text,re.M):
        count=int(count)
        if name in values and values[name]!=count:
            raise ReportError('Conflicting check_timing count: '+name)
        values[name]=count
    missing=set(CHECKS)-values.keys()
    if missing:
        raise ReportError('Missing check_timing categories: '+', '.join(sorted(missing)))
    return values


def parse_timing(text):
    lines=text.splitlines()
    start=next((i for i,line in enumerate(lines) if 'WNS(ns)' in line and 'WPWS(ns)' in line),None)
    if start is None:
        raise ReportError('Missing combined setup/hold/pulse summary')
    values=None
    for line in lines[start+1:start+7]:
        parts=line.split()
        if len(parts)==12 and re.match(r'^[-+\d.]',parts[0]) and set(parts[0])!={'-'}:
            values=[number(part) for part in parts]
            break
    if values is None:
        raise ReportError('Unrecognized timing summary row')
    result=dict(zip(TIMING_FIELDS,values))
    for field in TIMING_FIELDS:
        if field.endswith('endpoints'):
            if result[field]<0 or result[field]!=int(result[field]):
                raise ReportError('Invalid endpoint count: '+field)
            result[field]=int(result[field])
    clocks=[]
    for name,rise,fall,period,freq in re.findall(
            r'^\s*(\S+)\s+\{\s*([-+\d.]+)\s+([-+\d.]+)\s*\}\s+([-+\d.]+)\s+([-+\d.]+)\s*$',text,re.M):
        clocks.append({'name':name,'rise_ns':number(rise),'fall_ns':number(fall),
                       'period_ns':number(period),'frequency_MHz':number(freq)})
    if not clocks:
        raise ReportError('Missing clock summary')
    result.update(clocks=clocks,metadata=metadata(text),check_timing=parse_check_timing(text),
                  io_paths_ignored=bool(re.search(r'Ignore I/O Paths\s*:\s*Yes',text)),
                  explicit_timing_failure='Timing constraints are not met.' in text)
    return result


def parse_route(text):
    counts={}
    for label,count in re.findall(r'# of ([a-zA-Z /-]+)\.+\s*:\s*([\d,]+)\s*:',text):
        label=label.strip().lower()
        value=int(count.replace(',',''))
        if label in counts and counts[label]!=value:
            raise ReportError('Conflicting route count: '+label)
        counts[label]=value
    if counts.get('routable nets')==0:
        counts.setdefault('fully routed nets',0)
    required={'logical nets','nets not needing routing','routable nets','fully routed nets','nets with routing errors'}
    if required-counts.keys():
        raise ReportError('Missing route status counts: '+', '.join(sorted(required-counts.keys())))
    return counts


def parse_drc(text):
    match=re.search(r'Checks found:\s*(\d+)',text)
    if not match:
        raise ReportError('Missing DRC total violation count')
    total=int(match[1])
    rows=[]
    for line in text.splitlines():
        cells=[item.strip() for item in line.strip().strip('|').split('|')]
        if len(cells)==4 and re.fullmatch(r'[A-Z][A-Z0-9_-]*-\d+',cells[0]):
            if cells[1] not in ('Error','Critical Warning','Warning','Advisory','Info') or not cells[3].isdigit():
                raise ReportError('Unknown DRC severity/count: '+line)
            rows.append({'rule':cells[0],'severity':cells[1],'description':cells[2],'count':int(cells[3])})
    if sum(row['count'] for row in rows)!=total or len({r['rule'] for r in rows})!=len(rows):
        raise ReportError('DRC rule table does not match total')
    return {'total':total,'rules':rows,'metadata':metadata(text)}


def parse_utilization(text):
    resources,primitives={},{}
    for line in text.splitlines():
        if not line.strip().startswith('|'):
            continue
        cells=[item.strip() for item in line.strip().strip('|').split('|')]
        label=cells[0].rstrip('*').strip()
        if len(cells)>=6 and re.fullmatch(r'[\d,.]+',cells[1]) and re.fullmatch(r'[\d,.]+',cells[4]):
            row={'used':number(cells[1]),'available':number(cells[4])}
            if label in resources and resources[label]!=row:
                raise ReportError('Conflicting utilization row: '+label)
            resources[label]=row
        if len(cells)==3 and re.fullmatch(r'(?:LUT\w*|FD\w*|RAMB\w*|DSP48\w*|I?O?BUF\w*|IBUFCTRL|DIFFINBUF)',label) and cells[1].isdigit():
            primitives[label]=int(cells[1])
    required={'CLB LUTs','CLB Registers','Block RAM Tile','DSPs'}
    if required-resources.keys():
        raise ReportError('Missing flat utilization resources: '+', '.join(sorted(required-resources.keys())))
    match=re.search(r'^\d+\. Black Boxes\s*\n[-]+\s*\n(.*?)(?=^\d+\. |\Z)',text,re.M|re.S)
    if not match:
        raise ReportError('Missing Black Boxes section')
    blackboxes=[]
    for line in match[1].splitlines():
        cells=[item.strip() for item in line.strip().strip('|').split('|')]
        if len(cells)==2 and cells[1].isdigit():
            blackboxes.append({'name':cells[0],'count':int(cells[1])})
    return {'resources':resources,'primitives':primitives,'blackboxes':blackboxes,
            'blackbox_count':sum(row['count'] for row in blackboxes),'metadata':metadata(text)}


def parse_pulse(text):
    """Only accept recognizable pulse reports; final aggregate is cross-checked."""
    if not re.search(r'Pulse Width|pulse.width',text,re.I):
        raise ReportError('Unrecognized pulse-width report')
    # Vivado may emit only a clean-result sentence with -all_violators.
    clean=bool(re.search(r'no\s+(?:pulse.width\s+)?(?:violations|violat\w*\s+\w*|failing\s+checks)',text,re.I))
    rows=[]
    for line in text.splitlines():
        match=re.match(r'^\s*(Min Period|Max Period|Low Pulse Width|High Pulse Width)\s+(.+)$',line)
        if not match:
            continue
        parts=match[2].split()
        # Corner, library pin, reference pin, required, actual, slack, ...
        if len(parts)<6:
            raise ReportError('Malformed pulse-width row')
        rows.append({'type':match[1],'required_ns':number(parts[3]),
                     'actual_ns':number(parts[4]),'slack_ns':number(parts[5])})
    # Vivado 2025.2 was directly probed: when there are no violations,
    # -all_violators produces the complete report header and title, then EOF.
    # Accept this exact shape only, and require the summary's positive total
    # pulse-check count/zero failures in the combined audit.
    after_title=re.split(r'^Pulse Width Report\s*$',text,flags=re.M)
    empty_all_violators=(len(after_title)==2 and not after_title[1].strip() and
                         'report_pulse_width -all_violators' in metadata(text).get('Command',''))
    if not rows and not clean and not empty_all_violators:
        raise ReportError('Pulse report has neither recognized checks nor explicit clean result')
    return {'checks':rows,'explicit_clean':clean,'empty_all_violators_report':empty_all_violators,
            'negative_checks':sum(row['slack_ns']<0 for row in rows),
            'metadata':metadata(text)}


def parse_properties(text):
    """Read report_property output without evaluating any Tcl from it."""
    if not re.search(r'^Property\s+Type\s+Read-only\s+Value\s*$',text,re.M):
        raise ReportError('Missing report_property column header')
    properties={}
    for name,kind,readonly,value in re.findall(
            r'^([A-Z][A-Z0-9_.]*)[ \t]+(\S+)[ \t]+(true|false)[ \t]*([^\r\n]*)\r?$',text,re.M):
        if name in properties:
            raise ReportError('Duplicate property: '+name)
        properties[name]={'type':kind,'read_only':readonly=='true','value':value.strip()}
    if not properties or 'CLASS' not in properties or 'NAME' not in properties:
        raise ReportError('Property report has no object identity')
    return properties


def parse_internal_paths(text):
    """Validate the reported path subset, not coverage of every register pair."""
    info=metadata(text)
    command=info.get('Command','')
    if not all(option in command for option in ('report_timing','-from ','-to ','-path_type full_clock_expanded')):
        raise ReportError('Internal timing report lacks explicit endpoint/full-clock selection')
    delay=re.search(r'-delay_type\s+(min|max)(?:\s|$)',command)
    if not delay:
        raise ReportError('Missing separate min/max path selection')
    paths=[]
    sections=re.split(r'^Slack \((MET|VIOLATED)\)\s*:\s*([-+\d.]+)ns[^\r\n]*$',text,flags=re.M)
    for offset in range(1,len(sections),3):
        state,slack,body=sections[offset:offset+3]
        slack=number(slack)
        source=re.search(r'^\s*Source:\s*([^\r\n]+)\r?\n\s*\(([^\r\n]+)\)',body,re.M)
        dest=re.search(r'^\s*Destination:\s*([^\r\n]+)\r?\n\s*\(([^\r\n]+)\)',body,re.M)
        kind=re.search(r'^\s*Path Type:\s*(Setup|Hold)\s*\((Max|Min)\b',body,re.M)
        group=re.search(r'^\s*Path Group:\s*(\S+)',body,re.M)
        if not source or not dest or not kind or not group:
            raise ReportError('Incomplete internal timing path')
        descriptions=(source[2],dest[2])
        sequential=all(re.search(r'(?:rising|falling) edge-triggered cell \S+ clocked by clk\b',value)
                       for value in descriptions)
        expected=('Setup','Max') if delay[1]=='max' else ('Hold','Min')
        if not sequential or tuple(kind.groups())!=expected or group[1]!='clk':
            raise ReportError('Internal path is not a same-clk sequential path of the requested type')
        if (state=='VIOLATED')!=(slack<0):
            raise ReportError('Path violation label disagrees with numeric slack')
        paths.append({'source':source[1].strip(),'destination':dest[1].strip(),'slack_ns':slack,'type':kind[1]})
    if not paths:
        raise ReportError('No internal sequential timing paths were reported')
    return {'delay_type':delay[1],'reported_paths':len(paths),'worst_slack_ns':min(p['slack_ns'] for p in paths),
            'paths':paths,'metadata':info}


def parse_ooc_constraints(text):
    """Require setup-only extra margin and default hold modeling; reject extras."""
    lines=[line.strip() for line in text.splitlines() if line.strip() and not line.lstrip().startswith('#')]
    patterns={
        'period_ns':r'create_clock -name clk -period ([-+\d.]+) \[get_ports clk\]',
        'clock_site':r'set_property HD\.CLK_SRC (BUFG\w*_X\d+Y\d+) \[get_ports clk\]',
        'propagated':r'set_propagated_clock \[get_clocks clk\]',
        'setup_uncertainty_ns':r'set_clock_uncertainty -setup ([-+\d.]+) \[get_clocks clk\]',
        'input_max_ns':r'set_input_delay -clock clk -max ([-+\d.]+) \[get_ports -filter \{DIRECTION == IN && NAME != clk\}\]',
        'input_min_ns':r'set_input_delay -clock clk -min ([-+\d.]+) \[get_ports -filter \{DIRECTION == IN && NAME != clk\}\]',
        'output_max_ns':r'set_output_delay -clock clk -max ([-+\d.]+) \[all_outputs\]',
        'output_min_ns':r'set_output_delay -clock clk -min ([-+\d.]+) \[all_outputs\]',
    }
    parsed={}
    for line in lines:
        found=[(key,re.fullmatch(pattern,line)) for key,pattern in patterns.items()]
        found=[(key,match) for key,match in found if match]
        if len(found)!=1 or found[0][0] in parsed:
            raise ReportError('Unknown, duplicate, or exceptional timing constraint: '+line)
        key,match=found[0]
        parsed[key]=True if key=='propagated' else match[1] if key=='clock_site' else number(match[1])
    if parsed.keys()!=patterns.keys():
        raise ReportError('Incomplete generated OOC constraint policy')
    return parsed


def audit_implementation(directory: Path, review: Path | None=None) -> dict:
    directory=Path(directory).resolve()
    evidence,gates={},[]
    def gate(name,status,details):
        gates.append({'name':name,'status':status,'details':details})
    def read(name,parser):
        path=directory/name
        if not path.is_file():
            gate(name,'INCOMPLETE','Missing file');return None
        evidence[name]={'sha256':sha(path),'bytes':path.stat().st_size}
        try:
            return parser(path.read_text(encoding='utf-8-sig',errors='strict'))
        except (ValueError,KeyError,TypeError,UnicodeError) as exc:
            gate(name,'INCOMPLETE',str(exc));return None
    result_name='route_result.json' if (directory/'route_result.json').exists() else 'build_result.json'
    config_name='route_input.json' if (directory/'route_input.json').exists() else 'build_config.json'
    result=read(result_name,json.loads)
    config=read(config_name,json.loads)
    timing=read('reports/timing_route.rpt',parse_timing)
    checks=read('reports/check_timing_route.rpt',parse_check_timing)
    route=read('reports/route_status.rpt',parse_route)
    pulse=read('reports/pulse_width.rpt',parse_pulse)
    drc=read('reports/drc.rpt',parse_drc)
    utilization=read('reports/utilization_route_flat.rpt',parse_utilization)
    clock_context=read('clock_context.json',json.loads)
    clock_properties=read('reports/clock_properties.rpt',parse_properties)
    port_properties=read('reports/clock_port_properties.rpt',parse_properties)
    site_properties=read('reports/clock_site_properties.rpt',parse_properties)
    constraints=read('timing.xdc',parse_ooc_constraints)
    identities={}
    for name in ('timing_route.rpt','check_timing_route.rpt','pulse_width.rpt','drc.rpt','utilization_route_flat.rpt'):
        path=directory/'reports'/name
        if path.is_file():
            identities[name]=metadata(path.read_text(encoding='utf-8-sig',errors='replace'))
    if len(identities)==5:
        names={value.get('Design') for value in identities.values()}
        devices={ '-'.join(value.get('Device','').split('-')[:2]) for value in identities.values() }
        valid=(len(names)==1 and None not in names and len(devices)==1 and '' not in devices and
               all(value.get('Design State') in ('Routed','Fully Routed') for value in identities.values()))
        gate('report_design_identity','PASS' if valid else 'FAIL',identities)
    reviews={}
    if review is not None:
        try:
            document=json.loads(Path(review).read_text(encoding='utf-8-sig'))
            evidence['review']={'path':str(Path(review).resolve()),'sha256':sha(Path(review))}
            if document.get('drc_report_sha256')!=evidence.get('reports/drc.rpt',{}).get('sha256'):
                raise ReportError('DRC review is not bound to this report hash')
            reviews=document['reviewed_rules']
            if not isinstance(reviews,dict):
                raise ReportError('reviewed_rules must be an object')
        except (OSError,ValueError,KeyError) as exc:
            gate('drc_review','FAIL',str(exc));reviews={}
    ooc=isinstance(config,dict) and config.get('mode')=='out_of_context'
    if result is not None and config is not None:
        valid=isinstance(result,dict) and isinstance(config,dict)
        valid=valid and result.get('status') in ('COMPLETED','PASS') and result.get('stage')=='route'
        valid=valid and config.get('false_paths') is False and config.get('multicycle_paths') is False
        gate('completed_route_and_constraint_policy','PASS' if valid else 'FAIL',
             {'result_status':result.get('status') if isinstance(result,dict) else None,'mode':config.get('mode') if isinstance(config,dict) else None,
              'stage':result.get('stage') if isinstance(result,dict) else None,'no_false_or_multicycle_exceptions_declared':valid})
        if not ooc:
            gate('scope','NEEDS_REVIEW','This auditor supports OOC CE evidence; board-specific signoff is not inferred.')
    if clock_context is not None:
        # These values must be queried from the opened routed design by the
        # producer, not just copied from command-line intent. The clock helper
        # emits a hash-bound report alongside this JSON for manual inspection.
        required=('port','clock','hd_clk_src','propagated','is_virtual','period_ns','site_exists','source_kind','clock_region')
        if not isinstance(clock_context,dict) or any(key not in clock_context for key in required):
            gate('external_OOC_clock_context','INCOMPLETE','Missing queried clock context fields')
        else:
            try:
                valid=(clock_context['port']=='clk' and clock_context['clock']=='clk' and
                       isinstance(clock_context['hd_clk_src'],str) and
                       re.fullmatch(r'BUFG\w*_X\d+Y\d+',clock_context['hd_clk_src']) is not None and
                       clock_context['propagated'] is True and clock_context['site_exists'] is True and
                       clock_context['is_virtual'] is False and
                       clock_context['source_kind']=='external_global_ooc' and
                       isinstance(config,dict) and abs(number(clock_context['period_ns'])-number(config['period_ns']))<=0.000001)
                gate('external_OOC_clock_context','PASS' if valid else 'FAIL',clock_context)
            except (ValueError,KeyError,TypeError) as exc:
                gate('external_OOC_clock_context','INCOMPLETE',str(exc))
    if all(value is not None for value in (clock_properties,port_properties,site_properties,clock_context)):
        try:
            def prop(document,key):
                if key not in document:
                    raise ReportError('Missing property: '+key)
                return document[key]['value']
            okay=(prop(clock_properties,'CLASS')=='clock' and prop(clock_properties,'NAME')==clock_context['clock'] and
                  prop(clock_properties,'IS_PROPAGATED')=='1' and prop(clock_properties,'IS_VIRTUAL')=='0' and
                  prop(clock_properties,'SOURCE_PINS')==clock_context['port'] and
                  abs(number(prop(clock_properties,'PERIOD'))-number(clock_context['period_ns']))<=0.000001 and
                  prop(port_properties,'CLASS')=='port' and prop(port_properties,'NAME')==clock_context['port'] and
                  prop(port_properties,'DIRECTION')=='IN' and prop(port_properties,'HD.CLK_SRC')==clock_context['hd_clk_src'] and
                  prop(site_properties,'CLASS')=='site' and prop(site_properties,'NAME')==clock_context['hd_clk_src'])
            # Site report schemas differ across Vivado versions; bind additional
            # physical properties whenever this tool version exposes them.
            if 'CLOCK_REGION' in site_properties:
                okay=okay and prop(site_properties,'CLOCK_REGION')==clock_context['clock_region']
            if 'SITE_TYPE' in site_properties:
                okay=okay and prop(site_properties,'SITE_TYPE').startswith('BUFG')
            if 'PRIMARY_SITE_TYPE' in site_properties:
                okay=okay and prop(site_properties,'PRIMARY_SITE_TYPE').startswith('BUFG')
            gate('queried_clock_property_consistency','PASS' if okay else 'FAIL',
                 {'clock':clock_properties,'port':port_properties,'site':site_properties})
        except (KeyError,ValueError,TypeError) as exc:
            gate('queried_clock_property_consistency','INCOMPLETE',str(exc))
    if constraints is not None and isinstance(config,dict) and isinstance(clock_context,dict):
        try:
            period=number(config['period_ns'])
            okay=(abs(constraints['period_ns']-period)<=0.000001 and
                  constraints['clock_site']==config['clock_site']==clock_context['hd_clk_src'] and
                  config.get('clock_uncertainty_scope')=='setup_only' and
                  config.get('hold_uncertainty_model')=='vivado_default' and
                  abs(constraints['setup_uncertainty_ns']-period*number(config['clock_uncertainty_fraction']))<=0.000001 and
                  all(abs(constraints[k]-period*number(config['io_delay_fraction']))<=0.000001 for k in ('input_max_ns','output_max_ns')) and
                  constraints['input_min_ns']==constraints['output_min_ns']==0 and
                  constraints['setup_uncertainty_ns']>0 and constraints['input_max_ns']>0)
            gate('recorded_OOC_constraints','PASS' if okay else 'FAIL',constraints)
        except (KeyError,ValueError,TypeError) as exc:
            gate('recorded_OOC_constraints','INCOMPLETE',str(exc))
    checkpoint=directory/'routed.dcp'
    if checkpoint.is_file() and checkpoint.stat().st_size:
        evidence['routed.dcp']={'sha256':sha(checkpoint),'bytes':checkpoint.stat().st_size}
        gate('routed_checkpoint','PASS','Nonempty checkpoint is bound by SHA256; reports remain the timing evidence.')
    else:
        gate('routed_checkpoint','INCOMPLETE','Missing or empty routed checkpoint')
    if timing:
        bad=[]
        for slack,total,fail,count in (('WNS','TNS','setup_failing_endpoints','setup_total_endpoints'),
                                      ('WHS','THS','hold_failing_endpoints','hold_total_endpoints'),
                                      ('WPWS','TPWS','pulse_failing_endpoints','pulse_total_endpoints')):
            if timing[slack]<0 or timing[total]!=0 or timing[fail]!=0 or timing[count]<=0:
                bad.append(slack)
        if timing['explicit_timing_failure'] or timing['io_paths_ignored']:
            bad.append('explicit_failure_or_ignored_IO')
        if timing['metadata'].get('Design State') not in ('Routed','Fully Routed'):
            bad.append('not_routed_design_state')
        gate('setup_hold_pulse_aggregate','FAIL' if bad else 'PASS',{'failed_checks':bad,**{k:timing[k] for k in TIMING_FIELDS}})
        if checks is not None:
            nonzero={k:v for k,v in checks.items() if v}
            gate('clock_and_constraint_coverage','FAIL' if nonzero or checks!=timing['check_timing'] else 'PASS',
                 {'nonzero_check_timing':nonzero,'separate_report_matches_summary':checks==timing['check_timing'],'counts':checks})
        if isinstance(result,dict) and isinstance(config,dict):
            try:
                period=number(config['period_ns'])
                clocks=timing['clocks']
                okay=period>0 and len(clocks)==1 and clocks[0]['name']=='clk'
                okay=okay and abs(clocks[0]['period_ns']-period)<=0.000001 and abs(number(result['period_ns'])-period)<=0.000001
                okay=okay and abs(clocks[0]['frequency_MHz']-1000/period)<=0.0011
                okay=okay and all(abs(number(result[key])-timing[field])<=0.0011
                                  for key,field in (('setup_slack_ns','WNS'),('hold_slack_ns','WHS')))
                gate('clock_and_summary_consistency','PASS' if okay else 'FAIL',{'clocks':clocks,'period_ns':period})
            except (KeyError,ValueError,TypeError) as exc:
                gate('clock_and_summary_consistency','INCOMPLETE',str(exc))
    if pulse:
        gate('pulse_width_report','FAIL' if pulse['negative_checks'] else 'PASS',pulse)
    if route:
        okay=route['routable nets']>0 and route['fully routed nets']==route['routable nets'] and route['nets with routing errors']==0
        okay=okay and route['logical nets']==route['nets not needing routing']+route['routable nets']
        other_bad={key:value for key,value in route.items() if value and
                   any(word in key for word in ('unrouted','partially routed','routing conflicts','routing errors','unplaced','no placed'))}
        gate('routing_complete','PASS' if okay and not other_bad else 'FAIL',route)
    no_iobuf=False
    if utilization:
        resources=utilization['resources'];primitives=utilization['primitives']
        no_iobuf=resources.get('Bonded IOB',{}).get('used')==0 and not any(
            count for name,count in primitives.items() if re.match(r'(?:IBUF|OBUF|IOBUF|IBUFCTRL|DIFFINBUF)',name))
        over={key:value for key,value in resources.items() if value['used']>value['available']}
        board_over={key:over.pop(key) for key in list(over) if ooc and no_iobuf and key in ('Bonded IOB','Bonded IPADs','Bonded OPADs')}
        positive=all(resources[key]['used']>0 for key in ('CLB LUTs','CLB Registers','Block RAM Tile','DSPs'))
        state_ok=utilization['metadata'].get('Design State') in ('Routed','Fully Routed')
        gate('physical_resources','PASS' if positive and state_ok and not over else 'FAIL',
             {'resources':resources,'primitives':primitives,'over_capacity':over,
              'ooc_board_resources_not_applicable':board_over,'positive_CE_logic_BRAM_DSP':positive})
        blackboxes=utilization['blackbox_count']
        if isinstance(result,dict) and 'blackbox_count' in result and result['blackbox_count']!=blackboxes:
            gate('blackbox_count_consistency','FAIL',{'json':result['blackbox_count'],'report':blackboxes})
        gate('no_blackboxes','PASS' if blackboxes==0 else 'FAIL',utilization['blackboxes'])
        if isinstance(result,dict):
            mismatches={}
            for key in ('RAMB18E2','RAMB36E2','DSP48E2'):
                if key not in result or result[key]!=primitives.get(key,0):
                    mismatches[key]={'json':result.get(key),'report':primitives.get(key,0)}
            for key,prefix in (('LUT_primitives','LUT'),('FF_primitives','FD')):
                if key in result and result[key]!=sum(v for k,v in primitives.items() if k.startswith(prefix)):
                    mismatches[key]={'json':result[key],'report':sum(v for k,v in primitives.items() if k.startswith(prefix))}
            gate('resource_summary_consistency','FAIL' if mismatches else 'PASS',mismatches)
    if drc:
        failures,pending,not_applicable,accepted=[],[],[],[]
        for row in drc['rules']:
            rule=row['rule']
            if row['count']==0:
                continue
            if ooc and no_iobuf and rule in BOARD_ONLY_RULES:
                not_applicable.append({**row,'reason':'OOC design has no physical I/O buffers; board pins/IO standards are outside this scope.'})
            elif row['severity'] in ('Error','Critical Warning'):
                failures.append(row)
            elif rule in reviews:
                note=reviews[rule]
                if (isinstance(note,dict) and note.get('count')==row['count'] and
                    note.get('severity')==row['severity'] and isinstance(note.get('reason'),str) and note['reason'].strip()):
                    accepted.append({**row,'review_reason':note['reason']})
                else:
                    pending.append({**row,'invalid_review':True})
            else:
                pending.append(row)
        gate('DRC','FAIL' if failures else 'NEEDS_REVIEW' if pending else 'PASS',
             {'failures':failures,'requires_review':pending,'reviewed':accepted,'not_applicable':not_applicable,'total':drc['total']})
        if drc['metadata'].get('Design State') not in ('Routed','Fully Routed'):
            gate('DRC_design_state','FAIL',drc['metadata'])
    internal={'status':'NOT_REPORTED','scope':'Optional same-clk register-to-register path diagnostics',
              'does_not_waive_interface_timing':True}
    internal_files=('reports/internal_setup_paths.rpt','reports/internal_hold_paths.rpt')
    declared=any((directory/name).exists() for name in internal_files) or (isinstance(result,dict) and
                 any(key in result for key in ('internal_setup_slack_ns','internal_hold_slack_ns')))
    if declared:
        setup=read(internal_files[0],parse_internal_paths)
        hold=read(internal_files[1],parse_internal_paths)
        internal['status']='INCOMPLETE'
        if setup is not None and hold is not None:
            internal.update(setup=setup,hold=hold)
            correct=(setup['delay_type']=='max' and hold['delay_type']=='min' and timing is not None and
                     all(item['metadata'].get('Design')==timing['metadata'].get('Design') and
                         item['metadata'].get('Design State') in ('Routed','Fully Routed') for item in (setup,hold)))
            for key,item in (('internal_setup_slack_ns',setup),('internal_hold_slack_ns',hold)):
                if isinstance(result,dict) and key in result:
                    try:
                        correct=correct and abs(number(result[key])-item['worst_slack_ns'])<=0.0011
                    except (ValueError,TypeError):
                        correct=False
            internal['summary_consistent']=correct
            internal['status']='PASS_REPORTED_INTERNAL_PATHS' if correct and min(setup['worst_slack_ns'],hold['worst_slack_ns'])>=0 else 'FAIL'
            gate('optional_internal_timing_consistency','PASS' if correct else 'FAIL',
                 {'setup_ns':setup['worst_slack_ns'],'hold_ns':hold['worst_slack_ns'],'summary_consistent':correct})
            # A global clean report cannot be consistent with a failing path
            # from that same design, even though this subset is diagnostic.
            if correct and internal['status']=='FAIL':
                gate('reported_internal_path_violation','FAIL','A reported same-clock register path has negative slack.')
    states={item['status'] for item in gates}
    status=next((state for state in ('FAIL','INCOMPLETE','NEEDS_REVIEW') if state in states),'PASS_OOC')
    return {'schema_version':1,'status':status,'checked_at':datetime.now(timezone.utc).isoformat(),
            'directory':str(directory),'scope':'Single-clock routed standalone CE OOC implementation',
            'board_signoff':False,'CDC_signoff':False,'full_receiver_signoff':False,
            'gates':gates,'evidence':evidence,'internal_reg_to_reg':internal,
            'limitations':['Reports are hashed, and metrics are cross-checked; this does not re-open/re-time the DCP.',
                           'PASS_OOC applies only to the recorded clock/interface budget, not physical board I/O or CDC.',
                           'Optional internal path reports are a reported worst-path subset, not independent interface/CDC signoff.',
                           'DRC warnings/advisories require explicit count/severity/reason review bound to the report hash.']}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory',type=Path)
    parser.add_argument('--review',type=Path,help='Optional DRC review JSON bound to the exact report SHA256')
    parser.add_argument('--output',type=Path,help='Defaults to <directory>/implementation_audit.json')
    args=parser.parse_args()
    result=audit_implementation(args.directory,args.review)
    output=args.output or args.directory/'implementation_audit.json'
    output.write_text(json.dumps(result,indent=2,ensure_ascii=False,allow_nan=False)+'\n',encoding='utf-8')
    print(result['status']+' '+str(output))
    return {'PASS_OOC':0,'FAIL':1,'INCOMPLETE':2,'NEEDS_REVIEW':3}[result['status']]


if __name__=='__main__':
    raise SystemExit(main())
