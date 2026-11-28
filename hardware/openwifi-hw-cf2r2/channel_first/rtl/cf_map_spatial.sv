`timescale 1ns/1ps
// Two spatial stripes of one logical feature map. Lane 0 owns even FFT bins;
// lane 1 owns odd bins. Each stripe has BANKS real BMG memories and retains the
// original channel-first WIDTH/LANES packing. LANES is channel packing, not the
// number of spatial engines.
//
// Natural six-bit bin addresses are retained inside cf_map. Only the matching
// parity addresses are used in each stripe. BMG width/depth remains the tested
// IP configuration, so all fifteen maps together use twice the baseline BMG
// count. The two stripes hold disjoint columns, not two complete frame copies.
//
// Each lane independently follows cf_map's G+1 read / G write service contract.
// A consumer requiring an atomic pair must gate BOTH request bits with BOTH
// ready bits. Frontend/backend may independently use a single parity lane.
module cf_map_spatial #(
    parameter integer WIDTH = 24,
    parameter integer BANKS = 64,
    parameter integer LANES = 1,
    parameter integer SPATIAL_LANES = 2
) (
    input logic clk, rst,
    input wire [1:0] rd_req,
    output wire [1:0] rd_ready,
    input wire [11:0] rd_bin,
    output wire [1:0] rd_valid,
    output wire [2*64*WIDTH-1:0] rd_data,
    input wire [1:0] wr_valid,
    output wire [1:0] wr_ready,
    input wire [11:0] wr_bin,
    input wire [2*64*WIDTH-1:0] wr_data,
    output wire [1:0] wr_done
);
    for (genvar s=0; s<2; s=s+1) begin : g_space
        cf_map #(.WIDTH(WIDTH),.BANKS(BANKS),.LANES(LANES)) u_map (
            .clk(clk),.rst(rst),
            .rd_req(rd_req[s]),.rd_ready(rd_ready[s]),
            .rd_bin(rd_bin[6*s+:6]),.rd_valid(rd_valid[s]),
            .rd_data(rd_data[64*WIDTH*s+:64*WIDTH]),
            .wr_valid(wr_valid[s]),.wr_ready(wr_ready[s]),
            .wr_bin(wr_bin[6*s+:6]),
            .wr_data(wr_data[64*WIDTH*s+:64*WIDTH]),
            .wr_done(wr_done[s])
        );
`ifndef SYNTHESIS
        always @(posedge clk) if (!rst) begin
            if (rd_req[s] && rd_ready[s] && rd_bin[6*s] !== (s!=0))
                $fatal(1,"cf_map_spatial: read lane/bin parity mismatch lane=%0d bin=%0d",s,rd_bin[6*s+:6]);
            if (wr_valid[s] && wr_ready[s] && wr_bin[6*s] !== (s!=0))
                $fatal(1,"cf_map_spatial: write lane/bin parity mismatch lane=%0d bin=%0d",s,wr_bin[6*s+:6]);
        end
`endif
    end
    initial if (SPATIAL_LANES!=2)
        $fatal(1,"cf_map_spatial: this paired-bin architecture requires SPATIAL_LANES=2");
endmodule
