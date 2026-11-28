"""Table IV and Sec. V-F design-space numbers recomputed from the recorded RTL traces and synthesis data.

Offline, standard library only, well under a second: no Vivado, no simulation, no other part of the repository is
needed except the one-thread synthesis record of ../tgn_af (used for the thread-count check).

    python -B 6_experiments/dse/claim_numbers.py                  # the recorded results of the paper (results/)
    python -B 6_experiments/dse/claim_numbers.py --results work/dse/results   # a fresh collect.py output

It prints the six Table IV rows, the current engine's resource and latency comparisons and the consistency checks of the
evidence files, and exits 1 when a check fails.  A fresh synthesis run can differ in the last LUT / FF digits (tool
version, directives); the checks then show which printed number moved.
"""
import argparse, csv, json, sys
from decimal import Decimal, ROUND_HALF_UP
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
V3_CHECKPOINT = 'b329c62f521a059c60065477a66b6192636bebc4d69c220471132438f74876ca'
READY_BOUND = 1708          # receive cycles: the adapter raises a protocol error when the estimate is not ready (ce_core_cf_adapter.sv)
READY_OVERHEAD = 141        # receive cycles: input collection, output streaming and clock-crossing handshakes (fitted constant, see README)
BANKS = {'b64': '64/4', 'b32': '32/2', 'b16': '16/1', 'b8': '8/1'}

# values printed in Table IV of the manuscript (paper/tables/tab_dse.tex): cycles, us, ready mark, LUT, FF, DSP, RAMB18
TABLE_IV = [
    ('64+64', 'b64', 256, '1,417', '7.09', True,  '185,093', '176,072', '1,622', '1,080'),
    ('64+64', 'b32', 256, '2,105', '10.53', True, '191,203', '189,413', '1,622', '540'),
    ('64+64', 'b16', 256, '3,547', '17.74', False, '193,017', '194,645', '1,622', '270'),
    ('32+32', 'b64', 128, '1,865', '9.33', True,  '144,106', '159,624', '1,366', '1,080'),
    ('32+32', 'b32', 128, '2,119', '10.60', True, '--', '--', '--', '540'),
    ('32+32', 'b16', 128, '3,561', '17.81', False, '--', '--', '--', '270'),
]
# Round printed values independently of the table generator.
def q1(x):
    """One-decimal text of a Fraction, rounded half away from zero."""
    return str((Decimal(x.numerator) / Decimal(x.denominator)).quantize(Decimal('0.1'), rounding=ROUND_HALF_UP))


def signed1(x):
    """Signed one-decimal text of a Fraction (half away from zero)."""
    t = q1(x)
    return t if t.startswith('-') else '+' + t


def thousands(n):
    return '{:,}'.format(int(round(float(n))))


def us(cycles):
    return str((Decimal(int(cycles)) / Decimal(200)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))


