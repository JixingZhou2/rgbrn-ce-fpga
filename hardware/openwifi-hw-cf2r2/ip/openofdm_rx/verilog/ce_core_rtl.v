// SPDX-License-Identifier: Apache-2.0
`timescale 1ns/1ns
`include "ce_core_rtl_defs.vh"
//=============================================================================
// ce_core_rtl.v -- RTL channel-estimation core = the RTL version of ce_core_run_dpi
//   (pc SNR estimator + gate + s16mr_pc binary TCN), same ports as ce_core_dpi.sv, drop-in for chan_est.v
//
// MODE 0  LS average (network bypassed): bit-exact with the C++ mode 0
// MODE 1  the network, bit-exact with the C++ fixed-point model (ce_core_model.cpp, CE_MODE_FIXED = 2):
//         pre-processing (rms, x, base), stem, 14 binary layers, bn_out, head, out = base + (1-g) delta, h = out rms
//         (integer semantics in the C++ file and in README_rtlbnn.md); noise_est / snr_hat_q4 / g_q15 from the pc
//         estimator ce_snr_pc (equal to the C++ outputs of every mode)
//
// files and module hierarchy
//   ce_core_rtl.v     ce_core_rtl: control (LTF read, LS, H writes), parameter ROMs, network engine sequencer,
//                     x rings, bitmap rings A / B with the tap selection, g * base, and the instances
//     u_snr           ce_snr_pc        ce_snr_pc.v        pc SNR estimator + gate: noise_est, snr_hat_q4, g_q15, X
//     u_rms           ce_bnn_rms       ce_bnn_prepost.v   X -> rms_q = floor(2^16 rms), R = floor(2^56 / rms_q)
//     u_xn            ce_bnn_xnorm     ce_bnn_prepost.v   x = sat(rnd(H R, 28)) -> x rings, base
//     g_pe[i].u_pe    ce_bnn_pe        ce_bnn_pe.v        64 PEs (output channel i of the stem and the binary layers,
//                                                         input channel i of the head):
//       u_stem          ce_bnn_stem                        stem conv MAC
//       u_layer         ce_bnn_blayer    ce_bnn_pe.v       binary layer datapath:
//         u_conv          ce_bnn_binconv                     binary conv (XNOR-popcount), 3 x ce_bnn_popcount
//         u_bn            ce_bnn_bn                          BN (affine)
//         u_res           ce_bnn_resadd                      residual add (odd layers)
//         u_act           ce_bnn_rprelu                      RPReLU
//       u_rsign         ce_bnn_rsign                       RSign of the next layer
//       u_bnout         ce_bnn_bnout                       bn_out
//       u_ram           ce_bnn_resram                      residual RAM 64 x 24 bit
//       u_head          ce_bnn_head_tap                    head chain stage
//     u_gb64, u_gb65  ce_bnn_head_tap                      head chain stages of the g * base channels 64 / 65
//     u_win           ce_bnn_headwin   ce_bnn_prepost.v   head tap window -> delta
//     u_out           ce_bnn_out       ce_bnn_prepost.v   out = base + (1 - g) delta, h = out rms -> hout
//   (operator modules ce_bnn_popcount .. ce_bnn_resram: ce_bnn_layers.v)
//
// interface contract (frozen; chan_est.v instantiates ce_core_dpi with these ports)
//   start      1-cycle pulse: both L-LTF symbols are in chan_est's capture buffers. Ignored while busy.
//   y_raddr    capture-buffer read address; y1_rdata / y2_rdata = {I16,Q16} of that bin ONE cycle later.
//   h_we ...   write port of chan_est's H RAM (hmem, read by the equalizer). All 64 bins must be written,
//              unlit bins (0, 27..37) with 0. A bin may be written more than once (EARLY_LS).
//   done       1-cycle pulse one cycle after the last h_we of the run.
//   noise_est / snr_hat_q4 (Q11.4 dB) / g_q15 (Q0.15), strobed by noise_est_stb once per run, before done.
//   latency    cycle +N = N clock cycles after the cycle in which start is high (the numbers printed by the checker,
//              whose "lat" is the done cycle - 2). The equalizer reads H from about +336 (L-SIG symbol).
//              MODE 0: bins 0..62 written at +69..+131, bin 63 at +274 after the estimator (H complete), done at +275.
//              MODE 1, EARLY_LS = 1 (default): the LS estimate is written at +67..+130 (H complete at +130, used for
//              L-SIG / HT-SIG), scalars at +273; the network estimate replaces it on the 52 lit bins in one burst at
//              +1712..+1774 (bins 1..26, 38..63), done at +1775 (lat 1773), before the HT-LTF (about +1936) and the
//              first HT data symbol (about +2296); bins 27/28/36/37 (chan_est's HT-LTF edge tones) are never written
//              late.
//              MODE 1, EARLY_LS = 0: all 64 bins written once, after the network (+1711..+1774), done at +1775.
//
// network datapath (MODE 1), 100 MHz, cycles as above (data-independent):
//   +69   X = sum |H1+H2|^2 from the estimator's sums -> PRE: X / 13 (radix 4, 20 cycles), rms_q = isqrt(X 2^28 / 13)
//         (2 bits per cycle, 16), R = 2^56 / rms_q (2 bits per cycle, 29), x = sat(rnd(H R, 28)) for the 64 bins
//         (4 multipliers, 64 + 4) -> x rings (4 channels x 64 bins), base bs = x0 + x2 / x1 + x3
//   +202  STEM: 64 bins x 4 input channels, 64 PEs (one per output channel) x 5 multipliers (taps), x taps broadcast
//         from the rotating x rings -> r into the PE's residual RAM, RSign bits of layer 0 into bitmap ring A
//   +464  14 binary layers, 64 + 10 cycles each: the input bitmap ring rotates one bin per cycle, fixed taps
//         (A[n-d], A[n], A[n+d], d = dilation of the channel group) -> XNOR-popcount of 3 x 64 bits per PE ->
//         affine, residual add (odd layers), RPReLU -> RSign bits of the next layer into the other ring
//         (double-buffered bitmap rings A / B); layer 13 writes bn_out f into the residual RAM
//   +1501 HEAD: systolic chain through the 64 PEs + 2 g*base stages, 5 partial sums (one per tap), 2 cycles per bin
//         (delta re / im), 68 bins (62, 63, 0..63, 0, 1), window of the 5 taps -> delta, out, h -> hout (+1709)
//   +1710 hout -> H RAM (lit bins), done
//   multipliers: 14 per PE (stem 5, head 5, BN 1, RPReLU 1, bn_out 2), x 4 x 3, g * base 1 + 10, out 1 + 4,
//   estimator; LUT RAM: residual RAMs 64 x 64 x 24 bit; flip-flop rings 2 x 4096 (bitmaps) + 4608 (x)
//
// verification: ce_core_dpi.sv instantiates this core when CE_IMPL_VAL = 1 (shadow) or 2 (drives chan_est); with
//   CE_REF_MODE_VAL 2 the checker compares H, scalars and every traced tensor with the C++ fixed-point model
//   (exact); with the float model (mode 1) as reference it reports the quantisation error. Log: ce_xcheck.txt.
//=============================================================================
module ce_core_rtl #(
    parameter integer MODE     = 1,    // 0 = LS average (network bypassed), otherwise the network
    parameter integer EARLY_LS = 1,    // 1 (MODE != 0): write the LS estimate right after reading the LTFs
    parameter integer STUB_CYC = 1     // cycles of the MODE 0 pass-through states (>= 1)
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

