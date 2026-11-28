// SPDX-License-Identifier: Apache-2.0
// ce_core_dpi.sv —— ce_core 接口的 DPI-C 实现 (C++ 模型代替 RTL 核) + RTL 核交叉验证外壳
// -----------------------------------------------------------------------------
// 端口与 claude/chan-est-nn-interface.md 中冻结的 ce_core 接口一致 (chan_est.v 不改); 本模块现在同时是
// C++ 核、RTL 核 (ce_core_rtl.v) 和在线比对器的外壳, 由 CE_IMPL_VAL (cosim_defs.v) 选择:
//   IMPL 0  C++ 核驱动 chan_est —— 与原来逐拍相同 (RTL 核与比对器不例化)
//   IMPL 1  C++ 核驱动 chan_est, RTL 核作影子: C++ 核读完 64 个 bin 时启动 RTL 核, 用同一份数据
//           (1 拍同步读) 喂它, RTL 的输出只进比对器 —— RTL 有错也不影响整链, 适合早期开发
//   IMPL 2  RTL 核驱动 chan_est (y_raddr / h_we / done ...), C++ 模型作参考: 比对器旁听 RTL 从捕获缓冲
//           读到的数据, RTL done 时以同一输入调用 C++ (零仿真时间) —— 整链时序与结果都是 RTL 的
// C++ 核时序模型 (IMPL 0/1): start 后 64 拍按 y_raddr 读捕获缓冲 (1 拍同步读), 调用 DPI (零仿真时间),
// 在 start+LAT-64 起用 64 拍写影子 RAM, done 在 start+LAT.
// LAT 即 RTL 架构档位: 130(理想) / 1226(s16-A 全展开) / 2122(s16-D 共享引擎) / 2506(s16-B).
// 综合 (`ifdef SYNTHESIS): 只剩 ce_core_rtl 直接驱动 chan_est (IMPL 2 的数据通路), DPI / C++ 核 / 比对器不进网表.
// 比对器 (ce_core_xcheck.svh, IMPL != 0): 每次 RTL 运行 (start..done) 比 H / 标量 / 延迟 / 协议, 以及
// RTL 通过 trace (ce_core_trace.vh) 记录的每个中间张量 —— 对 C++ 浮点模型 (NMSE / 翻转位) 和 "隔离" 重算
// (用 RTL 自己记录的本级输入 + bnn_params 量化参数, RSign / 二值卷积逐位精确); 日志 CE_XCHK_LOG.
`timescale 1ns/1ns
`include "cosim_defs.v"
`include "ce_core_rtl_defs.vh"

// ---- defaults of the cosim_defs.v macros added for the RTL core (an older cosim_defs.v = legacy behaviour)
`ifndef CE_IMPL_VAL
  `define CE_IMPL_VAL 0              // 0 = C++ core, 1 = C++ drives + RTL shadow, 2 = RTL drives + C++ reference
`endif
`ifndef CE_REF_MODE_VAL
  `define CE_REF_MODE_VAL -1         // C++ mode used as the checker's reference (-1 = MODE)
`endif
`ifndef CE_RTL_MODULE
  `define CE_RTL_MODULE ce_core_rtl  // module instantiated as the RTL core (ce_core_bhv = behavioural reference)
  `ifndef CE_RTL_NAME
    `define CE_RTL_NAME "ce_core_rtl"
  `endif
`endif
`ifndef CE_RTL_NAME
  `define CE_RTL_NAME "user core (CE_RTL_MODULE)" // its name in the checker's messages (define together with CE_RTL_MODULE)
`endif
`ifndef CE_RTL_PARAMS
  `define CE_RTL_PARAMS              // extra parameters of the RTL core, e.g. `define CE_RTL_PARAMS , .EARLY_LS(1)
`endif
`ifndef CE_XCHK_TRACE
  `define CE_XCHK_TRACE 1            // import and check the RTL core's trace (the core must include ce_core_trace.vh)
`endif
`ifndef CE_XCHK_VERB
  `define CE_XCHK_VERB 1             // 0: one line per run, 1: + stage table in the log, 2: + element details
`endif
`ifndef CE_XCHK_H_TOL
  `define CE_XCHK_H_TOL -1           // H tolerance in int16 LSB (-1: exact for integer reference modes 0/2/3,
`endif                               //  NMSE rule for the float model 1)
`ifndef CE_XCHK_NMSE_DB
  `define CE_XCHK_NMSE_DB -20.0      // float reference: runs with H NMSE (RTL vs C++) above this are WARN
