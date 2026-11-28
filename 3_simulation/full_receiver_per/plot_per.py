#!/usr/bin/env python3
r"""Plot RTL full-receiver PER points, optionally with C++ behavioural curves.

  python -B 3_simulation/full_receiver_per/plot_per.py --campaign work/full_receiver_per/smoke --out work/full_receiver_per/smoke/per.png

The red diamonds are RTL measurements with two-sided Wilson 95% intervals.
When --cpp-csv is given, each C++ method in those files is drawn as a curve
(e.g. binary_cpp = TGn-B V3 behavioural, ls = paired L-LTF LS).  One figure per
MCS is written when both MCS3 and MCS7 are present.
"""
from __future__ import annotations

import argparse
import csv
from collections import defaultdict
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

METHOD_LABELS = {
    'binary_cpp': 'C++ behavioural (V3)',
    'ls': 'C++ behavioural (LS)',
    'original_openwifi': 'C++ behavioural (openwifi CE)',
}


def _read_csv(path):
    with Path(path).open(encoding='utf-8-sig', newline='') as stream:
        return list(csv.DictReader(stream))


def _machine_name(value):
    return 'MCS' + str(int(float(value)))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--campaign', type=Path, required=True,
                        help='campaign output directory (rtl_per_by_snr.csv)')
    parser.add_argument('--cpp-csv', type=Path, action='append', default=[],
                        help='optional C++ per-packet CSV files')
    parser.add_argument('--out', type=Path, required=True, help='output PNG path')
    args = parser.parse_args(argv)
    rtl_rows = _read_csv(args.campaign / 'rtl_per_by_snr.csv')
    curves = defaultdict(list)
    for path in args.cpp_csv:
        for row in _read_csv(path):
            method = row.get('method', '')
            if method not in METHOD_LABELS:
                continue
            key = (int(float(row['mcs'])), method, float(row['snr_db']))
            curves[key].append(row)
    mcs_values = sorted({int(float(row['mcs'])) for row in rtl_rows} |
                        {key[0] for key in curves})
    figure, axes = plt.subplots(1, len(mcs_values), figsize=(5.4 * len(mcs_values), 4.2),
                                sharey=True, squeeze=False)
    for axis, mcs in zip(axes[0], mcs_values):
        for method, label in METHOD_LABELS.items():
            points = []
            for (curve_mcs, curve_method, snr), rows in sorted(curves.items()):
                if curve_mcs != mcs or curve_method != method:
                    continue
                trials = len(rows)
                errors = sum(int(row['packet_error']) for row in rows)
                points.append((snr, 100.0 * errors / trials))
            if points:
                axis.plot([p[0] for p in points], [p[1] for p in points],
                          marker='o', markersize=4, linewidth=1.3, label=label)
        mine = sorted((float(row['snr_db']), 100.0 * float(row['per']),
                       100.0 * float(row['per_wilson95_low']),
                       100.0 * float(row['per_wilson95_high']))
                      for row in rtl_rows if int(row['mcs']) == mcs)
        if mine:
            x = [item[0] for item in mine]
            y = [item[1] for item in mine]
            low = [max(0.0, item[1] - item[2]) for item in mine]
            high = [max(0.0, item[3] - item[1]) for item in mine]
            s_count = sum(int(row['transmitted_packets']) for row in rtl_rows
                          if int(row['mcs']) == mcs)
            axis.errorbar(x, y, yerr=[low, high], fmt='D', color='#d62728',
                          markersize=6, capsize=3, label='channel-first RTL (N=' +
                          str(s_count) + ' packets)')
        axis.set_title(_machine_name(mcs))
        axis.set_xlabel('SNR (dB)')
        axis.grid(True, alpha=0.3)
        axis.set_ylim(-3, 103)
    axes[0][0].set_ylabel('PER (%)')
    handles, labels = [], []
    for axis in axes[0]:
        for handle, label in zip(*axis.get_legend_handles_labels()):
            if label not in labels:
                handles.append(handle)
                labels.append(label)
    if labels:
        figure.legend(handles, labels, loc='lower center', ncol=min(4, len(labels)),
                      fontsize=8, frameon=False)
    figure.tight_layout(rect=(0, 0.07, 1, 1))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(args.out, dpi=170)
    print('wrote ' + str(args.out))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