def load_json(p):
    return json.loads(Path(p).read_text(encoding='utf-8'))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--results', type=Path, default=HERE / 'results', help='directory with results.csv, reports/ and rtl_latency/')
    ap.add_argument('--quiet', action='store_true', help='print failures and the verdict only')
    args = ap.parse_args()
    res = args.results
    with (res / 'results.csv').open(encoding='utf-8', newline='') as handle:
        by = {r['tag']: r for r in csv.DictReader(handle)}
    sweep = [f'pe{count}x{count}_b{banks}' for count in (64, 32) for banks in (64, 32, 16, 8)]
    synthesized = ('pe64x64_b64', 'pe64x64_b32', 'pe64x64_b16', 'pe32x32_b64')
    fails, checks = [], 0

    def check(name, ok, detail=''):
        nonlocal checks
        checks += 1
        if not ok:
            fails.append(name)
        if not ok or not args.quiet:
            print('  %-4s %s%s' % ('ok' if ok else 'FAIL', name, (' | ' + detail) if detail else ''))

    def cell(tag, key):
        return Fraction(by[tag][key]) if by[tag].get(key, '') != '' else None

    # ---- 1. Table IV as printed ------------------------------------------------------------------------------------
    print('Table IV (Sec. V-F), rebuilt from %s/results.csv' % res.name)
    ram_by_profile = {
        by[t]['banks_profile']: by[t]['ramb18']
        for t in synthesized if t.startswith('pe64x64') and by[t]['status'] == 'COMPLETED'
    }
    printed = []
    for pe, prof, dp, cyc, usec, ready, lut, ff, dsp, ram in TABLE_IV:
        tag = 'pe%s_%s' % (pe.replace('+', 'x'), prof)
        r = by[tag]
        n = int(float(r['latency_cycles']))
        got_ready = n / 2.0 + READY_OVERHEAD <= READY_BOUND
        if r['status'] == 'COMPLETED':
            g = (thousands(r['clb_lut']), thousands(r['clb_ff']), thousands(r['dsp48e2']), thousands(r['ramb18']))
        else:                                   # latency-only row: RAMB18 follows the bank profile of the synthesised 64+64 row
            g = ('--', '--', '--', thousands(ram_by_profile[prof]))
        got = (2 * sum(int(count) for count in r['engine_pe'].split('+')), thousands(n), us(n), got_ready) + g
        want = (dp, cyc, usec, ready, lut, ff, dsp, ram)
        printed.append((pe, BANKS[prof], got[0], got[1:]))
        check('Table IV row %s %s' % (pe, BANKS[prof]), got == want, 'printed %s' % (got,) if got == want else 'got %s, manuscript %s' % (got, want))
    print()
    print('| PE/engine | Banks | Datapaths | Cycles | us | LUT | FF | DSP | RAMB18 |')
    print('|---|---|---:|---:|---:|---:|---:|---:|---:|')
    for pe, b, dp, g in printed:
        print('| %s | %s | %d | %s | %s%s | %s | %s | %s | %s |' % (pe, b, dp, g[0], g[1], ' (ready)' if g[2] else '', g[3], g[4], g[5], g[6]))
    print('Banks 8/1 (latency only): %s us (64+64), %s us (32+32)' % (us(by['pe64x64_b8']['latency_cycles']), us(by['pe32x32_b8']['latency_cycles'])))
    check('banks 8/1 microseconds 32.02 / 32.09 (Table IV caption)', (us(by['pe64x64_b8']['latency_cycles']), us(by['pe32x32_b8']['latency_cycles'])) == ('32.02', '32.09'))
    latency = [int(by[tag]['latency_cycles']) for tag in sweep]
    check('latency range 7.09 ... 32.09 us over the eight configurations (Sec. V-F)',
          (us(min(latency)), us(max(latency))) == ('7.09', '32.09'))
    check('four configurations have synthesis results with positive 5-ns setup slack',
          all(by[t]['status'] == 'COMPLETED' and float(by[t]['setup_wns_ns']) > 0
              for t in synthesized))
    check('the four remaining configurations have RTL latency only',
          all(by[t]['status'] == 'LATENCY_ONLY' for t in sweep if t not in synthesized))

    # At 64/4 banks, compare the two PE allocations on the same RTL and synthesis flow.
    print('\nSec. V-F, latency and resources across the two PE counts')
    allocations = {
        'pe64x64_b64': (1417, 185093, 1622, 1080),
        'pe32x32_b64': (1865, 144106, 1366, 1080),
    }
    for tag, expected in allocations.items():
        measured = tuple(cell(tag, field) for field in ('latency_cycles', 'clb_lut', 'dsp48e2', 'ramb18'))
        check(f'{tag}: {expected[0]:,} cycles, {expected[1]:,} LUTs, '
              f'{expected[2]:,} DSP slices and {expected[3]:,} RAMB18', measured == expected)
    check('32/2 halves map memory to 540 RAMB18: 2,105 cycles (64 PE) and 2,119 cycles (32 PE, RTL only)',
          cell('pe64x64_b32', 'ramb18') * 2 == cell('pe64x64_b64', 'ramb18') == 1080
          and (cell('pe64x64_b32', 'latency_cycles'), cell('pe32x32_b32', 'latency_cycles')) == (2105, 2119)
          and by['pe32x32_b32']['banks_profile'] == 'b32' and by['pe32x32_b32']['status'] == 'LATENCY_ONLY')

    def pct(a, b, key):
        return (cell(a, key) / cell(b, key) - 1) * 100

    print('\nSec. IV-B, bank profiles at 64+64 PEs against the deployed 64/4 profile (cycles, map memory)')
    for t, want_pct, want_ram in (('pe64x64_b32', '+48.6', '540'), ('pe64x64_b16', '+150.3', '270')):
        g = signed1(pct(t, 'pe64x64_b64', 'latency_cycles'))
        check('%s: %s cycles at %s RAMB18 (Sec. IV-B prints the cycle counts)' % (t, g, thousands(by[t]['ramb18'])), g == want_pct and thousands(by[t]['ramb18']) == want_ram)
    check('32+32 at 64/4 against 64+64 at 64/4: +31.6 % cycles (1,865 against 1,417)', signed1(pct('pe32x32_b64', 'pe64x64_b64', 'latency_cycles')) == '+31.6')

    # ---- 3. readiness bound (derived) ------------------------------------------------------------------------------
    print('\nreadiness bound %d receive cycles, ready cycle = L/2 + %d (derived from the deployed configuration)' % (READY_BOUND, READY_OVERHEAD))
    margins = {}
    for t in sweep:
        L = int(float(by[t]['latency_cycles']))
        margins[t] = READY_BOUND - (L / 2.0 + READY_OVERHEAD)
        if not args.quiet:
            print('  %-15s L = %5d  ready at %7.1f  margin %8.1f cycles (%s)' % (t, L, L / 2.0 + READY_OVERHEAD, margins[t], 'meets' if margins[t] >= 0 else 'misses'))
    four = ['pe64x64_b64', 'pe64x64_b32', 'pe32x32_b64', 'pe32x32_b32']
    check('four configurations (64/4 and 32/2 banks at both PE counts) meet the bound with over 500 cycles to spare',
          all(margins[t] > 500 for t in four) and all(margins[t] < 0 for t in sweep if t not in four),
          'smallest margin %.1f cycles' % min(margins[t] for t in four))

    # ---- 4. evidence files -----------------------------------------------------------------------------------------
    print('\nevidence files')
    expect_banks = {'b64': [64, 4] * 7 + [64], 'b32': [32, 2] * 7 + [32], 'b16': [16, 1] * 7 + [16], 'b8': [8, 1] * 7 + [8]}
    for t in synthesized:
        r = by[t]
        bc = load_json(res / 'reports' / t / 'build_config.json')
        br = load_json(res / 'reports' / t / 'build_result.json')
        prof = r['banks_profile']
        ok = (bc['banks'] == expect_banks[prof] and bc['period_ns'] == 5 and bc['mode'] == 'out_of_context' and bc['stage'] == 'synth'
              and bc['top'] == 'ce_cf_stream' and bc['synthesis_top'] == 'cf_profile_top' and br['status'] == 'COMPLETED')
        ok = ok and bc['engine_pe'] == [int(x) for x in r['engine_pe'].split('+')]
        check('%s: build_config.json = bank profile %s, 5 ns, out-of-context, top ce_cf_stream' % (t, prof), ok)
        same = (br['DSP48E2'] == int(r['dsp48e2']) and br['RAMB18E2'] == int(r['ramb18']) and br['RAMB36E2'] == int(r['ramb36'])
                and br['FF_primitives'] == int(r['clb_ff']) and br['setup_slack_ns'] == float(r['setup_wns_ns']) and br['hold_slack_ns'] == float(r['hold_whs_ns']))
        check('%s: build_result.json (written by build.tcl) agrees with results.csv (parsed from the utilisation and timing reports)' % t, same)
    for t in sweep:
        d = res / 'rtl_latency' / t
        lat = [int(x['output_valid']) - int(x['frontend_launch']) for x in csv.DictReader((d / 'latency.csv').open(encoding='utf-8'))]
        s = load_json(d / 'summary.json')
        fi = s['python_full_integer']
        ok = (len(lat) == 12 and len(set(lat)) == 1 and lat[0] == int(by[t]['latency_cycles']) and s['status'] == 'PASS' and s['traffic'] == 'isolated'
              and s['cpp_bit_exact'] is True and fi['status'] == 'PASS' and fi['mismatches'] == 0 and fi['map_values'] == 393216
              and fi['h_components'] == 1536 and fi['scalar_values'] == 36)
        ok = ok and s['checkpoint_sha256'] == V3_CHECKPOINT
        check('%s: 12 isolated frames, every frame %d cycles, bit-exact (0 of 393,216 map values, 1,536 H components, 36 scalars differ)' % (t, lat[0]), ok,
              'checkpoint %s' % s['checkpoint_sha256'][:8])
    # thread count: the baseline (4 threads) against the recorded one-thread synthesis of the same RTL and MEMs
    one = HERE.parent / 'tgn_af' / 'eval' / 'hw_synth' / 'synth_v3_tgnb' / 'build_result.json'
    four_t = res / 'reports' / 'pe64x64_b64' / 'build_result.json'
    if one.is_file() and four_t.is_file():
        a, b = load_json(four_t), load_json(one)
        diff = sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))
        check('thread count does not change the synthesised numbers: 4-thread baseline against the 1-thread record of ../tgn_af differ only in %s' % diff,
              diff == ['synthesis_threads'] and (a['synthesis_threads'], b['synthesis_threads']) == (4, 1))
    else:
        print('  skip thread-count check (../tgn_af/eval/hw_synth/synth_v3_tgnb/build_result.json not found)')
    # optional cross-check with the data bundle of the paper results (read only)
    bundle = HERE.parents[1] / '7_paper_results' / 'data' / 'dse_latency.csv'
    if bundle.is_file() and res.resolve() == (HERE / 'results').resolve():
        import hashlib
        want = {r['tag']: r['source_latency_sha256'] for r in csv.DictReader(bundle.open(encoding='utf-8'))}
        bad = [t for t, h in want.items() if hashlib.sha256((res / 'rtl_latency' / t / 'latency.csv').read_bytes()).hexdigest() != h]
        print('  info  7_paper_results/data/dse_latency.csv: SHA-256 of the 8 recorded latency.csv files %s' % ('all equal' if not bad else 'differ for ' + ', '.join(bad)))

    print('\n%d checks, %d failed' % (checks, len(fails)))
    for f in fails:
        print('FAILED:', f)
    return 1 if fails else 0


if __name__ == '__main__':
    sys.exit(main())
