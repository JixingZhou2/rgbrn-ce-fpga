"""Export a same-architecture .pt and test actual BRAM RTL against C++/Python.

Every invocation has private source, model and simulator products. The default
16-frame test includes reset cancellation, sustained inter-layer overlap and
output backpressure. --banks is one count or fifteen per-layer counts.
"""
from __future__ import annotations
import argparse
import csv
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import uuid

CF = Path(__file__).resolve().parents[1]
TREE = CF.parent
ROOT = TREE.parent
from cf2_shared_config import (ARCHITECTURE,SPATIAL_LANES,DEFAULT_ENGINE_PE,ENGINE_OWNERS,
    engine_config,selected_rtl,require_grouped_sources,grouped_coverage)
sys.path.insert(0, str(ROOT / 'scripts'))
sys.path.insert(0, str(ROOT))
# Repository-layout adaptation: paper_experiments is a sibling of rtl_cosim.
sys.path.insert(0, str(ROOT.parent))
from verify_rtl import Runner, tool_args
from rtl_checkpoint_export import export_checkpoint
sys.path.append(str(next(p for p in CF.parents if (p / 'tools' / 'repo_root.py').is_file()) / 'tools'))
import repo_root as rr


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_json(path, obj):
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False, allow_nan=False) + '\n', encoding='utf-8')


def make_inputs(out, frames):
    import numpy as np
    samples, sources = [], []
    for name in ('r_i2m2_ref', 'r_i2m2_v25'):
        path = TREE / 'results/bnn_r' / name / 'ce_y_in.txt'
        rows = np.loadtxt(path, dtype=np.int64)
        for key in np.unique(rows[:, 0]):
            selected = rows[rows[:, 0] == key]
            if selected.shape != (64, 6) or not np.array_equal(selected[:, 1], np.arange(64)):
                raise RuntimeError('Malformed retained CE fixture: ' + str(path))
            samples.append(selected[:, 2:6].copy())
            sources.append({'path': str(path), 'sha256': sha(path), 'sample': int(key)})
    # Alternate low/high-noise retained packets so pipeline contexts differ.
    order = list(range(0, len(samples), 2)) + list(range(1, len(samples), 2))
    data = np.stack([samples[order[f % len(order)]] for f in range(frames)])
    meta = [{'frame': f, **sources[order[f % len(order)]]} for f in range(frames)]
    words = []
    for frame in data:
        for offset in (0, 2):
            words.extend(((frame[:, offset] & 65535) << 16) | (frame[:, offset + 1] & 65535))
    (out / 'inputs.mem').write_text(''.join(f'{int(word):08x}\n' for word in words), encoding='ascii')
    np.save(out / 'inputs.npy', data)
    write_json(out / 'input_manifest.json', meta)
    return data


def python_check(out, model, data):
    import numpy as np
    import torch
    from paper_experiments.models import load_checkpoint, reliability_db
    torch.set_num_threads(1)
    net, _, _ = load_checkpoint(model)
    net.double().eval(); net.reference_precision = 'double'
    mask = np.zeros(64, bool); mask[1:27] = True; mask[38:] = True
    sign = None
    for line in (ROOT / 'data/lts_vectors_meta.txt').read_text().splitlines():
        if line.startswith('LTS_SIGN '):
            sign = np.array([int(v) for v in line.split()[1:]])
    if sign is None or len(sign) != 64:
        raise RuntimeError('Missing LTS signs')
    h1 = (data[:, :, 0] + 1j*data[:, :, 1]) * sign
    h2 = (data[:, :, 2] + 1j*data[:, :, 3]) * sign
    h1[:, ~mask] = 0; h2[:, ~mask] = 0
    rms = np.maximum(np.sqrt(np.mean(abs((h1[:, mask]+h2[:, mask])*0.5)**2, axis=1)), 1e-6)
    x = np.stack([h1.real, h1.imag, h2.real, h2.imag], axis=1)/rms[:, None, None]
    with torch.no_grad():
        xb = torch.from_numpy(x)
        h = net(xb).numpy()*rms[:, None, None]
        snr = reliability_db(xb, 'pc', force_fp32=False).numpy()
        g = net.gate_value(xb).numpy().reshape(-1)
    hp = h[:, 0]+1j*h[:, 1]; hp[:, ~mask] = 0
    rows = np.loadtxt(out / 'outputs.csv', delimiter=',', skiprows=1).reshape(len(data), 64, 7)
    hr = rows[:, :, 2]+1j*rows[:, :, 3]
    metrics = []
    for f in range(len(data)):
        ratio = np.sum(abs(hr[f,mask]-hp[f,mask])**2)/max(np.sum(abs(hp[f,mask])**2), 1e-12)
        metrics.append({'frame': f, 'nmse_db': float(10*np.log10(max(ratio, 1e-30))),
                        'max_lsb_error': float(max(abs(hr[f].real-hp[f].real).max(), abs(hr[f].imag-hp[f].imag).max())),
                        'snr_difference_db': float(abs(rows[f,0,5]/16-snr[f])),
                        'g_difference': float(abs(rows[f,0,6]/32768-g[f]))})
    result = {'reference': 'retained PyTorch model, fp64 inference; RTL fixed-point rounding remains intentional',
              'frames': metrics, 'worst_nmse_db': max(m['nmse_db'] for m in metrics),
              'max_snr_difference_db': max(m['snr_difference_db'] for m in metrics),
              'max_g_difference': max(m['g_difference'] for m in metrics)}
    result['passed'] = result['worst_nmse_db'] < -30 and result['max_snr_difference_db'] < 0.04 and result['max_g_difference'] < 0.0001
    write_json(out / 'python_comparison.json', result)
    if not result['passed']:
        raise RuntimeError('Python quantization accuracy gate failed; see python_comparison.json')
    return result


