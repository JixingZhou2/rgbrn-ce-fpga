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
// A scheduler serializes this engine's contiguous logical owners. select_i
// is sampled only at an idle go. Coefficients, map service constants and the
// independent intermediate-map slot remain selected until this job drains.
// The caller routes src/dst and the logical completion using output selected.
// Private timing candidate: continuously register selected coefficient words.
// No arithmetic/token/map/scheduler stage is added; numerical validation and
// fresh synthesis/route are still required before any adoption.
module cf_block_shared #(
    parameter integer BLOCK_BASE = 0,
    parameter integer OWNERS = 4,
    parameter integer SRC_BANKS [0:OWNERS-1] = '{default:64},
    parameter integer MID_BANKS [0:OWNERS-1] = '{default:4},
    parameter integer DST_BANKS [0:OWNERS-1] = '{default:64},
    parameter integer PE_COUNT = 64,
    parameter integer QDEPTH = 16
) (
    input  wire clk, rst, go,
    input  wire [1:0] select_i,
    output logic [1:0] selected,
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
    localparam integer SLOTS = OWNERS;
    wire [6:0] owner_sg [0:SLOTS-1], owner_mg [0:SLOTS-1];
    wire [6:0] owner_step [0:SLOTS-1], owner_rd_diff [0:SLOTS-1];
    // Each bank configuration is elaboration-time constant. Selection only
    // multiplexes the precomputed values; there is no runtime division.
    for(genvar cfg=0;cfg<SLOTS;cfg=cfg+1) begin:g_service
        localparam integer SG_THIS=64/SRC_BANKS[cfg];
        localparam integer MG_THIS=64/(MID_BANKS[cfg]*16);
        localparam integer DG_THIS=64/DST_BANKS[cfg];
        localparam integer SM_THIS=(SG_THIS>MG_THIS)?SG_THIS:MG_THIS;
        localparam integer STEP_THIS=(SM_THIS>DG_THIS)?SM_THIS:DG_THIS;
        localparam integer DIFF_THIS=(SG_THIS>MG_THIS)?SG_THIS-MG_THIS:MG_THIS-SG_THIS;
        assign owner_sg[cfg]=7'(SG_THIS);
        assign owner_mg[cfg]=7'(MG_THIS);
        assign owner_step[cfg]=7'(STEP_THIS);
        assign owner_rd_diff[cfg]=7'(DIFF_THIS);
    end
    wire [6:0] SG=owner_sg[selected], MG=owner_mg[selected];
    wire [6:0] STEP=owner_step[selected], RD_DIFF=owner_rd_diff[selected];
    localparam integer QPTR_W=$clog2(QDEPTH);
    localparam integer QCOUNT_W=$clog2(QDEPTH+1);
    localparam bit FOLDED=(PE_COUNT==32);
    wire [6:0] OUTPUT_STEP=(FOLDED && STEP<2)?7'd2:STEP;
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
    wire [1:0] slot_rd_ready [0:SLOTS-1], slot_rd_valid [0:SLOTS-1];
    wire [1:0] slot_wr_ready [0:SLOTS-1], slot_wr_done [0:SLOTS-1];
    wire [127:0] slot_rd_data [0:SLOTS-1];
    wire [SLOTS-1:0] slot_rd_fire, slot_wr_fire;
    assign mid_rd_ready_lane=slot_rd_ready[selected];
    assign mid_rd_valid_lane=slot_rd_valid[selected];
    assign mid_wr_ready_lane=slot_wr_ready[selected];
    assign mid_wr_done_lane=slot_wr_done[selected];
    assign mid_rd_data=slot_rd_data[selected];
    assign mid_rd_ready=&mid_rd_ready_lane;
    assign mid_rd_valid=&mid_rd_valid_lane;
    assign mid_wr_ready=&mid_wr_ready_lane;
    assign mid_wr_done=&mid_wr_done_lane;
    for(genvar slot=0;slot<SLOTS;slot=slot+1) begin:g_mid
        localparam integer BANKS_THIS=MID_BANKS[slot];
        assign slot_rd_fire[slot]=mid_rd_req && mid_rd_ready && (selected==2'(slot));
        assign slot_wr_fire[slot]=mid_wr_valid && mid_wr_ready && (selected==2'(slot));
        cf_map_spatial #(.WIDTH(1),.BANKS(BANKS_THIS),.LANES(16)) u_mid (
            .clk(clk),.rst(rst),.rd_req({2{slot_rd_fire[slot]}}),
            .rd_ready(slot_rd_ready[slot]),
            .rd_bin({(mid_rd_bin+6'd1),mid_rd_bin}),
            .rd_valid(slot_rd_valid[slot]),.rd_data(slot_rd_data[slot]),
            .wr_valid({2{slot_wr_fire[slot]}}),.wr_ready(slot_wr_ready[slot]),
            .wr_bin({(mid_wr_bin+6'd1),mid_wr_bin}),
            .wr_data(mid_wr_data),.wr_done(slot_wr_done[slot]));
    end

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
`ifndef SYNTHESIS
    logic [7:0] parameter_token_pipe;
    always @(posedge clk) begin
        if(rst) parameter_token_pipe<=0;
        else parameter_token_pipe<={parameter_token_pipe[6:0],pe_issue_valid};
    end
`endif

    // Local tap mirrors for each eight-channel dilation group. Capture the
    // POST-SHIFT window on the SAME response edge, so the next PE issue still
    // consumes the original values without an additional arithmetic stage.
    // The 34-column central shift window remains the only window history.
    wire [63:0] next_window [0:33];
    wire [63:0] local_tap_m [0:7][0:1];
    wire [63:0] local_tap_0 [0:7][0:1];
    wire [63:0] local_tap_p [0:7][0:1];
    for(genvar tap_column=0;tap_column<34;tap_column=tap_column+1) begin:g_next_window
        if(tap_column<32) begin:g_history
            assign next_window[tap_column]=window[tap_column+2];
        end else if(tap_column==32) begin:g_even
            assign next_window[tap_column]=stream_bits[63:0];
        end else begin:g_odd
            assign next_window[tap_column]=stream_bits[127:64];
        end
    end
    for(genvar tap_group=0;tap_group<8;tap_group=tap_group+1) begin:g_window_taps
        localparam integer TD1=(tap_group==0)?1:(tap_group==1)?2:(tap_group==2)?3:
                               (tap_group==3)?4:(tap_group==4)?6:(tap_group==5)?8:
                               (tap_group==6)?11:16;
        localparam integer TD2=(tap_group==0)?2:(tap_group==1)?3:(tap_group==2)?4:
                               (tap_group==3)?6:(tap_group==4)?8:(tap_group==5)?10:
                               (tap_group==6)?14:16;
        for(genvar tap_lane=0;tap_lane<2;tap_lane=tap_lane+1) begin:g_lane
            // Preserve only these local data replicas. Do not preserve the
            // surrounding muxes, arithmetic, complete window or hierarchy.
            // No reset is needed: a reset cancels issue_valid/issue_second,
            // and 17 fresh response pairs replace all 34 columns before the
            // first subsequent valid PE token. Conv2 also has that warmup.
            (* DONT_TOUCH = "yes" *) logic [63:0] tap_m, tap_0, tap_p;
            always_ff @(posedge clk) if(stream_valid) begin
                tap_m<=second?next_window[16+tap_lane-TD2]:next_window[16+tap_lane-TD1];
                tap_0<=next_window[16+tap_lane];
                tap_p<=second?next_window[16+tap_lane+TD2]:next_window[16+tap_lane+TD1];
            end
            assign local_tap_m[tap_group][tap_lane]=tap_m;
            assign local_tap_0[tap_group][tap_lane]=tap_0;
            assign local_tap_p[tap_group][tap_lane]=tap_p;
`ifndef SYNTHESIS
            // The folded channel's second issue sees the SAME taps. The
            // existing issue/response invariant prevents early overwrite.
            // Check at the actual consuming edge, before nonblocking writes.
            always @(posedge clk) if(!rst && pe_issue_valid) begin
                if($isunknown({tap_m,tap_0,tap_p}) ||
                   tap_m !== (second?window[16+tap_lane-TD2]:window[16+tap_lane-TD1]) ||
                   tap_0 !== window[16+tap_lane] ||
                   tap_p !== (second?window[16+tap_lane+TD2]:window[16+tap_lane+TD1]))
                    $fatal(1,"cf_block_shared: local tap mirror differs at PE consumption");
            end
`endif
        end
    end

    genvar c, lane;
    generate for(c=0;c<128;c=c+1) begin:g_source_sign
        wire [15:0] threshold [0:SLOTS-1];
        for(genvar source_slot=0;source_slot<SLOTS;source_slot=source_slot+1) begin:g_threshold
            localparam integer L=2*(BLOCK_BASE+source_slot);
            assign threshold[source_slot]=rs_rom[L*64+(c%64)];
        end
        // Parameters may change only at idle go or a completely drained
        // conv boundary. The earliest source response follows a map request,
        // so this continuously clocked boundary settles before consumption.
        // No load-enable/reset is added to the parameter bank.
        logic [15:0] chosen_threshold;
        always_ff @(posedge clk) chosen_threshold<=threshold[selected];
`ifndef SYNTHESIS
        always @(posedge clk) if(!rst && stream_valid && !second)
            if(chosen_threshold !== threshold[selected])
                $fatal(1,"cf_block_shared: source threshold not settled before response");
`endif
        assign source_sign[c]=($signed(src_rd_data[c*24+:24]) >= $signed(chosen_threshold));
    end endgenerate
    generate for(c=0;c<PE_COUNT;c=c+1) begin:g_pe
        localparam integer C0=FOLDED?2*c:c, C1=FOLDED?2*c+1:c;
        localparam integer GR=C0/8;
        localparam integer D1=(GR==0)?1:(GR==1)?2:(GR==2)?3:(GR==3)?4:
                              (GR==4)?6:(GR==5)?8:(GR==6)?11:16;
        localparam integer D2=(GR==0)?2:(GR==1)?3:(GR==2)?4:(GR==3)?6:
                              (GR==4)?8:(GR==5)?10:(GR==6)?14:16;
        wire [191:0] w_even_slot [0:SLOTS-1], w_odd_slot [0:SLOTS-1];
        wire [35:0] aff_even_slot [0:SLOTS-1], aff_odd_slot [0:SLOTS-1];
        wire [47:0] act_even_slot [0:SLOTS-1], act_odd_slot [0:SLOTS-1];
        wire [15:0] threshold_even_slot [0:SLOTS-1], threshold_odd_slot [0:SLOTS-1];
        for(genvar parameter_slot=0;parameter_slot<SLOTS;parameter_slot=parameter_slot+1) begin:g_parameters
            // No slot exists for logical block 7. Every ROM address is constant.
            localparam integer L0=2*(BLOCK_BASE+parameter_slot), L1=L0+1;
            assign w_even_slot[parameter_slot]=second?
                {w_rom[(L1*64+C0)*3+2],w_rom[(L1*64+C0)*3+1],w_rom[(L1*64+C0)*3]}:
                {w_rom[(L0*64+C0)*3+2],w_rom[(L0*64+C0)*3+1],w_rom[(L0*64+C0)*3]};
            assign w_odd_slot[parameter_slot]=second?
                {w_rom[(L1*64+C1)*3+2],w_rom[(L1*64+C1)*3+1],w_rom[(L1*64+C1)*3]}:
                {w_rom[(L0*64+C1)*3+2],w_rom[(L0*64+C1)*3+1],w_rom[(L0*64+C1)*3]};
            assign aff_even_slot[parameter_slot]=second?aff_rom[L1*64+C0]:aff_rom[L0*64+C0];
            assign aff_odd_slot[parameter_slot]=second?aff_rom[L1*64+C1]:aff_rom[L0*64+C1];
            assign act_even_slot[parameter_slot]=second?act_rom[L1*64+C0]:act_rom[L0*64+C0];
            assign act_odd_slot[parameter_slot]=second?act_rom[L1*64+C1]:act_rom[L0*64+C1];
            // Register BOTH folded-channel candidates before the original
            // output_group selection. Registering the already selected value
            // would shift the 32-PE group phase by one cycle.
            assign threshold_even_slot[parameter_slot]=rs_rom[L1*64+C0];
            assign threshold_odd_slot[parameter_slot]=rs_rom[L1*64+C1];
        end
        // A parameter-selection register boundary, not an extra PE stage.
        // selected/second are stable throughout all issued arithmetic tokens;
        // 16 warmup pairs and the existing complete/drain fence provide the
        // settling window. Continuous updates avoid a new high-fanout load CE
        // and a reset net on tens of thousands of coefficient bits. Registers
        // are shared by the two spatial lanes. The original stage-specific
        // group_pipe selections below remain unchanged for PE_COUNT=32.
        logic [191:0] w_even,w_odd;
        logic [35:0] aff_even,aff_odd;
        logic [47:0] act_even,act_odd;
        logic [15:0] threshold_even,threshold_odd;
        wire [15:0] output_threshold=output_group?threshold_odd:threshold_even;
        always_ff @(posedge clk) begin
            w_even<=w_even_slot[selected];
            w_odd<=w_odd_slot[selected];
            aff_even<=aff_even_slot[selected];
            aff_odd<=aff_odd_slot[selected];
            act_even<=act_even_slot[selected];
            act_odd<=act_odd_slot[selected];
            threshold_even<=threshold_even_slot[selected];
            threshold_odd<=threshold_odd_slot[selected];
        end
`ifndef SYNTHESIS
        // Observe every arithmetic consuming stage, including bubbles and
        // the last drain token. These checks compare with the old mux values.
        always @(posedge clk) if(!rst && (pe_issue_valid || (|parameter_token_pipe))) begin
            if(w_even !== w_even_slot[selected] || w_odd !== w_odd_slot[selected] ||
               aff_even !== aff_even_slot[selected] || aff_odd !== aff_odd_slot[selected] ||
               act_even !== act_even_slot[selected] || act_odd !== act_odd_slot[selected])
                $fatal(1,"cf_block_shared: parameter selection changed while a token was active");
        end
        always @(posedge clk) if(!rst && pe_valid[c]) begin
            if(threshold_even !== threshold_even_slot[selected] ||
               threshold_odd !== threshold_odd_slot[selected])
                $fatal(1,"cf_block_shared: output threshold not settled before consumption");
        end
`endif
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
                .a_m(local_tap_m[GR][lane]),
                .a_0(local_tap_0[GR][lane]),
                .a_p(local_tap_p[GR][lane]),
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
            state<=IDLE; done<=0; selected<=0; requests<=0; responses<=0; acknowledgements<=0; accepted_writes<=0;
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
                if(state==IDLE) begin
                    selected<=select_i;
                    state<=CONV1;
                end
                else if(state==CONV1) state<=CONV2;
                else begin state<=IDLE; done<=1; end
            end
        end
    end
    initial begin
        if(QDEPTH!=8 && QDEPTH!=16) $fatal(1,"cf_block_shared: QDEPTH must be 8 or 16");
        if(PE_COUNT!=32 && PE_COUNT!=64) $fatal(1,"cf_block_shared: PE_COUNT must be 32 or 64");
        if(BLOCK_BASE<0 || BLOCK_BASE>6 || OWNERS<1 || OWNERS>4 || BLOCK_BASE+OWNERS>7)
            $fatal(1,"cf_block_shared: owners must describe 1..4 existing contiguous blocks");
    end
    for(genvar check_cfg=0;check_cfg<SLOTS;check_cfg=check_cfg+1) begin:g_check_cfg
        initial begin
            if(SRC_BANKS[check_cfg]<1 || SRC_BANKS[check_cfg]>64 ||
               (SRC_BANKS[check_cfg]&(SRC_BANKS[check_cfg]-1)) ||
               MID_BANKS[check_cfg]<1 || MID_BANKS[check_cfg]>4 ||
               (MID_BANKS[check_cfg]&(MID_BANKS[check_cfg]-1)) ||
               DST_BANKS[check_cfg]<1 || DST_BANKS[check_cfg]>64 ||
               (DST_BANKS[check_cfg]&(DST_BANKS[check_cfg]-1)))
                $fatal(1,"cf_block_shared: full banks powers of 2 in 1..64, binary banks 1/2/4");
        end
    end
`ifndef SYNTHESIS
    logic [1:0] checked_owner;
    always @(posedge clk) begin
        if(rst) checked_owner<=0;
        else begin
            if(!busy && go) begin
                if($isunknown(select_i) || select_i>=OWNERS)
                    $fatal(1,"cf_block_shared: unknown or nonexistent owner selection");
                checked_owner<=select_i;
            end
            if(busy && selected!==checked_owner)
                $fatal(1,"cf_block_shared: selected changed within a job");
            if(done && (busy || selected!==checked_owner))
                $fatal(1,"cf_block_shared: completion owner mismatch");
            if((slot_rd_fire!=0 && slot_rd_fire!=(1<<selected)) ||
               (slot_wr_fire!=0 && slot_wr_fire!=(1<<selected)))
                $fatal(1,"cf_block_shared: intermediate slot requests not exclusive");
        end
    end
    for(genvar check_slot=0;check_slot<SLOTS;check_slot=check_slot+1) begin:g_check_slot
        always @(posedge clk) if(!rst && busy && selected!=2'(check_slot)) begin
            if(slot_rd_valid[check_slot]!==2'b00 || slot_wr_done[check_slot]!==2'b00)
                $fatal(1,"cf_block_shared: response from unselected intermediate slot");
        end
    end
    always @(posedge clk) if(!rst && busy) begin
        if(mid_rd_valid_lane !== 2'b00 && mid_rd_valid_lane !== 2'b11)
            $fatal(1,"cf_block_shared: intermediate read returned a half pair");
        if(mid_wr_done_lane !== 2'b00 && mid_wr_done_lane !== 2'b11)
            $fatal(1,"cf_block_shared: intermediate write acknowledged a half pair");
        if(src_rd_req && src_rd_bin[0])
            $fatal(1,"cf_block_shared: source pair base must be even");
        if(mid_rd_req && mid_rd_bin[0])
            $fatal(1,"cf_block_shared: intermediate read pair base must be even");
        if((dst_wr_valid && dst_wr_bin[0]) || (mid_wr_valid && mid_wr_bin[0]))
            $fatal(1,"cf_block_shared: write pair base must be even");
        if(second && (src_rd_valid !== mid_rd_valid))
            $fatal(1,"cf_block_shared: cf_map fixed-latency paired read contract violated");
        if(short_pending && short_delay==1 && !short_fire)
            $fatal(1,"cf_block_shared: delayed read was not ready at its scheduled edge");
        if(push && q_count==QDEPTH && !pop)
            $fatal(1,"cf_block_shared: output credit overflow");
        if(pop && credits==0) $fatal(1,"cf_block_shared: output credit underflow");
        if(credits>QDEPTH || q_count>QDEPTH) $fatal(1,"cf_block_shared: queue count overflow");
        if(stream_valid && responses>=48) $fatal(1,"cf_block_shared: extra input column");
        if((pe_valid !== {(2*PE_COUNT){1'b0}}) && (pe_valid !== {(2*PE_COUNT){1'b1}})) $fatal(1,"cf_block_shared: PE valid alignment");
        if(FOLDED && issue_valid && issue_second) $fatal(1,"cf_block_shared: overlapping PE groups");
        if(FOLDED && stream_valid && responses>=16 && issue_valid) $fatal(1,"cf_block_shared: next window overwrites group zero");
        if(capture_partial && partial_valid) $fatal(1,"cf_block_shared: unconsumed group zero");
        if(FOLDED && push && (!partial_valid || partial_bin!=pe_bin[0][0])) $fatal(1,"cf_block_shared: group pair/bin mismatch");
        if(write_ack && acknowledgements>=32) $fatal(1,"cf_block_shared: extra write ack");
        if(write_ack && acknowledgements >= accepted_writes && !pop)
            $fatal(1,"cf_block_shared: pair ack without an accepted write");
        if(pop && accepted_writes>=32)
            $fatal(1,"cf_block_shared: too many output pair writes");
        if(push && credits<=q_count && !reserve)
            $fatal(1,"cf_block_shared: output pair without a reserved credit");
    end
    generate for(genvar check_lane=0;check_lane<2;check_lane=check_lane+1) begin:g_check_lane
        for(genvar check_pe=0;check_pe<PE_COUNT;check_pe=check_pe+1) begin:g_check_pe
            always @(posedge clk) if(!rst && busy && pe_valid[check_lane*PE_COUNT+check_pe]) begin
                if(pe_bin[check_lane][check_pe] !== (pe_bin[0][0]+6'(check_lane)))
                    $fatal(1,"cf_block_shared: lane/channel output bin mismatch");
                if(pe_bin[check_lane][check_pe][0] !== (check_lane!=0))
                    $fatal(1,"cf_block_shared: output lane parity mismatch");
            end
        end
    end endgenerate
`endif
endmodule