localparam [15:0] STUB_INIT = STUB_CYC - 1;
localparam integer FA  = `CE_FX_ACT;       // activation fraction bits
localparam integer AW  = `CE_FW_ACT;       // activation width
localparam integer XW  = `CE_FW_X;         // x width (Q.12)
localparam integer FW  = `CE_FW_BNO;       // bn_out width (Q.12)
localparam integer DW  = `CE_FW_HEAD;      // delta width (Q.12)
localparam integer PSW = 44;               // head chain partial sums
localparam integer WSW = 48;               // head window sums
initial begin
    if (STUB_CYC < 1) $display("ce_core_rtl: STUB_CYC must be >= 1 (is %0d)", STUB_CYC);
    if (FA < 10 || FA > 12) $display("ce_core_rtl: CE_FX_ACT = %0d not supported (10..12)", FA);
end

//-----------------------------------------------------------------------------
// parameter ROMs (formats and address maps: ce_core_rtl_defs.vh, bnn_params/README_bnn_params.md)
//-----------------------------------------------------------------------------
reg [63:0]                          w_rom   [0:`CE_ROM_W-1];     // binary weights, bit c = input channel c (1 = +1)
reg [`CE_PW_ACT-1:0]                rs_rom  [0:`CE_ROM_RS-1];    // RSign beta
reg [2*`CE_PW_ACT+`CE_PW_SLOPE-1:0] act_rom [0:`CE_ROM_ACT-1];   // RPReLU {gamma, zeta, slope}
reg [`CE_PW_SCALE+`CE_PW_ACT-1:0]   aff_rom [0:`CE_ROM_AFF-1];   // {scale, bias}; layer 14 = bn_out
reg [`CE_PW_FP-1:0]                 fp_rom  [0:`CE_ROM_FP-1];    // stem / head weights and biases, mu, gate_s
initial begin
    $readmemh({`CE_PARAM_DIR, "bnn_weights.mem"},   w_rom);
    $readmemh({`CE_PARAM_DIR, "bnn_rsign.mem"},     rs_rom);
    $readmemh({`CE_PARAM_DIR, "bnn_rprelu.mem"},    act_rom);
    $readmemh({`CE_PARAM_DIR, "bnn_affine.mem"},    aff_rom);
    $readmemh({`CE_PARAM_DIR, "bnn_fp_layers.mem"}, fp_rom);
end

localparam [63:0] TONE_MASK = `CE_TONE_MASK;
localparam [63:0] LTS_NEG   = `CE_LTS_NEG;


//-----------------------------------------------------------------------------
// control
//-----------------------------------------------------------------------------
localparam [3:0] S_IDLE  = 4'd0,
                 S_LOAD  = 4'd1,   // read the 64 LTF bins: y_raddr 0..63, data one cycle later (LS and the estimator
                                   //   sums on the fly)
                 S_EARLY = 4'd2,   // EARLY_LS (MODE 1): write the LS estimate (64 cycles) while the network runs
                 S_PRE   = 4'd3,   // MODE 0 pass-through (STUB_CYC cycles)
                 S_NET   = 4'd4,   // MODE 1: wait for the network (engine below)
                 S_OUT   = 4'd7,   // MODE 0 pass-through (STUB_CYC cycles)
                 S_WRITE = 4'd8,   // write hout into chan_est's H RAM (64 cycles; MODE 1 + EARLY_LS: lit bins only)
                 S_DONE  = 4'd9;

reg [3:0]  st;
reg        busy;
reg [6:0]  cnt;      // bin counter of S_LOAD / S_EARLY / S_WRITE
reg [15:0] stub;     // MODE 0 pass-through counter

reg [31:0] y1buf [0:63];   // L-LTF symbol 1, {I16,Q16} as read
reg [31:0] y2buf [0:63];   // L-LTF symbol 2
reg [31:0] hls   [0:63];   // LS estimate {I16,Q16}, 0 on unlit bins
reg [31:0] hout  [0:63];   // network estimate {I16,Q16} (MODE 1; written by the engine)

// ---- LS of the bin arriving in S_LOAD: (H1 + H2)/2, H = LTS sign * y ----
wire [5:0]         lb     = cnt[5:0] - 6'd1;              // bin of the data on y1_rdata / y2_rdata (cnt 1..64)
wire               lb_lit = TONE_MASK[lb];
wire               lb_neg = LTS_NEG[lb];
wire signed [15:0] y1i = y1_rdata[31:16], y1q = y1_rdata[15:0];
wire signed [15:0] y2i = y2_rdata[31:16], y2q = y2_rdata[15:0];
wire signed [16:0] y1i_x = {y1i[15], y1i}, y1q_x = {y1q[15], y1q};
wire signed [16:0] y2i_x = {y2i[15], y2i}, y2q_x = {y2q[15], y2q};
wire signed [16:0] h1r = !lb_lit ? 17'sd0 : lb_neg ? -y1i_x : y1i_x;   // H1 = sign * y1 (0 on unlit bins)
wire signed [16:0] h1i = !lb_lit ? 17'sd0 : lb_neg ? -y1q_x : y1q_x;
wire signed [16:0] h2r = !lb_lit ? 17'sd0 : lb_neg ? -y2i_x : y2i_x;
wire signed [16:0] h2i = !lb_lit ? 17'sd0 : lb_neg ? -y2q_x : y2q_x;
wire signed [17:0] hs_r = h1r + h2r;                                    // H1 + H2 (= 2 * LS)
wire signed [17:0] hs_i = h1i + h2i;

function signed [15:0] rhe_half;   // round_half_even(v / 2), int16 saturation == C++ sat16(nearbyint(v / 2))
    input signed [17:0] v;
    reg   signed [17:0] q;
    begin
        q = v >>> 1;                                   // floor(v / 2)
        if (v[0] && q[0]) q = q + 18'sd1;              // .5 -> even
        rhe_half = (q > 18'sd32767) ? 16'sd32767 : (q < -18'sd32768) ? -16'sd32768 : q[15:0];
    end
endfunction
wire [31:0] ls_word = {rhe_half(hs_r), rhe_half(hs_i)};

//-----------------------------------------------------------------------------
// pc SNR estimator + gate (ce_snr_pc, ce_snr_pc.v): sums of the bins accumulated during S_LOAD, computed after
// the last bin in parallel with the other stages; est_ok = scalars of this run delivered
//-----------------------------------------------------------------------------
wire               est_done;
wire [31:0]        est_ne;
wire [15:0]        est_sq4, est_g;
wire signed [59:0] est_snr_fx;
wire [55:0]        est_ne_fx;
wire [5:0]         est_ne_frac;
wire [16:0]        est_g_fx;
wire [39:0]        est_xsum;          // X = sum |H1+H2|^2 = 208 rms^2 (y^2 scale), valid 3 cycles after the last bin
reg                est_ok;
wire               ld_go = (st == S_LOAD && cnt == 7'd64);

ce_snr_pc u_snr (
    .clk(clk), .rst(rst),
    .clr(st == S_IDLE && start),
    .acc_en(st == S_LOAD && cnt != 7'd0),
    .h1r(h1r), .h1i(h1i), .h2r(h2r), .h2i(h2i),
    .go(ld_go),
    .busy(), .done(est_done),
    .noise_est(est_ne), .snr_q4(est_sq4), .g_q15(est_g),
    .snr_fx(est_snr_fx), .ne_fx(est_ne_fx), .ne_frac(est_ne_frac), .g_fx(est_g_fx), .xsum(est_xsum)
);

// network engine handshake (engine below)
reg        net_ok;            // network estimate of this run in hout
wire       net_done;

always @(posedge clk) begin
    if (rst) begin
        st <= S_IDLE; busy <= 1'b0; cnt <= 7'd0; stub <= 16'd0;
        y_raddr <= 6'd0; h_we <= 1'b0; h_waddr <= 6'd0; h_wdata <= 32'd0; done <= 1'b0;
        noise_est <= 32'd0; noise_est_stb <= 1'b0; snr_hat_q4 <= 16'd0; g_q15 <= 16'd0;
        call_cnt <= 32'd0; est_ok <= 1'b0; net_ok <= 1'b0;
    end else begin
        h_we          <= 1'b0;
        done          <= 1'b0;
        noise_est_stb <= 1'b0;
        if (est_done) begin                            // estimator outputs of this run (once per run)
            noise_est <= est_ne; snr_hat_q4 <= est_sq4; g_q15 <= est_g; noise_est_stb <= 1'b1; est_ok <= 1'b1;
        end
        if (net_done) net_ok <= 1'b1;
        case (st)
        S_IDLE: begin
            if (start) begin
                busy <= 1'b1; cnt <= 7'd0; y_raddr <= 6'd0; est_ok <= 1'b0; net_ok <= 1'b0; st <= S_LOAD;
            end
        end

        S_LOAD: begin                                  // cnt c: address c presented (c <= 63), bin c-1 arrives (c >= 1)
            if (cnt < 7'd63) y_raddr <= y_raddr + 6'd1;
            if (cnt != 7'd0) begin
                y1buf[lb] <= y1_rdata;
                y2buf[lb] <= y2_rdata;
                hls[lb]   <= ls_word;
            end
            cnt <= cnt + 7'd1;
            if (cnt == 7'd64) begin
                cnt  <= 7'd0;
                stub <= STUB_INIT;
                st   <= (MODE == 0) ? S_PRE : (EARLY_LS != 0) ? S_EARLY : S_NET;
            end
        end

        S_EARLY: begin                                 // complete LS estimate in chan_est at +130
            h_we <= 1'b1; h_waddr <= cnt[5:0]; h_wdata <= hls[cnt[5:0]];
            cnt  <= cnt + 7'd1;
            if (cnt == 7'd63) begin cnt <= 7'd0; st <= S_NET; end
        end

        S_PRE: begin                                   // MODE 0
            if (stub == 16'd0) begin stub <= STUB_INIT; st <= S_OUT; end
            else stub <= stub - 16'd1;
        end

        S_NET: begin                                   // MODE 1: hout is written by the engine
            if (net_ok || net_done) begin cnt <= 7'd0; st <= S_WRITE; end
        end

        S_OUT: begin                                   // MODE 0: the LS estimate (S_WRITE reads hls)
            if (stub == 16'd0) begin
                cnt <= 7'd0; st <= S_WRITE;
            end else stub <= stub - 16'd1;
        end

        S_WRITE: begin                                 // the last bin waits for the estimator (stb before done)
            if (cnt != 7'd63 || est_ok) begin
                // MODE 1 after the early LS write: lit bins only (27/28/36/37 belong to chan_est's HT-LTF logic)
                if (MODE == 0 || EARLY_LS == 0 || TONE_MASK[cnt[5:0]]) begin
                    h_we <= 1'b1; h_waddr <= cnt[5:0]; h_wdata <= (MODE == 0) ? hls[cnt[5:0]] : hout[cnt[5:0]];
                end
                cnt  <= cnt + 7'd1;
                if (cnt == 7'd63) st <= S_DONE;
            end
        end

        S_DONE: begin                                  // one cycle after the last h_we
            done <= 1'b1; busy <= 1'b0; cnt <= 7'd0; call_cnt <= call_cnt + 32'd1; st <= S_IDLE;
        end

        default: st <= S_IDLE;
        endcase
    end
end

//=============================================================================
// NETWORK ENGINE (MODE != 0)
//=============================================================================
localparam [3:0] E_IDLE = 4'd0,  E_PRE  = 4'd1,                                  E_X    = 4'd4,
                 E_XW   = 4'd5,  E_STEM = 4'd6,  E_SW   = 4'd7,  E_LAY   = 4'd8, E_LW   = 4'd9,
                 E_HEAD = 4'd10, E_HW   = 4'd11;
reg  [3:0]  es;
reg  [8:0]  ec;               // step counter of the engine state
reg  [3:0]  eL;               // binary layer 0..13
reg  [2:0]  go_d;             // ld_go delayed: est_xsum valid at go_d[2]
reg         nd_r;             // net_done
assign net_done = nd_r;

// ---------------------------------------------------------------- PRE: X -> rms_q, R (ce_bnn_rms, 65 steps)
wire        rms_last;         // last step: E_PRE -> E_X
wire        rms_stb;          // rms_q updated (trace)
wire [31:0] rms_q;            // floor(2^16 rms)
wire [44:0] rcp;              // R (< 2^44 for X > 0, 0 for X = 0)
ce_bnn_rms u_rms (
    .clk(clk), .rst(rst), .go((es == E_IDLE) && go_d[2]), .xsum(est_xsum),
    .last(rms_last), .rms_q(rms_q), .rms_stb(rms_stb), .rcp(rcp));

// ---------------------------------------------------------------- x = sat(rnd(H R, 28)) (ce_bnn_xnorm), base, x rings
wire                 xn_v;                                             // x of bin xn_n (3 cycles after E_X issued it)
wire [5:0]           xn_n;
wire [4*XW-1:0]      xn_xw;
wire signed [XW-1:0] xn_x [0:3];
assign xn_x[0] = xn_xw[0 * XW +: XW];  assign xn_x[1] = xn_xw[1 * XW +: XW];
assign xn_x[2] = xn_xw[2 * XW +: XW];  assign xn_x[3] = xn_xw[3 * XW +: XW];
reg  [6:0]        x_cnt;                                               // x values in the rings
reg  [XW-1:0]     xr0 [0:63], xr1 [0:63], xr2 [0:63], xr3 [0:63];     // x rings (channel c = H1r H1i H2r H2i)
reg  [XW:0]       bs0 [0:63], bs1 [0:63];                              // bs = x0 + x2, x1 + x3 (Q.13 = 2 base)
ce_bnn_xnorm #(.XW(XW)) u_xn (
    .clk(clk), .rst(rst), .v_i(es == E_X), .n_i(ec[5:0]),
    .y1(y1buf[ec[5:0]]), .y2(y2buf[ec[5:0]]), .lit(TONE_MASK[ec[5:0]]), .neg(LTS_NEG[ec[5:0]]),
    .rcp(rcp), .v_o(xn_v), .n_o(xn_n), .x(xn_xw));

// ---------------------------------------------------------------- g * base (after the estimator), gb = rnd(g bs, 16)
reg  [16:0]  ng;                                                        // g_q15 of this run (0..32768)
reg  [7:0]   gb_i;
reg          gb_run, gb_ok;
reg  [17:0]  gb0 [0:63], gb1 [0:63];
wire signed [XW:0]   gb_bs = gb_i[6] ? bs1[gb_i[5:0]] : bs0[gb_i[5:0]];
wire signed [36:0]   gb_p  = $signed({1'b0, ng}) * gb_bs;
wire signed [36:0]   gb_r  = (gb_p + 37'sd32768) >>> 16;

// ---------------------------------------------------------------- bitmap rings A / B (RSign bits, bin-major)
reg  [63:0]  ra [0:63], rb [0:63];
reg  [6:0]   fill_cnt;                                                  // words written into the fill ring (layer)
reg  [6:0]   wb_cnt;                                                    // residual write-backs of the layer (odd L)
wire         pe_bit_v;                                                  // PE output word valid (all PEs in lockstep)
wire [63:0]  pe_bits;                                                   // bit o = PE o
wire         fill_to_a = (es == E_STEM || es == E_SW) ? 1'b1 : eL[0];   // stem and odd layers fill A, even layers B
wire         cur_a     = !eL[0];                                        // layer input ring: even layers A, odd B
wire [63:0]  cur_0 = cur_a ? ra[0] : rb[0];
wire [63:0]  cur_p [0:7], cur_m [0:7];                                  // A[n+d_g], A[n-d_g] (ring rotated n times)
genvar gg;
generate for (gg = 0; gg < 8; gg = gg + 1) begin : g_tap
    localparam integer D1 = (gg == 0) ? 1 : (gg == 1) ? 2 : (gg == 2) ? 3 : (gg == 3) ? 4 : (gg == 4) ? 6 : (gg == 5) ? 8 : (gg == 6) ? 11 : 16;
    localparam integer D2 = (gg == 0) ? 2 : (gg == 1) ? 3 : (gg == 2) ? 4 : (gg == 3) ? 6 : (gg == 4) ? 8 : (gg == 5) ? 10 : (gg == 6) ? 14 : 16;
    assign cur_p[gg] = eL[0] ? rb[D2]      : ra[D1];                    // even layers: ring A, conv1 dilations
    assign cur_m[gg] = eL[0] ? rb[64 - D2] : ra[64 - D1];               // odd layers:  ring B, conv2 dilations
end endgenerate
wire         ly_issue = (es == E_LAY);                                   // one bin per cycle, ec = bin

// ---------------------------------------------------------------- issue registers (broadcast to the PEs)
reg              st_v, st_first, st_last;  reg [5:0] st_n;  reg [1:0] st_c;
reg  [5*XW-1:0]  st_x;
reg              ly_v;  reg [5:0] ly_n;
reg  [63:0]      ly_t0;
reg  [63:0]      ly_tp [0:7], ly_tm [0:7];
reg              ly_odd, ly_last;
reg              hd_ph;                                                 // head phase (PE RAM read address = chain bin)
reg              h0_v, h0_o, h0_q;  reg [5:0] h0_n;                     // chain input of PE 0

// x ring taps of channel c: x[c][n-2 .. n+2] at positions 62, 63, 0, 1, 2 (ring rotated n times)
function [5*XW-1:0] xtaps;
    input [1:0] c;
    begin
        case (c)
            2'd0: xtaps = {xr0[2], xr0[1], xr0[0], xr0[63], xr0[62]};
            2'd1: xtaps = {xr1[2], xr1[1], xr1[0], xr1[63], xr1[62]};
            2'd2: xtaps = {xr2[2], xr2[1], xr2[0], xr2[63], xr2[62]};
            default: xtaps = {xr3[2], xr3[1], xr3[0], xr3[63], xr3[62]};
        endcase
    end
endfunction

// ---------------------------------------------------------------- PE array, head chain
wire             ch_v [0:64];
wire             ch_o [0:64];
wire             ch_q [0:64];
wire [5:0]       ch_n [0:64];
wire [5*PSW-1:0] ch_ps [0:64];
assign ch_v[0] = h0_v;  assign ch_o[0] = h0_o;  assign ch_q[0] = h0_q;  assign ch_n[0] = h0_n;
assign ch_ps[0] = {5*PSW{1'b0}};
wire [63:0]      pe_bitv_all;
wire [63:0]      pe_wb_all;                                             // layer write-back valid (per PE)
wire [3:0]       eLn = (eL == 4'd13) ? 4'd13 : eL + 4'd1;               // RSign layer fed by this layer's outputs

genvar gi, gl;
generate for (gi = 0; gi < 64; gi = gi + 1) begin : g_pe
    // this channel's parameters: every ROM word is read at a constant address (per-channel LUT ROMs selected by the
    // layer / input channel / output index registers)
    wire [191:0]    wl  [0:13];                                         // binary weights of layer L
    wire [47:0]     al  [0:13];                                         // RPReLU of layer L
    wire [35:0]     fl  [0:13];                                         // affine of layer L
    wire [15:0]     bl  [0:13];                                         // RSign threshold of layer L + 1 (L < 13)
    wire [5*16-1:0] swc [0:3];                                          // stem weights of input channel c
    wire [5*16-1:0] hwo [0:1];                                          // head weights of output o
    for (gl = 0; gl < 14; gl = gl + 1) begin : g_l
        assign wl[gl] = {w_rom[(gl * 64 + gi) * 3 + 2], w_rom[(gl * 64 + gi) * 3 + 1], w_rom[(gl * 64 + gi) * 3]};
        assign al[gl] = act_rom[gl * 64 + gi];
        assign fl[gl] = aff_rom[gl * 64 + gi];
        assign bl[gl] = (gl == 13) ? 16'd0 : rs_rom[((gl == 13) ? 0 : gl + 1) * 64 + gi];   // index kept in range
    end
    for (gl = 0; gl < 4; gl = gl + 1) begin : g_c
        assign swc[gl] = {fp_rom[`CE_FP_STEM_W + (gi * 4 + gl) * 5 + 4], fp_rom[`CE_FP_STEM_W + (gi * 4 + gl) * 5 + 3],
                          fp_rom[`CE_FP_STEM_W + (gi * 4 + gl) * 5 + 2], fp_rom[`CE_FP_STEM_W + (gi * 4 + gl) * 5 + 1],
                          fp_rom[`CE_FP_STEM_W + (gi * 4 + gl) * 5 + 0]};
    end
    for (gl = 0; gl < 2; gl = gl + 1) begin : g_o
        assign hwo[gl] = {fp_rom[`CE_FP_HEAD_W + (gl * 66 + gi) * 5 + 4], fp_rom[`CE_FP_HEAD_W + (gl * 66 + gi) * 5 + 3],
                          fp_rom[`CE_FP_HEAD_W + (gl * 66 + gi) * 5 + 2], fp_rom[`CE_FP_HEAD_W + (gl * 66 + gi) * 5 + 1],
                          fp_rom[`CE_FP_HEAD_W + (gl * 66 + gi) * 5 + 0]};
    end
    wire [47:0]     actw  = al[eL];
    wire [35:0]     affw  = fl[eL];
    wire [35:0]     aff14 = aff_rom[14 * 64 + gi];
    wire [5*16-1:0] sw    = swc[st_c];
    wire [5*16-1:0] hw    = hwo[ch_o[gi]];
    wire            obs_stem_v, obs_pop_v, obs_aff_v, obs_res_v, obs_act_v, obs_bno_v;
    wire [5:0]      obs_stem_n, obs_pop_n, obs_aff_n, obs_res_n, obs_act_n, obs_bno_n;
    wire [AW-1:0]   obs_stem, obs_aff, obs_res, obs_act, obs_bno;
    wire [9:0]      obs_pop;
    wire            bit_v, bit_o;
    ce_bnn_pe #(.FA(FA), .AW(AW), .XW(XW), .FW(FW), .PSW(PSW)) u_pe (
        .clk(clk),
        .st_v(st_v), .st_first(st_first), .st_last(st_last), .st_n(st_n), .st_x(st_x), .st_w(sw),
        .st_b(fp_rom[`CE_FP_STEM_B + gi]), .beta0(rs_rom[gi]),
        .ly_v(ly_v), .ly_n(ly_n), .ly_odd(ly_odd), .ly_last(ly_last),
        .ly_tm(ly_tm[gi / 8]), .ly_t0(ly_t0), .ly_tp(ly_tp[gi / 8]),
        .ly_w(wl[eL]),
        .p_scale(affw[35:16]), .p_bias(affw[15:0]),
        .p_gamma(actw[47:32]), .p_zeta(actw[31:16]), .p_slope(actw[15:0]),
        .p_beta_nx(bl[eL]),
        .p_scale14(aff14[35:16]), .p_bias14(aff14[15:0]),
        .hd_ph(hd_ph), .hv_i(ch_v[gi]), .hn_i(ch_n[gi]), .ho_i(ch_o[gi]), .hq_i(ch_q[gi]), .ps_i(ch_ps[gi]), .hw_i(hw),
        .hv_o(ch_v[gi + 1]), .hn_o(ch_n[gi + 1]), .ho_o(ch_o[gi + 1]), .hq_o(ch_q[gi + 1]), .ps_o(ch_ps[gi + 1]),
        .bit_v(bit_v), .bit_o(bit_o), .wb_v(pe_wb_all[gi]),
        .obs_stem_v(obs_stem_v), .obs_stem_n(obs_stem_n), .obs_stem(obs_stem),
        .obs_pop_v(obs_pop_v), .obs_pop_n(obs_pop_n), .obs_pop(obs_pop),
        .obs_aff_v(obs_aff_v), .obs_aff_n(obs_aff_n), .obs_aff(obs_aff),
        .obs_res_v(obs_res_v), .obs_res_n(obs_res_n), .obs_res(obs_res),
        .obs_act_v(obs_act_v), .obs_act_n(obs_act_n), .obs_act(obs_act),
        .obs_bno_v(obs_bno_v), .obs_bno_n(obs_bno_n), .obs_bno(obs_bno)
    );
    assign pe_bits[gi]     = bit_o;
    assign pe_bitv_all[gi] = bit_v;