`endif
`ifndef CE_XCHK_ISO_TOL
  `define CE_XCHK_ISO_TOL 1          // isolated stage checks: tolerance in LSB of the traced value
`endif
`ifndef CE_XCHK_LAT_BUDGET
  `define CE_XCHK_LAT_BUDGET 330     // cycles from start until H is complete in chan_est (equalizer reads ~ +336)
`endif
`ifndef CE_XCHK_LOG
  `define CE_XCHK_LOG "ce_xcheck.txt"
`endif
`ifndef CE_EARLY_LS_VAL
  `define CE_EARLY_LS_VAL 0          // C++ core (IMPL 0 / 1): 1 = the RTL core's MODE 1 schedule (LS written at +67..+130,
`endif                               //  scalars at +273, the MODE estimate on the lit bins in the 64 cycles before done)

module ce_core_dpi #(
    parameter integer LAT        = 130,                 // start -> done 的总拍数 (>=130), C++ 核 (IMPL 0/1)
    parameter integer MODE       = 1,                   // 0=直通 LS 平均, 1=浮点网络, 3=LS+3 抽头 (C++); RTL: 0=LS, 其余=网络
    parameter integer IMPL       = `CE_IMPL_VAL,
    parameter integer REF_MODE   = `CE_REF_MODE_VAL,
    parameter integer XCHK_TRACE = `CE_XCHK_TRACE,
    parameter integer XCHK_VERB  = `CE_XCHK_VERB,
    parameter integer H_TOL      = `CE_XCHK_H_TOL,
    parameter real    NMSE_DB    = `CE_XCHK_NMSE_DB,
    parameter integer ISO_TOL    = `CE_XCHK_ISO_TOL,
    parameter integer LAT_BUDGET = `CE_XCHK_LAT_BUDGET,
    parameter integer EARLY_LS   = `CE_EARLY_LS_VAL        // C++ core schedule (see CE_EARLY_LS_VAL)
) (
    input  wire        clk,
    input  wire        rst,
    input  wire        start,          // 1 拍脉冲: 第二段 LTS 已全部写入捕获缓冲

    output wire [5:0]  y_raddr,        // 捕获缓冲读地址 (1 拍同步读)
    input  wire [31:0] y1_rdata,       // {I16,Q16}
    input  wire [31:0] y2_rdata,

    output wire        h_we,           // 写影子 RAM
    output wire [5:0]  h_waddr,
    output wire [31:0] h_wdata,        // {I16,Q16}, 与 sample_in 同标度
    output wire        done,           // 最后一次 h_we 之后 1 拍脉冲

    output wire [31:0] noise_est,      // D = P-2|C| (pc 口径)
    output wire        noise_est_stb,
    output wire [15:0] snr_hat_q4,     // snr_feat, Q11.4 dB
    output wire [15:0] g_q15,          // 门控 g, Q0.15
    output wire [31:0] call_cnt        // 调用计数 (诊断)
);

`ifdef SYNTHESIS
    //=========================================================================
    // synthesis view (synth_design defines SYNTHESIS): the RTL core drives chan_est directly = the IMPL 2
    // data path, whatever CE_IMPL_VAL says; the C++ model (DPI-C) and the online checker exist only in
    // simulation. MODE as passed by chan_est (CE_MODE_VAL: 0 = LS, otherwise the network); `CE_RTL_PARAMS
    // (default: none -> EARLY_LS 1) as in IMPL 2. Simulation (SYNTHESIS undefined) is unchanged.
    //=========================================================================
    ce_core_rtl #(.MODE(MODE) `CE_RTL_PARAMS) u_rtl (
        .clk(clk), .rst(rst), .start(start),
        .y_raddr(y_raddr), .y1_rdata(y1_rdata), .y2_rdata(y2_rdata),
        .h_we(h_we), .h_waddr(h_waddr), .h_wdata(h_wdata), .done(done),
        .noise_est(noise_est), .noise_est_stb(noise_est_stb),
        .snr_hat_q4(snr_hat_q4), .g_q15(g_q15), .call_cnt(call_cnt)
    );
