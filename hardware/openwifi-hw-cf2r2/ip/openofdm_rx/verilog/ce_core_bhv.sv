// SPDX-License-Identifier: Apache-2.0
`timescale 1ns/1ns
`include "ce_core_rtl_defs.vh"
//=============================================================================
// ce_core_bhv.sv -- behavioural fixed-point model of the ce_core RTL (simulation only, not synthesisable)
//   Same ports and trace (ce_core_trace.vh) as ce_core_rtl.v. Selected with
//     `define CE_RTL_MODULE ce_core_bhv   `define CE_RTL_NAME "ce_core_bhv"      (cosim_defs.v)
//   Uses:
//     - self-test of the cross-checker in ce_core_dpi.sv: every tensor of the pipeline is traced, so every
//       isolated check runs; CE_BHV_FAULT injects one datapath / protocol bug and the checker has to report it
//       at that stage (1..8, see below)
//     - executable example of the trace usage and of one choice of fixed-point formats (F_* parameters):
//       each stage output is rounded to 2^-F (round half up), the H error vs the C++ float model is reported
//       by the checker per run
//   Timing = the C++ core of ce_core_dpi.sv: reads bins 0..63 (1-cycle synchronous read), computes at
//   cycle 65 (zero time), writes H from cycle LAT-64, done at LAT.
//   MODE 0: LS average (round half to even, int16 saturation = ce_core_rtl.v MODE 0); otherwise the network.
//   Estimator: the float formula on the quantised x (not the exact integer arithmetic of ce_core_rtl.v), gate
//   with the exact mu / gate_s of bnn_snr.mem.
//
//   CE_BHV_FAULT (layer L = CE_BHV_FAULT_L):
//     1 POP(L) ch 5 bin 7 + 2          2 AFF(L) ch 3 + 8 LSB (all bins)      3 RSign(L) bit ch 9 bin 20 flipped
//     4 bins 10 / 11 swapped on write   5 bin 63 never written                6 done one cycle early
//     7 RPReLU(L) ch 2 slope negated    8 STEM ch 1 bin 0 + 4 LSB
//=============================================================================
`ifndef CE_BHV_FAULT
  `define CE_BHV_FAULT 0
`endif
`ifndef CE_BHV_FAULT_L
  `define CE_BHV_FAULT_L 5
`endif

module ce_core_bhv #(
    parameter integer MODE    = 1,
    parameter integer LAT     = 130,     // start -> done (>= 130)
    parameter integer F_RMS   = 8,       // fraction bits: rms (y scale)
    parameter integer F_X     = 12,      //   x = H / rms  (base: F_X + 1)
    parameter integer F_ACT   = 10,      //   stem, affine, RPReLU, residual stream
    parameter integer F_BNO   = 12,      //   bn_out
    parameter integer F_HEAD  = 12,      //   head output delta
    parameter integer F_OUT   = 16,      //   out = base + (1-g) delta
    parameter integer F_HOUT  = 20,      //   out * rms (y scale, before rounding to int16)
    parameter integer FAULT   = `CE_BHV_FAULT,
    parameter integer FAULT_L = `CE_BHV_FAULT_L
) (
    input  wire        clk,
    input  wire        rst,
    input  wire        start,
    output reg  [5:0]  y_raddr,
    input  wire [31:0] y1_rdata,
    input  wire [31:0] y2_rdata,
    output reg         h_we,
    output reg  [5:0]  h_waddr,
    output reg  [31:0] h_wdata,
    output reg         done,
    output reg  [31:0] noise_est,
    output reg         noise_est_stb,
    output reg  [15:0] snr_hat_q4,
    output reg  [15:0] g_q15,
    output reg  [31:0] call_cnt
);