`ifndef SYNTHESIS
    // trace taps of this channel (layer index = eL: the next layer starts only after this one is drained)
    always @(posedge clk) if (!rst) begin
        if (obs_stem_v) trace_val(`TR_STEM,    gi, obs_stem_n, FA, $signed(obs_stem));
        if (obs_pop_v)  trace_val(`TR_POP(eL), gi, obs_pop_n,  0,  $signed(obs_pop));
        if (obs_aff_v)  trace_val(`TR_AFF(eL), gi, obs_aff_n,  FA, $signed(obs_aff));
        if (obs_res_v)  trace_val(`TR_RES(eL / 2), gi, obs_res_n, FA, $signed(obs_res));
        if (obs_act_v)  trace_val(`TR_ACT(eL), gi, obs_act_n,  FA, $signed(obs_act));
        if (obs_bno_v)  trace_val(`TR_BNOUT,   gi, obs_bno_n,  12, $signed(obs_bno));
    end
`endif
end endgenerate
assign pe_bit_v = pe_bitv_all[0];


// ---------------------------------------------------------------- head: g * base stages, tap window, out, h
wire signed [15:0] hbw   [0:1];                                          // head bias of output 0 / 1
wire [5*16-1:0]    hwg0w [0:1];                                          // head weights of the g*base channels 64 / 65
wire [5*16-1:0]    hwg1w [0:1];
genvar go_;
generate for (go_ = 0; go_ < 2; go_ = go_ + 1) begin : g_hg
    assign hbw[go_]   = fp_rom[`CE_FP_HEAD_B + go_];
    assign hwg0w[go_] = {fp_rom[`CE_FP_HEAD_W + (go_ * 66 + 64) * 5 + 4], fp_rom[`CE_FP_HEAD_W + (go_ * 66 + 64) * 5 + 3],
                         fp_rom[`CE_FP_HEAD_W + (go_ * 66 + 64) * 5 + 2], fp_rom[`CE_FP_HEAD_W + (go_ * 66 + 64) * 5 + 1],
                         fp_rom[`CE_FP_HEAD_W + (go_ * 66 + 64) * 5 + 0]};
    assign hwg1w[go_] = {fp_rom[`CE_FP_HEAD_W + (go_ * 66 + 65) * 5 + 4], fp_rom[`CE_FP_HEAD_W + (go_ * 66 + 65) * 5 + 3],
                         fp_rom[`CE_FP_HEAD_W + (go_ * 66 + 65) * 5 + 2], fp_rom[`CE_FP_HEAD_W + (go_ * 66 + 65) * 5 + 1],
                         fp_rom[`CE_FP_HEAD_W + (go_ * 66 + 65) * 5 + 0]};
end endgenerate
wire             gv1, go1, gq1;  wire [5:0] gn1;  wire [5*PSW-1:0] gps1;  // after the g*base stage of channel 64
wire             gv2, go2, gq2;  wire [5:0] gn2;  wire [5*PSW-1:0] gps2;  //                            channel 65
ce_bnn_head_tap #(.IW(18), .PSW(PSW), .RST(1)) u_gb64 (
    .clk(clk), .rst(rst),
    .v_i(ch_v[64]), .n_i(ch_n[64]), .o_i(ch_o[64]), .q_i(ch_q[64]), .ps_i(ch_ps[64]),
    .x(gb0[ch_n[64]]), .w(hwg0w[ch_o[64]]),
    .v_o(gv1), .n_o(gn1), .o_o(go1), .q_o(gq1), .ps_o(gps1));
ce_bnn_head_tap #(.IW(18), .PSW(PSW), .RST(1)) u_gb65 (
    .clk(clk), .rst(rst),
    .v_i(gv1), .n_i(gn1), .o_i(go1), .q_i(gq1), .ps_i(gps1),
    .x(gb1[gn1]), .w(hwg1w[go1]),
    .v_o(gv2), .n_o(gn2), .o_o(go2), .q_o(gq2), .ps_o(gps2));
wire                 dv, dor;  wire [5:0] dm;  wire signed [DW-1:0] dval;    // delta[dm] of output dor
ce_bnn_headwin #(.PSW(PSW), .WSW(WSW), .DW(DW)) u_win (
    .clk(clk), .rst(rst),
    .v_i(gv2), .n_i(gn2), .o_i(go2), .q_i(gq2), .u(gps2), .hb0(hbw[0]), .hb1(hbw[1]),
    .v_o(dv), .o_o(dor), .n_o(dm), .d(dval));
wire                 o3_v, o3_o;  wire [5:0] o3_m;  wire signed [15:0] o3_hs;  // h of bin o3_m, output o3_o
wire                 o2_v, o2_o;  wire [5:0] o2_m;  wire signed [29:0] o2_out; // out (trace)
wire signed [62:0]   o3_ph;                                                  // out rms_q (trace)
ce_bnn_out #(.XW(XW), .DW(DW)) u_out (
    .clk(clk), .rst(rst),
    .v_i(dv), .o_i(dor), .n_i(dm), .d(dval), .bs(dor ? bs1[dm] : bs0[dm]), .ng(ng), .rms_q(rms_q),
    .v_o(o3_v), .o_o(o3_o), .n_o(o3_m), .h(o3_hs),
    .out_v(o2_v), .out_o(o2_o), .out_n(o2_m), .out_q(o2_out), .hp(o3_ph));
reg  [7:0]       out_cnt;                                                    // h values written to hout


// ---------------------------------------------------------------- engine sequencer + datapath registers
integer p;
always @(posedge clk) begin
    if (rst) begin
        es <= E_IDLE; ec <= 9'd0; eL <= 4'd0; go_d <= 3'd0; nd_r <= 1'b0;
        x_cnt <= 7'd0;
        st_v <= 1'b0; ly_v <= 1'b0; hd_ph <= 1'b0; h0_v <= 1'b0; fill_cnt <= 7'd0;
        gb_run <= 1'b0; gb_ok <= 1'b0; gb_i <= 8'd0;
        out_cnt <= 8'd0;
    end else begin
        go_d  <= {go_d[1:0], (MODE != 0) && ld_go};
        nd_r  <= 1'b0;
        st_v  <= 1'b0;
        ly_v  <= 1'b0;
        h0_v  <= 1'b0;
        // ---- sequencer ----
        case (es)
        E_IDLE: if (go_d[2]) begin                                      // u_rms starts with this go_d[2]
            ec <= 9'd0; es <= E_PRE;
            gb_ok <= 1'b0; x_cnt <= 7'd0; out_cnt <= 8'd0; eL <= 4'd0;
        end
        E_PRE: if (rms_last) begin ec <= 9'd0; es <= E_X; end           // rms_q and R valid from the next cycle
        E_X: begin                                                      // x of bin ec (u_xn: H -> H R -> x)
            ec <= ec + 9'd1;
            if (ec == 9'd63) begin ec <= 9'd0; es <= E_XW; end
        end
        E_XW: if (x_cnt == 7'd64) begin ec <= 9'd0; fill_cnt <= 7'd0; es <= E_STEM; end
        E_STEM: begin                                                   // bin ec[7:2], input channel ec[1:0]
            st_v <= 1'b1; st_n <= ec[7:2]; st_c <= ec[1:0];
            st_first <= (ec[1:0] == 2'd0); st_last <= (ec[1:0] == 2'd3);
            st_x <= xtaps(ec[1:0]);
            ec <= ec + 9'd1;
            if (ec == 9'd255) begin ec <= 9'd0; es <= E_SW; end
        end
        E_SW: if (fill_cnt == 7'd64) begin ec <= 9'd0; eL <= 4'd0; fill_cnt <= 7'd0; wb_cnt <= 7'd0; es <= E_LAY; end
        E_LAY: begin                                                    // bin ec
            ly_v <= 1'b1; ly_n <= ec[5:0]; ly_odd <= eL[0]; ly_last <= (eL == 4'd13);
            ly_t0 <= cur_0;
            for (p = 0; p < 8; p = p + 1) begin ly_tp[p] <= cur_p[p]; ly_tm[p] <= cur_m[p]; end
            ec <= ec + 9'd1;
            if (ec == 9'd63) begin ec <= 9'd0; es <= E_LW; end
        end
        E_LW: begin                                                     // drain: next layer's input ring complete
            if (eL != 4'd13 && fill_cnt == 7'd64) begin
                eL <= eL + 4'd1; fill_cnt <= 7'd0; wb_cnt <= 7'd0; ec <= 9'd0; es <= E_LAY;
            end else if (eL == 4'd13 && wb_cnt == 7'd64 && gb_ok) begin   // bn_out of all bins written back
                ec <= 9'd0; hd_ph <= 1'b1; es <= E_HEAD;
            end
        end
        E_HEAD: begin                                                   // 136 chain inputs: bins 62, 63, 0..63, 0, 1
            h0_v <= 1'b1; h0_o <= ec[0]; h0_n <= ec[6:1] + 6'd62; h0_q <= (ec >= 9'd8);
            ec <= ec + 9'd1;
            if (ec == 9'd135) begin ec <= 9'd0; es <= E_HW; end
        end
        E_HW: if (out_cnt == 8'd128) begin hd_ph <= 1'b0; nd_r <= 1'b1; es <= E_IDLE; end
        default: es <= E_IDLE;
        endcase

        // ---- x rings + base: x of bin xn_n from u_xn ----
        if (xn_v) begin
            for (p = 0; p < 63; p = p + 1) begin xr0[p] <= xr0[p + 1]; xr1[p] <= xr1[p + 1]; xr2[p] <= xr2[p + 1]; xr3[p] <= xr3[p + 1]; end
            xr0[63] <= xn_x[0]; xr1[63] <= xn_x[1]; xr2[63] <= xn_x[2]; xr3[63] <= xn_x[3];
            bs0[xn_n] <= {xn_x[0][XW-1], xn_x[0]} + {xn_x[2][XW-1], xn_x[2]};
            bs1[xn_n] <= {xn_x[1][XW-1], xn_x[1]} + {xn_x[3][XW-1], xn_x[3]};
            x_cnt <= x_cnt + 7'd1;
        end

        // stem: rotate the x rings after the 4th input channel of a bin (its taps are in st_x)
        if (es == E_STEM && ec[1:0] == 2'd3) begin
            for (p = 0; p < 63; p = p + 1) begin xr0[p] <= xr0[p + 1]; xr1[p] <= xr1[p + 1]; xr2[p] <= xr2[p + 1]; xr3[p] <= xr3[p + 1]; end
            xr0[63] <= xr0[0]; xr1[63] <= xr1[0]; xr2[63] <= xr2[0]; xr3[63] <= xr3[0];
        end

        // ---- bitmap rings: layer input rotates one bin per issued cycle, the other ring collects the PE words ----
        if (ly_issue) begin
            if (cur_a) begin for (p = 0; p < 63; p = p + 1) ra[p] <= ra[p + 1]; ra[63] <= ra[0]; end
            else       begin for (p = 0; p < 63; p = p + 1) rb[p] <= rb[p + 1]; rb[63] <= rb[0]; end
        end
        if (pe_bit_v) begin
            if (fill_to_a) begin for (p = 0; p < 63; p = p + 1) ra[p] <= ra[p + 1]; ra[63] <= pe_bits; end
            else           begin for (p = 0; p < 63; p = p + 1) rb[p] <= rb[p + 1]; rb[63] <= pe_bits; end
            fill_cnt <= fill_cnt + 7'd1;
        end
        if (pe_wb_all[0] && eL == 4'd13) wb_cnt <= wb_cnt + 7'd1;            // bn_out write-backs of layer 13

        // ---- g * base: 128 products once g and base are known ----
        if (es != E_IDLE && !gb_run && !gb_ok && est_ok && x_cnt == 7'd64) begin
            gb_run <= 1'b1; gb_i <= 8'd0; ng <= (g_q15 == 16'd32768) ? 17'd32768 : {1'b0, g_q15};
        end
        if (gb_run) begin
            if (gb_i[6]) gb1[gb_i[5:0]] <= gb_r[17:0]; else gb0[gb_i[5:0]] <= gb_r[17:0];
            gb_i <= gb_i + 8'd1;
            if (gb_i == 8'd127) begin gb_run <= 1'b0; gb_ok <= 1'b1; end
        end

        // ---- h -> hout (network estimate, written to chan_est in S_WRITE) ----
        if (o3_v) begin
            if (o3_o) hout[o3_m][15:0]  <= TONE_MASK[o3_m] ? o3_hs : 16'sd0;
            else      hout[o3_m][31:16] <= TONE_MASK[o3_m] ? o3_hs : 16'sd0;
            out_cnt <= out_cnt + 8'd1;
        end
    end
end


//-----------------------------------------------------------------------------
// TRACE TAPS (simulation only): what this core computes, for the cross-checker in ce_core_dpi.sv
//-----------------------------------------------------------------------------
`ifndef SYNTHESIS
initial begin
    if (FW > AW || DW > 30) $display("ce_core_rtl: unexpected widths");
end
always @(posedge clk) begin
    if (!rst) begin
        if (st == S_IDLE && start) trace_start;
        if (st == S_LOAD && cnt != 7'd0) begin
            trace_val(`TR_YIN, 0, lb, 0, y1i);  trace_val(`TR_YIN, 1, lb, 0, y1q);
            trace_val(`TR_YIN, 2, lb, 0, y2i);  trace_val(`TR_YIN, 3, lb, 0, y2q);
            trace_val(`TR_HSGN, 0, lb, 0, h1r); trace_val(`TR_HSGN, 1, lb, 0, h1i);
            trace_val(`TR_HSGN, 2, lb, 0, h2r); trace_val(`TR_HSGN, 3, lb, 0, h2i);
            if (MODE == 0) begin                           // LS output before rounding: (H1+H2)/2 = hs / 2^1
                trace_val(`TR_HOUT, 0, lb, 1, hs_r);
                trace_val(`TR_HOUT, 1, lb, 1, hs_i);
            end
        end
        if (est_done) begin                                // estimator: snr (dB), D = P - 2|C| (y^2), 65536 g
            trace_val(`TR_SCAL, `TR_SC_SNR, 0, `CE_PF_SNR, est_snr_fx);
            trace_val(`TR_SCAL, `TR_SC_NE, 0, {2'b00, est_ne_frac}, {8'd0, est_ne_fx});
            trace_val(`TR_SCAL, `TR_SC_G, 0, 16, {47'd0, est_g_fx});
        end
        if (rms_stb) trace_val(`TR_SCAL, `TR_SC_RMS, 0, 16, {32'd0, rms_q});
        if (xn_v) begin
            trace_val(`TR_X, 0, xn_n, 12, xn_x[0]); trace_val(`TR_X, 1, xn_n, 12, xn_x[1]);
            trace_val(`TR_X, 2, xn_n, 12, xn_x[2]); trace_val(`TR_X, 3, xn_n, 12, xn_x[3]);
            trace_val(`TR_BASE, 0, xn_n, 13, xn_x[0] + xn_x[2]);
            trace_val(`TR_BASE, 1, xn_n, 13, xn_x[1] + xn_x[3]);
        end
        if (pe_bit_v) trace_bits((es == E_STEM || es == E_SW) ? `TR_RS(0) : `TR_RS(eLn), fill_cnt[5:0], pe_bits);
        if (dv) trace_val(`TR_DELTA, dor, dm, 12, dval);
        if (o2_v) trace_val(`TR_OUT, o2_o, o2_m, 16, o2_out);
        if (o3_v) trace_val(`TR_HOUT, o3_o, o3_m, 32, TONE_MASK[o3_m] ? o3_ph : 63'sd0);
    end
end
`endif

endmodule
