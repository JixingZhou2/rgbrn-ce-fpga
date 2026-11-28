"""Collect out-of-context (OOC) synthesis and RTL latency of the eight channel-first configurations.
Historical predecessor runs are included only with --include-legacy.
Reads run directories only; writes results.csv, table.md, reports/<tag>/ (small evidence files, no checkpoints,
no Vivado reports) and rtl_latency/<tag>/ (latency.csv and summary.json of every RTL simulation), the layout of the tracked results/.

usage (repository root):  python -B 6_experiments/dse/collect.py [--out DIR] [--include-legacy]

Inputs (defaults, override with the environment variables in brackets)
  RTL simulation runs     <repo>/3_simulation/rtl_cosim/verification/dse/iso_<tag>     [RGBRN_DSE_SIM]
                          (produced by run_sims.ps1; latency.csv + summary.json per configuration)
  OOC synthesis runs      <repo>/4_fpga/build/dse_synth/<tag>/build/                    [RGBRN_DSE_SYNTH]
                          (produced by run_synth_lane.ps1 / run_synth_queue*.ps1 / run_pred_job.ps1)
  baseline OOC synthesis  <repo>/4_fpga/build/dse_synth/pe64x64_b64/build/             [RGBRN_DSE_BASELINE]
  job table               <repo>/work/dse/jobs.csv                                       [RGBRN_DSE_JOBS]
  BPA latency run (--include-legacy)   recorded copy results/rtl_latency/pred_all32_b64/ of this folder
                          (the BPA simulation needs the earlier RTL tree, which is not part of the repository)  [RGBRN_DSE_PRED_SIM]
  BPA adoption record (--include-legacy)   optional JSON with the SHA-256 of the BPA RTL files (not shipped)  [RGBRN_DSE_ADOPTION]
Output (default <repo>/work/dse/results, git-ignored; --out or RGBRN_DSE_OUT)
  results.csv, table.md and reports/<tag>/ with the small evidence files (JSON, xdc, sv).
  An existing results.csv is never overwritten, and the tracked results/ folder of this experiment is refused.
  Vivado reports (*.rpt) and logs embed host and path strings and are NOT copied: every number that matters is
  extracted into results.csv.
"""
import argparse, csv, json, os, re, shutil, statistics, sys
from pathlib import Path

REPO = next((p for p in Path(__file__).resolve().parents if (p / 'tools' / 'repo_root.py').is_file()),
            Path(__file__).resolve().parents[2])
HERE = Path(__file__).resolve().parent
SIM = Path(os.environ.get('RGBRN_DSE_SIM') or REPO / '3_simulation' / 'rtl_cosim' / 'verification' / 'dse')   # RTL simulation (latency)
SYN = Path(os.environ.get('RGBRN_DSE_SYNTH') or REPO / '4_fpga' / 'build' / 'dse_synth')                       # OOC synthesis runs
BASE = Path(os.environ.get('RGBRN_DSE_BASELINE') or SYN / 'pe64x64_b64' / 'build')                             # baseline synthesis (PE 64+64, b64)
JOBS = Path(os.environ.get('RGBRN_DSE_JOBS') or REPO / 'work' / 'dse' / 'jobs.csv')
PRED_SIM = Path(os.environ.get('RGBRN_DSE_PRED_SIM') or HERE / 'results' / 'rtl_latency' / 'pred_all32_b64')     # BPA isolated run (12 frames)
ADOPTION = Path(os.environ['RGBRN_DSE_ADOPTION']) if os.environ.get('RGBRN_DSE_ADOPTION') else None
LAT_MHZ = 200.0                                  # latency_us = cycles / 200 MHz

# predecessor organisation: 7 blocks x 32 folded PEs, single lane, 64/4 banks
PRED_TAG = 'pred_all32_b64'
TAGS = [f'pe{pe}_b{b}' for pe in ('64x64', '32x32') for b in (64, 32, 16, 8)]
# configurations whose synthesis was not run for the paper: their row keeps the simulated latency only
LATENCY_ONLY = {'pe64x64_b8', 'pe32x32_b8', 'pe32x32_b16', 'pe32x32_b32'}
EXTRA_RUNS = {'pe64x64_b64_resynth_t2': 'pe64x64_b64'}   # optional determinism / thread-independence re-synthesis of the baseline

