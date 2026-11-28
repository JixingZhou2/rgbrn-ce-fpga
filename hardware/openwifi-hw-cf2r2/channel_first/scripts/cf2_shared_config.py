"""Grouped-engine CF2 configuration and exact active RTL source inventory."""
from pathlib import Path
import argparse
import re

ARCHITECTURE='channel_first_spatial2_grouped'
SPATIAL_LANES=2
DEFAULT_ENGINE_PE=(64,64)
ENGINE_OWNERS=[[0,1,2,3],[4,5,6]]
CORE_RTL_FILES=(
    'arithmetic/ce_bnn_layers.sv','arithmetic/ce_bnn_prepost.sv',
    'arithmetic/ce_core_rtl_defs.vh','arithmetic/ce_snr_pc.sv',
    'ce_cf_accelerator.sv','ce_cf_stream.sv','cf_backend.sv','cf_binary_pe.sv',
    'cf_block_shared.sv','cf_bram.sv','cf_frontend.sv','cf_map.sv',
    'cf_map_spatial.sv','cf_pkg.sv')

def engine_config(value):
    try:
        values=[int(v.strip()) for v in value.split(',')]
    except (AttributeError,ValueError) as exc:
        raise argparse.ArgumentTypeError('engine-pe requires two comma-separated values, each 32 or 64') from exc
    if len(values)!=2 or any(v not in (32,64) for v in values):
        raise argparse.ArgumentTypeError('engine-pe requires two values, each 32 or 64')
    return values

def selected_rtl(cf):
    cf=Path(cf).resolve()
    if cf.name!='channel_first' or cf.parent.name!='openwifi-hw-cf2r2':
        raise ValueError('Expected the independent openwifi-hw-cf2r2/channel_first tree')
    actual={p.relative_to(cf/'rtl').as_posix() for p in (cf/'rtl').rglob('*')
            if p.is_file() and p.suffix in ('.v','.sv','.vh','.svh')}
    expected=set(CORE_RTL_FILES)
    # The paired-baseline unit test retains cf_block.sv, but grouped full-core
    # compilation deliberately excludes this unused alternative implementation.
    if not expected.issubset(actual) or actual-expected not in (set(),{'cf_block.sv'}):
        raise ValueError('Grouped core requires its exact 14 active RTL files; only unused cf_block.sv may remain alongside them')
    return [cf/'rtl'/name for name in CORE_RTL_FILES]

def require_engine_binding(record,expected):
    if not isinstance(record,dict) or record.get('architecture')!=ARCHITECTURE or type(record.get('spatial_lanes')) is not int or record.get('spatial_lanes')!=2 or record.get('banks_per_lane') is not True:
        raise RuntimeError('Record does not belong to the grouped-engine spatial2 architecture')
    values=record.get('engine_pe')
    if not isinstance(expected,(list,tuple)) or len(expected)!=2 or any(type(v) is not int or v not in (32,64) for v in expected):
        raise RuntimeError('Expected ENGINE_PE must specify two channel PE counts, each 32 or 64')
    if not isinstance(values,list) or len(values)!=2 or any(type(v) is not int or v not in (32,64) for v in values) or values!=list(expected):
        raise RuntimeError('Record ENGINE_PE differs from the requested two-engine configuration')

    owners=record.get('engine_owners')
    if (not isinstance(owners,list) or len(owners)!=2 or
        any(not isinstance(group,list) or any(type(k) is not int for k in group) for group in owners)
        or owners!=ENGINE_OWNERS):
        raise RuntimeError('Record logical ENGINE_OWNERS differs from the fixed grouped-engine mapping')

