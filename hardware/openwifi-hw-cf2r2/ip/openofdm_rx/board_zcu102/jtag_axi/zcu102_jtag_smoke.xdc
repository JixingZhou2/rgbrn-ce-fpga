# SPDX-License-Identifier: Apache-2.0
# zcu102_jtag_smoke.xdc -- clock/reset smoke test for the PS-free JTAG-to-AXI harness
#   user_si570_sysclk : on-board USER_SI570 programmable differential clock,
#                       300 MHz at power-up (bank 64, 1.2 V), AL8/AL7.
#   No LEDs in the smoke variant (LEDs belong to the full bridge design).
set_property PACKAGE_PIN AL8 [get_ports user_si570_sysclk_clk_p]
set_property PACKAGE_PIN AL7 [get_ports user_si570_sysclk_clk_n]
set_property IOSTANDARD DIFF_SSTL12 [get_ports user_si570_sysclk_clk_p]
set_property IOSTANDARD DIFF_SSTL12 [get_ports user_si570_sysclk_clk_n]
