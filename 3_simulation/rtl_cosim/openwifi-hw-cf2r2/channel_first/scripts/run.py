"""One checkpoint -> export + full pipeline simulation, optionally route.

Examples:
  python run.py model.pt
  python run.py --checkpoint model.pt --banks 32 --frames 16 --traffic isolated
  python run.py model.pt --implement --period-ns 5

Every invocation creates a new private output directory. Implementation uses
the six MEM files exported by THIS simulation, then verifies the captured
build parameters and RTL against the simulated snapshot. Exit codes: 0 for
simulation success, 1 for failure, 2 for invalid arguments, 3 when route is
complete but full timing signoff still requires review.
"""
from __future__ import annotations
import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import uuid

CF = Path(__file__).resolve().parents[1]
ROOT = CF.parent.parent
from cf2_shared_config import ARCHITECTURE,SPATIAL_LANES,DEFAULT_ENGINE_PE,ENGINE_OWNERS,CORE_RTL_FILES,engine_config,require_engine_binding
sys.path.append(str(next(p for p in CF.parents if (p/'tools'/'repo_root.py').is_file())/'tools'))
import repo_root as rr
MEMORIES = ('bnn_affine.mem', 'bnn_fp_layers.mem', 'bnn_rprelu.mem',
            'bnn_rsign.mem', 'bnn_snr.mem', 'bnn_weights.mem')


def sha(path: Path) -> str:
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def read_json(path: Path) -> dict:
    with path.open(encoding='utf-8-sig') as stream:
        result = json.load(stream)
    if not isinstance(result, dict):
        raise RuntimeError('Expected a JSON object: '+str(path))
    return result


def write_json(path: Path, value: dict):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False)+'\n', encoding='utf-8')


def banks_config(value: str) -> list[int]:
    try:
        banks = [int(v.strip()) for v in value.split(',')]
    except ValueError as exc:
        raise argparse.ArgumentTypeError('banks must be integers separated by commas') from exc
    if len(banks)==1:
        banks = [banks[0] if i%2==0 else min(banks[0],4) for i in range(15)]
    if len(banks)!=15 or any(v not in ((1,2,4) if i%2 else (1,2,4,8,16,32,64))
                            for i,v in enumerate(banks)):
        raise argparse.ArgumentTypeError('use one full-map bank count or fifteen counts: even indices 1/2/4/8/16/32/64, odd indices 1/2/4')
    return banks


def tool_path(path: Path):
    # Vivado's existing Windows launchers use ASCII batch files and Tcl-braced
    # paths. Reject characters those downstream launchers cannot quote safely.
    text = str(path)
    if not text.isascii() or any(c in text for c in '\r\n"%!^&|<>{}'):
        raise ValueError('Tool/output paths must be ASCII and cannot contain batch/Tcl metacharacters: '+text)


def private_output(path: Path) -> Path:
    path = path.resolve()
    roots = (CF/'validation', CF/'project', ROOT/'verification')
    if not any(path != base.resolve() and path.is_relative_to(base.resolve()) for base in roots):
        raise ValueError('--out must name a new directory under channel_first/validation, channel_first/project, or workspace verification')
    if path.exists():
        raise ValueError('Refusing to overwrite existing output directory: '+str(path))
    tool_path(path)
    return path


def run_command(command: list[str], cwd: Path, log: Path) -> int:
    print('Running '+Path(command[2]).name+'; log='+str(log), flush=True)
    with log.open('w', encoding='utf-8') as stream:
        stream.write('argv='+json.dumps(command,ensure_ascii=False)+'\n');stream.flush()
        with subprocess.Popen(command,cwd=cwd,stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                              text=True,encoding='utf-8',errors='replace') as process:
            assert process.stdout is not None
            for line in process.stdout:
                stream.write(line);stream.flush()
                print(line,end='',flush=True)
            return process.wait()


