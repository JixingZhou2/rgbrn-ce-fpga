`timescale 1ns/1ps
// Alternating residual-block scheduling, with two spatial stripes per map.
// Each phase reserves logical jobs, then dispatches them to two engines.
// All reservations finish and all writes drain before the phase commits.
// A block reads/writes an even/odd column pair atomically; frontend/backend
// retain their single-column arithmetic and select the parity stripe.
module ce_cf_accelerator #(
 parameter integer BANKS [0:14] = '{64,4,64,4,64,4,64,4,64,4,64,4,64,4,64},
 parameter integer SPATIAL_LANES = 2,
 parameter integer ENGINE_PE [0:1] = '{64,64}
)(
 input logic clk,rst,
 input logic in_valid, output wire in_ready,
 input logic [2047:0] in_y1,in_y2, input logic [31:0] in_tag,
 output logic out_valid, input logic out_ready,
 output logic [2047:0] out_h,
 output logic [31:0] out_noise,out_tag,
 output logic [15:0] out_snr,out_g
);
 import cf_pkg::*;
 typedef enum logic [1:0] {SELECT,RUN,COMMIT} sched_state_t;
 sched_state_t sched_state;
 logic phase;
 logic [7:0] map_valid;
 cf_context_t context_map [0:7];
 logic [8:0] eligible,active,seen_done,started;
 wire [8:0] phase_admit,queued,running;
 wire [8:0] job_done,job_go;
 logic pending;
 logic [2047:0] held_y1,held_y2;
 logic [31:0] held_tag;
 wire [2047:0] head_h;
 cf_context_t front_context;

 // Actual per-lane memory handshake. Verification observes both lanes and
 // checks every (frame,map,bin) exactly once, including simultaneous writes.
 wire [1:0] map_rd_lane_req [0:7],map_rd_lane_ready [0:7],map_rd_lane_valid [0:7];
 wire [1:0] map_wr_lane_valid [0:7],map_wr_lane_ready [0:7],map_wr_lane_done [0:7];
 wire [11:0] map_rd_lane_bin [0:7],map_wr_lane_bin [0:7];
 wire [3071:0] map_rd_lane_data [0:7],map_wr_lane_data [0:7];

 // Compatibility observables for coarse GUI status only. These select one
 // lane and do not describe a complete dual-lane write stream.
 wire [7:0] map_rd_req,map_rd_ready,map_rd_valid;
 wire [7:0] map_wr_valid,map_wr_ready,map_wr_done;
 wire [5:0] map_rd_bin [0:7],map_wr_bin [0:7];
 wire [1535:0] map_rd_data [0:7],map_wr_data [0:7];

 wire front_wr_valid,front_wr_ready,front_wr_done;
 wire [5:0] front_wr_bin;
 wire [1535:0] front_wr_data;
 wire back_rd_req,back_rd_ready,back_rd_valid;
 wire [5:0] back_rd_bin;
 wire [1535:0] back_rd_data;
 wire [6:0] block_rd_req,block_rd_ready,block_rd_valid;
 wire [6:0] block_wr_valid,block_wr_ready,block_wr_done;
 wire [5:0] block_rd_bin [0:6],block_wr_bin [0:6];
 wire [3071:0] block_rd_data [0:6],block_wr_data [0:6];

 assign in_ready=!rst && !pending && !active[0];
 assign phase_admit=(sched_state==SELECT && !rst)?eligible:9'b0;
 assign queued=active & ~started;
 assign running=started & ~(seen_done | job_done);
 assign job_go[0]=phase_admit[0];
 assign job_go[8]=phase_admit[8];
 // RUN only considers the immutable reservation from this phase. Newly
 // eligible maps cannot create a job until the next SELECT.
 wire [6:0] block_waiting=(sched_state==SELECT)?eligible[7:1]:
                          (sched_state==RUN)?queued[7:1]:7'b0;
 always_comb begin
  eligible='0;
  if(phase) begin
   eligible[0]=pending && !map_valid[0];
   eligible[8]=map_valid[7] && (!out_valid || out_ready);
  end
  for(integer k=0;k<7;k=k+1)
   if(phase==(k%2)) eligible[k+1]=map_valid[k] && !map_valid[k+1];
 end

 for(genvar m=0;m<8;m=m+1) begin : g_map
  cf_map_spatial #(.WIDTH(24),.BANKS(BANKS[2*m]),.SPATIAL_LANES(SPATIAL_LANES)) u_map(
   .clk(clk),.rst(rst),
   .rd_req(map_rd_lane_req[m]),.rd_ready(map_rd_lane_ready[m]),
   .rd_bin(map_rd_lane_bin[m]),.rd_valid(map_rd_lane_valid[m]),
   .rd_data(map_rd_lane_data[m]),
   .wr_valid(map_wr_lane_valid[m]),.wr_ready(map_wr_lane_ready[m]),
   .wr_bin(map_wr_lane_bin[m]),.wr_data(map_wr_lane_data[m]),
   .wr_done(map_wr_lane_done[m]));

  assign map_rd_req[m]=|map_rd_lane_req[m];
  assign map_rd_ready[m]=&map_rd_lane_ready[m];
  assign map_rd_valid[m]=|map_rd_lane_valid[m];
  assign map_rd_bin[m]=map_rd_lane_req[m][0] ? map_rd_lane_bin[m][5:0] : map_rd_lane_bin[m][11:6];
  assign map_rd_data[m]=map_rd_lane_valid[m][0] ? map_rd_lane_data[m][1535:0] : map_rd_lane_data[m][3071:1536];
  assign map_wr_valid[m]=|map_wr_lane_valid[m];
  assign map_wr_ready[m]=&map_wr_lane_ready[m];
  assign map_wr_done[m]=|map_wr_lane_done[m];
  assign map_wr_bin[m]=map_wr_lane_valid[m][0] ? map_wr_lane_bin[m][5:0] : map_wr_lane_bin[m][11:6];
  assign map_wr_data[m]=map_wr_lane_valid[m][0] ? map_wr_lane_data[m][1535:0] : map_wr_lane_data[m][3071:1536];

  if(m==0) begin : g_front_writer
   assign map_wr_lane_valid[m]=front_wr_valid ? (front_wr_bin[0]?2'b10:2'b01) : 2'b00;
   assign map_wr_lane_bin[m]={front_wr_bin,front_wr_bin};
   assign map_wr_lane_data[m]={front_wr_data,front_wr_data};
   assign front_wr_ready=map_wr_lane_ready[m][front_wr_bin[0]];
   assign front_wr_done=|map_wr_lane_done[m];
  end else begin : g_pair_writer
   // Neither stripe may accept a pair on its own.
   assign block_wr_ready[m-1]=&map_wr_lane_ready[m];
   assign map_wr_lane_valid[m]={2{block_wr_valid[m-1] && block_wr_ready[m-1]}};
   assign map_wr_lane_bin[m]={block_wr_bin[m-1]+6'd1,block_wr_bin[m-1]};
   assign map_wr_lane_data[m]=block_wr_data[m-1];
   assign block_wr_done[m-1]=&map_wr_lane_done[m];
  end
  if(m==7) begin : g_back_reader
   assign map_rd_lane_req[m]=back_rd_req ? (back_rd_bin[0]?2'b10:2'b01) : 2'b00;
   assign map_rd_lane_bin[m]={back_rd_bin,back_rd_bin};
   assign back_rd_ready=map_rd_lane_ready[m][back_rd_bin[0]];
   assign back_rd_valid=|map_rd_lane_valid[m];
   assign back_rd_data=map_rd_lane_valid[m][0] ? map_rd_lane_data[m][1535:0] : map_rd_lane_data[m][3071:1536];
  end else begin : g_pair_reader
   assign block_rd_ready[m]=&map_rd_lane_ready[m];
   assign map_rd_lane_req[m]={2{block_rd_req[m] && block_rd_ready[m]}};
   assign map_rd_lane_bin[m]={block_rd_bin[m]+6'd1,block_rd_bin[m]};
   assign block_rd_valid[m]=&map_rd_lane_valid[m];
   assign block_rd_data[m]=map_rd_lane_data[m];
  end
 end
 cf_frontend #(.DST_BANKS(BANKS[0])) u_front(
  .clk(clk),.rst(rst),.go(job_go[0]),.y1(held_y1),.y2(held_y2),.tag(held_tag),
  .done(job_done[0]),.ctx(front_context),
  .wr_valid(front_wr_valid),.wr_ready(front_wr_ready),.wr_bin(front_wr_bin),
  .wr_data(front_wr_data),.wr_done(front_wr_done));
 // Engines own logical blocks 0..3 and 4..6 respectively. Each has
 // one datapath and independent intermediate maps for every logical owner.
 wire [6:0] block_busy;
 wire [1:0] engine_busy,engine_go,engine_done;
 wire [1:0] engine_selected [0:1];
 wire [2:0] engine_owner [0:1];
 for(genvar e=0;e<2;e=e+1) begin : g_engine
  localparam integer OWNER_N=(e==0)?4:3;
  localparam integer OWNER_BASE=(e==0)?0:4;
  typedef integer owner_banks_t [0:OWNER_N-1];
  function automatic owner_banks_t banks_for(input integer offset);
   for(integer n=0;n<OWNER_N;n=n+1)
    banks_for[n]=BANKS[2*(OWNER_BASE+n)+offset];
  endfunction
  localparam owner_banks_t SB=banks_for(0);
  localparam owner_banks_t MB=banks_for(1);
  localparam owner_banks_t DB=banks_for(2);
  wire rd_req,rd_valid,wr_valid,wr_done;
  logic rd_ready,wr_ready;
  wire [5:0] rd_bin,wr_bin;
  logic [3071:0] rd_data;
  wire [3071:0] wr_data;
  logic [1:0] select_i;
  logic [OWNER_N-1:0] dispatch;
  // Do not launch on the previous owner's done pulse. selected must remain
  // attached to that completion until all observers have consumed it.
  always_comb begin
   dispatch='0;
   select_i='0;
   if(!rst && !engine_busy[e] && !engine_done[e])
    for(integer s=0;s<OWNER_N;s=s+1)
     if(block_waiting[OWNER_BASE+s] && dispatch=='0) begin
      dispatch[s]=1'b1;
      select_i=s[1:0];
     end
  end
  assign engine_go[e]=|dispatch;
  assign engine_owner[e]=OWNER_BASE+engine_selected[e];
  always_comb begin
   rd_ready=1'b0;
   rd_data='0;
   wr_ready=1'b0;
   for(integer s=0;s<OWNER_N;s=s+1)
    if(engine_selected[e]==s) begin
     rd_ready=block_rd_ready[OWNER_BASE+s];
     rd_data=block_rd_data[OWNER_BASE+s];
     wr_ready=block_wr_ready[OWNER_BASE+s];
    end
  end
  wire [OWNER_N-1:0] selected_rd_valid,selected_wr_done;
  for(genvar s=0;s<OWNER_N;s=s+1) begin : g_owner
   localparam integer K=OWNER_BASE+s;
   wire owns=(engine_selected[e]==s);
   assign job_go[K+1]=dispatch[s];
   assign selected_rd_valid[s]=owns && block_rd_valid[K];
   assign selected_wr_done[s]=owns && block_wr_done[K];
   assign block_rd_req[K]=owns && rd_req;
   assign block_wr_valid[K]=owns && wr_valid;
   assign block_rd_bin[K]=rd_bin;
   assign block_wr_bin[K]=wr_bin;
   assign block_wr_data[K]=wr_data;
   assign job_done[K+1]=owns && engine_done[e];
   assign block_busy[K]=owns && engine_busy[e];
  end
  assign rd_valid=|selected_rd_valid;
  assign wr_done=|selected_wr_done;
  cf_block_shared #(.BLOCK_BASE(OWNER_BASE),.OWNERS(OWNER_N),
   .SRC_BANKS(SB),.MID_BANKS(MB),.DST_BANKS(DB),
   .PE_COUNT(ENGINE_PE[e]),.QDEPTH(16)) u_engine(
   .clk(clk),.rst(rst),.go(engine_go[e]),.select_i(select_i),
   .selected(engine_selected[e]),.done(engine_done[e]),.busy(engine_busy[e]),
   .src_rd_req(rd_req),.src_rd_ready(rd_ready),.src_rd_bin(rd_bin),
   .src_rd_valid(rd_valid),.src_rd_data(rd_data),
   .dst_wr_valid(wr_valid),.dst_wr_ready(wr_ready),.dst_wr_bin(wr_bin),
   .dst_wr_data(wr_data),.dst_wr_done(wr_done));
`ifndef SYNTHESIS
  always @(posedge clk) if(!rst) begin
   if(engine_go[e] && (engine_busy[e] || engine_done[e]))
    $fatal(1,"grouped engine restarted before completion retired engine=%0d",e);
   if(engine_busy[e] && engine_selected[e]>=OWNER_N)
    $fatal(1,"grouped engine has invalid owner engine=%0d",e);
   if(!$onehot0(dispatch))
    $fatal(1,"grouped engine has multiple start requests engine=%0d",e);
  end
