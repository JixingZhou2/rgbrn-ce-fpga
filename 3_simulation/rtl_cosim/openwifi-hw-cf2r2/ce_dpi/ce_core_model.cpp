/*
 * ce_core_model.cpp —— SNR 估计器 + s16mr 二值 TCN 的 C++ 参考实现 (浮点, 逐算子对应 PyTorch 前向)
 * ------------------------------------------------------------------------------------------------
 * 对应 cnn/train_bnn1d_tcn_s16mr.py BNNTCNMR.forward 与 train_bnn1d_tcn.load_v3_pair 的前处理:
 *   H1 = y1 · LTS_REF 符号 (非有效音置 0), H2 同; rms = sqrt(mean_52 |Hav|^2) (下限 1e-6); x = [H1, H2]/rms
 *   snr_feat = noise_feat_db(x)  (pc: 10log10(2|C|/(P-2|C|)); rtl: 10log10(sum|Hav|^2 / (max(Si,Sq)+min/4)); l2: Si+Sq)
 *   g = sigmoid((snr_feat - mu) / (softplus(s_raw) + 0.1)); base = (H1+H2)/2
 *   feat = bn_out(blocks(stem(x)));  delta = head(cat[feat, g·base]);  out = base + (1-g)·delta;  h = out · rms
 * 二值层按 RTL 口径计算: 激活 ±1 打成 64 位位图, 卷积 = alpha[o] · sum_t (64 - 2·popcount(W[o][t] ^ A[n+(t-1)d]))
 * (整数点积精确, 再乘 alpha —— 与 PyTorch 用 ±alpha 浮点累加的结果在 fp32 下相差 ~1e-7 相对, fp64 下 ~1e-16).
 * 实数类型由 CE_REAL 决定 (默认 double; -DCE_REAL=float 得到单精度版).
 * mode=CE_MODE_LS_SMOOTH (3) 另走整数分支, 逐位复刻 chan_est.v 的 LS 平均 + 3 抽头平滑, 作为同输入经典基线.
 *
 * 2026-09-22 (RTL cross-check framework, openwifi-hw-rtlce):
 *   - every call records its intermediate tensors (trace, ids = CE_TR_* = TR_* of ce_core_rtl_defs.vh);
 *     read back with ce_trace_get() / ce_trace_get_dpi() right after the call. Recording only stores,
 *     the numeric path is unchanged.
 *   - CE_MODE_LS computes (H1+H2)/2 directly instead of base*rms (exact; the old round trip differed by
 *     <= 1e-13, and the LTF bins of openofdm are always even, so all outputs are unchanged) -> the RTL
 *     LS bypass (round half to even, int16 saturation) is bit-exact against it.
 */
#include "ce_core.h"
#include <math.h>
#include <string.h>

#ifndef CE_WEIGHTS_H
#define CE_WEIGHTS_H "ce_core_weights_s16mr_pc.h"
#endif
#include CE_WEIGHTS_H

#ifndef CE_REAL
#define CE_REAL double
#endif
typedef CE_REAL real_t;

#define NF 64          /* 音数 (bin) */
#define CH 64          /* 通道数 */
#define G  8           /* 每层组数 */
#define CPG 8          /* 每组输出通道 */
#define NB CE_NBLOCK

static inline int popcnt64(uint64_t x) {
#if defined(__GNUC__) || defined(__clang__)
    return __builtin_popcountll(x);
#else
    int c = 0;
    while (x) { x &= x - 1; ++c; }
    return c;
#endif
}

/* ---------------------------------------------------------------- per-layer trace of the last call
 * T_val[id][ch][bin] (double); T_nch[id] = channels recorded for tensor id in the last call (0 = not recorded).
 * Single-threaded use (xsim / verilator call the model from one thread). */
static double T_val[CE_TR_NID][64][NF];
static int    T_nch[CE_TR_NID];
static int    T_seq = 0;
static inline void tr_begin(void) { memset(T_nch, 0, sizeof(T_nch)); ++T_seq; }
static inline void tr_put(int id, int c, int n, double v) { T_val[id][c][n] = v; }
static inline void tr_dim(int id, int nch) { T_nch[id] = nch; }
template <typename T> static void tr_mat(int id, const T *m /* [nch][NF] */, int nch) {
    for (int c = 0; c < nch; ++c) for (int n = 0; n < NF; ++n) T_val[id][c][n] = (double)m[(size_t)c * NF + n];
    T_nch[id] = nch;
}

extern "C" int ce_trace_get(int id, int ch, double v[64]) {
    if (id < 0 || id >= CE_TR_NID || T_nch[id] == 0 || ch < 0 || ch >= T_nch[id]) {
        for (int n = 0; n < NF; ++n) v[n] = 0.0;
        return (id < 0 || id >= CE_TR_NID) ? -1 : T_nch[id];
    }
    for (int n = 0; n < NF; ++n) v[n] = T_val[id][ch][n];
    return T_nch[id];
}
extern "C" int ce_trace_seq(void) { return T_seq; }

/* ---------------------------------------------------------------- 折叠后的参数表 (首次调用时填充) */
struct Folded {
    int ready;
    real_t stem_w[CH][4][5], stem_b[CH];
    real_t rs1_beta[NB][CH], rs2_beta[NB][CH];
    real_t c1_alpha[NB][G][CPG], c2_alpha[NB][G][CPG];
    real_t bn1_a[NB][CH], bn1_b[NB][CH], bn2_a[NB][CH], bn2_b[NB][CH];   /* y = x*a + b (PyTorch 推理期 batch_norm 同样先折成 alpha/beta) */
    real_t act1_gamma[NB][CH], act1_zeta[NB][CH], act1_slope[NB][CH];
    real_t acto_gamma[NB][CH], acto_zeta[NB][CH], acto_slope[NB][CH];
    real_t bnout_a[CH], bnout_b[CH];
    real_t head_w[2][CH + 2][5], head_b[2];
    real_t mu, gate_s;
    int sign[NF];
};
static Folded P;

static void fold_bn(const double *w, const double *b, const double *mean, const double *var, real_t *a_out, real_t *b_out) {
    for (int c = 0; c < CH; ++c) {
        real_t invstd = (real_t)1 / (real_t)sqrt((real_t)var[c] + (real_t)CE_BN_EPS);
        real_t a = invstd * (real_t)w[c];
        a_out[c] = a;
        b_out[c] = (real_t)b[c] - (real_t)mean[c] * a;
    }
}

