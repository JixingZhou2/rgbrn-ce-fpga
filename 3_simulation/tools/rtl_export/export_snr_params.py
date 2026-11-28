# -*- coding: utf-8 -*-
r"""
export_snr_params.py -- constants of the RTL SNR estimator + gate (ce_snr_pc in ce_core_rtl.v) -> bnn_snr.mem
============================================================================================================
source: ce_core_weights_s16mr_pc.h (CE_MU, CE_S_RAW = what the C++ / DPI core uses)
gate of the C++ model: g = 1 / (1 + exp(-(snr - mu) / gate_s)), gate_s = softplus(s_raw) + 0.1 (torch threshold 20),
computed here in double exactly like ce_core_model.cpp (log1p(exp(s)) + 0.1); every table entry is then rounded
from the exact value (decimal, 80 digits) to the RTL format, so the RTL is as close to the C++ double model as its
word width allows.
file: 128 words of 60 bit, two's complement, Q11.48 (value = int / 2^48), dB unless noted; all words written
(unused = 0) so a $readmemh ROM has no X:
  0x00        KDB    = 10 log10(2)                    dB per octave (exponent part of the logarithms)
  0x01..0x28  TDB[i] = 10 log10(1 + 2^-i), i = 1..40  shift-and-add logarithm, addr = i
  0x40        MU     = mu                              gate centre (dB)
  0x41        TLN2   = gate_s ln 2                     dB per unit of t = (mu - snr) log2(e) / gate_s
  0x42        GS     = gate_s                          (not used by the datapath: checker / behavioural model)
  0x43        FMT    = FS << 16 | NL << 8 | NE         format signature, checked by the RTL in simulation
  0x49..0x72  TE[i]  = gate_s ln(1 + 2^-i), i = 1..42  shift-and-add exp2 of the gate in dB units, addr = 0x48 + i
usage: python export_snr_params.py <header.h> <out dir>
"""
import os, sys, math, argparse, datetime
from decimal import Decimal, getcontext, ROUND_HALF_EVEN
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hdrparse import parse_header

FS, NL, NE, W = 48, 40, 42, 60                 # = CE_PF_SNR, CE_SNR_NL, CE_SNR_NE, CE_PW_SNR in ce_core_rtl_defs.vh
A_KDB, A_TDB, A_MU, A_TLN2, A_GS, A_FMT, A_TE, DEPTH = 0x00, 0x00, 0x40, 0x41, 0x42, 0x43, 0x48, 128

ap = argparse.ArgumentParser()
ap.add_argument('header'); ap.add_argument('out')
ap.add_argument('--tag', default='RG-BRN')
ap.add_argument('--mu', type=float, default=None, help='override mu (test of other gate constants)')
ap.add_argument('--s-raw', type=float, default=None, help='override s_raw (test of other gate constants)')
args = ap.parse_args()
P = parse_header(args.header)
mu_d = float(P['CE_MU']) if args.mu is None else args.mu
s_d = float(P['CE_S_RAW']) if args.s_raw is None else args.s_raw
gs_d = (s_d if s_d > 20 else math.log1p(math.exp(s_d))) + 0.1     # = ce_core_model.cpp init_once (double)

getcontext().prec = 80
D2 = Decimal(2); LN2 = D2.ln()
def q(v):                                          # Decimal -> Q11.48 integer (round half even; ties do not occur)
    return int((v * (D2 ** FS)).quantize(Decimal(1), rounding=ROUND_HALF_EVEN))
mu, gs = Decimal(mu_d), Decimal(gs_d)              # exact values of the doubles
rom = [0] * DEPTH
names = [''] * DEPTH
rom[A_KDB] = q(10 * D2.log10()); names[A_KDB] = 'KDB = 10 log10(2)'
for i in range(1, NL + 1):
    rom[A_TDB + i] = q(10 * (1 + D2 ** -i).log10()); names[A_TDB + i] = 'TDB[%d] = 10 log10(1+2^-%d)' % (i, i)
rom[A_MU] = q(mu); names[A_MU] = 'MU = %.17g' % mu_d
rom[A_TLN2] = q(gs * LN2); names[A_TLN2] = 'TLN2 = gate_s ln2'
rom[A_GS] = q(gs); names[A_GS] = 'GS = gate_s = %.17g' % gs_d
rom[A_FMT] = (FS << 16) | (NL << 8) | NE; names[A_FMT] = 'FMT: FS %d, NL %d, NE %d' % (FS, NL, NE)
for i in range(1, NE + 1):
    rom[A_TE + i] = q(gs * (1 + D2 ** -i).ln()); names[A_TE + i] = 'TE[%d] = gate_s ln(1+2^-%d)' % (i, i)

# range checks against the RTL datapath (ce_snr_pc): |mu| + 60 dB and 16 TLN2 must fit the 60-bit dB words
lim = 1 << (W - 1)
assert all(-lim <= v < lim for v in rom), 'a constant does not fit the %d-bit word' % W
assert abs(mu_d) < 400, 'mu out of the RTL range'
assert (rom[A_TLN2] << 4) < (1 << 57), 'gate_s too large for the RTL saturation compare'
assert gs_d > 0.1, 'gate_s must be > 0.1'

stamp = datetime.datetime.now().strftime('%Y-%m-%d %H:%M')
src = os.path.basename(args.header)
lines = ['// bnn_snr.mem -- %s SNR estimator + gate constants of ce_core_rtl.v (ce_snr_pc), generated %s from %s' % (args.tag, stamp, src),
         '// %d-bit two\'s complement, Q%d.%d (value = int / 2^%d), dB unless noted; mu = %.17g, s_raw = %.17g, gate_s = %.17g' % (W, W - FS - 1, FS, FS, mu_d, s_d, gs_d),
         '// 0x00 KDB = 10 log10(2) | 0x01..0x%02x TDB[i] = 10 log10(1+2^-i) | 0x40 MU | 0x41 TLN2 = gate_s ln2 | 0x42 GS = gate_s |' % NL,
         '// 0x43 FMT = FS<<16 | NL<<8 | NE | 0x%02x..0x%02x TE[i] = gate_s ln(1+2^-i), addr 0x%02x + i | other words 0' % (A_TE + 1, A_TE + NE, A_TE),
         '// g = 1/(1 + exp(-(snr - mu)/gate_s)) = 1/(1 + 2^t), t = (mu - snr)/TLN2;  export_snr_params.py']
for a in range(DEPTH):
    lines.append('%0*x%s' % (W // 4, rom[a] & ((1 << W) - 1), ('  // @%02x %s' % (a, names[a])) if names[a] else ''))
os.makedirs(args.out, exist_ok=True)
fn = os.path.join(args.out, 'bnn_snr.mem')
open(fn, 'w', newline='\n').write('\n'.join(lines) + '\n')
print('written %s (%d bytes): mu %.17g gate_s %.17g, TLN2 %.15f dB, |t| max %.3f' % (fn, os.path.getsize(fn), mu_d, gs_d,
      rom[A_TLN2] / 2.0 ** FS, max(60 - mu_d, mu_d + 30) / (rom[A_TLN2] / 2.0 ** FS)))
