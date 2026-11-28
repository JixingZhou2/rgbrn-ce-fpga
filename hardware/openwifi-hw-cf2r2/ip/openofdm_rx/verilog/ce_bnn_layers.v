// SPDX-License-Identifier: Apache-2.0
`timescale 1ns/1ns
//=============================================================================
// ce_bnn_layers.v -- operator modules of the network datapath of ce_core_rtl.v (s16mr_pc binary TCN).
// Each module computes one output channel with a fixed latency; the integer semantics are those of the C++
// fixed-point model (ce_core_model.cpp, CE_MODE_FIXED = 2). rnd(v, s) = floor((v + 2^(s-1)) / 2^s),
// sat = two's complement saturation. Stage k = k clock edges after the inputs of stage 0.
//
//   ce_bnn_popcount   number of ones of N bits                                      combinational
//   ce_bnn_binconv    binary conv: P = sum_t (64 - 2 popcount(W_t ^ A_t)), 3 taps x 64 input channels   1 cycle
//   ce_bnn_bn         BN (affine): z = rnd(scale P + bias 64, 16 - FA)                                   2 cycles
//   ce_bnn_resadd     residual add: u = odd ? sat(r + z) : z  (r read one stage before z)               1 cycle
//   ce_bnn_rprelu     RPReLU: v = u - gamma, y = v > 0 ? v : rnd(slope v, 11), a = sat(y + zeta)          3 cycles
//   ce_bnn_rsign      RSign: bit = (x >= beta), 1 = +1                                                   1 cycle
//   ce_bnn_bnout      bn_out: f = sat_FW(rnd(scale a + bias 2^(6+FA), 4+FA))                             1 cycle
//   ce_bnn_stem       stem conv MAC over the (bin, input channel) issues: r = sat(rnd(b 2^14 + sum w x, 24-FA)) 3 cycles
//   ce_bnn_head_tap   head chain stage: ps_t += w_t x, t = 0..4                                          1 cycle
//   ce_bnn_resram     residual RAM, 64 x AW bit, one write port, one asynchronous read port
//
// formats: activations AW bit with FA fraction bits (Q.10 for FA = 10), x Q.12 (XW bit), parameters as in the
// bnn_params files (beta / gamma / zeta / biases Q.10, slope Q.11, scale Q.16 20 bit, stem / head weights Q.12)
//=============================================================================

//-----------------------------------------------------------------------------
// ce_bnn_popcount -- number of ones of v (combinational)
//-----------------------------------------------------------------------------
module ce_bnn_popcount #(
    parameter integer N = 64,
    parameter integer W = 7                          // >= clog2(N + 1)
) (
    input  wire [N-1:0] v,
    output reg  [W-1:0] cnt
);
integer k;
always @* begin
    cnt = {W{1'b0}};
    for (k = 0; k < N; k = k + 1) cnt = cnt + {{(W-1){1'b0}}, v[k]};
end
endmodule

//-----------------------------------------------------------------------------
// ce_bnn_binconv -- binary convolution (XNOR-popcount) of one output channel over the 3 taps of the channel
// group: P = sum_t sum_c (W_t[c] == A_t[c] ? +1 : -1) = 192 - 2 popcount(W ^ A); bit 1 = +1.
// stage 0: taps A[n-d], A[n], A[n+d] (bit c = input channel c) and the 3 x 64 weights; stage 1: P
//-----------------------------------------------------------------------------
module ce_bnn_binconv (
    input  wire              clk,
    input  wire [63:0]       a_m,                    // A[n - d]
    input  wire [63:0]       a_0,                    // A[n]
    input  wire [63:0]       a_p,                    // A[n + d]
    input  wire [191:0]      w,                      // W_t at [64 t +: 64], t = 0 (n - d), 1 (n), 2 (n + d)
    output reg  signed [9:0] p                       // stage 1: P, -192..192
);
wire [6:0] c_m, c_0, c_p;                             // mismatches (XOR ones) per tap
ce_bnn_popcount #(.N(64), .W(7)) u_pc_m (.v(w[63:0]    ^ a_m), .cnt(c_m));
ce_bnn_popcount #(.N(64), .W(7)) u_pc_0 (.v(w[127:64]  ^ a_0), .cnt(c_0));
ce_bnn_popcount #(.N(64), .W(7)) u_pc_p (.v(w[191:128] ^ a_p), .cnt(c_p));
wire [7:0] mism = {1'b0, c_m} + {1'b0, c_0} + {1'b0, c_p};
always @(posedge clk) p <= 10'sd192 - $signed({1'b0, mism, 1'b0});
endmodule

//-----------------------------------------------------------------------------
// ce_bnn_bn -- BN of a binary conv output (scale and bias with the conv alpha folded in):
// z = rnd(scale P + bias 64, 16 - FA), Q.FA. stage 0: P, scale; stage 1: scale P (bias used); stage 2: z
//-----------------------------------------------------------------------------
module ce_bnn_bn #(
    parameter integer FA = 10,
    parameter integer AW = 24
) (
    input  wire                 clk,
    input  wire signed [9:0]    p,                   // stage 0
    input  wire [19:0]          scale,               // stage 0, Q.16 (signed)
    input  wire [15:0]          bias,                // stage 1, Q.10 (signed)
    output reg  signed [AW-1:0] z                    // stage 2
);
reg  signed [44:0] m;                                // stage 1: scale P, Q.16
wire signed [44:0] z_sum = m + $signed(bias) * 64 + (45'sd1 <<< (15 - FA));
wire signed [44:0] z_shr = z_sum >>> (16 - FA);
always @(posedge clk) begin
    m <= $signed(scale) * p;
    z <= z_shr[AW-1:0];
end
endmodule

//-----------------------------------------------------------------------------
// ce_bnn_resadd -- residual add of the odd layers: u = odd ? sat_AW(r + z) : z.
// stage 0: residual r (read data of the bin that is at stage 0); stage 1: z, odd; stage 2: u
//-----------------------------------------------------------------------------
module ce_bnn_resadd #(
    parameter integer AW = 24
) (
    input  wire                 clk,
    input  wire signed [AW-1:0] r_rd,                // stage 0
    input  wire                 odd,                 // stage 1
    input  wire signed [AW-1:0] z,                   // stage 1
    output reg  signed [AW-1:0] u                    // stage 2
);
localparam signed [AW:0] AMAX = (1 <<< (AW - 1)) - 1;
localparam signed [AW:0] AMIN = -(1 <<< (AW - 1));
function signed [AW-1:0] sata;                       // saturate to AW bits
    input signed [AW+8:0] v;
    sata = (v > AMAX) ? AMAX[AW-1:0] : (v < AMIN) ? AMIN[AW-1:0] : v[AW-1:0];
endfunction
reg  signed [AW-1:0] r;                              // stage 1
wire signed [AW+8:0] u_sum = r + z;
always @(posedge clk) begin
    r <= r_rd;
    u <= odd ? sata(u_sum) : z;
end
endmodule

//-----------------------------------------------------------------------------
// ce_bnn_rprelu -- RPReLU: v = u - gamma, y = v > 0 ? v : rnd(slope v, 11), a = sat_AW(y + zeta)
// stage 0: u, gamma; stage 1: v (slope used); stage 2: v, slope v (zeta used); stage 3: a
//-----------------------------------------------------------------------------
module ce_bnn_rprelu #(
    parameter integer FA = 10,
    parameter integer AW = 24
) (
    input  wire                 clk,
    input  wire signed [AW-1:0] u,                   // stage 0
    input  wire [15:0]          gamma,               // stage 0, Q.10
    input  wire [15:0]          slope,               // stage 1, Q.11
    input  wire [15:0]          zeta,                // stage 2, Q.10
    output reg  signed [AW-1:0] a                    // stage 3
);
localparam signed [AW:0] AMAX = (1 <<< (AW - 1)) - 1;
localparam signed [AW:0] AMIN = -(1 <<< (AW - 1));
function signed [AW-1:0] sata;
    input signed [AW+8:0] v;
    sata = (v > AMAX) ? AMAX[AW-1:0] : (v < AMIN) ? AMIN[AW-1:0] : v[AW-1:0];
endfunction
wire signed [AW:0]   gamma_x = $signed(gamma) * (1 <<< (FA - 10));
reg  signed [AW:0]   v1;                             // stage 1: v
reg  signed [AW:0]   v2;                             // stage 2: v
reg  signed [44:0]   m2;                             // stage 2: slope v, Q.(FA + 11)
wire signed [44:0]   y_neg = (m2 + 45'sd1024) >>> 11;
wire signed [AW+8:0] y_val = (v2 > 0) ? v2 : $signed(y_neg[AW+8:0]);
wire signed [AW+8:0] a_sum = y_val + $signed(zeta) * (1 <<< (FA - 10));
always @(posedge clk) begin
    v1 <= u - gamma_x;
    v2 <= v1;
    m2 <= v1 * $signed(slope);
    a  <= sata(a_sum);
end
endmodule

//-----------------------------------------------------------------------------
// ce_bnn_rsign -- RSign of the next binary layer: bit = (x >= beta), 1 = +1
// stage 0: v_i, x, beta; stage 1: v_o, b
//-----------------------------------------------------------------------------
module ce_bnn_rsign #(
    parameter integer FA = 10,
    parameter integer AW = 24
) (
    input  wire                 clk,
    input  wire                 v_i,
    input  wire signed [AW-1:0] x,
    input  wire [15:0]          beta,                // Q.10
    output reg                  v_o,
    output reg                  b
);
wire signed [AW:0] thr = $signed(beta) * (1 <<< (FA - 10));
always @(posedge clk) begin
    v_o <= v_i;
    b   <= (x >= thr);
end
endmodule

//-----------------------------------------------------------------------------
// ce_bnn_bnout -- bn_out of the network body output: f = sat_FW(rnd(scale a + bias 2^(6+FA), 4+FA)), Q.12
// stage 0: a, scale; stage 1: f (bias used; combinational from the product register)
//-----------------------------------------------------------------------------
module ce_bnn_bnout #(
    parameter integer FA = 10,
    parameter integer AW = 24,
    parameter integer FW = 20
) (
    input  wire                 clk,
    input  wire signed [AW-1:0] a,                   // stage 0, Q.FA
    input  wire [19:0]          scale,               // stage 0, Q.16
    input  wire [15:0]          bias,                // stage 1, Q.10
    output wire signed [AW-1:0] f                    // stage 1, Q.12 (FW significant bits)
);
localparam signed [AW:0] FMAX = (1 <<< (FW - 1)) - 1;
localparam signed [AW:0] FMIN = -(1 <<< (FW - 1));
reg  signed [45:0] m;                                // stage 1: scale a, Q.(16 + FA)
wire signed [45:0] f_sum = m + $signed(bias) * (46'sd1 <<< (6 + FA)) + (46'sd1 <<< (3 + FA));
wire signed [45:0] f_shr = f_sum >>> (4 + FA);
assign f = (f_shr > FMAX) ? FMAX[AW-1:0] : (f_shr < FMIN) ? FMIN[AW-1:0] : f_shr[AW-1:0];
always @(posedge clk) m <= a * $signed(scale);
endmodule

//-----------------------------------------------------------------------------
// ce_bnn_stem -- stem conv of one output channel: 4 issues per bin (input channel c = 0..3), each with the 5 taps
// x[c][n-2 .. n+2] and the channel's weights w[c][0..4]; r = sat_AW(rnd(b 2^14 + sum_c,t w x, 24 - FA)), Q.FA.
// stage 1: 5 products; stage 2: accumulation (bias at c = 0); stage 3: r of the bin after its last issue
//-----------------------------------------------------------------------------
module ce_bnn_stem #(
    parameter integer FA = 10,
    parameter integer AW = 24,
    parameter integer XW = 18
) (
    input  wire                 clk,
    input  wire                 v_i,
    input  wire                 first,               // c = 0
    input  wire                 last,                // c = 3
    input  wire [5:0]           n_i,
    input  wire [5*XW-1:0]      x,                   // x[c][n + t - 2] at [XW t +: XW], Q.12
    input  wire [5*16-1:0]      w,                   // stem_w[o][c][t] at [16 t +: 16], Q.12
    input  wire [15:0]          b,                   // stem bias of this channel, Q.10
    output reg                  v_o,                 // stage 3
    output reg  [5:0]           n_o,
    output reg  signed [AW-1:0] r
);
localparam signed [AW:0] AMAX = (1 <<< (AW - 1)) - 1;
localparam signed [AW:0] AMIN = -(1 <<< (AW - 1));
function signed [AW-1:0] sata;
    input signed [AW+8:0] v;
    sata = (v > AMAX) ? AMAX[AW-1:0] : (v < AMIN) ? AMIN[AW-1:0] : v[AW-1:0];
endfunction
reg                s1_v, s1_first, s1_last;
reg  [5:0]         s1_n;
reg  signed [44:0] s1_p [0:4];                       // stage 1: w_t x_t, Q.24
reg                s2_v;
reg  [5:0]         s2_n;
reg  signed [40:0] s2_acc;                           // stage 2: sum, Q.24
wire signed [40:0] s_bias = $signed(b) * 41'sd16384;
wire signed [40:0] s_shr  = (s2_acc + (41'sd1 <<< (23 - FA))) >>> (24 - FA);
integer t;
always @(posedge clk) begin
    s1_v <= v_i; s1_first <= first; s1_last <= last; s1_n <= n_i;
    for (t = 0; t < 5; t = t + 1) s1_p[t] <= $signed(x[t * XW +: XW]) * $signed(w[t * 16 +: 16]);
    s2_v <= s1_v && s1_last; s2_n <= s1_n;
    if (s1_v) s2_acc <= (s1_first ? s_bias : s2_acc) + s1_p[0] + s1_p[1] + s1_p[2] + s1_p[3] + s1_p[4];
    v_o <= s2_v; n_o <= s2_n; r <= sata(s_shr[AW+8:0]);
end
endmodule

//-----------------------------------------------------------------------------
// ce_bnn_head_tap -- one stage of the head's systolic chain: the 5 partial sums (one per tap t) of the delta output
// o_i at bin n_i accumulate w_t x, x = this stage's input channel at bin n_i. RST = 1: v_o is reset and the
// stage holds during rst (g*base stages of ce_core_rtl); RST = 0: no reset (PE stages).
//-----------------------------------------------------------------------------
module ce_bnn_head_tap #(
    parameter integer IW  = 24,                      // data width (bn_out f: AW, g * base: 18)
    parameter integer PSW = 44,
    parameter integer RST = 0
) (
    input  wire                 clk,
    input  wire                 rst,
    input  wire                 v_i,
    input  wire [5:0]           n_i,
    input  wire                 o_i,                 // delta re (0) / im (1)
    input  wire                 q_i,                 // window output of this bin is used
    input  wire [5*PSW-1:0]     ps_i,
    input  wire signed [IW-1:0] x,                   // this stage's input channel at bin n_i, Q.12
    input  wire [5*16-1:0]      w,                   // head_w[o_i][channel][t] at [16 t +: 16], Q.12
    output reg                  v_o,
    output reg  [5:0]           n_o,
    output reg                  o_o,
    output reg                  q_o,
    output reg  [5*PSW-1:0]     ps_o                 // Q.24
);
integer t;
always @(posedge clk) begin
    if (RST != 0 && rst) begin
        v_o <= 1'b0;
    end else begin
        v_o <= v_i; n_o <= n_i; o_o <= o_i; q_o <= q_i;
        for (t = 0; t < 5; t = t + 1)
            ps_o[t * PSW +: PSW] <= $signed(ps_i[t * PSW +: PSW]) + $signed(x) * $signed(w[t * 16 +: 16]);
    end
end
endmodule

//-----------------------------------------------------------------------------
// ce_bnn_resram -- residual RAM of a PE: 64 x AW bit, one write port, one asynchronous read port (LUT RAM)
//-----------------------------------------------------------------------------
module ce_bnn_resram #(
    parameter integer AW = 24
) (
    input  wire          clk,
    input  wire          we,
    input  wire [5:0]    wa,
    input  wire [AW-1:0] wd,
    input  wire [5:0]    ra,
    output wire [AW-1:0] rd
);
reg [AW-1:0] mem [0:63];
always @(posedge clk) if (we) mem[wa] <= wd;
assign rd = mem[ra];
endmodule
