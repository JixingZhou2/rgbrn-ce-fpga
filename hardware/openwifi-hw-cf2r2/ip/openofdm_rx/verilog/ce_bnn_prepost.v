// SPDX-License-Identifier: Apache-2.0
`timescale 1ns/1ns
//=============================================================================
// ce_bnn_prepost.v -- pre- and post-processing stages of ce_core_rtl's network engine
//
//   ce_bnn_rms      X = sum |H1+H2|^2 -> rms_q = isqrt(floor(X 2^28 / 13)) = floor(2^16 rms), R = floor(2^56 / rms_q)
//                   X / 13 radix 4 (20 steps), isqrt 2 bits per step (16), reciprocal 2 bits per step (29)
//   ce_bnn_xnorm    x = sat_XW(rnd(H R, 28)), Q.12, for the 4 channels H1r H1i H2r H2i of one bin (3 cycles)
//   ce_bnn_headwin  head tap window: delta[n] = sat_DW(rnd(hb 2^14 + sum_t u_t(n + 2 - t), 12)), Q.12
//   ce_bnn_out      out = rnd((bs << 14) + (32768 - g_q15) delta, 11), Q.16; h = sat16(rhe(out rms_q / 2^32))
//
// The modules hold their data registers during rst (only the state / valid registers are reset), as the
// single-module version did.
//=============================================================================

//-----------------------------------------------------------------------------
// ce_bnn_rms -- X -> rms_q, R. go (1 cycle, X valid) -> 65 steps; last = 1 in the last step: rms_q and rcp
// are valid from the next cycle on (rms_q already from rms_stb) and hold until the next go.
//-----------------------------------------------------------------------------
module ce_bnn_rms (
    input  wire        clk,
    input  wire        rst,
    input  wire        go,
    input  wire [39:0] xsum,                          // X (y^2 scale)
    output wire        last,
    output reg  [31:0] rms_q,                         // floor(2^16 rms)
    output reg         rms_stb,                       // 1 cycle: rms_q updated
    output reg  [44:0] rcp                            // R (< 2^44 for X > 0, 0 for X = 0)
);
localparam [1:0] P_IDLE = 2'd0, P_DIV = 2'd1, P_SQRT = 2'd2, P_RECIP = 2'd3;
reg  [1:0]  ps;
reg  [4:0]  pc;                                        // step of the current phase

// ---- X / 13, radix 4: quotient digit from the 4-bit remainder and the next 2 dividend bits
reg  [39:0] dv_x;                                      // X, consumed 2 bits per step (MSB first)
reg  [39:0] dv_q;                                      // X div 13
reg  [3:0]  dv_r;                                      // X mod 13
wire [5:0]  dv_r4  = {dv_r, dv_x[39:38]};
wire [1:0]  dv_dig = (dv_r4 >= 6'd39) ? 2'd3 : (dv_r4 >= 6'd26) ? 2'd2 : (dv_r4 >= 6'd13) ? 2'd1 : 2'd0;
wire [5:0]  dv_rn  = dv_r4 - {dv_dig, 3'b000} - {dv_dig, 2'b00} - {4'd0, dv_dig};   // - 13 digit
function [27:0] t13;                                   // floor(r 2^28 / 13)
    input [3:0] r;
    case (r)
        4'd1: t13 = 28'd20648881;   4'd2: t13 = 28'd41297762;   4'd3:  t13 = 28'd61946643;
        4'd4: t13 = 28'd82595524;   4'd5: t13 = 28'd103244406;  4'd6:  t13 = 28'd123893287;
        4'd7: t13 = 28'd144542168;  4'd8: t13 = 28'd165191049;  4'd9:  t13 = 28'd185839931;
        4'd10: t13 = 28'd206488812; 4'd11: t13 = 28'd227137693; 4'd12: t13 = 28'd247786574;
        default: t13 = 28'd0;
    endcase
endfunction

// ---- square root, 2 iterations per step (4 radicand bits)
reg  [63:0] sq_rad;
reg  [35:0] sq_rem;
reg  [31:0] sq_root;
wire [35:0] sq1_r2 = {sq_rem[33:0], sq_rad[63:62]};
wire [35:0] sq1_tr = {2'b00, sq_root, 2'b01};
wire        sq1_ge = (sq1_r2 >= sq1_tr);
wire [35:0] sq1_rm = sq1_ge ? (sq1_r2 - sq1_tr) : sq1_r2;
wire [31:0] sq1_rt = {sq_root[30:0], sq1_ge};
wire [35:0] sq2_r2 = {sq1_rm[33:0], sq_rad[61:60]};
wire [35:0] sq2_tr = {2'b00, sq1_rt, 2'b01};
wire        sq2_ge = (sq2_r2 >= sq2_tr);
wire [35:0] sq2_rm = sq2_ge ? (sq2_r2 - sq2_tr) : sq2_r2;
wire [31:0] sq2_rt = {sq1_rt[30:0], sq2_ge};

// ---- reciprocal R = floor(2^56 / rms_q): 58 restoring iterations over the dividend bits 57..0 (bit 56 = 1)
reg  [31:0] rc_rem;
reg  [45:0] rc_q;
wire [32:0] rc1_r2 = {rc_rem, 1'b0};                                   // dividend bit 57 - 2 pc = 0
wire        rc1_ge = (rc1_r2 >= {1'b0, rms_q});
wire [31:0] rc1_rm = rc1_ge ? (rc1_r2[31:0] - rms_q) : rc1_r2[31:0];
wire [32:0] rc2_r2 = {rc1_rm, (pc == 5'd0)};                           // dividend bit 56 in the 2nd iteration of step 0
wire        rc2_ge = (rc2_r2 >= {1'b0, rms_q});
wire [31:0] rc2_rm = rc2_ge ? (rc2_r2[31:0] - rms_q) : rc2_r2[31:0];

assign last = (ps == P_RECIP) && (pc == 5'd28);

always @(posedge clk) begin
    if (rst) begin
        ps <= P_IDLE; pc <= 5'd0; rms_stb <= 1'b0;
    end else begin
        rms_stb <= 1'b0;
        case (ps)
        P_IDLE: if (go) begin
            dv_x <= xsum; dv_q <= 40'd0; dv_r <= 4'd0; pc <= 5'd0; ps <= P_DIV;
        end
        P_DIV: begin                                                    // 20 radix-4 steps
            dv_q <= {dv_q[37:0], dv_dig}; dv_r <= dv_rn[3:0]; dv_x <= {dv_x[37:0], 2'b00};
            pc <= pc + 5'd1;
            if (pc == 5'd19) begin
                pc <= 5'd0; ps <= P_SQRT;
                sq_rad  <= {dv_q[33:0], dv_dig, 28'd0} + {36'd0, t13(dv_rn[3:0])};   // (X div 13) 2^28 + t13(X mod 13)
                sq_rem  <= 36'd0; sq_root <= 32'd0;
            end
        end
        P_SQRT: begin                                                   // 16 steps x 2 root bits
            sq_rem <= sq2_rm; sq_root <= sq2_rt; sq_rad <= {sq_rad[59:0], 4'd0};
            pc <= pc + 5'd1;
            if (pc == 5'd15) begin
                rms_q <= sq2_rt; rms_stb <= 1'b1; rc_rem <= 32'd0; rc_q <= 46'd0; pc <= 5'd0; ps <= P_RECIP;
            end
        end
        default: begin                                                  // P_RECIP: 29 steps x 2 quotient bits
            rc_rem <= rc2_rm; rc_q <= {rc_q[43:0], rc1_ge, rc2_ge};
            pc <= pc + 5'd1;
            if (pc == 5'd28) begin
                rcp <= (rms_q == 32'd0) ? 45'd0 : {rc_q[42:0], rc1_ge, rc2_ge};
                pc <= 5'd0; ps <= P_IDLE;
            end
        end
        endcase
    end
end
endmodule

//-----------------------------------------------------------------------------
// ce_bnn_xnorm -- x = sat_XW(rnd(H R, 28)) of one bin, 4 channels (H = LTS sign * y, 0 on unlit bins)
// stage 0: v_i, n_i, y1 / y2 words, lit / neg; stage 1: H; stage 2: H R; stage 3: x (v_o, n_o)
//-----------------------------------------------------------------------------
module ce_bnn_xnorm #(
    parameter integer XW = 18
) (
    input  wire              clk,
    input  wire              rst,
    input  wire              v_i,
    input  wire [5:0]        n_i,
    input  wire [31:0]       y1,                      // {I16, Q16} of L-LTF symbol 1
    input  wire [31:0]       y2,                      // symbol 2
    input  wire              lit,                     // lit tone
    input  wire              neg,                     // LTS sign -1
    input  wire [44:0]       rcp,                     // R
    output reg               v_o,
    output reg  [5:0]        n_o,
    output wire [4*XW-1:0]   x                        // x[c] at [XW c +: XW], c = H1r H1i H2r H2i
);
function signed [16:0] hsg;                           // LTS sign * y (0 on unlit bins)
    input [15:0] y; input lt; input ng;
    reg signed [16:0] yx;
    begin
        yx  = {y[15], y};
        hsg = !lt ? 17'sd0 : ng ? -yx : yx;
    end
endfunction
function signed [XW-1:0] satx;                        // sat_XW(rnd(p, 28))
    input signed [62:0] p;
    reg   signed [62:0] q;
    begin
        q = (p + 63'sd134217728) >>> 28;
        satx = (q > $signed({{(63-XW){1'b0}}, {(XW-1){1'b1}}})) ? {1'b0, {(XW-1){1'b1}}} :
               (q < -$signed({{(63-XW){1'b0}}, 1'b1, {(XW-1){1'b0}}})) ? {1'b1, {(XW-1){1'b0}}} : q[XW-1:0];
    end
endfunction
reg                  a_v;  reg [5:0] a_n;
reg  signed [16:0]   a_h [0:3];                       // stage 1: H
reg                  b_v;  reg [5:0] b_n;
reg  signed [62:0]   b_p [0:3];                       // stage 2: H R
reg  signed [XW-1:0] c_x [0:3];                       // stage 3: x
integer c;
always @(posedge clk) begin
    if (rst) begin
        a_v <= 1'b0; b_v <= 1'b0; v_o <= 1'b0;
    end else begin
        a_v <= v_i;
        if (v_i) begin
            a_n <= n_i;
            a_h[0] <= hsg(y1[31:16], lit, neg); a_h[1] <= hsg(y1[15:0], lit, neg);
            a_h[2] <= hsg(y2[31:16], lit, neg); a_h[3] <= hsg(y2[15:0], lit, neg);
        end
        b_v <= a_v; b_n <= a_n;
        for (c = 0; c < 4; c = c + 1) b_p[c] <= a_h[c] * $signed({1'b0, rcp});
        v_o <= b_v; n_o <= b_n;
        for (c = 0; c < 4; c = c + 1) c_x[c] <= satx(b_p[c]);
    end
end
assign x = {c_x[3], c_x[2], c_x[1], c_x[0]};
endmodule

//-----------------------------------------------------------------------------
// ce_bnn_headwin -- tap window of the head: the chain delivers, for bin n and output o, the 5 partial sums
// u_t(n) = sum_c head_w[o][c][t] in[c][n] (Q.24); u_t(n) contributes to delta[n + 2 - t], so delta[n - 2] is
// complete with u_4(n). delta = sat_DW(rnd(hb 2^14 + sum, 12)), Q.12. Output 1 cycle after the input.
//-----------------------------------------------------------------------------
module ce_bnn_headwin #(
    parameter integer PSW = 44,
    parameter integer WSW = 48,
    parameter integer DW  = 20
) (
    input  wire                 clk,
    input  wire                 rst,
    input  wire                 v_i,
    input  wire [5:0]           n_i,
    input  wire                 o_i,                  // re (0) / im (1)
    input  wire                 q_i,                  // delta[n_i - 2] is a wanted output
    input  wire [5*PSW-1:0]     u,                    // u_t at [PSW t +: PSW]
    input  wire signed [15:0]   hb0,                  // head bias of output 0 / 1, Q.10
    input  wire signed [15:0]   hb1,
    output reg                  v_o,
    output reg                  o_o,
    output reg  [5:0]           n_o,
    output reg  signed [DW-1:0] d
);
wire signed [PSW-1:0] ut [0:4];
genvar gt;
generate for (gt = 0; gt < 5; gt = gt + 1) begin : g_u
    assign ut[gt] = u[gt * PSW +: PSW];
end endgenerate
reg  signed [WSW-1:0] win0 [0:3], win1 [0:3];        // partial deltas of output 0 / 1
wire signed [WSW-1:0] hbias = (o_i ? hb1 : hb0) * 16384;
wire signed [WSW-1:0] wdone = (o_i ? win1[0] : win0[0]) + ut[4];
wire signed [WSW-1:0] wrnd  = (wdone + 48'sd2048) >>> 12;
wire signed [DW-1:0]  wsat  = (wrnd > $signed({{(WSW-DW+1){1'b0}}, {(DW-1){1'b1}}})) ? {1'b0, {(DW-1){1'b1}}} :
                              (wrnd < -$signed({{(WSW-DW){1'b0}}, 1'b1, {(DW-1){1'b0}}})) ? {1'b1, {(DW-1){1'b0}}} : wrnd[DW-1:0];
always @(posedge clk) begin
    if (rst) begin
        v_o <= 1'b0;
    end else begin
        v_o <= 1'b0;
        if (v_i) begin
            if (o_i) begin
                win1[0] <= win1[1] + ut[3]; win1[1] <= win1[2] + ut[2]; win1[2] <= win1[3] + ut[1]; win1[3] <= hbias + ut[0];
            end else begin
                win0[0] <= win0[1] + ut[3]; win0[1] <= win0[2] + ut[2]; win0[2] <= win0[3] + ut[1]; win0[3] <= hbias + ut[0];
            end
            v_o <= q_i; o_o <= o_i; n_o <= n_i - 6'd2; d <= wsat;
        end
    end
end
endmodule

//-----------------------------------------------------------------------------
// ce_bnn_out -- out = base + (1 - g) delta and h = out rms:
//   stage 1: (32768 - g_q15) delta, bs; stage 2: out = rnd((bs << 14) + that, 11), Q.16;
//   stage 3: out rms_q; h = sat16(round_half_even(out rms_q / 2^32)) (combinational from stage 3)
// bs (Q.13 = 2 base) is the base word of bin n_i, output o_i, read with v_i.
//-----------------------------------------------------------------------------
module ce_bnn_out #(
    parameter integer XW = 18,
    parameter integer DW = 20
) (
    input  wire                 clk,
    input  wire                 rst,
    input  wire                 v_i,
    input  wire                 o_i,
    input  wire [5:0]           n_i,
    input  wire signed [DW-1:0] d,                    // delta, Q.12
    input  wire signed [XW:0]   bs,                   // x0 + x2 / x1 + x3, Q.13
    input  wire [16:0]          ng,                   // g_q15, 0..32768
    input  wire [31:0]          rms_q,                // floor(2^16 rms)
    output reg                  v_o,                  // stage 3
    output reg                  o_o,
    output reg  [5:0]           n_o,
    output wire signed [15:0]   h,
    // observation (trace)
    output reg                  out_v,                // stage 2: out
    output reg                  out_o,
    output reg  [5:0]           out_n,
    output reg  signed [29:0]   out_q,                // Q.16
    output reg  signed [62:0]   hp                    // stage 3: out rms_q (h 2^32)
);
reg                  v1, o1;  reg [5:0] n1;
reg  signed [37:0]   p1;                              // (32768 - g) delta, Q.27
reg  signed [XW:0]   bs1;
wire signed [17:0]   omg = 18'sd32768 - $signed({1'b0, ng});
wire signed [31:0]   hq  = hp >>> 32;                 // floor(out rms / 2^32)
wire [31:0]          hf  = hp[31:0];
wire signed [31:0]   hr  = ((hf > 32'h80000000) || (hf == 32'h80000000 && hq[0])) ? hq + 32'sd1 : hq;
assign h = (hr > 32'sd32767) ? 16'sd32767 : (hr < -32'sd32768) ? -16'sd32768 : hr[15:0];
always @(posedge clk) begin
    if (rst) begin
        v1 <= 1'b0; out_v <= 1'b0; v_o <= 1'b0;
    end else begin
        v1 <= v_i; o1 <= o_i; n1 <= n_i; p1 <= omg * d; bs1 <= bs;
        out_v <= v1; out_o <= o1; out_n <= n1;
        out_q <= ((bs1 * 38'sd16384) + p1 + 38'sd1024) >>> 11;
        v_o <= out_v; o_o <= out_o; n_o <= out_n; hp <= out_q * $signed({1'b0, rms_q});
    end
end
endmodule