FLOW_KEYS = ['top', 'interface', 'synthesis_top', 'period_ns', 'banks', 'stage', 'mode', 'clock_site',
             'io_delay_fraction', 'clock_uncertainty_fraction', 'clock_uncertainty_scope', 'hold_uncertainty_model',
             'false_paths', 'multicycle_paths']


def rel(path):
    try:
        return Path(path).resolve().relative_to(REPO).as_posix()
    except ValueError:
        return Path(path).name


def hms(s):
    h, m, sec = (int(x) for x in s.split(':'))
    return h * 3600 + m * 60 + sec


def parse_util(path):
    txt = path.read_text(errors='replace')

    def row(label):
        m = re.search(r'^\|\s*' + re.escape(label) + r'\s*\|\s*([\d.]+)\s*\|', txt, re.M)
        return int(float(m.group(1))) if m else None
    return dict(clb_lut=row('CLB LUTs*'), lut_logic=row('LUT as Logic'), lut_mem=row('LUT as Memory'),
                lut_dram=row('LUT as Distributed RAM'), lut_srl=row('LUT as Shift Register'),
                clb_ff=row('CLB Registers'), carry8=row('CARRY8'), ramb36=row('RAMB36/FIFO*'),
                ramb18=row('RAMB18'), bram_tiles=row('Block RAM Tile'), dsp48e2=row('DSPs'))


def parse_timing(path):
    lines = path.read_text(errors='replace').splitlines()
    for i, l in enumerate(lines):
        if 'WNS(ns)' in l and 'TNS(ns)' in l and 'Design Timing Summary' in ' '.join(lines[max(0, i - 4):i]):
            vals = lines[i + 2].split()
            if len(vals) >= 8:
                return dict(wns=float(vals[0]), tns=float(vals[1]), tns_fail=int(vals[2]), tns_total=int(vals[3]),
                            whs=float(vals[4]), ths=float(vals[5]), ths_fail=int(vals[6]), ths_total=int(vals[7]))
    return {}


def parse_worst_paths(path):
    """Source -> destination of the first (worst) setup and hold path of timing_synth.rpt."""
    t = path.read_text(errors='replace').splitlines()
    out = {}
    for key, head in (('worst_setup_path', 'Max Delay Paths'), ('worst_hold_path', 'Min Delay Paths')):
        idx = next((i for i, l in enumerate(t) if l.startswith(head)), None)
        if idx is None:
            continue
        blk = t[idx:idx + 16]
        src = next((l.split(':', 1)[1].strip().split()[0] for l in blk if l.strip().startswith('Source:')), '')
        dst = next((l.split(':', 1)[1].strip().split()[0] for l in blk if l.strip().startswith('Destination:')), '')
        out[key] = f'{src} -> {dst}'
    return out


def parse_vivado_log(path):
    """synth_design elapsed seconds, the largest 'peak' memory (MB) of the main process and the Vivado version, from vivado.log."""
    if not path.exists():
        return {}
    txt = path.read_text(errors='replace')
    res = {}
    m = re.findall(r'^synth_design: Time \(s\): cpu = (\d+:\d+:\d+) ; elapsed = (\d+:\d+:\d+) \. Memory \(MB\): peak = ([\d.]+)', txt, re.M)
    if m:
        res['synth_design_elapsed_s'] = hms(m[-1][1])
        res['synth_design_cpu_s'] = hms(m[-1][0])
        res['synth_design_peak_mb'] = round(float(m[-1][2]))
    peaks = [float(x) for x in re.findall(r'Memory \(MB\): peak = ([\d.]+)', txt)]
    if peaks:
        res['vivado_main_peak_mb'] = round(max(peaks))
    v = re.search(r'^# Vivado v([\d.]+) \(', txt, re.M) or re.search(r'Vivado v([\d.]+)\s*\(64-bit\)', txt)
    if v:
        res['vivado_version'] = v.group(1)
    return res


def jobs_rows():
    """jobs.csv rows written by the lane/queue scripts: tag,start,end,exit,wall_s (wall_s may carry a thousands comma)."""
    rows = {}
    if JOBS.exists():
        for line in JOBS.read_text(encoding='utf-8-sig').splitlines()[1:]:
            m = re.match(r'^([^,]+),([^,]+),([^,]+),(-?\d+),([\d,]+)$', line.strip())
            if m:
                rows[m.group(1)] = dict(tag=m.group(1), start=m.group(2), end=m.group(3), exit=m.group(4),
                                        wall_s=m.group(5).replace(',', ''))
    return rows


