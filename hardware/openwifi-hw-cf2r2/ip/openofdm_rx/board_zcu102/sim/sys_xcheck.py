#!/usr/bin/env python3
"""sys_xcheck.py -- cross-validation of one system-simulation case (tb_system.sv / tb_board.v outputs) against
   (1) the dot11_tb dumps of the same stimulus (RTL reference, byte-exact records: cmp_board.py),
   (2) an independent Python decode check: CRC-32 of every MPDU rebuilt from the BYTE records vs the RTL fcs_ok flag,
   (3) the PyTorch fp64 model (s16mr_pc, the checkpoint the RTL parameters were exported from) run on the exact
       L-LTF inputs the RTL core consumed (sys_ce_y_in.txt) vs the H the core wrote (sys_ce_h.txt) and its scalars,
   and a latency summary of the channel estimator from sys_ce_probe.txt.
usage: sys_xcheck.py <case_dir> <dot11_tb_ref_dir> [--ckpt PT] [--cnn-dir DIR] [--meta vectors_meta.txt] [--json out.json]
"""
import os, sys, json, argparse, zlib, math
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
try:
    import cmp_board
except Exception:
    cmp_board = None

ap = argparse.ArgumentParser()
ap.add_argument('case_dir')
ap.add_argument('ref_dir')
# Portable release: the workstation defaults of the original script were removed.
#   --ckpt/--cnn-dir  checkpoint and trainer modules (train_bnn1d_tcn, train_bnn1d_tcn_s16mr) of the
#                     pre-release PyTorch model; they are not part of this repository, so part 3
#                     (PyTorch fp64 comparison) is skipped unless both are given.  The maintained
#                     checkpoint-vs-RTL comparison is 3_simulation/rtl_cosim/run_rtl_sim.py.
#   --meta            LTS sign / tone mask file (default: 3_simulation/rtl_cosim/data/lts_vectors_meta.txt)
_REPO = os.path.abspath(os.path.join(HERE, *(['..'] * 6)))
ap.add_argument('--ckpt', default='')
ap.add_argument('--cnn-dir', default='')
ap.add_argument('--meta', default=os.path.join(_REPO, '3_simulation', 'rtl_cosim', 'data', 'lts_vectors_meta.txt'))
ap.add_argument('--json', default='')
args = ap.parse_args()
D = args.case_dir
summary = {}


def find(*names):
    for n in names:
        p = os.path.join(D, n)
        if os.path.exists(p):
            return p
    return None


def rec_file():
    return find('sys_records.txt', 'board_records.txt')


# ---------------------------------------------------------------- 1. records vs dot11_tb dumps
print('==== 1. records vs dot11_tb dumps (%s)' % args.ref_dir)
rp = rec_file()
ok1 = None
if rp and cmp_board is not None and os.path.isdir(args.ref_dir):
    ok1 = (cmp_board.main(rp, args.ref_dir) == 0)
else:
    print('skipped (records %s, cmp_board %s, ref %s)' % (rp, cmp_board is not None, os.path.isdir(args.ref_dir)))
summary['records_identical_to_dot11_tb'] = ok1

# ---------------------------------------------------------------- 2. independent CRC-32 of the MPDUs
print('==== 2. CRC-32 of the decoded MPDUs (Python) vs RTL fcs_ok')
recs = []
for ln in open(rp):
    ln = ln.strip()
    if ln:
        v = int(ln, 16)
        recs.append(((v >> 60) & 0xF, (v >> 32) & 0xFFFFFF, v & 0xFFFFFFFF))
bytes_rec = [(ts, p & 0xFF, (p >> 16) & 0xFFFF) for t, ts, p in recs if t == 1]        # (ts, byte, byte_count)
fcs_rec = [(ts, (p >> 24) & 0xFF, (p >> 8) & 0xFFFF, p & 1) for t, ts, p in recs if t == 2]  # (ts, rate, len, ok)
hdr_rec = [(ts, (p >> 24) & 0xFF, (p >> 8) & 0xFFFF, p & 0x1F) for t, ts, p in recs if t == 3]
pk = []
prev = -1
n_match = 0
for k, (ts, rate, plen, okf) in enumerate(fcs_rec):
    blist = [(t, b, c) for (t, b, c) in bytes_rec if prev < t <= ts]
    prev = ts
    mpdu = bytes(b for (t, b, c) in blist[-plen:]) if plen and len(blist) >= plen else b''
    crc_ok = None
    if len(mpdu) == plen and plen > 4:
        crc_ok = (zlib.crc32(mpdu[:-4]) & 0xFFFFFFFF) == int.from_bytes(mpdu[-4:], 'little')
    match = (crc_ok == bool(okf))
    n_match += int(match)
    pk.append({'pkt': k, 'fcs_ts': ts, 'rate': rate, 'len': plen, 'bytes': len(blist), 'crc_ok': crc_ok,
               'rtl_fcs_ok': bool(okf), 'match': match, 'payload': mpdu[:-4].hex() if crc_ok else ''})
    print('pkt %2d ts %6d rate 0x%02x len %3d bytes %3d python_crc %-5s rtl_fcs_ok %-5s %s' % (
        k, ts, rate, plen, len(blist), crc_ok, bool(okf), 'MATCH' if match else 'MISMATCH'))
