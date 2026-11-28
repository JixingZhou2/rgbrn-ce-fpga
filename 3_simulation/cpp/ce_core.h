/*
 * ce_core.h —— chan_est 替换核 (SNR 估计器 + s16mr 二值网络) 的 C 接口
 * ------------------------------------------------------------------------
 * 数值全部在 chan_est sample_in 标度 (契约: sample_in[k] = a_k·H[k]/2, a_k=±512, |H|<4096);
 * bin 序 = FFT 自然序 = RAM 地址 (0=DC, 1..26=+1..+26, 38..63=-26..-1); DC/守卫 bin 的内容由核内掩码丢弃.
 * 三种模式共用一个入口:
 *   CE_MODE_LS    直通: h = (H1+H2)/2 (H = y·LTS_REF 符号), 用于验证外壳 (ce_core_dpi.sv / chan_est_nn.v) 透明
 *   CE_MODE_FLOAT 浮点参考: 逐算子复现 PyTorch 前向 (export_ce_core.py 的 fp64 参考可逐位对齐, 见 ce_core_test)
 *   CE_MODE_FIXED 定点 (RTL 逐位金模型, 后续阶段实现; 当前返回 -1)
 *   CE_MODE_LS_SMOOTH  原 chan_est.v 的经典通路: H=sign*((y1>>>1)+(y2>>>1)) 后对有效音做 3 抽头滑动
 *                 平均 (RAM 地址相邻, 越出有效段的邻居用本音替代, 除 3 向零截断); 与 chan_est.v 的
 *                 new_lts 在 awgn 10/15/20/25 dB 四档上逐 bin 完全一致, 用作"同输入经典基线"
 * 线程安全: 无全局可变状态 (权重表在首次调用时折叠, 只读).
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

/* 头文件里的模型标签 (如 "s16mr_pc") 与估计器口径 (0=rtl 1=l2 2=pc) */
const char *ce_core_tag(void);
int ce_core_noise_mode(void);
/* 编译期实数类型: 8 = double, 4 = float */
int ce_core_real_bytes(void);

#ifdef __cplusplus
}
#endif
