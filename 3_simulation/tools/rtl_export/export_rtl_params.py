# -*- coding: utf-8 -*-
r"""
export_rtl_params.py -- RG-BRN network parameters -> RTL parameter files ($readmemh text, two's complement hex)
==================================================================================================================
source: ce_core_weights_s16mr_pc.h (export_ce_core.py output = the exact values the C++/DPI core uses)
layers: L = 0..13 binary conv layers, L = 2b (block b conv1, dilations DILS_C1) / 2b+1 (block b conv2, dilations DILS_C2);
        RSign L = the sign layer in front of conv L (rs1 / rs2); RPReLU L = the activation after conv L (act1 / act_out)
files (all in --out):
  bnn_weights.mem  binarized weights: 64-bit word per (layer, out channel, tap): addr = (L*64 + o)*3 + t,
                   bit c = 1 <=> w[o][c][t] >= 0 (+1), 0 <=> -1.  out channel o = 8*g + j, group g uses dilation DILS[L][g]
  bnn_rsign.mem    RSign thresholds beta: 16-bit Q(6.10) per (layer, channel): addr = L*64 + c;  A = (x - beta >= 0)
  bnn_rprelu.mem   RPReLU per (layer, channel), addr = L*64 + c, 48-bit word {gamma[47:32] Q6.10, zeta[31:16] Q6.10, slope[15:0] Q5.11}
                   y = (v > 0 ? v : slope*v) + zeta,  v = x - gamma
  bnn_affine.mem   per-channel affine after each binary conv (alpha * BN folded) and bn_out (layer 14): addr = L*64 + c,
                   36-bit word {scale[35:16] Q4.16 (20 bit), bias[15:0] Q6.10};  z = scale * P + bias  (P = integer popcount sum)
  bnn_fp_layers.mem stem / head (float layers) + gate: 16-bit words, address map in the file header
  bnn_params.json  every parameter as float (exact) + formats + address maps (for golden models / testbenches)
usage: python export_rtl_params.py <header.h> <out dir> [--frac-act 10] [--frac-slope 11] [--frac-scale 16] [--frac-w 12]
"""
import os, sys, json, argparse, datetime
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hdrparse import parse_header, FloatModel

ap = argparse.ArgumentParser()
ap.add_argument('header'); ap.add_argument('out')
ap.add_argument('--frac-act', type=int, default=10)     # Q6.10 : beta, gamma, zeta, biases, mu, gate_s
ap.add_argument('--frac-slope', type=int, default=11)   # Q5.11 : RPReLU slope
ap.add_argument('--frac-scale', type=int, default=16)   # Q4.16 : conv scale (alpha*bn_a) and bn_out scale, 20 bit
ap.add_argument('--frac-w', type=int, default=12)       # Q4.12 : stem / head weights
ap.add_argument('--tag', default='RG-BRN')
ap.add_argument('--w-act', type=int, default=16); ap.add_argument('--w-slope', type=int, default=16)
ap.add_argument('--w-scale', type=int, default=20); ap.add_argument('--w-w', type=int, default=16)
args = ap.parse_args()
P = parse_header(args.header); M = FloatModel(P)
NB = M.NB; NL = 2 * NB
os.makedirs(args.out, exist_ok=True)
W_ACT, W_SLOPE, W_SCALE, W_W = args.w_act, args.w_slope, args.w_scale, args.w_w
assert W_ACT % 4 == 0 and W_SLOPE % 4 == 0 and W_SCALE % 4 == 0 and W_W % 4 == 0, 'word widths must be multiples of 4 (whole hex digits)'

def q(x, frac, bits):
    """round-half-even to a signed two's complement integer of <bits> bits, saturating"""
    v = np.rint(np.asarray(x, dtype=np.float64) * (1 << frac)).astype(np.int64)
    lo, hi = -(1 << (bits - 1)), (1 << (bits - 1)) - 1
    sat = int(((v < lo) | (v > hi)).sum())
    return np.clip(v, lo, hi), sat
