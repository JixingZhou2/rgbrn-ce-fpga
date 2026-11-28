#!/usr/bin/env python3
r"""Compare RTL full-receiver PER with a C++ behavioural PER campaign.

Both sides must refer to the same retained transmissions (same stimulus and
packet manifest), which lets the packets be paired one by one.  The C++ side is
given as one or more per-packet CSV files in the paper campaign format (the
'binary_cpp' rows are the TGn-B V3 behavioural model); a compact CSV with only
the columns used below is also accepted.

Outputs (inside the first --rtl-out directory):
  rtl_vs_cpp_by_snr.csv   per MCS/SNR counts, PER, Wilson intervals, agreement
  rtl_vs_cpp_paired.json  the same table plus per-group discordant counts
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from collections import defaultdict
from pathlib import Path

FIELDS = ['mcs', 'snr_db', 'method', 'packet_id', 'waveform_id', 'packet_error',
          'detected', 'payload_bit_errors', 'payload_observed_bits']


def _read_csv(path):
    with Path(path).open(encoding='utf-8-sig', newline='') as stream:
        return list(csv.DictReader(stream))


def _wilson(errors, attempts, confidence=0.95):
    from statistics import NormalDist
    z = NormalDist().inv_cdf((1 + confidence) / 2)
    p = errors / attempts
    denom = 1 + z * z / attempts
    centre = (p + z * z / (2 * attempts)) / denom
    half = z / denom * math.sqrt(p * (1 - p) / attempts + z * z / (4 * attempts * attempts))
    return max(0.0, centre - half), min(1.0, centre + half)


def _mcnemar_exact(b, c):
    n = b + c
    if n == 0:
        return 1.0
    tail = sum(math.comb(n, k) for k in range(0, min(b, c) + 1)) / (2 ** n)
    return min(1.0, 2.0 * tail)


def _load_cpp(paths, method):
    rows = {}
    for path in paths:
        for row in _read_csv(path):
            if row.get('method') != method:
                continue
            key = (int(float(row['mcs'])), float(row['snr_db']), row['packet_id'])
            if key in rows:
                raise SystemExit('duplicate C++ packet key ' + str(key) + ' in ' + str(path))
            rows[key] = {'packet_error': int(row['packet_error']),
                         'payload_bit_errors': int(row.get('payload_bit_errors') or 0),
                         'payload_observed_bits': int(row.get('payload_observed_bits') or 0)}
    if not rows:
        raise SystemExit('no C++ rows with method ' + repr(method) + ' were loaded')
    return rows


def compare(rtl_outs, cpp_paths, method):
    rtl_outs = [Path(path) for path in rtl_outs]
    for directory in rtl_outs:
        if not (directory / 'rtl_packet_outcomes.csv').is_file():
            raise SystemExit('missing RTL outcome table: ' + str(directory))
    cpp = _load_cpp(cpp_paths, method)
    groups = defaultdict(dict)
    for directory in rtl_outs:
        for row in _read_csv(directory / 'rtl_packet_outcomes.csv'):
            key = (int(float(row['mcs'])), float(row['snr_db']), row['packet_id'])
            if key[2] in groups[key[0], key[1]]:
                raise SystemExit('duplicate RTL packet key ' + str(key))
            groups[key[0], key[1]][key[2]] = {
                'rtl_error': int(row['packet_error']),
                'rtl_bit_errors': int(row.get('payload_bit_errors') or 0),
                'rtl_observed_bits': int(row.get('payload_observed_bits') or 0),
            }
    table, report = [], []
    for (mcs, snr) in sorted(groups):
        rtl = groups[mcs, snr]
        pairs = [(packet, rtl[packet], cpp[mcs, snr, packet])
                 for packet in sorted(rtl) if (mcs, snr, packet) in cpp]
        if not pairs:
            continue
        n = len(pairs)
        rtl_errors = sum(p[1]['rtl_error'] for p in pairs)
        cpp_errors = sum(p[2]['packet_error'] for p in pairs)
        both_error = sum(1 for p in pairs if p[1]['rtl_error'] and p[2]['packet_error'])
        rtl_only = sum(1 for p in pairs if p[1]['rtl_error'] and not p[2]['packet_error'])
        cpp_only = sum(1 for p in pairs if not p[1]['rtl_error'] and p[2]['packet_error'])
        both_ok = n - both_error - rtl_only - cpp_only
        rtl_bits = sum(p[1]['rtl_bit_errors'] for p in pairs)
        rtl_observed = sum(p[1]['rtl_observed_bits'] for p in pairs)
        cpp_bits = sum(p[2]['payload_bit_errors'] for p in pairs)
        cpp_observed = sum(p[2]['payload_observed_bits'] for p in pairs)
        rtl_low, rtl_high = _wilson(rtl_errors, n)
        cpp_low, cpp_high = _wilson(cpp_errors, n)
        row = {
            'mcs': mcs, 'snr_db': snr, 'paired_packets': n,
            'rtl_packet_errors': rtl_errors, 'rtl_per': rtl_errors / n,
            'cpp_packet_errors': cpp_errors, 'cpp_per': cpp_errors / n,
            'per_difference_rtl_minus_cpp': (rtl_errors - cpp_errors) / n,
            'rtl_per_wilson95_low': rtl_low, 'rtl_per_wilson95_high': rtl_high,
            'cpp_per_wilson95_low': cpp_low, 'cpp_per_wilson95_high': cpp_high,
            'both_success': both_ok, 'both_error': both_error,
            'rtl_only_error': rtl_only, 'cpp_only_error': cpp_only,
            'packet_agreement': (both_ok + both_error) / n,
            'mcnemar_exact_two_sided_p': _mcnemar_exact(rtl_only, cpp_only),
            'rtl_payload_bit_errors': rtl_bits, 'rtl_payload_observed_bits': rtl_observed,
            'rtl_payload_ber': rtl_bits / rtl_observed if rtl_observed else None,
            'cpp_payload_bit_errors': cpp_bits, 'cpp_payload_observed_bits': cpp_observed,
            'cpp_payload_ber': cpp_bits / cpp_observed if cpp_observed else None,
        }
        table.append(row)
        report.append({'mcs': mcs, 'snr_db': snr, 'n': n,
                       'rtl_per': row['rtl_per'], 'cpp_per': row['cpp_per'],
                       'per_difference': row['per_difference_rtl_minus_cpp'],
                       'discordant': {'rtl_only_error': rtl_only,
                                      'cpp_only_error': cpp_only},
                       'mcnemar_p': row['mcnemar_exact_two_sided_p'],
                       'packet_agreement': row['packet_agreement']})
    if not table:
        raise SystemExit('no paired packets: the RTL and C++ packet keys do not overlap')
    target = rtl_outs[0]
    with (target / 'rtl_vs_cpp_by_snr.csv').open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(table[0]))
        writer.writeheader()
        writer.writerows(table)
    (target / 'rtl_vs_cpp_paired.json').write_text(json.dumps({
        'rtl_sources': [str(path.resolve()) for path in rtl_outs],
        'cpp_sources': [str(Path(path).resolve()) for path in cpp_paths],
        'cpp_method': method, 'groups': report, 'table': table}, indent=2) + '\n',
        encoding='utf-8')
    print('MCS  SNR     N   RTL PER   C++ PER    delta  agreement  rtlOnly  cppOnly   p')
    for row in table:
        print(f'{row["mcs"]:>3} {row["snr_db"]:>5g} {row["paired_packets"]:>4} '
              f'{100 * row["rtl_per"]:>8.1f}% {100 * row["cpp_per"]:>8.1f}% '
              f'{100 * row["per_difference_rtl_minus_cpp"]:>+7.1f}% '
              f'{100 * row["packet_agreement"]:>9.1f}% {row["rtl_only_error"]:>8} '
              f'{row["cpp_only_error"]:>8} {row["mcnemar_exact_two_sided_p"]:>6.3f}')
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--rtl-out', type=Path, action='append', required=True,
                        help='campaign output directory (repeatable; merged packet-wise)')
    parser.add_argument('--cpp-csv', type=Path, action='append', required=True,
                        help='C++ per-packet CSV (repeatable)')
    parser.add_argument('--method', default='binary_cpp',
                        help='C++ method column value to compare (default: binary_cpp)')
    args = parser.parse_args(argv)
    return compare(args.rtl_out, args.cpp_csv, args.method)


if __name__ == '__main__':
    raise SystemExit(main())