def python_integer_check(out, params, maps=None):
    """Compare the entire fixed-point model from raw input, independently of C++."""
    from check_integer_model import check
    result = check(Path(params), out/'inputs.npy', out/'outputs.csv', maps)
    write_json(out/'python_full_integer_comparison.json', result)
    if result['status'] != 'PASS':
        raise RuntimeError('Independent Python full integer CE comparison failed; see python_full_integer_comparison.json')
    return result


def execute_simulation(out, vivado):
    """Generate Vivado's IP compile order, then run its tools directly.

    Direct invocation avoids a Windows Vivado launcher log-handle race while
    retaining the vendor-generated library/order information and exit checks.
    """
    dpi = out/'dpi'
    runner = Runner(out, vivado)
    runner.execute(dpi,'compile','xsc',['-c','--gcc_compile_options','-O2','ce_core_model.cpp','ce_core_dpi.cpp'])
    runner.execute(dpi,'link','xsc',['--shared','-o','dpi'])
    runner.execute(out,'vivado','vivado',['-mode','batch','-source',str(out/'simulate.tcl'),'-log',str(out/'vivado.log'),'-journal',str(out/'vivado.jou')])
    sim = out/'p/cf_sim.sim/sim_1/behav/xsim'
    runner.execute(sim,'compile_direct','xvlog',tool_args(sim/'compile.bat','xvlog'))
    runner.execute(sim,'elaborate_direct','xelab',tool_args(sim/'elaborate.bat','xelab'))
    (sim/'run_all.tcl').write_text('run all\nquit\n',encoding='ascii')
    runner.execute(sim,'simulate_direct','xsim',['tb_cf_run_behav','-tclbatch','run_all.tcl','-log',str(out/'simulate.log')])


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--checkpoint', type=Path, default=ROOT.parents[1]/'2_training/checkpoints/paper_model/model.pt')
    ap.add_argument('--banks', default='64')
    ap.add_argument('--spatial-lanes', type=int, choices=(2,), default=2, help='CF2 requires two even/odd spatial lanes; banks are per lane')
    ap.add_argument('--engine-pe', type=engine_config, default=list(DEFAULT_ENGINE_PE), help='two physical-engine channel PE counts; each 32 or 64')
    ap.add_argument('--frames', type=int, default=16)
    ap.add_argument('--traffic', choices=('saturated','isolated'),default='saturated')
    ap.add_argument('--out', type=Path)
    ap.add_argument('--vivado', default=None, help='Vivado 2025.2 install directory or vivado.bat; default $VIVADO / $CF_VIVADO / $HWAXI_VIVADO, then PATH')
    ap.add_argument('--prepare-only', action='store_true')
    args = ap.parse_args()
    try:
        args.vivado = rr.resolve_vivado(args.vivado)
    except rr.ToolNotFound as exc:
        ap.error(str(exc))
    if CF.name != 'channel_first' or TREE.name != 'openwifi-hw-cf2r2':
        ap.error('CF2 verification must run from openwifi-hw-cf2r2/channel_first')
    try:
        banks = [int(v) for v in args.banks.split(',')]
    except ValueError:
        ap.error('--banks must contain comma-separated integers')
    if len(banks) == 1: banks = [banks[0] if k%2==0 else min(banks[0],4) for k in range(15)]
    if len(banks) != 15 or any(v not in (1,2,4,8,16,32,64) for v in banks):
        ap.error('--banks requires one or fifteen power-of-two counts between 1 and 64')
    if any(banks[k] > 4 for k in range(1,15,2)):
        ap.error('Binary-map bank counts (odd indices) must be 1, 2 or 4; each word packs 16 channels')
    if not 12 <= args.frames <= 4096:
        ap.error('--frames must be 12..4096 to exercise pipeline fill and drain')
    out = (args.out or CF/'validation'/('pipeline_'+datetime.now().strftime('%Y%m%d_%H%M%S')+'_'+uuid.uuid4().hex[:8])).resolve()
    allowed = (CF/'validation', CF/'project', ROOT/'verification')
    if not any(out != p.resolve() and out.is_relative_to(p.resolve()) for p in allowed):
        ap.error('--out must be a fresh directory under this CF2 validation/project or workspace verification')
    out.mkdir(parents=True, exist_ok=False)
    summary = {'status': 'PREPARING', 'architecture': ARCHITECTURE, 'spatial_lanes': SPATIAL_LANES, 'banks_per_lane': True, 'engine_pe':args.engine_pe, 'engine_owners':ENGINE_OWNERS, 'banks': banks, 'frames': args.frames, 'traffic':args.traffic, 'output': str(out)}
    try:
        summary['source_architecture'] = require_grouped_sources(CF)
        model = export_checkpoint(args.checkpoint, out/'model')
        summary['checkpoint_sha256'] = model['checkpoint_sha256']
        src = out/'source'; src.mkdir()
        for path in selected_rtl(CF):
            target=src/'rtl'/path.relative_to(CF/'rtl');target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(path,target)
        for folder in ('ip', 'sim'): shutil.copytree(CF/folder, src/folder)
        (src/'workflow').mkdir()
        for script in (Path(__file__), CF/'scripts/cf2_shared_config.py', CF/'scripts/check_integer_maps.py', CF/'scripts/check_integer_model.py', ROOT/'scripts/verify_rtl.py', ROOT/'scripts/rtl_checkpoint_export.py'):
            shutil.copyfile(script,src/'workflow'/script.name)
        shutil.copytree(model['parameters_dir'], src/'params')
        header = src/'rtl/arithmetic/ce_core_rtl_defs.vh'
        header.write_text(re.sub(r'`define CE_PARAM_DIR "[^"]+"', '`define CE_PARAM_DIR "'+(src/'params').as_posix()+'/"', header.read_text()), encoding='utf-8')
        (src/'sim/cf_test_config.vh').write_text('\n'.join([
            '`include "ce_core_rtl_defs.vh"',
            '`define CF_INPUT_FILE "'+(out/'inputs.mem').as_posix()+'"',
            '`define CF_OUTPUT_FILE "'+(out/'outputs.csv').as_posix()+'"',
            '`define CF_MAP_FILE "'+(out/'maps.txt').as_posix()+'"',
            '`define CF_LATENCY_FILE "'+(out/'latency.csv').as_posix()+'"',
            '`define CF_OVERLAP_FILE "'+(out/'pipeline_overlap.csv').as_posix()+'"', '']), encoding='ascii')
        (src/'sim/tb_cf_run.sv').write_text("module tb_cf_run; tb_cf_pipeline #(.BANKS('{"+','.join(map(str,banks))+"}),.SPATIAL_LANES(2),.ENGINE_PE('{"+','.join(map(str,args.engine_pe))+"}),.FRAMES("+str(args.frames)+"),.SATURATED("+str(int(args.traffic=='saturated'))+")) tb(); endmodule\n", encoding='ascii')
        dpi = out/'dpi'; dpi.mkdir()
        for p in (TREE/'ce_dpi').glob('*'):
            if p.suffix in ('.h', '.cpp'): shutil.copyfile(p,dpi/p.name)
        shutil.copyfile(model['fixed_header'], dpi/'ce_core_params_fx.h')
        shutil.copyfile(model['float_header'], dpi/'ce_core_weights_s16mr_pc.h')
        data = make_inputs(out,args.frames)
        write_json(out/'source_manifest.json', {'schema_version': 2, 'architecture': ARCHITECTURE,
            'spatial_lanes': SPATIAL_LANES, 'banks_per_lane': True, 'engine_pe':args.engine_pe, 'engine_owners':ENGINE_OWNERS, 'banks': banks,
            'files': {str(p.relative_to(out)): sha(p) for root in (src,dpi) for p in root.rglob('*') if p.is_file()}})
        tcl = out/'simulate.tcl'
        tcl.write_text(f'''set src {{{src.as_posix()}}}
set out {{{out.as_posix()}}}
create_project cf_sim [file join $out p] -part xczu9eg-ffvb1156-2-e
foreach xci [glob [file join $src ip cf_bram* *.xci]] {{read_ip [list $xci]}}
# The release ships only the BMG .xci sources; regenerate their simulation
# output products inside this private run before asking XSim to compile them.
generate_target simulation [get_ips]
set_property include_dirs [list [file join $src rtl arithmetic] [file join $src sim]] [get_filesets sources_1]
read_verilog -sv [list [file join $src rtl cf_pkg.sv]]
foreach f [glob [file join $src rtl arithmetic *.sv]] {{read_verilog -sv [list $f]}}
foreach f [glob [file join $src rtl *.sv]] {{if {{[file tail $f] ne "cf_pkg.sv"}} {{read_verilog -sv [list $f]}}}}
add_files -fileset sim_1 [list [file join $src sim tb_cf_pipeline.sv] [file join $src sim tb_cf_run.sv]]
set_property include_dirs [list [file join $src rtl arithmetic] [file join $src sim]] [get_filesets sim_1]
set_property top tb_cf_run [get_filesets sim_1]
set_property -name xsim.elaborate.xelab.more_options -value {{-sv_lib dpi -sv_root "{dpi.as_posix()}"}} -objects [get_filesets sim_1]
set_property xsim.simulate.runtime {{0ns}} [get_filesets sim_1]
launch_simulation -scripts_only
close_project
''', encoding='ascii')
        if args.prepare_only:
            summary['status']='PREPARED'; return 0
        execute_simulation(out,args.vivado)
        log = (out/'simulate.log').read_text(errors='replace')
        if 'CF-PIPELINE-PASS' not in log or re.search(r'(?m)^Fatal:|^ERROR:',log):
            raise RuntimeError('RTL pipeline did not pass; see simulate.log')
        spatial = re.search(r'CF-SPATIAL-PASS lanes=2 columns=(\d+) committed=(\d+) lane0=(\d+) lane1=(\d+)', log)
        expected_columns = args.frames * 8 * 64
        if not spatial or tuple(map(int, spatial.groups())) != (expected_columns, expected_columns, expected_columns//2, expected_columns//2):
            raise RuntimeError('Missing or incomplete dual-lane accepted/committed coverage')
        summary['spatial_coverage'] = {'columns': expected_columns, 'committed': expected_columns,
            'lane_columns': [expected_columns//2]*2, 'unique_frame_map_bin': True}
        summary['overlap'] = grouped_coverage(log,args.frames,args.traffic=='saturated')
        summary['cpp_bit_exact'] = True
        from check_integer_maps import check as integer_check
        integer = integer_check(src/'params',out/'maps.txt',args.frames)
        write_json(out/'python_integer_comparison.json',integer)
        if integer['status']!='PASS':
            raise RuntimeError('Independent Python integer body comparison failed')
        summary['python_integer_values'] = integer['compared_values']
        summary['python_full_integer'] = python_integer_check(out,src/'params',out/'maps.txt')
        summary['python'] = python_check(out,model['normalized_checkpoint'],data)
        with (out/'latency.csv').open() as stream: timing=list(csv.DictReader(stream))
        summary['timing_cycles']=[{k:int(v) for k,v in row.items()} for row in timing]
        manifest = json.loads((out/'source_manifest.json').read_text(encoding='utf-8'))
        for relative, digest in manifest['files'].items():
            if sha(out/relative) != digest:
                raise RuntimeError('Private simulated source changed: '+relative)
        summary['source_manifest_sha256'] = sha(out/'source_manifest.json')
        summary['latency_definition'] = 'core output_valid edge minus frontend job_go acceptance edge; input/output backpressure reported separately'
        summary['frontend_to_output_cycles'] = [row['output_valid']-row['frontend_launch'] for row in summary['timing_cycles']]
        summary['isolated_latency_cycles'] = summary['frontend_to_output_cycles'] if args.traffic=='isolated' else None
        summary['latency_target'] = {'baseline_isolated_cycles':3044,'half_latency_target_cycles':1522,
            'same_clock_cycle_comparison':True,
            'met_in_this_run':max(summary['isolated_latency_cycles'])<=1522 if args.traffic=='isolated' else None}
        summary['status']='PASS'
        print('CF-VERIFIED '+str(out),flush=True)
        return 0
    except Exception as exc:
        summary['status']='FAIL'; summary['error']=str(exc)
        print('CF-FAIL '+str(exc),flush=True)
        raise
    finally:
        write_json(out/'summary.json',summary)


if __name__=='__main__':
    raise SystemExit(main())
