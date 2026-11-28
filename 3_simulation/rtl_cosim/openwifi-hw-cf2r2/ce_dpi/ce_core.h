/*
 * ce_core.h —— chan_est 替换核 (SNR 估计器 + s16mr 二值网络) 的 C 接口
 * ------------------------------------------------------------------------
 * 数值全部在 chan_est sample_in 标度 (契约: sample_in[k] = a_k·H[k]/2, a_k=±512, |H|<4096);
 * bin 序 = FFT 自然序 = RAM 地址 (0=DC, 1..26=+1..+26, 38..63=-26..-1); DC/守卫 bin 的内容由核内掩码丢弃.
 * 三种模式共用一个入口:
 *   CE_MODE_LS    直通: h = (H1+H2)/2 (H = y·LTS_REF 符号), 用于验证外壳 (ce_core_dpi.sv / chan_est_nn.v) 透明
 *   CE_MODE_FLOAT 浮点参考: 逐算子复现 PyTorch 前向 (export_ce_core.py 的 fp64 参考可逐位对齐, 见 ce_core_test)
 *   CE_MODE_FIXED 定点网络 = RTL 核 (ce_core_rtl.v MODE 1) 的逐位金模型: 参数为 bnn_params/ *.mem 的整数
 *                 (ce_core_params_fx.h, mem2hdr.py 生成), 整数口径见 ce_core_model.cpp 的 CE_MODE_FIXED 段;
 *                 noise_est / snr_hat_q4 / g_q15 由估计器 ce_snr_pc 的整数移植给出 (与浮点路径的取整结果相同)
 *   CE_MODE_LS_SMOOTH  原 chan_est.v 的经典通路: H=sign*((y1>>>1)+(y2>>>1)) 后对有效音做 3 抽头滑动
 *                 平均 (RAM 地址相邻, 越出有效段的邻居用本音替代, 除 3 向零截断); 与 chan_est.v 的
 *                 new_lts 在 awgn 10/15/20/25 dB 四档上逐 bin 完全一致, 用作"同输入经典基线"
 * 线程安全: 权重表在首次调用时折叠 (只读); 2026-09-22 起每次调用把中间张量写入一份全局 trace (见下),
 *           因此只能单线程调用 (xsim / verilator 均如此).
 */
#pragma once
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct { int16_t i, q; } iq16_t;

enum { CE_MODE_LS = 0, CE_MODE_FLOAT = 1, CE_MODE_FIXED = 2, CE_MODE_LS_SMOOTH = 3 };

/* 精度入口 (对齐用): h_i/h_q 为 y 标度的浮点输出 (52 有效 bin 写值, 其余写 0);
 * noise_est = 估计器噪声量 D (pc: P-2|C|; rtl: max(Si,Sq)+min/4), y^2 标度; snr_feat_db = 门控输入 (dB);
 * g = 门控值; rms = sqrt(mean_52 |Hav|^2) (y 标度, 网络的输入归一化因子). 返回 0 成功, <0 失败 */
int ce_core_run_real(const int16_t y1_i[64], const int16_t y1_q[64],
                     const int16_t y2_i[64], const int16_t y2_q[64],
                     double h_i[64], double h_q[64],
                     double *noise_est, double *snr_feat_db, double *g, double *rms, int mode);

/* 接口入口 (与 ce_core_dpi.sv / 未来 ce_core_rtl.v 同口径): h 取整饱和到 int16;
 * noise_est 取整饱和到 uint32; snr_hat_q4 = round(snr_feat_db*16); g_q15 = round(g*32768) */
int ce_core_run(const iq16_t y1[64], const iq16_t y2[64], iq16_t h[64],
                uint32_t *noise_est, int32_t *snr_hat_q4, int32_t *g_q15, int mode);

/* ---- per-layer trace of the last ce_core_run / ce_core_run_real call (cross-check of the RTL core) ----
 * tensor ids = the TR_* codes of verilog/ce_core_rtl_defs.vh (keep both lists identical); element (ch, bin),
 * values as double.  RS = RSign input margin x - beta (bit = margin >= 0), POP = binary conv integer sum,
 * AFF = scale*P + bias (alpha and BN), ACT = RPReLU output (odd layer: after the residual add), RES = x + h. */
enum {
    CE_TR_YIN = 1,  CE_TR_HSGN = 2, CE_TR_SCAL = 3, CE_TR_X = 4, CE_TR_BASE = 5, CE_TR_STEM = 6,
    CE_TR_RS = 16,  CE_TR_POP = 32, CE_TR_AFF = 48, CE_TR_ACT = 64, CE_TR_RES = 80,     /* + layer L (0..13) / block (0..6) */
    CE_TR_BNOUT = 96, CE_TR_DELTA = 98, CE_TR_OUT = 99, CE_TR_HOUT = 100, CE_TR_NID = 128
};
/* channels of CE_TR_SCAL (bin 0): rms (y scale), snr_feat_dB, g, D (normalised), noise_est (y^2 scale), gate argument */
enum { CE_SC_RMS = 0, CE_SC_SNR = 1, CE_SC_G = 2, CE_SC_D = 3, CE_SC_NE = 4, CE_SC_Z = 5, CE_SC_N = 6 };
/* copies channel ch (64 bins) of tensor id into v; returns the number of channels recorded in the last call
 * (0 = not recorded, -1 = bad id) */
int ce_trace_get(int id, int ch, double v[64]);
/* number of model calls so far (identifies the call a trace belongs to) */
int ce_trace_seq(void);

/* ---- fixed-point model (CE_MODE_FIXED) parameters: the words of bnn_params/ *.mem compiled in (ce_core_params_fx.h)
 * kind 0 bnn_weights, 1 bnn_rsign, 2 bnn_rprelu, 3 bnn_affine, 4 bnn_fp_layers, 5 bnn_snr; word = unsigned field,
 * all ones for a bad index; ce_param_sum = sum of the words mod 2^64; ce_fx_format = CE_FX_ACT | CE_FW_ACT << 8 |
 * CE_FW_X << 16 | CE_FW_BNO << 24 | CE_FW_HEAD << 32 (the RTL's ce_core_rtl_defs.vh must have the same values) */
uint64_t ce_param_word(int kind, int addr);
uint64_t ce_param_sum(int kind);
uint64_t ce_fx_format(void);

/* 头文件里的模型标签 (如 "s16mr_pc") 与估计器口径 (0=rtl 1=l2 2=pc) */
const char *ce_core_tag(void);
int ce_core_noise_mode(void);
/* 编译期实数类型: 8 = double, 4 = float */
int ce_core_real_bytes(void);

#ifdef __cplusplus
}
#endif