static void init_once(void) {
    if (P.ready) return;
    for (int o = 0; o < CH; ++o) {
        P.stem_b[o] = (real_t)CE_STEM_B[o];
        for (int c = 0; c < 4; ++c) for (int t = 0; t < 5; ++t) P.stem_w[o][c][t] = (real_t)CE_STEM_W[o][c][t];
    }
    for (int b = 0; b < NB; ++b) {
        for (int c = 0; c < CH; ++c) {
            P.rs1_beta[b][c] = (real_t)CE_RS1_BETA[b][c]; P.rs2_beta[b][c] = (real_t)CE_RS2_BETA[b][c];
            P.act1_gamma[b][c] = (real_t)CE_ACT1_GAMMA[b][c]; P.act1_zeta[b][c] = (real_t)CE_ACT1_ZETA[b][c]; P.act1_slope[b][c] = (real_t)CE_ACT1_SLOPE[b][c];
            P.acto_gamma[b][c] = (real_t)CE_ACTO_GAMMA[b][c]; P.acto_zeta[b][c] = (real_t)CE_ACTO_ZETA[b][c]; P.acto_slope[b][c] = (real_t)CE_ACTO_SLOPE[b][c];
        }
        for (int g = 0; g < G; ++g) for (int o = 0; o < CPG; ++o) {
            P.c1_alpha[b][g][o] = (real_t)CE_C1_ALPHA[b][g][o]; P.c2_alpha[b][g][o] = (real_t)CE_C2_ALPHA[b][g][o];
        }
        fold_bn(CE_BN1_WEIGHT[b], CE_BN1_BIAS[b], CE_BN1_RUNNING_MEAN[b], CE_BN1_RUNNING_VAR[b], P.bn1_a[b], P.bn1_b[b]);
        fold_bn(CE_BN2_WEIGHT[b], CE_BN2_BIAS[b], CE_BN2_RUNNING_MEAN[b], CE_BN2_RUNNING_VAR[b], P.bn2_a[b], P.bn2_b[b]);
    }
    fold_bn(CE_BNOUT_WEIGHT, CE_BNOUT_BIAS, CE_BNOUT_RUNNING_MEAN, CE_BNOUT_RUNNING_VAR, P.bnout_a, P.bnout_b);
    for (int o = 0; o < 2; ++o) {
        P.head_b[o] = (real_t)CE_HEAD_B[o];
        for (int c = 0; c < CH + 2; ++c) for (int t = 0; t < 5; ++t) P.head_w[o][c][t] = (real_t)CE_HEAD_W[o][c][t];
    }
    P.mu = (real_t)CE_MU;
    {   /* softplus(s_raw) + 0.1, torch 默认 beta=1, threshold=20 */
        real_t s = (real_t)CE_S_RAW;
        real_t sp = (s > (real_t)20) ? s : (real_t)log1p(exp((double)s));
        P.gate_s = sp + (real_t)0.1;
    }
    for (int k = 0; k < NF; ++k) P.sign[k] = CE_TONE_MASK[k] ? CE_LTS_SIGN[k] : 0;
    P.ready = 1;
}

/* ---------------------------------------------------------------- 基本算子 */
static inline real_t prelu(real_t v, real_t slope) { return v > (real_t)0 ? v : slope * v; }   /* F.prelu: x>0 ? x : w*x */

/* 圆周卷积 k=5 (stem / head): y[o][n] = b + sum_c sum_t w[o][c][t] x[c][(n+t-2) mod 64] */
static void conv5_circular(const real_t *x, int cin, const real_t *w /*[cout][cin][5]*/, const real_t *bias, int cout, real_t *y) {
    for (int o = 0; o < cout; ++o) {
        for (int n = 0; n < NF; ++n) {
            real_t acc = bias[o];
            for (int c = 0; c < cin; ++c) {
                const real_t *wc = w + ((size_t)o * cin + c) * 5;
                const real_t *xc = x + (size_t)c * NF;
                for (int t = 0; t < 5; ++t) acc += wc[t] * xc[(n + t - 2 + NF) % NF];
            }
            y[(size_t)o * NF + n] = acc;
        }
    }
}

/* RSign: 位图 A[n] bit c = (x[c][n] - beta[c] >= 0)  —— BinarizeSTE: where(x>=0, +1, -1) */
static void rsign_bits(const real_t *x, const real_t *beta, uint64_t *A) {
    for (int n = 0; n < NF; ++n) {
        uint64_t bits = 0;
        for (int c = 0; c < CH; ++c) if (x[(size_t)c * NF + n] - beta[c] >= (real_t)0) bits |= ((uint64_t)1 << c);
        A[n] = bits;
    }
}

/* 混合膨胀二值卷积: 8 组, 组 g 膨胀 d_g, 输出通道 8g+o; 圆周填充 => 音 (n + (t-1)d) mod 64 */
static void bin_conv(const uint64_t *A, const uint64_t (*W)[CPG][3], const real_t (*alpha)[CPG], const int *dils, real_t *y,
                     int *Pout /* [CH][NF] integer sums for the trace, may be NULL */) {
    for (int g = 0; g < G; ++g) {
        int d = dils[g];
        for (int o = 0; o < CPG; ++o) {
            const uint64_t w0 = W[g][o][0], w1 = W[g][o][1], w2 = W[g][o][2];
            real_t *yo = y + (size_t)(g * CPG + o) * NF;
            for (int n = 0; n < NF; ++n) {
                int nm = (n - d + NF) % NF, np_ = (n + d) % NF;
                int acc = (CH - 2 * popcnt64(w0 ^ A[nm])) + (CH - 2 * popcnt64(w1 ^ A[n])) + (CH - 2 * popcnt64(w2 ^ A[np_]));
                yo[n] = alpha[g][o] * (real_t)acc;
                if (Pout) Pout[(size_t)(g * CPG + o) * NF + n] = acc;
            }
        }
    }
}

static void bn_apply(real_t *x, const real_t *a, const real_t *b) {
    for (int c = 0; c < CH; ++c) for (int n = 0; n < NF; ++n) x[(size_t)c * NF + n] = x[(size_t)c * NF + n] * a[c] + b[c];
}

static void rprelu_apply(real_t *x, const real_t *gamma, const real_t *zeta, const real_t *slope) {
    for (int c = 0; c < CH; ++c) for (int n = 0; n < NF; ++n) {
        real_t v = x[(size_t)c * NF + n] - gamma[c];
        x[(size_t)c * NF + n] = prelu(v, slope[c]) + zeta[c];
    }
}

