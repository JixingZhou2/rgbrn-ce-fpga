`timescale 1ns/1ps
// Channel-first columns: each physical BRAM word packs LANES adjacent channels.
// c=(group*BANKS+bank)*LANES+lane; address=bin*GROUPS+group. WIDTH is the
// scalar width, physical port width is WIDTH*LANES. Each bank stores disjoint
// channels, with no feature-map replica. Binary maps pack 16 channels/word;
// multi-bit residual maps retain one 24-bit channel/word.
// A request accepted at edge t has rd_valid after edge t+GROUPS+1;
// wr_done after edge t+GROUPS. Requests may be accepted every GROUPS edges.
module cf_map #(parameter integer WIDTH=24, BANKS=64, LANES=1)(
 input logic clk,rst,
 input logic rd_req, output wire rd_ready, input logic [5:0] rd_bin,
 output logic rd_valid, output logic [64*WIDTH-1:0] rd_data,
 input logic wr_valid, output wire wr_ready, input logic [5:0] wr_bin,
 input logic [64*WIDTH-1:0] wr_data, output logic wr_done
);
 localparam integer SPAN=(BANKS>0 && LANES>0)?BANKS*LANES:1;
 localparam integer GROUPS=(SPAN<=64 && (64%SPAN)==0)?64/SPAN:1;
 localparam integer DEPTH=64*GROUPS, PORT_WIDTH=WIDTH*LANES;
 localparam integer GW=(GROUPS>1)?$clog2(GROUPS):1;
 localparam integer ADDRW=$clog2(DEPTH);
 logic rbusy,wbusy;
 logic [GW-1:0] rg,wg;
 // Eight physical banks per local address source. This is replication of
 // small address/control registers, not a feature-map data replica.
 localparam integer ADDRESS_CLUSTER_BANKS=8;
 localparam integer ADDRESS_CLUSTERS=(BANKS+ADDRESS_CLUSTER_BANKS-1)/ADDRESS_CLUSTER_BANKS;
 wire [ADDRW-1:0] local_raddr [ADDRESS_CLUSTERS];
 wire [ADDRW-1:0] local_waddr [ADDRESS_CLUSTERS];
 logic [64*WIDTH-1:0] wcolumn,rcolumn;
 wire [PORT_WIDTH-1:0] q [BANKS];
 logic rv_pipe;
 logic [GW-1:0] rg_pipe;
 // Legacy first-cluster observables are not used to drive all banks.
 wire [5:0] rbin=g_address_cluster[0].rbin_q;
 wire [5:0] wbin=g_address_cluster[0].wbin_q;
 wire [ADDRW-1:0] raddr=local_raddr[0];
 wire [ADDRW-1:0] waddr=local_waddr[0];
 for(genvar ac=0;ac<ADDRESS_CLUSTERS;ac=ac+1) begin : g_address_cluster
  // Preserve the individual equivalent FFs through synthesis/implementation;
  // otherwise they can merge back to the routed 64-bank address bottleneck.
  // There are no LOC/pblock/clock/timing-exception attributes here.
  (* DONT_TOUCH="yes" *) logic [5:0] rbin_q,wbin_q;
  always_ff @(posedge clk) begin
   if(rst) begin rbin_q<=0; wbin_q<=0; end
   else begin
    if(rd_req && rd_ready) rbin_q<=rd_bin;
    if(wr_valid && wr_ready) wbin_q<=wr_bin;
   end
  end
  if(GROUPS>1) begin : g_group
   (* DONT_TOUCH="yes" *) logic [GW-1:0] rg_q,wg_q;
   always_ff @(posedge clk) begin
    if(rst) begin rg_q<=0; wg_q<=0; end
    else begin
     if(rbusy) begin
      if(rg_q==GROUPS-1) rg_q<=0;
      else rg_q<=rg_q+1'b1;
     end
     if(rd_req && rd_ready) rg_q<=0;
     if(wbusy) begin
      if(wg_q==GROUPS-1) wg_q<=0;
      else wg_q<=wg_q+1'b1;
     end
     if(wr_valid && wr_ready) wg_q<=0;
    end
   end
   assign local_raddr[ac]=rbin_q*GROUPS+rg_q;
   assign local_waddr[ac]=wbin_q*GROUPS+wg_q;
`ifndef SYNTHESIS
   always @(posedge clk) if(!rst && (rg_q!==rg || wg_q!==wg))
    $fatal(1,"cf_map: local address group desynchronized cluster=%0d",ac);