n_ok = sum(1 for p in pk if p['crc_ok'])
print('packets %d, CRC-32 valid %d, RTL fcs_ok %d, flag matches CRC on %d/%d' % (
    len(pk), n_ok, sum(int(p['rtl_fcs_ok']) for p in pk), n_match, len(pk)))
summary['packets'] = len(pk)
summary['crc_valid'] = n_ok
summary['fcs_flag_matches_crc'] = (n_match == len(pk))
summary['payloads'] = [p['payload'] for p in pk if p['crc_ok']]

# ---------------------------------------------------------------- 3. channel estimator: RTL vs PyTorch fp64
print('==== 3. channel estimator: RTL H (sys_ce_h) vs PyTorch fp64 model on the same L-LTF input (sys_ce_y_in)')
pf = find('sys_ce_probe.txt', 'ce_probe.txt')
yf = find('sys_ce_y_in.txt', 'ce_y_in.txt')
hf = find('sys_ce_h.txt', 'ce_shadow_h.txt')
runs = {}
if yf and hf:
    for ln in open(yf):
        if ln.startswith('#') or not ln.strip():
            continue
        s, b, y1i, y1q, y2i, y2q = [int(v) for v in ln.split()]
        r = runs.setdefault(s, {'y1': np.zeros(64, complex), 'y2': np.zeros(64, complex), 'h': np.zeros(64, complex)})
        r['y1'][b] = y1i + 1j * y1q
        r['y2'][b] = y2i + 1j * y2q
    for ln in open(hf):
        if ln.startswith('#') or not ln.strip():
            continue
        s, b, hi, hq = [int(v) for v in ln.split()]
        if s in runs:
            runs[s]['h'][b] = hi + 1j * hq
probe = {}
lat = []
if pf:
    for ln in open(pf):
        p = ln.split()
        if len(p) >= 9 and p[0] == 'DONE':
            probe[int(p[1])] = {'cycle': int(p[2]), 'lat': int(p[4]), 'snr_hat_q4': int(p[5]), 'g_q15': int(p[6]),
                                'noise_est': int(p[7]), 'call_cnt': int(p[8])}
            lat.append(int(p[4]))
        elif len(p) >= 4 and p[0] == 'DONE' and len(p) < 9:      # dot11_tb ce_probe format
            probe[int(p[1])] = {'snr_hat_q4': int(p[3]), 'g_q15': int(p[4]), 'noise_est': int(p[5]), 'call_cnt': int(p[6])}
print('CE runs: %d (y/h dumps), probe DONE events: %d' % (len(runs), len(probe)))

mask = np.zeros(64, bool); mask[1:27] = True; mask[38:64] = True
lts_sign = None
if os.path.exists(args.meta):
    for ln in open(args.meta):
        if ln.startswith('LTS_SIGN'):
            lts_sign = np.array([int(v) for v in ln.split()[1:]])
        if ln.startswith('MASK'):
            mask = np.array([int(v) for v in ln.split()[1:]]).astype(bool)
if lts_sign is None:
    lts_sign = np.array([0, 1, -1, -1, 1, 1, -1, 1, -1, 1, -1, -1, -1, -1, -1, 1, 1, -1, -1, 1, -1, 1, -1, 1, 1, 1, 1,
                         0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 1, -1, -1, 1, 1, -1, 1, -1, 1, 1, 1, 1, 1, 1, -1, -1, 1, 1,
                         -1, 1, -1, 1, 1, 1, 1])