/* ---------------------------------------------------------------- 估计器 (在归一化后的 x 上, 与 PyTorch 同序) */
static real_t noise_feat_db(const real_t x[4][NF], real_t *D_out) {
    real_t r;
    real_t D;
#if CE_NOISE_MODE == 2
    real_t P1 = 0, P2 = 0, Cr = 0, Ci = 0;
    for (int k = 0; k < NF; ++k) if (CE_TONE_MASK[k]) {
        real_t a = x[0][k], b = x[1][k], c = x[2][k], d = x[3][k];
        P1 += a * a + b * b; P2 += c * c + d * d;
        Cr += a * c + b * d;            /* H1 * conj(H2) */
        Ci += b * c - a * d;
    }
    real_t Pt = P1 + P2;
    real_t Cabs = (real_t)sqrt((double)(Cr * Cr + Ci * Ci));
    D = Pt - (real_t)2 * Cabs; if (D < (real_t)1e-9) D = (real_t)1e-9;
    r = (real_t)2 * Cabs / D;
#else
    real_t Si = 0, Sq = 0, Ps = 0;
    for (int k = 0; k < NF; ++k) if (CE_TONE_MASK[k]) {
        real_t dr = x[0][k] - x[2][k], di = x[1][k] - x[3][k];
        Si += dr * dr; Sq += di * di;
        real_t hr = (x[0][k] + x[2][k]) * (real_t)0.5, hi = (x[1][k] + x[3][k]) * (real_t)0.5;
        Ps += hr * hr + hi * hi;
    }
#if CE_NOISE_MODE == 0
    D = (Si > Sq ? Si : Sq) + (Si < Sq ? Si : Sq) / (real_t)4;
#else
    D = Si + Sq;
#endif
    { real_t Dc = D < (real_t)1e-9 ? (real_t)1e-9 : D; r = Ps / Dc; }
#endif
    if (r < (real_t)1e-3) r = (real_t)1e-3;
    if (r > (real_t)1e6) r = (real_t)1e6;
    *D_out = D;
    return (real_t)10 * (real_t)log10((double)r);
}

/* ================================================================================================================
 * CE_MODE_FIXED (2): fixed-point network = bit-exact golden model of the RTL core (ce_core_rtl.v, MODE 1)
 * ----------------------------------------------------------------------------------------------------------------
 * Parameters: the integers of bnn_params/ *.mem (ce_core_params_fx.h, generated from the .mem files by mem2hdr.py),
 * decoded like the RTL (two's complement fields). Formats: beta / gamma / zeta / biases Q.10, slope Q.11,
 * scale Q.16 (20 bit), stem / head weights Q.12, estimator constants Q.48 (bnn_snr.mem).
 * Integer semantics (rnd(v, s) = floor((v + 2^(s-1)) / 2^s), sat_w = clamp to w-bit two's complement,
 * H = LTS sign * y (0 on unlit bins), lit = the 52 used bins):
 *   estimator   ce_snr_pc of the RTL, integer port (snrmodel.py): noise_est, snr_hat_q4, g_q15 (= the C++ double
 *               path in every tested case, exact by construction here)
 *   rms         X = sum_lit |H1 + H2|^2 (= 208 rms^2), rms_q = isqrt(floor(X 2^28 / 13)) = floor(2^16 rms)
 *   reciprocal  R = floor(2^56 / rms_q) (0 if rms_q = 0), < 2^44
 *   x           x[c][n] = sat_XW(rnd(H_c[n] R, 28))                           Q.12 (XW = 18 bit)
 *   base        bs[j][n] = x[j][n] + x[j+2][n]                                   Q.13 (= 2 base)
 *   stem        r[o][n] = sat_AW(rnd((b_o << 14) + sum_c,t w[o][c][t] x[c][n+t-2], 24 - FA))        Q.FA
 *   RSign L     bit c of A[n] = in[c][n] >= (beta[L][c] << (FA - 10))    (in = r for even L, h for odd L)
 *   conv L      P[o][n] = sum_t (64 - 2 popcount(W[L][o][t] ^ A[(n + (t-1) d) mod 64]))
 *   affine L    z = rnd(scale P + (bias << 6), 16 - FA)                                               Q.FA
 *   RPReLU L    v = u - (gamma << (FA - 10)), y = v > 0 ? v : rnd(slope v, 11), out = sat_AW(y + (zeta << (FA - 10)))
 *               even L: u = z, h = out;  odd L: u = s = sat_AW(r + z) (residual), r = out
 *   bn_out      f[c][n] = sat_FW(rnd(scale14 r + (bias14 << (6 + FA)), 4 + FA))                     Q.12
 *   g * base    gb[j][n] = rnd(g_q15 bs[j][n], 16)                                                    Q.12
 *   head        delta[o][n] = sat_DW(rnd((hb_o << 14) + sum_c<66,t hw[o][c][t] in[c][n+t-2], 12))  Q.12
 *   out         out[j][n] = rnd((bs << 14) + (32768 - g_q15) delta, 11)                               Q.16
 *   h           h[j][n] = lit ? sat16(round_half_even(out rms_q / 2^32)) : 0                       y scale
 * Tap indices are circular (mod 64). FA = CE_FX_ACT (activation fraction bits), widths CE_FW_*.
 * The RTL (ce_core_rtl_defs.vh CE_FX_* / CE_FW_*) must use the same values.
 * ================================================================================================================ */
#ifndef CE_PARAMS_FX_H
#define CE_PARAMS_FX_H "ce_core_params_fx.h"   /* generated by mem2hdr.py from bnn_params (other sets: -DCE_PARAMS_FX_H) */
#endif
#include CE_PARAMS_FX_H

#ifndef CE_FX_ACT
#define CE_FX_ACT 10          /* activation fraction bits: stem, affine, RPReLU, residual stream */
#endif
#ifndef CE_FW_ACT
#define CE_FW_ACT 24          /* activation word width */
#endif
#ifndef CE_FW_X
#define CE_FW_X 18            /* x word width (Q.12) */
#endif
#ifndef CE_FW_BNO
#define CE_FW_BNO 20          /* bn_out word width (Q.12) */
#endif
#ifndef CE_FW_HEAD
#define CE_FW_HEAD 20         /* head output (delta) word width (Q.12) */
#endif

