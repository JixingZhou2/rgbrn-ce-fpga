//=============================================================================
// chan_est_nn.v —— chan_est 的 NN 外壳 (模块名仍为 chan_est, equalizer.v 不改)
//-----------------------------------------------------------------------------
// 结构 (claude/chan-est-nn-interface.md "两层, 只换里层"):
//   本模块端口与原 chan_est.v 逐位相同, 内部原样例化改名后的原模块 chan_est_orig
//   (LS 平均写回 / HT 直写 / 平滑 / noiseEst 全保留), 旁路加三件:
//     1) LTS 捕获缓冲 y1/y2: 按 state 与 sample_in_strobe 收两段 LTS 的 64 个 bin
//        (bin 序 = FFT 自然序 = RAM 地址序), 第二段末拍产生 core_start;
//     2) ce_core 例化 (本版 = ce_core_dpi, C++ 模型; 后续换 ce_core_rtl.v 同端口);
//     3) 影子 RAM + 读出选择: h_i/h_q 在原 RAM 与影子 RAM 间按 bank 选择, 读数据侧
//        打一拍, 保持契约要求的 1 拍同步读.
//   bank 在 core done 之后、且父模块不在读突发中 (lts_raddr 连续 8 拍不变) 时置 1;
//   reset/reset_internal 或 ht_next/S_HT_LTS 时清 0 -> HT 包沿用原 RTL 路径.
//   CE_EN=0 时整条 NN 通路旁路 (bank 恒 0), 用于验证外壳对原契约透明.
//   NOISE_SRC=0 时 noiseEst 仍取原模块 (默认, 保证契约回归逐位一致)。
//=============================================================================
`timescale 1ns/1ns
`include "cosim_defs.v"
`ifndef CE_LAT_VAL
  `define CE_LAT_VAL 130
`endif
`ifndef CE_EN_VAL
  `define CE_EN_VAL 1
`endif
`ifndef CE_MODE_VAL
  `define CE_MODE_VAL 1
`endif
`ifndef CE_HT_KEEP_VAL
  `define CE_HT_KEEP_VAL 0
`endif

module chan_est #(
    parameter integer CE_EN     = `CE_EN_VAL,   // 1=启用 NN 通路 (xvlog -d CE_EN_VAL=0 可整体旁路)
    parameter integer CE_LAT    = `CE_LAT_VAL,  // ce_core start->done 拍数 (xvlog -d CE_LAT_VAL=1226 等)
    parameter integer CE_MODE   = `CE_MODE_VAL,  // ce_core 模式 (0=LS 平均 1=网络 2=定点(未实现) 3=LS+3抽头平滑)
    parameter integer NOISE_SRC = 0,     // 0=原 noiseEst, 1=ce_core 的 D
    parameter integer HT_KEEP   = `CE_HT_KEEP_VAL // 0=HT-LTF 到来时清 bank (默认, 与出厂行为一致)
                                         // 1=影子 RAM 的 H 跨过 HT-LTF 继续用到数据符号 (BER 对比用)
) (
    input clock,
    input enable,
    input reset,
    input reset_internal,
    input reset_dot11,

    input [3:0] state,

    input [31:0] sample_in,
    input sample_in_strobe,

    input signed [15:0] input_i,
    input signed [15:0] input_q,

    input [6:0] lts_raddr,

    input ht,
    input ht_next,

    input [31:0] div_quotient_i,
    input [31:0] div_quotient_q,
    input div_out_stb,

    output wire signed [15:0] h_i,
    output wire signed [15:0] h_q,

    output wire [5:0] lts_waddr,
    output wire lts_in_stb,
    output wire calc_mean_strobe,
    output wire [1:0] smooth_state,
    output wire lts_div_in_stb,
    output wire [31:0] smooth_dividend_i,
    output wire [31:0] smooth_dividend_q,
    output wire [23:0] smooth_divisor,

    output wire noiseEst_out_stb,
    output wire signed [31:0] noiseEst
);

localparam S_FIRST_LTS  = 0;
localparam S_SECOND_LTS = 1;
localparam S_HT_LTS     = 6;

wire rst = reset | reset_internal;

//--------------------------------------------------------------------------
// 原 chan_est (改名 chan_est_orig, 由 build 脚本从 verilog\chan_est.v 生成)
//--------------------------------------------------------------------------
wire signed [15:0] orig_h_i, orig_h_q;
wire orig_noiseEst_stb;
wire signed [31:0] orig_noiseEst;

chan_est_orig u_orig (
    .clock(clock), .enable(enable), .reset(reset),
    .reset_internal(reset_internal), .reset_dot11(reset_dot11),
    .state(state),
    .sample_in(sample_in), .sample_in_strobe(sample_in_strobe),
    .input_i(input_i), .input_q(input_q),
    .lts_raddr(lts_raddr),
    .ht(ht), .ht_next(ht_next),
    .div_quotient_i(div_quotient_i), .div_quotient_q(div_quotient_q), .div_out_stb(div_out_stb),
    .h_i(orig_h_i), .h_q(orig_h_q),
    .lts_waddr(lts_waddr), .lts_in_stb(lts_in_stb),
    .calc_mean_strobe(calc_mean_strobe), .smooth_state(smooth_state),
    .lts_div_in_stb(lts_div_in_stb),
    .smooth_dividend_i(smooth_dividend_i), .smooth_dividend_q(smooth_dividend_q),
    .smooth_divisor(smooth_divisor),
    .noiseEst_out_stb(orig_noiseEst_stb), .noiseEst(orig_noiseEst)
);

