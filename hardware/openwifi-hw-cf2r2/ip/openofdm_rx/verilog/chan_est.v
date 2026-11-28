// SPDX-License-Identifier: Apache-2.0
// Channel-first receiver integration. The noise-magnitude instance is adapted
// from open-sdr/openofdm verilog/equalizer.v; see ../NOTICE for the source revision.
`include "common_defs.v"
`include "cosim_defs.v"
`ifndef CE_LAT_VAL
  `define CE_LAT_VAL 130
`endif
`ifndef CE_MODE_VAL
  `define CE_MODE_VAL 2
`endif
`ifndef CE_HT_EDGE_VAL
  `define CE_HT_EDGE_VAL 1
`endif

//=============================================================================
// chan_est.v -- NN channel estimator of openofdm_rx (sub-block of equalizer.v)
//
//   The two L-LTF symbols (64 FFT bins each, natural order = RAM address order:
//   0 = DC, 1..26 = +1..+26, 38..63 = -26..-1, {I16,Q16}) are captured into
//   y1mem / y2mem while the equalizer is in S_FIRST_LTS / S_SECOND_LTS.  The
//   64th bin of the second symbol starts ce_core, which reads y1/y2 through
//   y_raddr, writes H (64 x {I16,Q16}, sample_in scale) into hmem and raises
//   done -> h_valid.  The equalizer reads hmem through lts_raddr with the same
//   1-cycle synchronous read it always had (h_i / h_q).
//
//   The independent channel-first project uses ce_core_cf_adapter: the RX
//   interface and early LS stay in clock, the real BRAM accelerator runs in
//   ce_clk (200 MHz), and vendor async FIFOs transfer complete tagged frames.
//   Final H is committed at the legacy slots before HT data. C++ is only a
//   simulation checker inside the adapter, never the source of hardware H.
//
//   Bins the L-LTF does not light: +/-27 and +/-28 (RAM 27, 28, 36, 37) are
//   used by HT data symbols but carry no LTF energy, so the core has nothing to
//   estimate there.  HT_EDGE = 1 (default): they are measured from the HT-LTF
//   symbol (S_HT_LTS): bins 26, 27, 28, 36, 37, 38 of the HT-LTF are captured
//   (sign of the HT-LTF reference removed) and the four edge tones are written
//   into hmem as the 3-tap average with edge replication that the original
//   estimator used ((H26+H27+H28)/3, (H27+2*H28)/3, (2*H36+H37)/3,
//   (H36+H37+H38)/3, truncating division), which reproduces the original
//   values on these tones bit for bit.  HT_EDGE = 0: nearest lit neighbour
//   (26 -> 27, 28 and 38 -> 36, 37) by read-address remap, nothing measured.
//   Legacy packets never read these bins.
//
//   noiseEst (LLR weight of ofdm_decoder): same definition as the original
//   design -- sum over the 52 lit bins of (LTS1 - LTS2)^2, I and Q separately,
//   truncated to 32 bit and combined by complex_to_mag (max + min/4), strobed
//   two cycles after the last bin of the second symbol.
//
//   Gone with the original estimator: the LS averaging / RAM write-back, the
//   3-tap smoothing walk over the equalizer's shared divider (and its
//   smooth_* handshake), and the HT-LTF re-estimation of the 52 lit tones.  The
//   equalizer counts the LTF symbols itself; the L-LTF estimate of the network
//   is used for the whole packet.
//=============================================================================

module chan_est #(
    parameter integer CE_LAT  = `CE_LAT_VAL,   // retained configuration compatibility; adapter uses fixed legacy slots
    parameter integer CE_MODE = `CE_MODE_VAL,  // fixed-point network only; ce_core_cf_adapter rejects CE_MODE != 2
    parameter integer HT_EDGE = `CE_HT_EDGE_VAL // +/-27, +/-28 for HT: 1 = HT-LTF measurement + 3-tap, 0 = neighbour copy
) (
    input clock,
    input ce_clk,
    input ce_reset,
    input enable,
    input reset,
    input reset_internal,

    input [3:0] state,                    // equalizer state (S_FIRST_LTS / S_SECOND_LTS / S_HT_LTS are used)

    input [31:0] sample_in,               // FFT output bin, {I16,Q16}
    input sample_in_strobe,

    input [6:0] lts_raddr,                // H read address (equalizer)

    output reg signed [15:0] h_i,         // H read data, 1-cycle synchronous
    output reg signed [15:0] h_q,
    output reg h_valid,                   // H of the current packet is in hmem

    output wire noiseEst_out_stb,
    output wire signed [31:0] noiseEst,

    // diagnostics (testbench probes)
    output wire core_done,
    output wire [15:0] snr_hat_q4,
    output wire [15:0] g_q15,
    output wire [31:0] call_cnt
);