def latency_dir(d):
    """Latency of a frame = output_valid - frontend_launch of latency.csv; summary.json carries the bit-exactness status."""
    rows = list(csv.DictReader((d / 'latency.csv').open()))
    lat = [int(r['output_valid']) - int(r['frontend_launch']) for r in rows]
    s = json.loads((d / 'summary.json').read_text())
    iso = s.get('isolated_latency_cycles') or s.get('launch_to_output_valid_cycles')   # CF2 simulations / BPA simulation
    return dict(latency_cycles=lat[0], latency_median_cycles=statistics.median(lat), n_frames=len(lat),
                sim_status=s['status'], sim_json_isolated=iso[0], sim_dir=rel(d))


def copy_latency(d, tag, out):
    """Copy the two small files of an RTL-simulation run (latency.csv, summary.json) so that the output directory has the layout of the tracked results/."""
    dst = out / 'rtl_latency' / tag
    dst.mkdir(parents=True, exist_ok=True)
    for name in ('latency.csv', 'summary.json'):
        shutil.copyfile(d / name, dst / name)


def manifest_hashes(run_dir):
    m = json.loads((run_dir / 'source_manifest.json').read_text())
    return {r['source']: r['source_sha256'] for r in m['files']}, m.get('parameters_directory')


def flow_identity(run_dir, predecessor=False):
    """Compare a run's frozen inputs and build config with the baseline.
    CF2 runs: every captured source file (RTL, IP, six parameter MEMs, scripts) must be hash-identical to the baseline's.
    BPA run (different RTL tree): the six V3 parameter MEMs must be identical to the baseline's, the RTL hashes must match
    the adoption record when one is given, and the flow keys of build_config.json must equal the baseline's."""
    if run_dir == BASE:
        return 'BASELINE', ''
    try:
        ca = json.loads((BASE / 'build_config.json').read_text())
        cb = json.loads((run_dir / 'build_config.json').read_text())
        if not predecessor:
            a, pa = manifest_hashes(BASE)
            b, pb = manifest_hashes(run_dir)
            bad = sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))
            src = 'IDENTICAL' if (not bad and pa == pb) else 'DIFFERENT: ' + ';'.join(Path(x).name for x in bad) + (' params_dir' if pa != pb else '')
            diff = ','.join(k for k in sorted(set(ca) | set(cb)) if ca.get(k) != cb.get(k))
            return src, diff
        m = json.loads((run_dir / 'source_manifest.json').read_text())
        mb = json.loads((BASE / 'source_manifest.json').read_text())

        def mems(doc):
            return {Path(r['source']).name: r['source_sha256'] for r in doc['files'] if Path(r['snapshot']).parent.name == 'params'}
        params_same = (mems(m) == mems(mb) and len(mems(m)) == 6)
        cur = {Path(r['source']).name: r['source_sha256'] for r in m['files']}
        if ADOPTION is not None and ADOPTION.is_file():
            adoption = json.loads(ADOPTION.read_text())
            targets = {Path(f['target']).name: f['target_sha256'] for f in adoption['files']}
            common = [n for n in targets if n in cur]
            bad = [n for n in common if cur[n] != targets[n]]
            tail = 'RTL files matching the adoption record: {}/{}{}'.format(len(common) - len(bad), len(common), (' MISMATCH ' + ';'.join(bad)) if bad else '')
        else:
            tail = 'adoption record not given (RGBRN_DSE_ADOPTION), RTL hashes not compared'
        src = 'PREDECESSOR_TREE; V3 parameter MEMs identical to baseline: {}; {}'.format(params_same, tail)
        diff = ','.join(k for k in FLOW_KEYS if ca.get(k) != cb.get(k))
        return src, ('flow keys differing: ' + diff) if diff else ''
    except Exception as exc:                                  # pragma: no cover
        return 'CHECK_FAILED: ' + str(exc), ''


