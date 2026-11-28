`timescale 1ns/1ps
`include "ce_core_rtl_defs.vh"

// Frame-local normalisation and stem. The four 64-bin X arrays are the small
// input window store; only two 64-channel result columns may be buffered. The
// destination feature map lives exclusively in cf_map's Block Memory IP.
// Two column credits cover the stem's in-flight result and a stalled writer.
// At BANKS=64 the stem issues four channels continuously (one column/4 clocks).
// y1/y2 must remain stable from go until done. Packed word n is [32*n+:32].
module cf_frontend #(
    parameter integer DST_BANKS = 64
) (
    input logic clk, rst, go,
    input logic [2047:0] y1, y2,
    input logic [31:0] tag,
    output logic done,
    output logic wr_valid,
    input logic wr_ready,
    output logic [5:0] wr_bin,
    output logic [1535:0] wr_data,
    input logic wr_done,
    output cf_pkg::cf_context_t ctx
);
    localparam logic [63:0] TONE_MASK = `CE_TONE_MASK;
    localparam logic [63:0] LTS_NEG = `CE_LTS_NEG;
    typedef enum logic [3:0] {IDLE, ACCUM, SNR_GO, XSUM_WAIT,
        RMS_WAIT, X_ISSUE, X_DRAIN, STEM_ISSUE, STEM_DRAIN, FINISH} state_t;
    state_t state;
    // Input normalisation scans 0..63 while the stem starts at bin 2.
    // The output order 2..63,0,1 lets the first five-tap window become ready
    // before the entire input has been normalised. A per-bin ready bitmap
    // prevents reading an unwritten tap, including after reset/new frames.
    logic [5:0] bin, input_bin;
    logic normalizing;
    logic [63:0] x_ready;
    wire [4:0] tap_ready;
    for (genvar t_ready=0;t_ready<5;t_ready=t_ready+1) begin : g_tap_ready
        wire [5:0] index = bin + 6'(t_ready) - 6'd2;
        assign tap_ready[t_ready] = x_ready[index];
    end
    logic [1:0] channel;
    logic [2:0] wait_count;
    logic scalars_ready;
    logic [1535:0] column_fifo [0:1];
    logic [5:0] bin_fifo [0:1];
    logic fifo_read, fifo_write;
    logic [1:0] fifo_count, reserved;
    logic [6:0] accepted_count, ack_count;
    wire pop = wr_valid && wr_ready;
    // Reserve capacity at the first input-channel issue, not when its result
    // arrives after the registered issue and stem stages. This makes stalls safe.
    wire stem_issue = state == STEM_ISSUE && (&tap_ready) &&
        (channel != 0 || reserved < 2 || pop);
    wire reserve_column = stem_issue && channel == 0;
    logic [15:0] fp_rom [0:`CE_ROM_FP-1];
    logic signed [17:0] x_store [0:3][0:63];
    initial begin
        if (DST_BANKS < 1 || DST_BANKS > 64 || (64 % DST_BANKS) != 0 ||
            (DST_BANKS & (DST_BANKS-1)) != 0)
            $fatal(1, "cf_frontend: DST_BANKS must be a power-of-two divisor of 64");
        $readmemh({`CE_PARAM_DIR, "bnn_fp_layers.mem"}, fp_rom);
    end

    function automatic logic signed [16:0] hsign(
        input logic [15:0] value, input logic lit, neg);
        logic signed [16:0] extended;
        begin
            extended = {value[15], value};
            hsign = !lit ? 17'sd0 : (neg ? -extended : extended);
        end
    endfunction
    wire [31:0] y1_word = y1[32*input_bin +: 32];
    wire [31:0] y2_word = y2[32*input_bin +: 32];
    // Break the packed-bin mux before SNR/xnorm arithmetic. All control
    // fields are delayed with the selected raw words, including SNR go.
    wire start_job = state == IDLE && go;
    logic [31:0] raw_y1, raw_y2;
    logic [5:0] raw_bin;
    logic raw_lit, raw_neg, raw_acc, raw_snr_go, raw_x_valid;
    always_ff @(posedge clk) begin
        raw_y1 <= y1_word; raw_y2 <= y2_word;
        raw_bin <= input_bin; raw_lit <= TONE_MASK[input_bin]; raw_neg <= LTS_NEG[input_bin];
        if (rst || start_job) begin
            raw_acc <= 0; raw_snr_go <= 0; raw_x_valid <= 0;
        end else begin
            raw_acc <= state == ACCUM;
            raw_snr_go <= state == SNR_GO;
            raw_x_valid <= normalizing;
        end
    end
    wire snr_done;
    wire [31:0] noise;
    wire [15:0] snr, gate;
    wire [39:0] xsum;
    ce_snr_pc u_snr (
        .clk(clk), .rst(rst), .clr(start_job),
        .acc_en(raw_acc),
        .h1r(hsign(raw_y1[31:16], raw_lit, raw_neg)),
        .h1i(hsign(raw_y1[15:0], raw_lit, raw_neg)),
        .h2r(hsign(raw_y2[31:16], raw_lit, raw_neg)),
        .h2i(hsign(raw_y2[15:0], raw_lit, raw_neg)),
        .go(raw_snr_go), .busy(), .done(snr_done),
        .noise_est(noise), .snr_q4(snr), .g_q15(gate),
        .snr_fx(), .ne_fx(), .ne_frac(), .g_fx(), .xsum(xsum)
    );
    wire rms_last, rms_stb;
    wire [31:0] rms;
    wire [44:0] reciprocal;
    // The raw-word boundary delays the actual SNR go by one cycle.
    // Waiting through count=4 preserves the original four-edge guard after
    // that delayed go before RMS samples the completed xsum.
    ce_bnn_rms u_rms (
        .clk(clk), .rst(rst),
        .go(state == XSUM_WAIT && wait_count == 4), .xsum(xsum),
        .last(rms_last), .rms_q(rms), .rms_stb(rms_stb), .rcp(reciprocal)
    );
    wire xn_valid;
    wire [5:0] xn_bin;
    wire [71:0] xn_data;
    ce_bnn_xnorm u_xnorm (
        .clk(clk), .rst(rst || start_job), .v_i(raw_x_valid), .n_i(raw_bin),
        .y1(raw_y1), .y2(raw_y2), .lit(raw_lit),
        .neg(raw_neg), .rcp(reciprocal),
        .v_o(xn_valid), .n_o(xn_bin), .x(xn_data)
    );
    wire signed [17:0] xn0 = xn_data[0 +: 18];
    wire signed [17:0] xn1 = xn_data[18 +: 18];
    wire signed [17:0] xn2 = xn_data[36 +: 18];
    wire signed [17:0] xn3 = xn_data[54 +: 18];
    wire signed [18:0] base_r = {xn0[17], xn0} + {xn2[17], xn2};
    wire signed [18:0] base_i = {xn1[17], xn1} + {xn3[17], xn3};

    wire [89:0] stem_x;
    for (genvar t = 0; t < 5; t++) begin : g_x_taps
        wire [5:0] tap_bin = bin + 6'(t) - 6'd2;
        assign stem_x[18*t +: 18] = x_store[channel][tap_bin];
    end
    // Reserve the column at the original issue edge; this additional data
    // boundary holds no independent credit. Return credit only on cf_map's
    // existing complete-column acceptance handshake (pop).
    logic [89:0] stem_x_q;
    logic stem_issue_q, stem_first_q, stem_last_q;
    logic [5:0] stem_bin_q;
    always_ff @(posedge clk) begin
        stem_x_q <= stem_x;
        stem_first_q <= channel == 0; stem_last_q <= channel == 3;
        stem_bin_q <= bin;
        if (rst || start_job) stem_issue_q <= 0;
        else stem_issue_q <= stem_issue;
    end
    wire [63:0] stem_valid;
    wire [1535:0] stem_data;
    wire [5:0] stem_bin [0:63];
    for (genvar c = 0; c < 64; c++) begin : g_stem
        wire [79:0] weights;
        for (genvar t = 0; t < 5; t++) begin : g_w
            assign weights[t*16 +: 16] = fp_rom[(c*4+channel)*5+t];
        end
        logic [79:0] weights_q;
        always_ff @(posedge clk) weights_q <= weights;
        ce_bnn_stem u_stem (
            .clk(clk), .v_i(stem_issue_q),
            .first(stem_first_q), .last(stem_last_q), .n_i(stem_bin_q),
            .x(stem_x_q), .w(weights_q), .b(fp_rom[`CE_FP_STEM_B+c]),
            .v_o(stem_valid[c]), .n_o(stem_bin[c]),
            .r(stem_data[c*24 +: 24])
        );
    end
    wire push = stem_valid[0] && (state == STEM_ISSUE || state == STEM_DRAIN);
    assign wr_valid = fifo_count != 0;
    assign wr_bin = bin_fifo[fifo_read];
    assign wr_data = column_fifo[fifo_read];

    integer c;
    always_ff @(posedge clk) begin
        if (rst) begin
            state <= IDLE;
            bin <= 0; input_bin <= 0; normalizing <= 0; x_ready <= 0;
            channel <= 0; wait_count <= 0;
            done <= 0; scalars_ready <= 0;
            ctx <= '0;
            fifo_read <= 0; fifo_write <= 0; fifo_count <= 0; reserved <= 0;
            accepted_count <= 0; ack_count <= 0;
        end else begin
            done <= 0;
            if (normalizing) begin
                if (input_bin == 63) normalizing <= 0;
                else input_bin <= input_bin + 1'b1;
            end
            case ({reserve_column, pop})
                2'b10: reserved <= reserved + 1'b1;
                2'b01: reserved <= reserved - 1'b1;
                default: ;
            endcase
            case ({push, pop})
                2'b10: fifo_count <= fifo_count + 1'b1;
                2'b01: fifo_count <= fifo_count - 1'b1;
                default: ;
            endcase
            if (push) begin
                column_fifo[fifo_write] <= stem_data;
                bin_fifo[fifo_write] <= stem_bin[0];
                fifo_write <= ~fifo_write;
            end
            if (pop) begin
                fifo_read <= ~fifo_read;
                accepted_count <= accepted_count + 1'b1;
            end
            if (wr_done && state != IDLE) ack_count <= ack_count + 1'b1;
            if (state != IDLE && snr_done) begin
                ctx.g <= gate; ctx.snr <= snr; ctx.noise <= noise;
                scalars_ready <= 1;
            end
            if (state != IDLE && rms_stb) ctx.rms <= rms;
            if (xn_valid) begin
                x_ready[xn_bin] <= 1;
                for (c = 0; c < 4; c++)
                    x_store[c][xn_bin] <= xn_data[18*c +: 18];
                ctx.base_r[xn_bin] <= base_r;
                ctx.base_i[xn_bin] <= base_i;
            end
            case (state)
                IDLE: if (go) begin
                    ctx <= '0; ctx.tag <= tag; scalars_ready <= 0;
                    fifo_read <= 0; fifo_write <= 0; fifo_count <= 0; reserved <= 0;
                    accepted_count <= 0; ack_count <= 0;
                    bin <= 0; input_bin <= 0; normalizing <= 0; x_ready <= 0;
                    channel <= 0; state <= ACCUM;
                end
                ACCUM: if (input_bin == 63) state <= SNR_GO;
                       else input_bin <= input_bin + 1'b1;
                SNR_GO: begin wait_count <= 0; state <= XSUM_WAIT; end
                XSUM_WAIT: if (wait_count == 4) state <= RMS_WAIT;
                           else wait_count <= wait_count + 1'b1;
                RMS_WAIT: if (rms_last) begin
                    input_bin <= 0; normalizing <= 1; state <= X_DRAIN;
                end
                X_DRAIN: if (xn_valid && xn_bin == 4) begin
                    bin <= 2; channel <= 0; state <= STEM_ISSUE;
                end
                STEM_ISSUE: if (stem_issue) begin
                    if (channel == 3) begin
                        channel <= 0;
                        if (bin == 1) state <= STEM_DRAIN;
                        else bin <= bin + 1'b1;
                    end else channel <= channel + 1'b1;
                end
                STEM_DRAIN: if (ack_count == 64 && !normalizing && (&x_ready)) state <= FINISH;
                FINISH: if (scalars_ready) begin done <= 1; state <= IDLE; end
                default: state <= IDLE;
            endcase
        end
    end
`ifndef SYNTHESIS
    always_ff @(posedge clk) if (!rst && state != IDLE) begin
        if (stem_issue && !(&tap_ready))
            $fatal(1, "cf_frontend: stem read before normalized taps were written");
        if (push && fifo_count == 2 && !pop)
            $fatal(1, "cf_frontend: column FIFO overflow");
        if (wr_done && ack_count >= accepted_count && !pop)
            $fatal(1, "cf_frontend: write ack without an accepted column");
        if (reserved > 2 || fifo_count > reserved)
            $fatal(1, "cf_frontend: invalid column credit accounting");
        if (push && (&stem_valid) !== 1'b1)
            $fatal(1, "cf_frontend: stem lane token mismatch");
    end
    // done is observed while state has already returned to IDLE.
    always_ff @(posedge clk) if (!rst && done) begin
        if (normalizing || !(&x_ready) || ack_count != 64)
            $fatal(1, "cf_frontend: done before all normalized bins/writes completed");
    end
`endif
endmodule