localparam S_FIRST_LTS  = 0;
localparam S_SECOND_LTS = 1;
localparam S_HT_LTS     = 6;

// lit bins: bit k = bin k (0 = DC, 1..26, 38..63)
localparam [63:0] SUBCARRIER_MASK =
    64'b1111111111111111111111111100000000000111111111111111111111111110;

wire rst = reset | reset_internal;

//----------------------------------------------------------------------
// 1) LTF capture
//----------------------------------------------------------------------
reg [31:0] y1mem [0:63];
reg [31:0] y2mem [0:63];
reg [31:0] hmem  [0:63];
reg [6:0]  cnt1, cnt2;
reg        core_start;

integer ii;
initial begin   // RAM init (keeps X out of h_i/h_q before the first packet)
    for (ii = 0; ii < 64; ii = ii + 1) begin y1mem[ii] = 0; y2mem[ii] = 0; hmem[ii] = 0; end
end

always @(posedge clock) begin
    if (rst) begin
        cnt1 <= 0; cnt2 <= 0; core_start <= 1'b0;
    end else if (enable) begin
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
// 2) ce_core
//----------------------------------------------------------------------
wire [5:0]  y_raddr;
reg  [31:0] y1_rdata, y2_rdata;
always @(posedge clock) begin
    y1_rdata <= y1mem[y_raddr];
    y2_rdata <= y2mem[y_raddr];
end

wire        core_h_we, core_ne_stb;
wire [5:0]  core_h_waddr;
wire [31:0] core_h_wdata, core_ne;

ce_core_cf_adapter #(.MODE(CE_MODE)) u_core (
    .clk(clock), .rst(rst), .start(core_start),
    .ce_clk(ce_clk), .ce_reset(ce_reset),
    .y_raddr(y_raddr), .y1_rdata(y1_rdata), .y2_rdata(y2_rdata),
    .h_we(core_h_we), .h_waddr(core_h_waddr), .h_wdata(core_h_wdata),
    .done(core_done),
    .noise_est(core_ne), .noise_est_stb(core_ne_stb),
    .snr_hat_q4(snr_hat_q4), .g_q15(g_q15), .call_cnt(call_cnt), .protocol_error()
);

//----------------------------------------------------------------------
// 3) H RAM, read with the unlit-bin remap
//----------------------------------------------------------------------
wire [5:0] ra   = lts_raddr[5:0];
wire [5:0] ra_m = (HT_EDGE != 0) ? ra :
                  (ra == 6'd27 || ra == 6'd28) ? 6'd26 :
                  (ra == 6'd36 || ra == 6'd37) ? 6'd38 : ra;

wire        ht_we;
wire [5:0]  ht_waddr;
wire [31:0] ht_wdata;

always @(posedge clock) begin
    if (core_h_we)   hmem[core_h_waddr] <= core_h_wdata;
    else if (ht_we)  hmem[ht_waddr]     <= ht_wdata;
    {h_i, h_q} <= hmem[ra_m];
end

//----------------------------------------------------------------------
// 3b) HT edge tones from the HT-LTF (HT_EDGE = 1)
//   HT-LTF reference: -1 on +27/+28 (bins 27, 28), +1 on -28/-27 (bins 36, 37) and on 26 / 38
//----------------------------------------------------------------------
reg  [6:0]        cnt3;
reg signed [15:0] e26_i, e26_q, e27_i, e27_q, e28_i, e28_q, e36_i, e36_q, e37_i, e37_q, e38_i, e38_q;
reg  [2:0]        ht_wr;          // 0 = idle, 1..4 = writing 27, 28, 36, 37