`else
    import "DPI-C" function int ce_core_run_dpi(
        input  int y1_i[64], input int y1_q[64],
        input  int y2_i[64], input int y2_q[64],
        output int h_i[64],  output int h_q[64],
        output int noise_est_o, output int snr_hat_q4_o, output int g_q15_o,
        input  int mode);
    import "DPI-C" function int ce_trace_get_dpi(input int id, input int ch, output real v[64]);
    import "DPI-C" function int ce_trace_seq_dpi();
    import "DPI-C" function longint unsigned ce_param_word_dpi(input int kind, input int addr);
    import "DPI-C" function longint unsigned ce_param_sum_dpi(input int kind);
    import "DPI-C" function longint unsigned ce_fx_format_dpi();

    //=========================================================================
    // C++ core (drives chan_est in IMPL 0 / 1; idle in IMPL 2)
    //=========================================================================
    int y1_i[64], y1_q[64], y2_i[64], y2_q[64];
    int h_i[64],  h_q[64];
    int ls_i[64], ls_q[64];                    // EARLY_LS: the LS estimate (C++ mode 0) of the same input
    int ne_o, snr_o, g_o, rc;
    int ls_ne, ls_snr, ls_g;

    localparam integer RD_END   = 64;          // 读地址 0..63 在 cyc 0..63 给出, 数据在 cyc 1..64 回来
    localparam integer WR_START = LAT - 64;    // 写 64 拍
    localparam integer STB_CYC  = (EARLY_LS != 0) ? 271 : RD_END + 1;   // scalars strobed at start + STB_CYC + 2
    localparam [63:0]  C_MASK   = `CE_TONE_MASK;
    reg [31:0] cyc;
    reg        busy;

    reg  [5:0]  d_y_raddr;
    reg         d_h_we;
    reg  [5:0]  d_h_waddr;
    reg  [31:0] d_h_wdata;
    reg         d_done;
    reg  [31:0] d_noise_est;
    reg         d_noise_est_stb;
    reg  [15:0] d_snr_hat_q4;
    reg  [15:0] d_g_q15;
    reg  [31:0] d_call_cnt;
    wire        d_start = start && (IMPL != 2);

    initial begin
        if (LAT < 130) $fatal(1, "ce_core_dpi: LAT=%0d too small (need >=130)", LAT);
        if (EARLY_LS != 0 && LAT < 340) $fatal(1, "ce_core_dpi: EARLY_LS needs LAT >= 340 (is %0d)", LAT);
        if (IMPL < 0 || IMPL > 2) $fatal(1, "ce_core_dpi: IMPL=%0d (CE_IMPL_VAL) must be 0, 1 or 2", IMPL);
    end

    always @(posedge clk) begin
        if (rst) begin
            busy <= 1'b0; cyc <= 0; d_y_raddr <= 6'd0;
            d_h_we <= 1'b0; d_h_waddr <= 6'd0; d_h_wdata <= 32'd0; d_done <= 1'b0;
            d_noise_est <= 32'd0; d_noise_est_stb <= 1'b0; d_snr_hat_q4 <= 16'd0; d_g_q15 <= 16'd0;
            d_call_cnt <= 32'd0;
        end else begin
            d_h_we          <= 1'b0;
            d_done          <= 1'b0;
            d_noise_est_stb <= 1'b0;

            if (!busy) begin
                if (d_start) begin busy <= 1'b1; cyc <= 0; d_y_raddr <= 6'd0; end
            end else begin
                cyc <= cyc + 1;

                // ---- 读捕获缓冲: cyc 处给出地址 cyc, 数据在 cyc+1 有效 ----
                if (cyc < RD_END - 1) d_y_raddr <= cyc[5:0] + 6'd1;
                if (cyc >= 1 && cyc <= RD_END) begin
                    y1_i[cyc-1] <= $signed(y1_rdata[31:16]);
                    y1_q[cyc-1] <= $signed(y1_rdata[15:0]);
                    y2_i[cyc-1] <= $signed(y2_rdata[31:16]);
                    y2_q[cyc-1] <= $signed(y2_rdata[15:0]);
                end

                // ---- C++ core ----
                if (cyc == RD_END + 1) begin
                    if (EARLY_LS != 0) begin               // LS first (mode 0), then the MODE estimate (its trace is kept)
                        rc = ce_core_run_dpi(y1_i, y1_q, y2_i, y2_q, ls_i, ls_q, ls_ne, ls_snr, ls_g, 0);
                        if (rc != 0) $fatal(1, "ce_core_run_dpi returned %0d (mode=0)", rc);
                    end
                    rc = ce_core_run_dpi(y1_i, y1_q, y2_i, y2_q, h_i, h_q, ne_o, snr_o, g_o, MODE);
                    if (rc != 0) $fatal(1, "ce_core_run_dpi returned %0d (mode=%0d)", rc, MODE);
                    if (EARLY_LS == 0) d_call_cnt <= d_call_cnt + 1;
                end
                if (cyc == STB_CYC) begin
                    d_noise_est     <= ne_o;
                    d_snr_hat_q4    <= snr_o[15:0];
                    d_g_q15         <= g_o[15:0];
                    d_noise_est_stb <= 1'b1;
                end

                // ---- 写影子 RAM ----
                if (EARLY_LS != 0 && cyc >= RD_END + 1 && cyc < RD_END + 65) begin   // LS: all 64 bins
                    d_h_we    <= 1'b1;
                    d_h_waddr <= cyc - (RD_END + 1);
                    d_h_wdata <= {ls_i[cyc-(RD_END+1)][15:0], ls_q[cyc-(RD_END+1)][15:0]};
                end
                if (cyc >= WR_START && cyc < WR_START + 64 && (EARLY_LS == 0 || C_MASK[cyc - WR_START])) begin
                    d_h_we    <= 1'b1;                     // EARLY_LS: lit bins only (as ce_core_rtl.v)
                    d_h_waddr <= cyc - WR_START;
                    d_h_wdata <= {h_i[cyc-WR_START][15:0], h_q[cyc-WR_START][15:0]};
                end

                if (cyc == LAT) begin
                    d_done <= 1'b1; busy <= 1'b0;
                    if (EARLY_LS != 0) d_call_cnt <= d_call_cnt + 1;      // as ce_core_rtl.v: with done
                end
            end
        end
    end

    //=========================================================================
    // RTL core (IMPL 1: shadow, IMPL 2: drives chan_est)
    //=========================================================================
    wire [5:0]  r_y_raddr;
    wire        r_h_we;
    wire [5:0]  r_h_waddr;
    wire [31:0] r_h_wdata;
    wire        r_done;
    wire [31:0] r_noise_est;
    wire        r_noise_est_stb;
    wire [15:0] r_snr_hat_q4;
    wire [15:0] r_g_q15;
    wire [31:0] r_call_cnt;

    assign y_raddr       = (IMPL == 2) ? r_y_raddr       : d_y_raddr;
    assign h_we          = (IMPL == 2) ? r_h_we          : d_h_we;
    assign h_waddr       = (IMPL == 2) ? r_h_waddr       : d_h_waddr;
    assign h_wdata       = (IMPL == 2) ? r_h_wdata       : d_h_wdata;
    assign done          = (IMPL == 2) ? r_done          : d_done;
    assign noise_est     = (IMPL == 2) ? r_noise_est     : d_noise_est;
    assign noise_est_stb = (IMPL == 2) ? r_noise_est_stb : d_noise_est_stb;
    assign snr_hat_q4    = (IMPL == 2) ? r_snr_hat_q4    : d_snr_hat_q4;
    assign g_q15         = (IMPL == 2) ? r_g_q15         : d_g_q15;
    assign call_cnt      = (IMPL == 2) ? r_call_cnt      : d_call_cnt;

    generate if (IMPL != 0) begin : g_x
        // RTL core inputs: IMPL 2 = chan_est's capture buffers; IMPL 1 = shadow, started when the C++ core has
        // read the 64 bins, its reads served from the C++ core's copy with the same one-cycle latency
        reg         sh_start;
        reg  [31:0] sh_y1_rdata, sh_y2_rdata;
        wire        rs_start = (IMPL == 2) ? start    : sh_start;
        wire [31:0] rs_y1    = (IMPL == 2) ? y1_rdata : sh_y1_rdata;
        wire [31:0] rs_y2    = (IMPL == 2) ? y2_rdata : sh_y2_rdata;
        initial begin sh_start = 1'b0; sh_y1_rdata = 32'd0; sh_y2_rdata = 32'd0; end
        always @(posedge clk) begin
            sh_start    <= (IMPL == 1) && !rst && busy && (cyc == RD_END + 1);
            sh_y1_rdata <= {y1_i[r_y_raddr][15:0], y1_q[r_y_raddr][15:0]};
            sh_y2_rdata <= {y2_i[r_y_raddr][15:0], y2_q[r_y_raddr][15:0]};
        end

        `CE_RTL_MODULE #(.MODE(MODE) `CE_RTL_PARAMS) u_rtl (
            .clk(clk), .rst(rst), .start(rs_start),
            .y_raddr(r_y_raddr), .y1_rdata(rs_y1), .y2_rdata(rs_y2),
            .h_we(r_h_we), .h_waddr(r_h_waddr), .h_wdata(r_h_wdata), .done(r_done),
            .noise_est(r_noise_est), .noise_est_stb(r_noise_est_stb),
            .snr_hat_q4(r_snr_hat_q4), .g_q15(r_g_q15), .call_cnt(r_call_cnt)
        );

        `include "ce_core_xcheck.svh"
    end else begin : g_nox
        assign r_y_raddr = 6'd0;   assign r_h_we = 1'b0;         assign r_h_waddr = 6'd0;
        assign r_h_wdata = 32'd0;  assign r_done = 1'b0;         assign r_noise_est = 32'd0;
        assign r_noise_est_stb = 1'b0; assign r_snr_hat_q4 = 16'd0; assign r_g_q15 = 16'd0;
        assign r_call_cnt = 32'd0;
    end endgenerate
`endif  // SYNTHESIS
endmodule
