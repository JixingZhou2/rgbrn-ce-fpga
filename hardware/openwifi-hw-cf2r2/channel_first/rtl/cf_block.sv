`timescale 1ns/1ps
`include "ce_core_rtl_defs.vh"
// Two adjacent spatial bins are one atomic map transaction: low data is the
// even bin, high data is its odd successor. Each lane owns PE_COUNT PEs, reused
// between conv1/2; PE_COUNT=32 folds adjacent output channels over two clocks.
// Coefficients, group tags and issue control are shared by both spatial lanes.
// A 34-column binary window shifts two columns per response. Centres 16 and 17
// implement the even/odd outputs with unchanged dilation and circular padding.
// Read 48 pairs starting at (48,49): 16 warmup pairs, then 32 output pairs.
// Only the window, partial columns and QDEPTH pair credits live in registers;
// all complete maps, including the intermediate binary map, use Block Memory.
// Map service remains G+1 read latency and G write latency. Conv2 aligns the
// binary and original-residual pair reads when their channel-bank counts differ.
// A convolution ends only after all 32 pair writes are acknowledged and every
// reserved pair, partial output and arithmetic token has drained.
module cf_block #(
    parameter integer BLOCK_ID = 0,
    parameter integer SRC_BANKS = 64,
    parameter integer MID_BANKS = 4,
    parameter integer DST_BANKS = 64,
    parameter integer PE_COUNT = 32,
    parameter integer QDEPTH = 16
) (
    input  wire clk, rst, go,
    output logic done,
    output wire busy,
    output wire src_rd_req,
    input  wire src_rd_ready,
    output wire [5:0] src_rd_bin,
    input  wire src_rd_valid,
    input  wire [2*64*24-1:0] src_rd_data,
    output wire dst_wr_valid,
    input  wire dst_wr_ready,
    output wire [5:0] dst_wr_bin,
    output wire [2*64*24-1:0] dst_wr_data,
    input  wire dst_wr_done
);
    localparam integer SG=64/SRC_BANKS, MG=64/(MID_BANKS*16), DG=64/DST_BANKS;
    localparam integer SM=(SG>MG)?SG:MG;
    localparam integer STEP=(SM>DG)?SM:DG;
    localparam integer RD_DIFF=(SG>MG)?SG-MG:MG-SG;
    localparam integer QPTR_W=$clog2(QDEPTH);
    localparam integer QCOUNT_W=$clog2(QDEPTH+1);
    localparam bit FOLDED=(PE_COUNT==32);
    localparam integer OUTPUT_STEP=(FOLDED && STEP<2)?2:STEP;
    localparam [1:0] IDLE=0, CONV1=1, CONV2=2;
    logic [1:0] state;
    wire second=(state==CONV2);
    assign busy=(state!=IDLE);

    // Constant-address words become per-channel parameter ROMs; no runtime
    // filesystem or software inference is part of this synthesizable datapath.
    logic [63:0] w_rom [0:`CE_ROM_W-1];
    logic [15:0] rs_rom [0:`CE_ROM_RS-1];
    logic [47:0] act_rom [0:`CE_ROM_ACT-1];
    logic [35:0] aff_rom [0:`CE_ROM_AFF-1];
    initial begin
        $readmemh({`CE_PARAM_DIR,"bnn_weights.mem"},w_rom);
        $readmemh({`CE_PARAM_DIR,"bnn_rsign.mem"},rs_rom);
        $readmemh({`CE_PARAM_DIR,"bnn_rprelu.mem"},act_rom);
        $readmemh({`CE_PARAM_DIR,"bnn_affine.mem"},aff_rom);
    end

    wire mid_rd_req, mid_rd_ready, mid_rd_valid;
    wire [5:0] mid_rd_bin;
    wire [127:0] mid_rd_data;
    wire mid_wr_valid, mid_wr_ready, mid_wr_done;
    wire [5:0] mid_wr_bin;
    wire [127:0] mid_wr_data;
    wire [1:0] mid_rd_ready_lane, mid_rd_valid_lane;
    wire [1:0] mid_wr_ready_lane, mid_wr_done_lane;
    assign mid_rd_ready = &mid_rd_ready_lane;
    assign mid_rd_valid = &mid_rd_valid_lane;
    assign mid_wr_ready = &mid_wr_ready_lane;
    assign mid_wr_done = &mid_wr_done_lane;
    // Broadcast only complete pair acceptances. No single-lane transaction may
    // be committed if its sibling cannot accept on this same edge.
    cf_map_spatial #(.WIDTH(1),.BANKS(MID_BANKS),.LANES(16)) u_mid (
        .clk(clk),.rst(rst),
        .rd_req({2{mid_rd_req && mid_rd_ready}}),
        .rd_ready(mid_rd_ready_lane),
        .rd_bin({(mid_rd_bin + 6'd1),mid_rd_bin}),
        .rd_valid(mid_rd_valid_lane),.rd_data(mid_rd_data),
        .wr_valid({2{mid_wr_valid && mid_wr_ready}}),
        .wr_ready(mid_wr_ready_lane),
        .wr_bin({(mid_wr_bin + 6'd1),mid_wr_bin}),
        .wr_data(mid_wr_data),.wr_done(mid_wr_done_lane));

    logic [6:0] requests, responses, acknowledgements, accepted_writes;
    logic [6:0] cooldown, short_delay;
    logic short_pending;
    logic [5:0] short_bin;
    logic [QCOUNT_W-1:0] credits, q_count;
    logic [QPTR_W-1:0] q_head, q_tail;
    logic [3071:0] q_data [0:QDEPTH-1];
    logic [5:0] q_bin [0:QDEPTH-1];
    wire write_ready=second ? dst_wr_ready : mid_wr_ready;
    wire pop=busy && (q_count!=0) && write_ready;
    wire write_ack=second ? dst_wr_done : mid_wr_done;
    wire credit_ok=(requests<16) || (credits<QDEPTH) || pop;
    wire launch_ok=busy && requests<48 && cooldown==0 && !short_pending && credit_ok;
    // Both ports are idle/at their next-accept boundary before launching a
    // paired operation. With the cf_map fixed service contract the delayed
    // shorter request is ready on its scheduled edge as well.
    wire launch=launch_ok && src_rd_ready && (!second || mid_rd_ready);
    wire short_fire=short_pending && short_delay==1 &&
                    ((SG<MG)?src_rd_ready:mid_rd_ready);
    wire [5:0] window_address={requests[4:0],1'b0}+6'd48;
    wire [5:0] residual_address={requests[4:0],1'b0}+6'd32;
    assign src_rd_req=(!second && launch) ||
                      (second && ((SG>=MG && launch) || (SG<MG && short_fire)));
    assign src_rd_bin=!second ? window_address :
                      ((SG<MG)?short_bin:residual_address);
    assign mid_rd_req=second && ((MG>=SG && launch) || (MG<SG && short_fire));
    assign mid_rd_bin=(MG<SG)?short_bin:window_address;
    wire stream_valid=busy && (second?mid_rd_valid:src_rd_valid);
    wire reserve=launch && requests>=16;

    logic [63:0] window [0:33];
    wire [127:0] source_sign;
    wire [127:0] stream_bits=second?mid_rd_data:source_sign;
    logic issue_valid;
    logic [5:0] issue_bin;
    logic [3071:0] issue_residual;
    logic issue_second;
    wire pe_issue_valid=issue_valid || (FOLDED && issue_second);
    wire pe_issue_group=FOLDED && issue_second;
    logic [7:0] group_pipe;
    wire output_group=FOLDED && group_pipe[7];
    wire [2*PE_COUNT-1:0] pe_valid;
    wire [5:0] pe_bin [0:1][0:PE_COUNT-1];
    wire [23:0] pe_activation [0:1][0:PE_COUNT-1];
    wire [2*PE_COUNT-1:0] pe_sign;
    logic [23:0] partial_activation [0:1][0:PE_COUNT-1];
    logic [2*PE_COUNT-1:0] partial_sign;
    logic partial_valid;
    logic [5:0] partial_bin;
    wire [127:0] next_sign;
    wire [3071:0] pe_column;
    wire capture_partial=busy && FOLDED && pe_valid[0] && !output_group;
    wire push=busy && pe_valid[0] && (!FOLDED || output_group);
    genvar c, lane;
    generate for(c=0;c<128;c=c+1) begin:g_source_sign
        assign source_sign[c]=($signed(src_rd_data[c*24+:24]) >= $signed(rs_rom[(2*BLOCK_ID)*64+(c%64)]));
    end endgenerate
    generate for(c=0;c<PE_COUNT;c=c+1) begin:g_pe
        localparam integer C0=FOLDED?2*c:c, C1=FOLDED?2*c+1:c;
        localparam integer GR=C0/8;
        localparam integer D1=(GR==0)?1:(GR==1)?2:(GR==2)?3:(GR==3)?4:
                              (GR==4)?6:(GR==5)?8:(GR==6)?11:16;
        localparam integer D2=(GR==0)?2:(GR==1)?3:(GR==2)?4:(GR==3)?6:
                              (GR==4)?8:(GR==5)?10:(GR==6)?14:16;
        localparam integer L0=2*BLOCK_ID, L1=L0+1;
        // Every address below is constant. Group selects adjacent channels,
        // which share a dilation; second is stable through the pipeline drain.
        wire [191:0] w_even=second?
            {w_rom[(L1*64+C0)*3+2],w_rom[(L1*64+C0)*3+1],w_rom[(L1*64+C0)*3]}:
            {w_rom[(L0*64+C0)*3+2],w_rom[(L0*64+C0)*3+1],w_rom[(L0*64+C0)*3]};
        wire [191:0] w_odd=second?
            {w_rom[(L1*64+C1)*3+2],w_rom[(L1*64+C1)*3+1],w_rom[(L1*64+C1)*3]}:
            {w_rom[(L0*64+C1)*3+2],w_rom[(L0*64+C1)*3+1],w_rom[(L0*64+C1)*3]};
        wire [35:0] aff_even=second?aff_rom[L1*64+C0]:aff_rom[L0*64+C0];
        wire [35:0] aff_odd=second?aff_rom[L1*64+C1]:aff_rom[L0*64+C1];
        wire [47:0] act_even=second?act_rom[L1*64+C0]:act_rom[L0*64+C0];
        wire [47:0] act_odd=second?act_rom[L1*64+C1]:act_rom[L0*64+C1];
        wire [15:0] output_threshold=output_group?rs_rom[L1*64+C1]:rs_rom[L1*64+C0];
        for(lane=0;lane<2;lane=lane+1) begin:g_lane
            localparam integer P=lane*PE_COUNT+c;
            assign pe_sign[P]=($signed(pe_activation[lane][c]) >= $signed(output_threshold));
            if(FOLDED) begin:g_folded_column
                assign pe_column[1536*lane+48*c+:24]=partial_activation[lane][c];
                assign pe_column[1536*lane+48*c+24+:24]=pe_activation[lane][c];
                assign next_sign[64*lane+2*c]=partial_sign[P];
                assign next_sign[64*lane+2*c+1]=pe_sign[P];
            end else begin:g_full_column
                assign pe_column[1536*lane+24*c+:24]=pe_activation[lane][c];
                assign next_sign[64*lane+c]=pe_sign[P];
            end
            cf_binary_pe u_pe (
                .clk(clk),.rst(rst),.v_i(pe_issue_valid),.bin_i(issue_bin+6'(lane)),
                .residual_i(second),
                .res_i(pe_issue_group?issue_residual[1536*lane+C1*24+:24]:
                                      issue_residual[1536*lane+C0*24+:24]),
                .a_m(second?window[16+lane-D2]:window[16+lane-D1]),
                .a_0(window[16+lane]),
                .a_p(second?window[16+lane+D2]:window[16+lane+D1]),
                .weight_i(pe_issue_group?w_odd:w_even),
                .scale_i(group_pipe[1]?aff_odd[35:16]:aff_even[35:16]),
                .bias_i(group_pipe[2]?aff_odd[15:0]:aff_even[15:0]),
                .gamma_i(group_pipe[4]?act_odd[47:32]:act_even[47:32]),
                .slope_i(group_pipe[5]?act_odd[15:0]:act_even[15:0]),
                .zeta_i(group_pipe[6]?act_odd[31:16]:act_even[31:16]),
                .v_o(pe_valid[P]),.bin_o(pe_bin[lane][c]),.a_o(pe_activation[lane][c]));
        end
    end endgenerate

    assign mid_wr_valid=(state==CONV1) && q_count!=0;
    assign mid_wr_bin=q_bin[q_head];
    assign mid_wr_data=q_data[q_head][127:0];
    assign dst_wr_valid=(state==CONV2) && q_count!=0;
    assign dst_wr_bin=q_bin[q_head];
    assign dst_wr_data=q_data[q_head];
    wire complete=busy && requests==48 && responses==48 && accepted_writes==32 && acknowledgements==32 &&
                  q_count==0 && credits==0 && !short_pending && !issue_valid && !issue_second && !partial_valid && (pe_valid=={(2*PE_COUNT){1'b0}});
    integer k, spatial;
    always_ff @(posedge clk) begin
        if(rst) begin
            state<=IDLE; done<=0; requests<=0; responses<=0; acknowledgements<=0; accepted_writes<=0;
            cooldown<=0; short_delay<=0; short_pending<=0; short_bin<=0;
            credits<=0; q_count<=0; q_head<=0; q_tail<=0;
            issue_valid<=0; issue_bin<=0; issue_residual<='0;
            issue_second<=0; group_pipe<=0; partial_valid<=0; partial_bin<=0; partial_sign<=0;
            for(spatial=0;spatial<2;spatial=spatial+1)
                for(k=0;k<PE_COUNT;k=k+1) partial_activation[spatial][k]<=0;
            for(k=0;k<34;k=k+1) window[k]<='0;
        end else begin
            done<=0;
            issue_valid<=0;
            issue_second<=FOLDED && issue_valid;
            group_pipe<={group_pipe[6:0],pe_issue_group};
            if(capture_partial) begin
                partial_valid<=1; partial_bin<=pe_bin[0][0]; partial_sign<=pe_sign;
                for(spatial=0;spatial<2;spatial=spatial+1)
                    for(k=0;k<PE_COUNT;k=k+1)
                        partial_activation[spatial][k]<=pe_activation[spatial][k];
            end
            if(push) partial_valid<=0;
            if(cooldown!=0) cooldown<=cooldown-1'b1;
            if(short_pending && short_delay>1) short_delay<=short_delay-1'b1;
            if(short_fire) short_pending<=0;
            if(launch) begin
                requests<=requests+1'b1;
                cooldown<=(requests<16)?STEP-1:OUTPUT_STEP-1;
                if(second && RD_DIFF!=0) begin
                    short_pending<=1; short_delay<=RD_DIFF;
                    short_bin<=(SG<MG)?residual_address:window_address;
                end
            end
            if(stream_valid) begin
                responses<=responses+1'b1;
                for(k=0;k<32;k=k+1) window[k]<=window[k+2];
                window[32]<=stream_bits[63:0];
                window[33]<=stream_bits[127:64];
                issue_valid<=(responses>=16);
                issue_bin<={responses[4:0],1'b0}+6'd32;
                issue_residual<=src_rd_data;
            end
            case({reserve,pop})
                2'b10: credits<=credits+1'b1;
                2'b01: credits<=credits-1'b1;
                default: ;
            endcase
            case({push,pop})
                2'b10: q_count<=q_count+1'b1;
                2'b01: q_count<=q_count-1'b1;
                default: ;
            endcase
            if(push) begin
                q_data[q_tail]<=second?pe_column:{{2944{1'b0}},next_sign};
                q_bin[q_tail]<=pe_bin[0][0];
                q_tail<=q_tail+1'b1;
            end
            if(pop) begin q_head<=q_head+1'b1; accepted_writes<=accepted_writes+1'b1; end
            if(busy && write_ack) acknowledgements<=acknowledgements+1'b1;
            if((state==IDLE && go) || complete) begin
                requests<=0; responses<=0; acknowledgements<=0; accepted_writes<=0;
                cooldown<=0; short_delay<=0; short_pending<=0;
                credits<=0; q_count<=0; q_head<=0; q_tail<=0; issue_valid<=0;
                issue_second<=0; group_pipe<=0; partial_valid<=0;
                if(state==IDLE) state<=CONV1;
                else if(state==CONV1) state<=CONV2;
                else begin state<=IDLE; done<=1; end
            end
        end
    end
    initial begin
        if(QDEPTH!=8 && QDEPTH!=16) $fatal(1,"cf_block: QDEPTH must be 8 or 16");
        if(PE_COUNT!=32 && PE_COUNT!=64) $fatal(1,"cf_block: PE_COUNT must be 32 or 64");
        if(BLOCK_ID<0 || BLOCK_ID>6) $fatal(1,"cf_block: BLOCK_ID must be 0..6");
        if(SRC_BANKS<1 || SRC_BANKS>64 || (SRC_BANKS&(SRC_BANKS-1)) ||
           MID_BANKS<1 || MID_BANKS>4 || (MID_BANKS&(MID_BANKS-1)) ||
           DST_BANKS<1 || DST_BANKS>64 || (DST_BANKS&(DST_BANKS-1)))
            $fatal(1,"cf_block: src/dst banks must be powers of two 1..64; packed binary mid banks must be 1, 2 or 4");
    end
`ifndef SYNTHESIS
    always @(posedge clk) if(!rst && busy) begin
        if(mid_rd_valid_lane !== 2'b00 && mid_rd_valid_lane !== 2'b11)
            $fatal(1,"cf_block: intermediate read returned a half pair");
        if(mid_wr_done_lane !== 2'b00 && mid_wr_done_lane !== 2'b11)
            $fatal(1,"cf_block: intermediate write acknowledged a half pair");
        if(src_rd_req && src_rd_bin[0])
            $fatal(1,"cf_block: source pair base must be even");
        if(mid_rd_req && mid_rd_bin[0])
            $fatal(1,"cf_block: intermediate read pair base must be even");
        if((dst_wr_valid && dst_wr_bin[0]) || (mid_wr_valid && mid_wr_bin[0]))
            $fatal(1,"cf_block: write pair base must be even");
        if(second && (src_rd_valid !== mid_rd_valid))
            $fatal(1,"cf_block: cf_map fixed-latency paired read contract violated");
        if(short_pending && short_delay==1 && !short_fire)
            $fatal(1,"cf_block: delayed read was not ready at its scheduled edge");
        if(push && q_count==QDEPTH && !pop)
            $fatal(1,"cf_block: output credit overflow");
        if(pop && credits==0) $fatal(1,"cf_block: output credit underflow");
        if(credits>QDEPTH || q_count>QDEPTH) $fatal(1,"cf_block: queue count overflow");
        if(stream_valid && responses>=48) $fatal(1,"cf_block: extra input column");
        if((pe_valid !== {(2*PE_COUNT){1'b0}}) && (pe_valid !== {(2*PE_COUNT){1'b1}})) $fatal(1,"cf_block: PE valid alignment");
        if(FOLDED && issue_valid && issue_second) $fatal(1,"cf_block: overlapping PE groups");
        if(FOLDED && stream_valid && responses>=16 && issue_valid) $fatal(1,"cf_block: next window overwrites group zero");
        if(capture_partial && partial_valid) $fatal(1,"cf_block: unconsumed group zero");
        if(FOLDED && push && (!partial_valid || partial_bin!=pe_bin[0][0])) $fatal(1,"cf_block: group pair/bin mismatch");
        if(write_ack && acknowledgements>=32) $fatal(1,"cf_block: extra write ack");
        if(write_ack && acknowledgements >= accepted_writes && !pop)
            $fatal(1,"cf_block: pair ack without an accepted write");
        if(pop && accepted_writes>=32)
            $fatal(1,"cf_block: too many output pair writes");
        if(push && credits<=q_count && !reserve)
            $fatal(1,"cf_block: output pair without a reserved credit");
    end
    generate for(genvar check_lane=0;check_lane<2;check_lane=check_lane+1) begin:g_check_lane
        for(genvar check_pe=0;check_pe<PE_COUNT;check_pe=check_pe+1) begin:g_check_pe
            always @(posedge clk) if(!rst && busy && pe_valid[check_lane*PE_COUNT+check_pe]) begin
                if(pe_bin[check_lane][check_pe] !== (pe_bin[0][0]+6'(check_lane)))
                    $fatal(1,"cf_block: lane/channel output bin mismatch");
                if(pe_bin[check_lane][check_pe][0] !== (check_lane!=0))
                    $fatal(1,"cf_block: output lane parity mismatch");
            end
        end
    end endgenerate
`endif
endmodule