def preprocess(y1c, y2c):
    H1 = np.zeros_like(y1c); H2 = np.zeros_like(y2c)
    H1[:, mask] = y1c[:, mask] * lts_sign[mask]; H2[:, mask] = y2c[:, mask] * lts_sign[mask]
    Hav = 0.5 * (H1 + H2)
    s = np.sqrt(np.mean(np.abs(Hav[:, mask]) ** 2, axis=1, keepdims=True)); s = np.maximum(s, 1e-6)
    x = np.stack([(H1 / s).real, (H1 / s).imag, (H2 / s).real, (H2 / s).imag], 1)
    return x, s.reshape(-1), Hav


ce_rows = []
if runs:
    keys = sorted(runs)
    y1 = np.stack([runs[k]['y1'] for k in keys]); y2 = np.stack([runs[k]['y2'] for k in keys])
    hr = np.stack([runs[k]['h'] for k in keys])
    x64, rms, hls = preprocess(y1, y2)
    torch_ok = False
    try:
        if not (args.cnn_dir and args.ckpt):
            raise RuntimeError('--cnn-dir and --ckpt not given (pre-release trainer modules are not shipped)')
        sys.path.insert(0, args.cnn_dir)
        os.environ['CE_NOISE_MODE'] = 'pc'
        os.environ.setdefault('CE_DATA_DIR', os.path.join(os.path.dirname(args.cnn_dir), 'cnn_dataset_v6'))
        import torch
        import torch.nn.functional as F
        import train_bnn1d_tcn as v7mod
        import train_bnn1d_tcn_s16mr as s16mr
        ck = torch.load(args.ckpt, map_location='cpu', weights_only=False)
        net = s16mr.BNNTCNMR(); net.load_state_dict(ck['sd'], strict=True); net.eval(); net.double()

        def noise_feat_db_64(x, mode='pc'):
            m = torch.from_numpy(mask)
            H1 = torch.complex(x[:, 0], x[:, 1])[:, m]; H2 = torch.complex(x[:, 2], x[:, 3])[:, m]
            P = (H1.abs() ** 2).sum(1) + (H2.abs() ** 2).sum(1)
            Cabs = (H1 * H2.conj()).sum(1).abs()
            Dn = (P - 2 * Cabs).clamp_min(1e-9)
            return 10 * torch.log10((2 * Cabs / Dn).clamp(1e-3, 1e6))
        margins = []
        def hook(mod, inp):
            margins.append((inp[0] - mod.beta).abs().amin(dim=(1, 2)))
        for _n, _m in net.named_modules():
            if isinstance(_m, v7mod.RSign):
                _m.register_forward_pre_hook(hook)
        s16mr.noise_feat_db = noise_feat_db_64
        with torch.no_grad():
            xb = torch.from_numpy(x64)
            feat = noise_feat_db_64(xb)
            g = torch.sigmoid((feat - net.mu) / (F.softplus(net.s_raw) + 0.1))
            out = net(xb)
        n_rs = sum(isinstance(m_, v7mod.RSign) for m_ in net.modules())
        min_margin = torch.stack(margins, 1).amin(1).numpy() if margins else np.full(len(keys), np.nan)
        h64 = out.numpy() * rms[:, None, None]
        hpy = h64[:, 0] + 1j * h64[:, 1]
        hpy[:, ~mask] = 0
        feat = feat.numpy(); g = g.numpy()
        torch_ok = True
        print('PyTorch fp64 model: %s (epoch %s, mu %.3f, s %.3f)' % (os.path.basename(args.ckpt), ck.get('epoch', '?'),
                                                                     net.mu.item(), F.softplus(net.s_raw).item() + 0.1))
    except Exception as e:
        print('PyTorch model not run: %r' % (e,))

    print('%-6s %-8s %-9s %-9s %-8s %-8s %-9s %-9s %-9s %-9s %-9s' % (
        'run', 'sample', 'rms_y', 'snr_rtl', 'snr_py', 'g_rtl', 'g_py', 'nmse_dB', 'maxLSB', 'meanLSB', 'minmargin'))
    nm = []
    for i, k in enumerate(keys):
        pr = probe.get(k, {})
        snr_rtl = pr.get('snr_hat_q4', 0) / 16.0
        g_rtl = pr.get('g_q15', 0) / 32768.0
        row = {'run': i, 'sample': k, 'rms_y': float(rms[i]), 'snr_rtl_db': snr_rtl, 'g_rtl': g_rtl,
               'lat_cycles': pr.get('lat')}
        if torch_ok:
            d = hr[i, mask] - hpy[i, mask]
            nmse = 10 * math.log10(max(np.sum(np.abs(d) ** 2) / max(np.sum(np.abs(hpy[i, mask]) ** 2), 1e-12), 1e-30))
            maxlsb = float(max(np.abs(d.real).max(), np.abs(d.imag).max()))
            meanlsb = float(np.mean(np.abs(d.real)) * 0.5 + np.mean(np.abs(d.imag)) * 0.5)
            row.update({'snr_py_db': float(feat[i]), 'g_py': float(g[i]), 'nmse_rtl_vs_py_db': nmse,
                        'max_diff_lsb': maxlsb, 'mean_diff_lsb': meanlsb, 'min_margin': float(min_margin[i])})
            nm.append(nmse)
            print('%-6d %-8d %-9.1f %-9.2f %-8.2f %-8.4f %-9.4f %-9.2f %-9.1f %-9.3f %-9.2e' % (
                i, k, rms[i], snr_rtl, feat[i], g_rtl, g[i], nmse, maxlsb, meanlsb, min_margin[i]))
        else:
            print('%-6d %-8d %-9.1f %-9.2f %-8s %-8.4f' % (i, k, rms[i], snr_rtl, '-', g_rtl))
        ce_rows.append(row)
    if torch_ok and nm:
        nm = np.array(nm)
        dsnr = np.array([abs(r['snr_rtl_db'] - r['snr_py_db']) for r in ce_rows])
        dg = np.array([abs(r['g_rtl'] - r['g_py']) for r in ce_rows])
        print('RTL vs PyTorch fp64 over %d runs: NMSE median %.2f dB, worst %.2f dB, best %.2f dB; '
              'max |diff| %.0f LSB; |snr_hat - snr_feat| max %.3f dB; |g| max diff %.4f' % (
                  len(nm), np.median(nm), nm.max(), nm.min(), max(r['max_diff_lsb'] for r in ce_rows), dsnr.max(), dg.max()))
        summary['ce_runs'] = len(nm)
        summary['nmse_rtl_vs_py_median_db'] = float(np.median(nm))
        summary['nmse_rtl_vs_py_worst_db'] = float(nm.max())
        summary['snr_diff_max_db'] = float(dsnr.max())
        summary['g_diff_max'] = float(dg.max())
        summary['min_margin_min'] = float(np.nanmin([r['min_margin'] for r in ce_rows]))
