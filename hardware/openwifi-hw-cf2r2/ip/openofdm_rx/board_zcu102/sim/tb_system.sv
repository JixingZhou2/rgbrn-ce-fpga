// SPDX-License-Identifier: Apache-2.0
`timescale 1ns / 1ps
//=============================================================================
// tb_system.sv -- system-level simulation of the ZCU102 block design (system_wrapper) of openwifi-hw-rtlbnn:
// Zynq UltraScale+ PS VIP (ARM register accesses on M_AXI_HPM0_FPD, DDR model behind S_AXI_HP0_FPD), AXI DMA,
// SmartConnects, openofdm_rx (full receiver, RTL) and ofdm_rx_dma_bridge -- the data path of the board:
//   1. board_stim.txt (lines with two integers = samples, other lines skipped) -> 32-bit words {I16,Q16} in
//      board_iq.hex, pre-loaded into the DDR model at IQ_ADDR (the DMA buffer the ARM would fill)
//   2. openofdm_rx / bridge / AXI DMA registers written through the PS master exactly as the README run
//      sequence: S2MM armed first (REC_BYTES buffer at REC_ADDR), then MM2S (4 x samples bytes), then CTRL run
//   3. the bridge ends the run with the END record (TLAST): S2MM goes idle, S2MM_LENGTH = bytes received;
//      the records are read back from the DDR model into sys_records.txt (16 hex digits per line, the format
//      of tb_board / cmp_board.py)
//      A monitor on the PS boundary (S_AXI_HP0_FPD write channels) keeps every record beat the PS accepted;
//      the file is written from the backdoor read, or from the monitor for records the DDR model returns as X
//      (the VIP's DDR write arbiter has a #0 race for an isolated final burst), and the two are compared.
//   Define TB_SYS_STOP (GUI runs) to end with $stop instead of $finish.
//   4. channel-estimator probes (chan_est_inst): sys_ce_probe.txt (START / DONE / HVAL with sample index,
//      100 MHz cycle number, latency, scalars), sys_ce_y_in.txt (the two L-LTF symbols the core consumed),
//      sys_ce_h.txt (H written by the core, raw hmem); the DPI checker inside ce_core_dpi.sv (C++ fixed-point
//      reference) writes ce_xcheck.txt as in every simulation of the tree
//   Runtime controls (decimal +NAME=value overrides the same-named parameter):
//     TB_MAX_SAMPLES=0: EOF; otherwise cap transmitted samples.
//     TB_PACKET_LIMIT=0: all; otherwise cap at limit * TB_PACKET_STRIDE_SAMPLES.
//       The stride must describe the transmitted stimulus, including gaps. This
//       limit never depends on decoded packets or successful FCS results.
//     TB_TIMEOUT_MS=0: automatic, at least 40 ms; otherwise a simulation deadline.
//     TB_DRAIN_CYCLES=20000: receiver clocks after the final input sample.
//     TB_REC_BYTES=1048576: DMA/monitor capacity, a multiple of eight bytes.
//   The 26-bit DMA length and 24-bit record timestamp limit each invocation to
//   16,777,215 input samples. Longer experiments must use separate invocations.
//=============================================================================
module tb_system #(
    parameter longint unsigned TB_MAX_SAMPLES = 0,
    parameter longint unsigned TB_PACKET_LIMIT = 0,
    parameter longint unsigned TB_PACKET_STRIDE_SAMPLES = 0,
    parameter longint unsigned TB_TIMEOUT_MS = 0,
    parameter longint unsigned TB_DRAIN_CYCLES = 20000,
    parameter longint unsigned TB_REC_BYTES = 1048576
);
    localparam [39:0]  IQ_ADDR   = 40'h00_1000_0000;
    localparam [39:0]  REC_ADDR  = 40'h00_2000_0000;
    // system_axi_dma_0_0 has C_SG_LENGTH_WIDTH=26 in the checked-in BD/XCI.
    localparam longint unsigned DMA_MAX_BYTES = 64'd67108863;
    localparam longint unsigned MAX_SAMPLE_COUNT = 64'd16777215;
    // Keep the conversion from millisecond delays to 1 ps simulation ticks in
    // range even on simulators using a 64-bit unsigned tick counter.
    localparam longint unsigned MAX_TIMEOUT_MS = 64'd18446744073;
    localparam [31:0]  RX_BASE   = 32'hA000_0000;
    localparam [31:0]  BR_BASE   = 32'hA001_0000;
    localparam [31:0]  DMA_BASE  = 32'hA002_0000;

    longint unsigned cfg_max_samples, cfg_packet_limit, cfg_packet_stride;
    longint unsigned cfg_timeout_ms, cfg_timeout_ns, cfg_drain_cycles, cfg_rec_bytes;
    longint unsigned cfg_sample_limit, cfg_packet_samples;
    integer rec_capacity;
    reg [63:0] rec_mon [];
    bit        rec_mon_v [];
    bit config_ready = 1'b0;

    // Parse the whole argument rather than accepting a numeric prefix such as
    // "100garbage". Decimal nonnegative values are used consistently by scripts.
    task read_setting(input string name, input bit present, inout longint unsigned value);
        string raw;
        integer k, ch;
        longint unsigned parsed;
        begin
            if ($value$plusargs({name, "=%s"}, raw)) begin
                if (raw.len() == 0) $fatal(1, "TB-SYS-CONFIG-ERROR: empty %s", name);
                parsed = 0;
                for (k = 0; k < raw.len(); k = k + 1) begin
                    ch = raw.getc(k);
                    if (ch < 48 || ch > 57)
                        $fatal(1, "TB-SYS-CONFIG-ERROR: %s must be a nonnegative decimal integer, got %s", name, raw);
                    if (parsed > (64'hffff_ffff_ffff_ffff - (ch - 48)) / 10)
                        $fatal(1, "TB-SYS-CONFIG-ERROR: %s overflows 64 bits", name);
                    parsed = parsed * 10 + (ch - 48);
                end
                value = parsed;
            end else if (present)
                $fatal(1, "TB-SYS-CONFIG-ERROR: %s requires = followed by a decimal integer", name);
        end
    endtask

    task configure_run;
        begin
            cfg_max_samples = TB_MAX_SAMPLES;
            cfg_packet_limit = TB_PACKET_LIMIT;
            cfg_packet_stride = TB_PACKET_STRIDE_SAMPLES;
            cfg_timeout_ms = TB_TIMEOUT_MS;
            cfg_drain_cycles = TB_DRAIN_CYCLES;
            cfg_rec_bytes = TB_REC_BYTES;
            // XSim requires literal arguments to $test$plusargs (a variable
            // string can trigger an elaborator assertion in Vivado 2025.2).
            read_setting("TB_MAX_SAMPLES", $test$plusargs("TB_MAX_SAMPLES"), cfg_max_samples);
            read_setting("TB_PACKET_LIMIT", $test$plusargs("TB_PACKET_LIMIT"), cfg_packet_limit);
            read_setting("TB_PACKET_STRIDE_SAMPLES", $test$plusargs("TB_PACKET_STRIDE_SAMPLES"), cfg_packet_stride);
            read_setting("TB_TIMEOUT_MS", $test$plusargs("TB_TIMEOUT_MS"), cfg_timeout_ms);
            read_setting("TB_DRAIN_CYCLES", $test$plusargs("TB_DRAIN_CYCLES"), cfg_drain_cycles);
            read_setting("TB_REC_BYTES", $test$plusargs("TB_REC_BYTES"), cfg_rec_bytes);
            if (cfg_max_samples > MAX_SAMPLE_COUNT)
                $fatal(1, "TB-SYS-CONFIG-ERROR: TB_MAX_SAMPLES exceeds DMA/24-bit timestamp maximum %0d", MAX_SAMPLE_COUNT);
            if (cfg_packet_limit != 0 && cfg_packet_stride == 0)
                $fatal(1, "TB-SYS-CONFIG-ERROR: TB_PACKET_LIMIT requires explicit TB_PACKET_STRIDE_SAMPLES");
            if (cfg_packet_stride > MAX_SAMPLE_COUNT || cfg_packet_limit > MAX_SAMPLE_COUNT)
                $fatal(1, "TB-SYS-CONFIG-ERROR: packet limit/stride exceeds sample boundary");
            cfg_sample_limit = cfg_max_samples;
            cfg_packet_samples = cfg_packet_limit * cfg_packet_stride;
            if (cfg_packet_samples > MAX_SAMPLE_COUNT)
                $fatal(1, "TB-SYS-CONFIG-ERROR: packet limit times stride exceeds DMA/24-bit timestamp maximum %0d", MAX_SAMPLE_COUNT);
            if (cfg_packet_samples != 0 && (cfg_sample_limit == 0 || cfg_packet_samples < cfg_sample_limit))
                cfg_sample_limit = cfg_packet_samples;
            if (cfg_timeout_ms > MAX_TIMEOUT_MS)
                $fatal(1, "TB-SYS-CONFIG-ERROR: TB_TIMEOUT_MS exceeds 64-bit simulation time boundary");
            if (cfg_drain_cycles > 64'hffff_ffff)
                $fatal(1, "TB-SYS-CONFIG-ERROR: TB_DRAIN_CYCLES exceeds the bridge 32-bit register");
            if (cfg_rec_bytes < 8 || cfg_rec_bytes > DMA_MAX_BYTES || cfg_rec_bytes % 8 != 0)
                $fatal(1, "TB-SYS-CONFIG-ERROR: TB_REC_BYTES must be a multiple of 8 in [8, 67108856]");
            rec_capacity = cfg_rec_bytes / 8;
            rec_mon = new[rec_capacity];
            rec_mon_v = new[rec_capacity];
            $display("TB-SYS-CONFIG: max_samples=%0d packet_limit=%0d packet_stride=%0d sample_limit=%0d drain_cycles=%0d rec_bytes=%0d timeout_ms=%0d",
                     cfg_max_samples, cfg_packet_limit, cfg_packet_stride, cfg_sample_limit,
                     cfg_drain_cycles, cfg_rec_bytes, cfg_timeout_ms);
        end
    endtask

    // ---- 300 MHz differential board clock (USER_SI570) ----
    reg clk_p = 1'b0;
    always begin #1.667 clk_p = 1'b1; #1.666 clk_p = 1'b0; end
    wire clk_n = ~clk_p;
    wire [7:0] led;

    system_wrapper dut (
        .user_si570_sysclk_clk_p(clk_p),
        .user_si570_sysclk_clk_n(clk_n),
        .led_8bits(led)
    );

`define PS  dut.system_i.zynq_ultra_ps_e_0.inst
`define RX  dut.system_i.openofdm_rx_0.inst
`define BR  dut.system_i.ofdm_rx_dma_bridge_0.inst
`define CE  dut.system_i.openofdm_rx_0.inst.dot11_i.equalizer_inst.chan_est_inst
`define CLK dut.system_i.openofdm_rx_0.inst.s00_axi_aclk

    // ---------------------------------------------------------------- PS master register access
    reg [1:0]    resp;
    reg [2047:0] rdata;
    reg [31:0]   rd_val;
    integer      n_err = 0;

    task ps_write(input [31:0] addr, input [31:0] data);
        begin
            `PS.write_data({8'h00, addr}, 4, data, resp);
            if (resp != 2'b00) begin n_err = n_err + 1; $display("TB-SYS: write 0x%08x resp %0d", addr, resp); end
        end
    endtask

    task ps_read(input [31:0] addr, output [31:0] val);
        begin
            `PS.read_data({8'h00, addr}, 4, rdata, resp);
            if (resp != 2'b00) begin n_err = n_err + 1; $display("TB-SYS: read 0x%08x resp %0d", addr, resp); end
            val = rdata[31:0];
        end
    endtask

    // ---------------------------------------------------------------- stimulus -> hex words for the DDR model
    reg [8*1024-1:0] line;
    integer fin, fhex, rr, nitems, vi, vq, d0, nsamp;
    reg [31:0] first_word, word;

    task convert_stimulus;
        begin
            nsamp = 0;
            fin = $fopen("board_stim.txt", "r");
            if (fin == 0) $fatal(1, "TB-SYS-INPUT-ERROR: cannot open board_stim.txt");
            fhex = $fopen("board_iq.hex", "w");
            if (fhex == 0) $fatal(1, "TB-SYS-INPUT-ERROR: cannot create board_iq.hex");
            rr = $fgets(line, fin);
            while (rr != 0 && (cfg_sample_limit == 0 || nsamp < cfg_sample_limit)) begin
                nitems = $sscanf(line, "%d %d %d", vi, vq, d0);
                if (nitems == 2) begin
                    if (nsamp >= MAX_SAMPLE_COUNT)
                        $fatal(1, "TB-SYS-INPUT-ERROR: input exceeds %0d samples; split the experiment or select an explicit sample limit", MAX_SAMPLE_COUNT);
                    if (vi < -32768 || vi > 32767 || vq < -32768 || vq > 32767)
                        $fatal(1, "TB-SYS-INPUT-ERROR: sample %0d does not fit signed I16/Q16 (%0d, %0d)", nsamp, vi, vq);
                    word[31:16] = vi[15:0];
                    word[15:0]  = vq[15:0];
                    if (nsamp == 0) first_word = word;
                    $fwrite(fhex, "%08x\n", word);
                    nsamp = nsamp + 1;
                end
                rr = $fgets(line, fin);
            end
            $fclose(fhex);
            $fclose(fin);
            if (nsamp == 0) $fatal(1, "TB-SYS-INPUT-ERROR: no IQ samples selected");
            if (cfg_sample_limit != 0 && nsamp == cfg_sample_limit && rr != 0)
                $display("TB-SYS-CONFIG: explicit transmitted-sample cap reached at %0d samples", nsamp);
            $display("TB-SYS: %0d samples in board_stim.txt", nsamp);
            // 100 MHz receiver, 20 Msps playback; include a factor of two and
            // 10 ms setup/readback allowance. Keep the historical 40 ms floor.
            if (cfg_timeout_ms == 0) begin
                cfg_timeout_ns = 2 * (64'd50 * nsamp + 64'd10 * cfg_drain_cycles) + 64'd10000000;
                if (cfg_timeout_ns < 64'd40000000) cfg_timeout_ns = 64'd40000000;
            end else cfg_timeout_ns = cfg_timeout_ms * 64'd1000000;
            $display("TB-SYS-CONFIG: selected_samples=%0d iq_bytes=%0d record_capacity=%0d timeout_ns=%0d",
                     nsamp, 64'd4 * nsamp, rec_capacity, cfg_timeout_ns);
            config_ready = 1'b1;
        end
    endtask

    // ---------------------------------------------------------------- channel estimator probes
    longint unsigned cyc = 0;
    always @(posedge `CLK) cyc = cyc + 1;

    integer pf, yf, hf, cek, nrun = 0;
    longint unsigned t_start = 0;
    reg cs_d = 1'b0, cd_d = 1'b0, hv_d = 1'b0;
    initial begin
        pf = $fopen("sys_ce_probe.txt", "w");
        yf = $fopen("sys_ce_y_in.txt", "w");
        hf = $fopen("sys_ce_h.txt", "w");
        $fwrite(pf, "# event sample_index cycle time_ns lat_cycles snr_hat_q4 g_q15 noise_est call_cnt\n");
        $fwrite(yf, "# sample_index bin y1_i y1_q y2_i y2_q\n");
        $fwrite(hf, "# sample_index bin h_i h_q\n");
    end
    always @(posedge `CLK) begin
        cs_d <= `CE.core_start;
        cd_d <= `CE.core_done;
        hv_d <= `CE.h_valid;
        if (`CE.core_start && !cs_d) begin
            t_start = cyc;
            $fwrite(pf, "START %0d %0d %0d 0 0 0 0 %0d\n", `BR.c_samples, cyc, $time, `CE.u_core.call_cnt);
        end
        if (`CE.core_done && !cd_d) begin
            nrun = nrun + 1;
            $fwrite(pf, "DONE %0d %0d %0d %0d %0d %0d %0d %0d\n", `BR.c_samples, cyc, $time, cyc - t_start,
                    $signed(`CE.u_core.snr_hat_q4), `CE.u_core.g_q15, `CE.u_core.noise_est, `CE.u_core.call_cnt);
            for (cek = 0; cek < 64; cek = cek + 1) begin
                $fwrite(yf, "%0d %0d %0d %0d %0d %0d\n", `BR.c_samples, cek,
                        $signed(`CE.y1mem[cek][31:16]), $signed(`CE.y1mem[cek][15:0]),
                        $signed(`CE.y2mem[cek][31:16]), $signed(`CE.y2mem[cek][15:0]));
                $fwrite(hf, "%0d %0d %0d %0d\n", `BR.c_samples, cek,
                        $signed(`CE.hmem[cek][31:16]), $signed(`CE.hmem[cek][15:0]));
            end
            $fflush(pf); $fflush(yf); $fflush(hf);
        end
        if (`CE.h_valid && !hv_d) begin
            $fwrite(pf, "HVAL %0d %0d %0d %0d 0 0 0 %0d\n", `BR.c_samples, cyc, $time, cyc - t_start, `CE.u_core.call_cnt);
        end
    end

    // ---------------------------------------------------------------- HP0 write monitor (PS boundary)
    // every S2MM beat accepted by the PS on S_AXI_HP0_FPD (saxigp2_*) is stored at record index
    // (address - REC_ADDR) / 8; bursts are INCR, 8-byte beats, in order (single ID); W beats may precede AW
`define HP0 dut.system_i.zynq_ultra_ps_e_0
    reg [39:0] aw_addr_q [$];
    integer    aw_len_q [$];
    reg [63:0] w_q [$];
    integer mon_beats = 0, mon_bursts = 0, mon_partial = 0, mon_outside = 0, mk;
    reg [39:0] mon_addr;
    longint unsigned mon_word_addr;
    reg [63:0] w_drop;
    integer    mon_len, mon_idx;
    // sampled at the falling edge: the values a rising edge will handshake are stable by then
    always @(negedge `HP0.saxihp0_fpd_aclk) begin
        if (`HP0.saxigp2_awvalid === 1'b1 && `HP0.saxigp2_awready === 1'b1) begin
            aw_addr_q.push_back(`HP0.saxigp2_awaddr[39:0]);
            aw_len_q.push_back(`HP0.saxigp2_awlen + 1);
            mon_bursts = mon_bursts + 1;
        end
        if (`HP0.saxigp2_wvalid === 1'b1 && `HP0.saxigp2_wready === 1'b1) begin
            w_q.push_back(`HP0.saxigp2_wdata);
            if (`HP0.saxigp2_wstrb !== 8'hFF) mon_partial = mon_partial + 1;
            mon_beats = mon_beats + 1;
        end
        while (aw_addr_q.size() > 0 && w_q.size() >= aw_len_q[0]) begin
            mon_addr = aw_addr_q.pop_front();
            mon_len  = aw_len_q.pop_front();
            for (mk = 0; mk < mon_len; mk = mk + 1) begin
                mon_word_addr = {24'd0, mon_addr} + 64'd8 * mk;
                mon_idx = (mon_word_addr - REC_ADDR) / 8;
                if (mon_word_addr >= REC_ADDR && mon_word_addr < REC_ADDR + cfg_rec_bytes && mon_word_addr % 8 == 0) begin
                    w_drop = w_q.pop_front();
                    if (rec_mon_v[mon_idx])
                        $fatal(1, "TB-SYS-RECORD-ERROR: DMA overwrote record index %0d", mon_idx);
                    rec_mon[mon_idx]   = w_drop;
                    rec_mon_v[mon_idx] = 1'b1;
                    if (mon_idx == rec_capacity - 1 && w_drop[63:60] !== 4'hf)
                        $fatal(1, "TB-SYS-RECORD-ERROR: TB_REC_BYTES=%0d exhausted before END; increase the buffer or shorten the selected stream", cfg_rec_bytes);
                end else begin
                    w_drop = w_q.pop_front(); mon_outside = mon_outside + 1;
                    $fatal(1, "TB-SYS-RECORD-ERROR: DMA write outside/aligned incorrectly for record buffer at 0x%010x", mon_word_addr);
                end
            end
        end
    end

    // ---------------------------------------------------------------- run
    integer i, nbytes, nrec, fo, n_x, n_mis, n_nomon;
    longint unsigned polls;
    reg [63:0] rec_val;
    reg [2047:0] mem_data;
    reg [15:0] irq_status;
    reg [31:0] v_status, v_samples, v_uflow, v_records, v_drops, v_pkts, v_fcsok, v_id, v_rev;
    reg [31:0] s2mm_sr, mm2s_sr, s2mm_len;
    longint unsigned t_run, t_end;

    initial begin
        configure_run;
        convert_stimulus;

        // ---- PS VIP: reset sequence of the VIP product guide (por_srstb_reset(1) -> (0) + fpga_soft_reset(1) ->
        //      (1) + (0)). The POR pulse is required: the VIP's DDR controller / interconnect / slave-port state
        //      machines (sw_clk domain) are only initialised by the negative edge of the POR reset; without it the
        //      S_AXI_HP0_FPD read FSM stays X and the DMA reads never return data (attempt 4).
        //      fpga_soft_reset(ctrl): pl_resetn<i> = !ctrl[i], so ctrl = 1 asserts the PL reset and 0 releases it ----
        `PS.set_stop_on_error(0);
        `PS.set_debug_level_info(0);
        `PS.por_srstb_reset(1'b1);
        `PS.fpga_soft_reset(4'h1);                             // pl_resetn0 = 0
        $display("TB-SYS: pl_resetn0 asserted at %0t (pin %b)", $time, dut.system_i.zynq_ultra_ps_e_0.pl_resetn0);
        #200;
        `PS.por_srstb_reset(1'b0);                             // PS POR / SRST asserted
        $display("TB-SYS: PS POR asserted at %0t", $time);
        wait (dut.system_i.clk_wiz_0.locked === 1'b1);
        $display("TB-SYS: MMCM locked at %0t", $time);
        repeat (100) @(posedge `CLK);
        `PS.por_srstb_reset(1'b1);                             // PS out of reset (port resets follow on their clocks)
        $display("TB-SYS: PS POR released at %0t", $time);
        repeat (20) @(posedge `CLK);
        `PS.fpga_soft_reset(4'h0);                             // pl_resetn0 = 1
        $display("TB-SYS: pl_resetn0 released at %0t (pin %b)", $time, dut.system_i.zynq_ultra_ps_e_0.pl_resetn0);
        $display("TB-SYS: HP0 slave S_RESETN %b, read FSM state %b, write FSM state %b, DDR controller state %0d",
                 `PS.S_AXI_HP0_FPD.S_RESETN, `PS.S_AXI_HP0_FPD.rd_fifo_state, `PS.S_AXI_HP0_FPD.state,
                 `PS.ddrc.state);
        // proc_sys_reset sequence: wait until the peripheral reset (bridge aresetn) and the interconnect reset
        // (sc_ctrl aresetn) have been deasserted for 200 consecutive clocks
        polls = 0;
        while (polls < 200) begin
            @(posedge `CLK);
            if (`BR.aresetn === 1'b1 && dut.system_i.sc_ctrl.aresetn === 1'b1) polls = polls + 1; else polls = 0;
        end
        $display("TB-SYS: resets released at %0t (cycle %0d)", $time, cyc);

        // ---- DDR model: IQ buffer ----
        `PS.pre_load_mem_from_file("board_iq.hex", IQ_ADDR, nsamp);
        `PS.read_mem(IQ_ADDR, 4, mem_data);
        if (mem_data[31:0] !== first_word) begin
            n_err = n_err + 1;
            $display("TB-SYS: DDR preload check failed: %08x vs %08x", mem_data[31:0], first_word);
        end else begin
            $display("TB-SYS: DDR preload ok (%0d words at 0x%010x, first %08x)", nsamp, IQ_ADDR, first_word);
        end

        // ---- register check ----
        ps_read(RX_BASE + 32'h7C, v_rev);
        ps_read(BR_BASE + 32'h3C, v_id);
        $display("TB-SYS: openofdm_rx git rev register %08x, bridge ID %08x", v_rev, v_id);
        if (v_id !== 32'h0FD1_2409) begin n_err = n_err + 1; $display("TB-SYS: bridge ID mismatch"); end

        // ---- openofdm_rx configuration = the constants of dot11_tb ----
        ps_write(RX_BASE + 32'h04, 32'h0000_0001);
        ps_write(RX_BASE + 32'h08, 32'h0040_0000);
        ps_write(RX_BASE + 32'h0C, 32'd100);
        ps_write(RX_BASE + 32'h10, 32'h06A4_E001);
        ps_write(RX_BASE + 32'h14, 32'h0000_0304);
        ps_write(RX_BASE + 32'h48, 32'd22);
        ps_write(RX_BASE + 32'h00, 32'h0000_0001);
        ps_write(RX_BASE + 32'h00, 32'h0000_0000);

        // ---- bridge: soft reset, records all but EQ, configurable drain ----
        ps_write(BR_BASE + 32'h00, 32'h0000_0002);
        ps_write(BR_BASE + 32'h18, 32'h0000_00BE);
        ps_write(BR_BASE + 32'h1C, cfg_drain_cycles[31:0]);

        // ---- AXI DMA: S2MM armed first, then MM2S ----
        ps_write(DMA_BASE + 32'h30, 32'h0000_1001);           // S2MM_DMACR: RS, IOC_IrqEn
        ps_write(DMA_BASE + 32'h48, REC_ADDR[31:0]);          // S2MM_DA
        ps_write(DMA_BASE + 32'h4C, {24'd0, REC_ADDR[39:32]}); // S2MM_DA_MSB
        ps_write(DMA_BASE + 32'h58, cfg_rec_bytes[31:0]);     // S2MM_LENGTH (starts the S2MM channel)
        ps_write(DMA_BASE + 32'h00, 32'h0000_1001);           // MM2S_DMACR: RS, IOC_IrqEn
        ps_write(DMA_BASE + 32'h18, IQ_ADDR[31:0]);           // MM2S_SA
        ps_write(DMA_BASE + 32'h1C, {24'd0, IQ_ADDR[39:32]}); // MM2S_SA_MSB
        ps_write(DMA_BASE + 32'h28, nsamp * 4);               // MM2S_LENGTH (starts the MM2S channel)
        ps_read(DMA_BASE + 32'h04, mm2s_sr);
        ps_read(DMA_BASE + 32'h34, s2mm_sr);
        $display("TB-SYS: DMA started, MM2S_DMASR %08x S2MM_DMASR %08x", mm2s_sr, s2mm_sr);
        repeat (200) @(posedge `CLK);                          // input FIFO fills

        // ---- run ----
        t_run = cyc;
        ps_write(BR_BASE + 32'h00, 32'h0000_0001);
        $display("TB-SYS: run at %0t (cycle %0d), %0d samples", $time, cyc, nsamp);

        // ---- wait for the END record (bridge STATUS[4]) ----
        polls = 0;
        v_status = 32'd0;
        while (v_status[4] !== 1'b1 && $time < cfg_timeout_ns) begin
            #20000;                                            // 20 us between polls
            ps_read(BR_BASE + 32'h04, v_status);
            polls = polls + 1;
        end
        t_end = cyc;
        if (v_status[4] !== 1'b1) begin
            $display("TB-SYS: no END after %0d polls, STATUS %08x", polls, v_status);
            n_err = n_err + 1;
        end
        // S2MM completes with the TLAST of the END record
        polls = 0;
        ps_read(DMA_BASE + 32'h34, s2mm_sr);
        while (s2mm_sr[1] !== 1'b1 && $time < cfg_timeout_ns) begin
            #2000;
            ps_read(DMA_BASE + 32'h34, s2mm_sr);
            polls = polls + 1;
        end
        ps_read(DMA_BASE + 32'h04, mm2s_sr);
        ps_read(DMA_BASE + 32'h58, s2mm_len);
        if ((mm2s_sr & 32'h0000_4770) !== 0 || (s2mm_sr & 32'h0000_4770) !== 0 ||
            (mm2s_sr & 32'h0000_1002) !== 32'h0000_1002 || (s2mm_sr & 32'h0000_1002) !== 32'h0000_1002)
            $fatal(1, "TB-SYS-DMA-ERROR: incomplete/error DMA status MM2S=%08x S2MM=%08x", mm2s_sr, s2mm_sr);
        if ((^s2mm_len === 1'bx) || s2mm_len == 0 || s2mm_len % 8 != 0 || s2mm_len > cfg_rec_bytes)
            $fatal(1, "TB-SYS-RECORD-ERROR: invalid DMA result length %0d for TB_REC_BYTES=%0d", s2mm_len, cfg_rec_bytes);
        `PS.read_interrupt(irq_status);                        // VIP view: {PLPSIRQ1, PLPSIRQ0}, only [1:0] driven
        $display("TB-SYS: END at cycle %0d (%0d cycles after run), MM2S_DMASR %08x S2MM_DMASR %08x S2MM_LENGTH %0d irq %04x",
                 t_end, t_end - t_run, mm2s_sr, s2mm_sr, s2mm_len, irq_status);
        $display("TB-SYS: pl_ps_irq0[1:0] = %02b (bit 1 s2mm_introut, bit 0 mm2s_introut), VIP irq[1:0] = %02b",
                 dut.system_i.zynq_ultra_ps_e_0.pl_ps_irq0, irq_status[1:0]);

        ps_read(BR_BASE + 32'h04, v_status);
        ps_read(BR_BASE + 32'h24, v_samples);
        ps_read(BR_BASE + 32'h28, v_uflow);
        ps_read(BR_BASE + 32'h2C, v_records);
        ps_read(BR_BASE + 32'h30, v_drops);
        ps_read(BR_BASE + 32'h34, v_pkts);
        ps_read(BR_BASE + 32'h38, v_fcsok);
        $display("TB-SYS: STATUS    %08x", v_status);
        $display("TB-SYS: SAMPLES   %0d (file %0d)", v_samples, nsamp);
        $display("TB-SYS: UNDERFLOW %0d", v_uflow);
        $display("TB-SYS: RECORDS   %0d (S2MM bytes %0d = %0d records)", v_records, s2mm_len, s2mm_len / 8);
        $display("TB-SYS: DROPS     %0d", v_drops);
        $display("TB-SYS: PKTS      %0d", v_pkts);
        $display("TB-SYS: FCS_OK    %0d", v_fcsok);
        $display("TB-SYS: LEDs      %08b", led);
        if (v_samples !== nsamp)      begin n_err = n_err + 1; $display("TB-SYS: SAMPLES != file"); end
        if (v_records * 8 !== s2mm_len) begin n_err = n_err + 1; $display("TB-SYS: RECORDS != S2MM bytes / 8"); end
        if (v_uflow !== 0 || v_drops !== 0) begin n_err = n_err + 1; $display("TB-SYS: underflow / drops"); end

        // ---- records: backdoor read of the DDR model, checked against the HP0 write monitor ----
        nrec = s2mm_len / 8;
        n_x = 0; n_mis = 0; n_nomon = 0;
        fo = $fopen("sys_records.txt", "w");
        if (fo == 0) $fatal(1, "TB-SYS-RECORD-ERROR: cannot create sys_records.txt");
        for (i = 0; i < nrec; i = i + 1) begin
            `PS.read_mem(REC_ADDR + 8 * i, 8, mem_data);
            rec_val = mem_data[63:0];
            if (^rec_val === 1'bx) begin
                n_x = n_x + 1;
                if (rec_mon_v[i]) rec_val = rec_mon[i]; else n_nomon = n_nomon + 1;
            end else if (!rec_mon_v[i]) begin
                n_nomon = n_nomon + 1;
            end else if (rec_mon[i] !== rec_val) begin
                n_mis = n_mis + 1;
                if (n_mis <= 5) $display("TB-SYS: record %0d: DDR model %016h, HP0 monitor %016h", i, rec_val, rec_mon[i]);
            end
            if (i == nrec - 1 && rec_val !== {4'hf, 4'h0, v_samples[23:0], v_samples})
                $fatal(1, "TB-SYS-RECORD-ERROR: final record is not END for the selected sample count");
            $fwrite(fo, "%016h\n", rec_val);
        end
        $fclose(fo);
        $display("TB-SYS: %0d records written to sys_records.txt, %0d CE runs probed", nrec, nrun);
        $display("TB-SYS: HP0 monitor: %0d beats in %0d bursts (%0d partial-strobe beats, %0d beats outside the record buffer)",
                 mon_beats, mon_bursts, mon_partial, mon_outside);
        $display("TB-SYS: records: %0d read as X from the DDR model (taken from the monitor), %0d monitor/model mismatches, %0d without monitor data",
                 n_x, n_mis, n_nomon);
        if (n_mis != 0 || n_nomon != 0) n_err = n_err + 1;
        if (mon_partial != 0 || mon_outside != 0) n_err = n_err + 1;
        if (mon_beats != nrec) begin n_err = n_err + 1; $display("TB-SYS: monitor beats != records"); end
        // clear the DMA interrupts (as a driver would) and check that the interrupt lines to the PS drop
        ps_write(DMA_BASE + 32'h34, 32'h0000_1000);
        ps_write(DMA_BASE + 32'h04, 32'h0000_1000);
        repeat (10) @(posedge `CLK);
        $display("TB-SYS: pl_ps_irq0[1:0] after clearing IOC = %02b", dut.system_i.zynq_ultra_ps_e_0.pl_ps_irq0);
        if (dut.system_i.zynq_ultra_ps_e_0.pl_ps_irq0 !== 2'b00) n_err = n_err + 1;
        $fclose(pf); $fclose(yf); $fclose(hf);
        if (n_err == 0) $display("TB-SYS-DONE at %0t", $time);
        else            $display("TB-SYS-DONE-WITH-ERRORS %0d at %0t", n_err, $time);
`ifdef TB_SYS_STOP
        $stop;                                                 // GUI runs: keep the simulation open (waveform)
`else
        $finish;
`endif
    end

    initial begin
        wait (config_ready);
        #(cfg_timeout_ns);
        $display("TB-SYS-TIMEOUT: deadline %0d ns, selected samples %0d, drain cycles %0d, record bytes %0d",
                 cfg_timeout_ns, nsamp, cfg_drain_cycles, cfg_rec_bytes);
`ifdef TB_SYS_STOP
        $stop;
`else
        $finish;
`endif
    end
endmodule
