# SPDX-License-Identifier: Apache-2.0
# zcu102_bnn.xdc -- ZCU102 (xczu9eg-ffvb1156-2-e, board part zcu102 3.4) top-level pins of system_wrapper
#   user_si570_sysclk : on-board USER_SI570 programmable differential clock, 300 MHz at power-up (bank 64, 1.2 V)
#                       -> clk_wiz_0 (MMCM) -> 100 MHz PL clock of openofdm_rx, the bridge, AXI DMA and the PS AXI ports
#                       (the 300 MHz input clock is created by the clk_wiz_0 IP constraints)
#   led_8bits         : GPIO LEDs DS38..DS45 (bank 44, 3.3 V), driven by ofdm_rx_dma_bridge
# pins and I/O standards as in the board file (board.xml of zcu102 3.4: user_si570_sysclk, led_8bits)

set_property PACKAGE_PIN AL8 [get_ports user_si570_sysclk_clk_p]
set_property PACKAGE_PIN AL7 [get_ports user_si570_sysclk_clk_n]
set_property IOSTANDARD DIFF_SSTL12 [get_ports user_si570_sysclk_clk_p]
set_property IOSTANDARD DIFF_SSTL12 [get_ports user_si570_sysclk_clk_n]

set_property PACKAGE_PIN AG14 [get_ports {led_8bits[0]}]
set_property PACKAGE_PIN AF13 [get_ports {led_8bits[1]}]
set_property PACKAGE_PIN AE13 [get_ports {led_8bits[2]}]
set_property PACKAGE_PIN AJ14 [get_ports {led_8bits[3]}]
set_property PACKAGE_PIN AJ15 [get_ports {led_8bits[4]}]
set_property PACKAGE_PIN AH13 [get_ports {led_8bits[5]}]
set_property PACKAGE_PIN AH14 [get_ports {led_8bits[6]}]
set_property PACKAGE_PIN AL12 [get_ports {led_8bits[7]}]
set_property IOSTANDARD LVCMOS33 [get_ports {led_8bits[*]}]
# LEDs are status indicators without timing relation to any clock
set_false_path -to [get_ports {led_8bits[*]}]