namespace fx {

static inline int64_t sx(uint64_t v, int w) {                      /* sign-extend a w-bit field */
    uint64_t m = (w >= 64) ? ~0ULL : ((1ULL << w) - 1);
    v &= m;
    if (w < 64 && (v >> (w - 1)) & 1) return (int64_t)(v | ~m);
    return (int64_t)v;
}
static inline int64_t fdiv2(int64_t v, int s) {                    /* floor(v / 2^s), s >= 0, portable */
    if (s <= 0) return v;
    return (v >= 0) ? (v >> s) : -(((-v) - 1) >> s) - 1;
}
static inline int64_t rnd(int64_t v, int s) { return (s <= 0) ? v : fdiv2(v + ((int64_t)1 << (s - 1)), s); }
static inline int64_t sat(int64_t v, int w) {
    int64_t hi = ((int64_t)1 << (w - 1)) - 1, lo = -((int64_t)1 << (w - 1));
    return v > hi ? hi : (v < lo ? lo : v);
}
static inline int64_t rhe(int64_t v, int s) {                      /* round half to even of v / 2^s */
    int64_t q = fdiv2(v, s);
    int64_t r = v - q * ((int64_t)1 << s);                                      /* 0 <= r < 2^s */
    int64_t h = (int64_t)1 << (s - 1);
    if (r > h || (r == h && (q & 1))) ++q;
    return q;
}

#ifdef CE_FX_STATS
#include <stdio.h>
static int64_t ST_max[16]; static long ST_sat[16];
static const char *ST_nm[16] = {"x", "bs", "stem", "z", "s(res)", "act", "f", "gb", "delta", "out", "hout", "stem_acc", "head_acc", "R", "rms_q", "slope*v"};
static inline int64_t st(int i, int64_t v) { int64_t a = v < 0 ? -v : v; if (a > ST_max[i]) ST_max[i] = a; return v; }
static inline int64_t stsat(int i, int64_t v, int w) { int64_t r = sat(v, w); if (r != v) ++ST_sat[i]; st(i, v); return r; }
struct StPrint { ~StPrint() { for (int i = 0; i < 16; ++i) fprintf(stderr, "%-9s max|v| %20lld (%5.1f bit)  saturated %ld\n", ST_nm[i], (long long)ST_max[i], ST_max[i] ? log2((double)ST_max[i]) + 1 : 0.0, ST_sat[i]); } };
static StPrint st_print_;
#define ST(i, v) st(i, v)
#define SAT(i, v, w) stsat(i, v, w)
#else
#define ST(i, v) (v)
#define SAT(i, v, w) sat(v, w)
#endif
static inline int msb64(uint64_t v) { int e = -1; while (v) { v >>= 1; ++e; } return e; }

/* parameter fields (ce_core_rtl.v p_* functions) */
static inline int64_t beta(int L, int c)  { return sx(CEF_RS[L * 64 + c], 16); }
static inline int64_t gamma(int L, int c) { return sx(CEF_ACT[L * 64 + c] >> 32, 16); }
static inline int64_t zeta(int L, int c)  { return sx(CEF_ACT[L * 64 + c] >> 16, 16); }
static inline int64_t slope(int L, int c) { return sx(CEF_ACT[L * 64 + c], 16); }
static inline int64_t scale(int L, int c) { return sx(CEF_AFF[L * 64 + c] >> 16, 20); }
static inline int64_t bias(int L, int c)  { return sx(CEF_AFF[L * 64 + c], 16); }
static inline int64_t fp(int a)           { return sx(CEF_FP[a], 16); }
static inline int64_t snrc(int a)         { return sx(CEF_SNR[a], 60); }
static inline int dil(int L, int o) { return (L % 2 == 0) ? CE_DILS_C1[o / 8] : CE_DILS_C2[o / 8]; }

/* ---- pc SNR estimator + gate: integer port of ce_snr_pc (formats of ce_core_rtl_defs.vh / snrmodel.py) ---- */
struct Snr { uint32_t ne; int32_t sq4, gq; int64_t snr_fx, g_fx, ne_fx; int ne_frac; int64_t X; };

static void estimator(const int64_t H[4][64], Snr *o) {
    const int NS = 56, FL = 48, NL = 40, FS = 48, FW = 48, NE = 42, NI = 4;
    int64_t P = 0, Cr = 0, Ci = 0;
    for (int k = 0; k < 64; ++k) {
        int64_t a = H[0][k], b = H[1][k], c = H[2][k], d = H[3][k];
        P += a * a + b * b + c * c + d * d; Cr += a * c + b * d; Ci += b * c - a * d;
    }
    int64_t X = P + 2 * Cr;
    unsigned __int128 Q = (unsigned __int128)((__int128)Cr * Cr) + (unsigned __int128)((__int128)Ci * Ci);
    int k = (NS - 1) - (P > 0 ? msb64((uint64_t)P) : 0);
    uint64_t Pn = (uint64_t)P << k;
    /* S_n = isqrt(Q 4^k) by restoring iterations (NS - 1 result bits), roots after every iteration */
    unsigned __int128 Rd = Q << (2 * k), rem = 0;
    uint64_t root = 0, roots[64];
    for (int it = 0; it < NS - 1; ++it) {
        rem = (rem << 2) | ((Rd >> (2 * (NS - 2 - it))) & 3);
        unsigned __int128 trial = ((unsigned __int128)root << 2) | 1;
        if (rem >= trial) { rem -= trial; root = (root << 1) | 1; } else root <<= 1;
        roots[it] = root;
    }
    uint64_t Sn = root;
    int64_t Dn = (int64_t)Pn - 2 * (int64_t)Sn;
    uint64_t f4S = roots[NS - k];
    int64_t ne_raw = P - (int64_t)((f4S + 1) >> 1);
    int64_t ne_cl = (X > 104000000000LL ? 1 : 0) + (X >= 312000000000LL ? 1 : 0);
    int64_t ne = ne_raw > ne_cl ? ne_raw : ne_cl;
    if (ne > 0xFFFFFFFFLL) ne = 0xFFFFFFFFLL;
    /* snr = 10 log10(2 S_n / D_n): shift-and-add logarithms with dB tables, clip [-30, 60] */
    int64_t KDB = snrc(0), MU = snrc(0x40), TLN2 = snrc(0x41);
    int ea = 0, eb = 0; uint64_t xa = 0, xb = 0;
    if (Sn > 0) { uint64_t v = 2 * Sn; ea = msb64(v); xa = (v << (NS - 1 - ea)) >> (NS - 1 - FL); }
    if (Dn > 0) { uint64_t v = (uint64_t)Dn; eb = msb64(v); xb = (v << (NS - 1 - eb)) >> (NS - 1 - FL); }
    int64_t acc = (int64_t)(ea - eb) * KDB;
    const uint64_t two = (uint64_t)2 << FL;
    for (int i = 1; i <= NL; ++i) {
        uint64_t ta = xa + (xa >> i), tb = xb + (xb >> i);
        int da = ta < two, db = tb < two;
        if (da) xa = ta;
        if (db) xb = tb;
        acc -= (int64_t)(da - db) * snrc(i);
    }
    const int64_t SLO = -((int64_t)30 << FS), SHI = (int64_t)60 << FS;
    int64_t snr = (Sn == 0) ? SLO : (Dn == 0) ? SHI : (acc < SLO ? SLO : (acc > SHI ? SHI : acc));
    int64_t sq4 = fdiv2(snr + ((int64_t)1 << (FS - 5)), FS - 4);
    /* gate: g = 1/(1 + 2^t), t = (mu - snr)/TLN2, |t| = n + f, w = 2^-(n+1) 2^(1-f), h = 1/(1+w) */
    int64_t yv = MU - snr, am = yv < 0 ? -yv : yv;
    int sat_ = am >= (TLN2 << NI);
    int n = 0;
    for (int j = NI - 1; j >= 0; --j) if (am >= (TLN2 << j)) { am -= TLN2 << j; n |= 1 << j; }
    int64_t y1 = TLN2 - am;
    uint64_t x = (uint64_t)1 << FW;
    for (int i = 1; i <= NE; ++i) { int64_t te = snrc(0x48 + i); if (y1 >= te) { y1 -= te; x += x >> i; } }
    uint64_t w = sat_ ? 0 : (x >> (n + 1));
    uint64_t den = ((uint64_t)1 << FW) + w, Rr = (uint64_t)1 << (FW - 1), q = 0;
    for (int j = 0; j < 17; ++j) { Rr <<= 1; if (Rr >= den) { Rr -= den; q = (q << 1) | 1; } else q <<= 1; }
    int64_t r = (int64_t)((q + 1) >> 1);
    o->ne = (uint32_t)ne; o->sq4 = (int32_t)sq4; o->gq = (int32_t)(yv <= 0 ? r : 32768 - r);
    o->snr_fx = snr; o->g_fx = (yv <= 0) ? (int64_t)q : 65536 - (int64_t)q;
    o->ne_fx = Dn >> 1; o->ne_frac = k - 1; o->X = X;
}

static inline uint64_t isqrt_u64(uint64_t v) {                     /* floor(sqrt(v)) */
    uint64_t rem = 0, root = 0;
    for (int it = 31; it >= 0; --it) {
        rem = (rem << 2) | ((v >> (2 * it)) & 3);
        uint64_t trial = (root << 2) | 1;
        if (rem >= trial) { rem -= trial; root = (root << 1) | 1; } else root <<= 1;
    }
    return root;
}

/* fixed-point network; H[4][64] (0 on unlit bins); h out (int16 values); scalars via the estimator */
static int run(const int64_t H[4][64], double h_i[64], double h_q[64], double *ne_o, double *snr_o, double *g_o,
               double *rms_o) {
    const int FA = CE_FX_ACT, AW = CE_FW_ACT;
    Snr S;
    estimator(H, &S);
    tr_put(CE_TR_SCAL, CE_SC_SNR, 0, (double)S.snr_fx / 281474976710656.0);        /* 2^48 */
    tr_put(CE_TR_SCAL, CE_SC_NE, 0, ldexp((double)S.ne_fx, -S.ne_frac));
    tr_put(CE_TR_SCAL, CE_SC_G, 0, (double)S.g_fx / 65536.0);
    /* rms, reciprocal, x, base */
    int64_t X = 0;
    for (int k = 0; k < 64; ++k) {
        int64_t sr = H[0][k] + H[2][k], si = H[1][k] + H[3][k];
        X += sr * sr + si * si;
    }
    uint64_t Qv = (uint64_t)(((unsigned __int128)(uint64_t)X << 28) / 13);
    int64_t rms_q = (int64_t)isqrt_u64(Qv);
    int64_t R = ST(13, rms_q ? (int64_t)(((uint64_t)1 << 56) / (uint64_t)rms_q) : 0); ST(14, rms_q);
    tr_put(CE_TR_SCAL, CE_SC_RMS, 0, (double)rms_q / 65536.0);
    tr_dim(CE_TR_SCAL, CE_SC_N);
    static int64_t x[4][64], bs[2][64], r[64][64], hb[64][64], z[64][64], f[64][64], gb[2][64], dl[2][64];
    static int Pn[64][64];
    for (int c = 0; c < 4; ++c) for (int n = 0; n < 64; ++n) {
        x[c][n] = SAT(0, rnd(H[c][n] * R, 28), CE_FW_X);
        tr_put(CE_TR_X, c, n, (double)x[c][n] / 4096.0);
    }
    tr_dim(CE_TR_X, 4);
    for (int j = 0; j < 2; ++j) for (int n = 0; n < 64; ++n) {
        bs[j][n] = ST(1, x[j][n] + x[j + 2][n]);
        tr_put(CE_TR_BASE, j, n, (double)bs[j][n] / 8192.0);
    }
    tr_dim(CE_TR_BASE, 2);
    const double sA = ldexp(1.0, -FA);
    /* stem */
    for (int o = 0; o < 64; ++o) for (int n = 0; n < 64; ++n) {
        int64_t acc = fp(1280 + o) * ((int64_t)1 << 14);
        for (int c = 0; c < 4; ++c) for (int t = 0; t < 5; ++t) acc += fp((o * 4 + c) * 5 + t) * x[c][(n + t + 62) & 63];
        r[o][n] = SAT(2, rnd(ST(11, acc), 24 - FA), AW);
        tr_put(CE_TR_STEM, o, n, r[o][n] * sA);
    }
    tr_dim(CE_TR_STEM, 64);
    /* 14 binary layers */
    uint64_t A[64];
    for (int L = 0; L < 14; ++L) {
        const int64_t (*in)[64] = (L % 2 == 0) ? r : hb;
        for (int n = 0; n < 64; ++n) {
            uint64_t bits = 0;
            for (int c = 0; c < 64; ++c) {
                int64_t m = in[c][n] - beta(L, c) * ((int64_t)1 << (FA - 10));
                if (m >= 0) bits |= (uint64_t)1 << c;
                tr_put(CE_TR_RS + L, c, n, m * sA);
            }
            A[n] = bits;
        }
        tr_dim(CE_TR_RS + L, 64);
        for (int o = 0; o < 64; ++o) {
            const int d = dil(L, o);
            for (int n = 0; n < 64; ++n) {
                int p = 0;
                for (int t = 0; t < 3; ++t) p += 64 - 2 * popcnt64(CEF_W[(L * 64 + o) * 3 + t] ^ A[(n + (t - 1) * d + 64) & 63]);
                Pn[o][n] = p;
                z[o][n] = ST(3, rnd(scale(L, o) * p + bias(L, o) * 64, 16 - FA));
            }
        }
        tr_mat(CE_TR_POP + L, &Pn[0][0], 64);
        for (int o = 0; o < 64; ++o) for (int n = 0; n < 64; ++n) tr_put(CE_TR_AFF + L, o, n, z[o][n] * sA);
        tr_dim(CE_TR_AFF + L, 64);
        for (int o = 0; o < 64; ++o) for (int n = 0; n < 64; ++n) {
            int64_t u = z[o][n];
            if (L % 2 == 1) { u = SAT(4, r[o][n] + z[o][n], AW); tr_put(CE_TR_RES + L / 2, o, n, u * sA); }
            int64_t v = u - gamma(L, o) * ((int64_t)1 << (FA - 10));
            int64_t y = v > 0 ? v : rnd(ST(15, slope(L, o) * v), 11);
            int64_t a = SAT(5, y + zeta(L, o) * ((int64_t)1 << (FA - 10)), AW);
            if (L % 2 == 0) hb[o][n] = a; else r[o][n] = a;
            tr_put(CE_TR_ACT + L, o, n, a * sA);
        }
        if (L % 2 == 1) tr_dim(CE_TR_RES + L / 2, 64);
        tr_dim(CE_TR_ACT + L, 64);
    }
    /* bn_out, g * base, head */
    for (int c = 0; c < 64; ++c) for (int n = 0; n < 64; ++n) {
        f[c][n] = SAT(6, rnd(scale(14, c) * r[c][n] + bias(14, c) * ((int64_t)1 << (6 + FA)), 4 + FA), CE_FW_BNO);
        tr_put(CE_TR_BNOUT, c, n, (double)f[c][n] / 4096.0);
    }
    tr_dim(CE_TR_BNOUT, 64);
    const int64_t gq = S.gq;
    for (int j = 0; j < 2; ++j) for (int n = 0; n < 64; ++n) gb[j][n] = ST(7, rnd(gq * bs[j][n], 16));
    for (int o = 0; o < 2; ++o) for (int n = 0; n < 64; ++n) {
        int64_t acc = fp(2004 + o) * ((int64_t)1 << 14);
        for (int t = 0; t < 5; ++t) {
            const int m = (n + t + 62) & 63;
            for (int c = 0; c < 64; ++c) acc += fp(1344 + (o * 66 + c) * 5 + t) * f[c][m];
            for (int j = 0; j < 2; ++j) acc += fp(1344 + (o * 66 + 64 + j) * 5 + t) * gb[j][m];
        }
        dl[o][n] = SAT(8, rnd(ST(12, acc), 12), CE_FW_HEAD);
        tr_put(CE_TR_DELTA, o, n, (double)dl[o][n] / 4096.0);
    }
    tr_dim(CE_TR_DELTA, 2);
    /* out = base + (1 - g) delta, h = out * rms */
    for (int j = 0; j < 2; ++j) for (int n = 0; n < 64; ++n) {
        int64_t oq = ST(9, rnd(bs[j][n] * ((int64_t)1 << 14) + (32768 - gq) * dl[j][n], 11));
        int64_t hv = 0;
        double hr = 0.0;
        if (CE_TONE_MASK[n]) { hv = SAT(10, rhe(oq * rms_q, 32), 16); hr = ldexp((double)(oq * rms_q), -32); }
        (j == 0 ? h_i : h_q)[n] = (double)hv;
        tr_put(CE_TR_OUT, j, n, (double)oq / 65536.0);
        tr_put(CE_TR_HOUT, j, n, hr);
    }
    tr_dim(CE_TR_OUT, 2); tr_dim(CE_TR_HOUT, 2);
    if (ne_o) *ne_o = (double)S.ne;
    if (snr_o) *snr_o = (double)S.sq4 / 16.0;
    if (g_o) *g_o = (double)S.gq / 32768.0;
    if (rms_o) *rms_o = (double)rms_q / 65536.0;
    return 0;
}

}  /* namespace fx */