def require_grouped_sources(cf):
    """Reject old or ambiguous engine/owner declarations before tool execution.

    These are intentionally exact supported SV forms. Changing the ownership
    implementation requires updating and reviewing this identity contract.
    """
    cf=Path(cf)
    sources={}
    for name in ('ce_cf_accelerator.sv','ce_cf_stream.sv'):
        text=(cf/'rtl'/name).read_text(encoding='utf-8-sig')
        text=re.sub(r'/\*.*?\*/|//[^\n]*','',text,flags=re.S)
        if re.search(r'\bdefparam\b',text):
            raise RuntimeError('Grouped architecture forbids defparam overrides')
        compact=re.sub(r'\s+','',text)
        if len(re.findall(r"parameterintegerENGINE_PE\[0:1\]='\{64,64\}",compact))!=1:
            raise RuntimeError(name+': grouped ENGINE_PE must have literal defaults [64,64]')
        if len(re.findall(r'parameterintegerSPATIAL_LANES=2(?:,|\))',compact))!=1:
            raise RuntimeError(name+': grouped SPATIAL_LANES must be literal 2')
        sources[name]=compact
    top=sources['ce_cf_accelerator.sv']
    for fragment in ('for(genvare=0;e<2;e=e+1)begin:g_engine',
                     'localparamintegerOWNER_N=(e==0)?4:3;',
                     'localparamintegerOWNER_BASE=(e==0)?0:4;',
                     '.BLOCK_BASE(OWNER_BASE),.OWNERS(OWNER_N)',
                     '.PE_COUNT(ENGINE_PE[e])'):
        if top.count(fragment)!=1:
            raise RuntimeError('Grouped top has an unsupported engine/owner mapping: '+fragment)
    stream=sources['ce_cf_stream.sv']
    if stream.count('.SPATIAL_LANES(SPATIAL_LANES)')!=1 or stream.count('.ENGINE_PE(ENGINE_PE)')!=1:
        raise RuntimeError('Streaming wrapper does not forward the grouped architecture parameters exactly once')
    return {'architecture':ARCHITECTURE,'spatial_lanes':SPATIAL_LANES,
            'engine_pe_defaults':list(DEFAULT_ENGINE_PE),'engine_owners':ENGINE_OWNERS}

def grouped_coverage(log,frames,saturated):
    """Require direct physical execution, complete logical lifecycles and reset.

    Four/five phase reservations are deliberately not reported as four/five
    simultaneous computations. Logs from the older shared design cannot pass.
    """
    pattern=(r'CF-GROUPED-OVERLAP-PASS epoch=1 admitted=(\d+)/(\d+) queued=(\d+)/(\d+) '
             r'starts=(\d+)/(\d+) running=(\d+)/(\d+) engines=(\d+)/(\d+) '
             r'both_busy_queued_cycles=(\d+)/(\d+) writes=(\d+)/(\d+)')
    rows=re.findall(pattern,log)
    jobs=re.findall(r'CF-GROUPED-JOBS-PASS frames=(\d+) admitted=(\d+) started=(\d+) completed=(\d+) owners=4/3',log)
    resets=re.findall(r'CF-GROUPED-RESET-PASS running_engines=(\d+) queued=(\d+) cancelled_queued=(\d+) stale_events=(\d+) reset_checked_cycles=(\d+)',log)
    if len(rows)!=1 or len(jobs)!=1 or len(resets)!=1:
        raise RuntimeError('Missing or duplicate grouped execution/lifecycle/reset evidence')
    values=list(map(int,rows[0]))
    admitted,queued,starts,running,engines,both,writes=[values[k:k+2] for k in range(0,14,2)]
    if any(v<1 for v in admitted+starts+running+engines):
        raise RuntimeError('Grouped run omitted actual execution in a scheduler phase')
    if (admitted[0]>4 or admitted[1]>5 or starts[0]>2 or starts[1]>4 or
        running[0]>2 or running[1]>4 or any(e>2 for e in engines) or
        any(q>a for q,a in zip(queued,admitted)) or
        any(s>a or r>a for s,r,a in zip(starts,running,admitted)) or
        any(w>r for w,r in zip(writes,running))):
        raise RuntimeError('Grouped evidence reports impossible reservations or physical concurrency')
    if saturated and (admitted!=[4,5] or engines!=[2,2] or min(queued+both)<=0):
        raise RuntimeError('Saturated grouped run did not exercise both engines with queued work in both phases')
    if tuple(map(int,jobs[0]))!=(frames,frames*9,frames*9,frames*9):
        raise RuntimeError('Grouped logical jobs were not admitted, started and completed exactly once')
    reset_engines,reset_queued,cancelled,stale,reset_cycles=map(int,resets[0])
    if reset_engines!=2 or reset_queued<1 or cancelled!=reset_queued or stale!=0 or reset_cycles<1:
        raise RuntimeError('Grouped reset did not cancel real computations and pending queued jobs')
    return {'phase_reservation_peak':admitted,'queued_peak':queued,
            'same_cycle_actual_launch':starts,'actually_running_peak':running,
            'physical_block_engine_busy_peak':engines,'both_engines_busy_with_queue_cycles':both,
            'simultaneous_map_writes':writes,
            'logical_lifecycles':{'frames':frames,'admitted':frames*9,'started':frames*9,
                                  'completed':frames*9,'unique_frame_participant':True},
            'reset_cancellation':{'physical_engines_interrupted':reset_engines,
                                 'queued_jobs_cancelled':cancelled,'stale_events':0,
                                 'reset_checked_cycles':reset_cycles},
            'definition':'Reservations include queued tasks; actual launch/running and physical block busy are separate measurements'}