def verified_parameters(simulation: Path, checkpoint_sha: str,
                        banks: list[int], frames: int, traffic: str, engine_pe=DEFAULT_ENGINE_PE) -> tuple[Path, dict]:
    result = read_json(simulation/'summary.json')
    if result.get('status')!='PASS' or result.get('cpp_bit_exact') is not True or result.get('python',{}).get('passed') is not True:
        raise RuntimeError('Simulation did not pass all C++ and PyTorch checks')
    if (result.get('architecture'),result.get('spatial_lanes'),result.get('banks_per_lane')) != (ARCHITECTURE,SPATIAL_LANES,True):
        raise RuntimeError('Simulation is not this CF2 dual-spatial-lane architecture')
    require_engine_binding(result,engine_pe)
    source_manifest = read_json(simulation/'source_manifest.json')
    require_engine_binding(source_manifest,engine_pe)
    if (source_manifest.get('architecture'),source_manifest.get('spatial_lanes'),source_manifest.get('banks')) != (ARCHITECTURE,SPATIAL_LANES,banks):
        raise RuntimeError('Simulation source manifest has a different architecture or bank profile')
    if result.get('source_manifest_sha256') != sha(simulation/'source_manifest.json'):
        raise RuntimeError('Simulation source manifest was changed after verification')
    if (result.get('banks'),result.get('frames'),result.get('traffic')) != (banks,frames,traffic):
        raise RuntimeError('Simulation configuration does not match the requested run')
    if result.get('checkpoint_sha256')!=checkpoint_sha:
        raise RuntimeError('Simulation used a different checkpoint SHA256')
    integer = read_json(simulation/'python_integer_comparison.json')
    if integer.get('status')!='PASS' or integer.get('compared_values')!=frames*7*4096 or integer.get('mismatches')!=0:
        raise RuntimeError('Independent Python integer body comparison did not pass completely')
    full_integer = read_json(simulation/'python_full_integer_comparison.json')
    expected_integer = {'status':'PASS','reference':'independent_python_integer_complete_ce',
                        'frames':frames,'h_components':frames*128,'scalar_values':frames*3,
                        'map_values':frames*8*4096,'mismatches':0}
    if any(full_integer.get(key)!=value for key,value in expected_integer.items()):
        raise RuntimeError('Independent Python complete integer network comparison did not pass completely')
    required_sources = [simulation/name for name in ('inputs.npy','outputs.csv','maps.txt')]
    required_sources += [simulation/'source/params'/name for name in MEMORIES]
    for source in required_sources:
        if full_integer.get('sources',{}).get(str(source.resolve()))!=sha(source):
            raise RuntimeError('Complete integer comparison is not bound to the current input/output/parameters: '+str(source))
    model = simulation/'model'
    export = read_json(model/'export_manifest.json')
    if export.get('status')!='PASS' or export.get('checkpoint_sha256')!=checkpoint_sha:
        raise RuntimeError('Export manifest is not bound to the selected checkpoint')
    parameters = Path(export['parameters_dir']).resolve()
    if not parameters.is_relative_to(model.resolve()):
        raise RuntimeError('Exported parameters must belong to this private run')
    hashes = {}
    for name in MEMORIES:
        selected = parameters/name
        digest = sha(selected)
        if export.get('artifact_sha256',{}).get(selected.relative_to(model.resolve()).as_posix())!=digest:
            raise RuntimeError('Export artifact checksum mismatch: '+name)
        if sha(simulation/'source/params'/name)!=digest:
            raise RuntimeError('Simulated parameter differs from the exported model: '+name)
        hashes[name]=digest
    return parameters, hashes


def verify_build_snapshot(build: Path, simulation: Path, hashes: dict) -> dict:
    configuration = read_json(build/'build_config.json')
    source_manifest = read_json(build/'source_manifest.json')
    simulation_summary = read_json(simulation/'summary.json')
    for record in (configuration, source_manifest):
        if (record.get('architecture'),record.get('spatial_lanes'),record.get('banks_per_lane')) != (ARCHITECTURE,SPATIAL_LANES,True):
            raise RuntimeError('Implementation snapshot is not the CF2 dual-lane architecture')
    require_engine_binding(simulation_summary,simulation_summary.get('engine_pe'))
    require_engine_binding(configuration,simulation_summary.get('engine_pe'))
    require_engine_binding(source_manifest,simulation_summary.get('engine_pe'))
    if configuration.get('banks') != simulation_summary.get('banks'):
        raise RuntimeError('Implementation and simulation have different per-lane bank profiles')
    for name,digest in hashes.items():
        if sha(build/'source/params'/name)!=digest:
            raise RuntimeError('Implementation did not use this run\'s exported parameters: '+name)
    simulated = simulation/'source/rtl'
    implemented = build/'source/rtl'
    suffixes = {'.sv','.v','.vh','.svh'}
    left = {p.relative_to(simulated):p for p in simulated.rglob('*') if p.is_file() and p.suffix in suffixes}
    right = {p.relative_to(implemented):p for p in implemented.rglob('*') if p.is_file() and p.suffix in suffixes}
    if left.keys()!=right.keys():
        raise RuntimeError('Implementation RTL source set differs from the verified simulation')
    if {path.as_posix() for path in left}!=set(CORE_RTL_FILES):
        raise RuntimeError('Implementation and simulation must both use the exact 14 active grouped-core RTL files')
    def comparable(path):
        text = path.read_text(encoding='utf-8-sig')
        # These private directories necessarily differ; all remaining source
        # text, including the arithmetic widths, must be identical.
        return re.sub(r'`define CE_PARAM_DIR "[^"]+"','`define CE_PARAM_DIR "<PRIVATE_MODEL>/"',text)
    for relative in left:
        if comparable(left[relative])!=comparable(right[relative]):
            raise RuntimeError('RTL changed after simulation; rerun from the current source: '+str(relative))
    return {'parameter_memories':6,'rtl_files':len(left),'same_exported_parameters':True,
            'same_simulated_rtl':True,'parameter_sha256':hashes}


