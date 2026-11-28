#!/usr/bin/env python3
r"""Full-receiver channel-first RTL PER campaign (reproduction entry point).

This flow measures packet error rate (PER) in the actual receiver datapath used
by the paper, not in a behavioural model: the 100 MHz openofdm 20 MS/s receiver
chain of hardware/openwifi-hw-cf2r2/ip/openofdm_rx is simulated together with
the 200 MHz channel-first cf2r2 CE accelerator and its CF adapter.  A trained
checkpoint is exported into the six fixed-point MEM images, the C++ DPI model is
compiled only as the CE numerical oracle, and Vivado XSim runs the real RTL.
PER/BER are computed from the testbench event records with the retained paper
metric code (see rtl_per_metrics.py).

Data policy: the repository does not ship the packet-level TGn-B IQ/truth
cohort (it is large).  One retained 10-packet batch is included under smoke/ so
that the flow can be executed immediately; the campaign accepts any cases JSON
in the documented format (run with --help, or read README.md).

Requirements:
  * Windows host (generated XSim batch launchers use cmd.exe).
  * AMD Vivado / XSim 2025.2 (the IP customizations are 2025.2).
  * Python 3.11+ with numpy and torch.
  * An AMD Viterbi IP licence for the openofdm receiver: the flow regenerates
    the Viterbi functional simulation model locally from the shipped
    viterbi/viterbi_v7_0.xci with write_verilog -mode funcsim.  Provide an
    already generated model with --viterbi-funcsim to skip that step.

Typical use (from the repository root, one line per command):

  $env:CF_VIVADO = 'C:\Xilinx\Vivado\2025.2\Vivado'
  python -B 3_simulation/full_receiver_per/run_rtl_per.py --cases 3_simulation/full_receiver_per/smoke/cases_smoke.json --out work/full_receiver_per/smoke --workers 1

  python -B 3_simulation/full_receiver_per/compare_to_cpp.py --rtl-out work/full_receiver_per/smoke --cpp-csv 3_simulation/full_receiver_per/smoke/cpp_per_packet_smoke.csv

Outputs (inside --out): source/, model/, dpi/, p/ (Vivado project), cases/,
rtl_per_by_snr.csv, rtl_per_by_case.csv, rtl_packet_outcomes.csv,
summary.json, commands.json.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

PART = Path(__file__).resolve().parent
SIM = PART.parent
REPO = SIM.parent
HW = REPO / 'hardware' / 'openwifi-hw-cf2r2'
RX = HW / 'ip' / 'openofdm_rx'
CF = HW / 'channel_first'
RTLCOSIM = SIM / 'rtl_cosim'
DPI_SRC = RTLCOSIM / 'openwifi-hw-cf2r2' / 'ce_dpi'
EXPORT_SCRIPTS = RTLCOSIM / 'scripts'
DEFAULT_CHECKPOINT = REPO / '2_training' / 'checkpoints' / 'paper_model' / 'model.pt'
DEFAULT_CASES = PART / 'smoke' / 'cases_smoke.json'
DEVICE = 'xczu9eg-ffvb1156-2-e'
MEMORIES = ('bnn_affine.mem', 'bnn_fp_layers.mem', 'bnn_rprelu.mem',
            'bnn_rsign.mem', 'bnn_snr.mem', 'bnn_weights.mem')
LEGACY_CE = {'ce_bnn_layers.v', 'ce_bnn_pe.v', 'ce_bnn_prepost.v', 'ce_core_rtl.v',
             'ce_snr_pc.v', 'ce_core_bhv.sv', 'ce_core_dpi.sv'}
TB_AUX = {'dot11_side_ch_tb.v', 'rand_gen_tb.v'}
KEEP = '''demod_out.txt byte_out.txt descramble_out.txt fcs_out.txt signal_out.txt
ht_sig_out.txt phy_len.txt status_code.txt new_lts.txt ce_probe.txt ce_shadow_h.txt
ce_y_in.txt sync_long_frame_detected.txt short_preamble_detected.txt
equalizer_out.txt cpe.txt'''.split()
DEFAULTS = dict(max_samples=0, packet_limit=0, packet_stride_samples=0,
                timeout_ms=0, flush_samples=300, drain_cycles=20000,
                record_bytes=1048576, verbose_dumps=0)
PLUSARGS = dict(max_samples='TB_MAX_SAMPLES', packet_limit='TB_PACKET_LIMIT',
                packet_stride_samples='TB_PACKET_STRIDE_SAMPLES',
                timeout_ms='TB_TIMEOUT_MS', flush_samples='TB_FLUSH_SAMPLES',
                drain_cycles='TB_DRAIN_CYCLES', record_bytes='TB_REC_BYTES',
                verbose_dumps='TB_VERBOSE_DUMPS')
BAD_LOG = re.compile(r'(?im)^\s*(?:ERROR:|FATAL:)|TB-SYS-(?:TIMEOUT|DONE-WITH-ERRORS)|BFM_ERR')
MAX_SAMPLES = (1 << 24) - 1

for _path in (str(PART), str(SIM), str(EXPORT_SCRIPTS)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import rtl_per_metrics as metrics
import system_error_metrics as sem
from rtl_checkpoint_export import export_checkpoint

sys.path.append(str(REPO / 'tools'))
import repo_root as rr


# --------------------------------------------------------------------------- utilities
def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _print(message: str) -> None:
    print('[' + datetime.now().astimezone().strftime('%H:%M:%S') + '] ' + message, flush=True)


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def sha(path: Path) -> str:
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def write_json(path: Path, obj) -> None:
    Path(path).write_text(json.dumps(obj, indent=2, ensure_ascii=False, allow_nan=False) + '\n',
                          encoding='utf-8')


def quoted(arg) -> str:
    value = str(arg)
    require(not any(c in value for c in '\r\n"%'), 'Unsupported command argument: ' + repr(value))
    return '"' + value + '"'


def tool_args_or_none(script: Path, tool: str):
    lines = Path(script).read_text(encoding='utf-8-sig').splitlines()
    line = next((v.strip() for v in lines if re.match(r'(?i)^\s*call\s+' + tool + r'\s', v)), None)
    if line is None:
        return None
    args = [v[1:-1] if len(v) >= 2 and v[0] == v[-1] == '"' else v
            for v in shlex.split(line, posix=False)[2:]]
    return [v for v in args if v != '--incr']


def tool_args(script: Path, tool: str) -> list:
    args = tool_args_or_none(script, tool)
    require(args is not None, 'Cannot find ' + tool + ' command in ' + str(script))
    return args


def _wrapper(cwd: Path, name: str, tool: str, args: list, vivado: Path) -> Path:
    executable = vivado / 'bin' / (tool + '.bat')
    require(executable.is_file(), 'Tool missing: ' + str(executable))
    line = ' '.join(quoted(item) for item in [executable, *args])
    wrapper = cwd / (name + '.bat')
    body = ['@echo off', 'set NoDefaultCurrentDirectoryInExePath=', 'set PYTHONHOME=',
            'set PYTHONPATH=', 'set PYTHONIOENCODING=utf-8',
            'set PYTHONDONTWRITEBYTECODE=1',
            'call ' + quoted(vivado / 'settings64.bat') + ' >nul',
            'set PYTHONHOME=', 'set PYTHONPATH=',
            'call ' + line, 'exit /b %errorlevel%']
    wrapper.write_bytes(('\r\n'.join(body) + '\r\n').encode('ascii'))
    return wrapper


def execute(cwd: Path, name: str, tool: str, args: list, vivado: Path, console: Path,
            timeout: int = 7200) -> float:
    wrapper = _wrapper(cwd, name, tool, args, vivado)
    started = time.monotonic()
    with console.open('wb') as stream:
        result = subprocess.run(['cmd.exe', '/d', '/c', str(wrapper)], cwd=str(cwd),
                                stdout=stream, stderr=subprocess.STDOUT, timeout=timeout)
    elapsed = round(time.monotonic() - started, 2)
    require(result.returncode == 0,
            name + ' failed with exit ' + str(result.returncode) + ' after ' +
            str(elapsed) + ' s; see ' + str(console))
    text = console.read_text(errors='replace')
    require(not BAD_LOG.search(text), name + ' reported an error; see ' + str(console))
    return elapsed


def _vivado_batch(vivado: Path, tcl: Path, log: Path, marker: str,
                  journal: Path | None = None) -> str:
    journal = journal or (log.with_suffix('.jou'))
    command = [str(vivado / 'bin' / 'vivado.bat'), '-mode', 'batch', '-notrace',
               '-source', str(tcl), '-log', str(log), '-journal', str(journal)]
    started = time.monotonic()
    with log.with_suffix('.console.log').open('wb') as stream:
        result = subprocess.run(command, cwd=str(log.parent), stdout=stream,
                                stderr=subprocess.STDOUT, timeout=14400)
    elapsed = round(time.monotonic() - started, 1)
    text = log.read_text(errors='replace') if log.is_file() else ''
    require(marker in text,
            'Vivado batch did not reach ' + marker + ' (exit ' + str(result.returncode) +
            ', ' + str(elapsed) + ' s); see ' + str(log) +
            ' and ' + str(log.with_suffix('.console.log')))
    _print('Vivado batch ' + tcl.name + ' passed (' + str(elapsed) + ' s)')
    return text


class Runner:
    """Run one Vivado tool from a private batch wrapper and check its console."""

    def __init__(self, out: Path, vivado: Path):
        self.out = out
        self.vivado = vivado
        self.commands = []

    def execute(self, cwd: Path, name: str, tool: str, args: list, timeout: int = 7200):
        stamp = datetime.now().astimezone().isoformat()
        elapsed = execute(cwd, name, tool, args, self.vivado,
                          cwd / (name + '.console.log'), timeout=timeout)
        executable = self.vivado / 'bin' / (tool + '.bat')
        self.commands.append({'time': stamp, 'cwd': str(cwd), 'tool': tool,
                              'command': ' '.join(quoted(v) for v in [executable, *args]),
                              'elapsed_seconds': elapsed,
                              'log': str(cwd / (name + '.console.log'))})
        write_json(self.out / 'commands.json', self.commands)
        _print(name + ' finished in ' + str(elapsed) + ' s')


# --------------------------------------------------------------------------- source snapshot
def _copy_sources(out: Path) -> dict:
    """Private frozen copy of the receiver, cf2 core and DPI sources plus patches."""
    src = out / 'source'
    src.mkdir(parents=True, exist_ok=True)
    rx_dir = src / 'rx_verilog'
    rx_dir.mkdir()
    for path in (RX / 'verilog').iterdir():
        if path.is_file() and path.name not in LEGACY_CE:
            shutil.copyfile(path, rx_dir / path.name)
    cf_rtl = src / 'cf_rtl'
    for path in (CF / 'rtl').rglob('*'):
        if path.is_file():
            target = cf_rtl / path.relative_to(CF / 'rtl')
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
    for source_root, target_root in ((RX / 'ip_repo', src / 'rx_ip'),
                                     (CF / 'ip', src / 'cf_ip')):
        for path in source_root.rglob('*'):
            if path.is_file():
                target = target_root / path.relative_to(source_root)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, target)
    extra = src / 'extra_rtl'
    extra.mkdir()
    shutil.copyfile(RX / 'board_zcu102' / 'div_gen_xlslice_0_0.v',
                    extra / 'div_gen_xlslice_0_0.v')
    dpi = out / 'dpi'
    dpi.mkdir()
    for path in DPI_SRC.glob('*'):
        if path.suffix in ('.h', '.cpp'):
            shutil.copyfile(path, dpi / path.name)
    bt = chr(96)
    predef = rx_dir / 'openofdm_rx_pre_def.v'
    content, count = re.subn(r'(?m)^' + bt + r'define SAMPLE_FILE .+$',
                             bt + r'define SAMPLE_FILE "board_stim.txt"',
                             predef.read_text(encoding='utf-8'))
    require(count == 1, 'Expected exactly one SAMPLE_FILE definition')
    predef.write_text(content, encoding='utf-8')
    defs = cf_rtl / 'arithmetic' / 'ce_core_rtl_defs.vh'
    parameter_dir = (out / 'model' / 'params').as_posix() + '/'
    content, count = re.subn(r'(?m)^(\s*' + bt + r'define CE_PARAM_DIR)\s+"[^"]+"',
                             lambda m: m.group(1) + ' "' + parameter_dir + '"',
                             defs.read_text(encoding='utf-8'))
    require(count == 2, 'Expected simulation and synthesis CE_PARAM_DIR defaults')
    defs.write_text(content, encoding='utf-8')
    _install_record_probe(rx_dir / 'dot11_tb.v')
    return {'source': src, 'rx_verilog': rx_dir, 'cf_rtl': cf_rtl, 'dpi': dpi}


def _parameter_word_sha256(parameters_dir: Path) -> dict:
    result = {}
    for name in MEMORIES:
        path = Path(parameters_dir) / name
        lines = [line.strip() for line in path.read_text(encoding='utf-8-sig').splitlines()
                 if line.strip() and not line.lstrip().startswith('//')]
        require(lines, 'Empty parameter memory: ' + str(path))
        result[name] = hashlib.sha256(('\n'.join(lines) + '\n').encode('ascii')).hexdigest()
    return result


# --------------------------------------------------------------------------- testbench probe
_PROBE_DECLARATIONS = r'''
// MODEL_RECORD_PROBE_V1: observe the same events as the DMA record stream.
integer model_records_fd;
reg model_sp_d, model_lp_d;
wire model_sp_rise = dot11_inst.short_preamble_detected & ~model_sp_d;
wire model_lp_rise = dot11_inst.long_preamble_detected & ~model_lp_d;
initial begin
    model_records_fd = $fopen("./model_records.txt", "w");
    model_sp_d = 0; model_lp_d = 0;
end
task model_record;
    input [3:0] kind;
    input [31:0] payload;
    begin
        $fwrite(model_records_fd, "%016h\n", {kind, 4'h0, iq_count[23:0], payload});
        $fflush(model_records_fd);
    end
endtask
always @(posedge clock) begin
    if (reset) begin
        model_sp_d <= 0; model_lp_d <= 0;
    end else begin
        model_sp_d <= dot11_inst.short_preamble_detected;
        model_lp_d <= dot11_inst.long_preamble_detected;
        if (enable) begin
            if (dot11_inst.byte_out_strobe)
                model_record(4'h1, {dot11_inst.byte_count, 8'h00, dot11_inst.byte_out});
            if (dot11_inst.fcs_out_strobe) begin
                model_record(4'h2, {dot11_inst.pkt_rate, dot11_inst.pkt_len, 7'b0, dot11_inst.fcs_ok});
                model_record(4'h4, {dot11_inst.phy_len_valid, 6'b0, dot11_inst.n_ofdm_sym, dot11_inst.n_bit_in_last_sym});
            end
            if (dot11_inst.pkt_header_valid_strobe)
                model_record(4'h3, {dot11_inst.pkt_rate, dot11_inst.pkt_len, 3'b0, dot11_inst.ht_sgi,
                    dot11_inst.ht_aggr_last, dot11_inst.ht_aggr, dot11_inst.ht_unsupport, dot11_inst.pkt_header_valid});
            if (dot11_inst.csi_valid)
                model_record(4'h5, dot11_inst.csi);
            if (model_sp_rise | model_lp_rise)
                model_record(4'h7, {dot11_inst.phase_offset_taken[15:0], 14'b0, model_lp_rise, model_sp_rise});
        end
    end
end
'''

_END_HOOK = ('// TB_NORMAL_FINISH_HOOK: private event END at the actual input boundary.\n'
             '    $fwrite(model_records_fd, "%016h\\n", {4\'hf, 4\'h0, '
             'tb_input_samples[23:0], tb_input_samples[31:0]});\n'
             '    $fclose(model_records_fd);')


def _install_record_probe(tb: Path) -> None:
    content = tb.read_text(encoding='utf-8-sig')
    require('MODEL_RECORD_PROBE_V1' not in content, 'Model record probe already installed')
    require(content.count('// TB_NORMAL_FINISH_HOOK') == 1 and
            content.count('// TB_INPUT_STOP_HOOK') == 1 and
            content.count('$finish;') == 1 and
            'reg [63:0] tb_input_samples;' in content and
            len(re.findall(r'(?m)^endmodule\s*$', content)) == 1,
            'Unexpected dot11_tb probe insertion points')
    content = content.replace('// TB_NORMAL_FINISH_HOOK', _END_HOOK)
    content = re.sub(r'(?m)^endmodule\s*$', lambda _: _PROBE_DECLARATIONS + '\nendmodule\n', content)
    tb.write_text(content, encoding='utf-8')


# --------------------------------------------------------------------------- viterbi model
_VITERBI_TCL = '''set out {{{out}}}
set xci {{{xci}}}
file mkdir $out
create_project viterbi_fs [file join $out p] -part {device} -force
read_ip [list $xci]
synth_ip [get_ips viterbi_v7_0]
set dcp [file join [file dirname $xci] viterbi_v7_0.dcp]
if {{![file isfile $dcp]}} {{ error "Missing synthesized IP checkpoint: $dcp" }}
open_checkpoint $dcp
write_verilog -mode funcsim -force [file join $out viterbi_v7_0_funcsim.v]
puts "VITERBI-FUNCSIM-PASS"
close_design
close_project
exit 0
'''


def prepare_viterbi_funcsim(out: Path, vivado: Path, explicit) -> Path:
    funcsim = out / 'source' / 'viterbi_v7_0_funcsim.v'
    if explicit is not None:
        require(Path(explicit).is_file(), 'Viterbi funcsim not found: ' + str(explicit))
        shutil.copyfile(explicit, funcsim)
        _print('Using supplied Viterbi functional simulation model: ' + str(explicit))
    elif (PART / 'viterbi_v7_0_funcsim.v').is_file():
        shutil.copyfile(PART / 'viterbi_v7_0_funcsim.v', funcsim)
        _print('Using locally cached Viterbi functional simulation model')
    else:
        cache = out / 'viterbi'
        cache.mkdir()
        tcl = cache / 'make_viterbi_funcsim.tcl'
        tcl.write_text(_VITERBI_TCL.format(out=cache.as_posix(),
                                           xci=(out / 'source' / 'rx_ip' / 'viterbi' /
                                                'viterbi_v7_0.xci').as_posix(),
                                           device=DEVICE), encoding='ascii')
        _print('Generating the Viterbi functional simulation model from the shipped IP '
               '(needs an AMD Viterbi licence)...')
        _vivado_batch(vivado, tcl, cache / 'vivado.log', 'VITERBI-FUNCSIM-PASS')
        generated = cache / 'viterbi_v7_0_funcsim.v'
        require(generated.is_file() and 'module viterbi_v7_0' in
                generated.read_text(errors='replace')[:200000],
                'Viterbi funcsim generation produced no module viterbi_v7_0')
        shutil.copyfile(generated, funcsim)
    require(funcsim.is_file(), 'Viterbi functional simulation model missing')
    require('module viterbi_v7_0' in funcsim.read_text(errors='replace')[:200000],
            'Not a viterbi_v7_0 functional simulation model: ' + str(funcsim))
    write_json(out / 'viterbi_funcsim_manifest.json',
               {'path': str(funcsim), 'sha256': sha(funcsim), 'bytes': funcsim.stat().st_size})
    return funcsim


# --------------------------------------------------------------------------- sim project
def _sim_project_tcl(out: Path) -> Path:
    src = out / 'source'
    xci = sorted((src / 'rx_ip').rglob('*.xci')) + sorted((src / 'cf_ip').rglob('*.xci'))
    require(xci, 'No IP .xci files were found in the hardware tree')
    rx_files = [p for p in sorted((src / 'rx_verilog').glob('*.v'))
                if p.name not in TB_AUX and p.name not in LEGACY_CE]
    extra_files = [src / 'rx_ip' / 'div_gen_new' / 'src' / 'div_gen.v',
                   src / 'extra_rtl' / 'div_gen_xlslice_0_0.v']
    for path in extra_files:
        require(path.is_file(), 'Missing receiver helper source: ' + str(path))
    rx_sv = [p for p in sorted((src / 'rx_verilog').glob('*.sv')) if p.name not in LEGACY_CE]
    cf_arith = sorted((src / 'cf_rtl' / 'arithmetic').glob('*.sv'))
    cf_sv = [p for p in sorted((src / 'cf_rtl').glob('*.sv')) if p.name != 'cf_pkg.sv']
    cf_pkg = src / 'cf_rtl' / 'cf_pkg.sv'
    include_dirs = [src / 'cf_rtl' / 'arithmetic', src / 'cf_rtl', src / 'rx_verilog']
    dpi = out / 'dpi'
    tb = src / 'rx_verilog' / 'dot11_tb.v'
    funcsim = src / 'viterbi_v7_0_funcsim.v'

    def tcl_list(items):
        return '[list ' + ' '.join('{' + Path(item).as_posix() + '}' for item in items) + ']'

    lines = [
        'set out {' + out.as_posix() + '}',
        'set src {' + src.as_posix() + '}',
        'create_project recv_sim [file join $out p] -part ' + DEVICE + ' -force',
        'set_property target_language Verilog [current_project]',
        'foreach xci ' + tcl_list(xci) + ' { read_ip [list $xci] }',
        'set_property USED_IN_SIMULATION false [get_files -quiet *viterbi_v7_0.xci]',
        'generate_target simulation [get_ips]',
        'export_ip_user_files -of_objects [get_ips] -no_script -sync -force -quiet',
        'foreach f ' + tcl_list(rx_files) + ' { read_verilog [list $f] }',
        'foreach f ' + tcl_list(extra_files) + ' { read_verilog [list $f] }',
        'foreach f ' + tcl_list(rx_sv) + ' { read_verilog -sv [list $f] }',
        'read_verilog -sv ' + tcl_list([cf_pkg]),
        'foreach f ' + tcl_list(cf_arith) + ' { read_verilog -sv [list $f] }',
        'foreach f ' + tcl_list(cf_sv) + ' { read_verilog -sv [list $f] }',
        'read_verilog ' + tcl_list([funcsim]),
        'set_property include_dirs ' + tcl_list(include_dirs) + ' [get_filesets sources_1]',
        'if {[llength [get_filesets -quiet sim_1]] == 0} { create_fileset -simset sim_1 }',
        'add_files -fileset sim_1 -norecurse ' + tcl_list([tb]),
        'set_property top dot11_tb [get_filesets sim_1]',
        'set_property include_dirs ' + tcl_list(include_dirs) + ' [get_filesets sim_1]',
        'set_property -name xsim.elaborate.xelab.more_options -value {-sv_lib dpi -sv_root "'
        + dpi.as_posix() + '"} -objects [get_filesets sim_1]',
        'set_property xsim.simulate.runtime {all} [get_filesets sim_1]',
        'launch_simulation -scripts_only',
        'puts "RECV-SIM-SCRIPTS-PASS"',
        'close_project',
        'exit 0',
    ]
    path = out / 'sim_project.tcl'
    path.write_text('\n'.join(lines) + '\n', encoding='ascii')
    return path


def generate_sim_scripts(out: Path, vivado: Path) -> Path:
    tcl = _sim_project_tcl(out)
    _print('Generating the private XSim project from the shipped RTL and IP customizations...')
    _vivado_batch(vivado, tcl, out / 'vivado_sim_project.log', 'RECV-SIM-SCRIPTS-PASS')
    sim = out / 'p' / 'recv_sim.sim' / 'sim_1' / 'behav' / 'xsim'
    for name in ('compile.bat', 'elaborate.bat', 'xsim.ini'):
        require((sim / name).is_file(), 'Missing generated simulation script: ' + str(sim / name))
    require(list(sim.glob('*_vlog.prj')) or list(sim.glob('*_vhdl.prj')),
            'No generated compilation project list in ' + str(sim))
    for path in (out / 'p').rglob('*.mif'):
        target = sim / path.name
        if not target.exists():
            shutil.copyfile(path, target)
    return sim


def _snapshot_name(elaborate_bat: Path) -> str:
    text = elaborate_bat.read_text(encoding='utf-8-sig', errors='replace')
    match = re.search(r'--?snapshot"?\s+"?([^\s"\\]+)', text)
    return match.group(1) if match else 'dot11_tb_behav'


def compile_snapshot(out: Path, checkpoint: Path, vivado: Path, viterbi_funcsim) -> dict:
    require((RX / 'verilog' / 'dot11_tb.v').is_file(), 'Missing receiver tree: ' + str(RX))
    require((CF / 'rtl' / 'cf_pkg.sv').is_file(), 'Missing channel-first RTL: ' + str(CF))
    _print('Exporting checkpoint: ' + str(checkpoint))
    model = export_checkpoint(checkpoint, out / 'model')
    require(model.get('status') == 'PASS', 'Checkpoint export did not pass')
    _print('Preparing the private receiver + channel-first RTL snapshot...')
    sources = _copy_sources(out)
    prepare_viterbi_funcsim(out, vivado, viterbi_funcsim)
    sim = generate_sim_scripts(out, vivado)
    _print('Compiling the C++ DPI CE oracle...')
    dpi = sources['dpi']
    shutil.copyfile(model['float_header'], dpi / 'ce_core_weights_s16mr_pc.h')
    shutil.copyfile(model['fixed_header'], dpi / 'ce_core_params_fx.h')
    runner = Runner(out, vivado)
    runner.execute(dpi, 'dpi_compile', 'xsc',
                   ['-c', '--gcc_compile_options', '-O2', 'ce_core_model.cpp', 'ce_core_dpi.cpp'])
    runner.execute(dpi, 'dpi_link', 'xsc', ['--shared', '-o', 'dpi'])
    require((dpi / 'dpi.a').is_file(), 'xsc did not produce dpi.a')
    _print('Compiling and elaborating the private XSim snapshot...')
    verilog_args = tool_args_or_none(sim / 'compile.bat', 'xvlog')
    vhdl_args = tool_args_or_none(sim / 'compile.bat', 'xvhdl')
    require(verilog_args is not None or vhdl_args is not None,
            'Generated compile.bat contains no compiler invocation')
    if verilog_args is not None:
        runner.execute(sim, 'compile_verilog', 'xvlog', verilog_args)
    if vhdl_args is not None:
        runner.execute(sim, 'compile_vhdl', 'xvhdl', vhdl_args)
    runner.execute(sim, 'elaborate', 'xelab', tool_args(sim / 'elaborate.bat', 'xelab'))
    require((sim / 'xsim.dir').is_dir(),
            'Elaboration did not produce xsim.dir; see ' + str(sim / 'elaborate.console.log'))
    snapshot = _snapshot_name(sim / 'elaborate.bat')
    (sim / 'run_all.tcl').write_text('run all\nquit\n', encoding='ascii')
    plan = {'simulation_dir': str(sim), 'snapshot': snapshot,
            'source': str(out / 'source'), 'model': str(out / 'model'),
            'parameters_dir': model['parameters_dir'], 'dpi': str(dpi)}
    write_json(out / 'plan.json', plan)
    return {'model': model, 'sources': sources, 'sim': sim, 'snapshot': snapshot,
            'dpi': dpi,
            'parameter_word_sha256': _parameter_word_sha256(Path(model['parameters_dir']))}


# --------------------------------------------------------------------------- case preparation
def _load(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def _resolve(value, base: Path) -> Path:
    path = Path(str(value))
    return (path if path.is_absolute() else base / path).resolve()


def scan_iq(path: Path) -> int:
    count, headers = 0, 0
    with path.open(encoding='ascii') as stream:
        for number, line in enumerate(stream, 1):
            fields = line.split()
            require(fields and all(re.fullmatch(r'[+-]?\d+', x) for x in fields),
                    'Invalid IQ line at ' + str(path) + ':' + str(number))
            if len(fields) == 2:
                require(all(-32768 <= int(x) <= 32767 for x in fields),
                        'IQ outside int16 at ' + str(path) + ':' + str(number))
                count += 1
            else:
                require(not count and headers == 0 and len(fields) in (8, 9),
                        'Only one leading 8/9-column metadata line is supported: ' +
                        str(path) + ':' + str(number))
                headers += 1
    require(count > 0, 'No IQ samples: ' + str(path))
    return count


def _integer(value, name, maximum=(1 << 31) - 1):
    require(type(value) is int and 0 <= value <= maximum,
            name + ' must be an integer in [0, ' + str(maximum) + '], got ' + repr(value))
    return value


def prepare_cases(config_path: Path, out: Path, overrides=None) -> list:
    config_path = Path(config_path).resolve()
    config = _load(config_path)
    if isinstance(config, list):
        config = {'cases': config}
    require(isinstance(config, dict) and isinstance(config.get('cases'), list) and config['cases'],
            '--cases JSON requires a nonempty cases list')
    require(not (config.keys() - {'defaults', 'cases'}),
            'Unknown cases JSON fields: ' + str(sorted(config.keys() - {'defaults', 'cases'})))
    defaults = config.get('defaults', {})
    require(isinstance(defaults, dict) and not (defaults.keys() - DEFAULTS.keys()),
            'Unknown TB defaults in cases JSON')
    overrides = {k: value for k, value in (overrides or {}).items() if value is not None}
    require(not (overrides.keys() - DEFAULTS.keys()), 'Unknown TB override')
    result, names = [], set()
    for index, row in enumerate(config['cases']):
        require(isinstance(row, dict), 'Case ' + str(index) + ' must be an object')
        allowed = {'name', 'case_id', 'packet_manifest', 'manifest', 'stimulus',
                   'stimulus_sha256', 'manifest_sha256', 'snr_db', 'tb'}
        require(not (row.keys() - allowed),
                'Case ' + str(index) + ': unknown fields ' +
                str(sorted(row.keys() - allowed)) + '; put TB controls inside tb')
        name = row.get('name', row.get('case_id', 'case_' + str(index).rjust(4, '0')))
        require(isinstance(name, str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,79}', name)
                and name.lower() not in names and name.lower() != 'run'
                and not re.fullmatch(r'(?i)(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])', name),
                'Invalid/duplicate case name: ' + repr(name))
        names.add(name.lower())
        truth_value = row.get('packet_manifest', row.get('manifest'))
        require(truth_value, name + ': packet_manifest is required for BER/PER denominators')
        truth_path = _resolve(truth_value, config_path.parent)
        truth = _load(truth_path)
        _, packets = sem._packet_specs(truth, None)
        stimulus = (_resolve(row['stimulus'], config_path.parent) if 'stimulus' in row
                    else _resolve(truth.get('stimulus_file', ''), truth_path.parent))
        require(stimulus.is_file(), name + ': stimulus file missing: ' + str(stimulus))
        original_sha = sha(stimulus)
        for recorded in (truth.get('stimulus_sha256'), row.get('stimulus_sha256')):
            require(recorded is None or recorded == original_sha,
                    name + ': stimulus SHA256 disagrees with truth/case')
        if row.get('manifest_sha256'):
            require(sha(truth_path) == row['manifest_sha256'],
                    name + ': packet manifest SHA256 differs')
        count = scan_iq(stimulus)
        options = row.get('tb', {})
        require(isinstance(options, dict) and not (options.keys() - DEFAULTS.keys()),
                name + ': unknown TB option')
        control = dict(DEFAULTS, **defaults)
        control.update(options)
        control.update(overrides)
        for key, value in control.items():
            _integer(value, key)
        for key in ('max_samples', 'packet_limit', 'packet_stride_samples', 'flush_samples'):
            _integer(control[key], key, MAX_SAMPLES)
        require(control['verbose_dumps'] in (0, 1), 'verbose_dumps must be 0 or 1')
        stride = control['packet_stride_samples'] or truth.get('stride_samples', 0)
        _integer(stride, 'packet_stride_samples', MAX_SAMPLES)
        control['packet_stride_samples'] = stride
        offset = truth.get('iq_count_offset', 0)
        require(type(offset) is int and offset == 0,
                name + ': this RTL timestamp adapter requires iq_count_offset=0')
        require(max(p['end'] for p in packets) <= count,
                name + ': truth includes transmissions beyond IQ EOF')
        packet_limit = control['packet_limit']
        caps = [count]
        if control['max_samples']:
            caps.append(control['max_samples'])
        if packet_limit:
            require(stride > 0 and packet_limit <= len(packets),
                    name + ': packet_limit needs a positive TX stride and cannot exceed ' +
                    str(len(packets)) + ' supplied packets')
            require(all(p['start'] == n * stride and p['end'] == (n + 1) * stride
                        for n, p in enumerate(packets)),
                    name + ': packet-limit requires contiguous fixed-stride slots starting at 0')
            caps.append(packet_limit * stride)
        samples = min(caps)
        require(0 < samples <= MAX_SAMPLES,
                name + ': one case supports at most ' + str(MAX_SAMPLES) +
                ' samples; split into batches')
        require(not any(p['start'] < samples < p['end'] for p in packets),
                name + ': sample limit cuts a transmitted packet slot; choose a slot boundary')
        selected = [p for p in truth['packets'] if p['slot_end_sample'] <= samples]
        require(selected, name + ': sample limit contains no complete transmitted packet slots')
        if 'tx_count' in truth:
            require(truth['tx_count'] == len(truth['packets']),
                    name + ': tx_count disagrees with truth')
        snr = row.get('snr_db', truth.get('snr_db'))
        require(snr is None or (type(snr) in (int, float) and math.isfinite(snr)),
                name + ': invalid SNR')
        require('snr_db' not in row or 'snr_db' not in truth or row['snr_db'] == truth['snr_db'],
                name + ': case SNR differs from IQ truth; changing a label does not change noise')
        tail_ns = max(control['drain_cycles'] * 10, control['flush_samples'] * 50)
        auto_ms = max(40, math.ceil((samples * 50 * 4 + tail_ns) / 1_000_000 + 20))
        effective_timeout = control['timeout_ms'] or auto_ms
        minimum_ms = (samples * 50 + tail_ns) / 1_000_000
        require(effective_timeout > minimum_ms,
                name + ': timeout_ms shorter than input playback/drain (' +
                f'{minimum_ms:.3f}' + ' ms)')
        directory = out / 'cases' / 'inputs' / name
        directory.mkdir(parents=True)
        private_stimulus = directory / 'stimulus.txt'
        shutil.copyfile(stimulus, private_stimulus)
        private_truth = dict(truth, packets=selected, tx_count=len(selected),
                             sample_count=samples,
                             source_isolated_packet_trials=truth.get('isolated_packet_trials'),
                             isolated_packet_trials=False, receiver_reset_samples=0,
                             receiver_mode='continuous_no_forced_packet_reset')
        private_truth['stimulus_file'] = str(private_stimulus)
        write_json(directory / 'packet_manifest.json', private_truth)
        result.append(dict(
            name=name, stimulus=str(private_stimulus),
            packet_manifest=str(directory / 'packet_manifest.json'),
            source_stimulus=str(stimulus), source_manifest=str(truth_path),
            source_manifest_sha256=sha(truth_path), stimulus_sha256=original_sha,
            samples_in_file=count, samples=samples, transmitted_packets=len(selected),
            snr_db=snr, scenario=truth.get('scenario', 'unspecified'),
            mcs=sorted({p['mcs'] for p in selected}), tb=control,
            effective_timeout_ms=effective_timeout,
            receiver_mode='continuous_no_forced_packet_reset'))
    write_json(out / 'cases.json', result)
    return result


def simulation_args(spec: dict, snapshot: str) -> list:
    options = dict(spec['tb'], timeout_ms=spec['effective_timeout_ms'])
    args = [snapshot, '-onfinish', 'quit', '-tclbatch', 'run_all.tcl', '-log', 'simulate.log']
    for key in DEFAULTS:
        if key in ('drain_cycles', 'record_bytes'):
            continue
        args.extend(['-testplusarg', PLUSARGS[key] + '=' + str(options[key])])
    args += ['-testplusarg', 'TB_CE_MHZ=200', '-testplusarg', 'TB_CE_PHASE_PS=0']
    return args


# --------------------------------------------------------------------------- execution
def _clear_generated(worker: Path, baseline: set) -> None:
    for path in list(worker.rglob('*')):
        if path.is_file() and path.relative_to(worker).as_posix() not in baseline:
            try:
                path.unlink()
            except OSError:
                pass


def _run_case(worker: Path, baseline: set, spec: dict, snapshot: str, out: Path,
              vivado: Path) -> dict:
    name = spec['name']
    _clear_generated(worker, baseline)
    shutil.copyfile(spec['stimulus'], worker / 'board_stim.txt')
    console = worker / ('simulate_' + name + '.console.log')
    _print('START ' + name + ' (snr=' + str(spec['snr_db']) + ' mcs=' + str(spec['mcs']) +
           ' packets=' + str(spec['transmitted_packets']) + ')')
    elapsed = execute(worker, 'simulate_case', 'xsim', simulation_args(spec, snapshot),
                      vivado, console)
    log = (worker / 'simulate.log').read_text(errors='replace')
    require('TB-FULL-DONE' in log, name + ': testbench did not reach TB-FULL-DONE')
    require(not BAD_LOG.search(log), name + ': simulator log reports an error')
    match = re.search(r'TB-FULL-DONE reason=\S+ input_samples=(\d+)', log)
    require(match is not None, name + ': missing TB-FULL-DONE sample counts')
    require(int(match.group(1)) == spec['samples'],
            name + ': TB consumed ' + match.group(1) + ' samples, expected ' +
            str(spec['samples']))
    require((worker / 'model_records.txt').is_file(), name + ': TB produced no record stream')
    case = out / 'cases' / name
    case.mkdir(parents=True, exist_ok=True)
    for filename in list(KEEP) + ['model_records.txt', 'simulate.log', 'cf_rx_xcheck.txt']:
        source = worker / filename
        if source.is_file():
            shutil.copyfile(source, case / filename)
    shutil.copyfile(console, case / 'simulate.console.log')
    adapter_runs, adapter_cycles = 0, set()
    adapter_file = case / 'cf_rx_xcheck.txt'
    if adapter_file.is_file():
        adapter_text = adapter_file.read_text(errors='replace')
        require('CF-RX-PARAM-PASS words=7576' in adapter_text,
                name + ': CF adapter did not bind the 7,576 parameter words')
        require(not re.search(r'(?i)FAIL|MISMATCH', adapter_text),
                name + ': CF adapter checker reports an error')
        for line in adapter_text.splitlines():
            if line.startswith('CF-RX-PASS'):
                adapter_runs += 1
                cycle = re.search(r'done_cycle=(\d+)', line)
                if cycle:
                    adapter_cycles.add(int(cycle.group(1)))
    statistical = metrics.analyze_case(case, spec['packet_manifest'])
    write_json(case / 'ber_per.json', statistical)
    aggregate = statistical['aggregate']
    _print('DONE  ' + name + ': PER=' + f'{aggregate["per"]:.4f}' + ' (' +
           str(aggregate['packet_errors']) + '/' + str(aggregate['transmitted_packets']) +
           ') CE=' + str(adapter_runs) + ' in ' + str(elapsed) + ' s')
    return {'case': name, 'scenario': spec['scenario'], 'mcs': spec['mcs'],
            'snr_db': spec['snr_db'], 'elapsed_seconds': elapsed,
            'transmitted_packets': spec['transmitted_packets'],
            'adapter_checks': {'ce_runs': adapter_runs, 'done_cycles': sorted(adapter_cycles)},
            'ber_per': statistical}


def _worker(slot: int, specs: list, out: Path, sim: Path, snapshot: str, vivado: Path):
    worker = out / 'workers' / ('w' + str(slot))
    worker.parent.mkdir(parents=True, exist_ok=True)
    _print('Worker ' + str(slot) + ': copying the elaborated XSim snapshot...')
    if worker.exists():
        shutil.rmtree(worker)
    shutil.copytree(sim, worker)
    baseline = {path.relative_to(worker).as_posix() for path in worker.rglob('*') if path.is_file()}
    write_json(out / 'workers' / ('w' + str(slot) + '.json'),
               {'template': str(sim), 'baseline_files': len(baseline)})
    results, failures = [], []
    for spec in specs:
        try:
            results.append(_run_case(worker, baseline, spec, snapshot, out, vivado))
        except Exception as exc:
            failures.append({'case': spec.get('name'), 'error': str(exc),
                             'traceback': traceback.format_exc()})
            _print('FAIL  ' + str(spec.get('name')) + ': ' + str(exc))
    return results, failures


# --------------------------------------------------------------------------- tables
def write_tables(out: Path, results: list) -> list:
    ordered = sorted(results, key=lambda row: (int(row['mcs']), row['snr_db'], row['case']))
    rows, groups = [], {}
    for result in ordered:
        aggregate = result['ber_per']['aggregate']
        rows.append({
            'case': result['case'], 'scenario': result['scenario'], 'mcs': result['mcs'],
            'snr_db': result['snr_db'],
            'transmitted_packets': aggregate['transmitted_packets'],
            'packet_errors': aggregate['packet_errors'],
            'packet_successes': aggregate['packet_successes'],
            'per': aggregate['per'],
            'detected_packets': aggregate['detected_packets'],
            'header_ok_packets': aggregate['header_ok_packets'],
            'psdu_complete_packets': aggregate['psdu_complete_packets'],
            'payload_bit_errors': aggregate['payload_bit_errors'],
            'payload_observed_bits': aggregate['payload_observed_bits'],
            'payload_transmitted_bits': aggregate['payload_transmitted_bits'],
            'payload_ber': aggregate['payload_ber'],
            'payload_coverage': aggregate['payload_coverage'],
            'ce_runs': result['adapter_checks']['ce_runs'],
            'sim_seconds': result['elapsed_seconds'],
        })
        key = (result['scenario'], str(result['mcs']), result['snr_db'])
        group = groups.setdefault(key, {
            'scenario': key[0], 'mcs': key[1], 'snr_db': key[2], 'batches': 0,
            'transmitted_packets': 0, 'packet_errors': 0, 'detected_packets': 0,
            'payload_bit_errors': 0, 'payload_observed_bits': 0,
            'payload_transmitted_bits': 0})
        group['batches'] += 1
        for field in ('transmitted_packets', 'packet_errors', 'detected_packets',
                      'payload_bit_errors', 'payload_observed_bits',
                      'payload_transmitted_bits'):
            group[field] += aggregate[field]
    summary = []
    for key in sorted(groups, key=lambda item: (int(item[1]), item[2])):
        group = groups[key]
        n, errors = group['transmitted_packets'], group['packet_errors']
        interval = sem.wilson_interval(errors, n)
        group.update({
            'per': errors / n,
            'packet_successes': n - errors,
            'per_wilson95_low': interval['lower'],
            'per_wilson95_high': interval['upper'],
            'per_zero_error_upper95_one_sided': sem.zero_error_upper(n) if errors == 0 else None,
            'payload_ber': (group['payload_bit_errors'] / group['payload_observed_bits']
                            if group['payload_observed_bits'] else None),
            'payload_coverage': (group['payload_observed_bits'] /
                                 group['payload_transmitted_bits']
                                 if group['payload_transmitted_bits'] else None),
            'per_definition': 'packet_errors / all_transmitted_slots',
            'ber_definition': 'sum_payload_bit_errors / observed_indexed_payload_bits',
        })
        summary.append(group)
    with (out / 'rtl_per_by_case.csv').open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    with (out / 'rtl_per_by_snr.csv').open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(summary[0]))
        writer.writeheader()
        writer.writerows(summary)
    write_json(out / 'rtl_per_by_snr.json', summary)
    with (out / 'rtl_packet_outcomes.csv').open('w', encoding='utf-8', newline='') as stream:
        fields = ['case', 'scenario', 'mcs', 'snr_db', 'packet_id', 'waveform_id', 'channel_id',
                  'detected', 'header_ok', 'psdu_complete', 'psdu_matches_tx', 'fcs_pass',
                  'packet_success', 'packet_error', 'payload_bit_errors',
                  'payload_observed_bits', 'payload_transmitted_bits']
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for result in ordered:
            for packet in result['ber_per']['per_packet']:
                row = {field: packet.get(field) for field in fields}
                row.update(case=result['case'], scenario=result['scenario'],
                           mcs=result['mcs'], snr_db=result['snr_db'])
                writer.writerow(row)
    return summary


# --------------------------------------------------------------------------- campaign
def run_campaign(args) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8')
    checkpoint = args.checkpoint.resolve()
    vivado = args.vivado.resolve()
    cases_path = args.cases.resolve()
    out = (args.out or (REPO / 'work' / 'full_receiver_per' /
                        ('run_' + datetime.now().strftime('%Y%m%d_%H%M%S')))).resolve()
    require(checkpoint.is_file(), 'Checkpoint does not exist: ' + str(checkpoint))
    require((vivado / 'settings64.bat').is_file(),
            'Vivado settings64.bat missing under ' + str(vivado))
    require(cases_path.is_file(), 'Cases JSON does not exist: ' + str(cases_path))
    require(not out.exists(), 'Output must be a new directory: ' + str(out))
    quoted(str(out))
    str(out).encode('ascii')
    require(os.name != 'nt' or ')' not in str(out),
            "Vivado 2025.2 cannot run below a folder whose name contains ')': move the repository: " + str(out))
    out.mkdir(parents=True, exist_ok=False)
    shutil.copyfile(cases_path, out / 'cases_input.json')
    summary = {
        'status': 'PREPARING', 'started_at': _now(), 'output': str(out),
        'python': sys.executable, 'vivado': str(vivado),
        'checkpoint': str(checkpoint), 'cases_input': str(cases_path),
        'repository': str(REPO),
        'scope': ('Full-receiver channel-first RTL PER: 100 MHz openofdm receiver + '
                  '200 MHz cf2r2 CE accelerator with the CF adapter; checkpoint exported '
                  'to the six fixed-point MEM images; PER from the testbench record stream. '
                  'Behavioural XSim simulation, not a board measurement.'),
        'receiver_mode': 'continuous_no_forced_packet_reset',
        'ce_mhz': 200, 'ce_phase_ps': 0, 'workers': args.workers,
    }
    write_json(out / 'summary.json', summary)
    try:
        cases = prepare_cases(cases_path, out, {})
        if args.limit:
            cases = cases[:args.limit]
        require(cases, 'Cases JSON produced no runnable cases')
        for case in cases:
            require(isinstance(case['mcs'], list) and len(case['mcs']) == 1,
                    'Unexpected MCS list: ' + repr(case['mcs']))
            case['mcs'] = int(case['mcs'][0])
        summary.update(cases=len(cases),
                       transmitted_packets=sum(case['transmitted_packets'] for case in cases),
                       snr_points=sorted({(case['mcs'], case['snr_db']) for case in cases},
                                         key=lambda item: (item[0], item[1])))
        write_json(out / 'summary.json', summary)
        _print('Prepared ' + str(len(cases)) + ' cases, ' +
               str(summary['transmitted_packets']) + ' transmitted packets')
        prepared = compile_snapshot(out, checkpoint, vivado, args.viterbi_funcsim)
        summary.update(checkpoint_sha256=prepared['model']['checkpoint_sha256'],
                       parameter_word_sha256=prepared['parameter_word_sha256'],
                       simulation_parameters=prepared['model']['parameters_dir'],
                       snapshot=prepared['snapshot'])
        write_json(out / 'summary.json', summary)
        if args.prepare_only:
            summary['status'] = 'PREPARED'
            write_json(out / 'summary.json', summary)
            _print('RRP-PREPARED ' + str(out / 'summary.json'))
            return 0
        workers = max(1, min(args.workers, len(cases)))
        chunks = [cases[index::workers] for index in range(workers)]
        chunks = [chunk for chunk in chunks if chunk]
        workers = len(chunks)
        summary.update(status='RUNNING', workers_started=workers)
        write_json(out / 'summary.json', summary)
        results, failures = [], []
        lock = threading.Lock()
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(_worker, index, chunk, out, prepared['sim'],
                                   prepared['snapshot'], vivado): index
                       for index, chunk in enumerate(chunks)}
            for future in as_completed(futures):
                index = futures[future]
                try:
                    rows, errors = future.result()
                except Exception as exc:
                    rows, errors = [], [{'worker': index, 'error': str(exc),
                                         'traceback': traceback.format_exc()}]
                    _print('WORKER ' + str(index) + ' FAILED: ' + str(exc))
                with lock:
                    results.extend(rows)
                    failures.extend(errors)
                    summary.update(completed_cases=len(results), failed_cases=len(failures))
                    if results:
                        summary['tables'] = write_tables(out, results)
                    write_json(out / 'summary.json', summary)
        summary['failures'] = failures
        if failures:
            raise RuntimeError(str(len(failures)) + ' case(s) failed; see summary.json failures')
        summary['tables'] = write_tables(out, results)
        summary['status'] = 'PASS'
        summary['finished_at'] = _now()
        write_json(out / 'summary.json', summary)
        _print('RRP-PASS ' + str(out / 'summary.json'))
        return 0
    except Exception as exc:
        summary.update(status='FAIL', error=str(exc), finished_at=_now())
        write_json(out / 'summary.json', summary)
        _print('RRP-FAIL ' + str(exc))
        return 1


# --------------------------------------------------------------------------- CLI
def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--checkpoint', type=Path, default=DEFAULT_CHECKPOINT,
                        help='trained .pt (default: 2_training/checkpoints/paper_model/model.pt)')
    parser.add_argument('--cases', type=Path, default=DEFAULT_CASES,
                        help='cases JSON (default: smoke/cases_smoke.json)')
    parser.add_argument('--out', type=Path, default=None,
                        help='new output directory (default: work/full_receiver_per/run_<timestamp>)')
    parser.add_argument('--vivado', default=None,
                        help='Vivado 2025.2 install directory or vivado.bat; default $VIVADO / $CF_VIVADO / '
                             '$HWAXI_VIVADO, then PATH')
    parser.add_argument('--workers', type=int, default=1,
                        help='parallel xsim workers in the PER campaign (default 1)')
    parser.add_argument('--limit', type=int, default=0, help='run only the first N cases')
    parser.add_argument('--prepare-only', action='store_true',
                        help='export/build/compile the snapshot but run no case')
    parser.add_argument('--viterbi-funcsim', type=Path, default=None,
                        help='already generated viterbi_v7_0 functional simulation model')
    args = parser.parse_args(argv)
    try:
        args.vivado = rr.resolve_vivado(args.vivado)
    except rr.ToolNotFound as exc:
        parser.error(str(exc))
    if args.workers < 1:
        parser.error('--workers must be positive')
    return run_campaign(args)


if __name__ == '__main__':
    raise SystemExit(main())