def one_run(tag, run_dir, label, jobs, out, predecessor=False):
    """Return a dict with synthesis numbers of one OOC run (run_dir = directory that holds reports/)."""
    row = dict(run=label)
    rep = run_dir / 'reports'
    if not (rep / 'utilization_synth_flat.rpt').exists() or not (run_dir / 'build_result.json').exists():
        row['status'] = 'NOT_AVAILABLE'
        return row
    br = json.loads((run_dir / 'build_result.json').read_text())
    util = parse_util(rep / 'utilization_synth_flat.rpt')
    row['status'] = br['status']
    inv_path = run_dir / 'map_bram_inventory_synth.json'
    if inv_path.exists():
        row['map_ramb18_equiv'] = json.loads(inv_path.read_text())['RAM18_equivalents']
        row['map_ramb18_source'] = 'map_bram_inventory_synth.json (RAMB18/RAMB36 primitives per map and lane)'
    else:
        row['map_ramb18_equiv'] = (util['ramb18'] or 0) + 2 * (util['ramb36'] or 0)
        row['map_ramb18_source'] = 'whole-core RAMB18 + 2 x RAMB36 of utilization_synth_flat.rpt (flow has no inventory step)'
    row.update(util)
    t = parse_timing(rep / 'timing_synth.rpt')
    row.update(parse_worst_paths(rep / 'timing_synth.rpt'))
    info_p = run_dir.parent / 'run_info.json'
    threads = br.get('synthesis_threads')
    if threads is None and info_p.exists():
        threads = json.loads(info_p.read_text()).get('synthesis_threads')
    row.update(dict(setup_wns_ns=t.get('wns'), setup_tns_ns=t.get('tns'), hold_whs_ns=t.get('whs'),
                    hold_ths_ns=t.get('ths'), hold_fail_endpoints=t.get('ths_fail'),
                    build_json_setup=br['setup_slack_ns'], build_json_hold=br['hold_slack_ns'],
                    ramb18_prim=br['RAMB18E2'], ramb36_prim=br['RAMB36E2'], dsp_prim=br['DSP48E2'],
                    synthesis_threads=threads, synth_dir=rel(run_dir)))
    row['sources_vs_baseline'], row['config_keys_differing_from_baseline'] = flow_identity(run_dir, predecessor)
    log = run_dir.parent / 'vivado.log' if run_dir.name == 'build' else None
    if log is not None:
        row.update(parse_vivado_log(log))
    j = jobs.get(label)
    if j:
        row.update(job_start=j['start'], job_end=j['end'], job_wall_s=j['wall_s'], job_exit=j['exit'])
    # copy the small evidence files (no checkpoints, no Vivado reports or logs)
    dst = out / 'reports' / label
    dst.mkdir(parents=True, exist_ok=True)
    for name in ('build_config.json', 'build_result.json', 'map_bram_inventory_synth.json', 'timing.xdc', 'cf_profile_top.sv'):
        if (run_dir / name).exists():
            shutil.copyfile(run_dir / name, dst / name)
    if info_p.exists():
        shutil.copyfile(info_p, dst / 'run_info.json')
    return row