def classify_implementation(result: dict) -> tuple[str,int]:
    if (result.get('architecture'),result.get('spatial_lanes'),result.get('banks_per_lane')) != (ARCHITECTURE,SPATIAL_LANES,True):
        raise RuntimeError('Implementation result belongs to a different architecture')
    require_engine_binding(result,result.get('engine_pe',[]))
    if result.get('stage')!='route' or result.get('status') not in ('COMPLETED','PASS'):
        raise RuntimeError('Implementation did not complete the requested route stage')
    for field in ('setup_slack_ns','hold_slack_ns'):
        value = result.get(field)
        if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value):
            raise RuntimeError('Missing or nonfinite routed timing metric: '+field)
    if result['setup_slack_ns']<0 or result['hold_slack_ns']<0:
        return 'FAIL_TIMING',1
    # WNS/WHS alone do not sign off pulse width, routing, unconstrained paths,
    # clock coverage, DRC or methodology. Until the reviewed comprehensive gate
    # is integrated, this entry intentionally never labels implementation PASS.
    return 'COMPLETED_NEEDS_TIMING_REVIEW',3


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('checkpoint_file',nargs='?',type=Path,help='trained architecture-compatible .pt checkpoint')
    ap.add_argument('--checkpoint',type=Path,help='alternative to the positional checkpoint')
    ap.add_argument('--banks',type=banks_config,default=banks_config('64'),help='one count or fifteen alternating full/binary-map counts (default: 64/4)')
    ap.add_argument('--spatial-lanes',type=int,choices=(2,),default=2,help='CF2 uses two spatial lanes; bank counts apply to each lane')
    ap.add_argument('--engine-pe',type=engine_config,default=list(DEFAULT_ENGINE_PE),help='two physical-engine PE counts (32 or 64); default 64,64')
    ap.add_argument('--frames',type=int,default=16,help='validation frames, 12..4096 (default: 16)')
    ap.add_argument('--traffic',choices=('saturated','isolated'),default='saturated')
    ap.add_argument('--implement',action='store_true',help='also synthesize/place/route the stream interface with this exported model')
    ap.add_argument('--period-ns',type=float,default=5.0,help='implementation clock period in ns (default: 5 = 200 MHz)')
    ap.add_argument('--threads',type=int,choices=(1,2,3,4),default=1,help='Vivado synthesis threads; default 1 limits concurrent synthesis workers')
    ap.add_argument('--out','--output',type=Path,help='fresh private output directory; see allowed roots in error messages')
    ap.add_argument('--vivado',default=None,help='Vivado 2025.2 install directory or vivado.bat; default $VIVADO / $CF_VIVADO / $HWAXI_VIVADO, then PATH')
    args = ap.parse_args(argv)
    try:
        args.vivado = rr.resolve_vivado(args.vivado)
    except rr.ToolNotFound as exc:
        ap.error(str(exc))
    if CF.name != 'channel_first' or CF.parent.name != 'openwifi-hw-cf2r2':
        ap.error('Run this experimental entry from openwifi-hw-cf2r2/channel_first')
    if (args.checkpoint_file is None)==(args.checkpoint is None):
        ap.error('provide exactly one checkpoint, positional or --checkpoint')
    checkpoint = (args.checkpoint_file or args.checkpoint).resolve()
    if not checkpoint.is_file(): ap.error('checkpoint does not exist: '+str(checkpoint))
    if not 12<=args.frames<=4096: ap.error('--frames must be between 12 and 4096')
    if not math.isfinite(args.period_ns) or args.period_ns<=0: ap.error('--period-ns must be finite and positive')
    args.vivado = args.vivado.resolve()
    if not (args.vivado/'settings64.bat').is_file(): ap.error('Vivado settings64.bat was not found: '+str(args.vivado))
    try:
        tool_path(CF);tool_path(args.vivado)
        out = private_output(args.out or CF/'validation'/('run_'+datetime.now().strftime('%Y%m%d_%H%M%S')+'_'+uuid.uuid4().hex[:8]))
        # Vivado 2025.2 setupEnv.bat fails when the working directory (below out) contains ')'
        if os.name=='nt' and ')' in str(out):
            raise ValueError("Vivado 2025.2 cannot run below a folder whose name contains ')': move the repository: "+str(out))
    except ValueError as exc:
        ap.error(str(exc))
    out.mkdir(parents=True,exist_ok=False)
    simulation,implementation = out/'simulation',out/'implementation'
    checksum = sha(checkpoint)
    summary = {'status':'RUNNING_SIMULATION','started_at':datetime.now(timezone.utc).isoformat(),
        'checkpoint':str(checkpoint),'checkpoint_sha256':checksum,'banks':args.banks,
        'architecture':ARCHITECTURE,'spatial_lanes':SPATIAL_LANES,'banks_per_lane':True,'engine_pe':args.engine_pe, 'engine_owners':ENGINE_OWNERS,
        'frames':args.frames,'traffic':args.traffic,'implement':args.implement,
        'period_ns':args.period_ns,'synthesis_threads':args.threads,'output':str(out),'simulation':str(simulation)}
    report = out/'summary.json'
    write_json(report,summary)
    try:
        command = [sys.executable,'-B',str(CF/'scripts/verify.py'),'--checkpoint',str(checkpoint),
            '--spatial-lanes','2','--engine-pe',','.join(map(str,args.engine_pe)),'--banks',','.join(map(str,args.banks)),'--frames',str(args.frames),'--traffic',args.traffic,
            '--out',str(simulation),'--vivado',str(args.vivado)]
        summary['simulation_command']=command
        code = run_command(command,CF,out/'simulation.console.log')
        summary['simulation_exit_code']=code
        if code: raise RuntimeError('Pipeline simulation failed (exit '+str(code)+'); see simulation.console.log')
        parameters,hashes = verified_parameters(simulation,checksum,args.banks,args.frames,args.traffic,args.engine_pe)
        if sha(checkpoint)!=checksum: raise RuntimeError('Checkpoint changed while simulation was running')
        summary.update(simulation_status='PASS',exported_parameters=str(parameters),parameter_sha256=hashes)
        if not args.implement:
            summary['status']='PASS_SIMULATION'
            summary['exit_code']=0
            print('CF-RUN-PASS-SIMULATION '+str(report),flush=True)
            return 0
        summary['status']='RUNNING_IMPLEMENTATION';summary['implementation']=str(implementation)
        write_json(report,summary)
        sys.path.insert(0,str(ROOT/'scripts'))
        from verify_rtl import Runner
        runner = Runner(out,args.vivado)
        previous_python = os.environ.get('CF_PYTHON')
        os.environ['CF_PYTHON']=sys.executable
        try:
            runner.execute(out,'implementation','vivado',['-mode','batch','-source',str(CF/'scripts/build.tcl'),
                '-log',str(out/'implementation.log'),'-journal',str(out/'implementation.jou'),
                '-tclargs','-interface','stream','-spatial-lanes','2','-engine-pe',','.join(map(str,args.engine_pe)),'-profile',','.join(map(str,args.banks)),
                '-period',str(args.period_ns),'-threads',str(args.threads),'-stage','route','-params',str(parameters),'-out',str(implementation)])
        finally:
            if runner.commands:
                summary['implementation_exit_code']=runner.commands[-1].get('exit_code')
            if previous_python is None: os.environ.pop('CF_PYTHON',None)
            else: os.environ['CF_PYTHON']=previous_python
        summary['build_binding']=verify_build_snapshot(implementation,simulation,hashes)
        build_result = read_json(implementation/'build_result.json')
        summary['build_result']=build_result
        summary['status'],summary['exit_code']=classify_implementation(build_result)
        print('CF-RUN-'+summary['status']+' '+str(report),flush=True)
        if summary['exit_code']==3:
            print('Route completed; setup/hold are nonnegative. Full timing/constraint/DRC review is still required.',flush=True)
        return summary['exit_code']
    except Exception as exc:
        summary['status']='FAIL';summary['error']=str(exc);summary['exit_code']=1
        print('CF-RUN-FAIL '+str(exc)+'; report='+str(report),file=sys.stderr,flush=True)
        return 1
    finally:
        summary['finished_at']=datetime.now(timezone.utc).isoformat()
        write_json(report,summary)


if __name__=='__main__':
    raise SystemExit(main())
