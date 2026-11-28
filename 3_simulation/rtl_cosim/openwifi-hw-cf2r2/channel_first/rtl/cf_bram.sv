`timescale 1ns/1ps
// Real Vivado Block Memory Generator instances. No inferred-RAM implementation.
// SDP ports share a clock. The BMG output register is disabled: one read edge.
module cf_bram #(parameter integer WIDTH=24, DEPTH=64)(
 input logic clk, input logic we, input logic [$clog2(DEPTH)-1:0] wa,
 input logic [WIDTH-1:0] wd, input logic re,
 input logic [$clog2(DEPTH)-1:0] ra, output wire [WIDTH-1:0] rd
);
`define CF_BMG(INST) INST u_ip(.clka(clk),.ena(we),.wea(we),.addra(wa),.dina(wd),.clkb(clk),.enb(re),.addrb(ra),.doutb(rd))
generate
 if (WIDTH==24) begin : g24
  if (DEPTH==64) begin : d64 `CF_BMG(cf_bram24_d64); end
  else if (DEPTH==128) begin : d128 `CF_BMG(cf_bram24_d128); end
  else if (DEPTH==256) begin : d256 `CF_BMG(cf_bram24_d256); end
  else if (DEPTH==512) begin : d512 `CF_BMG(cf_bram24_d512); end
  else if (DEPTH==1024) begin : d1024 `CF_BMG(cf_bram24_d1024); end
  else if (DEPTH==2048) begin : d2048 `CF_BMG(cf_bram24_d2048); end
  else if (DEPTH==4096) begin : d4096 `CF_BMG(cf_bram24_d4096); end
 end else if (WIDTH==16) begin : g16
  if (DEPTH==64) begin : d64 `CF_BMG(cf_bram16_d64); end
  else if (DEPTH==128) begin : d128 `CF_BMG(cf_bram16_d128); end
  else if (DEPTH==256) begin : d256 `CF_BMG(cf_bram16_d256); end
 end else if (WIDTH==1) begin : g1
  if (DEPTH==64) begin : d64 `CF_BMG(cf_bram1_d64); end
  else if (DEPTH==128) begin : d128 `CF_BMG(cf_bram1_d128); end
  else if (DEPTH==256) begin : d256 `CF_BMG(cf_bram1_d256); end
  else if (DEPTH==512) begin : d512 `CF_BMG(cf_bram1_d512); end
  else if (DEPTH==1024) begin : d1024 `CF_BMG(cf_bram1_d1024); end
  else if (DEPTH==2048) begin : d2048 `CF_BMG(cf_bram1_d2048); end
  else if (DEPTH==4096) begin : d4096 `CF_BMG(cf_bram1_d4096); end
 end
endgenerate
`undef CF_BMG
initial begin
 if (!(WIDTH==1 || WIDTH==24 || WIDTH==16) || DEPTH<64 || DEPTH>4096 ||
     (DEPTH & (DEPTH-1)) || (WIDTH==16 && DEPTH>256))
  $fatal(1,"cf_bram: unsupported WIDTH/DEPTH");
end
endmodule