else:
    print('no CE dumps in %s' % D)

# ---------------------------------------------------------------- 4. C++ checker result and latency
print('==== 4. C++ fixed-point checker (ce_xcheck.txt) and CE latency (sys_ce_probe.txt)')
xf = find('ce_xcheck.txt')
if xf:
    for ln in open(xf, errors='ignore'):
        if ln.startswith('[xchk] runs checked') or ln.startswith('[xchk] H:') or ln.startswith('[xchk] RESULT') or ln.startswith('[xchk] scalars'):
            print(ln.rstrip())
            if ln.startswith('[xchk] RESULT'):
                summary['cpp_checker'] = ln.split(':')[-1].strip()
if lat:
    print('CE latency start->done: %d runs, min %d, max %d cycles (%.2f us at 100 MHz, %.1f samples at 20 Msps)' % (
        len(lat), min(lat), max(lat), max(lat) / 100.0, max(lat) / 5.0))
    summary['ce_lat_cycles_min'] = min(lat); summary['ce_lat_cycles_max'] = max(lat)
# timeline of the first packet from the records: long preamble -> CE start -> CE done -> header -> FCS
sync_long = [ts for t, ts, p in recs if t == 7 and (p & 2)]
starts = []
if pf:
    for ln in open(pf):
        p = ln.split()
        if p and p[0] == 'START':
            starts.append(int(p[1]))
if sync_long and starts and probe:
    dones = sorted(probe)
    k = 0
    print('%-4s %-10s %-9s %-9s %-9s %-9s  (sample indices; 1 sample = 5 cycles = 50 ns)' % ('pkt', 'long_pre', 'ce_start', 'ce_done', 'hdr', 'fcs'))
    for k in range(min(len(sync_long), len(starts), len(dones), len(fcs_rec))):
        hdr_ts = hdr_rec[k][0] if k < len(hdr_rec) else -1
        print('%-4d %-10d %-9d %-9d %-9d %-9d' % (k, sync_long[k], starts[k], dones[k], hdr_ts, fcs_rec[k][0]))
summary['ce_rows'] = ce_rows
if args.json:
    with open(args.json, 'w') as fp:
        json.dump(summary, fp, indent=1, default=float)
verdict = 'PASS' if (ok1 in (True, None)) and summary.get('fcs_flag_matches_crc', True) else 'FAIL'
print('SYS-XCHECK-%s' % verdict)