`endif
 end
 cf_backend #(.SRC_BANKS(BANKS[14])) u_back(
  .clk(clk),.rst(rst),.go(job_go[8]),.ctx(context_map[7]),.done(job_done[8]),.h(head_h),
  .rd_req(back_rd_req),.rd_ready(back_rd_ready),.rd_bin(back_rd_bin),
  .rd_valid(back_rd_valid),.rd_data(back_rd_data));

 always_ff @(posedge clk) begin
  if(rst) begin
   sched_state<=SELECT; phase<=1; map_valid<=0; active<=0; seen_done<=0; started<=0;
   pending<=0; held_y1<=0; held_y2<=0; held_tag<=0;
   out_valid<=0; out_h<=0; out_noise<=0; out_tag<=0; out_snr<=0; out_g<=0;
   for(integer m=0;m<8;m=m+1) context_map[m]<='0;
  end else begin
   if(in_valid && in_ready) begin
    held_y1<=in_y1; held_y2<=in_y2; held_tag<=in_tag; pending<=1;
   end
   if(out_valid && out_ready) out_valid<=0;
   if(job_done[0] && active[0]) context_map[0]<=front_context;
   for(integer k=0;k<7;k=k+1)
    if(job_done[k+1] && active[k+1]) context_map[k+1]<=context_map[k];
   if(job_done[8] && active[8]) begin
    out_valid<=1; out_h<=head_h;
    out_noise<=context_map[7].noise; out_snr<=context_map[7].snr;
    out_g<=context_map[7].g; out_tag<=context_map[7].tag;
   end
   case(sched_state)
    SELECT: begin
     active<=eligible; seen_done<=0; started<=job_go;
     if(eligible!=0) begin
      sched_state<=RUN;
      if(eligible[0]) pending<=0;
     end else phase<=!phase;
    end
    RUN: begin
     started<=started | job_go;
     seen_done<=seen_done | (job_done & active);
     if(((seen_done | job_done) & active)==active) sched_state<=COMMIT;
    end
    COMMIT: begin
     for(integer k=0;k<7;k=k+1) if(active[k+1]) begin
      map_valid[k]<=0; map_valid[k+1]<=1;
     end
     if(active[0]) map_valid[0]<=1;
     if(active[8]) map_valid[7]<=0;
     active<=0; started<=0; phase<=!phase; sched_state<=SELECT;
    end
    default: sched_state<=SELECT;
   endcase
  end
 end
 initial if(SPATIAL_LANES!=2)
  $fatal(1,"ce_cf_accelerator: this experiment requires SPATIAL_LANES=2");
`ifndef SYNTHESIS
 always @(posedge clk) if(!rst) begin
  if((job_go & ~(phase_admit | queued))!=0)
   $fatal(1,"grouped scheduler started an unreserved or already-started job");
  if((job_done & ~(started | job_go))!=0)
   $fatal(1,"grouped scheduler received completion without actual start");
  if((job_go & job_done)!=0)
   $fatal(1,"grouped scheduler restarted a completing logical job");
  if(sched_state==COMMIT && (queued!=0 || running!=0))
   $fatal(1,"grouped scheduler committed while queued or running jobs remain");
  for(integer m=0;m<8;m=m+1) begin
   if((|map_rd_lane_req[m]) && (|map_wr_lane_valid[m]))
    $fatal(1,"alternating schedule: boundary %0d has concurrent owners",m);
   if(m<7 && map_rd_lane_valid[m][0] !== map_rd_lane_valid[m][1])
    $fatal(1,"paired map read response misalignment map=%0d",m);
   if(m>0 && map_wr_lane_done[m][0] !== map_wr_lane_done[m][1])
    $fatal(1,"paired map write acknowledgement misalignment map=%0d",m);
  end
  if(map_rd_lane_valid[7]==2'b11)
   $fatal(1,"single-column backend received two responses");
  if(map_wr_lane_done[0]==2'b11)
   $fatal(1,"single-column frontend received two acknowledgements");
  if((job_done & ~active)!=0)
   $fatal(1,"alternating schedule: completion from inactive participant");
 end
`endif
endmodule