function signed [15:0] div3;      // truncating division by 3 of a 19-bit signed sum (div_gen semantics)
    input signed [18:0] v;
    reg   [18:0] a, q;
    begin
        a = v[18] ? (~v + 1'b1) : v;
        q = a / 3;
        div3 = v[18] ? (~q[15:0] + 1'b1) : q[15:0];
    end
endfunction

wire signed [15:0] s27_i = div3(e26_i + e27_i + e28_i), s27_q = div3(e26_q + e27_q + e28_q);
wire signed [15:0] s28_i = div3(e27_i + e28_i + e28_i), s28_q = div3(e27_q + e28_q + e28_q);
wire signed [15:0] s36_i = div3(e36_i + e36_i + e37_i), s36_q = div3(e36_q + e36_q + e37_q);
wire signed [15:0] s37_i = div3(e36_i + e37_i + e38_i), s37_q = div3(e36_q + e37_q + e38_q);

assign ht_we    = (HT_EDGE != 0) && (ht_wr != 3'd0);
assign ht_waddr = (ht_wr == 3'd1) ? 6'd27 : (ht_wr == 3'd2) ? 6'd28 : (ht_wr == 3'd3) ? 6'd36 : 6'd37;
assign ht_wdata = (ht_wr == 3'd1) ? {s27_i, s27_q} : (ht_wr == 3'd2) ? {s28_i, s28_q} :
                  (ht_wr == 3'd3) ? {s36_i, s36_q} : {s37_i, s37_q};

always @(posedge clock) begin
    if (rst) begin
        cnt3 <= 0; ht_wr <= 0;
        e26_i <= 0; e26_q <= 0; e27_i <= 0; e27_q <= 0; e28_i <= 0; e28_q <= 0;
        e36_i <= 0; e36_q <= 0; e37_i <= 0; e37_q <= 0; e38_i <= 0; e38_q <= 0;
    end else if (enable) begin
        if (ht_wr != 3'd0) ht_wr <= (ht_wr == 3'd4) ? 3'd0 : ht_wr + 3'd1;
        if (state != S_HT_LTS) cnt3 <= 0;
        else if (sample_in_strobe && !cnt3[6]) begin
            cnt3 <= cnt3 + 1;
            case (cnt3[5:0])
                6'd26: {e26_i, e26_q} <= sample_in;
                6'd27: begin e27_i <= ~sample_in[31:16] + 1'b1; e27_q <= ~sample_in[15:0] + 1'b1; end
                6'd28: begin e28_i <= ~sample_in[31:16] + 1'b1; e28_q <= ~sample_in[15:0] + 1'b1; end
                6'd36: {e36_i, e36_q} <= sample_in;
                6'd37: {e37_i, e37_q} <= sample_in;
                6'd38: {e38_i, e38_q} <= sample_in;
                default: ;
            endcase
            if (cnt3[5:0] == 6'd63 && HT_EDGE != 0) ht_wr <= 3'd1;
        end
    end
end

always @(posedge clock) begin
    if (rst || state == S_FIRST_LTS) h_valid <= 1'b0;
    else if (core_done)              h_valid <= 1'b1;
end

//----------------------------------------------------------------------
// 4) noise variance for the decoder (original definition)
//----------------------------------------------------------------------
reg signed [15:0] n_y1_i, n_y1_q, n_y2_i, n_y2_q;
reg               n_en, n_last, ne_in_stb;
reg signed [37:0] si_sum, sq_sum;
wire signed [15:0] d_i = n_y1_i - n_y2_i;     // 16-bit difference, as in the original
wire signed [15:0] d_q = n_y1_q - n_y2_q;

always @(posedge clock) begin
    if (rst) begin
        n_y1_i <= 0; n_y1_q <= 0; n_y2_i <= 0; n_y2_q <= 0;
        n_en <= 1'b0; n_last <= 1'b0; ne_in_stb <= 1'b0;
        si_sum <= 0; sq_sum <= 0;
    end else if (enable) begin
        n_en   <= 1'b0;
        n_last <= 1'b0;
        if (state == S_SECOND_LTS && sample_in_strobe && !cnt2[6]) begin
            {n_y1_i, n_y1_q} <= y1mem[cnt2[5:0]];
            {n_y2_i, n_y2_q} <= sample_in;
            n_en   <= SUBCARRIER_MASK[cnt2[5:0]];
            n_last <= (cnt2[5:0] == 6'd63);
        end
        if (state == S_FIRST_LTS) begin
            si_sum <= 0;
            sq_sum <= 0;
        end else if (n_en) begin
            si_sum <= si_sum + (d_i * d_i);
            sq_sum <= sq_sum + (d_q * d_q);
        end
        ne_in_stb <= n_last;
    end
end

complex_to_mag #(.DATA_WIDTH(32)) noiseEst_inst (
    .clock(clock),
    .enable(enable),
    .reset(rst),
    .i(si_sum[31:0]),
    .q(sq_sum[31:0]),
    .input_strobe(ne_in_stb),
    .mag(noiseEst),
    .mag_stb(noiseEst_out_stb)
);

endmodule