def hx(v, bits):
    return '%0*x' % ((bits + 3) // 4, int(v) & ((1 << bits) - 1))

stamp = datetime.datetime.now().strftime('%Y-%m-%d %H:%M')
src = os.path.basename(args.header)
J = {'tag': args.tag, 'source_header': src, 'generated': stamp, 'NB': NB, 'NL': NL, 'CH': 64, 'NFFT': 64, 'K': 3, 'KIO': 5,
     'formats': {'act': 'Q%d.%d two\'s complement %d bit' % (W_ACT - args.frac_act, args.frac_act, W_ACT),
                 'slope': 'Q%d.%d two\'s complement %d bit' % (W_SLOPE - args.frac_slope, args.frac_slope, W_SLOPE),
                 'scale': 'Q%d.%d two\'s complement %d bit' % (W_SCALE - args.frac_scale, args.frac_scale, W_SCALE),
                 'w': 'Q%d.%d two\'s complement %d bit' % (W_W - args.frac_w, args.frac_w, W_W),
                 'frac_act': args.frac_act, 'frac_slope': args.frac_slope, 'frac_scale': args.frac_scale, 'frac_w': args.frac_w,
                 'w_act': W_ACT, 'w_slope': W_SLOPE, 'w_scale': W_SCALE, 'w_w': W_W},
     'dilations': [], 'layers': []}
sat_total = {}
def note_sat(k, n):
    if n: sat_total[k] = sat_total.get(k, 0) + n

# ---------------------------------------------------------------- 1) binarized weights
lines = ['// bnn_weights.mem -- %s binarized weights, generated %s from %s' % (args.tag, stamp, src),
         '// 14 layers (L = 2b: block b conv1, dilations %s; L = 2b+1: block b conv2, dilations %s)' % (list(map(int, P['CE_DILS_C1'])), list(map(int, P['CE_DILS_C2']))),
         '// word = 64 bit, addr = (L*64 + o)*3 + t (o = output channel 0..63 = 8*group + j, t = tap 0..2 -> input tone n + (t-1)*d)',
         '// bit c (c = input channel 0..63) = 1 <=> weight +1, 0 <=> -1;  conv: P[o][n] = sum_t (64 - 2*popcount(W[L][o][t] ^ A[(n+(t-1)*d_o) mod 64]))',
         '// A[n] = activation bitmap of tone n (bit c = 1 <=> x[c][n] - beta[c] >= 0);  z = scale[o]*P + bias[o] (bnn_affine.mem)']
addr = 0
for L in range(NL):
    b, cv = L // 2, ('C1' if L % 2 == 0 else 'C2')
    dil = P['CE_DILS_C1'] if L % 2 == 0 else P['CE_DILS_C2']
    J['dilations'].append([int(d) for d in dil])
    wm = P['CE_%s_W' % cv][b].reshape(64, 3)
    lines.append('@%04x // layer %d = block %d %s, dilation per group %s' % (addr, L, b, 'conv1' if L % 2 == 0 else 'conv2', [int(d) for d in dil]))
    for o in range(64):
        for t in range(3):
            lines.append(hx(int(wm[o, t]), 64)); addr += 1
open(os.path.join(args.out, 'bnn_weights.mem'), 'w', newline='\n').write('\n'.join(lines) + '\n')

# ---------------------------------------------------------------- 2) RSign
lines = ['// bnn_rsign.mem -- %s RSign thresholds beta, generated %s from %s' % (args.tag, stamp, src),
         '// %d-bit two\'s complement Q%d.%d (value = int / 2^%d); addr = L*64 + c, L = 0..13 = sign layer in front of binary conv L (rs1 / rs2 of block L//2)' % (W_ACT, W_ACT - args.frac_act, args.frac_act, args.frac_act),
         '// activation bit = (x[c][n] - beta[c] >= 0) ? 1 : 0   (BinarizeSTE: x >= 0 -> +1)']
beta_all = []
for L in range(NL):
    b = L // 2; beta = P['CE_RS1_BETA' if L % 2 == 0 else 'CE_RS2_BETA'][b]
    qb, s = q(beta, args.frac_act, W_ACT); note_sat('beta', s)
    lines.append('@%04x // layer %d (block %d %s)' % (L * 64, L, b, 'rs1' if L % 2 == 0 else 'rs2'))
    for c in range(64): lines.append('%s // c%02d beta=%+.6f' % (hx(qb[c], W_ACT), c, beta[c]))
    beta_all.append([float(v) for v in beta])
open(os.path.join(args.out, 'bnn_rsign.mem'), 'w', newline='\n').write('\n'.join(lines) + '\n')

# ---------------------------------------------------------------- 3) RPReLU
lines = ['// bnn_rprelu.mem -- %s RPReLU parameters, generated %s from %s' % (args.tag, stamp, src),
         '// %d-bit word per (layer, channel): {gamma[%d:%d], zeta[%d:%d], slope[%d:0]}; gamma / zeta Q%d.%d (%d bit), slope Q%d.%d (%d bit) (two\'s complement)' % (2 * W_ACT + W_SLOPE, 2 * W_ACT + W_SLOPE - 1, W_ACT + W_SLOPE, W_ACT + W_SLOPE - 1, W_SLOPE, W_SLOPE - 1, W_ACT - args.frac_act, args.frac_act, W_ACT, W_SLOPE - args.frac_slope, args.frac_slope, W_SLOPE),
         '// addr = L*64 + c, L = 0..13 = activation after binary conv L (act1 of block L//2 for even L, act_out for odd L, applied after the residual add x + h)',
         '// y = (v > 0 ? v : slope*v) + zeta,  v = x - gamma']
gz = []
for L in range(NL):
    b = L // 2; pre = 'CE_ACT1_' if L % 2 == 0 else 'CE_ACTO_'
    ga, ze, sl = P[pre + 'GAMMA'][b], P[pre + 'ZETA'][b], P[pre + 'SLOPE'][b]
    qg, s1 = q(ga, args.frac_act, W_ACT); qz, s2 = q(ze, args.frac_act, W_ACT); qs, s3 = q(sl, args.frac_slope, W_SLOPE)
    note_sat('gamma', s1); note_sat('zeta', s2); note_sat('slope', s3)
    lines.append('@%04x // layer %d (block %d %s)' % (L * 64, L, b, 'act1' if L % 2 == 0 else 'act_out'))
    for c in range(64):
        lines.append('%s%s%s // c%02d gamma=%+.6f zeta=%+.6f slope=%+.6f' % (hx(qg[c], W_ACT), hx(qz[c], W_ACT), hx(qs[c], W_SLOPE), c, ga[c], ze[c], sl[c]))
    gz.append(dict(gamma=[float(v) for v in ga], zeta=[float(v) for v in ze], slope=[float(v) for v in sl]))
open(os.path.join(args.out, 'bnn_rprelu.mem'), 'w', newline='\n').write('\n'.join(lines) + '\n')

# ---------------------------------------------------------------- 4) affine (alpha * BN folded) + bn_out
lines = ['// bnn_affine.mem -- %s per-channel affine after each binary conv (alpha[o] * BN folded) and bn_out, generated %s from %s' % (args.tag, stamp, src),
         '// %d-bit word per (layer, channel): {scale[%d:%d] Q%d.%d %d bit, bias[%d:0] Q%d.%d %d bit} (two\'s complement)' % (W_SCALE + W_ACT, W_SCALE + W_ACT - 1, W_ACT, W_SCALE - args.frac_scale, args.frac_scale, W_SCALE, W_ACT - 1, W_ACT - args.frac_act, args.frac_act, W_ACT),
         '// L = 0..13: z[o][n] = scale[o] * P[o][n] + bias[o]  (P = integer popcount sum of binary conv L, |P| <= 192; scale = alpha*bn_w/sqrt(var+eps), bias = bn_b - mean*scale/alpha)',
         '// L = 14: bn_out in front of the head: f[c][n] = scale[c] * r[c][n] + bias[c]  (r = residual stream after block 6)',
         '// addr = L*64 + c']
aff = []
for L in range(NL + 1):
    if L < NL:
        b = L // 2; bn = M.bn1[b] if L % 2 == 0 else M.bn2[b]
        scale = M.alpha[L] * bn[0]; bias = bn[1]; nm = 'block %d %s' % (b, 'conv1*bn1' if L % 2 == 0 else 'conv2*bn2')
    else:
        scale, bias = M.bno; nm = 'bn_out'
    qs, s1 = q(scale, args.frac_scale, W_SCALE); qb, s2 = q(bias, args.frac_act, W_ACT); note_sat('scale', s1); note_sat('bias', s2)
    lines.append('@%04x // layer %d (%s)' % (L * 64, L, nm))
    for c in range(64):
        lines.append('%s%s // c%02d scale=%+.7f bias=%+.6f' % (hx(qs[c], W_SCALE), hx(qb[c], W_ACT), c, scale[c], bias[c]))
    aff.append(dict(scale=[float(v) for v in scale], bias=[float(v) for v in bias]))
open(os.path.join(args.out, 'bnn_affine.mem'), 'w', newline='\n').write('\n'.join(lines) + '\n')

# ---------------------------------------------------------------- 5) float layers (stem / head) + gate
gate_s = M.gate_s
lines = ['// bnn_fp_layers.mem -- %s stem / head (real-valued conv, k=5, circular) and gate, generated %s from %s' % (args.tag, stamp, src),
         '// two\'s complement words: weights Q%d.%d (%d bit, value = int / 2^%d), biases / mu / gate_s Q%d.%d (%d bit)' % (W_W - args.frac_w, args.frac_w, W_W, args.frac_w, W_ACT - args.frac_act, args.frac_act, W_ACT),
         '// address map:',
         '//   0000-04ff  stem_w[o][c][t]  addr = (o*4 + c)*5 + t   o = 0..63 out, c = 0..3 in (H1re, H1im, H2re, H2im), t = 0..4 tap -> input tone (n + t - 2) mod 64',
         '//   0500-053f  stem_b[o]',
         '//   0540-07d3  head_w[o][c][t]  addr = 0x540 + (o*66 + c)*5 + t   o = 0..1 out (delta re, im), c = 0..63 = bn_out output, c = 64,65 = g*base (re, im)',
         '//   07d4-07d5  head_b[o]',
         '//   07d6       mu        gate: g = sigmoid((snr_feat_dB - mu) / gate_s), gate_s = softplus(s_raw) + 0.1',
         '//   07d7       gate_s',
         '// model: x = [H1re H1im H2re H2im]/rms (rms = sqrt(mean_52 |(H1+H2)/2|^2)); r = stem(x); 7 blocks; f = bn_out(r);',
         '//        delta = head(cat[f, g*base]); out = base + (1-g)*delta; h = out * rms  (base = (H1+H2)/2 / rms)']
sw, s1 = q(P['CE_STEM_W'], args.frac_w, W_W); sb, s2 = q(P['CE_STEM_B'], args.frac_act, W_ACT)
hw, s3 = q(P['CE_HEAD_W'], args.frac_w, W_W); hb, s4 = q(P['CE_HEAD_B'], args.frac_act, W_ACT)
gm, s5 = q([P['CE_MU'], gate_s], args.frac_act, W_ACT)
for k_, s_ in (('stem_w', s1), ('stem_b', s2), ('head_w', s3), ('head_b', s4), ('gate', s5)): note_sat(k_, s_)
lines.append('@0000 // stem_w')
for o in range(64):
    for c in range(4):
        lines.append(' '.join(hx(sw[o, c, t], W_W) for t in range(5)) + ' // o%02d c%d' % (o, c))
lines.append('@0500 // stem_b')
for o in range(64): lines.append('%s // o%02d %+.6f' % (hx(sb[o], W_ACT), o, P['CE_STEM_B'][o]))
lines.append('@0540 // head_w')
for o in range(2):
    for c in range(66):
        lines.append(' '.join(hx(hw[o, c, t], W_W) for t in range(5)) + ' // o%d c%02d' % (o, c))
lines.append('@07d4 // head_b')
for o in range(2): lines.append('%s // o%d %+.6f' % (hx(hb[o], W_ACT), o, P['CE_HEAD_B'][o]))
lines.append('@07d6 // mu, gate_s')
lines.append('%s // mu = %.6f' % (hx(gm[0], W_ACT), P['CE_MU']))
lines.append('%s // gate_s = %.6f' % (hx(gm[1], W_ACT), gate_s))
open(os.path.join(args.out, 'bnn_fp_layers.mem'), 'w', newline='\n').write('\n'.join(lines) + '\n')

# ---------------------------------------------------------------- 6) json
for L in range(NL):
    b = L // 2
    J['layers'].append(dict(L=L, block=b, conv='conv1' if L % 2 == 0 else 'conv2', dilations=J['dilations'][L],
                            rsign_beta=beta_all[L], rprelu=gz[L], affine=aff[L],
                            alpha=[float(v) for v in M.alpha[L]]))
J['bn_out'] = aff[NL]
J['stem'] = dict(w=P['CE_STEM_W'].tolist(), b=P['CE_STEM_B'].tolist())
J['head'] = dict(w=P['CE_HEAD_W'].tolist(), b=P['CE_HEAD_B'].tolist())
J['gate'] = dict(mu=float(P['CE_MU']), s_raw=float(P['CE_S_RAW']), gate_s=float(gate_s))
J['tone_mask'] = P['CE_TONE_MASK'].astype(int).tolist(); J['lts_sign'] = P['CE_LTS_SIGN'].astype(int).tolist()
J['weights_hex'] = {'note': 'bit c = 1 <=> +1; [L][o][t]', 'data': [[[hx(int(v), 64) for v in row] for row in P['CE_%s_W' % ('C1' if L % 2 == 0 else 'C2')][L // 2].reshape(64, 3)] for L in range(NL)]}
J['saturated'] = sat_total
json.dump(J, open(os.path.join(args.out, 'bnn_params.json'), 'w'), indent=1)
print('written to', args.out, '; saturated values:', sat_total or 'none')
for f in ('bnn_weights.mem', 'bnn_rsign.mem', 'bnn_rprelu.mem', 'bnn_affine.mem', 'bnn_fp_layers.mem', 'bnn_params.json'):
    print('  %-18s %7d bytes' % (f, os.path.getsize(os.path.join(args.out, f))))
