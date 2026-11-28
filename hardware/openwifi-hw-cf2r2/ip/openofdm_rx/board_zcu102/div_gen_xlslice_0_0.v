// SPDX-License-Identifier: Apache-2.0
`timescale 1 ps / 1 ps
// div_gen_xlslice_0_0.v -- RTL equivalent of the xlslice instance div_gen_xlslice_0_0 of ip_repo/div_gen_new
// (xilinx.com:ip:xlslice:1.0, DIN_WIDTH 56, DIN_FROM 55, DIN_TO 24: Dout = Din[55:24], the quotient field of the
// div_gen m_axis_dout_tdata). Used only by the ZCU102 block-design project (zcu102_bnn): xlslice is an IP-integrator
// IP whose synthesis cannot be made out-of-context, and IP inside an RTL module reference is synthesized out of context.
module div_gen_xlslice_0_0 (
    input  wire [55:0] Din,
    output wire [31:0] Dout
);
    assign Dout = Din[55:24];
endmodule
