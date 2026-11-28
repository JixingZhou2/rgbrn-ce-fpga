// SPDX-License-Identifier: Apache-2.0
`timescale 1ns/1ns
//=============================================================================
// ce_bnn_pe.v -- processing element of ce_core_rtl's network engine and its binary-layer datapath
//
//   ce_bnn_pe       output channel IDX of the stem and of every binary layer, input channel IDX of the head
//     u_stem  : ce_bnn_stem        stem conv MAC (4 issues per bin)                       -> r, RSign bit of layer 0
//     u_layer : ce_bnn_blayer      binary layer, stages 1..7 (below)                        -> a
//     u_rsign : ce_bnn_rsign       RSign bit of the next layer (stem: layer 0)           -> bitmap ring
//     u_bnout : ce_bnn_bnout       bn_out of layer 13's output (stage 8)                   -> f
//     u_ram   : ce_bnn_resram      residual RAM: r (stem, odd layers), then f (layer 13)
//     u_head  : ce_bnn_head_tap    head chain stage: ps_t += head_w[o][IDX][t] f[n]
//   ce_bnn_blayer   binary layer of one output channel, 1 bin per cycle:
//     stage 1  u_conv  : ce_bnn_binconv  P = sum_t (64 - 2 popcount(W_t ^ A_t))  (3 x ce_bnn_popcount)
//     stage 3  u_bn    : ce_bnn_bn       z = rnd(scale P + bias 64, 16 - FA)       (residual read at stage 2)
//     stage 4  u_res   : ce_bnn_resadd   u = odd ? sat(r + z) : z
//     stage 7  u_act   : ce_bnn_rprelu   a = sat((v > 0 ? v : rnd(slope v, 11)) + zeta), v = u - gamma
// Stages are counted from the issue registers of ce_core_rtl (stage 0). Timing and results are those of the
// single-module version (2026-09-23): stem r at S3, RSign bit and bn_out product at stage 8, RAM write at stage 9.
// All PEs run in lockstep (stem / layer) or skewed by one cycle per index (head chain).
//=============================================================================

//-----------------------------------------------------------------------------
// ce_bnn_blayer -- binary layer datapath of one output channel (stages 1..7) with its pipeline control
//-----------------------------------------------------------------------------
module ce_bnn_blayer #(
    parameter integer FA = 10,
    parameter integer AW = 24
) (
    input  wire                 clk,
    // stage 0: bin n of layer L (odd: add the residual; last: layer 13)
    input  wire                 v_i,
    input  wire [5:0]           n_i,
    input  wire                 odd_i,
    input  wire                 last_i,
    input  wire [63:0]          a_m,                 // A[n - d]
    input  wire [63:0]          a_0,                 // A[n]
    input  wire [63:0]          a_p,                 // A[n + d]
    input  wire [191:0]         w,                   // W[L][IDX][t] at [64 t +: 64]
    input  wire [19:0]          scale,               // BN scale of layer L
    input  wire [15:0]          bias,                // BN bias
    input  wire [15:0]          gamma,               // RPReLU
    input  wire [15:0]          slope,
    input  wire [15:0]          zeta,
    // residual read of the bin at stage 2 (the RAM is in the PE)
    output wire [5:0]           rd_n,
    input  wire signed [AW-1:0] rd_q,
    // stage 7
    output wire                 v_o,
    output wire [5:0]           n_o,
    output wire                 odd_o,
    output wire                 last_o,
    output wire signed [AW-1:0] a,
    // observation (trace): P at stage 1, z at stage 3, u of odd layers at stage 4
    output wire                 obs_pop_v,  output wire [5:0] obs_pop_n,  output wire [9:0]    obs_pop,
    output wire                 obs_aff_v,  output wire [5:0] obs_aff_n,  output wire [AW-1:0] obs_aff,
    output wire                 obs_res_v,  output wire [5:0] obs_res_n,  output wire [AW-1:0] obs_res
);
// pipeline control: valid / bin / odd / last of stages 1..7
reg  [7:1] pv, po, pl;
reg  [5:0] pn [1:7];
integer k;
always @(posedge clk) begin
    pv <= {pv[6:1], v_i};
    po <= {po[6:1], odd_i};
    pl <= {pl[6:1], last_i};
    pn[1] <= n_i;
    for (k = 2; k <= 7; k = k + 1) pn[k] <= pn[k - 1];
end

wire signed [9:0]    p1;                             // stage 1
wire signed [AW-1:0] z3;                             // stage 3
wire signed [AW-1:0] u4;                             // stage 4
ce_bnn_binconv u_conv (
    .clk(clk), .a_m(a_m), .a_0(a_0), .a_p(a_p), .w(w), .p(p1));
ce_bnn_bn #(.FA(FA), .AW(AW)) u_bn (
    .clk(clk), .p(p1), .scale(scale), .bias(bias), .z(z3));
assign rd_n = pn[2];
ce_bnn_resadd #(.AW(AW)) u_res (
    .clk(clk), .r_rd(rd_q), .odd(po[3]), .z(z3), .u(u4));
ce_bnn_rprelu #(.FA(FA), .AW(AW)) u_act (
    .clk(clk), .u(u4), .gamma(gamma), .slope(slope), .zeta(zeta), .a(a));

assign v_o    = pv[7];
assign n_o    = pn[7];
assign odd_o  = po[7];
assign last_o = pl[7];
assign obs_pop_v = pv[1];            assign obs_pop_n = pn[1];  assign obs_pop = p1;
assign obs_aff_v = pv[3];            assign obs_aff_n = pn[3];  assign obs_aff = z3;
assign obs_res_v = pv[4] && po[4];   assign obs_res_n = pn[4];  assign obs_res = u4;
endmodule

//-----------------------------------------------------------------------------
// ce_bnn_pe -- processing element (ports as in the single-module version)
//-----------------------------------------------------------------------------
module ce_bnn_pe #(
    parameter integer FA  = 10,
    parameter integer AW  = 24,
    parameter integer XW  = 18,
    parameter integer FW  = 20,
    parameter integer PSW = 44
) (
    input  wire               clk,
    // stem issue: (bin, input channel c) with the 5 taps x[c][n-2..n+2] and this channel's weights for c
    input  wire               st_v,
    input  wire               st_first,
    input  wire               st_last,
    input  wire [5:0]         st_n,
    input  wire [5*XW-1:0]    st_x,
    input  wire [5*16-1:0]    st_w,
    input  wire [15:0]        st_b,          // stem bias (Q.10)
    input  wire [15:0]        beta0,         // RSign 0 threshold of this channel (Q.10)
    // binary layer issue
    input  wire               ly_v,
    input  wire [5:0]         ly_n,
    input  wire               ly_odd,
    input  wire               ly_last,
    input  wire [63:0]        ly_tm,         // A[n - d]
    input  wire [63:0]        ly_t0,         // A[n]
    input  wire [63:0]        ly_tp,         // A[n + d]
    input  wire [191:0]       ly_w,          // W[L][IDX][t] at [64 t +: 64]
    input  wire [19:0]        p_scale,
    input  wire [15:0]        p_bias,
    input  wire [15:0]        p_gamma,
    input  wire [15:0]        p_zeta,
    input  wire [15:0]        p_slope,
    input  wire [15:0]        p_beta_nx,     // RSign threshold of the next layer
    input  wire [19:0]        p_scale14,     // bn_out
    input  wire [15:0]        p_bias14,
    // head chain
    input  wire               hd_ph,
    input  wire               hv_i,
    input  wire [5:0]         hn_i,
    input  wire               ho_i,
    input  wire               hq_i,
    input  wire [5*PSW-1:0]   ps_i,
    input  wire [5*16-1:0]    hw_i,          // head_w[ho_i][IDX][t]
    output wire               hv_o,
    output wire [5:0]         hn_o,
    output wire               ho_o,
    output wire               hq_o,
    output wire [5*PSW-1:0]   ps_o,
    // RSign bit of the next layer, residual write-back
    output wire               bit_v,
    output wire               bit_o,
    output reg                wb_v,
    // observation (trace)
    output wire               obs_stem_v,  output wire [5:0] obs_stem_n,  output wire [AW-1:0] obs_stem,
    output wire               obs_pop_v,   output wire [5:0] obs_pop_n,   output wire [9:0]    obs_pop,
    output wire               obs_aff_v,   output wire [5:0] obs_aff_n,   output wire [AW-1:0] obs_aff,
    output wire               obs_res_v,   output wire [5:0] obs_res_n,   output wire [AW-1:0] obs_res,
    output wire               obs_act_v,   output wire [5:0] obs_act_n,   output wire [AW-1:0] obs_act,
    output wire               obs_bno_v,   output wire [5:0] obs_bno_n,   output wire [AW-1:0] obs_bno
);

// ---- stem: r of bin s3_n at S3
wire                 s3_v;
wire [5:0]           s3_n;
wire signed [AW-1:0] s3_r;
ce_bnn_stem #(.FA(FA), .AW(AW), .XW(XW)) u_stem (
    .clk(clk), .v_i(st_v), .first(st_first), .last(st_last), .n_i(st_n), .x(st_x), .w(st_w), .b(st_b),
    .v_o(s3_v), .n_o(s3_n), .r(s3_r));

// ---- binary layer: a of bin l7_n at stage 7
wire [5:0]           rd_n;
wire signed [AW-1:0] ram_q;
wire                 l7_v, l7_odd, l7_last;
wire [5:0]           l7_n;
wire signed [AW-1:0] l7_a;
ce_bnn_blayer #(.FA(FA), .AW(AW)) u_layer (
    .clk(clk),
    .v_i(ly_v), .n_i(ly_n), .odd_i(ly_odd), .last_i(ly_last),
    .a_m(ly_tm), .a_0(ly_t0), .a_p(ly_tp), .w(ly_w),
    .scale(p_scale), .bias(p_bias), .gamma(p_gamma), .slope(p_slope), .zeta(p_zeta),
    .rd_n(rd_n), .rd_q(ram_q),
    .v_o(l7_v), .n_o(l7_n), .odd_o(l7_odd), .last_o(l7_last), .a(l7_a),
    .obs_pop_v(obs_pop_v), .obs_pop_n(obs_pop_n), .obs_pop(obs_pop),
    .obs_aff_v(obs_aff_v), .obs_aff_n(obs_aff_n), .obs_aff(obs_aff),
    .obs_res_v(obs_res_v), .obs_res_n(obs_res_n), .obs_res(obs_res));

// ---- RSign bit of the next layer (stem output: layer 0), stage 8 / S4
ce_bnn_rsign #(.FA(FA), .AW(AW)) u_rsign (
    .clk(clk),
    .v_i(s3_v || (l7_v && !l7_last)),
    .x(s3_v ? s3_r : l7_a),
    .beta(s3_v ? beta0 : p_beta_nx),
    .v_o(bit_v), .b(bit_o));

// ---- write-back stage 8: r of odd layers, bn_out f of layer 13 (RAM write at stage 9)
reg                  l8_v, l8_odd, l8_last;
reg  [5:0]           l8_n;
reg  signed [AW-1:0] l8_a;
wire signed [AW-1:0] l8_f;
ce_bnn_bnout #(.FA(FA), .AW(AW), .FW(FW)) u_bnout (
    .clk(clk), .a(l7_a), .scale(p_scale14), .bias(p_bias14), .f(l8_f));
always @(posedge clk) begin
    l8_v <= l7_v; l8_n <= l7_n; l8_odd <= l7_odd; l8_last <= l7_last; l8_a <= l7_a;
    wb_v <= l8_v && l8_odd;
end

// ---- residual RAM: write stem r (S4) or layer r / f (stage 9); read the layer residual (stage 2) or the
//      head chain bin
ce_bnn_resram #(.AW(AW)) u_ram (
    .clk(clk),
    .we(s3_v || (l8_v && l8_odd)),
    .wa(s3_v ? s3_n : l8_n),
    .wd(s3_v ? s3_r : (l8_last ? l8_f : l8_a)),
    .ra(hd_ph ? hn_i : rd_n),
    .rd(ram_q));

// ---- head chain stage
ce_bnn_head_tap #(.IW(AW), .PSW(PSW), .RST(0)) u_head (
    .clk(clk), .rst(1'b0),
    .v_i(hv_i), .n_i(hn_i), .o_i(ho_i), .q_i(hq_i), .ps_i(ps_i), .x(ram_q), .w(hw_i),
    .v_o(hv_o), .n_o(hn_o), .o_o(ho_o), .q_o(hq_o), .ps_o(ps_o));

// ---- observation (trace)
assign obs_stem_v = s3_v;               assign obs_stem_n = s3_n;  assign obs_stem = s3_r;
assign obs_act_v  = l7_v;               assign obs_act_n  = l7_n;  assign obs_act  = l7_a;
assign obs_bno_v  = l8_v && l8_last;    assign obs_bno_n  = l8_n;  assign obs_bno  = l8_f;

endmodule
