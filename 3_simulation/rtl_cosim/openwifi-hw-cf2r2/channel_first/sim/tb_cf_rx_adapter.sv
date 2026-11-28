`timescale 1ns/1ps
`include "cf_test_config.vh"

// The monitor samples before nonblocking updates, exactly as chan_est's
// synchronous H RAM does. The edge accepting start is receiver cycle zero.
module tb_cf_rx_adapter #(
    parameter integer BANKS[0:14]='{64,4,64,4,64,4,64,4,64,4,64,4,64,4,64},
    parameter integer FRAMES=20,
    parameter integer CE_MHZ=200,
    parameter integer CE_PHASE_PS=1250
);
    import "DPI-C" function int ce_core_run_dpi(
        input int y1_i[64],y1_q[64],y2_i[64],y2_q[64],
        output int h_i[64],h_q[64],output int noise_est,snr_hat_q4,g_q15,input int mode);
    import "DPI-C" function longint unsigned ce_param_word_dpi(input int kind,addr);

    logic clk=0,ce_clk=0,rst=1,ce_reset=1,start=0;
    always #5 clk=~clk;
    // A nonzero phase prevents coincident edges from masking a CDC error.
    initial begin
        if (CE_MHZ!=200 && CE_MHZ!=225 && CE_MHZ!=250)
            $fatal(1,"ADAPTER CE_MHZ must be 200, 225, or 250");
        if (CE_PHASE_PS<0 || CE_PHASE_PS>=1000000/CE_MHZ)
            $fatal(1,"ADAPTER CE_PHASE_PS must lie within one CE period");
        $display("CF-RX-ADAPTER-CLOCK ce_mhz=%0d phase_ps=%0d",CE_MHZ,CE_PHASE_PS);
        #(CE_PHASE_PS/1000.0);
        forever #(500.0/CE_MHZ) ce_clk=~ce_clk;
    end
    wire [5:0] y_raddr,h_waddr;
    logic [31:0] y1_rdata=0,y2_rdata=0;
    wire h_we,done,noise_est_stb,protocol_error;
    wire [31:0] h_wdata,noise_est,call_cnt;
    wire [15:0] snr_hat_q4,g_q15;
    ce_core_cf_adapter #(.BANKS(BANKS),.MODE(2)) dut(.*);

    localparam logic [63:0] TONE_MASK=`CE_TONE_MASK;
    logic [31:0] inputs[0:FRAMES*128-1];
    logic [63:0] params[0:2687];
    logic [2047:0] gold_h[0:FRAMES-1],gold_ls[0:FRAMES-1];
    integer gold_noise[0:FRAMES-1],gold_snr[0:FRAMES-1],gold_g[0:FRAMES-1];
    integer yi[64],yq[64],zi[64],zq[64],hi[64],hq[64],rc,unused_noise,unused_snr,unused_g;
    integer source_frame=0,rx_cycle=0,start_cycle=0,age=0;
    integer ls_words=0,nn_words=0,scalar_strobes=0;
    integer completed=0,epoch_completed=0,reset_cases=0,output_fd,latency_fd;
    integer total_ls=0,total_nn=0,return_cycle=0;
    logic active=0,frame_complete=0;
    logic [63:0] ls_seen=0,nn_seen=0;
    logic [2047:0] actual_h=0;

    // One-cycle synchronous Y RAM, matching the real receiver capture RAM.
    always @(posedge clk) begin
        y1_rdata<=inputs[source_frame*128+y_raddr];
        y2_rdata<=inputs[source_frame*128+64+y_raddr];
    end

    task automatic parameters_equal(input string filename,input integer kind,count);
        $readmemh(filename,params,0,count-1);
        for(integer p=0;p<count;p=p+1)
            if(params[p]!==ce_param_word_dpi(kind,p))
                $fatal(1,"ADAPTER parameter mismatch kind=%0d addr=%0d",kind,p);
    endtask

    task automatic reset_adapter(input bit global_reset=0,input bit async_short=0);
        logic [31:0] saved_next_tag;
        @(negedge clk);start=0;active=0;saved_next_tag=dut.next_tag;
        // Real packet reset is only one 100 MHz receiver cycle. Global reset
        // is longer at startup; the adapter stretches/synchronizes deassertion.
        if(async_short) begin
            // Entire pulse falls between receiver clock edges.
            if(!global_reset) $fatal(1,"ADAPTER short cancellation must be global reset");
            #1;rst=0;ce_reset=1;#2;ce_reset=0;
            @(negedge clk);
        end else begin
            rst=1;ce_reset=global_reset;
            if(global_reset) repeat(20) @(negedge clk);
            else @(negedge clk);
            rst=0;ce_reset=0;
        end
        epoch_completed=0;
        repeat(48) @(negedge clk);
        if(call_cnt!==0) $fatal(1,"ADAPTER call count not cleared by reset");
        if(global_reset && dut.next_tag!==0)
            $fatal(1,"ADAPTER global reset did not clear the next transaction tag");
        if(!global_reset && dut.next_tag!==saved_next_tag)
            $fatal(1,"ADAPTER packet reset reused a prior transaction tag");
    endtask

    task automatic begin_frame(input integer f);
        @(negedge clk);
        source_frame=f;active=1;frame_complete=0;
        ls_words=0;nn_words=0;scalar_strobes=0;ls_seen=0;nn_seen=0;actual_h=0;
        start_cycle=rx_cycle+1;start=1;
        @(negedge clk);start=0;
    endtask


    integer ignored_packet_glitches=0;
    logic glitch_watch=0;
    wire [16:0] reset_observation={dut.packet_reset_rx,dut.rx_reset_pipe,
        dut.ce_reset_pipe,dut.fifo_rx_reset,dut.fifo_ce_reset,dut.global_reset_rx,
        dut.in_wr_busy,dut.in_rd_busy,dut.out_wr_busy,dut.out_rd_busy,
        dut.core_reset,dut.reset_any};
    always @(reset_observation) begin
        if(glitch_watch && reset_observation!==17'b0)
            $fatal(1,"ADAPTER ignored packet pulse reached reset/FIFO state: %h",reset_observation);
    end

    task automatic ignored_packet_pulse(input integer phase);
        logic [31:0] saved_tag,saved_next_tag;
        integer pulse_age;
        if(phase==0) begin
            repeat(20) @(negedge clk);
            if(dut.busy!==1'b1 || dut.input_slot!==1'b1)
                $fatal(1,"ADAPTER packet-glitch case missed input capture");
        end else if(phase==1) begin
            repeat(300) @(negedge clk);
            if(dut.busy!==1'b1 || dut.input_slot!==1'b0 || dut.result_count!=0 ||
               (dut.u_stream.u_accelerator.active==0 &&
                dut.u_stream.u_accelerator.map_valid==0 && !dut.u_stream.u_accelerator.pending))
                $fatal(1,"ADAPTER packet-glitch case missed core computation");
        end else if(phase==2) begin
            do @(posedge clk); while(!dut.rx_return_take);
            repeat(8) @(negedge clk);
            if(dut.result_count==0 || dut.result_count>=64 || rx_cycle-start_cycle>=1711)
                $fatal(1,"ADAPTER packet-glitch case missed partial return");
        end else $fatal(1,"ADAPTER unsupported packet-glitch phase");
        // We enter on a falling RX edge. The pulse is wholly between rising
        // RX edges, while CE clocks continue and may sample within the pulse.
        if(reset_observation!==17'b0 || active!==1'b1 || dut.busy!==1'b1)
            $fatal(1,"ADAPTER packet-glitch precondition failed");
        saved_tag=dut.job_tag;saved_next_tag=dut.next_tag;
        pulse_age=rx_cycle-start_cycle;glitch_watch=1;
        #1;rst=1;#2;rst=0;
        repeat(5) @(negedge clk);
        if(reset_observation!==17'b0 || active!==1'b1 || dut.busy!==1'b1 ||
           dut.job_tag!==saved_tag || dut.next_tag!==saved_next_tag)
            $fatal(1,"ADAPTER packet glitch cancelled or retagged the transaction");
        glitch_watch=0;ignored_packet_glitches=ignored_packet_glitches+1;
        $display("CF-RX-ADAPTER-GLITCH-PASS phase=%0d source_frame=%0d age=%0d pulse_ns=2 tag=%0d next_tag=%0d",phase,source_frame,pulse_age,saved_tag,saved_next_tag);
    endtask

    task automatic complete_frame(input integer f,input integer glitch_phase=-1);
        begin_frame(f);
        if(glitch_phase>=0) ignored_packet_pulse(glitch_phase);
        wait(frame_complete);
        @(negedge clk);active=0;
        if(call_cnt!==epoch_completed)
            $fatal(1,"ADAPTER completion count actual=%0d expected=%0d",call_cnt,epoch_completed);
        repeat(16) @(negedge clk);
    endtask

    initial begin
        parameters_equal({`CE_PARAM_DIR,"bnn_weights.mem"},0,2688);
        parameters_equal({`CE_PARAM_DIR,"bnn_rsign.mem"},1,896);
        parameters_equal({`CE_PARAM_DIR,"bnn_rprelu.mem"},2,896);
        parameters_equal({`CE_PARAM_DIR,"bnn_affine.mem"},3,960);
        parameters_equal({`CE_PARAM_DIR,"bnn_fp_layers.mem"},4,2008);
        parameters_equal({`CE_PARAM_DIR,"bnn_snr.mem"},5,128);
        $readmemh(`CF_INPUT_FILE,inputs);
        for(integer f=0;f<FRAMES;f=f+1) begin
            for(integer n=0;n<64;n=n+1) begin
                yi[n]=$signed(inputs[f*128+n][31:16]);yq[n]=$signed(inputs[f*128+n][15:0]);
                zi[n]=$signed(inputs[f*128+64+n][31:16]);zq[n]=$signed(inputs[f*128+64+n][15:0]);
            end
            rc=ce_core_run_dpi(yi,yq,zi,zq,hi,hq,unused_noise,unused_snr,unused_g,0);
            if(rc!=0) $fatal(1,"ADAPTER C++ LS inference failed");
            for(integer n=0;n<64;n=n+1) gold_ls[f][32*n+:32]={hi[n][15:0],hq[n][15:0]};
            rc=ce_core_run_dpi(yi,yq,zi,zq,hi,hq,gold_noise[f],gold_snr[f],gold_g[f],2);
            if(rc!=0) $fatal(1,"ADAPTER C++ network inference failed");
            for(integer n=0;n<64;n=n+1) gold_h[f][32*n+:32]={hi[n][15:0],hq[n][15:0]};
        end
        output_fd=$fopen(`CF_OUTPUT_FILE,"w");
        latency_fd=$fopen(`CF_LATENCY_FILE,"w");
        if(!output_fd || !latency_fd) $fatal(1,"ADAPTER cannot open output files");
        $fwrite(output_fd,"transaction,source_frame,bin,h_i,h_q,noise,snr_q4,g_q15\n");
        $fwrite(latency_fd,"transaction,source_frame,ls_first,ls_last,nn_first,nn_last,done\n");
        reset_adapter(1);

        // Cancellation during Y capture / input FIFO loading.
        begin_frame(0);repeat(20) @(negedge clk);
        if(!dut.busy || !dut.input_slot) $fatal(1,"ADAPTER load cancellation missed input capture");
        $display("CF-RX-ADAPTER-CANCEL phase=input_capture age=%0d rst_ns=10",rx_cycle-start_cycle);
        reset_adapter();
        repeat(1800) @(negedge clk);reset_cases=reset_cases+1;
        complete_frame(1);

        // Cancellation after the input frame was accepted by the CE core.
        begin_frame(2);repeat(300) @(negedge clk);
        if(!dut.busy || dut.input_slot || dut.result_count!=0 ||
           (dut.u_stream.u_accelerator.active==0 && dut.u_stream.u_accelerator.map_valid==0 && !dut.u_stream.u_accelerator.pending))
            $fatal(1,"ADAPTER compute cancellation missed active core work");
        $display("CF-RX-ADAPTER-CANCEL phase=core_compute age=%0d rst_ns=10 active=%h",rx_cycle-start_cycle,dut.u_stream.u_accelerator.active);
        reset_adapter();
        repeat(1800) @(negedge clk);reset_cases=reset_cases+1;
        complete_frame(3);

        // Cancel while a result is crossing the return FIFO, before the fixed
        // late-H write window. The adapter exposes no additional debug ports.
        begin_frame(4);
        do @(posedge clk); while(!dut.rx_return_take);
        repeat(8) @(negedge clk);
        return_cycle=rx_cycle-start_cycle;
        if(return_cycle<131 || return_cycle>=1711 || dut.result_count==0 || dut.result_count>=64)
            $fatal(1,"ADAPTER return cancellation outside transfer phase: %0d",return_cycle);
        $display("CF-RX-ADAPTER-CANCEL phase=return_fifo age=%0d global_rst_ns=2 result_count=%0d",return_cycle,dut.result_count);
        reset_adapter(1,1);repeat(1800) @(negedge clk);reset_cases=reset_cases+1;
        complete_frame(5);

        for(integer f=0;f<FRAMES;f=f+1) complete_frame(f,f<3 ? f : -1);
        repeat(1800) @(negedge clk);
        if(completed!=FRAMES+3 || reset_cases!=3 || ignored_packet_glitches!=3)
            $fatal(1,"ADAPTER missing completed/reset cases");
        $display("CF-RX-ADAPTER-PASS frames=%0d completed=%0d ls_words=%0d final_words=%0d parameters=7576 reset_cases=%0d return_reset_cycle=%0d cycles=%0d",FRAMES,completed,total_ls,total_nn,reset_cases,return_cycle,rx_cycle);
        $display("CF-RX-ADAPTER-RESET-CONTRACT-PASS packet_cancel_10ns=2 global_cancel_2ns=1 ignored_packet_2ns=%0d",ignored_packet_glitches);
        $fclose(output_fd);$fclose(latency_fd);$finish;
    end

    always @(posedge clk) begin
        rx_cycle=rx_cycle+1;
        if(rx_cycle>(FRAMES+3)*3000+20000) $fatal(1,"CF-RX-ADAPTER-TIMEOUT");
        if(!rst) begin
            if(protocol_error) $fatal(1,"ADAPTER protocol_error at cycle=%0d",rx_cycle);
            if(!active) begin
                if(h_we || done || noise_est_stb)
                    $fatal(1,"ADAPTER stale output while idle/reset-cancelled at cycle=%0d",rx_cycle);
            end else begin
                age=rx_cycle-start_cycle;
                if(h_we) begin
                    actual_h[32*h_waddr+:32]=h_wdata;
                    if(age>=67 && age<=130) begin
                        if(h_waddr!==age-67 || ls_seen[h_waddr] ||
                           h_wdata!==gold_ls[source_frame][32*h_waddr+:32])
                            $fatal(1,"ADAPTER LS mismatch frame=%0d age=%0d bin=%0d H=%h expected=%h",source_frame,age,h_waddr,h_wdata,gold_ls[source_frame][32*h_waddr+:32]);
                        ls_seen[h_waddr]=1;ls_words=ls_words+1;
                    end else if(age>=1711 && age<=1774) begin
                        if(h_waddr!==age-1711 || !TONE_MASK[h_waddr] || nn_seen[h_waddr] ||
                           h_wdata!==gold_h[source_frame][32*h_waddr+:32])
                            $fatal(1,"ADAPTER final H mismatch frame=%0d age=%0d bin=%0d H=%h expected=%h",source_frame,age,h_waddr,h_wdata,gold_h[source_frame][32*h_waddr+:32]);
                        nn_seen[h_waddr]=1;nn_words=nn_words+1;
                    end else $fatal(1,"ADAPTER write outside allowed slot age=%0d bin=%0d",age,h_waddr);
                end
                if(noise_est_stb) begin
                    if(noise_est!==gold_noise[source_frame] || snr_hat_q4!==gold_snr[source_frame][15:0] || g_q15!==gold_g[source_frame][15:0])
                        $fatal(1,"ADAPTER scalar mismatch frame=%0d age=%0d noise=%h/%h snr=%h/%h g=%h/%h",source_frame,age,noise_est,gold_noise[source_frame],snr_hat_q4,gold_snr[source_frame][15:0],g_q15,gold_g[source_frame][15:0]);
                    scalar_strobes=scalar_strobes+1;
                end
                if(done) begin
                    if(frame_complete || age!=1775 || ls_words!=64 || nn_words!=52 ||
                       ls_seen!==64'hffffffffffffffff || nn_seen!==TONE_MASK || scalar_strobes!=1)
                        $fatal(1,"ADAPTER schedule mismatch frame=%0d age=%0d ls=%0d nn=%0d scalar=%0d",source_frame,age,ls_words,nn_words,scalar_strobes);
                    if(actual_h!==gold_h[source_frame] || noise_est!==gold_noise[source_frame] ||
                       snr_hat_q4!==gold_snr[source_frame][15:0] || g_q15!==gold_g[source_frame][15:0])
                        $fatal(1,"ADAPTER final RAM/scalars changed before done");
                    for(integer n=0;n<64;n=n+1)
                        $fwrite(output_fd,"%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d\n",completed,source_frame,n,$signed(actual_h[32*n+16+:16]),$signed(actual_h[32*n+:16]),noise_est,$signed(snr_hat_q4),g_q15);
                    $fwrite(latency_fd,"%0d,%0d,67,130,1712,1774,1775\n",completed,source_frame);
                    $display("CF-RX-ADAPTER-FRAME-PASS transaction=%0d source_frame=%0d age=%0d",completed,source_frame,age);
                    completed=completed+1;epoch_completed=epoch_completed+1;
                    total_ls=total_ls+ls_words;total_nn=total_nn+nn_words;frame_complete=1;
                end
            end
        end
    end
endmodule
