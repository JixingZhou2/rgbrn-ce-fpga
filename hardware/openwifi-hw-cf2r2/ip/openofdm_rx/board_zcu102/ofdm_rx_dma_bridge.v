// SPDX-License-Identifier: Apache-2.0
`timescale 1ns / 1ps
//=============================================================================
// ofdm_rx_dma_bridge.v -- ZCU102 board harness for openofdm_rx (openwifi-hw-rtlbnn)
//
//   IQ playback : AXI4-Stream slave (AXI DMA MM2S), 32-bit beats {I16, Q16} = openofdm_rx sample_in.
//                 One sample is presented every STROBE_DIV clocks (>= 5: 100 MHz / 20 Msps, the timing the
//                 receiver and the chan_est latency budget were verified with) together with a one-cycle
//                 sample_in_strobe, as in dot11_tb. The beat with TLAST ends the stream; TAIL_ZEROS zero
//                 samples follow at the same pace, then DRAIN_CYCLES idle clocks, then an END record.
//   Capture     : receiver events -> 64-bit records on an AXI4-Stream master (AXI DMA S2MM):
//                 [63:60] type, [59:56] 0, [55:32] sample index (24 bit), [31:0] payload
//                 the sample index is the number of samples presented so far (= iq_count of dot11_tb)
//                   1 BYTE   byte_out_strobe          payload = {byte_count[15:0], 8'h00, byte_out[7:0]}
//                   2 FCS    fcs_out_strobe           payload = {pkt_rate[7:0], pkt_len[15:0], 7'b0, fcs_ok}
//                   3 HDR    pkt_header_valid_strobe  payload = {pkt_rate[7:0], pkt_len[15:0], 3'b0, ht_sgi,
//                                                                ht_aggr_last, ht_aggr, ht_unsupport, pkt_header_valid}
//                   4 PHYLEN fcs_out_strobe           payload = {phy_len_valid, 6'b0, n_ofdm_sym[14:0],
//                                                                n_bit_in_last_sym[9:0]}
//                   5 CSI    csi_valid                payload = csi {I16, Q16} (H read by the equalizer)
//                   6 EQ     equalizer_valid          payload = equalizer {I16, Q16}
//                   7 SYNC   rising edge of short / long preamble detection
//                                                     payload = {phase_offset_taken[15:0], 14'b0, long, short}
//                  15 END    end of run, TLAST = 1    payload = samples presented in this run
//                 each type has a 16-entry (CSI / EQ: 64) FIFO, merged round-robin (one record per clock)
//                 into a 256-entry output FIFO; a record that finds its FIFO full is dropped and counted.
//                 The END record is written only after all type FIFOs are empty (last record of the run).
//   Registers   : AXI4-Lite slave, 32-bit words (write strobes ignored)
//     0x00 CTRL        [0] run  [1] soft reset (self-clearing: FIFOs, counters, state)
//     0x04 STATUS  RO  [2:0] state (0 idle 1 play 2 tail 3 drain 4 end 5 done)  [3] input TLAST seen
//                      [4] END record written  [5] underflow seen  [6] record dropped
//                      [7] input FIFO empty  [8] output FIFO empty  [9] run
//     0x08 STROBE_DIV  clocks per sample, values below 5 act as 5 (reset 5)
//     0x0C RSSI        [10:0] rssi_half_db of openofdm_rx (reset 0, as dot11_tb)
//     0x10 FC_MHZ      [15:0] Fc_in_MHz of openofdm_rx (reset 5220, the header value of the simulated stimuli)
//     0x14 TRIG        [0] trigger_mode_setting_en  [1] para_valid  [11:2] para_rx_sensitivity_th (reset 0)
//     0x18 REC_MASK    bit t enables record type t (reset 0xBE: all but EQ; END is always written)
//     0x1C DRAIN       idle clocks after the last sample before END (reset 20000)
//     0x20 TAIL_ZEROS  zero samples appended after the input TLAST (reset 0)
//     0x24 SAMPLES  RO samples presented
//     0x28 UNDERFLOW RO times the input FIFO was empty when a sample was due (after the first sample)
//     0x2C RECORDS  RO records written to the output FIFO (END included)
//     0x30 DROPS    RO records dropped (type FIFO full)
//     0x34 PKTS     RO fcs_out_strobe count
//     0x38 FCS_OK   RO fcs_out_strobe with fcs_ok count
//     0x3C ID       RO ID_VALUE
//   LEDs        : [0] heartbeat  [1] playing  [2] FCS ok (stretched)  [3] FCS error (stretched)
//                 [4] demod_is_ongoing (stretched)  [5] underflow seen  [6] record dropped  [7] END written
//=============================================================================
module ofdm_rx_dma_bridge #(
    parameter integer C_S_AXI_ADDR_WIDTH = 6,
    parameter [31:0]  ID_VALUE           = 32'h0FD1_2409,
    parameter integer MIN_DIV            = 5
) (
    (* X_INTERFACE_INFO = "xilinx.com:signal:clock:1.0 aclk CLK" *)
    (* X_INTERFACE_PARAMETER = "ASSOCIATED_BUSIF s_axi:s_axis:m_axis, ASSOCIATED_RESET aresetn" *)
    input  wire        aclk,
    (* X_INTERFACE_INFO = "xilinx.com:signal:reset:1.0 aresetn RST" *)
    (* X_INTERFACE_PARAMETER = "POLARITY ACTIVE_LOW" *)
    input  wire        aresetn,

    // AXI4-Lite slave (registers)
    input  wire [C_S_AXI_ADDR_WIDTH-1:0] s_axi_awaddr,
    input  wire [2:0]  s_axi_awprot,
    input  wire        s_axi_awvalid,
    output reg         s_axi_awready,
    input  wire [31:0] s_axi_wdata,
    input  wire [3:0]  s_axi_wstrb,
    input  wire        s_axi_wvalid,
    output reg         s_axi_wready,
    output wire [1:0]  s_axi_bresp,
    output reg         s_axi_bvalid,
    input  wire        s_axi_bready,
    input  wire [C_S_AXI_ADDR_WIDTH-1:0] s_axi_araddr,
    input  wire [2:0]  s_axi_arprot,
    input  wire        s_axi_arvalid,
    output reg         s_axi_arready,
    output reg  [31:0] s_axi_rdata,
    output wire [1:0]  s_axi_rresp,
    output reg         s_axi_rvalid,
    input  wire        s_axi_rready,

    // AXI4-Stream slave: IQ samples {I16, Q16}
    input  wire [31:0] s_axis_tdata,
    input  wire        s_axis_tvalid,
    output wire        s_axis_tready,
    input  wire        s_axis_tlast,

    // AXI4-Stream master: 64-bit event records
    output wire [63:0] m_axis_tdata,
    output wire [7:0]  m_axis_tkeep,
    output wire        m_axis_tvalid,
    input  wire        m_axis_tready,
    output wire        m_axis_tlast,

    // to openofdm_rx
    output reg  [31:0] sample_in,
    output reg         sample_in_strobe,
    output wire [10:0] rssi_half_db,
    output wire [15:0] fc_in_mhz,
    output wire        trigger_mode_setting_en,
    output wire        para_valid,
    output wire [9:0]  para_rx_sensitivity_th,

    // from openofdm_rx
    input  wire        demod_is_ongoing,
    input  wire        short_preamble_detected,
    input  wire        long_preamble_detected,
    input  wire        pkt_header_valid,
    input  wire        pkt_header_valid_strobe,
    input  wire        ht_unsupport,
    input  wire [7:0]  pkt_rate,
    input  wire [15:0] pkt_len,
    input  wire        ht_aggr,
    input  wire        ht_aggr_last,
    input  wire        ht_sgi,
    input  wire        byte_out_strobe,
    input  wire [7:0]  byte_out,
    input  wire [15:0] byte_count,
    input  wire        fcs_out_strobe,
    input  wire        fcs_ok,
    input  wire [31:0] csi,
    input  wire        csi_valid,
    input  wire [31:0] phase_offset_taken,
    input  wire [31:0] equalizer,
    input  wire        equalizer_valid,
    input  wire [14:0] n_ofdm_sym,
    input  wire [9:0]  n_bit_in_last_sym,
    input  wire        phy_len_valid,

    // board LEDs
    output wire [7:0]  led
);

//-----------------------------------------------------------------------------
// AXI4-Lite slave (AW and W accepted together, one outstanding transaction)
//-----------------------------------------------------------------------------
localparam integer ADDR_LSB = 2;
localparam integer IDX_W    = C_S_AXI_ADDR_WIDTH - ADDR_LSB;

reg                           aw_en;
reg  [C_S_AXI_ADDR_WIDTH-1:0] aw_addr;
reg  [C_S_AXI_ADDR_WIDTH-1:0] ar_addr;
wire                          wr_en = s_axi_awready & s_axi_awvalid & s_axi_wready & s_axi_wvalid;

assign s_axi_bresp = 2'b00;
assign s_axi_rresp = 2'b00;

always @(posedge aclk) begin
    if (!aresetn) begin
        s_axi_awready <= 1'b0;
        s_axi_wready  <= 1'b0;
        aw_en         <= 1'b1;
        aw_addr       <= {C_S_AXI_ADDR_WIDTH{1'b0}};
    end else begin
        if (!s_axi_awready && s_axi_awvalid && s_axi_wvalid && aw_en) begin
            s_axi_awready <= 1'b1;
            s_axi_wready  <= 1'b1;
            aw_en         <= 1'b0;
            aw_addr       <= s_axi_awaddr;
        end else begin
            if (s_axi_bready && s_axi_bvalid) aw_en <= 1'b1;
            s_axi_awready <= 1'b0;
            s_axi_wready  <= 1'b0;
        end
    end
end

always @(posedge aclk) begin
    if (!aresetn)                            s_axi_bvalid <= 1'b0;
    else if (wr_en && !s_axi_bvalid)         s_axi_bvalid <= 1'b1;
    else if (s_axi_bvalid && s_axi_bready)   s_axi_bvalid <= 1'b0;
end

always @(posedge aclk) begin
    if (!aresetn) begin
        s_axi_arready <= 1'b0;
        ar_addr       <= {C_S_AXI_ADDR_WIDTH{1'b0}};
    end else if (!s_axi_arready && s_axi_arvalid && !s_axi_rvalid) begin
        s_axi_arready <= 1'b1;
        ar_addr       <= s_axi_araddr;
    end else begin
        s_axi_arready <= 1'b0;
    end
end

//-----------------------------------------------------------------------------
// control registers
//-----------------------------------------------------------------------------
reg         r_run;
reg         soft_rst;
reg  [7:0]  r_div;
reg  [10:0] r_rssi;
reg  [15:0] r_fc;
reg  [11:0] r_trig;
reg  [15:0] r_mask;
reg  [31:0] r_drain;
reg  [31:0] r_tail;

wire [IDX_W-1:0] wr_idx = aw_addr[C_S_AXI_ADDR_WIDTH-1:ADDR_LSB];

always @(posedge aclk) begin
    if (!aresetn) begin
        r_run    <= 1'b0;
        soft_rst <= 1'b0;
        r_div    <= 8'd5;
        r_rssi   <= 11'd0;
        r_fc     <= 16'd5220;
        r_trig   <= 12'd0;
        r_mask   <= 16'h00BE;
        r_drain  <= 32'd20000;
        r_tail   <= 32'd0;
    end else begin
        soft_rst <= 1'b0;
        if (wr_en) begin
            case (wr_idx)
                4'd0: begin r_run <= s_axi_wdata[0]; soft_rst <= s_axi_wdata[1]; end
                4'd2: r_div   <= s_axi_wdata[7:0];
                4'd3: r_rssi  <= s_axi_wdata[10:0];
                4'd4: r_fc    <= s_axi_wdata[15:0];
                4'd5: r_trig  <= s_axi_wdata[11:0];
                4'd6: r_mask  <= s_axi_wdata[15:0];
                4'd7: r_drain <= s_axi_wdata;
                4'd8: r_tail  <= s_axi_wdata;
                default: ;
            endcase
        end
    end
end

assign rssi_half_db            = r_rssi;
assign fc_in_mhz               = r_fc;
assign trigger_mode_setting_en = r_trig[0];
assign para_valid              = r_trig[1];
assign para_rx_sensitivity_th  = r_trig[11:2];

wire crst = (~aresetn) | soft_rst;

//-----------------------------------------------------------------------------
// input FIFO and sample pacer
//-----------------------------------------------------------------------------
localparam [2:0] ST_IDLE = 3'd0, ST_PLAY = 3'd1, ST_TAIL = 3'd2, ST_DRAIN = 3'd3, ST_END = 3'd4, ST_DONE = 3'd5;

reg  [2:0]  st;
reg  [7:0]  div_cnt;
reg         started;
reg         waiting;
reg         in_done;
reg         end_done;
reg         uflow_seen;
reg  [31:0] tail_cnt;
reg  [31:0] drain_cnt;
reg  [31:0] c_samples;
reg  [31:0] c_underflow;
wire [7:0]  min_div8 = MIN_DIV[7:0];
wire [7:0]  div_eff  = (r_div < min_div8) ? min_div8 : r_div;

wire        in_full, in_empty;
wire [32:0] in_dout;
wire        in_pop = (st == ST_PLAY) && r_run && (div_cnt == 8'd0) && !in_empty;
wire        end_ack;

assign s_axis_tready = ~in_full & aresetn;

brg_fifo #(.W(33), .AW(6)) u_in_fifo (
    .clk(aclk), .rst(crst),
    .wr(s_axis_tvalid & s_axis_tready), .din({s_axis_tlast, s_axis_tdata}), .full(in_full),
    .rd(in_pop), .dout(in_dout), .empty(in_empty)
);

always @(posedge aclk) begin
    if (crst) begin
        st               <= ST_IDLE;
        div_cnt          <= 8'd0;
        sample_in        <= 32'd0;
        sample_in_strobe <= 1'b0;
        started          <= 1'b0;
        waiting          <= 1'b0;
        in_done          <= 1'b0;
        end_done         <= 1'b0;
        uflow_seen       <= 1'b0;
        tail_cnt         <= 32'd0;
        drain_cnt        <= 32'd0;
        c_samples        <= 32'd0;
        c_underflow      <= 32'd0;
    end else begin
        sample_in_strobe <= 1'b0;
        case (st)
            ST_IDLE: begin
                if (r_run) begin
                    st      <= ST_PLAY;
                    div_cnt <= 8'd0;
                end
            end
            ST_PLAY: begin
                if (!r_run) begin
                    st <= ST_IDLE;                        // pause; the stream continues after run = 1
                end else if (div_cnt != 8'd0) begin
                    div_cnt <= div_cnt - 8'd1;
                end else if (!in_empty) begin
                    sample_in        <= in_dout[31:0];
                    sample_in_strobe <= 1'b1;
                    c_samples        <= c_samples + 32'd1;
                    started          <= 1'b1;
                    waiting          <= 1'b0;
                    div_cnt          <= div_eff - 8'd1;
                    if (in_dout[32]) begin
                        in_done  <= 1'b1;
                        tail_cnt <= r_tail;
                        st       <= ST_TAIL;
                    end
                end else if (started && !waiting) begin
                    waiting     <= 1'b1;                  // one count per late sample
                    uflow_seen  <= 1'b1;
                    c_underflow <= c_underflow + 32'd1;
                end
            end
            ST_TAIL: begin
                if (div_cnt != 8'd0) begin
                    div_cnt <= div_cnt - 8'd1;
                end else if (tail_cnt != 32'd0) begin
                    sample_in        <= 32'd0;
                    sample_in_strobe <= 1'b1;
                    c_samples        <= c_samples + 32'd1;
                    tail_cnt         <= tail_cnt - 32'd1;
                    div_cnt          <= div_eff - 8'd1;
                end else begin
                    drain_cnt <= r_drain;
                    st        <= ST_DRAIN;
                end
            end
            ST_DRAIN: begin
                if (drain_cnt != 32'd0) drain_cnt <= drain_cnt - 32'd1;
                else                    st        <= ST_END;
            end
            ST_END: begin
                if (end_ack) begin
                    end_done <= 1'b1;
                    st       <= ST_DONE;
                end
            end
            ST_DONE: begin
                if (!r_run) st <= ST_IDLE;
            end
            default: st <= ST_IDLE;
        endcase
    end
end

//-----------------------------------------------------------------------------
// event records: one FIFO per type, round-robin merge (one record per clock), output FIFO
//-----------------------------------------------------------------------------
localparam integer NSRC = 7;                              // record types 1..7 = sources 0..6

reg sp_d, lp_d;
always @(posedge aclk) begin
    if (crst) begin sp_d <= 1'b0; lp_d <= 1'b0; end
    else      begin sp_d <= short_preamble_detected; lp_d <= long_preamble_detected; end
end
wire sp_rise = short_preamble_detected & ~sp_d;
wire lp_rise = long_preamble_detected  & ~lp_d;

wire [23:0] ts = c_samples[23:0];

wire [NSRC-1:0] ev_valid;
wire [31:0]     ev_pay0 = {byte_count, 8'h00, byte_out};
wire [31:0]     ev_pay1 = {pkt_rate, pkt_len, 7'b0, fcs_ok};
wire [31:0]     ev_pay2 = {pkt_rate, pkt_len, 3'b0, ht_sgi, ht_aggr_last, ht_aggr, ht_unsupport, pkt_header_valid};
wire [31:0]     ev_pay3 = {phy_len_valid, 6'b0, n_ofdm_sym, n_bit_in_last_sym};
wire [31:0]     ev_pay4 = csi;
wire [31:0]     ev_pay5 = equalizer;
wire [31:0]     ev_pay6 = {phase_offset_taken[15:0], 14'b0, lp_rise, sp_rise};
assign ev_valid[0] = byte_out_strobe         & r_mask[1];
assign ev_valid[1] = fcs_out_strobe          & r_mask[2];
assign ev_valid[2] = pkt_header_valid_strobe & r_mask[3];
assign ev_valid[3] = fcs_out_strobe          & r_mask[4];
assign ev_valid[4] = csi_valid               & r_mask[5];
assign ev_valid[5] = equalizer_valid         & r_mask[6];
assign ev_valid[6] = (sp_rise | lp_rise)     & r_mask[7];

wire [NSRC*32-1:0] ev_pay = {ev_pay6, ev_pay5, ev_pay4, ev_pay3, ev_pay2, ev_pay1, ev_pay0};

wire [NSRC-1:0]    src_full, src_empty;
wire [NSRC*56-1:0] src_dout;
wire [NSRC-1:0]    src_pop;

genvar gi;
generate
    for (gi = 0; gi < NSRC; gi = gi + 1) begin : g_src
        localparam integer AWI = (gi == 4 || gi == 5) ? 6 : 4;   // CSI / EQ arrive in bursts of up to 64
        brg_fifo #(.W(56), .AW(AWI)) u_fifo (
            .clk(aclk), .rst(crst),
            .wr(ev_valid[gi]), .din({ts, ev_pay[gi*32 +: 32]}), .full(src_full[gi]),
            .rd(src_pop[gi]), .dout(src_dout[gi*56 +: 56]), .empty(src_empty[gi])
        );
    end
endgenerate

// round-robin pick: first non-empty source after the one served last
reg  [2:0] rr_last;
reg  [2:0] pick;
reg        pick_ok;
reg  [3:0] cand;
integer    j;
always @(*) begin
    pick_ok = 1'b0;
    pick    = 3'd0;
    cand    = 4'd0;
    for (j = 1; j <= NSRC; j = j + 1) begin
        cand = {1'b0, rr_last} + j[3:0];
        if (cand >= 4'd7) cand = cand - 4'd7;
        if (!pick_ok && !src_empty[cand[2:0]]) begin
            pick_ok = 1'b1;
            pick    = cand[2:0];
        end
    end
end

// output FIFO {tlast, record}
wire        out_full, out_empty;
wire [64:0] out_dout;
wire        all_src_empty = &src_empty;
assign      end_ack       = (st == ST_END) && all_src_empty && !out_full;
wire        take          = !end_ack && pick_ok && !out_full;
wire        out_wr        = end_ack | take;
wire [55:0] pick_dout     = src_dout[pick*56 +: 56];
wire [3:0]  pick_type     = {1'b0, pick} + 4'd1;
wire [64:0] out_din       = end_ack ? {1'b1, 4'hF, 4'h0, c_samples[23:0], c_samples}
                                    : {1'b0, pick_type, 4'h0, pick_dout};
wire        out_pop       = m_axis_tready & ~out_empty;

assign src_pop = take ? (7'd1 << pick) : 7'd0;

brg_fifo #(.W(65), .AW(8)) u_out_fifo (
    .clk(aclk), .rst(crst),
    .wr(out_wr), .din(out_din), .full(out_full),
    .rd(out_pop), .dout(out_dout), .empty(out_empty)
);

assign m_axis_tvalid = ~out_empty;
assign m_axis_tdata  = out_empty ? 64'd0 : out_dout[63:0];
assign m_axis_tlast  = ~out_empty & out_dout[64];
assign m_axis_tkeep  = 8'hFF;

// counters
wire [NSRC-1:0] ev_drop = ev_valid & src_full;
reg  [3:0]      ndrop;
integer         k;
always @(*) begin
    ndrop = 4'd0;
    for (k = 0; k < NSRC; k = k + 1) ndrop = ndrop + {3'd0, ev_drop[k]};
end

reg [31:0] c_records, c_drops, c_pkts, c_fcs_ok;
reg        drop_seen;
always @(posedge aclk) begin
    if (crst) begin
        rr_last   <= 3'd6;
        c_records <= 32'd0;
        c_drops   <= 32'd0;
        c_pkts    <= 32'd0;
        c_fcs_ok  <= 32'd0;
        drop_seen <= 1'b0;
    end else begin
        if (take)             rr_last   <= pick;
        if (out_wr)           c_records <= c_records + 32'd1;
        if (ndrop != 4'd0) begin
            c_drops   <= c_drops + {28'd0, ndrop};
            drop_seen <= 1'b1;
        end
        if (fcs_out_strobe)           c_pkts   <= c_pkts + 32'd1;
        if (fcs_out_strobe && fcs_ok) c_fcs_ok <= c_fcs_ok + 32'd1;
    end
end

//-----------------------------------------------------------------------------
// register read
//-----------------------------------------------------------------------------
wire [IDX_W-1:0] rd_idx = ar_addr[C_S_AXI_ADDR_WIDTH-1:ADDR_LSB];
wire [31:0] status_word = {22'd0, r_run, out_empty, in_empty, drop_seen, uflow_seen, end_done, in_done, st};
reg  [31:0] rd_mux;
always @(*) begin
    case (rd_idx)
        4'd0:  rd_mux = {31'd0, r_run};
        4'd1:  rd_mux = status_word;
        4'd2:  rd_mux = {24'd0, r_div};
        4'd3:  rd_mux = {21'd0, r_rssi};
        4'd4:  rd_mux = {16'd0, r_fc};
        4'd5:  rd_mux = {20'd0, r_trig};
        4'd6:  rd_mux = {16'd0, r_mask};
        4'd7:  rd_mux = r_drain;
        4'd8:  rd_mux = r_tail;
        4'd9:  rd_mux = c_samples;
        4'd10: rd_mux = c_underflow;
        4'd11: rd_mux = c_records;
        4'd12: rd_mux = c_drops;
        4'd13: rd_mux = c_pkts;
        4'd14: rd_mux = c_fcs_ok;
        4'd15: rd_mux = ID_VALUE;
        default: rd_mux = 32'd0;
    endcase
end

always @(posedge aclk) begin
    if (!aresetn) begin
        s_axi_rvalid <= 1'b0;
        s_axi_rdata  <= 32'd0;
    end else if (s_axi_arready && s_axi_arvalid && !s_axi_rvalid) begin
        s_axi_rvalid <= 1'b1;
        s_axi_rdata  <= rd_mux;
    end else if (s_axi_rvalid && s_axi_rready) begin
        s_axi_rvalid <= 1'b0;
    end
end

//-----------------------------------------------------------------------------
// LEDs
//-----------------------------------------------------------------------------
reg [26:0] hb_cnt;
reg [23:0] str_ok, str_err, str_dem;
always @(posedge aclk) begin
    if (!aresetn) begin
        hb_cnt  <= 27'd0;
        str_ok  <= 24'd0;
        str_err <= 24'd0;
        str_dem <= 24'd0;
    end else begin
        hb_cnt  <= hb_cnt + 27'd1;
        str_ok  <= (fcs_out_strobe &&  fcs_ok) ? 24'hFFFFFF : (str_ok  != 24'd0 ? str_ok  - 24'd1 : 24'd0);
        str_err <= (fcs_out_strobe && !fcs_ok) ? 24'hFFFFFF : (str_err != 24'd0 ? str_err - 24'd1 : 24'd0);
        str_dem <= demod_is_ongoing            ? 24'hFFFFFF : (str_dem != 24'd0 ? str_dem - 24'd1 : 24'd0);
    end
end

assign led = {end_done, drop_seen, uflow_seen, (str_dem != 24'd0), (str_err != 24'd0), (str_ok != 24'd0),
              (st == ST_PLAY || st == ST_TAIL), hb_cnt[26]};

endmodule

//=============================================================================
// brg_fifo -- synchronous FIFO, first-word fall-through (dout valid while !empty), distributed RAM
//=============================================================================
module brg_fifo #(
    parameter integer W  = 32,
    parameter integer AW = 4
) (
    input  wire         clk,
    input  wire         rst,
    input  wire         wr,
    input  wire [W-1:0] din,
    output wire         full,
    input  wire         rd,
    output wire [W-1:0] dout,
    output wire         empty
);
    (* ram_style = "distributed" *) reg [W-1:0] mem [0:(1<<AW)-1];
    reg [AW:0] wp, rp;
    assign empty = (wp == rp);
    assign full  = (wp[AW] != rp[AW]) && (wp[AW-1:0] == rp[AW-1:0]);
    assign dout  = mem[rp[AW-1:0]];
    always @(posedge clk) begin
        if (wr && !full) mem[wp[AW-1:0]] <= din;
    end
    always @(posedge clk) begin
        if (rst) begin
            wp <= {(AW+1){1'b0}};
            rp <= {(AW+1){1'b0}};
        end else begin
            if (wr && !full)  wp <= wp + 1'b1;
            if (rd && !empty) rp <= rp + 1'b1;
        end
    end
endmodule
