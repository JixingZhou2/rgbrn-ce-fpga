/*
 * ce_core_dpi.cpp —— 固定的 DPI-C 原型 (ce_core_dpi.sv 调用), 只做数组搬运
 * -----------------------------------------------------------------------
 * SystemVerilog 侧:
 *   import "DPI-C" function int ce_core_run_dpi(input int y1_i[64], input int y1_q[64], input int y2_i[64], input int y2_q[64],
 *                                               output int h_i[64], output int h_q[64], output int noise_est,
 *                                               output int snr_hat_q4, output int g_q15, input int mode);
 * 定长 int 数组按 IEEE 1800 Annex H 以 int* 传递 (xsim 支持). 返回值 0 成功.
 * xsc 编译: xsc -c ce_core_model.cpp ce_core_dpi.cpp ; xsc --shared -o dpi ...  ; xelab ... -sv_lib dpi -sv_root .
 * 编译期可用 -DCE_WEIGHTS_H="\"ce_core_weights_s16mr.h\"" 换模型, -DCE_REAL=float 换单精度.
 */
#include "ce_core.h"

extern "C" int ce_core_run_dpi(const int *y1_i, const int *y1_q, const int *y2_i, const int *y2_q,
                               int *h_i, int *h_q, int *noise_est, int *snr_hat_q4, int *g_q15, int mode) {
    iq16_t y1[64], y2[64], h[64];
    for (int k = 0; k < 64; ++k) {
        y1[k].i = (int16_t)y1_i[k]; y1[k].q = (int16_t)y1_q[k];
        y2[k].i = (int16_t)y2_i[k]; y2[k].q = (int16_t)y2_q[k];
    }
    uint32_t ne = 0; int32_t sq4 = 0, gq = 0;
    int rc = ce_core_run(y1, y2, h, &ne, &sq4, &gq, mode);
    if (rc) {
        for (int k = 0; k < 64; ++k) { h_i[k] = 0; h_q[k] = 0; }
        *noise_est = 0; *snr_hat_q4 = 0; *g_q15 = 0;
        return rc;
    }
    for (int k = 0; k < 64; ++k) { h_i[k] = h[k].i; h_q[k] = h[k].q; }
    *noise_est = (int)ne;              /* SV 侧按 unsigned 解释 */
    *snr_hat_q4 = sq4; *g_q15 = gq;
    return 0;
}

/*
 * 2026-09-22: golden-model trace for the RTL cross-checker (ce_core_dpi.sv / ce_core_xcheck.svh)
 *   import "DPI-C" function int ce_trace_get_dpi(input int id, input int ch, output real v[64]);
 *   import "DPI-C" function int ce_trace_seq_dpi();
 * ce_trace_get_dpi: channel ch (64 bins) of tensor id (TR_* codes of ce_core_rtl_defs.vh) of the LAST model call;
 * returns the number of channels of that tensor (0 = not recorded in that call, -1 = bad id).
 */
extern "C" int ce_trace_get_dpi(int id, int ch, double *v) { return ce_trace_get(id, ch, v); }
extern "C" int ce_trace_seq_dpi(void) { return ce_trace_seq(); }

/*
 * 2026-09-23: fixed-point model consistency (ce_core_xcheck.svh compares them with the .mem files the RTL loads)
 *   import "DPI-C" function longint unsigned ce_param_word_dpi(input int kind, input int addr);
 *   import "DPI-C" function longint unsigned ce_param_sum_dpi(input int kind);
 *   import "DPI-C" function longint unsigned ce_fx_format_dpi();
 */
extern "C" uint64_t ce_param_word_dpi(int kind, int addr) { return ce_param_word(kind, addr); }
extern "C" uint64_t ce_param_sum_dpi(int kind) { return ce_param_sum(kind); }
extern "C" uint64_t ce_fx_format_dpi(void) { return ce_fx_format(); }
