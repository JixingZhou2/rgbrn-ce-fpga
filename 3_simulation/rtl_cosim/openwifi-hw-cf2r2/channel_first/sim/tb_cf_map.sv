`timescale 1ns/1ps
// Real generated BMG, dual spatial stripes, including unequal lane traffic.
module cf_spatial_map_case #(parameter integer WIDTH=24,BANKS=64,LANES=1)(output logic finished=0);
 localparam integer GROUPS=64/(BANKS*LANES),COL_BITS=64*WIDTH;
 logic clk=0,rst=1;
 always #5 clk=~clk;
 logic [1:0] rd_req=0,wr_valid=0;
 wire [1:0] rd_ready,wr_ready,rd_valid,wr_done;
 logic [11:0] rd_bin=0,wr_bin=0;
 logic [2*COL_BITS-1:0] wr_data='0;
 wire [2*COL_BITS-1:0] rd_data;
 integer expected_frame[0:1];
 integer cycle=0,wh[0:1],wt[0:1],rh[0:1],rt[0:1];
 integer write_due[0:1][0:511],read_due[0:1][0:511];
 logic [COL_BITS-1:0] read_expected[0:1][0:511];
 cf_map_spatial #(.WIDTH(WIDTH),.BANKS(BANKS),.LANES(LANES),.SPATIAL_LANES(2)) dut(.*);
 function automatic [COL_BITS-1:0] column(input integer frame,bin);
  reg [31:0] mixed;
  begin
   for(integer c=0;c<64;c=c+1) begin
    mixed=(frame+1)*32'h9e3779b9 ^ (bin+3)*32'h85ebca6b ^ (c+7)*32'hc2b2ae35;
    mixed=mixed ^ (mixed>>13) ^ (mixed>>7);
    column[c*WIDTH+:WIDTH]=mixed[WIDTH-1:0];
   end
  end
 endfunction
 // Queue each physical lane independently; inspect BMG responses after NBA.
 always @(posedge clk) begin
  cycle=cycle+1;
  if(rst) begin
   for(integer s=0;s<2;s=s+1) begin wh[s]=0;wt[s]=0;rh[s]=0;rt[s]=0;end
  end else begin
   for(integer s=0;s<2;s=s+1) begin
    if(wr_valid[s] && wr_ready[s]) begin
     if(wr_bin[6*s] !== (s!=0)) $fatal(1,"TB wrong write parity");
     if(wt[s]>=512) $fatal(1,"Map write queue capacity exceeded");
     write_due[s][wt[s]]=cycle+GROUPS;wt[s]=wt[s]+1;
    end
    if(rd_req[s] && rd_ready[s]) begin
     if(rd_bin[6*s] !== (s!=0)) $fatal(1,"TB wrong read parity");
     if(rt[s]>=512) $fatal(1,"Map read queue capacity exceeded");
     read_due[s][rt[s]]=cycle+GROUPS+1;
     read_expected[s][rt[s]]=column(expected_frame[s],rd_bin[6*s+:6]);rt[s]=rt[s]+1;
    end
   end
   #1;
   for(integer s=0;s<2;s=s+1) begin
    if(wr_done[s] !== (wh[s]<wt[s] && write_due[s][wh[s]]==cycle))
     $fatal(1,"WR latency WIDTH=%0d BANKS=%0d LANES=%0d spatial=%0d cycle=%0d",WIDTH,BANKS,LANES,s,cycle);
    if(wr_done[s]) wh[s]=wh[s]+1;
    if(rd_valid[s] !== (rh[s]<rt[s] && read_due[s][rh[s]]==cycle))
     $fatal(1,"RD latency WIDTH=%0d BANKS=%0d LANES=%0d spatial=%0d cycle=%0d",WIDTH,BANKS,LANES,s,cycle);
    if(rd_valid[s]) begin
     if(rd_data[COL_BITS*s+:COL_BITS] !== read_expected[s][rh[s]])
      $fatal(1,"DATA mismatch WIDTH=%0d BANKS=%0d LANES=%0d spatial=%0d response=%0d",WIDTH,BANKS,LANES,s,rh[s]);
     rh[s]=rh[s]+1;
    end
   end
  end
 end
 task automatic write_pairs(input integer first_pair,count,frame);
  integer b,last_cycle;
  begin
   last_cycle=-1;
   for(integer p=0;p<count;p=p+1) begin
    @(negedge clk);wr_valid=0;
    while(wr_ready!=2'b11) @(negedge clk);
    b=2*(first_pair+p);wr_bin={6'(b+1),6'(b)};
    wr_data={column(frame,b+1),column(frame,b)};wr_valid=2'b11;
    @(posedge clk);
    if(wr_ready!=2'b11) $fatal(1,"Nonatomic pair write");
    if(last_cycle>=0 && $time-last_cycle!=10*GROUPS)
     $fatal(1,"Pair write cadence expected=%0d got_ns=%0d",GROUPS,$time-last_cycle);
    last_cycle=$time;
   end
   @(negedge clk);wr_valid=0;
   wait(wh[0]==wt[0] && wh[1]==wt[1]);@(negedge clk);
  end
 endtask
 task automatic read_pairs(input integer first_pair,count,frame);
  integer b,last_cycle;
  begin
   last_cycle=-1;
   for(integer p=0;p<count;p=p+1) begin
    @(negedge clk);rd_req=0;
    while(rd_ready!=2'b11) @(negedge clk);
    b=2*(first_pair+p);rd_bin={6'(b+1),6'(b)};
    expected_frame[0]=frame;expected_frame[1]=frame;rd_req=2'b11;
    @(posedge clk);
    if(rd_ready!=2'b11) $fatal(1,"Nonatomic pair read");
    if(last_cycle>=0 && $time-last_cycle!=10*GROUPS)
     $fatal(1,"Pair read cadence expected=%0d got_ns=%0d",GROUPS,$time-last_cycle);
    last_cycle=$time;
   end
   @(negedge clk);rd_req=0;
   wait(rh[0]==rt[0] && rh[1]==rt[1]);@(negedge clk);
  end
 endtask
 task automatic write_lane(input integer lane,frame,gap);
  integer b;
  begin
   for(integer p=0;p<32;p=p+1) begin
    @(negedge clk);wr_valid[lane]=0;repeat(gap) @(negedge clk);
    while(!wr_ready[lane]) @(negedge clk);
    b=2*p+lane;wr_bin[6*lane+:6]=b;
    wr_data[COL_BITS*lane+:COL_BITS]=column(frame,b);wr_valid[lane]=1;
    @(posedge clk);if(!wr_ready[lane]) $fatal(1,"Lane write handshake lost");
   end
   @(negedge clk);wr_valid[lane]=0;wait(wh[lane]==wt[lane]);@(negedge clk);
  end
 endtask
 task automatic read_lane(input integer lane,frame,gap);
  integer b;
  begin
   for(integer p=0;p<32;p=p+1) begin
    @(negedge clk);rd_req[lane]=0;repeat(gap) @(negedge clk);
    while(!rd_ready[lane]) @(negedge clk);
    b=2*p+lane;rd_bin[6*lane+:6]=b;expected_frame[lane]=frame;rd_req[lane]=1;
    @(posedge clk);if(!rd_ready[lane]) $fatal(1,"Lane read handshake lost");
   end
   @(negedge clk);rd_req[lane]=0;wait(rh[lane]==rt[lane]);@(negedge clk);
  end
 endtask
 initial begin
  repeat(4) @(negedge clk);rst=0;
  write_pairs(0,32,9);
  // Interrupt a read before its G+1-cycle reply, and a concurrent write.
  @(negedge clk);rd_req=2'b11;rd_bin={6'd63,6'd62};
  expected_frame[0]=9;expected_frame[1]=9;
  wr_valid=2'b11;wr_bin={6'd1,6'd0};wr_data={column(8,1),column(8,0)};
  @(posedge clk);@(negedge clk);rst=1;rd_req=0;wr_valid=0;
  repeat(3) @(negedge clk);rst=0;
  repeat(GROUPS+3) @(negedge clk);
  if(rd_valid!=0 || wr_done!=0 || wh[0]!=0 || wh[1]!=0 || rh[0]!=0 || rh[1]!=0)
   $fatal(1,"Reset leaked a spatial completion");
  for(integer f=0;f<3;f=f+1) begin write_pairs(0,32,f);read_pairs(0,32,f);end
  // Simultaneous A-write/B-read on disjoint addresses.
  fork write_pairs(0,16,3);read_pairs(16,16,2);join
  fork write_pairs(16,16,3);read_pairs(0,16,3);join
  read_pairs(0,32,3);
  // Independent lanes have intentionally different pacing and frame values.
  fork write_lane(0,4,0);write_lane(1,5,3);join
  fork read_lane(0,4,2);read_lane(1,5,0);join
  repeat(5) @(negedge clk);
  for(integer s=0;s<2;s=s+1)
   if(wh[s]!=160 || rh[s]!=192) $fatal(1,"Incomplete lane operation counts");
  $display("CF2-MAP-PASS WIDTH=%0d BANKS=%0d LANES=%0d spatial_lanes=2 GROUPS=%0d writes=320 reads=384 reset_flush=PASS independent_lanes=PASS atomic_pairs=PASS",WIDTH,BANKS,LANES,GROUPS);
  finished=1;
 end
endmodule
module tb_cf_map;
 wire [16:0] finished;
 for(genvar i=0;i<7;i=i+1) begin : g_profile
  cf_spatial_map_case #(.WIDTH(24),.BANKS(1<<i)) word_case(.finished(finished[i]));
  cf_spatial_map_case #(.WIDTH(1),.BANKS(1<<i)) bit_case(.finished(finished[i+7]));
 end
 for(genvar i=0;i<3;i=i+1) begin : g_packed_profile
  cf_spatial_map_case #(.WIDTH(1),.BANKS(1<<i),.LANES(16)) packed_case(.finished(finished[i+14]));
 end
 initial begin
  wait(&finished);
  $display("CF2-MAP-ALL-PASS profiles=17 spatial_lanes=2 writes=5440 reads=6528");$finish;
 end
 initial begin #2000000;$fatal(1,"CF2-MAP-TIMEOUT");end
endmodule
