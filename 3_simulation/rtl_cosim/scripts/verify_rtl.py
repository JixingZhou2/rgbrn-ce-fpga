"""Fresh xsim handover regression; writes only into a new, private output directory.

Uses the current checked-in/local RTL and generated Vivado simulation dependency
lists. It never runs historical installers, edits the project, or changes GUI runs.
Requires the existing IP/BD generated source files and Vivado 2025.2.
With --checkpoint, export a compatible .pt and run both ref and v25 cases.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import time
from datetime import datetime


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / 'scripts') not in sys.path:
    sys.path.insert(0, str(ROOT / 'scripts'))
sys.path.append(str(next(p for p in ROOT.parents if (p / 'tools' / 'repo_root.py').is_file()) / 'tools'))
import repo_root as rr  # noqa: E402
TREE = ROOT / 'openwifi-hw-rtlbnn'
RX = TREE / 'ip/openofdm_rx'
RTL = RX / 'verilog'
KEEP = '''demod_out.txt byte_out.txt descramble_out.txt fcs_out.txt signal_out.txt
ht_sig_out.txt phy_len.txt status_code.txt new_lts.txt ce_probe.txt ce_shadow_h.txt
ce_y_in.txt sync_long_frame_detected.txt short_preamble_detected.txt
equalizer_out.txt cpe.txt'''.split()
BAD_LOG = re.compile(r'(?im)^\s*(?:ERROR:|FATAL:|Fatal:)|TB-(?:SYS|FULL)-(?:TIMEOUT|DONE-WITH-ERRORS|ERROR)|BFM_ERR')
# Release adaptation: match any drive letter for the historical workspace root
# instead of embedding one workstation path in the source.
LEGACY_ROOT = re.compile(r'''(?i)[A-Z]:[\\/][^\\/\s"']+[\\/]AI_prj(?=[\\/\s"']|$)''')


def rebase_workspace(value: str) -> str:
    """Relocate only the recorded workspace root, never similarly named paths."""
    return LEGACY_ROOT.sub(lambda _match: ROOT.as_posix(), value)


def reference_paths() -> dict[str, Path]:
    return {'checkpoint': ROOT / 'claude_work/cnn_v6/bnn1d_tcn_s16mr_pc_best.pt',
            'cnn_directory': ROOT / 'claude_work/cnn',
            'metadata': ROOT / 'claude_work/ce_core/vectors_meta.txt'}


def export_checkpoint(checkpoint: Path, out: Path) -> dict:
    """Load PyTorch only when a checkpoint was requested."""
    from rtl_checkpoint_export import export_checkpoint as export
    return export(checkpoint, out)


def sha(path: Path) -> str:
    with path.open('rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


def write_json(path: Path, obj) -> None:
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')


def require(condition, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def quoted(arg) -> str:
    value = str(arg)
    require(not any(c in value for c in '\r\n"%'), f'Unsupported command argument: {value!r}')
    return '"' + value + '"'


def tool_args(script: Path, tool: str) -> list[str]:
    lines = script.read_text(encoding='utf-8-sig').splitlines()
    line = next((v.strip() for v in lines if re.match(r'(?i)^\s*call\s+' + tool + r'\s', v)), None)
    require(line is not None, f'Cannot find {tool} command in {script}')
    # posix=False preserves Windows backslashes in historical generated scripts.
    args = [v[1:-1] if len(v) >= 2 and v[0] == v[-1] == '"' else v
            for v in shlex.split(line, posix=False)[2:]]
    return [rebase_workspace(v) for v in args if v != '--incr']


def prepare_sources(out: Path, model_export: dict | None = None) -> tuple[dict[Path, Path], list[dict]]:
    src = out / 'source'
    copies: dict[Path, Path] = {}
    manifest = []
    inputs = list(RTL.iterdir()) + list((RTL / 'bnn_params').iterdir())
    inputs += list((RX / 'board_zcu102').glob('*.v'))
    inputs += [RX / 'board_zcu102/sim/tb_system.sv']
    inputs += list((TREE / 'ce_dpi').glob('*.h')) + list((TREE / 'ce_dpi').glob('*.cpp'))
    replacements = {}
    if model_export:
        # Use only this model's parameter metadata; never carry stale v6 notes.
        inputs = [p for p in inputs if p.parent != RTL / 'bnn_params']
        for path in Path(model_export['parameters_dir']).iterdir():
            if path.is_file() and path.suffix in {'.mem', '.json'}:
                original = RTL / 'bnn_params' / path.name
                inputs.append(original)
                replacements[original] = path
        replacements[TREE / 'ce_dpi/ce_core_weights_s16mr_pc.h'] = Path(model_export['float_header'])
        replacements[TREE / 'ce_dpi/ce_core_params_fx.h'] = Path(model_export['fixed_header'])
    for path in inputs:
        source = replacements.get(path, path)
        if not source.is_file():
            continue
        dest = src / path.relative_to(TREE)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, dest)
        if path.suffix.lower() in {'.v', '.sv', '.vh', '.svh', '.h', '.cpp', '.json', '.txt'}:
            content = dest.read_text(encoding='utf-8-sig')
            relocated = rebase_workspace(content)
            if relocated != content:
                dest.write_text(relocated, encoding='utf-8')
        copies[path.resolve()] = dest.resolve()
        row = {'source': str(source), 'snapshot': str(dest), 'source_sha256': sha(source)}
        if path in replacements:
            row['replaces'] = str(path)
        manifest.append(row)

    private_rtl = src / RTL.relative_to(TREE)
    copies[RTL.resolve()] = private_rtl.resolve()
    # Private configuration: RTL drives the receiver; C++ fixed point is reference.
    (private_rtl / 'cosim_defs.v').write_text('''`ifndef COSIM_DEFS_V
`define COSIM_DEFS_V
`define CE_LAT_VAL 130
`define CE_MODE_VAL 2
`define CE_HT_EDGE_VAL 1
`define CE_IMPL_VAL 2
`endif
''', encoding='ascii')
    predef = private_rtl / 'openofdm_rx_pre_def.v'
    content, count = re.subn(r'(?m)^`define SAMPLE_FILE .+$', '`define SAMPLE_FILE "board_stim.txt"', predef.read_text())
    require(count == 1, 'Expected exactly one SAMPLE_FILE definition')
    predef.write_text(content, encoding='utf-8')
    defs = private_rtl / 'ce_core_rtl_defs.vh'
    params = (private_rtl / 'bnn_params').as_posix() + '/'
    content, count = re.subn(r'(?m)^(\s*`define CE_PARAM_DIR)\s+"[^"]+"', lambda m: m[1] + ' "' + params + '"', defs.read_text())
    require(count == 2, 'Expected simulation and synthesis CE_PARAM_DIR defaults')
    defs.write_text(content, encoding='utf-8')
    if model_export:
        from rtl_model_checks import install_fullchain_probe
        install_fullchain_probe(private_rtl / 'dot11_tb.v')
    for row in manifest:
        row['snapshot_sha256'] = sha(Path(row['snapshot']))
        row['private_adaptation'] = row['source_sha256'] != row['snapshot_sha256']
    return copies, manifest


def prepare_stage(out: Path, name: str, template: Path, top: str, copies: dict, dpi: Path) -> dict:
    run = out / name / 'run'
    run.mkdir(parents=True)
    dependencies = []
    for suffix in ('vlog', 'vhdl'):
        project = template / f'{top}_{suffix}.prj'
        require(project.is_file(), f'Missing generated project: {project}')

        def absolute(match):
            raw = rebase_workspace(match[1])
            original = Path(raw) if Path(raw).is_absolute() else template / raw
            original = original.resolve()
            require(original.exists(), f'Missing simulation dependency: {original}')
            mapped = copies.get(original, original)
            dependencies.append({'recorded': match[1], 'source': str(original), 'used': str(mapped), 'is_file': mapped.is_file()})
            return '"' + mapped.as_posix() + '"'

        text = re.sub(r'"([^"\r\n]+)"', absolute, project.read_text(encoding='utf-8-sig'))
        (run / project.name).write_text(text, encoding='utf-8')
    (run / 'xsim.ini').write_text(rebase_workspace((template / 'xsim.ini').read_text()), encoding='utf-8')
    # Generated LUT/BD initialization files are runtime inputs, not prior results.
    for pattern in ('*.mif', '*.mem'):
        for path in template.glob(pattern):
            (run / path.name).write_text(rebase_workspace(path.read_text()), encoding='utf-8')
            dependencies.append({'source': str(path), 'used': str(run / path.name), 'is_file': True})
    (run / 'run_all.tcl').write_text('run all\nquit\n', encoding='ascii')
    compile_args = tool_args(template / 'compile.bat', 'xvlog')
    vhdl_args = tool_args(template / 'compile.bat', 'xvhdl')
    elaborate_args = tool_args(template / 'elaborate.bat', 'xelab')
    elaborate_args[elaborate_args.index('-sv_root') + 1] = dpi.as_posix()
    write_json(out / name / 'dependencies.json', dependencies)
    return {'name': name, 'run': str(run), 'top': top, 'compile': compile_args,
            'vhdl': vhdl_args, 'elaborate': elaborate_args}


class Runner:
    def __init__(self, out: Path, vivado: Path):
        self.out = out
        self.vivado = vivado
        self.commands = []

    def execute(self, cwd: Path, name: str, tool: str, args: list[str], *, python=False):
        stamp = datetime.now().astimezone().isoformat()
        executable = Path(sys.executable) if python else self.vivado / 'bin' / (tool + '.bat')
        require(executable.is_file(), f'Tool missing: {executable}')
        line = ' '.join(quoted(v) for v in [executable, *args])
        wrapper = cwd / (name + '.bat')
        body = ['@echo off', 'set NoDefaultCurrentDirectoryInExePath=', 'set PYTHONHOME=',
                'set PYTHONPATH=', 'set PYTHONIOENCODING=utf-8', 'set PYTHONDONTWRITEBYTECODE=1',
                'call ' + quoted(self.vivado / 'settings64.bat') + ' >nul',
                'set PYTHONHOME=', 'set PYTHONPATH=']
        if python:
            # This reference has only 1/20 vectors and must not initialize CUDA.
            body += ['set CUDA_VISIBLE_DEVICES=-1', 'set OMP_NUM_THREADS=4',
                     'set MKL_NUM_THREADS=4', 'set OPENBLAS_NUM_THREADS=4',
                     'set NUMEXPR_NUM_THREADS=4']
        body += [('call ' if not python else '') + line, 'exit /b %errorlevel%']
        wrapper.write_bytes(('\r\n'.join(body) + '\r\n').encode('ascii'))
        record = {'time': stamp, 'cwd': str(cwd), 'command': line, 'log': str(cwd / (name + '.console.log'))}
        self.commands.append(record)
        write_json(self.out / 'commands.json', self.commands)
        print(f'[{stamp}] {name}: {tool}; log={record["log"]}', flush=True)
        started = time.monotonic()
        with Path(record['log']).open('wb') as log:
            result = subprocess.run(['cmd.exe', '/d', '/c', str(wrapper)], cwd=cwd, stdout=log, stderr=subprocess.STDOUT)
        record.update(exit_code=result.returncode, elapsed_seconds=round(time.monotonic() - started, 2))
        write_json(self.out / 'commands.json', self.commands)
        require(result.returncode == 0, f'{name} failed with exit {result.returncode}; see {record["log"]}')
        content = Path(record['log']).read_text(errors='replace')
        require(not BAD_LOG.search(content), f'{name} reported an error; see {record["log"]}')


def check_checker(path: Path, packets: int):
    require(path.is_file(), f'Missing checker output: {path}')
    content = path.read_text(errors='replace')
    require(f'runs checked {packets}: PASS {packets}, WARN 0, FAIL 0;' in content, f'Incomplete/failing checker: {path}')
    require('[xchk] RESULT: PASS' in content, f'Checker did not pass: {path}')
    require('C++ model parameters = bnn_params files (7576 words)' in content, f'Parameter cross-check missing: {path}')
    require(content.count('lat 1773, H complete +130') == packets, f'Unexpected CE latency: {path}')


def save_case(run: Path, target: Path, system: bool):
    target.mkdir(parents=True)
    names = ['ce_xcheck.txt', 'simulate.log']
    names += ['sys_records.txt', 'sys_ce_probe.txt', 'sys_ce_y_in.txt', 'sys_ce_h.txt'] if system else KEEP
    for name in names:
        require((run / name).is_file(), f'Missing simulation output: {run / name}')
        shutil.copyfile(run / name, target / name)
    if not system and (run / 'model_records.txt').is_file():
        shutil.copyfile(run / 'model_records.txt', target / 'model_records.txt')


def check_fullchain(case: Path, baseline: Path, packets: int, good: int):
    check_checker(case / 'ce_xcheck.txt', packets)
    for name in KEEP:
        require((baseline / name).is_file(), f'Missing baseline: {baseline / name}')
        require(sha(case / name) == sha(baseline / name), f'Full-chain regression changed {name}')
    rows = [line.split() for line in (case / 'fcs_out.txt').read_text().splitlines() if line.strip()]
    require(len(rows) == packets and sum(int(row[1]) for row in rows) == good, 'Unexpected packet/FCS count')


def check_system(case: Path, packets: int, records: int, good: int):
    check_checker(case / 'ce_xcheck.txt', packets)
    log = (case / 'simulate.log').read_text(errors='replace')
    require('TB-SYS-DONE at ' in log and not BAD_LOG.search(log), 'System testbench incomplete or failed')
    for key, value in [('UNDERFLOW', 0), ('DROPS', 0), ('RECORDS', records), ('PKTS', packets), ('FCS_OK', good)]:
        require(re.search(r'TB-SYS:\s+' + key + r'\s+' + str(value) + r'\b', log), f'Unexpected system {key}')
    require('0 monitor/model mismatches, 0 without monitor data' in log, 'System DDR/monitor mismatch')
    require('pl_ps_irq0[1:0] after clearing IOC = 00' in log, 'DMA interrupt clear failed')


def main(argv=None):
    # PowerShell/redirected Windows streams may otherwise default to cp1252.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8')
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--vivado', default=None,
                    help='Vivado 2025.2 install directory or vivado.bat; default $VIVADO / $CF_VIVADO / $HWAXI_VIVADO, then PATH')
    ap.add_argument('--output', type=Path)
    ap.add_argument('--checkpoint', type=Path, help='trained .pt file; exports private weights and runs the complete ref + v25 suite')
    ap.add_argument('--include-v25', action='store_true')
    ap.add_argument('--prepare-only', action='store_true')
    ap.add_argument('--cases', type=Path, help='JSON list of IQ/truth cases for long, multi-SNR BER/PER simulations')
    ap.add_argument('--stages', choices=('both', 'fullchain'), default='both')
    for flag in ('max-samples', 'packet-limit', 'packet-stride-samples', 'timeout-ms',
                 'flush-samples', 'drain-cycles', 'record-bytes', 'verbose-dumps'):
        ap.add_argument('--' + flag, type=int, default=None, help='override all --cases entries; see RTL_LONG_SIMULATION.md')
    args = ap.parse_args(argv)
    try:
        args.vivado = rr.resolve_vivado(args.vivado)
    except rr.ToolNotFound as exc:
        ap.error(str(exc))
    controls = ('max_samples', 'packet_limit', 'packet_stride_samples', 'timeout_ms',
                'flush_samples', 'drain_cycles', 'record_bytes', 'verbose_dumps')
    if args.cases:
        require(not args.include_v25, '--cases selects its own inputs; omit --include-v25')
        from rtl_long_sim import run_campaign
        return run_campaign(args)
    require(not any(getattr(args, key) is not None for key in controls) and args.stages == 'both',
            'Length/stage overrides require --cases with transmitted-packet truth; the default regression stays fixed')
    include_v25 = args.include_v25 or args.checkpoint is not None
    out = (args.output or ROOT / 'verification' / ('rtl_' + datetime.now().strftime('%Y%m%d_%H%M%S_%f'))).resolve()
    require(not out.exists(), f'Output must be a new directory: {out}')
    # Generated batch files must be ASCII and must not expand user-provided %variables%.
    quoted(out)
    str(out).encode('ascii')
    out.mkdir(parents=True)
    summary = {'status': 'PREPARING', 'output': str(out), 'python': sys.executable,
               'vivado': str(args.vivado), 'cases': [], 'fresh_compile': True,
               'workspace': str(ROOT),
               'checkpoint_mode': args.checkpoint is not None,
               'include_v25': include_v25, 'validation_mode': 'v6_golden',
               'started_at': datetime.now().astimezone().isoformat(),
               'scope': 'RTL/full-chain and PS VIP/DMA system behavioral simulation; no FPGA hardware run'}
    try:
        require((args.vivado / 'settings64.bat').is_file(), 'Vivado settings64.bat missing')
        references = reference_paths()
        model_export = None
        if args.checkpoint is not None:
            print(f'Exporting checkpoint: {args.checkpoint.resolve()}', flush=True)
            model_export = export_checkpoint(args.checkpoint.resolve(), out / 'model')
            references['checkpoint'] = Path(model_export['normalized_checkpoint'])
            summary.update(model_export=model_export['manifest'],
                           checkpoint=str(args.checkpoint.resolve()),
                           checkpoint_sha256=model_export['checkpoint_sha256'],
                           validation_mode='v6_golden' if model_export['matches_canonical_parameters'] else 'checkpoint_consistency')
            print(f'Export complete; validation={summary["validation_mode"]}', flush=True)
        for key, path in references.items():
            require(path.exists(), f'Missing current-workspace reference {key}: {path}')
        summary['reference_paths'] = {key: str(path) for key, path in references.items()}
        copies, manifest = prepare_sources(out, model_export) if model_export else prepare_sources(out)
        write_json(out / 'source_manifest.json', manifest)
        dpi = out / 'source/ce_dpi'
        full = prepare_stage(out, 'fullchain', RX / 'openofdm_rx/openofdm_rx.sim/sim_2/behav/xsim', 'dot11_tb', copies, dpi)
        system = prepare_stage(out, 'system', RX / 'zcu102_bnn/zcu102_bnn.sim/sim_sys/behav/xsim', 'tb_system', copies, dpi)
        plan = {'fullchain': full, 'system': system, 'dpi': str(dpi)}
        write_json(out / 'plan.json', plan)
        summary['status'] = 'PREPARED' if args.prepare_only else 'RUNNING'
        write_json(out / 'summary.json', summary)
        print(f'Prepared isolated regression: {out}', flush=True)
        if args.prepare_only:
            return 0
        runner = Runner(out, args.vivado.resolve())
        runner.execute(dpi, 'dpi_compile', 'xsc', ['-c', '--gcc_compile_options', '-O2', 'ce_core_model.cpp', 'ce_core_dpi.cpp'])
        runner.execute(dpi, 'dpi_link', 'xsc', ['--shared', '-o', 'dpi'])
        require((dpi / 'dpi.a').is_file(), 'xsc did not produce dpi.a')
        cases = [('ref', 'ht_mcs7_gi1_aggr0_len14_pre100_post200_openwifi.txt', 1, 157, 1)]
        if include_v25:
            cases += [('v25', 'ber_valch_snr25dB.txt', 20, 3121, 12)]
        model_results = {}
        for stage in (full, system):
            run = Path(stage['run'])
            runner.execute(run, 'compile_verilog', 'xvlog', stage['compile'])
            runner.execute(run, 'compile_vhdl', 'xvhdl', stage['vhdl'])
            runner.execute(run, 'elaborate', 'xelab', stage['elaborate'])
            elaboration = (run / 'elaborate.log').read_text(errors='replace')
            require('Built simulation snapshot' in elaboration and not BAD_LOG.search(elaboration), 'Elaboration failed')
            for label, stimulus, packets, records, good in cases:
                shutil.copyfile(RX / 'testing_inputs/simulated' / stimulus, run / 'board_stim.txt')
                runner.execute(run, 'simulate_' + label, 'xsim', [stage['top'] + '_behav', '-onfinish', 'quit', '-tclbatch', 'run_all.tcl', '-log', 'simulate.log'])
                case = out / stage['name'] / label
                save_case(run, case, stage['name'] == 'system')
                metrics = {}
                golden_mode = summary['validation_mode'] == 'v6_golden'
                if stage['name'] == 'fullchain':
                    if model_export:
                        from rtl_model_checks import check_fullchain as check_model_fullchain
                        check_checker(case / 'ce_xcheck.txt', packets)
                        metrics = check_model_fullchain(case, packets)
                        model_results[label] = metrics
                    if golden_mode:
                        check_fullchain(case, TREE / 'results/bnn_r' / ('r_i2m2_' + label), packets, good)
                else:
                    if model_export:
                        from rtl_model_checks import check_system as check_model_system
                        check_checker(case / 'ce_xcheck.txt', packets)
                        metrics = check_model_system(case, out / 'fullchain' / label, packets)
                    if golden_mode:
                        check_system(case, packets, records, good)
                    runner.execute(case, 'sys_xcheck', 'python', ['-B', str(RX / 'board_zcu102/sim/sys_xcheck.py'), str(case), str(out / 'fullchain' / label),
                        '--ckpt', str(references['checkpoint']), '--cnn-dir', str(references['cnn_directory']),
                        '--meta', str(references['metadata']), '--json', str(case / 'sys_xcheck.json')], python=True)
                    data = json.loads((case / 'sys_xcheck.json').read_text())
                    if model_export:
                        from rtl_model_checks import check_crosscheck
                        metrics.update(check_crosscheck(data, model_results[label], packets))
                        for warning in metrics.get('quality_warnings', []):
                            print(f'Model quality: {warning}', flush=True)
                    if golden_mode:
                        expected = {'records_identical_to_dot11_tb': True, 'packets': packets, 'crc_valid': good,
                                'fcs_flag_matches_crc': True, 'cpp_checker': 'PASS', 'ce_runs': packets,
                                'ce_lat_cycles_min': 1775, 'ce_lat_cycles_max': 1775}
                        for key, value in expected.items():
                            require(data.get(key) == value, f'System cross-check {key}: expected {value!r}, got {data.get(key)!r}')
                        require(data.get('nmse_rtl_vs_py_worst_db', 0) < -30, 'PyTorch comparison unavailable or worse than -30 dB')
                        require(data.get('snr_diff_max_db', 999) < 0.04 and data.get('g_diff_max', 999) < 0.0001, 'SNR/gate reference mismatch')
                        # Exact complete record equality with the preserved system golden case.
                        golden = TREE / 'results/zcu102/sys_sim' / label / 'sys_records.txt'
                        require(sha(case / 'sys_records.txt') == sha(golden), 'System records differ from preserved golden case')
                        metrics.update({key: data[key] for key in ('nmse_rtl_vs_py_worst_db', 'snr_diff_max_db', 'g_diff_max')})
                        metrics['float_quality_passed'] = True
                summary['cases'].append({'stage': stage['name'], 'case': label,
                    'packets': metrics.get('packets', packets), 'fcs_ok': metrics.get('good', good),
                    'ce_runs': packets, 'metrics': metrics, 'status': 'PASS'})
                write_json(out / 'summary.json', summary)
                print(f'PASS: {stage["name"]}/{label}', flush=True)
        summary['status'] = 'PASS'
        return 0
    except Exception as exc:
        summary['status'] = 'FAIL'
        summary['error'] = str(exc)
        print(f'FAIL: {exc}', file=sys.stderr, flush=True)
        return 1
    finally:
        summary['finished_at'] = datetime.now().astimezone().isoformat()
        write_json(out / 'summary.json', summary)
        print(f'Summary: {out / "summary.json"}', flush=True)


if __name__ == '__main__':
    sys.exit(main())