/* parameter words of the fixed-point model (checker: compare with the .mem files the RTL loads)
 * kind 0 W, 1 RS, 2 ACT, 3 AFF, 4 FP, 5 SNR; returns the word (unsigned field) or all ones for a bad index;
 * ce_param_sum(kind) = sum of the words mod 2^64 */
extern "C" uint64_t ce_param_word(int kind, int addr) {
    switch (kind) {
    case 0: return (addr >= 0 && addr < CEF_N_W)   ? CEF_W[addr]   : ~0ULL;
    case 1: return (addr >= 0 && addr < CEF_N_RS)  ? CEF_RS[addr]  : ~0ULL;
    case 2: return (addr >= 0 && addr < CEF_N_ACT) ? CEF_ACT[addr] : ~0ULL;
    case 3: return (addr >= 0 && addr < CEF_N_AFF) ? CEF_AFF[addr] : ~0ULL;
    case 4: return (addr >= 0 && addr < CEF_N_FP)  ? CEF_FP[addr]  : ~0ULL;
    case 5: return (addr >= 0 && addr < CEF_N_SNR) ? CEF_SNR[addr] : ~0ULL;
    default: return ~0ULL;
    }
}
extern "C" uint64_t ce_param_sum(int kind) {
    switch (kind) {
    case 0: return CEF_SUM_W; case 1: return CEF_SUM_RS; case 2: return CEF_SUM_ACT;
    case 3: return CEF_SUM_AFF; case 4: return CEF_SUM_FP; case 5: return CEF_SUM_SNR;
    default: return 0;
    }
}
/* fixed-point formats of this build: FA | AW << 8 | XW << 16 | BNO width << 24 | HEAD width << 32 */
extern "C" uint64_t ce_fx_format(void) {
    return (uint64_t)CE_FX_ACT | ((uint64_t)CE_FW_ACT << 8) | ((uint64_t)CE_FW_X << 16) | ((uint64_t)CE_FW_BNO << 24) |
           ((uint64_t)CE_FW_HEAD << 32);
}