`include "ce_core_trace.vh"

localparam [63:0] MASK = `CE_TONE_MASK;
localparam [63:0] NEG  = `CE_LTS_NEG;

//---------------------------------------------------------------------------
// parameters (bnn_params/*.mem, decoded to the exact quantised values)
//---------------------------------------------------------------------------
logic [63:0]                          w_rom   [0:`CE_ROM_W-1];
logic [`CE_PW_ACT-1:0]                rs_rom  [0:`CE_ROM_RS-1];
logic [2*`CE_PW_ACT+`CE_PW_SLOPE-1:0] act_rom [0:`CE_ROM_ACT-1];
logic [`CE_PW_SCALE+`CE_PW_ACT-1:0]   aff_rom [0:`CE_ROM_AFF-1];
logic [`CE_PW_FP-1:0]                 fp_rom  [0:`CE_ROM_FP-1];
logic [`CE_PW_SNR-1:0]                sn_rom  [0:`CE_ROM_SNR-1];   // gate constants (exact, bnn_snr.mem)
real  q_mu, q_gs;
real  q_beta [0:`CE_ROM_RS-1];
real  q_gam  [0:`CE_ROM_ACT-1];
real  q_zet  [0:`CE_ROM_ACT-1];
real  q_slp  [0:`CE_ROM_ACT-1];
real  q_scl  [0:`CE_ROM_AFF-1];
real  q_bia  [0:`CE_ROM_AFF-1];
real  q_fp   [0:`CE_ROM_FP-1];

function automatic real sx(logic [63:0] raw, int w, int f);          // sign-extend w bits, / 2^f
    longint v;
    v = longint'(raw & ((64'd1 << w) - 64'd1));
    if (raw[w-1]) v = v - longint'(64'd1 << w);
    return real'(v) / (2.0 ** f);
endfunction

initial begin : p_load
    int i;
    $readmemh({`CE_PARAM_DIR, "bnn_weights.mem"},   w_rom);
    $readmemh({`CE_PARAM_DIR, "bnn_rsign.mem"},     rs_rom);
    $readmemh({`CE_PARAM_DIR, "bnn_rprelu.mem"},    act_rom);
    $readmemh({`CE_PARAM_DIR, "bnn_affine.mem"},    aff_rom);
    $readmemh({`CE_PARAM_DIR, "bnn_fp_layers.mem"}, fp_rom);
    $readmemh({`CE_PARAM_DIR, "bnn_snr.mem"},       sn_rom);
    q_mu = sx(64'(sn_rom[`CE_SNR_MU]), `CE_PW_SNR, `CE_PF_SNR);
    q_gs = sx(64'(sn_rom[`CE_SNR_GS]), `CE_PW_SNR, `CE_PF_SNR);
    for (i = 0; i < `CE_ROM_RS; i++) q_beta[i] = sx(64'(rs_rom[i]), `CE_PW_ACT, `CE_PF_ACT);
    for (i = 0; i < `CE_ROM_ACT; i++) begin
        q_gam[i] = sx(64'(act_rom[i]) >> (`CE_PW_ACT + `CE_PW_SLOPE), `CE_PW_ACT,   `CE_PF_ACT);
        q_zet[i] = sx(64'(act_rom[i]) >> `CE_PW_SLOPE,                `CE_PW_ACT,   `CE_PF_ACT);
        q_slp[i] = sx(64'(act_rom[i]),                                `CE_PW_SLOPE, `CE_PF_SLOPE);
    end
    for (i = 0; i < `CE_ROM_AFF; i++) begin
        q_scl[i] = sx(64'(aff_rom[i]) >> `CE_PW_ACT, `CE_PW_SCALE, `CE_PF_SCALE);
        q_bia[i] = sx(64'(aff_rom[i]),              `CE_PW_ACT,   `CE_PF_ACT);
    end
    for (i = 0; i < `CE_ROM_FP; i++) begin
        if ((i < `CE_FP_STEM_B) || (i >= `CE_FP_HEAD_W && i < `CE_FP_HEAD_B)) q_fp[i] = sx(64'(fp_rom[i]), `CE_PW_W,   `CE_PF_W);
        else                                                                  q_fp[i] = sx(64'(fp_rom[i]), `CE_PW_ACT, `CE_PF_ACT);
    end
    $display("%m: ce_core_bhv MODE %0d LAT %0d formats rms %0d x %0d act %0d bno %0d head %0d out %0d hout %0d, fault %0d (layer %0d)",
             MODE, LAT, F_RMS, F_X, F_ACT, F_BNO, F_HEAD, F_OUT, F_HOUT, FAULT, FAULT_L);
end

//---------------------------------------------------------------------------
// fixed-point helpers
//---------------------------------------------------------------------------
function automatic real qz(real v, int f);                           // round to 2^-f, half up
    return $floor(v * (2.0 ** f) + 0.5) / (2.0 ** f);
endfunction
function automatic longint qi(real v, int f);                        // integer of a value already on the 2^-f grid
    return longint'(v * (2.0 ** f));
endfunction
function automatic int sgn(int k); return !MASK[k] ? 0 : (NEG[k] ? -1 : 1); endfunction
function automatic int dil(int L, int o);
    int d1[8], d2[8];
    d1 = '{1, 2, 3, 4, 6, 8, 11, 16}; d2 = '{2, 3, 4, 6, 8, 10, 14, 16};
    return (L % 2 == 0) ? d1[o / 8] : d2[o / 8];
endfunction
function automatic real rprelu(int L, int c, real z);
    real v, s;
    v = z - q_gam[L * 64 + c];
    s = q_slp[L * 64 + c];
    if (FAULT == 7 && L == FAULT_L && c == 2) s = -s;
    return ((v > 0.0) ? v : s * v) + q_zet[L * 64 + c];
endfunction
function automatic int rhe16(real v);                                // round half to even + int16 saturation
    real f; longint k;
    f = $floor(v); k = longint'(f);
    if (v - f > 0.5) k = k + 1; else if (v - f == 0.5 && (k % 2 != 0)) k = k + 1;
    if (k > 32767) k = 32767; if (k < -32768) k = -32768;
    return int'(k);
endfunction

//---------------------------------------------------------------------------
// model state
//---------------------------------------------------------------------------
int  yb [0:3][0:63];                   // y1_i y1_q y2_i y2_q as read
int  hw_i [0:63], hw_q [0:63];         // H to write
real x  [0:3][0:63];
real bs [0:1][0:63];
real r  [0:63][0:63];                  // residual stream
real hb [0:63][0:63];                  // block-internal activation
real zz [0:63][0:63];
real fo [0:65][0:63];                  // head input [bn_out; g*base]
real dl [0:1][0:63];
logic [63:0] A [0:63];
int  Pn [0:63][0:63];
longint ne_i;
int  snr_i, g_i;

// RSign + binary conv + affine of layer L on src (64 x 64), result in zz (quantised F_ACT)
task automatic bin_layer(input int L, input bit from_r);
    int c, n, o, t, nn, d;
    real v;
    for (n = 0; n < 64; n++) begin
        A[n] = 64'd0;
        for (c = 0; c < 64; c++) begin
            v = from_r ? r[c][n] : hb[c][n];
            if (v - q_beta[L * 64 + c] >= 0.0) A[n][c] = 1'b1;
        end
        if (FAULT == 3 && L == FAULT_L && n == 20) A[n][9] = ~A[n][9];
        trace_bits(`TR_RS(L), n, A[n]);
    end
    for (o = 0; o < 64; o++) begin
        d = dil(L, o);
        for (n = 0; n < 64; n++) begin
            Pn[o][n] = 0;
            for (t = 0; t < 3; t++) begin
                nn = (n + (t - 1) * d + 64) % 64;
                Pn[o][n] = Pn[o][n] + 64 - 2 * $countones(w_rom[(L * 64 + o) * 3 + t] ^ A[nn]);
            end
            if (FAULT == 1 && L == FAULT_L && o == 5 && n == 7) Pn[o][n] = Pn[o][n] + 2;
            trace_val(`TR_POP(L), o, n, 0, Pn[o][n]);
            zz[o][n] = qz(q_scl[L * 64 + o] * Pn[o][n] + q_bia[L * 64 + o], F_ACT);
            if (FAULT == 2 && L == FAULT_L && o == 3) zz[o][n] = zz[o][n] + 8.0 / (2.0 ** F_ACT);
            trace_val(`TR_AFF(L), o, n, F_ACT, qi(zz[o][n], F_ACT));
        end
    end
endtask

task automatic model_run();
    int  c, n, k, t, nn, b, L;
    real ps, ar, ai, rms, P, Cr, Ci, Ca, D, rr, snr, z, g, acc, v, ne;
    // ---- pre-processing: H = sign * y, rms, x ----
    ps = 0.0;
    for (k = 0; k < 64; k++) begin
        for (c = 0; c < 4; c++) begin
            trace_val(`TR_YIN, c, k, 0, yb[c][k]);
            trace_val(`TR_HSGN, c, k, 0, sgn(k) * yb[c][k]);
        end
        if (MASK[k]) begin
            ar = 0.5 * sgn(k) * (yb[0][k] + yb[2][k]); ai = 0.5 * sgn(k) * (yb[1][k] + yb[3][k]);
            ps = ps + ar * ar + ai * ai;
        end
    end
    rms = qz($sqrt(ps / 52.0), F_RMS);
    if (rms < 1.0 / (2.0 ** F_RMS)) rms = 1.0 / (2.0 ** F_RMS);
    trace_val(`TR_SCAL, `TR_SC_RMS, 0, F_RMS, qi(rms, F_RMS));
    for (c = 0; c < 4; c++) for (k = 0; k < 64; k++) begin
        x[c][k] = qz(sgn(k) * yb[c][k] / rms, F_X);
        trace_val(`TR_X, c, k, F_X, qi(x[c][k], F_X));
    end
    // ---- pc estimator (on x), gate ----
    P = 0.0; Cr = 0.0; Ci = 0.0;
    for (k = 0; k < 64; k++) if (MASK[k]) begin
        P  = P + x[0][k] * x[0][k] + x[1][k] * x[1][k] + x[2][k] * x[2][k] + x[3][k] * x[3][k];
        Cr = Cr + x[0][k] * x[2][k] + x[1][k] * x[3][k];
        Ci = Ci + x[1][k] * x[2][k] - x[0][k] * x[3][k];
    end
    Ca = $sqrt(Cr * Cr + Ci * Ci);
    D  = P - 2.0 * Ca; if (D < 1e-9) D = 1e-9;
    rr = 2.0 * Ca / D; if (rr < 1e-3) rr = 1e-3; if (rr > 1e6) rr = 1e6;
    snr = qz(10.0 * $log10(rr), 4);
    D   = qz(D, 20);
    z   = (snr - q_mu) / q_gs;                                      // gate constants of the RTL (bnn_snr.mem)
    g   = qz(1.0 / (1.0 + $exp(-z)), 15);
    ne  = qz(D * rms * rms, 0);
    trace_val(`TR_SCAL, `TR_SC_SNR, 0, 4, qi(snr, 4));
    trace_val(`TR_SCAL, `TR_SC_D, 0, 20, qi(D, 20));
    trace_val(`TR_SCAL, `TR_SC_Z, 0, 12, qi(qz(z, 12), 12));
    trace_val(`TR_SCAL, `TR_SC_G, 0, 15, qi(g, 15));
    trace_val(`TR_SCAL, `TR_SC_NE, 0, 0, qi(ne, 0));
    ne_i  = (ne > 4294967295.0) ? 64'd4294967295 : longint'(ne);
    snr_i = int'(qi(snr, 4));
    g_i   = int'(qi(g, 15));
    for (c = 0; c < 2; c++) for (k = 0; k < 64; k++) begin
        bs[c][k] = (x[c][k] + x[c + 2][k]) / 2.0;                   // exact on the 2^-(F_X+1) grid
        trace_val(`TR_BASE, c, k, F_X + 1, qi(bs[c][k], F_X + 1));
    end
    // ---- MODE 0: LS average ----
    if (MODE == 0) begin
        for (k = 0; k < 64; k++) begin
            ar = MASK[k] ? sgn(k) * (yb[0][k] + yb[2][k]) / 2.0 : 0.0;
            ai = MASK[k] ? sgn(k) * (yb[1][k] + yb[3][k]) / 2.0 : 0.0;
            trace_val(`TR_HOUT, 0, k, 1, qi(ar, 1)); trace_val(`TR_HOUT, 1, k, 1, qi(ai, 1));
            hw_i[k] = rhe16(ar); hw_q[k] = rhe16(ai);
        end
        return;
    end
    // ---- stem ----
    for (c = 0; c < 64; c++) for (n = 0; n < 64; n++) begin
        acc = q_fp[`CE_FP_STEM_B + c];
        for (k = 0; k < 4; k++) for (t = 0; t < 5; t++)
            acc = acc + q_fp[`CE_FP_STEM_W + (c * 4 + k) * 5 + t] * x[k][(n + t + 62) % 64];
        r[c][n] = qz(acc, F_ACT);
        if (FAULT == 8 && c == 1 && n == 0) r[c][n] = r[c][n] + 4.0 / (2.0 ** F_ACT);
        trace_val(`TR_STEM, c, n, F_ACT, qi(r[c][n], F_ACT));
    end
    // ---- 7 residual blocks ----
    for (b = 0; b < 7; b++) begin
        L = 2 * b;
        bin_layer(L, 1'b1);                                          // RSign(r), conv1, affine -> zz
        for (c = 0; c < 64; c++) for (n = 0; n < 64; n++) begin
            hb[c][n] = qz(rprelu(L, c, zz[c][n]), F_ACT);
            trace_val(`TR_ACT(L), c, n, F_ACT, qi(hb[c][n], F_ACT));
        end
        L = 2 * b + 1;
        bin_layer(L, 1'b0);                                          // RSign(h), conv2, affine -> zz
        for (c = 0; c < 64; c++) for (n = 0; n < 64; n++) begin
            v = r[c][n] + zz[c][n];                                  // exact
            trace_val(`TR_RES(b), c, n, F_ACT, qi(v, F_ACT));
            r[c][n] = qz(rprelu(L, c, v), F_ACT);
            trace_val(`TR_ACT(L), c, n, F_ACT, qi(r[c][n], F_ACT));
        end
    end
    // ---- bn_out, head ----
    for (c = 0; c < 64; c++) for (n = 0; n < 64; n++) begin
        fo[c][n] = qz(q_scl[14 * 64 + c] * r[c][n] + q_bia[14 * 64 + c], F_BNO);
        trace_val(`TR_BNOUT, c, n, F_BNO, qi(fo[c][n], F_BNO));
    end
    for (c = 0; c < 2; c++) for (n = 0; n < 64; n++) fo[64 + c][n] = g * bs[c][n];
    for (c = 0; c < 2; c++) for (n = 0; n < 64; n++) begin
        acc = q_fp[`CE_FP_HEAD_B + c];
        for (k = 0; k < 66; k++) for (t = 0; t < 5; t++)
            acc = acc + q_fp[`CE_FP_HEAD_W + (c * 66 + k) * 5 + t] * fo[k][(n + t + 62) % 64];
        dl[c][n] = qz(acc, F_HEAD);
        trace_val(`TR_DELTA, c, n, F_HEAD, qi(dl[c][n], F_HEAD));
    end
    // ---- out = base + (1-g) delta, h = out * rms ----
    for (c = 0; c < 2; c++) for (n = 0; n < 64; n++) begin
        v = qz(bs[c][n] + (1.0 - g) * dl[c][n], F_OUT);
        trace_val(`TR_OUT, c, n, F_OUT, qi(v, F_OUT));
        v = MASK[n] ? qz(v * rms, F_HOUT) : 0.0;
        trace_val(`TR_HOUT, c, n, F_HOUT, qi(v, F_HOUT));
        if (c == 0) hw_i[n] = rhe16(v); else hw_q[n] = rhe16(v);
    end
endtask

//---------------------------------------------------------------------------
// timing engine (= the C++ core of ce_core_dpi.sv)
//---------------------------------------------------------------------------
localparam integer WR_START = LAT - 64;
reg [31:0] cyc;
reg        busy;
integer    wa, wd;
initial if (LAT < 130) $fatal(1, "ce_core_bhv: LAT=%0d too small (need >= 130)", LAT);

always @(posedge clk) begin
    if (rst) begin
        busy <= 1'b0; cyc <= 0; y_raddr <= 6'd0;
        h_we <= 1'b0; h_waddr <= 6'd0; h_wdata <= 32'd0; done <= 1'b0;
        noise_est <= 32'd0; noise_est_stb <= 1'b0; snr_hat_q4 <= 16'd0; g_q15 <= 16'd0; call_cnt <= 32'd0;
    end else begin
        h_we <= 1'b0; done <= 1'b0; noise_est_stb <= 1'b0;
        if (!busy) begin
            if (start) begin busy <= 1'b1; cyc <= 0; y_raddr <= 6'd0; trace_start; end
        end else begin
            cyc <= cyc + 1;
            if (cyc < 63) y_raddr <= cyc[5:0] + 6'd1;
            if (cyc >= 1 && cyc <= 64) begin
                yb[0][cyc - 1] = $signed(y1_rdata[31:16]); yb[1][cyc - 1] = $signed(y1_rdata[15:0]);
                yb[2][cyc - 1] = $signed(y2_rdata[31:16]); yb[3][cyc - 1] = $signed(y2_rdata[15:0]);
            end
            if (cyc == 65) begin
                model_run();
                noise_est <= ne_i[31:0]; snr_hat_q4 <= snr_i[15:0]; g_q15 <= g_i[15:0];
                noise_est_stb <= 1'b1; call_cnt <= call_cnt + 1;
            end
            if (cyc >= WR_START && cyc < WR_START + 64) begin
                wa = cyc - WR_START;                                 // address; data of bin wd
                wd = wa;
                if (FAULT == 4 && wa == 10) wd = 11; else if (FAULT == 4 && wa == 11) wd = 10;
                h_we    <= !(FAULT == 5 && wa == 63);
                h_waddr <= wa[5:0];
                h_wdata <= {hw_i[wd][15:0], hw_q[wd][15:0]};
            end
            if (cyc == LAT - ((FAULT == 6) ? 1 : 0)) done <= 1'b1;
            if (cyc == LAT) busy <= 1'b0;
        end
    end
end

endmodule
