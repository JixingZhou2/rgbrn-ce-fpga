`timescale 1ns/1ps
`include "cf_test_config.vh"
module tb_cf_pipeline #(
 parameter integer SPATIAL_LANES=2,
 parameter integer ENGINE_PE[0:1]='{64,64},
 parameter integer BANKS[0:14]='{64,4,64,4,64,4,64,4,64,4,64,4,64,4,64}, FRAMES=16,
 parameter bit SATURATED=1,
 // Covers serialized one-bank maps as well as pipeline fill/reset/stall tests.
 // Override independently of FRAMES when deliberately injecting longer stalls.
 parameter longint unsigned MAX_CYCLES=64'd200000*FRAMES+100000
);
 import "DPI-C" function int ce_core_run_dpi(input int y1_i[64],y1_q[64],y2_i[64],y2_q[64],
  output int h_i[64],h_q[64],output int noise_est,snr_hat_q4,g_q15,input int mode);
 import "DPI-C" function int ce_trace_get_dpi(input int id,ch,output real v[64]);
 import "DPI-C" function longint unsigned ce_param_word_dpi(input int kind,addr);
 logic clk=0,rst=1;
 always #2.5 clk=~clk;
 logic in_valid=0,out_ready=0;
 wire in_ready,out_valid;
 logic [2047:0] in_y1,in_y2;
 logic [31:0] in_tag;
 wire [2047:0] out_h;
 wire [31:0] out_noise,out_tag;
 wire [15:0] out_snr,out_g;
 ce_cf_accelerator #(.SPATIAL_LANES(SPATIAL_LANES),.ENGINE_PE(ENGINE_PE),.BANKS(BANKS)) dut(.*);
 logic [31:0] inputs[0:FRAMES*128-1];
 logic [63:0] params[0:2687];
 integer gold_map[0:FRAMES-1][0:7][0:63][0:63];
 logic [2047:0] gold_h[0:FRAMES-1];
 integer gold_noise[0:FRAMES-1],gold_snr[0:FRAMES-1],gold_g[0:FRAMES-1];
 int yi[64],yq[64],zi[64],zq[64],hi[64],hq[64];
 real trace[64];
 integer rc;
 integer sent=0,received=0,cycle=0,epoch=0,columns=0;
 integer accepted_cycle[0:FRAMES-1],launch_cycle[0:FRAMES-1],complete_cycle[0:FRAMES-1];
 logic [63:0] written[0:FRAMES-1][0:7],committed[0:FRAMES-1][0:7];
 // Track actual lane acknowledgements separately from request acceptance.
 // One column of storage is sufficient in the design; four scoreboard slots
 // also detect an accidental increase in unaccounted outstanding writes.
 integer q_head[0:7][0:1],q_tail[0:7][0:1];
 integer q_owner[0:7][0:1][0:3],q_bin[0:7][0:1][0:3];
 integer commit_columns=0,lane_columns[0:1];
 integer participant_tag[0:8];

 integer max_phase0=0,max_phase1=0;
 // Reservations are not execution. Track the phase queue and every real
 // start/completion independently of the DUT's sticky scheduler registers.
 logic [8:0] tracked_reserved=0,tracked_started=0,tracked_completed=0,tracked_live=0;
 integer reserved_tag[0:8],engine_owner_tb[0:1];
 integer admit_count[0:FRAMES-1][0:8],start_count[0:FRAMES-1][0:8],done_count[0:FRAMES-1][0:8];
 integer total_admitted=0,total_started=0,total_completed=0;
 integer overlap_fd;
 integer max_start0=0,max_start1=0,max_live0=0,max_live1=0;
 integer max_queued0=0,max_queued1=0,max_engine0=0,max_engine1=0;
 integer both_queued_cycles0=0,both_queued_cycles1=0,max_writes0=0,max_writes1=0;
 integer reset_age=0,reset_check_cycles=0,deep_reset_queued=0,deep_reset_engines=0;
 task automatic observe_overlap;
  logic [8:0] running_mask,busy_mask,queued_mask;
  logic [7:0] writes;
  integer starts,live_jobs,write_count,current_tag,physical_busy,queued_jobs;
  integer owner_base,owner_count,go_count,go_owner,live_owners;
  begin
   if($isunknown({dut.phase_admit,dut.job_go,dut.job_done,dut.active,dut.started,
                  dut.queued,dut.running,dut.seen_done,dut.engine_go,dut.engine_busy,dut.engine_done}))
    $fatal(1,"Unknown grouped scheduler ownership");
   // COMMIT retires a whole phase; no queued or unfinished task may disappear.
   if(dut.active==0) begin
    if(tracked_reserved!=0 &&
       (tracked_live!=0 || tracked_started!=tracked_reserved || tracked_completed!=tracked_reserved))
     $fatal(1,"Grouped phase retired with a queued or unfinished logical job");
    tracked_reserved=0;tracked_started=0;tracked_completed=0;tracked_live=0;
   end else begin
    if(dut.active!==tracked_reserved || dut.started!==tracked_started ||
       dut.seen_done!==tracked_completed)
     $fatal(1,"Grouped phase reservation/start/completion differs from independent scoreboard");
   end
   queued_mask=dut.active & ~dut.started;
   running_mask=dut.started & ~(dut.seen_done | dut.job_done);
   if(dut.queued!==queued_mask || queued_mask!==(tracked_reserved & ~tracked_started) ||
      dut.running!==running_mask || running_mask!==(tracked_live & ~dut.job_done))
    $fatal(1,"Queued and running grouped jobs were conflated or lost");
   if((dut.job_done & ~tracked_live)!=0 ||
      (dut.job_go & tracked_started)!=0 || (dut.job_go & dut.job_done)!=0)
    $fatal(1,"Grouped completion/restart without a unique outstanding actual launch");

   busy_mask='0;
   busy_mask[0]=dut.u_front.state!=dut.u_front.IDLE;
   busy_mask[8]=dut.u_back.busy;
   busy_mask[7:1]=dut.block_busy;
   if((running_mask & ~busy_mask)!=0)
    $fatal(1,"Actually started unfinished grouped participant is not busy");
   if((busy_mask[7:1] & ~tracked_live[7:1])!=0)
    $fatal(1,"Physical block is busy without a tracked logical start");
   for(integer e=0;e<2;e=e+1) begin
    owner_base=(e==0)?0:4; owner_count=(e==0)?4:3;
    go_count=0;go_owner=-1;live_owners=0;
    for(integer k=owner_base;k<owner_base+owner_count;k=k+1) begin
     if(dut.job_go[k+1]) begin go_count=go_count+1;go_owner=k; end
     if(running_mask[k+1]) live_owners=live_owners+1;
    end
    if(go_count>1 || live_owners>1 || dut.engine_go[e] !== (go_count==1))
     $fatal(1,"Grouped physical engine has multiple logical owners engine=%0d",e);
    if(dut.engine_go[e] && (dut.engine_busy[e] || dut.engine_done[e]))
     $fatal(1,"Grouped engine dispatch overlaps prior busy/done engine=%0d",e);
    if(dut.engine_busy[e] || dut.engine_done[e]) begin
     if($isunknown({dut.engine_owner[e],dut.engine_selected[e]}) ||
        dut.engine_owner[e]!==engine_owner_tb[e][2:0] ||
        dut.engine_owner[e]!=(owner_base+dut.engine_selected[e]) ||
        dut.engine_selected[e]>=owner_count ||
        !tracked_live[engine_owner_tb[e]+1])
      $fatal(1,"Grouped engine changed its latched logical owner engine=%0d",e);
     if(dut.engine_busy[e] && !dut.block_busy[engine_owner_tb[e]])
      $fatal(1,"Physical busy did not route to the actual logical owner engine=%0d",e);
    end
    if(dut.engine_done[e] !== (|(dut.job_done[7:1] &
       ((e==0)?7'b0001111:7'b1110000))))
     $fatal(1,"Physical engine completion routed to an incorrect logical owner");
    if(go_count==1) engine_owner_tb[e]=go_owner;
   end
   if($countones(dut.block_busy)!=$countones(dut.engine_busy))
    $fatal(1,"Queued jobs were reported as physical block busy");

   // A SELECT can admit a phase and dispatch its first jobs on the same edge.
   if(dut.phase_admit!=0) begin
    if(tracked_reserved!=0 || dut.active!=0)
     $fatal(1,"New phase admitted before the previous phase retired");
    tracked_reserved=dut.phase_admit;
    for(integer j=0;j<9;j=j+1) if(dut.phase_admit[j]) begin
     current_tag=(j==0)?dut.held_tag:dut.context_map[j-1].tag;
     if(current_tag<0 || current_tag>=FRAMES) $fatal(1,"Invalid admitted frame tag");
     reserved_tag[j]=current_tag;
     if(epoch==1) begin
      admit_count[current_tag][j]=admit_count[current_tag][j]+1;
      total_admitted=total_admitted+1;
      if(admit_count[current_tag][j]!=1)
       $fatal(1,"Logical participant admitted twice frame=%0d participant=%0d",current_tag,j);
     end
    end
   end
   if((dut.job_go & ~(tracked_reserved & ~tracked_started))!=0)
    $fatal(1,"Started grouped job was not waiting in its phase reservation");
   for(integer j=0;j<9;j=j+1) begin
    current_tag=(j==0)?dut.held_tag:dut.context_map[j-1].tag;
    if(tracked_reserved[j] && !tracked_completed[j] && current_tag!==reserved_tag[j])
     $fatal(1,"Queued or running frame context changed participant=%0d",j);
    if(dut.job_go[j]) begin
     participant_tag[j]=current_tag;
     if(epoch==1) begin
      start_count[current_tag][j]=start_count[current_tag][j]+1;
      total_started=total_started+1;
      if(start_count[current_tag][j]!=1) $fatal(1,"Duplicate logical start");
     end
    end
    if(dut.job_done[j] && epoch==1) begin
     done_count[participant_tag[j]][j]=done_count[participant_tag[j]][j]+1;
     total_completed=total_completed+1;
     if(done_count[participant_tag[j]][j]!=1) $fatal(1,"Duplicate logical completion");
    end
    if(running_mask[j] && current_tag!==participant_tag[j])
     $fatal(1,"Running job changed frame tag participant=%0d",j);
    for(integer k=0;k<j;k=k+1)
     if(running_mask[j] && running_mask[k] && participant_tag[j]===participant_tag[k])
      $fatal(1,"Concurrent physical participants claim the same frame");
   end
   for(integer m=0;m<8;m=m+1)
    writes[m]=|(dut.map_wr_lane_valid[m] & dut.map_wr_lane_ready[m]);
   starts=$countones(dut.job_go);live_jobs=$countones(running_mask);
   physical_busy=$countones(dut.engine_busy);queued_jobs=$countones(queued_mask);
   write_count=$countones(writes);
   if(epoch==1) begin
    if(dut.phase==0) begin
     if(starts>max_start0) max_start0=starts;
     if(live_jobs>max_live0) max_live0=live_jobs;
     if(queued_jobs>max_queued0) max_queued0=queued_jobs;
     if(physical_busy>max_engine0) max_engine0=physical_busy;
     if(physical_busy==2 && queued_jobs>0) both_queued_cycles0=both_queued_cycles0+1;
     if(write_count>max_writes0) max_writes0=write_count;
    end else begin
     if(starts>max_start1) max_start1=starts;
     if(live_jobs>max_live1) max_live1=live_jobs;
     if(queued_jobs>max_queued1) max_queued1=queued_jobs;
     if(physical_busy>max_engine1) max_engine1=physical_busy;
     if(physical_busy==2 && queued_jobs>0) both_queued_cycles1=both_queued_cycles1+1;
     if(write_count>max_writes1) max_writes1=write_count;
    end
    $fwrite(overlap_fd,"%0d,%0d,%0d,%03h,%03h,%03h,%03h,%03h,%03h,%03h,%03h,%03h,%02h,%01h,%01h,%01h,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d\n",
      epoch,cycle,dut.phase,dut.phase_admit,dut.job_go,dut.active,dut.started,
      dut.queued,dut.seen_done,dut.job_done,dut.running,busy_mask,writes,
      dut.engine_go,dut.engine_busy,dut.engine_done,dut.engine_owner[0],dut.engine_owner[1],
      dut.held_tag,dut.context_map[0].tag,dut.context_map[1].tag,dut.context_map[2].tag,
      dut.context_map[3].tag,dut.context_map[4].tag,dut.context_map[5].tag,
      dut.context_map[6].tag,dut.context_map[7].tag);
   end
   tracked_started=tracked_started | dut.job_go;
   tracked_completed=tracked_completed | dut.job_done;
   tracked_live=(tracked_live | dut.job_go) & ~dut.job_done;
  end
 endtask
 integer stall_remaining=0;
 logic stall_used=0,was_stalled=0;
 logic [2143:0] stalled_value;
 integer output_fd,latency_fd,map_fd;
 wire [2143:0] output_value={out_h,out_noise,out_tag,out_snr,out_g};

 task automatic compare_parameters(input string filename,input integer kind,count);
  $readmemh(filename,params,0,count-1);
  for(integer p=0;p<count;p=p+1)
   if(params[p]!==ce_param_word_dpi(kind,p))
    $fatal(1,"PARAM mismatch kind=%0d address=%0d RTL=%h CPP=%h",kind,p,params[p],ce_param_word_dpi(kind,p));
 endtask

 initial begin
  if(SPATIAL_LANES!=2) $fatal(1,"CF2 pipeline requires two spatial lanes");
  compare_parameters({`CE_PARAM_DIR,"bnn_weights.mem"},0,2688);
  compare_parameters({`CE_PARAM_DIR,"bnn_rsign.mem"},1,896);
  compare_parameters({`CE_PARAM_DIR,"bnn_rprelu.mem"},2,896);
  compare_parameters({`CE_PARAM_DIR,"bnn_affine.mem"},3,960);
  compare_parameters({`CE_PARAM_DIR,"bnn_fp_layers.mem"},4,2008);
  compare_parameters({`CE_PARAM_DIR,"bnn_snr.mem"},5,128);
  $display("CF-PARAM-PASS 7576 words");
  $readmemh(`CF_INPUT_FILE,inputs);
  for(integer f=0;f<FRAMES;f=f+1) begin
   for(integer n=0;n<64;n=n+1) begin
    yi[n]=$signed(inputs[f*128+n][31:16]); yq[n]=$signed(inputs[f*128+n][15:0]);
    zi[n]=$signed(inputs[f*128+64+n][31:16]); zq[n]=$signed(inputs[f*128+64+n][15:0]);
   end
   rc=ce_core_run_dpi(yi,yq,zi,zq,hi,hq,gold_noise[f],gold_snr[f],gold_g[f],2);
   if(rc!=0) $fatal(1,"C++ inference failed frame=%0d rc=%0d",f,rc);
   for(integer n=0;n<64;n=n+1) gold_h[f][32*n+:32]={hi[n][15:0],hq[n][15:0]};
   for(integer m=0;m<8;m=m+1) for(integer c=0;c<64;c=c+1) begin
    rc=ce_trace_get_dpi(m==0?6:64+2*m-1,c,trace);
    if(rc!=64) $fatal(1,"Missing C++ layer trace frame=%0d map=%0d ch=%0d rc=%0d",f,m,c,rc);
    for(integer n=0;n<64;n=n+1) gold_map[f][m][c][n]=$rtoi(trace[n]*1024.0);
   end
  end
  overlap_fd=$fopen(`CF_OVERLAP_FILE,"w");
  if(!overlap_fd) $fatal(1,"Cannot open overlap evidence");
  $fwrite(overlap_fd,"epoch,cycle,phase,phase_admit,job_go,active,started,queued,seen_done,job_done,running,busy,write_handshake,engine_go,engine_busy,engine_done,engine_owner0,engine_owner1,tag0,tag1,tag2,tag3,tag4,tag5,tag6,tag7,tag8\n");
  output_fd=$fopen(`CF_OUTPUT_FILE,"w"); latency_fd=$fopen(`CF_LATENCY_FILE,"w");
  map_fd=$fopen(`CF_MAP_FILE,"w");
  if(!output_fd || !latency_fd || !map_fd) $fatal(1,"Cannot open test outputs");
  $fwrite(output_fd,"frame,bin,h_i,h_q,noise,snr_q4,g_q15\n");
  $fwrite(latency_fd,"frame,accepted,frontend_launch,output_valid,output_handshake\n");
  repeat(5) @(negedge clk);
  rst=0; in_valid=1;
  // Flush a partially computed frame. The next epoch must not expose stale RAM,
  // arithmetic-valid bits, tags, or a pre-reset completion.
  repeat(220) @(negedge clk);
  rst=1; in_valid=0; repeat(5) @(negedge clk);
  // Cancel both physical computations and genuinely queued logical jobs.
  // Reservations alone cannot satisfy this test.
  epoch=2; rst=0; in_valid=1;
  do @(negedge clk); while(dut.engine_busy!=2'b11 || dut.queued==0);
  deep_reset_engines=$countones(dut.engine_busy);
  deep_reset_queued=$countones(dut.queued);
  if($countones(dut.running[7:1])!=2 || (dut.queued & dut.started)!=0)
   $fatal(1,"Deep grouped reset confused running with queued tasks");
  $display("CF-GROUPED-RESET-ARMED epoch=%0d running=%03h engines=%b queued=%03h owners=%0d/%0d",
    epoch,dut.running,dut.engine_busy,dut.queued,dut.engine_owner[0],dut.engine_owner[1]);
  rst=1; in_valid=0; repeat(5) @(negedge clk);
  // Independently cancel an already completed, stalled output.
  epoch=3; rst=0; in_valid=1;
  wait(out_valid);
  @(negedge clk);
  if(out_ready) $fatal(1,"Reset-held-output case was not backpressured");
  $display("CF-OUTPUT-RESET tag=%0d stalled=1",out_tag);
  rst=1; in_valid=0; repeat(5) @(negedge clk);
  epoch=1; rst=0; in_valid=1;
 end

 always_comb begin
  in_y1='0; in_y2='0; in_tag=sent;
  if(sent<FRAMES) for(integer n=0;n<64;n=n+1) begin
   in_y1[32*n+:32]=inputs[sent*128+n];
   in_y2[32*n+:32]=inputs[sent*128+64+n];
  end
 end
 always @(negedge clk) begin
  if(!rst && epoch==1) begin
   in_valid=(sent<FRAMES) && (SATURATED || sent==received);
   if(!stall_used && received==2) begin stall_used=1; stall_remaining=9000; end
   if(stall_remaining>0) begin out_ready=0; stall_remaining=stall_remaining-1; end
   else out_ready=(cycle%17<12);
  end else out_ready=0;
 end
 always @(posedge clk) begin : monitor
  integer owner,bin,actual,pop,slot,physical_engine;
  if(rst) begin
   // After the first sampling edge of reset, every old transaction must be
   // gone. A stale done/write from a cancelled queue fails before new work.
   if(reset_age>=1) begin
    if(dut.active!=0 || dut.started!=0 || dut.job_go!=0 || dut.job_done!=0 ||
       dut.engine_busy!=0 || dut.engine_go!=0 || dut.engine_done!=0 || out_valid)
     $fatal(1,"Grouped reset retained scheduler/engine/output activity");
    for(integer m=0;m<8;m=m+1)
     if(dut.map_wr_lane_valid[m]!=0 || dut.map_wr_lane_done[m]!=0 ||
        dut.map_rd_lane_req[m]!=0 || dut.map_rd_lane_valid[m]!=0)
      $fatal(1,"Grouped reset retained spatial memory transactions map=%0d",m);
    reset_check_cycles=reset_check_cycles+1;
   end
   reset_age=reset_age+1;
   sent=0; received=0; cycle=0; columns=0; max_phase0=0; max_phase1=0;
   was_stalled=0; stall_used=0; stall_remaining=0;
   tracked_reserved=0;tracked_started=0;tracked_completed=0;
   tracked_live=0; max_start0=0; max_start1=0; max_live0=0; max_live1=0;
   max_queued0=0;max_queued1=0;max_engine0=0;max_engine1=0;
   both_queued_cycles0=0;both_queued_cycles1=0;max_writes0=0;max_writes1=0;
   total_admitted=0;total_started=0;total_completed=0;
   engine_owner_tb[0]=-1;engine_owner_tb[1]=-1;
   commit_columns=0; lane_columns[0]=0; lane_columns[1]=0;
   for(integer j=0;j<9;j=j+1) begin participant_tag[j]=-1;reserved_tag[j]=-1; end
   for(integer m=0;m<8;m=m+1) for(integer s=0;s<2;s=s+1) begin
    q_head[m][s]=0; q_tail[m][s]=0;
   end
   for(integer f=0;f<FRAMES;f=f+1) begin
    for(integer j=0;j<9;j=j+1) begin
     admit_count[f][j]=0;start_count[f][j]=0;done_count[f][j]=0;
    end
    accepted_cycle[f]=-1; launch_cycle[f]=-1; complete_cycle[f]=-1;
    for(integer m=0;m<8;m=m+1) begin written[f][m]=0; committed[f][m]=0; end
   end
  end else begin
   reset_age=0;
   cycle=cycle+1;
   observe_overlap();
   if(cycle>MAX_CYCLES) $fatal(1,"CF-PIPELINE-TIMEOUT sent=%0d received=%0d phase=%b active=%b maps=%b",sent,received,dut.phase,dut.active,dut.map_valid);
   if(in_valid && in_ready) begin
    if(sent>=FRAMES) $fatal(1,"Test input exceeded prepared frame count");
    accepted_cycle[sent]=cycle;sent<=sent+1;
   end
   if(dut.job_go[0]) launch_cycle[dut.held_tag]=cycle;
   if(epoch==1) begin
    pop=$countones(dut.active);
    if(dut.phase==0 && pop>max_phase0) max_phase0=pop;
    if(dut.phase==1 && pop>max_phase1) max_phase1=pop;
    if(was_stalled && (!out_valid || output_value!==stalled_value))
     $fatal(1,"Output changed while backpressured");
    was_stalled=out_valid && !out_ready; stalled_value=output_value;
    for(integer m=0;m<8;m=m+1) begin
     if($isunknown({dut.map_wr_lane_valid[m],dut.map_wr_lane_ready[m],dut.map_wr_lane_done[m]}))
      $fatal(1,"Unknown spatial map handshake map=%0d",m);
     if(|dut.map_rd_lane_req[m]) begin
      if(!tracked_live[m+1] || participant_tag[m+1]!==dut.context_map[m].tag)
       $fatal(1,"Spatial read has no actually running frame owner map=%0d",m);
      if(m<7) begin
       physical_engine=(m<4)?0:1;
       if(!dut.engine_busy[physical_engine] || dut.engine_owner[physical_engine]!=m)
        $fatal(1,"Spatial read selected the wrong physical engine owner map=%0d",m);
      end
     end
     if(m>0) begin
      if(dut.map_wr_lane_valid[m]!=2'b00 && dut.map_wr_lane_valid[m]!=2'b11)
       $fatal(1,"Residual block split an atomic write pair map=%0d",m);
      if(dut.map_wr_lane_valid[m]==2'b11 && dut.map_wr_lane_ready[m]!=2'b11)
       $fatal(1,"Residual block presented a partial pair handshake map=%0d",m);
      if(dut.map_wr_lane_done[m][0]!==dut.map_wr_lane_done[m][1])
       $fatal(1,"Residual block pair completed on different clocks map=%0d",m);
     end
     for(integer s=0;s<2;s=s+1) begin
      // Completion precedes replacement of the same queue slot on a cycle
      // where the BMG interface accepts the next column.
      if(dut.map_wr_lane_done[m][s]) begin
       if(q_head[m][s]>=q_tail[m][s])
        $fatal(1,"Spatial completion without request map=%0d lane=%0d",m,s);
       slot=q_head[m][s]%4; owner=q_owner[m][s][slot]; bin=q_bin[m][s][slot];
       if(committed[owner][m][bin])
        $fatal(1,"Duplicate completed column frame=%0d map=%0d bin=%0d",owner,m,bin);
       committed[owner][m][bin]=1; commit_columns=commit_columns+1;
       q_head[m][s]=q_head[m][s]+1;
      end
      if(dut.map_wr_lane_valid[m][s] && dut.map_wr_lane_ready[m][s]) begin
       owner=(m==0)?dut.held_tag:dut.context_map[m-1].tag;
       if(!tracked_live[m] || participant_tag[m]!==owner)
        $fatal(1,"Spatial write belongs to a queued/unstarted frame map=%0d",m);
       if(m>0) begin
        physical_engine=(m<=4)?0:1;
        if(!dut.engine_busy[physical_engine] || dut.engine_owner[physical_engine]!=m-1)
         $fatal(1,"Spatial write selected the wrong physical engine owner map=%0d",m);
       end
       bin=dut.map_wr_lane_bin[m][6*s+:6];
       if((bin%2)!=s) $fatal(1,"Wrong spatial lane map=%0d lane=%0d bin=%0d",m,s,bin);
       if(owner<0 || owner>=FRAMES) $fatal(1,"Invalid map owner");
       if(written[owner][m][bin])
        $fatal(1,"Duplicate write frame=%0d map=%0d bin=%0d",owner,m,bin);
       if(q_tail[m][s]-q_head[m][s]>=4) $fatal(1,"Spatial write scoreboard overflow");
       slot=q_tail[m][s]%4; q_owner[m][s][slot]=owner; q_bin[m][s][slot]=bin;
       q_tail[m][s]=q_tail[m][s]+1;
       $fwrite(map_fd,"%0d %0d %0d %0384h\n",owner,m,bin,dut.map_wr_lane_data[m][1536*s+:1536]);
       written[owner][m][bin]=1; columns=columns+1; lane_columns[s]=lane_columns[s]+1;
       for(integer c=0;c<64;c=c+1) begin
        actual=$signed(dut.map_wr_lane_data[m][1536*s+24*c+:24]);
        if(actual!==gold_map[owner][m][c][bin])
         $fatal(1,"LAYER mismatch frame=%0d map=%0d lane=%0d bin=%0d ch=%0d RTL=%0d CPP=%0d cycle=%0d",owner,m,s,bin,c,actual,gold_map[owner][m][c][bin],cycle);
       end
      end
     end
    end
    for(integer j=0;j<8;j=j+1) if(dut.job_done[j]) begin
     if(committed[participant_tag[j]][j]!==64'hffffffffffffffff ||
        written[participant_tag[j]][j]!==64'hffffffffffffffff)
      $fatal(1,"Logical job completed before both spatial maps fully committed participant=%0d",j);
     for(integer s=0;s<2;s=s+1)
      if(q_head[j][s]!=q_tail[j][s]) $fatal(1,"Logical completion with pending BMG writes");
    end
    if(out_valid) begin
     if(out_tag>=FRAMES || out_tag!==received) $fatal(1,"Dropped/reordered output tag=%0d expected=%0d",out_tag,received);
     if(complete_cycle[out_tag]<0) complete_cycle[out_tag]=cycle;
     if(out_h!==gold_h[out_tag] || out_noise!==gold_noise[out_tag] ||
        out_snr!==gold_snr[out_tag][15:0] || out_g!==gold_g[out_tag][15:0]) begin
      $display("SCAL RTL %0d %0d %0d CPP %0d %0d %0d",out_noise,$signed(out_snr),out_g,gold_noise[out_tag],gold_snr[out_tag],gold_g[out_tag]);
      for(integer n=0;n<64;n=n+1) if(out_h[32*n+:32]!==gold_h[out_tag][32*n+:32])
       $display("H mismatch frame=%0d bin=%0d RTL=%h CPP=%h",out_tag,n,out_h[32*n+:32],gold_h[out_tag][32*n+:32]);
      $fatal(1,"Final C++ mismatch frame=%0d",out_tag);
     end
     for(integer m=0;m<8;m=m+1) if(written[out_tag][m]!==64'hffffffffffffffff || committed[out_tag][m]!==64'hffffffffffffffff)
      $fatal(1,"Incomplete map frame=%0d map=%0d",out_tag,m);
     if(out_ready) begin
      for(integer n=0;n<64;n=n+1)
       $fwrite(output_fd,"%0d,%0d,%0d,%0d,%0d,%0d,%0d\n",out_tag,n,$signed(out_h[32*n+16+:16]),$signed(out_h[32*n+:16]),out_noise,$signed(out_snr),out_g);
      $fwrite(latency_fd,"%0d,%0d,%0d,%0d,%0d\n",out_tag,accepted_cycle[out_tag],launch_cycle[out_tag],complete_cycle[out_tag],cycle);
      $display("CF-FRAME-PASS tag=%0d accepted=%0d launched=%0d complete=%0d handshake=%0d",out_tag,accepted_cycle[out_tag],launch_cycle[out_tag],complete_cycle[out_tag],cycle);
      received=received+1;
      if(received==FRAMES) begin
       if(SATURATED && (max_phase0!=4 || max_phase1!=5))
        $fatal(1,"Missing full phase reservation coverage: %0d/%0d",max_phase0,max_phase1);
       if(SATURATED && (max_engine0!=2 || max_engine1!=2 ||
          both_queued_cycles0==0 || both_queued_cycles1==0))
        $fatal(1,"Missing both-physical-engines-busy plus queued-work coverage");
       if(max_start0>2 || max_start1>4 || max_live0>2 || max_live1>4)
        $fatal(1,"Two-engine candidate reported impossible physical concurrency");
       for(integer f=0;f<FRAMES;f=f+1) for(integer j=0;j<9;j=j+1)
        if(admit_count[f][j]!=1 || start_count[f][j]!=1 || done_count[f][j]!=1)
         $fatal(1,"Missing unique logical lifecycle frame=%0d participant=%0d",f,j);
       if(total_admitted!=FRAMES*9 || total_started!=FRAMES*9 || total_completed!=FRAMES*9)
        $fatal(1,"Incorrect grouped logical lifecycle totals");
       if(deep_reset_engines!=2 || deep_reset_queued<1 || reset_check_cycles<1)
        $fatal(1,"Queued/running grouped reset cancellation was not exercised");
       $display("CF-GROUPED-OVERLAP-PASS epoch=1 admitted=%0d/%0d queued=%0d/%0d starts=%0d/%0d running=%0d/%0d engines=%0d/%0d both_busy_queued_cycles=%0d/%0d writes=%0d/%0d",
        max_phase0,max_phase1,max_queued0,max_queued1,max_start0,max_start1,
        max_live0,max_live1,max_engine0,max_engine1,both_queued_cycles0,both_queued_cycles1,max_writes0,max_writes1);
       $display("CF-GROUPED-JOBS-PASS frames=%0d admitted=%0d started=%0d completed=%0d owners=4/3",
        FRAMES,total_admitted,total_started,total_completed);
       $display("CF-GROUPED-RESET-PASS running_engines=%0d queued=%0d cancelled_queued=%0d stale_events=0 reset_checked_cycles=%0d",
        deep_reset_engines,deep_reset_queued,deep_reset_queued,reset_check_cycles);
       $fclose(overlap_fd);
       if(columns!=FRAMES*8*64 || commit_columns!=columns ||
          lane_columns[0]!=columns/2 || lane_columns[1]!=columns/2)
        $fatal(1,"Incorrect accepted/completed spatial column counts");
       $display("CF-SPATIAL-PASS lanes=2 columns=%0d committed=%0d lane0=%0d lane1=%0d",
        columns,commit_columns,lane_columns[0],lane_columns[1]);
       $display("CF-PIPELINE-PASS frames=%0d checked_elements=%0d phase_reservations0=%0d phase1=%0d reset_flush=PASS backpressure=PASS cycles=%0d",FRAMES,columns*64,max_phase0,max_phase1,cycle);
       $fclose(output_fd); $fclose(latency_fd); $fclose(map_fd); $finish;
      end
     end
    end
   end
  end
 end
endmodule