/* ---------------------------------------------------------------- 主入口 */
extern "C" int ce_core_run_real(const int16_t y1_i[64], const int16_t y1_q[64],
                                const int16_t y2_i[64], const int16_t y2_q[64],
                                double h_i[64], double h_q[64],
                                double *noise_est, double *snr_feat_db, double *g_out, double *rms_out, int mode) {
    init_once();
    if (mode != CE_MODE_LS && mode != CE_MODE_FLOAT && mode != CE_MODE_FIXED && mode != CE_MODE_LS_SMOOTH) return -2;
    tr_begin();
    if (mode == CE_MODE_FIXED) {
        int64_t H[4][64];
        for (int k = 0; k < NF; ++k) {
            const int s = P.sign[k];
            H[0][k] = (int64_t)y1_i[k] * s; H[1][k] = (int64_t)y1_q[k] * s;
            H[2][k] = (int64_t)y2_i[k] * s; H[3][k] = (int64_t)y2_q[k] * s;
            tr_put(CE_TR_YIN, 0, k, y1_i[k]); tr_put(CE_TR_YIN, 1, k, y1_q[k]); tr_put(CE_TR_YIN, 2, k, y2_i[k]); tr_put(CE_TR_YIN, 3, k, y2_q[k]);
            for (int c = 0; c < 4; ++c) tr_put(CE_TR_HSGN, c, k, (double)H[c][k]);
        }
        tr_dim(CE_TR_YIN, 4); tr_dim(CE_TR_HSGN, 4);
        return fx::run(H, h_i, h_q, noise_est, snr_feat_db, g_out, rms_out);
    }

    /* 前处理: H = y·sign, 非有效音 0; rms 归一 (与 load_v3_pair 相同) */
    real_t H1r[NF], H1i[NF], H2r[NF], H2i[NF];
    real_t psum = 0;
    for (int k = 0; k < NF; ++k) {
        real_t s = (real_t)P.sign[k];
        H1r[k] = (real_t)y1_i[k] * s; H1i[k] = (real_t)y1_q[k] * s;
        H2r[k] = (real_t)y2_i[k] * s; H2i[k] = (real_t)y2_q[k] * s;
        if (CE_TONE_MASK[k]) {
            real_t ar = (real_t)0.5 * (H1r[k] + H2r[k]), ai = (real_t)0.5 * (H1i[k] + H2i[k]);
            psum += ar * ar + ai * ai;
        }
        tr_put(CE_TR_YIN, 0, k, y1_i[k]); tr_put(CE_TR_YIN, 1, k, y1_q[k]); tr_put(CE_TR_YIN, 2, k, y2_i[k]); tr_put(CE_TR_YIN, 3, k, y2_q[k]);
        tr_put(CE_TR_HSGN, 0, k, H1r[k]); tr_put(CE_TR_HSGN, 1, k, H1i[k]); tr_put(CE_TR_HSGN, 2, k, H2r[k]); tr_put(CE_TR_HSGN, 3, k, H2i[k]);
    }
    tr_dim(CE_TR_YIN, 4); tr_dim(CE_TR_HSGN, 4);
    real_t rms = (real_t)sqrt((double)(psum / (real_t)52));
    if (rms < (real_t)1e-6) rms = (real_t)1e-6;
    real_t x[4][NF];
    for (int k = 0; k < NF; ++k) { x[0][k] = H1r[k] / rms; x[1][k] = H1i[k] / rms; x[2][k] = H2r[k] / rms; x[3][k] = H2i[k] / rms; }
    tr_mat(CE_TR_X, &x[0][0], 4);

    real_t D;
    real_t snr = noise_feat_db(x, &D);
    real_t z = (snr - P.mu) / P.gate_s;
    real_t g = (real_t)1 / ((real_t)1 + (real_t)exp(-(double)z));
    if (noise_est) *noise_est = (double)(D * rms * rms);       /* 回到 y^2 标度 */
    if (snr_feat_db) *snr_feat_db = (double)snr;
    if (g_out) *g_out = (double)g;
    if (rms_out) *rms_out = (double)rms;
    tr_put(CE_TR_SCAL, CE_SC_RMS, 0, rms); tr_put(CE_TR_SCAL, CE_SC_SNR, 0, snr); tr_put(CE_TR_SCAL, CE_SC_G, 0, g);
    tr_put(CE_TR_SCAL, CE_SC_D, 0, D); tr_put(CE_TR_SCAL, CE_SC_NE, 0, (double)(D * rms * rms)); tr_put(CE_TR_SCAL, CE_SC_Z, 0, z);
    tr_dim(CE_TR_SCAL, CE_SC_N);

    real_t base[2][NF];
    for (int k = 0; k < NF; ++k) { base[0][k] = (x[0][k] + x[2][k]) * (real_t)0.5; base[1][k] = (x[1][k] + x[3][k]) * (real_t)0.5; }
    tr_mat(CE_TR_BASE, &base[0][0], 2);

    if (mode == CE_MODE_LS) {
        /* exact integer average (H1+H2)/2; sat16(nearbyint()) in ce_core_run = round half to even + int16 saturation */
        for (int k = 0; k < NF; ++k) {
            h_i[k] = CE_TONE_MASK[k] ? 0.5 * ((double)H1r[k] + (double)H2r[k]) : 0.0;
            h_q[k] = CE_TONE_MASK[k] ? 0.5 * ((double)H1i[k] + (double)H2i[k]) : 0.0;
            tr_put(CE_TR_HOUT, 0, k, h_i[k]); tr_put(CE_TR_HOUT, 1, k, h_q[k]);
        }
        tr_dim(CE_TR_HOUT, 2);
        return 0;
    }

    if (mode == CE_MODE_LS_SMOOTH) {
        /* 原 chan_est.v 的经典通路, 整数口径逐位复刻:
         *   H_raw[k] = sign[k] * ((y1[k] >>> 1) + (y2[k] >>> 1))            (各自算术右移后相加)
         *   有效音再做 3 抽头滑动平均: 取 RAM 地址相邻的 k-1 / k / k+1, 越出有效段的邻居用本音替代,
         *   和除以 3 向零截断 (C++ 整数除法即向零截断, 与 RTL 的除法器一致);
         *   非有效音原样保留 raw (与 RAM 里的内容相同), 使本模式成为原 RAM 内容的逐位克隆。
         * 验证: 与 chan_est.v 在 S_CPE_ESTIMATE 读出的 new_lts 在 awgn 10/15/20/25 dB 上 64/64 bin 相同。*/
        int raw_i[NF], raw_q[NF];
        for (int k = 0; k < NF; ++k) {
            int ri = (int)(y1_i[k] >> 1) + (int)(y2_i[k] >> 1);
            int rq = (int)(y1_q[k] >> 1) + (int)(y2_q[k] >> 1);
            if (CE_LTS_SIGN[k] < 0) { ri = -ri; rq = -rq; }
            raw_i[k] = ri; raw_q[k] = rq;
        }
        for (int k = 0; k < NF; ++k) {
            if (!CE_TONE_MASK[k]) { h_i[k] = (double)raw_i[k]; h_q[k] = (double)raw_q[k]; continue; }
            int lo = (k > 0      && CE_TONE_MASK[k - 1]) ? k - 1 : k;
            int hi = (k < NF - 1 && CE_TONE_MASK[k + 1]) ? k + 1 : k;
            h_i[k] = (double)((raw_i[lo] + raw_i[k] + raw_i[hi]) / 3);
            h_q[k] = (double)((raw_q[lo] + raw_q[k] + raw_q[hi]) / 3);
        }
        for (int k = 0; k < NF; ++k) { tr_put(CE_TR_HOUT, 0, k, h_i[k]); tr_put(CE_TR_HOUT, 1, k, h_q[k]); }
        tr_dim(CE_TR_HOUT, 2);
        return 0;
    }

    /* stem */
    real_t r[CH][NF], hbuf[CH][NF];
    uint64_t A[NF];
    static int Pint[CH][NF];                                   /* binary conv integer sums (trace only) */
    conv5_circular(&x[0][0], 4, &P.stem_w[0][0][0], P.stem_b, CH, &r[0][0]);
    tr_mat(CE_TR_STEM, &r[0][0], CH);
    /* 7 个残差块; trace: RS = RSign input margin (x - beta, bit = margin >= 0), POP = integer sum, AFF = after BN,
     * ACT = RPReLU output (odd layer: after the residual add), RES = residual sum x + h */
    for (int b = 0; b < NB; ++b) {
        const int L1 = 2 * b, L2 = 2 * b + 1;
        for (int c = 0; c < CH; ++c) for (int n = 0; n < NF; ++n) tr_put(CE_TR_RS + L1, c, n, (double)(r[c][n] - P.rs1_beta[b][c]));
        tr_dim(CE_TR_RS + L1, CH);
        rsign_bits(&r[0][0], P.rs1_beta[b], A);
        bin_conv(A, CE_C1_W[b], P.c1_alpha[b], CE_DILS_C1, &hbuf[0][0], &Pint[0][0]);
        tr_mat(CE_TR_POP + L1, &Pint[0][0], CH);
        bn_apply(&hbuf[0][0], P.bn1_a[b], P.bn1_b[b]);
        tr_mat(CE_TR_AFF + L1, &hbuf[0][0], CH);
        rprelu_apply(&hbuf[0][0], P.act1_gamma[b], P.act1_zeta[b], P.act1_slope[b]);
        tr_mat(CE_TR_ACT + L1, &hbuf[0][0], CH);
        for (int c = 0; c < CH; ++c) for (int n = 0; n < NF; ++n) tr_put(CE_TR_RS + L2, c, n, (double)(hbuf[c][n] - P.rs2_beta[b][c]));
        tr_dim(CE_TR_RS + L2, CH);
        rsign_bits(&hbuf[0][0], P.rs2_beta[b], A);
        bin_conv(A, CE_C2_W[b], P.c2_alpha[b], CE_DILS_C2, &hbuf[0][0], &Pint[0][0]);
        tr_mat(CE_TR_POP + L2, &Pint[0][0], CH);
        bn_apply(&hbuf[0][0], P.bn2_a[b], P.bn2_b[b]);
        tr_mat(CE_TR_AFF + L2, &hbuf[0][0], CH);
        for (int c = 0; c < CH; ++c) for (int n = 0; n < NF; ++n) r[c][n] += hbuf[c][n];
        tr_mat(CE_TR_RES + b, &r[0][0], CH);
        rprelu_apply(&r[0][0], P.acto_gamma[b], P.acto_zeta[b], P.acto_slope[b]);
        tr_mat(CE_TR_ACT + L2, &r[0][0], CH);
    }
    /* bn_out + head 输入 cat[feat, g·base] */
    real_t hin[CH + 2][NF];
    for (int c = 0; c < CH; ++c) for (int n = 0; n < NF; ++n) hin[c][n] = r[c][n] * P.bnout_a[c] + P.bnout_b[c];
    for (int n = 0; n < NF; ++n) { hin[CH][n] = g * base[0][n]; hin[CH + 1][n] = g * base[1][n]; }
    tr_mat(CE_TR_BNOUT, &hin[0][0], CH);
    real_t delta[2][NF];
    conv5_circular(&hin[0][0], CH + 2, &P.head_w[0][0][0], P.head_b, 2, &delta[0][0]);
    tr_mat(CE_TR_DELTA, &delta[0][0], 2);
    real_t omg = (real_t)1 - g;
    for (int k = 0; k < NF; ++k) {
        real_t o0 = base[0][k] + omg * delta[0][k], o1 = base[1][k] + omg * delta[1][k];
        h_i[k] = CE_TONE_MASK[k] ? (double)(o0 * rms) : 0.0;
        h_q[k] = CE_TONE_MASK[k] ? (double)(o1 * rms) : 0.0;
        tr_put(CE_TR_OUT, 0, k, o0); tr_put(CE_TR_OUT, 1, k, o1);
        tr_put(CE_TR_HOUT, 0, k, h_i[k]); tr_put(CE_TR_HOUT, 1, k, h_q[k]);
    }
    tr_dim(CE_TR_OUT, 2); tr_dim(CE_TR_HOUT, 2);
    return 0;
}

