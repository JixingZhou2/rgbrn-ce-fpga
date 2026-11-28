# -*- coding: utf-8 -*-
"""hdrparse.py -- parse ce_core_weights_*.h (export_ce_core.py output) into numpy arrays + a numpy float64 forward
identical to ce_core_model.cpp (CE_MODE_FLOAT)."""
import re, numpy as np

def parse_header(path):
    txt = open(path, encoding='utf-8').read()
    P = {}
    for m in re.finditer(r'#define\s+(CE_\w+)\s+([-\d.e+]+)', txt):
        P[m.group(1)] = float(m.group(2))
    for m in re.finditer(r'static const (\w+) (CE_\w+)((?:\[\d+\])+) = \{(.*?)\};', txt, re.S):
        ctype, name, dims, body = m.groups()
        shape = tuple(int(d) for d in re.findall(r'\[(\d+)\]', dims))
        toks = [t.strip() for t in body.replace('\n', ' ').split(',') if t.strip()]
        if ctype == 'uint64_t':
            a = np.array([int(t.rstrip('ULL').rstrip('ull'), 16) for t in toks], dtype=np.uint64)
        elif ctype == 'int':
            a = np.array([int(t) for t in toks], dtype=np.int64)
        else:
            a = np.array([float(t) for t in toks], dtype=np.float64)
        assert a.size == int(np.prod(shape)), (name, a.size, shape)
        P[name] = a.reshape(shape)
    return P

