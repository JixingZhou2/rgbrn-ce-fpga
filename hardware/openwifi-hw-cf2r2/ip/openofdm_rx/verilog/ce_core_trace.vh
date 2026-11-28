// SPDX-License-Identifier: Apache-2.0
//=============================================================================
// ce_core_trace.vh -- simulation-only tensor trace of an RTL core; `include it inside the core module.
//
// The cross-checker in ce_core_dpi.sv (CE_IMPL_VAL 1 or 2) reads this store by hierarchical reference
// after every run of the core (done) and compares every traced tensor with the C++ model.  Trace
// whatever the datapath produces, in whatever order / parallelism; untraced tensors are just not checked.
//
//   trace_start;                              every accepted start (new run; previous run's trace is discarded)
//   trace_val(id, ch, bin, frac, value);      one fixed-point value: real value = value / 2^frac
//   trace_bits(id, bin, bits);                one RSign bitmap: tensor `TR_RS(L), bin, bit c = channel c (1 = +1)
// ids: `TR_* in ce_core_rtl_defs.vh (element = (channel, bin), channel < 64, bin < 64).
// Call the tasks from simulation-only "trace tap" blocks, e.g.
//   `ifndef SYNTHESIS
//   always @(posedge clk) if (act_we) trace_val(`TR_ACT(lay), act_ch, act_bin, 10, $signed(act_wdata));
//   `endif
// Under SYNTHESIS the tasks are empty and the store does not exist.
//=============================================================================
`ifndef SYNTHESIS
localparam integer TRC_N = 128 * 64 * 64;         // [id][ch][bin]
reg signed [63:0] trc_raw  [0:TRC_N-1];           // value * 2^frac
reg        [7:0]  trc_frc  [0:TRC_N-1];           // frac of the element
integer           trc_stp  [0:TRC_N-1];           // run stamp: element valid if trc_stp == trc_run
reg        [63:0] trc_bmp  [0:128*64-1];          // bitmaps [id][bin]
integer           trc_bstp [0:128*64-1];
integer           trc_istp [0:127];               // run stamp of the last write to tensor id (fast scan)
integer           trc_run;                        // run counter (incremented by trace_start)
integer           trc_cnt;                        // trace writes in the current run
initial begin trc_run = 0; trc_cnt = 0; end

task trace_start;
    begin
        trc_run = trc_run + 1;
        trc_cnt = 0;
    end
endtask

task trace_val(input [7:0] id, input [6:0] ch, input [6:0] bin, input [7:0] frac, input signed [63:0] v);
    integer i;
    begin
        if (id > 8'd127 || ch > 7'd63 || bin > 7'd63)
            $display("%t ce_core trace: element out of range (id %0d ch %0d bin %0d)", $time, id, ch, bin);
        else begin
            i = {13'd0, id[6:0], ch[5:0], bin[5:0]};
            trc_raw[i] = v; trc_frc[i] = frac; trc_stp[i] = trc_run; trc_istp[id[6:0]] = trc_run;
            trc_cnt = trc_cnt + 1;
        end
    end
endtask

task trace_bits(input [7:0] id, input [6:0] bin, input [63:0] bits);
    integer i;
    begin
        if (id > 8'd127 || bin > 7'd63)
            $display("%t ce_core trace: bitmap out of range (id %0d bin %0d)", $time, id, bin);
        else begin
            i = {19'd0, id[6:0], bin[5:0]};
            trc_bmp[i] = bits; trc_bstp[i] = trc_run; trc_istp[id[6:0]] = trc_run;
            trc_cnt = trc_cnt + 1;
        end
    end
endtask
`else
task trace_start; begin end endtask
task trace_val(input [7:0] id, input [6:0] ch, input [6:0] bin, input [7:0] frac, input signed [63:0] v); begin end endtask
task trace_bits(input [7:0] id, input [6:0] bin, input [63:0] bits); begin end endtask
`endif