static inline int16_t sat16(double v) {
    double r = nearbyint(v);
    if (r > 32767.0) r = 32767.0;
    if (r < -32768.0) r = -32768.0;
    return (int16_t)r;
}

extern "C" int ce_core_run(const iq16_t y1[64], const iq16_t y2[64], iq16_t h[64],
                           uint32_t *noise_est, int32_t *snr_hat_q4, int32_t *g_q15, int mode) {
    int16_t y1i[64], y1q[64], y2i[64], y2q[64];
    for (int k = 0; k < 64; ++k) { y1i[k] = y1[k].i; y1q[k] = y1[k].q; y2i[k] = y2[k].i; y2q[k] = y2[k].q; }
    double hi[64], hq[64], ne, snr, g, rms;
    int rc = ce_core_run_real(y1i, y1q, y2i, y2q, hi, hq, &ne, &snr, &g, &rms, mode);
    if (rc) return rc;
    for (int k = 0; k < 64; ++k) { h[k].i = sat16(hi[k]); h[k].q = sat16(hq[k]); }
    if (noise_est) { double v = nearbyint(ne); if (v < 0) v = 0; if (v > 4294967295.0) v = 4294967295.0; *noise_est = (uint32_t)v; }
    if (snr_hat_q4) *snr_hat_q4 = (int32_t)nearbyint(snr * 16.0);
    if (g_q15) *g_q15 = (int32_t)nearbyint(g * 32768.0);
    return 0;
}

extern "C" const char *ce_core_tag(void) { return CE_TAG; }
extern "C" int ce_core_noise_mode(void) { return CE_NOISE_MODE; }
extern "C" int ce_core_real_bytes(void) { return (int)sizeof(real_t); }
