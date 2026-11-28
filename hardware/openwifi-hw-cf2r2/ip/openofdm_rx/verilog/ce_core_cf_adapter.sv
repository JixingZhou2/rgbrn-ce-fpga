// SPDX-License-Identifier: Apache-2.0
`timescale 1ns/1ps
`include "ce_core_rtl_defs.vh"
// Receiver-domain compatibility adapter for the channel-first accelerator.
// clk=100 MHz, ce_clk=200 MHz. All multi-bit crossings use vendor async FIFOs.
// start is accepted only when idle and both FIFO reset sequences have drained.
// The receiver consumes early LS at +67..130 and final lit H at +1711+bin;
// done is consumed at +1775. A missed deadline is an explicit protocol fault.
module ce_core_cf_adapter #(
 parameter integer MODE=2,
 parameter integer BANKS[0:14]='{64,4,64,4,64,4,64,4,64,4,64,4,64,4,64}
)(
 input wire clk,rst,start,ce_clk,ce_reset,
 output logic [5:0] y_raddr,
 input wire [31:0] y1_rdata,y2_rdata,
 output logic h_we,
 output logic [5:0] h_waddr,
 output logic [31:0] h_wdata,
 output logic done,
 output logic [31:0] noise_est,
 output logic noise_est_stb,
 output logic [15:0] snr_hat_q4,g_q15,
 output logic [31:0] call_cnt,
 output logic protocol_error
);
 // This implementation provides the fixed-point network only. Keep the
 // constant guard visible to synthesis as well as simulation; MODE is not
 // a hardware algorithm selector and is not the C++ reference mode.
 initial begin : validate_fixed_mode
  if(MODE!==2)
   $fatal(1,"ce_core_cf_adapter: unsupported MODE=%0d; only MODE=2 (fixed-point network) is supported",MODE);
 end
 localparam [63:0] TONE_MASK=`CE_TONE_MASK, LTS_NEG=`CE_LTS_NEG;
 // Packet reset is a receiver-clock request. Sampling here prevents a
 // sub-cycle watchdog/decode glitch from becoming an asynchronous cancel.
 // Keep global reset asynchronous, including pulses between receiver edges.
 logic packet_reset_rx=1'b0;
 always_ff @(posedge clk) packet_reset_rx<=rst;
 wire reset_any=packet_reset_rx|ce_reset;
 (* ASYNC_REG="TRUE" *) logic [2:0] rx_reset_pipe=3'b111, ce_reset_pipe=3'b111;
 always_ff @(posedge clk or posedge reset_any)
  if(reset_any) rx_reset_pipe<=3'b111; else rx_reset_pipe<={rx_reset_pipe[1:0],1'b0};
 always_ff @(posedge ce_clk or posedge reset_any)
  if(reset_any) ce_reset_pipe<=3'b111; else ce_reset_pipe<={ce_reset_pipe[1:0],1'b0};
 wire rx_reset=rx_reset_pipe[2], fast_reset=ce_reset_pipe[2];
 // XPM rst is synchronous to its write clock. The async-assert synchronizers
 // first catch even short packet resets, then these local flops drive XPM.
 logic fifo_rx_reset=1'b1,fifo_ce_reset=1'b1;
 always_ff @(posedge clk) fifo_rx_reset<=rx_reset;
 always_ff @(posedge ce_clk) fifo_ce_reset<=fast_reset;
 (* ASYNC_REG="TRUE" *) logic [1:0] global_reset_rx=2'b11;
 always_ff @(posedge clk or posedge ce_reset)
  if(ce_reset) global_reset_rx<=2'b11;
  else global_reset_rx<={global_reset_rx[0],1'b0};

 logic busy;
 logic [11:0] age;
 // Per-packet resets flush the FIFOs and accelerator, but do not reuse a tag.
 // A global ce_reset clears tags together with all crossing state.
 logic [31:0] next_tag=0,job_tag;
 always_ff @(posedge clk)
  if(global_reset_rx[1]) next_tag<=0;
  else if(start&&!busy&&!rx_reset&&!rst) next_tag<=next_tag+1;
 logic [31:0] hls[0:63],hout[0:63];
 wire [5:0] load_bin=age[5:0]-6'd1;
 wire signed [16:0] yi1={y1_rdata[31],y1_rdata[31:16]}, yq1={y1_rdata[15],y1_rdata[15:0]};
 wire signed [16:0] yi2={y2_rdata[31],y2_rdata[31:16]}, yq2={y2_rdata[15],y2_rdata[15:0]};
 wire signed [17:0] ls_i=LTS_NEG[load_bin] ? -($signed(yi1)+$signed(yi2)) : ($signed(yi1)+$signed(yi2));
 wire signed [17:0] ls_q=LTS_NEG[load_bin] ? -($signed(yq1)+$signed(yq2)) : ($signed(yq1)+$signed(yq2));
 function automatic signed [15:0] half_even(input signed [17:0] v);
  reg signed [17:0] q;
  begin q=v>>>1; if(v[0]&&q[0]) q=q+1;
   half_even=q>32767 ? 16'sd32767 : q< -32768 ? -16'sd32768 : q[15:0]; end
 endfunction
 wire [31:0] ls_word=TONE_MASK[load_bin] ? {half_even(ls_i),half_even(ls_q)} : 32'b0;

 wire in_full,in_empty,in_wr_busy,in_rd_busy;
 wire [96:0] in_dout;
 wire input_slot=busy&&age>=1&&age<=64;
 wire in_push=input_slot&&!in_full&&!in_wr_busy&&!rx_reset&&!fifo_rx_reset&&!rst;
 wire stream_in_ready;
 wire out_full,out_empty,out_wr_busy,out_rd_busy;
 // Keep the entire fast-domain frame state clear while either crossing is
 // still flushing. This also cancels any FWFT word visible during reset skew.
 wire core_reset=fast_reset||in_rd_busy||out_wr_busy;
 wire stream_in_valid=!in_empty&&!in_rd_busy&&!core_reset;
 wire in_pop=stream_in_valid&&stream_in_ready;
 xpm_fifo_async #(.FIFO_MEMORY_TYPE("block"),.FIFO_WRITE_DEPTH(128),
  .WRITE_DATA_WIDTH(97),.READ_DATA_WIDTH(97),.READ_MODE("fwft"),.FIFO_READ_LATENCY(0),
  .CDC_SYNC_STAGES(2),.WR_DATA_COUNT_WIDTH(8),.RD_DATA_COUNT_WIDTH(8),
  .USE_ADV_FEATURES("0000"),.SIM_ASSERT_CHK(1)) u_input_fifo (
  .rst(fifo_rx_reset),.wr_clk(clk),.rd_clk(ce_clk),.din({job_tag,age==64,y1_rdata,y2_rdata}),
  .wr_en(in_push),.full(in_full),.wr_rst_busy(in_wr_busy),
  .rd_en(in_pop),.dout(in_dout),.empty(in_empty),.rd_rst_busy(in_rd_busy),
  .sleep(1'b0),.injectsbiterr(1'b0),.injectdbiterr(1'b0),
  .prog_full(),.wr_data_count(),.overflow(),.almost_full(),.wr_ack(),
  .prog_empty(),.rd_data_count(),.underflow(),.almost_empty(),.data_valid(),.sbiterr(),.dbiterr());

 wire stream_out_valid,stream_out_ready,stream_out_last,stream_error;
 wire [31:0] stream_h,stream_tag,stream_noise;
 wire [15:0] stream_snr,stream_g;
 // Optional board synthesis reuse of the verified B64/M4 standalone netlist.
 // Simulation always elaborates the real parameterized RTL below.
`ifdef SYNTHESIS
 `ifdef CF_USE_SYNTH_DCP
 cf_profile_top u_stream (
 `else
 ce_cf_stream #(.BANKS(BANKS)) u_stream (
 `endif
`else
 ce_cf_stream #(.BANKS(BANKS)) u_stream (
`endif
  .clk(ce_clk),.rst(core_reset),.in_valid(stream_in_valid),.in_ready(stream_in_ready),
  .in_y1(in_dout[63:32]),.in_y2(in_dout[31:0]),.in_last(in_dout[64]),.in_tag(in_dout[96:65]),
  .input_protocol_error(stream_error),.out_valid(stream_out_valid),.out_ready(stream_out_ready),
  .out_h(stream_h),.out_last(stream_out_last),.out_tag(stream_tag),
  .out_noise(stream_noise),.out_snr(stream_snr),.out_g(stream_g));
 wire [128:0] out_dout;
 logic [6:0] result_count;
 logic result_ready;
 wire rx_return_valid=!out_empty&&!out_rd_busy&&!rx_reset;
 wire rx_return_take=rx_return_valid&&busy&&result_count<64;
 assign stream_out_ready=!out_full&&!out_wr_busy&&!core_reset&&!fifo_ce_reset;
 xpm_fifo_async #(.FIFO_MEMORY_TYPE("block"),.FIFO_WRITE_DEPTH(128),
  .WRITE_DATA_WIDTH(129),.READ_DATA_WIDTH(129),.READ_MODE("fwft"),.FIFO_READ_LATENCY(0),
  .CDC_SYNC_STAGES(2),.WR_DATA_COUNT_WIDTH(8),.RD_DATA_COUNT_WIDTH(8),
  .USE_ADV_FEATURES("0000"),.SIM_ASSERT_CHK(1)) u_output_fifo (
  .rst(fifo_ce_reset),.wr_clk(ce_clk),.rd_clk(clk),
  .din({stream_tag,stream_out_last,stream_noise,stream_snr,stream_g,stream_h}),
  .wr_en(stream_out_valid&&stream_out_ready),.full(out_full),.wr_rst_busy(out_wr_busy),
  .rd_en(rx_return_take),.dout(out_dout),.empty(out_empty),.rd_rst_busy(out_rd_busy),
  .sleep(1'b0),.injectsbiterr(1'b0),.injectdbiterr(1'b0),
  .prog_full(),.wr_data_count(),.overflow(),.almost_full(),.wr_ack(),
  .prog_empty(),.rd_data_count(),.underflow(),.almost_empty(),.data_valid(),.sbiterr(),.dbiterr());
 wire [31:0] return_tag=out_dout[128:97],return_noise=out_dout[95:64];
 wire return_last=out_dout[96];
 wire [15:0] return_snr=out_dout[63:48],return_g=out_dout[47:32];
 wire [31:0] return_h=out_dout[31:0];
 wire [5:0] late_bin=age-12'd1709;
 (* ASYNC_REG="TRUE" *) logic [1:0] stream_error_rx;
 always_ff @(posedge clk)
  if(rx_reset) stream_error_rx<=0; else stream_error_rx<={stream_error_rx[0],stream_error};

 always_ff @(posedge clk) begin
  if(rx_reset||rst) begin
   busy<=0;age<=0;job_tag<=0;y_raddr<=0;h_we<=0;h_waddr<=0;h_wdata<=0;done<=0;
   noise_est<=0;noise_est_stb<=0;snr_hat_q4<=0;g_q15<=0;call_cnt<=0;
   result_count<=0;result_ready<=0;protocol_error<=0;
  end else begin
   h_we<=0;done<=0;noise_est_stb<=0;
   if(stream_error_rx[1]) protocol_error<=1;
   if(start) begin
    if(busy||in_wr_busy||out_rd_busy||!out_empty) protocol_error<=1;
    else begin busy<=1;age<=0;y_raddr<=0;job_tag<=next_tag;result_count<=0;result_ready<=0;end
   end
   if(busy) begin
    age<=age+1;
    if(age<63) y_raddr<=y_raddr+1'b1;
    if(input_slot) begin
     hls[load_bin]<=ls_word;
     if(!in_push) protocol_error<=1;
    end
    if(age>=65&&age<=128) begin
     h_we<=1;h_waddr<=age-65;h_wdata<=hls[age-65];
    end
    if(rx_return_take) begin
     if(return_tag!=job_tag||return_last!=(result_count==63)) protocol_error<=1;
     hout[result_count[5:0]]<=return_h;
     result_count<=result_count+1'b1;
     if(result_count==0) begin
      noise_est<=return_noise;snr_hat_q4<=return_snr;g_q15<=return_g;noise_est_stb<=1;
     end else if({return_noise,return_snr,return_g}!={noise_est,snr_hat_q4,g_q15}) protocol_error<=1;
     if(result_count==63) result_ready<=1;
    end
    if(age==1708&&!result_ready) protocol_error<=1;
    if(age>=1709&&age<=1772&&result_ready&&!protocol_error&&TONE_MASK[late_bin]) begin
     h_we<=1;h_waddr<=late_bin;h_wdata<=hout[late_bin];
    end
    if(age==1773) begin
     done<=result_ready&&!protocol_error;busy<=0;call_cnt<=call_cnt+1;
    end
   end
  end
 end

`ifndef SYNTHESIS
 import "DPI-C" function int ce_core_run_dpi(input int y1_i[64],y1_q[64],y2_i[64],y2_q[64],
  output int h_i[64],h_q[64],output int ne,snr,g,input int mode);
 import "DPI-C" function longint unsigned ce_param_word_dpi(input int kind,addr);
 int check_y1i[64],check_y1q[64],check_y2i[64],check_y2q[64],check_hi[64],check_hq[64];
 int check_ne,check_snr,check_g,check_rc;
 logic [63:0] check_params[0:2687];
 integer check_fd,check_cycle=0,check_start=0,check_runs=0,check_ready_cycle=0;
 task automatic check_parameter(input string filename,input integer kind,count);
  $readmemh(filename,check_params,0,count-1);
  for(integer p=0;p<count;p=p+1)
   if(check_params[p]!==ce_param_word_dpi(kind,p)) $fatal(1,"CF-RX parameter mismatch kind=%0d addr=%0d",kind,p);
 endtask
 initial begin
  check_fd=$fopen("cf_rx_xcheck.txt","w");
  if(!check_fd) $fatal(1,"Cannot open cf_rx_xcheck.txt");
  check_parameter({`CE_PARAM_DIR,"bnn_weights.mem"},0,2688);
  check_parameter({`CE_PARAM_DIR,"bnn_rsign.mem"},1,896);
  check_parameter({`CE_PARAM_DIR,"bnn_rprelu.mem"},2,896);
  check_parameter({`CE_PARAM_DIR,"bnn_affine.mem"},3,960);
  check_parameter({`CE_PARAM_DIR,"bnn_fp_layers.mem"},4,2008);
  check_parameter({`CE_PARAM_DIR,"bnn_snr.mem"},5,128);
  $fwrite(check_fd,"CF-RX-PARAM-PASS words=7576\n");$fflush(check_fd);
  $display("CF-RX-PARAM-PASS words=7576");
 end
 always @(posedge clk) begin
  check_cycle=check_cycle+1;
  if(!rx_reset) begin
   if(start&&!busy) begin check_start=check_cycle;check_ready_cycle=0;end
   if(protocol_error) $fatal(1,"CF-RX protocol/deadline error age=%0d result_count=%0d",age,result_count);
   if(busy&&input_slot) begin
    check_y1i[load_bin]=$signed(y1_rdata[31:16]);check_y1q[load_bin]=$signed(y1_rdata[15:0]);
    check_y2i[load_bin]=$signed(y2_rdata[31:16]);check_y2q[load_bin]=$signed(y2_rdata[15:0]);
    if(age==64) begin
     check_rc=ce_core_run_dpi(check_y1i,check_y1q,check_y2i,check_y2q,check_hi,check_hq,check_ne,check_snr,check_g,2);
     if(check_rc!=0) $fatal(1,"CF-RX C++ reference failed rc=%0d",check_rc);
    end
   end
   if(rx_return_take) begin
    if(return_tag!==job_tag||return_last!==(result_count==63)||
       return_h!=={check_hi[result_count][15:0],check_hq[result_count][15:0]}||
       return_noise!==check_ne||return_snr!==check_snr[15:0]||return_g!==check_g[15:0])
     $fatal(1,"CF-RX result mismatch tag=%0d bin=%0d H=%h expected=%h",return_tag,result_count,return_h,{check_hi[result_count][15:0],check_hq[result_count][15:0]});
    if(result_count==63) check_ready_cycle=check_cycle-check_start;
   end
   if(done) begin
    if(check_cycle-check_start!=1775||result_count!=64||!result_ready) $fatal(1,"CF-RX incomplete or off-slot done");
    check_runs=check_runs+1;
    $fwrite(check_fd,"CF-RX-PASS packet=%0d tag=%0d h_words=64 scalars=3 ready_cycle=%0d done_cycle=%0d snr=%0d g=%0d noise=%0d\n",check_runs,job_tag,check_ready_cycle,check_cycle-check_start,$signed(snr_hat_q4),g_q15,noise_est);
    $fflush(check_fd);
    $display("CF-RX-PASS run=%0d tag=%0d ready=%0d done=%0d",check_runs,job_tag,check_ready_cycle,check_cycle-check_start);
   end
  end
 end
`endif
endmodule