def fmt(v, nd=None):
    if v is None or v == '':
        return 'n/a'
    if isinstance(v, float) and nd is not None:
        return f'{v:.{nd}f}'
    if isinstance(v, int):
        return f'{v:,}'
    return str(v)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--out', type=Path, default=Path(os.environ.get('RGBRN_DSE_OUT') or REPO / 'work' / 'dse' / 'results'),
                    help='output directory (default work/dse/results; the tracked results/ folder of this experiment is refused)')
    ap.add_argument('--include-legacy', action='store_true',
                    help='also collect the historical predecessor result from the earlier sweep')
    args = ap.parse_args()
    out = args.out.resolve()
    if out == (HERE / 'results').resolve():
        print('refused: %s holds the recorded results of the paper; choose another --out' % rel(out), file=sys.stderr)
        return 2
    if (out / 'results.csv').exists():
        print('refused: %s already holds results.csv (existing results are never overwritten)' % rel(out), file=sys.stderr)
        return 2
    out.mkdir(parents=True, exist_ok=True)
    jobs = jobs_rows()
    out_rows, check_rows = [], []
    for tag in TAGS:
        run = BASE if tag == 'pe64x64_b64' else SYN / tag / 'build'
        row = dict(tag=tag, engine_pe=tag.split('_')[0][2:].replace('x', '+'), banks_profile=tag.split('_')[1])
        row.update(latency_dir(SIM / ('iso_' + tag)))
        copy_latency(SIM / ('iso_' + tag), tag, out)
        row['latency_us_200MHz'] = round(row['latency_cycles'] / LAT_MHZ, 3)
        row.update(one_run(tag, run, tag, jobs, out))
        if tag in LATENCY_ONLY and row.get('status') == 'NOT_AVAILABLE':
            row['status'] = 'LATENCY_ONLY'          # synthesis not run for the paper; latency from the finished RTL simulation
        out_rows.append(row)
    if args.include_legacy:
        # predecessor organisation (OOC flow of the predecessor tree's own build.tcl, same constraint block and report set)
        prow = dict(tag=PRED_TAG, engine_pe='7x32 (predecessor, single lane)', banks_profile='b64')
        prow.update(latency_dir(PRED_SIM))
        copy_latency(PRED_SIM, PRED_TAG, out)
        prow['latency_us_200MHz'] = round(prow['latency_cycles'] / LAT_MHZ, 3)
        prow.update(one_run(PRED_TAG, SYN / PRED_TAG / 'build', PRED_TAG, jobs, out, predecessor=True))
        out_rows.append(prow)
    for label, tag in EXTRA_RUNS.items():
        r = dict(tag=label, engine_pe='64+64', banks_profile='b64')
        r.update(one_run(tag, SYN / label / 'build', label, jobs, out))
        check_rows.append(r)
    cols = ['tag', 'engine_pe', 'banks_profile', 'status', 'map_ramb18_equiv', 'map_ramb18_source', 'latency_cycles',
            'latency_median_cycles', 'latency_us_200MHz', 'clb_lut', 'lut_logic', 'lut_mem', 'lut_dram', 'lut_srl',
            'clb_ff', 'dsp48e2', 'ramb18', 'ramb36', 'bram_tiles', 'ramb18_prim', 'ramb36_prim',
            'setup_wns_ns', 'setup_tns_ns', 'hold_whs_ns', 'hold_ths_ns', 'hold_fail_endpoints',
            'worst_setup_path', 'worst_hold_path',
            'build_json_setup', 'build_json_hold', 'synthesis_threads', 'synth_design_elapsed_s',
            'vivado_main_peak_mb', 'vivado_version', 'job_start', 'job_end', 'job_wall_s', 'job_exit',
            'sources_vs_baseline', 'config_keys_differing_from_baseline',
            'sim_status', 'n_frames', 'sim_dir', 'synth_dir']
    with (out / 'results.csv').open('w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction='ignore')
        w.writeheader()
        w.writerows(out_rows)
    if any(r.get('status') != 'NOT_AVAILABLE' for r in check_rows):
        with (out / 'results_determinism_check.csv').open('w', newline='', encoding='utf-8') as f:
            w = csv.DictWriter(f, fieldnames=cols, extrasaction='ignore')
            w.writeheader()
            w.writerows(check_rows)
    # paste-ready markdown table
    hdr = ('| Config (engine PE / banks) | map RAMB18 | latency (cycles) | latency @200 MHz (us) | CLB LUT | CLB FF | DSP48E2 | '
           'RAMB18 | RAMB36 | setup WNS (ns) | hold WHS (ns) |')
    sep = '|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|'
    lines = [hdr, sep]
    for r in out_rows:
        lines.append('| {} / {} | {} | {} | {} | {} | {} | {} | {} | {} | {} | {} |'.format(
            r['engine_pe'], r['banks_profile'], fmt(r.get('map_ramb18_equiv')), fmt(r['latency_cycles']),
            fmt(r['latency_us_200MHz'], 2), fmt(r.get('clb_lut')), fmt(r.get('clb_ff')), fmt(r.get('dsp48e2')),
            fmt(r.get('ramb18')), fmt(r.get('ramb36')), fmt(r.get('setup_wns_ns'), 3), fmt(r.get('hold_whs_ns'), 3)))
    lines += ['',
              'Latency = isolated-frame core latency (output_valid - frontend_launch, frame 0) from the RTL simulation, '
              'microseconds at the 200 MHz (5.000 ns) core clock. Resources and slacks = Vivado 2025.2 out-of-context '
              'synthesis (xczu9eg-ffvb1156-2-e, 5.000 ns), before opt/place/route. n/a = not synthesised.']
    (out / 'table.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    for r in out_rows + check_rows:
        print({k: r.get(k) for k in ('tag', 'status', 'synthesis_threads', 'map_ramb18_equiv', 'latency_cycles', 'clb_lut',
                                      'clb_ff', 'dsp48e2', 'ramb18', 'ramb36', 'setup_wns_ns', 'hold_whs_ns',
                                      'synth_design_elapsed_s', 'vivado_main_peak_mb', 'job_wall_s')})
    print('wrote', rel(out))
    return 0


if __name__ == '__main__':
    sys.exit(main())
