`timescale 1ns/1ps
`include "ce_core_rtl_defs.vh"

// Last feature-map column -> bn_out -> parallel 2-output/5-tap head -> H.
// Every 64-input sum is a six-stage balanced tree, with 44-bit exact partial
// sums throughout. No feature-map replica is stored here. The 68 read bins
// 62,63,0..63,0,1 prime and drain the circular five-tap convolution window.
module cf_backend #(
    parameter integer SRC_BANKS = 64
) (
    input logic clk, rst, go,
    input cf_pkg::cf_context_t ctx,
    output logic done,
    output logic [2047:0] h,
    output logic rd_req,
    input logic rd_ready,
    output logic [5:0] rd_bin,
    input logic rd_valid,
    input logic [1535:0] rd_data
);
    localparam logic [63:0] TONE_MASK = `CE_TONE_MASK;
    cf_pkg::cf_context_t job_ctx;
    logic busy, finish_pending;
    logic [6:0] request_count, response_count, output_count;
    logic [15:0] fp_rom [0:`CE_ROM_FP-1];
    logic [35:0] affine_rom [0:`CE_ROM_AFF-1];
    initial begin
        if (SRC_BANKS < 1 || SRC_BANKS > 64 || (64 % SRC_BANKS) != 0 ||
            (SRC_BANKS & (SRC_BANKS-1)) != 0)
            $fatal(1, "cf_backend: SRC_BANKS must be a power-of-two divisor of 64");
        $readmemh({`CE_PARAM_DIR, "bnn_fp_layers.mem"}, fp_rom);
        $readmemh({`CE_PARAM_DIR, "bnn_affine.mem"}, affine_rom);
    end
    assign rd_req = busy && (request_count < 68);
    assign rd_bin = request_count[5:0] - 6'd2;
    wire [5:0] response_bin = response_count[5:0] - 6'd2;
    wire receive = busy && rd_valid;

    // One stage for bn_out and g*base. The source base words are the signed
    // x0+x2 / x1+x3 sums: gb = rnd(g*base_word,16), exactly the old contract.
    wire signed [23:0] f [0:63];
    for (genvar c = 0; c < 64; c++) begin : g_bnout
        ce_bnn_bnout u_bnout (
            .clk(clk), .a(rd_data[24*c +: 24]),
            .scale(affine_rom[14*64+c][35:16]),
            .bias(affine_rom[14*64+c][15:0]), .f(f[c])
        );
    end
    logic bn_valid, bn_wanted;
    logic [5:0] bn_bin;
    logic signed [36:0] gb_product_r, gb_product_i;
    wire signed [36:0] gb_round_r = (gb_product_r + 37'sd32768) >>> 16;
    wire signed [36:0] gb_round_i = (gb_product_i + 37'sd32768) >>> 16;
    wire signed [17:0] gb_r = gb_round_r[17:0];
    wire signed [17:0] gb_i = gb_round_i[17:0];
    wire signed [18:0] current_base_r = job_ctx.base_r[response_bin];
    wire signed [18:0] current_base_i = job_ctx.base_i[response_bin];

    // Register the existing BN result and already-rounded base branch before
    // the head multipliers. No arithmetic width, saturation or rounding changes.
    logic signed [23:0] head_f [0:63];
    logic signed [17:0] head_gb_r, head_gb_i;
    logic head_valid, head_wanted;
    logic [5:0] head_bin;
    for (genvar c = 0; c < 64; c++) begin : g_head_boundary
        always_ff @(posedge clk) head_f[c] <= f[c];
    end
    always_ff @(posedge clk) begin
        head_gb_r <= gb_r;
        head_gb_i <= gb_i;
    end

    logic [6:0] tree_valid, tree_wanted;
    logic [5:0] tree_bin [0:6];
    logic sum_valid, sum_wanted;
    logic [5:0] sum_bin;
    wire [219:0] head_sum [0:1];
    for (genvar o = 0; o < 2; o++) begin : g_output
        for (genvar t = 0; t < 5; t++) begin : g_tap
            // Heap leaves [63..126], root [0]. Every edge is registered.
            logic signed [43:0] tree [0:126];
            logic signed [43:0] base_pipe [0:6];
            logic signed [43:0] combined;
            wire signed [15:0] w_base_r = fp_rom[`CE_FP_HEAD_W+(o*66+64)*5+t];
            wire signed [15:0] w_base_i = fp_rom[`CE_FP_HEAD_W+(o*66+65)*5+t];
            wire signed [33:0] base_product_r = head_gb_r * w_base_r;
            wire signed [33:0] base_product_i = head_gb_i * w_base_i;
            for (genvar c = 0; c < 64; c++) begin : g_product
                wire signed [15:0] weight = fp_rom[`CE_FP_HEAD_W+(o*66+c)*5+t];
                always_ff @(posedge clk) tree[63+c] <= head_f[c] * weight;
            end
            for (genvar i = 0; i < 63; i++) begin : g_reduce
                always_ff @(posedge clk) tree[i] <= tree[2*i+1] + tree[2*i+2];
            end
            integer k;
            always_ff @(posedge clk) begin
                base_pipe[0] <= $signed(base_product_r) + $signed(base_product_i);
                for (k = 1; k < 7; k++) base_pipe[k] <= base_pipe[k-1];
                combined <= tree[0] + base_pipe[6];
            end
            assign head_sum[o][44*t +: 44] = combined;
        end
    end

    wire [1:0] delta_valid, h_valid;
    wire [5:0] delta_bin [0:1], h_bin [0:1];
    wire signed [19:0] delta [0:1];
    wire signed [15:0] h_value [0:1];
    for (genvar o = 0; o < 2; o++) begin : g_reconstruct
        wire signed [18:0] output_base = (o == 0) ?
            job_ctx.base_r[delta_bin[o]] : job_ctx.base_i[delta_bin[o]];
        // Dedicated output lanes permit one column per cycle at BANKS=64.
        ce_bnn_headwin u_window (
            .clk(clk), .rst(rst || (go && !busy)),
            .v_i(sum_valid), .n_i(sum_bin), .o_i(1'(o)), .q_i(sum_wanted),
            .u(head_sum[o]), .hb0(fp_rom[`CE_FP_HEAD_B]),
            .hb1(fp_rom[`CE_FP_HEAD_B+1]),
            .v_o(delta_valid[o]), .o_o(), .n_o(delta_bin[o]), .d(delta[o])
        );
        ce_bnn_out u_out (
            .clk(clk), .rst(rst || (go && !busy)),
            .v_i(delta_valid[o]), .o_i(1'(o)), .n_i(delta_bin[o]),
            .d(delta[o]), .bs(output_base), .ng({1'b0, job_ctx.g}),
            .rms_q(job_ctx.rms), .v_o(h_valid[o]), .o_o(),
            .n_o(h_bin[o]), .h(h_value[o]),
            .out_v(), .out_o(), .out_n(), .out_q(), .hp()
        );
    end

    integer k;
    always_ff @(posedge clk) begin
        if (rst) begin
            busy <= 0; finish_pending <= 0; done <= 0; h <= '0;
            request_count <= 0; response_count <= 0; output_count <= 0;
            job_ctx <= '0; bn_valid <= 0; bn_wanted <= 0; bn_bin <= 0;
            head_valid <= 0; head_wanted <= 0; head_bin <= 0;
            tree_valid <= '0; tree_wanted <= '0; sum_valid <= 0;
            sum_wanted <= 0; sum_bin <= 0;
            gb_product_r <= 0; gb_product_i <= 0;
            for (k = 0; k < 7; k++) tree_bin[k] <= 0;
        end else begin
            done <= 0;
            bn_valid <= receive;
            bn_bin <= response_bin;
            bn_wanted <= response_count >= 4;
            gb_product_r <= $signed({1'b0, job_ctx.g}) * current_base_r;
            gb_product_i <= $signed({1'b0, job_ctx.g}) * current_base_i;
            head_valid <= bn_valid;
            head_wanted <= bn_wanted;
            head_bin <= bn_bin;
            tree_valid <= {tree_valid[5:0], head_valid};
            tree_wanted <= {tree_wanted[5:0], head_wanted};
            tree_bin[0] <= head_bin;
            for (k = 1; k < 7; k++) tree_bin[k] <= tree_bin[k-1];
            sum_valid <= tree_valid[6]; sum_wanted <= tree_wanted[6];
            sum_bin <= tree_bin[6];
            if (go && !busy) begin
                job_ctx <= ctx; busy <= 1; finish_pending <= 0;
                request_count <= 0; response_count <= 0; output_count <= 0;
                h <= '0; bn_valid <= 0; tree_valid <= '0; sum_valid <= 0;
                head_valid <= 0; head_wanted <= 0; head_bin <= 0;
            end else if (busy) begin
                if (rd_req && rd_ready) request_count <= request_count + 1'b1;
                if (receive) response_count <= response_count + 1'b1;
                if (&h_valid) begin
                    h[32*h_bin[0]+16 +: 16] <= TONE_MASK[h_bin[0]] ? h_value[0] : 16'd0;
                    h[32*h_bin[1] +: 16] <= TONE_MASK[h_bin[1]] ? h_value[1] : 16'd0;
                    output_count <= output_count + 1'b1;
                    if (output_count == 63) finish_pending <= 1;
                end
                if (finish_pending) begin busy <= 0; done <= 1; finish_pending <= 0; end
            end
        end
    end
`ifndef SYNTHESIS
    always_ff @(posedge clk) if (!rst && busy) begin
        if (rd_valid && (response_count >= 68 || response_count >= request_count))
            $fatal(1, "cf_backend: response without an outstanding request");
        if (h_valid[0] != h_valid[1] || ((&h_valid) && h_bin[0] != h_bin[1]))
            $fatal(1, "cf_backend: output lane token mismatch");
        if ((&h_valid) && output_count >= 64)
            $fatal(1, "cf_backend: excess output column");
    end
`endif
endmodule
