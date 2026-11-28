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
 */
#include "ce_core.h"
#include <math.h>
#include <string.h>

#ifndef CE_WEIGHTS_H
#define CE_WEIGHTS_H "receiver_checkpoint_weights.h"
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
static void bin_conv(const uint64_t *A, const uint64_t (*W)[CPG][3], const real_t (*alpha)[CPG], const int *dils, real_t *y) {
    for (int g = 0; g < G; ++g) {
        int d = dils[g];
        for (int o = 0; o < CPG; ++o) {
            const uint64_t w0 = W[g][o][0], w1 = W[g][o][1], w2 = W[g][o][2];
            real_t *yo = y + (size_t)(g * CPG + o) * NF;
            for (int n = 0; n < NF; ++n) {
                int nm = (n - d + NF) % NF, np_ = (n + d) % NF;
                int acc = (CH - 2 * popcnt64(w0 ^ A[nm])) + (CH - 2 * popcnt64(w1 ^ A[n])) + (CH - 2 * popcnt64(w2 ^ A[np_]));
                yo[n] = alpha[g][o] * (real_t)acc;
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

/* ---------------------------------------------------------------- 主入口 */
extern "C" int ce_core_run_real(const int16_t y1_i[64], const int16_t y1_q[64],
                                const int16_t y2_i[64], const int16_t y2_q[64],
                                double h_i[64], double h_q[64],
                                double *noise_est, double *snr_feat_db, double *g_out, double *rms_out, int mode) {
    init_once();
    if (mode == CE_MODE_FIXED) return -1;           /* 定点版后续阶段实现 */
    if (mode != CE_MODE_LS && mode != CE_MODE_FLOAT && mode != CE_MODE_LS_SMOOTH) return -2;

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
    }
    real_t rms = (real_t)sqrt((double)(psum / (real_t)52));
    if (rms < (real_t)1e-6) rms = (real_t)1e-6;
    real_t x[4][NF];
    for (int k = 0; k < NF; ++k) { x[0][k] = H1r[k] / rms; x[1][k] = H1i[k] / rms; x[2][k] = H2r[k] / rms; x[3][k] = H2i[k] / rms; }

    real_t D;
    real_t snr = noise_feat_db(x, &D);
    real_t z = (snr - P.mu) / P.gate_s;
    real_t g = (real_t)1 / ((real_t)1 + (real_t)exp(-(double)z));
    if (noise_est) *noise_est = (double)(D * rms * rms);       /* 回到 y^2 标度 */
    if (snr_feat_db) *snr_feat_db = (double)snr;
    if (g_out) *g_out = (double)g;
    if (rms_out) *rms_out = (double)rms;

    real_t base[2][NF];
    for (int k = 0; k < NF; ++k) { base[0][k] = (x[0][k] + x[2][k]) * (real_t)0.5; base[1][k] = (x[1][k] + x[3][k]) * (real_t)0.5; }

    if (mode == CE_MODE_LS) {
        for (int k = 0; k < NF; ++k) { h_i[k] = CE_TONE_MASK[k] ? (double)(base[0][k] * rms) : 0.0; h_q[k] = CE_TONE_MASK[k] ? (double)(base[1][k] * rms) : 0.0; }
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
        return 0;
    }

    /* stem */
    real_t r[CH][NF], hbuf[CH][NF];
    uint64_t A[NF];
    conv5_circular(&x[0][0], 4, &P.stem_w[0][0][0], P.stem_b, CH, &r[0][0]);
    /* 7 个残差块 */
    for (int b = 0; b < NB; ++b) {
        rsign_bits(&r[0][0], P.rs1_beta[b], A);
        bin_conv(A, CE_C1_W[b], P.c1_alpha[b], CE_DILS_C1, &hbuf[0][0]);
        bn_apply(&hbuf[0][0], P.bn1_a[b], P.bn1_b[b]);
        rprelu_apply(&hbuf[0][0], P.act1_gamma[b], P.act1_zeta[b], P.act1_slope[b]);
        rsign_bits(&hbuf[0][0], P.rs2_beta[b], A);
        bin_conv(A, CE_C2_W[b], P.c2_alpha[b], CE_DILS_C2, &hbuf[0][0]);
        bn_apply(&hbuf[0][0], P.bn2_a[b], P.bn2_b[b]);
        for (int c = 0; c < CH; ++c) for (int n = 0; n < NF; ++n) r[c][n] += hbuf[c][n];
        rprelu_apply(&r[0][0], P.acto_gamma[b], P.acto_zeta[b], P.acto_slope[b]);
    }
    /* bn_out + head 输入 cat[feat, g·base] */
    real_t hin[CH + 2][NF];
    for (int c = 0; c < CH; ++c) for (int n = 0; n < NF; ++n) hin[c][n] = r[c][n] * P.bnout_a[c] + P.bnout_b[c];
    for (int n = 0; n < NF; ++n) { hin[CH][n] = g * base[0][n]; hin[CH + 1][n] = g * base[1][n]; }
    real_t delta[2][NF];
    conv5_circular(&hin[0][0], CH + 2, &P.head_w[0][0][0], P.head_b, 2, &delta[0][0]);
    real_t omg = (real_t)1 - g;
    for (int k = 0; k < NF; ++k) {
        real_t o0 = base[0][k] + omg * delta[0][k], o1 = base[1][k] + omg * delta[1][k];
        h_i[k] = CE_TONE_MASK[k] ? (double)(o0 * rms) : 0.0;
        h_q[k] = CE_TONE_MASK[k] ? (double)(o1 * rms) : 0.0;
    }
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