class FloatModel:
    """float64 forward of the s16mr_pc core, operator-by-operator as ce_core_model.cpp"""
    def __init__(self, P):
        self.P = P
        eps = P['CE_BN_EPS']
        def fold(w, b, m, v):
            a = w / np.sqrt(v + eps); return a, b - m * a
        NB = int(P['CE_NBLOCK'])
        self.NB = NB
        self.bn1 = [fold(P['CE_BN1_WEIGHT'][b], P['CE_BN1_BIAS'][b], P['CE_BN1_RUNNING_MEAN'][b], P['CE_BN1_RUNNING_VAR'][b]) for b in range(NB)]
        self.bn2 = [fold(P['CE_BN2_WEIGHT'][b], P['CE_BN2_BIAS'][b], P['CE_BN2_RUNNING_MEAN'][b], P['CE_BN2_RUNNING_VAR'][b]) for b in range(NB)]
        self.bno = fold(P['CE_BNOUT_WEIGHT'], P['CE_BNOUT_BIAS'], P['CE_BNOUT_RUNNING_MEAN'], P['CE_BNOUT_RUNNING_VAR'])
        s = P['CE_S_RAW']; self.gate_s = (s if s > 20 else np.log1p(np.exp(s))) + 0.1
        self.mask = P['CE_TONE_MASK'].astype(bool)
        self.sign = np.where(self.mask, P['CE_LTS_SIGN'], 0).astype(np.float64)
        # unpack weight masks to +-1 arrays: W[L] shape (64 out, 3 taps, 64 in)
        self.W = []; self.alpha = []; self.dils = []
        for b in range(NB):
            for cv, dl in (('C1', 'CE_DILS_C1'), ('C2', 'CE_DILS_C2')):
                wm = P[f'CE_{cv}_W'][b].reshape(64, 3)       # (g*8+o, t) uint64
                bits = ((wm[:, :, None] >> np.arange(64, dtype=np.uint64)) & np.uint64(1)).astype(np.int64)  # (64,3,64)
                self.W.append(np.where(bits == 1, 1, -1).astype(np.int64))
                self.alpha.append(P[f'CE_{cv}_ALPHA'][b].reshape(64))
                self.dils.append(np.repeat(P[dl], 8))          # dilation per output channel
    @staticmethod
    def conv5(x, w, bias):
        # x (cin,64), w (cout,cin,5): y[o][n] = b + sum_c sum_t w[o][c][t] x[c][(n+t-2) mod 64]
        n = np.arange(64)
        xs = np.stack([x[:, (n + t - 2) % 64] for t in range(5)], axis=2)   # (cin,64,5)
        return np.einsum('oct,cnt->on', w, xs) + bias[:, None]
    def binconv(self, A, L):
        # A: (64 in, 64 n) of +-1 ; returns integer P (64 out, 64 n) = sum_t sum_c W[o,t,c]*A[c, n+(t-1)d_o]
        n = np.arange(64); W = self.W[L]; d = self.dils[L]
        out = np.zeros((64, 64), dtype=np.int64)
        for o in range(64):
            for t in range(3):
                idx = (n + (t - 1) * d[o]) % 64
                out[o] += W[o, t] @ A[:, idx]
        return out
    def forward(self, y1, y2, act_stats=None):
        """y1,y2: complex128 (64,) at sample_in scale -> h complex (64,), snr_feat, g, rms; optional activation stats dict"""
        H1 = y1 * self.sign; H2 = y2 * self.sign
        Hav = 0.5 * (H1 + H2)
        rms = np.sqrt(np.mean(np.abs(Hav[self.mask]) ** 2)); rms = max(rms, 1e-6)
        x = np.stack([H1.real, H1.imag, H2.real, H2.imag]) / rms
        m = self.mask
        a, b, c, d = x[0][m], x[1][m], x[2][m], x[3][m]
        P1 = (a * a + b * b).sum(); P2 = (c * c + d * d).sum(); Cr = (a * c + b * d).sum(); Ci = (b * c - a * d).sum()
        Cabs = np.sqrt(Cr * Cr + Ci * Ci); D = max(P1 + P2 - 2 * Cabs, 1e-9)
        r = min(max(2 * Cabs / D, 1e-3), 1e6); snr = 10 * np.log10(r)
        g = 1.0 / (1.0 + np.exp(-(snr - self.P['CE_MU']) / self.gate_s))
        base = np.stack([(x[0] + x[2]) * 0.5, (x[1] + x[3]) * 0.5])
        rr = self.conv5(x, self.P['CE_STEM_W'], self.P['CE_STEM_B'])
        if act_stats is not None: act_stats.setdefault('stem', []).append(np.abs(rr).max())
        for bk in range(self.NB):
            L1, L2 = 2 * bk, 2 * bk + 1
            A = np.where(rr - self.P['CE_RS1_BETA'][bk][:, None] >= 0, 1, -1)
            h = self.alpha[L1][:, None] * self.binconv(A, L1)
            h = h * self.bn1[bk][0][:, None] + self.bn1[bk][1][:, None]
            if act_stats is not None: act_stats.setdefault('bn1', []).append(np.abs(h).max())
            v = h - self.P['CE_ACT1_GAMMA'][bk][:, None]
            h = np.where(v > 0, v, self.P['CE_ACT1_SLOPE'][bk][:, None] * v) + self.P['CE_ACT1_ZETA'][bk][:, None]
            if act_stats is not None: act_stats.setdefault('act1', []).append(np.abs(h).max())
            A = np.where(h - self.P['CE_RS2_BETA'][bk][:, None] >= 0, 1, -1)
            h = self.alpha[L2][:, None] * self.binconv(A, L2)
            h = h * self.bn2[bk][0][:, None] + self.bn2[bk][1][:, None]
            if act_stats is not None: act_stats.setdefault('bn2', []).append(np.abs(h).max())
            rr = rr + h
            v = rr - self.P['CE_ACTO_GAMMA'][bk][:, None]
            rr = np.where(v > 0, v, self.P['CE_ACTO_SLOPE'][bk][:, None] * v) + self.P['CE_ACTO_ZETA'][bk][:, None]
            if act_stats is not None: act_stats.setdefault('acto', []).append(np.abs(rr).max())
        hin = np.concatenate([rr * self.bno[0][:, None] + self.bno[1][:, None], g * base], axis=0)
        delta = self.conv5(hin, self.P['CE_HEAD_W'], self.P['CE_HEAD_B'])
        out = base + (1 - g) * delta
        h = (out[0] + 1j * out[1]) * rms
        h[~self.mask] = 0
        return h, snr, g, rms

def load_vectors(vin, ref, n):
    v = np.fromfile(vin, dtype='<i2').reshape(-1, 4, 64)[:n]
    y1 = v[:, 0].astype(np.float64) + 1j * v[:, 1]; y2 = v[:, 2].astype(np.float64) + 1j * v[:, 3]
    r = np.fromfile(ref, dtype='<f8').reshape(-1, 133)[:n]
    href = r[:, :64] + 1j * r[:, 64:128]
    return y1, y2, href, r[:, 128], r[:, 129], r[:, 130], r[:, 131]   # h_ref, snr_feat, g, rms, snr_db
