`timescale 1ns/1ps
`include "cf_test_config.vh"
module tb_cf_stream #(
    parameter integer SPATIAL_LANES=2,
    parameter integer ENGINE_PE[0:1]='{64,64},
    parameter integer BANKS[0:14]='{64,4,64,4,64,4,64,4,64,4,64,4,64,4,64}, FRAMES=12,
    parameter longint unsigned MAX_CYCLES=64'd200000*FRAMES+100000
);
    import "DPI-C" function int ce_core_run_dpi(input int y1_i[64],y1_q[64],y2_i[64],y2_q[64],
        output int h_i[64],h_q[64],output int noise_est,snr_hat_q4,g_q15,input int mode);
    import "DPI-C" function longint unsigned ce_param_word_dpi(input int kind,addr);
    logic clk=0,rst=1;
    always #2.5 clk=~clk;
    logic in_valid=0,in_last=0,out_ready=0;
    logic [31:0] in_y1=0,in_y2=0,in_tag=0;
    wire in_ready,out_valid,out_last,input_protocol_error;
    wire [31:0] out_h,out_tag,out_noise;
    wire [15:0] out_snr,out_g;
    ce_cf_stream #(.SPATIAL_LANES(SPATIAL_LANES),.ENGINE_PE(ENGINE_PE),.BANKS(BANKS)) dut(.*);
    logic [31:0] inputs[0:FRAMES*128-1];
    logic [63:0] params[0:2687];
    logic [2047:0] gold_h[0:FRAMES-1];
    integer gold_noise[0:FRAMES-1],gold_snr[0:FRAMES-1],gold_g[0:FRAMES-1];
    int yi[64],yq[64],zi[64],zq[64],hi[64],hq[64],rc;
    integer cycle=0,admitted=0,received=0,output_bin=0,output_fd;
    integer stall_remaining=0,backpressure_cycles=0,input_backpressure_cycles=0;
    logic epoch=0,finished=0,stall_used=0,was_stalled=0;
    logic [128:0] stalled_value;
    wire [128:0] output_value={out_h,out_last,out_tag,out_noise,out_snr,out_g};

    task automatic parameters_equal(input string filename,input integer kind,count);
        $readmemh(filename,params,0,count-1);
        for(integer p=0;p<count;p=p+1)
            if(params[p]!==ce_param_word_dpi(kind,p))
                $fatal(1,"STREAM parameter mismatch kind=%0d addr=%0d",kind,p);
    endtask
    task automatic beat(input logic [31:0] a,b,tag_value,input logic last_value);
        @(negedge clk);
        in_valid=1;in_y1=a;in_y2=b;in_tag=tag_value;in_last=last_value;
        do @(posedge clk); while(!in_ready);
    endtask
    task automatic stop_input;
        @(negedge clk);in_valid=0;in_last=0;
    endtask

    initial begin
        if(SPATIAL_LANES!=2) $fatal(1,"CF2 stream requires two spatial lanes");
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
            rc=ce_core_run_dpi(yi,yq,zi,zq,hi,hq,gold_noise[f],gold_snr[f],gold_g[f],2);
            if(rc!=0) $fatal(1,"STREAM C++ inference failed");
            for(integer n=0;n<64;n=n+1) gold_h[f][32*n+:32]={hi[n][15:0],hq[n][15:0]};
        end
        output_fd=$fopen(`CF_OUTPUT_FILE,"w");
        if(!output_fd) $fatal(1,"STREAM cannot create outputs");
        $fwrite(output_fd,"frame,bin,h_i,h_q,noise,snr_q4,g_q15\n");
        repeat(8) @(negedge clk);rst=0;
        // Early last: discard the incomplete frame, then resynchronise.
        for(integer n=0;n<8;n=n+1) beat(n,n,32'hbad00001,n==7);
        stop_input();
        if(!input_protocol_error || admitted!=0) $fatal(1,"STREAM early-last guard failed");
        // No last at beat63 plus excess beats: discard until a real last.
        for(integer n=0;n<70;n=n+1) beat(n,n,32'hbad00002,n==69);
        stop_input();
        if(admitted!=0) $fatal(1,"STREAM overlong frame admitted");
        // A changed tag cannot splice together two different frame contexts.
        for(integer n=0;n<12;n=n+1) beat(n,n,n<3?32'hbad00003:32'hbad00004,n==11);
        stop_input();
        if(admitted!=0) $fatal(1,"STREAM mixed-tag frame admitted");
        // Reset cancels a partially collected input and clears the sticky flag.
        for(integer n=0;n<17;n=n+1) beat(n,n,32'hbad00005,0);
        stop_input();rst=1;repeat(8) @(negedge clk);rst=0;epoch=1;
        if(input_protocol_error) $fatal(1,"STREAM reset did not clear protocol error");
        for(integer f=0;f<FRAMES;f=f+1) begin
            for(integer n=0;n<64;n=n+1) begin
                // Producer gaps exercise partial-frame retention as well.
                if(n%19==7) begin stop_input();repeat(3) @(negedge clk);end
                beat(inputs[f*128+n],inputs[f*128+64+n],f,n==63);
            end
            stop_input();
        end
        wait(finished);repeat(100) @(negedge clk);
        if(out_valid || admitted!=FRAMES || received!=FRAMES)
            $fatal(1,"STREAM extra/dropped frame admitted=%0d received=%0d",admitted,received);
        if(backpressure_cycles<12000 || input_backpressure_cycles==0)
            $fatal(1,"STREAM did not exercise two-sided backpressure");
        $display("CF-SPATIAL-STREAM-PASS lanes=2");
        $display("CF-STREAM-PASS frames=%0d h_words=%0d parameters=7576 malformed_frames=3 reset_partial=PASS output_stall_cycles=%0d input_stall_cycles=%0d cycles=%0d",FRAMES,FRAMES*64,backpressure_cycles,input_backpressure_cycles,cycle);
        $fclose(output_fd);$finish;
    end

    always @(negedge clk) begin
        if(!rst && epoch) begin
            if(!stall_used && received==1 && output_bin==17) begin
                stall_used=1;stall_remaining=12000;
            end
            if(stall_remaining>0) begin out_ready=0;stall_remaining=stall_remaining-1;end
            else out_ready=(cycle%13<9);
        end else out_ready=0;
    end
    always @(posedge clk) begin
        if(rst) begin
            cycle=0;admitted=0;received=0;output_bin=0;finished=0;
            was_stalled=0;stall_used=0;stall_remaining=0;
            backpressure_cycles=0;input_backpressure_cycles=0;
        end else begin
            cycle=cycle+1;
            if(cycle>MAX_CYCLES) $fatal(1,"CF-STREAM-TIMEOUT");
            if(dut.input_full && dut.core_in_ready) admitted=admitted+1;
            if(epoch) begin
                if(input_protocol_error) $fatal(1,"STREAM rejected valid frame");
                if(in_valid && !in_ready) input_backpressure_cycles=input_backpressure_cycles+1;
                if(was_stalled && (!out_valid || output_value!==stalled_value))
                    $fatal(1,"STREAM output changed while stalled");
                was_stalled=out_valid && !out_ready;stalled_value=output_value;
                if(was_stalled) backpressure_cycles=backpressure_cycles+1;
                if(out_valid) begin
                    if(received>=FRAMES || out_tag!==received || out_last!==(output_bin==63))
                        $fatal(1,"STREAM tag/bin/last mismatch frame=%0d tag=%0d bin=%0d last=%0d",received,out_tag,output_bin,out_last);
                    if(out_h!==gold_h[received][32*output_bin+:32] ||
                       out_noise!==gold_noise[received] || out_snr!==gold_snr[received][15:0] ||
                       out_g!==gold_g[received][15:0])
                        $fatal(1,"STREAM C++ mismatch frame=%0d bin=%0d H=%h expected=%h",received,output_bin,out_h,gold_h[received][32*output_bin+:32]);
                    if(out_ready) begin
                        $fwrite(output_fd,"%0d,%0d,%0d,%0d,%0d,%0d,%0d\n",out_tag,output_bin,$signed(out_h[31:16]),$signed(out_h[15:0]),out_noise,$signed(out_snr),out_g);
                        if(output_bin==63) begin
                            $display("CF-STREAM-FRAME-PASS tag=%0d cycle=%0d",received,cycle);
                            output_bin=0;received=received+1;
                            if(received==FRAMES) finished=1;
                        end else output_bin=output_bin+1;
                    end
                end
            end else if(out_valid) $fatal(1,"STREAM malformed frame produced output");
        end
    end
endmodule
