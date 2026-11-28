"""Verify the real BMG streaming accelerator against exported C++ and PyTorch.

Uses verify.py's isolated source/model preparation and independent reference
checks. The dedicated stream TB also exercises malformed frames and reset,
consecutive/gapped input beats, and long output plus input backpressure.
"""
from __future__ import annotations
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import verify as core_verify


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--checkpoint', type=Path,
                    default=core_verify.ROOT.parents[1]/'2_training/checkpoints/paper_model/model.pt')
    ap.add_argument('--banks', default='64,4,64,4,64,4,64,4,64,4,64,4,64,4,64')
    ap.add_argument('--frames', type=int, default=12)
    ap.add_argument('--engine-pe',type=core_verify.engine_config,default=list(core_verify.DEFAULT_ENGINE_PE))
    ap.add_argument('--spatial-lanes', type=int, choices=(2,), default=2)
    ap.add_argument('--out', type=Path)
    ap.add_argument('--vivado', default=None, help='Vivado 2025.2 install directory or vivado.bat; default $VIVADO / $CF_VIVADO / $HWAXI_VIVADO, then PATH')
    args = ap.parse_args()
    try:
        args.vivado = core_verify.rr.resolve_vivado(args.vivado)
    except core_verify.rr.ToolNotFound as exc:
        ap.error(str(exc))
    try:
        banks = [int(v) for v in args.banks.split(',')]
    except ValueError:
        ap.error('--banks must contain integers separated by commas')
    if len(banks)==1: banks = [banks[0] if i%2==0 else min(banks[0],4) for i in range(15)]
    if len(banks)!=15 or any(v not in ((1,2,4) if i%2 else (1,2,4,8,16,32,64))
                            for i,v in enumerate(banks)):
        ap.error('--banks requires fifteen counts: full maps 1..64 powers of two, packed binary maps 1/2/4')
    out = (args.out or core_verify.CF/'validation'/('stream_'+datetime.now().strftime('%Y%m%d_%H%M%S'))).resolve()
    # The shared preparation validates all CLI geometry and takes private
    # snapshots; it never runs or modifies the existing project.
    subprocess.run([sys.executable, str(Path(__file__).with_name('verify.py')),
        '--checkpoint', str(args.checkpoint), '--spatial-lanes', '2', '--engine-pe', ','.join(map(str,args.engine_pe)), '--banks', ','.join(map(str,banks)),
        '--frames', str(args.frames), '--out', str(out), '--vivado', str(args.vivado),
        '--prepare-only'], check=True)
    summary = {'status':'PREPARING', 'scope':'real BMG ce_cf_stream + ce_cf_accelerator',
               'frames':args.frames, 'banks':banks, 'output':str(out),
               'architecture':core_verify.ARCHITECTURE, 'spatial_lanes':2, 'banks_per_lane':True, 'engine_pe':args.engine_pe, 'engine_owners':core_verify.ENGINE_OWNERS}
    try:
        src = out/'source'
        (src/'sim/tb_cf_run.sv').write_text("module tb_cf_run; tb_cf_stream #(.BANKS('{"+
            ','.join(map(str,banks))+"}),.SPATIAL_LANES(2),.ENGINE_PE('{"+','.join(map(str,args.engine_pe))+"}),.FRAMES("+str(args.frames)+")) tb(); endmodule\n", encoding='ascii')
        tcl = out/'simulate.tcl'
        tcl.write_text(tcl.read_text().replace('tb_cf_pipeline.sv','tb_cf_stream.sv'), encoding='ascii')
        dpi = out/'dpi'
        core_verify.write_json(out/'source_manifest.json', {'schema_version':2,
            'architecture':core_verify.ARCHITECTURE,'spatial_lanes':2,'banks_per_lane':True,'engine_pe':args.engine_pe, 'engine_owners':core_verify.ENGINE_OWNERS,'banks':banks,
            'files': {str(p.relative_to(out)):core_verify.sha(p) for base in (src,dpi)
            for p in base.rglob('*') if p.is_file()}})
        core_verify.execute_simulation(out,args.vivado)
        log = (out/'simulate.log').read_text(errors='replace')
        if 'CF-SPATIAL-STREAM-PASS lanes=2' not in log or 'CF-STREAM-PASS' not in log or re.search(r'(?m)^Fatal:|^ERROR:',log):
            raise RuntimeError('Stream RTL test failed; inspect simulate.log')
        counters = re.search(r'CF-STREAM-PASS frames=(\d+) h_words=(\d+) parameters=(\d+) '
            r'malformed_frames=(\d+) reset_partial=PASS output_stall_cycles=(\d+) '
            r'input_stall_cycles=(\d+) cycles=(\d+)', log)
        if not counters:
            raise RuntimeError('Missing stream completion counters')
        values = list(map(int,counters.groups()))
        if values[:4] != [args.frames,args.frames*64,7576,3]:
            raise RuntimeError('Unexpected stream completion counters: '+str(values))
        summary['measurements'] = dict(zip(('frames','h_words','parameter_words',
            'malformed_frames','output_stall_cycles','input_stall_cycles','simulation_cycles'),values))
        import numpy as np
        model_manifest = json.loads((out/'model/export_manifest.json').read_text())
        normalized = Path(model_manifest['normalized_checkpoint'])
        summary['cpp_bit_exact'] = True
        summary['protocol_checks'] = {'malformed_frames_rejected':3,
            'reset_partial_frame':True, 'long_output_backpressure':True,
            'input_backpressure':True, 'stable_stalled_outputs':True}
        summary['python_full_integer'] = core_verify.python_integer_check(out,src/'params')
        summary['python'] = core_verify.python_check(out,normalized,np.load(out/'inputs.npy'))
        manifest = json.loads((out/'source_manifest.json').read_text(encoding='utf-8'))
        for relative,digest in manifest['files'].items():
            if core_verify.sha(out/relative)!=digest:
                raise RuntimeError('Private stream source changed: '+relative)
        summary['source_manifest_sha256']=core_verify.sha(out/'source_manifest.json')
        summary['checkpoint_sha256']=model_manifest['checkpoint_sha256']
        summary['status']='PASS'
        print('CF-STREAM-VERIFIED '+str(out),flush=True)
        return 0
    except Exception as exc:
        summary['status']='FAIL';summary['error']=str(exc)
        raise
    finally:
        core_verify.write_json(out/'summary.json',summary)


if __name__=='__main__':
    raise SystemExit(main())
