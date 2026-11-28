#!/usr/bin/env python3
"""cmp_board.py -- compare the bridge records of tb_board (board_records.txt) with the dot11_tb dumps of the same stimulus.

record: [63:60] type, [55:32] sample index (= iq_count of dot11_tb), [31:0] payload
  1 BYTE {byte_count, 8'h00, byte_out}   2 FCS {rate, len, 7'b0, fcs_ok}   3 HDR {rate, len, flags}
  4 PHYLEN {phy_len_valid, 6'b0, n_ofdm_sym[14:0], n_bit_in_last_sym[9:0]}   5 CSI   6 EQ
  7 SYNC {phase_offset_taken[15:0], 14'b0, long_rise, short_rise}   15 END {samples}
usage: cmp_board.py <board_records.txt> <dot11_tb result dir>
"""
import sys
from collections import Counter

TYPES = {1: 'BYTE', 2: 'FCS', 3: 'HDR', 4: 'PHYLEN', 5: 'CSI', 6: 'EQ', 7: 'SYNC', 15: 'END'}


def load_records(path):
    recs = []
    for ln in open(path):
        ln = ln.strip()
        if not ln:
            continue
        v = int(ln, 16)
        recs.append(((v >> 60) & 0xF, (v >> 32) & 0xFFFFFF, v & 0xFFFFFFFF))
    return recs


def load_cols(path):
    rows = []
    try:
        for ln in open(path):
            p = ln.split()
            if p:
                rows.append(p)
    except FileNotFoundError:
        return None
    return rows


def main(rec_path, ref_dir):
    recs = load_records(rec_path)
    cnt = Counter(TYPES.get(t, str(t)) for t, _, _ in recs)
    print('records %d: %s' % (len(recs), ', '.join('%s %d' % (k, cnt[k]) for k in sorted(cnt))))
    ok = True

    # BYTE
    b_board = [(ts, p & 0xFF) for t, ts, p in recs if t == 1]
    b_ref = [(int(r[0]), int(r[1], 16)) for r in load_cols(ref_dir + '/byte_out.txt')]
    same = b_board == b_ref
    print('BYTE   board %d  ref %d  identical (index, value): %s' % (len(b_board), len(b_ref), same))
    if not same:
        ok = False
        vb = [v for _, v in b_board]
        vr = [v for _, v in b_ref]
        print('       values identical: %s' % (vb == vr))
        offs = Counter(a[0] - b[0] for a, b in zip(b_board, b_ref))
        print('       index offsets board-ref: %s' % dict(offs))
        for i, (a, b) in enumerate(zip(b_board, b_ref)):
            if a != b:
                print('       first difference at #%d: board %s ref %s' % (i, a, b))
                break

    # FCS
    f_board = [(ts, p & 1) for t, ts, p in recs if t == 2]
    f_ref = [(int(r[0]), int(r[1])) for r in load_cols(ref_dir + '/fcs_out.txt')]
    same = f_board == f_ref
    print('FCS    board %d (ok %d)  ref %d (ok %d)  identical: %s' % (
        len(f_board), sum(v for _, v in f_board), len(f_ref), sum(v for _, v in f_ref), same))
    if not same:
        ok = False
        print('       board %s' % f_board[:25])
        print('       ref   %s' % f_ref[:25])

    # PHYLEN (dot11_tb dumps fcs_out_strobe && phy_len_valid)
    p_board = [(ts, (p >> 10) & 0x7FFF, p & 0x3FF) for t, ts, p in recs if t == 4 and (p >> 31) & 1]
    p_ref = [(int(r[0]), int(r[1]), int(r[2])) for r in load_cols(ref_dir + '/phy_len.txt')]
    same = p_board == p_ref
    print('PHYLEN board %d  ref %d  identical: %s' % (len(p_board), len(p_ref), same))
    if not same:
        ok = False
        print('       board %s' % p_board[:5])
        print('       ref   %s' % p_ref[:5])

    # SYNC
    s_short = [ts for t, ts, p in recs if t == 7 and p & 1]
    s_long = [ts for t, ts, p in recs if t == 7 and p & 2]
    r_short = load_cols(ref_dir + '/short_preamble_detected.txt')
    r_long = load_cols(ref_dir + '/sync_long_frame_detected.txt')
    if r_short is not None:
        r_short = [int(r[0]) for r in r_short]
        print('SYNC   short rises board %d  ref (state SYNC_SHORT) %d  ref subset of board: %s' % (
            len(s_short), len(r_short), set(r_short) <= set(s_short)))
    if r_long is not None:
        r_long = [int(r[0]) for r in r_long]
        print('SYNC   long  rises board %d  ref %d  identical: %s' % (len(s_long), len(r_long), s_long == r_long))
        if s_long != r_long:
            print('       board %s' % s_long[:25])
            print('       ref   %s' % r_long[:25])

    # HDR / CSI per packet / END
    hdr = [(ts, p >> 24, (p >> 8) & 0xFFFF, p & 0x1F) for t, ts, p in recs if t == 3]
    print('HDR    %d records, first %s' % (len(hdr), hdr[:3]))
    csi = [ts for t, ts, p in recs if t == 5]
    print('CSI    %d records' % len(csi))
    end = [(ts, p) for t, ts, p in recs if t == 15]
    print('END    %s  (last record is END: %s)' % (end, bool(recs) and recs[-1][0] == 15))
    if not end or recs[-1][0] != 15:
        ok = False
    print('CMP-BOARD-%s' % ('IDENTICAL' if ok else 'DIFFERENT'))
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1], sys.argv[2]))
