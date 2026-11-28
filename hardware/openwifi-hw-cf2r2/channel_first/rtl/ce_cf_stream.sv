`timescale 1ns/1ps
// Synthesizable single-clock streaming adapter for ce_cf_accelerator.
//
// Input: exactly 64 accepted beats, natural FFT-bin order 0..63. Each beat is
// {signed I16,signed Q16} for L-LTF1 and L-LTF2. in_last is asserted ONLY on
// beat63 and in_tag is constant throughout the frame. A malformed frame never
// reaches the accelerator. Early last ends/discards it; missing last or a tag
// change discards through the next last to recover framing. The sticky error
// output clears on rst. A producer holds valid/data/tag/last while !in_ready.
//
// Output: exactly 64 beats in the same bin order, with last on beat63. Tag and
// SNR/gate/noise metadata accompany every beat. All output fields remain stable
// under backpressure. Input and output have independent one-frame buffers;
// the accelerator may retain further frames in its layer-boundary memories.
module ce_cf_stream #(
    parameter integer BANKS [0:14] = '{64,4,64,4,64,4,64,4,64,4,64,4,64,4,64},
    parameter integer SPATIAL_LANES = 2,
    parameter integer ENGINE_PE [0:1] = '{64,64}
) (
    input logic clk, rst,
    input logic in_valid,
    output wire in_ready,
    input logic [31:0] in_y1, in_y2,
    input logic in_last,
    input logic [31:0] in_tag,
    output logic input_protocol_error,
    output wire out_valid,
    input logic out_ready,
    output wire [31:0] out_h,
    output wire out_last,
    output wire [31:0] out_tag, out_noise,
    output wire [15:0] out_snr, out_g
);
    logic [2047:0] input_y1, input_y2;
    logic [31:0] input_tag;
    logic [5:0] input_bin;
    logic input_full, discard_frame;
    wire core_in_ready;

    logic [2047:0] output_h;
    logic [31:0] output_tag, output_noise;
    logic [15:0] output_snr, output_g;
    logic [5:0] output_bin;
    logic output_full;
    wire core_out_valid;
    wire [2047:0] core_h;
    wire [31:0] core_tag, core_noise;
    wire [15:0] core_snr, core_g;
    wire output_pop = out_valid && out_ready;
    wire core_out_ready = !rst && (!output_full || (output_pop && output_bin == 63));

    assign in_ready = !rst && !input_full;
    assign out_valid = !rst && output_full;
    assign out_h = output_h[32*output_bin +: 32];
    assign out_last = output_bin == 63;
    assign out_tag = output_tag;
    assign out_noise = output_noise;
    assign out_snr = output_snr;
    assign out_g = output_g;

    ce_cf_accelerator #(.BANKS(BANKS), .SPATIAL_LANES(SPATIAL_LANES), .ENGINE_PE(ENGINE_PE)) u_accelerator (
        .clk(clk), .rst(rst),
        .in_valid(input_full), .in_ready(core_in_ready),
        .in_y1(input_y1), .in_y2(input_y2), .in_tag(input_tag),
        .out_valid(core_out_valid), .out_ready(core_out_ready),
        .out_h(core_h), .out_noise(core_noise), .out_tag(core_tag),
        .out_snr(core_snr), .out_g(core_g)
    );

    always_ff @(posedge clk) begin
        if (rst) begin
            input_y1 <= '0; input_y2 <= '0; input_tag <= 0;
            input_bin <= 0; input_full <= 0; discard_frame <= 0;
            input_protocol_error <= 0;
            output_h <= '0; output_tag <= 0; output_noise <= 0;
            output_snr <= 0; output_g <= 0; output_bin <= 0; output_full <= 0;
        end else begin
            if (input_full && core_in_ready) input_full <= 0;
            if (in_valid && in_ready) begin
                if (discard_frame) begin
                    if (in_last) begin discard_frame <= 0; input_bin <= 0; end
                end else if ((input_bin != 0 && in_tag != input_tag) ||
                             (in_last != (input_bin == 63))) begin
                    input_protocol_error <= 1;
                    discard_frame <= !in_last;
                    input_bin <= 0;
                end else begin
                    input_y1[32*input_bin +: 32] <= in_y1;
                    input_y2[32*input_bin +: 32] <= in_y2;
                    if (input_bin == 0) input_tag <= in_tag;
                    if (input_bin == 63) begin
                        input_full <= 1; input_bin <= 0;
                    end else input_bin <= input_bin + 1'b1;
                end
            end

            if (output_pop) begin
                if (output_bin == 63) begin output_full <= 0; output_bin <= 0; end
                else output_bin <= output_bin + 1'b1;
            end
            // Capture has priority when a new frame replaces the consumed
            // final beat. The old frame's final beat was visible before edge.
            if (core_out_valid && core_out_ready) begin
                output_h <= core_h; output_tag <= core_tag;
                output_noise <= core_noise; output_snr <= core_snr; output_g <= core_g;
                output_full <= 1; output_bin <= 0;
            end
        end
    end
endmodule