generate if (CE_EN == 0) begin : g_bypass
    //----------------------------------------------------------------------
    // 旁路: 外壳完全透明, 读出与 noiseEst 均取原模块
    //----------------------------------------------------------------------
    assign h_i = orig_h_i;
    assign h_q = orig_h_q;
    assign noiseEst_out_stb = orig_noiseEst_stb;
    assign noiseEst = orig_noiseEst;
end else begin : g_nn
    //----------------------------------------------------------------------
    // 1) LTS 捕获缓冲
    //----------------------------------------------------------------------
    reg [31:0] y1mem [0:63];
    reg [31:0] y2mem [0:63];
    reg [6:0]  cnt1, cnt2;
    reg        core_start;

    always @(posedge clock) begin
        if (rst) begin
            cnt1 <= 0; cnt2 <= 0; core_start <= 1'b0;
        end else begin
            core_start <= 1'b0;
            if (state != S_FIRST_LTS) cnt1 <= 0;
            else if (sample_in_strobe && !cnt1[6]) begin
                y1mem[cnt1[5:0]] <= sample_in;
                cnt1 <= cnt1 + 1;
            end
            if (state != S_SECOND_LTS) cnt2 <= 0;
            else if (sample_in_strobe && !cnt2[6]) begin
                y2mem[cnt2[5:0]] <= sample_in;
                cnt2 <= cnt2 + 1;
                if (cnt2[5:0] == 6'd63) core_start <= 1'b1;
            end
        end
    end

    //----------------------------------------------------------------------
    // 2) ce_core (本版为 DPI-C 的 C++ 模型)
    //----------------------------------------------------------------------
    wire [5:0]  y_raddr;
    reg  [31:0] y1_rdata, y2_rdata;
    always @(posedge clock) begin
        y1_rdata <= y1mem[y_raddr];
        y2_rdata <= y2mem[y_raddr];
    end

    wire        core_h_we, core_done, core_ne_stb;
    wire [5:0]  core_h_waddr;
    wire [31:0] core_h_wdata, core_ne, core_calls;
    wire [15:0] core_snr_q4, core_g_q15;

    ce_core_dpi #(.LAT(CE_LAT), .MODE(CE_MODE)) u_core (
        .clk(clock), .rst(rst), .start(core_start),
        .y_raddr(y_raddr), .y1_rdata(y1_rdata), .y2_rdata(y2_rdata),
        .h_we(core_h_we), .h_waddr(core_h_waddr), .h_wdata(core_h_wdata),
        .done(core_done),
        .noise_est(core_ne), .noise_est_stb(core_ne_stb),
        .snr_hat_q4(core_snr_q4), .g_q15(core_g_q15), .call_cnt(core_calls)
    );

    //----------------------------------------------------------------------
    // 3) 影子 RAM + 读出选择
    //----------------------------------------------------------------------
    reg [31:0] shadow [0:63];
    reg [31:0] shadow_rd;
    // L-LTF 只照亮 +/-1..+/-26 (bin 1..26 / 38..63); HT 20 MHz 的数据符号还用到 +/-27 / +/-28
    // (bin 27/28/36/37), 那四个音 ce_core 给不出 (输入里就没有), 只能沿用原路径的 HT-LTF 估计。
    // 所以影子 RAM 只接管 L-LTF 覆盖得到的音 —— 与 shadow_rd 同样打一拍, 保持读时序对齐。
    reg shadow_ok;
    always @(posedge clock) begin
        if (core_h_we) shadow[core_h_waddr] <= core_h_wdata;
        shadow_rd <= shadow[lts_raddr[5:0]];
        shadow_ok <= ((lts_raddr[5:0] >= 6'd1  && lts_raddr[5:0] <= 6'd26) ||
                      (lts_raddr[5:0] >= 6'd38 && lts_raddr[5:0] <= 6'd63));
    end

    reg [6:0] raddr_d;
    reg [3:0] stable_cnt;
    always @(posedge clock) begin
        raddr_d <= lts_raddr;
        if (lts_raddr != raddr_d) stable_cnt <= 0;
        else if (!stable_cnt[3]) stable_cnt <= stable_cnt + 1;
    end
    wire raddr_stable = stable_cnt[3];

    // HT_KEEP=0: HT-LTF 一到就交回原路径 (出厂行为); HT_KEEP=1: 保持影子 RAM, 让 H 一直用到数据符号
    wire ht_clr = (HT_KEEP == 0) && (ht_next || (state == S_HT_LTS));
    reg bank, pend;
    always @(posedge clock) begin
        if (rst || ht_clr) begin
            bank <= 1'b0; pend <= 1'b0;
        end else begin
            if (core_done) pend <= 1'b1;
            if (pend && raddr_stable) begin bank <= 1'b1; pend <= 1'b0; end
        end
    end

    wire use_shadow = bank & shadow_ok;
    assign h_i = use_shadow ? shadow_rd[31:16] : orig_h_i;
    assign h_q = use_shadow ? shadow_rd[15:0]  : orig_h_q;

    assign noiseEst_out_stb = (NOISE_SRC == 0) ? orig_noiseEst_stb : core_ne_stb;
    assign noiseEst         = (NOISE_SRC == 0) ? orig_noiseEst     : core_ne;
end endgenerate

endmodule
