// SPDX-License-Identifier: Apache-2.0
`timescale 1ns / 1ps
//=============================================================================
// psfree_reset.v -- MMCM-locked + cycle-counter self-reset for a PS-free PL
//
// Replaces proc_sys_reset/pl_resetn0: no PS signal is used.  The reset is
// asserted asynchronously while mmcm_locked is low (the MMCM output clock may
// not even be running yet) and released synchronously HOLD_CYCLES clocks after
// lock.  Both polarities are provided:
//   aresetn (active low)  -> AXI interconnect / slave / IP aresetn inputs
//   reset   (active high) -> CE-domain ce_reset (as rst_200/peripheral_reset)
//
// While !mmcm_locked the release counter is held at 0 and the reset asserted,
// so a later loss of lock re-asserts reset and restarts the release count.
// A plain Verilog top file is required for an IP-integrator module reference.
//=============================================================================
module psfree_reset #(
    parameter integer HOLD_CYCLES = 511
) (
    (* X_INTERFACE_INFO = "xilinx.com:signal:clock:1.0 clk CLK" *)
    (* X_INTERFACE_PARAMETER = "ASSOCIATED_RESET aresetn" *)
    input  wire clk,
    input  wire mmcm_locked,
    (* X_INTERFACE_INFO = "xilinx.com:signal:reset:1.0 aresetn RST" *)
    (* X_INTERFACE_PARAMETER = "POLARITY ACTIVE_LOW" *)
    output wire aresetn,
    (* X_INTERFACE_INFO = "xilinx.com:signal:reset:1.0 reset RST" *)
    (* X_INTERFACE_PARAMETER = "POLARITY ACTIVE_HIGH" *)
    output wire reset
);
    // 10-bit release counter: HOLD_CYCLES must be 0..1023
    localparam [9:0] HOLD = HOLD_CYCLES;

    reg [9:0] cnt;
    reg       rstn_q;

    always @(posedge clk or negedge mmcm_locked) begin
        if (!mmcm_locked) begin
            cnt    <= 10'd0;
            rstn_q <= 1'b0;
        end else if (cnt == HOLD) begin
            cnt    <= cnt;
            rstn_q <= 1'b1;
        end else begin
            cnt    <= cnt + 10'd1;
            rstn_q <= 1'b0;
        end
    end

    assign aresetn = rstn_q;
    assign reset   = ~rstn_q;
endmodule