`endif
  end else begin : g_single_group
   assign local_raddr[ac]=rbin_q;
   assign local_waddr[ac]=wbin_q;
  end
`ifndef SYNTHESIS
  always @(posedge clk) if(!rst && (rbin_q!==rbin || wbin_q!==wbin))
   $fatal(1,"cf_map: local address bin desynchronized cluster=%0d",ac);
`endif
 end
 assign rd_ready=!rbusy || rg==GROUPS-1;
 assign wr_ready=!wbusy || wg==GROUPS-1;
 genvar b;
 generate for(b=0;b<BANKS;b=b+1) begin : g_bank
  cf_bram #(.WIDTH(PORT_WIDTH),.DEPTH(DEPTH)) u_mem(
   // A synchronous reset may permit the previously accepted transaction's
   // final internal RAM access at that edge. It cannot produce an ack/data
   // valid: the control reset below discards every outstanding token. RAM is
   // never reset; the owner must refill the whole map before reading it.
   // Removing the combinational rst branch isolates FIFO-reset-busy -> BRAM WE.
   .clk(clk),.we(wbusy),.wa(local_waddr[b/ADDRESS_CLUSTER_BANKS]),
   .wd(wcolumn[(wg*BANKS+b)*PORT_WIDTH +: PORT_WIDTH]),
   .re(rbusy),.ra(local_raddr[b/ADDRESS_CLUSTER_BANKS]),.rd(q[b]));
 end endgenerate
 integer k;
 always_ff @(posedge clk) begin
  if(rst) begin
   rbusy<=0; wbusy<=0; rg<=0; wg<=0;
   rv_pipe<=0; rg_pipe<=0; rd_valid<=0; wr_done<=0;
   rd_data<='0; rcolumn<='0; wcolumn<='0;
  end else begin
   rd_valid<=0;
   wr_done<=wbusy && wg==GROUPS-1;
   rv_pipe<=rbusy;
   rg_pipe<=rg;
   if(rv_pipe) begin
    for(k=0;k<BANKS;k=k+1) rcolumn[(rg_pipe*BANKS+k)*PORT_WIDTH +: PORT_WIDTH]<=q[k];
    if(rg_pipe==GROUPS-1) begin
     rd_valid<=1;
     rd_data<=rcolumn;
     for(k=0;k<BANKS;k=k+1) rd_data[(rg_pipe*BANKS+k)*PORT_WIDTH +: PORT_WIDTH]<=q[k];
    end
   end
   if(rbusy) begin
    if(rg==GROUPS-1) begin rbusy<=0; rg<=0; end
    else rg<=rg+1'b1;
   end
   if(rd_req && rd_ready) begin rbusy<=1; rg<=0; end
   if(wbusy) begin
    if(wg==GROUPS-1) begin wbusy<=0; wg<=0; end
    else wg<=wg+1'b1;
   end
   if(wr_valid && wr_ready) begin wbusy<=1; wcolumn<=wr_data; wg<=0; end
  end
 end
 initial begin
  if(BANKS<1 || BANKS>64 || (BANKS&(BANKS-1)) || LANES<1 ||
     BANKS*LANES>64 || (64%SPAN)!=0)
   $fatal(1,"cf_map: BANKS must be a power of two and BANKS*LANES must divide 64");
  if(!((WIDTH==24 && LANES==1) || (WIDTH==1 && (LANES==1 || LANES==16))))
   $fatal(1,"cf_map: supported layouts are WIDTH24/LANES1 and WIDTH1/LANES1 or LANES16");
 end
endmodule
