// SPDX-License-Identifier: Apache-2.0
`timescale 1ns / 1ps
//=============================================================================
// tb_board.v -- board data path in simulation: openofdm_rx (full receiver, top level with its AXI-Lite
// registers) + ofdm_rx_dma_bridge, driven the way the ARM + AXI DMA will drive them on the ZCU102:
//   - openofdm_rx registers written over AXI-Lite with the values dot11_tb uses as constants
//   - IQ samples streamed through the bridge's AXI4-Stream input (file board_stim.txt in the run directory, or
//     +stim=<path>; lines with two integers are samples, other lines are skipped), TLAST on the last sample
//   - records collected from the bridge's AXI4-Stream output (random back-pressure) into
//     board_records.txt (16 hex digits per line) until the END record
// The records are compared offline with the dot11_tb dumps of the same stimulus (byte_out / fcs_out / phy_len).
//=============================================================================
module tb_board;
    reg clk = 1'b0;
    reg rstn = 1'b0;
    always #5 clk = ~clk;                                  // 100 MHz

    // ---------------- openofdm_rx AXI-Lite ----------------
    reg  [6:0]  rx_awaddr = 0, rx_araddr = 0;
    reg         rx_awvalid = 0, rx_wvalid = 0, rx_arvalid = 0;
    reg  [31:0] rx_wdata = 0;
    wire        rx_awready, rx_wready, rx_bvalid, rx_arready, rx_rvalid;
    wire [1:0]  rx_bresp, rx_rresp;
    wire [31:0] rx_rdata;
    // ---------------- bridge AXI-Lite ----------------
    reg  [5:0]  br_awaddr = 0, br_araddr = 0;
    reg         br_awvalid = 0, br_wvalid = 0, br_arvalid = 0;
    reg  [31:0] br_wdata = 0;
    wire        br_awready, br_wready, br_bvalid, br_arready, br_rvalid;
    wire [1:0]  br_bresp, br_rresp;
    wire [31:0] br_rdata;
    // ---------------- streams ----------------
    reg  [31:0] s_tdata = 0;
    reg         s_tvalid = 0, s_tlast = 0;
    wire        s_tready;
    wire [63:0] m_tdata;
    wire [7:0]  m_tkeep;
    wire        m_tvalid, m_tlast;
    reg         m_tready = 1'b1;
    // ---------------- receiver <-> bridge ----------------
    wire [31:0] sample_in;
    wire        sample_in_strobe;
    wire [10:0] rssi_half_db;
    wire [15:0] fc_in_mhz;
    wire        trigger_mode_setting_en, para_valid;
    wire [9:0]  para_rx_sensitivity_th;
    wire        demod_is_ongoing, short_preamble_detected, long_preamble_detected;
    wire        pkt_header_valid, pkt_header_valid_strobe, ht_unsupport, ht_aggr, ht_aggr_last, ht_sgi;
    wire [7:0]  pkt_rate, byte_out;
    wire [15:0] pkt_len, byte_count;
    wire        byte_out_strobe, fcs_out_strobe, fcs_ok, csi_valid, equalizer_valid, ofdm_symbol_eq_out_pulse;
    wire [31:0] csi, phase_offset_taken, equalizer;
    wire [14:0] n_ofdm_sym;
    wire [9:0]  n_bit_in_last_sym;
    wire        phy_len_valid;
    wire [7:0]  led;

    openofdm_rx u_rx (
        .trigger_mode_setting_en(trigger_mode_setting_en), .para_valid(para_valid),
        .para_rx_sensitivity_th(para_rx_sensitivity_th), .rssi_half_db(rssi_half_db),
        .sample_in(sample_in), .sample_in_strobe(sample_in_strobe), .Fc_in_MHz(fc_in_mhz),
        .demod_is_ongoing(demod_is_ongoing), .short_preamble_detected(short_preamble_detected),
        .long_preamble_detected(long_preamble_detected), .pkt_header_valid(pkt_header_valid),
        .pkt_header_valid_strobe(pkt_header_valid_strobe), .ht_unsupport(ht_unsupport), .pkt_rate(pkt_rate),
        .pkt_len(pkt_len), .ht_aggr(ht_aggr), .ht_aggr_last(ht_aggr_last), .ht_sgi(ht_sgi),
        .byte_out_strobe(byte_out_strobe), .byte_out(byte_out), .byte_count(byte_count),
        .fcs_out_strobe(fcs_out_strobe), .fcs_ok(fcs_ok), .csi(csi), .csi_valid(csi_valid),
        .phase_offset_taken(phase_offset_taken), .equalizer(equalizer), .equalizer_valid(equalizer_valid),
        .ofdm_symbol_eq_out_pulse(ofdm_symbol_eq_out_pulse), .n_ofdm_sym(n_ofdm_sym),
        .n_bit_in_last_sym(n_bit_in_last_sym), .phy_len_valid(phy_len_valid),
        .s00_axi_aclk(clk), .s00_axi_aresetn(rstn),
        .s00_axi_awaddr(rx_awaddr), .s00_axi_awprot(3'd0), .s00_axi_awvalid(rx_awvalid), .s00_axi_awready(rx_awready),
        .s00_axi_wdata(rx_wdata), .s00_axi_wstrb(4'hF), .s00_axi_wvalid(rx_wvalid), .s00_axi_wready(rx_wready),
        .s00_axi_bresp(rx_bresp), .s00_axi_bvalid(rx_bvalid), .s00_axi_bready(1'b1),
        .s00_axi_araddr(rx_araddr), .s00_axi_arprot(3'd0), .s00_axi_arvalid(rx_arvalid), .s00_axi_arready(rx_arready),
        .s00_axi_rdata(rx_rdata), .s00_axi_rresp(rx_rresp), .s00_axi_rvalid(rx_rvalid), .s00_axi_rready(1'b1)
    );

    ofdm_rx_dma_bridge u_br (
        .aclk(clk), .aresetn(rstn),
        .s_axi_awaddr(br_awaddr), .s_axi_awprot(3'd0), .s_axi_awvalid(br_awvalid), .s_axi_awready(br_awready),
        .s_axi_wdata(br_wdata), .s_axi_wstrb(4'hF), .s_axi_wvalid(br_wvalid), .s_axi_wready(br_wready),
        .s_axi_bresp(br_bresp), .s_axi_bvalid(br_bvalid), .s_axi_bready(1'b1),
        .s_axi_araddr(br_araddr), .s_axi_arprot(3'd0), .s_axi_arvalid(br_arvalid), .s_axi_arready(br_arready),
        .s_axi_rdata(br_rdata), .s_axi_rresp(br_rresp), .s_axi_rvalid(br_rvalid), .s_axi_rready(1'b1),
        .s_axis_tdata(s_tdata), .s_axis_tvalid(s_tvalid), .s_axis_tready(s_tready), .s_axis_tlast(s_tlast),
        .m_axis_tdata(m_tdata), .m_axis_tkeep(m_tkeep), .m_axis_tvalid(m_tvalid), .m_axis_tready(m_tready),
        .m_axis_tlast(m_tlast),
        .sample_in(sample_in), .sample_in_strobe(sample_in_strobe), .rssi_half_db(rssi_half_db), .fc_in_mhz(fc_in_mhz),
        .trigger_mode_setting_en(trigger_mode_setting_en), .para_valid(para_valid),
        .para_rx_sensitivity_th(para_rx_sensitivity_th),
        .demod_is_ongoing(demod_is_ongoing), .short_preamble_detected(short_preamble_detected),
        .long_preamble_detected(long_preamble_detected), .pkt_header_valid(pkt_header_valid),
        .pkt_header_valid_strobe(pkt_header_valid_strobe), .ht_unsupport(ht_unsupport), .pkt_rate(pkt_rate),
        .pkt_len(pkt_len), .ht_aggr(ht_aggr), .ht_aggr_last(ht_aggr_last), .ht_sgi(ht_sgi),
        .byte_out_strobe(byte_out_strobe), .byte_out(byte_out), .byte_count(byte_count),
        .fcs_out_strobe(fcs_out_strobe), .fcs_ok(fcs_ok), .csi(csi), .csi_valid(csi_valid),
        .phase_offset_taken(phase_offset_taken), .equalizer(equalizer), .equalizer_valid(equalizer_valid),
        .n_ofdm_sym(n_ofdm_sym), .n_bit_in_last_sym(n_bit_in_last_sym), .phy_len_valid(phy_len_valid),
        .led(led)
    );

    // ---------------- AXI-Lite tasks ----------------
    task rx_write(input [6:0] a, input [31:0] d);
        begin
            @(posedge clk); rx_awaddr <= a; rx_wdata <= d; rx_awvalid <= 1'b1; rx_wvalid <= 1'b1;
            @(posedge clk); while (!(rx_awready && rx_wready)) @(posedge clk);
            rx_awvalid <= 1'b0; rx_wvalid <= 1'b0;
            while (!rx_bvalid) @(posedge clk);
            @(posedge clk);
        end
    endtask
    reg [31:0] rd_val;
    task rx_read(input [6:0] a);
        begin
            @(posedge clk); rx_araddr <= a; rx_arvalid <= 1'b1;
            @(posedge clk); while (!rx_arready) @(posedge clk);
            rx_arvalid <= 1'b0;
            while (!rx_rvalid) @(posedge clk);
            rd_val = rx_rdata;
            @(posedge clk);
        end
    endtask
    task br_write(input [5:0] a, input [31:0] d);
        begin
            @(posedge clk); br_awaddr <= a; br_wdata <= d; br_awvalid <= 1'b1; br_wvalid <= 1'b1;
            @(posedge clk); while (!(br_awready && br_wready)) @(posedge clk);
            br_awvalid <= 1'b0; br_wvalid <= 1'b0;
            while (!br_bvalid) @(posedge clk);
            @(posedge clk);
        end
    endtask
    task br_read(input [5:0] a);
        begin
            @(posedge clk); br_araddr <= a; br_arvalid <= 1'b1;
            @(posedge clk); while (!br_arready) @(posedge clk);
            br_arvalid <= 1'b0;
            while (!br_rvalid) @(posedge clk);
            rd_val = br_rdata;
            @(posedge clk);
        end
    endtask

    // ---------------- stimulus file -> AXI4-Stream ----------------
    reg [8*512-1:0] stim;
    reg [8*1024-1:0] line;
    integer fin, rr, nitems, vi, vq, d0, nfile = 0;
    reg        pend_ok;
    reg [31:0] pend;
    reg        src_go = 1'b0;

    task get_sample(output ok, output [31:0] w);
        integer done;
        begin
            ok = 1'b0; w = 32'd0; done = 0;
            while (!done) begin
                rr = $fgets(line, fin);
                if (rr == 0) begin
                    done = 1;
                end else begin
                    nitems = $sscanf(line, "%d %d %d", vi, vq, d0);
                    if (nitems == 2) begin
                        w = {vi[15:0], vq[15:0]};
                        ok = 1'b1;
                        done = 1;
                    end
                end
            end
        end
    endtask

    reg        nok;
    reg [31:0] nw;
    always @(posedge clk) begin
        if (s_tvalid && s_tready) s_tvalid <= 1'b0;
        if (src_go && pend_ok && (!s_tvalid || s_tready)) begin
            s_tdata  <= pend;
            s_tvalid <= 1'b1;
            get_sample(nok, nw);
            s_tlast  <= !nok;
            pend     = nw;
            pend_ok  = nok;
            nfile    = nfile + 1;
        end
    end

    // ---------------- record sink ----------------
    integer fo, nrec = 0, seed = 7;
    reg     got_end = 1'b0;
    always @(posedge clk) begin
        m_tready <= (($random(seed) & 7) != 0);             // ~12% back-pressure
        if (m_tvalid && m_tready) begin
            $fwrite(fo, "%016h\n", m_tdata);
            nrec = nrec + 1;
            if (m_tlast) got_end <= 1'b1;
        end
    end

    // ---------------- sequence ----------------
    initial begin
        if (!$value$plusargs("stim=%s", stim)) stim = "board_stim.txt";   // default: stimulus copied into the run directory
        fin = $fopen(stim, "r");
        if (fin == 0) begin
            $display("TB-BOARD: cannot open %0s", stim);
            $finish;
        end
        get_sample(pend_ok, pend);
        fo = $fopen("board_records.txt", "w");

        repeat (20) @(posedge clk);
        rstn = 1'b1;
        repeat (20) @(posedge clk);

        // openofdm_rx configuration = the constants of dot11_tb
        rx_write(7'h04, 32'h0000_0001);   // reg1: force_ht_smoothing 1, threshold_scale 1 (bit 8 = 0),
                                          //       watchdog on (bit 13 = 0), power_trigger forced (bit 12 = 0)
        rx_write(7'h08, 32'h0040_0000);   // reg2: power threshold 0, dc_running_sum_th 64
        rx_write(7'h0C, 32'd100);         // reg3: min_plateau 100
        rx_write(7'h10, 32'h06A4_E001);   // reg4: soft decoding, min_signal_len_th 14, max_signal_len_th 1700
        rx_write(7'h14, 32'h0000_0304);   // reg5: fft_win_shift 4, small_eq_out_counter_th 48
        rx_write(7'h48, 32'd22);          // reg18: phase_offset_abs_th 22
        rx_write(7'h00, 32'h0000_0001);   // receiver reset pulse
        rx_write(7'h00, 32'h0000_0000);
        rx_read(7'h7C); $display("TB-BOARD: openofdm_rx git rev register %h", rd_val);

        br_read(6'h3C); $display("TB-BOARD: bridge ID %h", rd_val);
        br_write(6'h18, 32'h0000_00BE);   // records: all but EQ
        br_write(6'h1C, 32'd20000);       // drain
        src_go = 1'b1;
        repeat (200) @(posedge clk);      // let the input FIFO fill (as the DMA would)
        br_write(6'h00, 32'h0000_0001);   // run
        $display("TB-BOARD: run at %0t, stimulus %0s", $time, stim);

        wait (got_end == 1'b1);
        repeat (20) @(posedge clk);
        br_read(6'h04); $display("TB-BOARD: STATUS    %h", rd_val);
        br_read(6'h24); $display("TB-BOARD: SAMPLES   %0d (file %0d)", rd_val, nfile);
        br_read(6'h28); $display("TB-BOARD: UNDERFLOW %0d", rd_val);
        br_read(6'h2C); $display("TB-BOARD: RECORDS   %0d (sink %0d)", rd_val, nrec);
        br_read(6'h30); $display("TB-BOARD: DROPS     %0d", rd_val);
        br_read(6'h34); $display("TB-BOARD: PKTS      %0d", rd_val);
        br_read(6'h38); $display("TB-BOARD: FCS_OK    %0d", rd_val);
        $fclose(fo);
        $display("TB-BOARD-DONE at %0t", $time);
        $finish;
    end

    initial begin
        #200000000;                       // 200 ms simulated
        $display("TB-BOARD-TIMEOUT");
        $finish;
    end
endmodule
