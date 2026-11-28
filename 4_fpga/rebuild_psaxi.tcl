# SPDX-License-Identifier: Apache-2.0
# Standalone PS-to-PL responder used by the board bring-up gate.
# Run Vivado in a scratch working directory. Pass one fresh output directory.
if {[llength $argv] != 1} { error "Expected one fresh output directory" }
if {[version -short] ne "2025.2"} { error "Vivado 2025.2 is required for this build" }
set out [file normalize [lindex $argv 0]]
if {[file exists $out]} { error "Refusing to overwrite $out" }
create_project psaxi [file join $out project] -part xczu9eg-ffvb1156-2-e
create_bd_design system
set ps [create_bd_cell -type ip -vlnv xilinx.com:ip:zynq_ultra_ps_e:3.5 zynq_ultra_ps_e_0]
set_property -dict [list CONFIG.PSU__USE__M_AXI_GP0 1 CONFIG.PSU__MAXIGP0__DATA_WIDTH 32 \
    CONFIG.PSU__USE__M_AXI_GP1 0 \
    CONFIG.PSU__USE__S_AXI_GP0 0 CONFIG.PSU__USE__S_AXI_GP1 0 CONFIG.PSU__USE__S_AXI_GP2 0 \
    CONFIG.PSU__USE__S_AXI_GP3 0 CONFIG.PSU__USE__S_AXI_GP4 0 CONFIG.PSU__USE__S_AXI_GP5 0 \
    CONFIG.PSU__FPGA_PL0_ENABLE 1] $ps
set ctrl [create_bd_cell -type ip -vlnv xilinx.com:ip:axi_bram_ctrl axi_bram_ctrl_0]
set_property -dict [list CONFIG.SINGLE_PORT_BRAM 1 CONFIG.DATA_WIDTH 32] $ctrl
set mem [create_bd_cell -type ip -vlnv xilinx.com:ip:blk_mem_gen blk_mem_gen_0]
set_property -dict [list CONFIG.Memory_Type True_Dual_Port_RAM CONFIG.Write_Width_A 32 \
    CONFIG.Read_Width_A 32 CONFIG.Write_Depth_A 16384] $mem
connect_bd_intf_net [get_bd_intf_pins $ps/M_AXI_HPM0_FPD] [get_bd_intf_pins $ctrl/S_AXI]
connect_bd_intf_net [get_bd_intf_pins $ctrl/BRAM_PORTA] [get_bd_intf_pins $mem/BRAM_PORTA]
foreach pin [list $ctrl/s_axi_aclk $ps/maxihpm0_fpd_aclk $ps/maxihpm0_lpd_aclk] {
    connect_bd_net [get_bd_pins $ps/pl_clk0] [get_bd_pins $pin]
}
set constant [create_bd_cell -type ip -vlnv xilinx.com:ip:xlconstant xlconstant_0]
set_property -dict [list CONFIG.CONST_WIDTH 1 CONFIG.CONST_VAL 1] $constant
connect_bd_net [get_bd_pins $constant/dout] [get_bd_pins $ctrl/s_axi_aresetn]
assign_bd_address -offset 0xA0010000 -range 64K -target_address_space [get_bd_addr_spaces $ps/Data] \
    [get_bd_addr_segs $ctrl/S_AXI/Mem0] -force
validate_bd_design
save_bd_design
set bd [get_files system.bd]
make_wrapper -files $bd -top -import
set_property top system_wrapper [current_fileset]
update_compile_order -fileset sources_1
launch_runs impl_1 -to_step write_bitstream -jobs 1
wait_on_run impl_1
set run [get_runs impl_1]
set bit [file join [get_property DIRECTORY $run] system_wrapper.bit]
if {[get_property PROGRESS $run] ne "100%" || ![file isfile $bit]} { error "Responder implementation failed" }
open_run impl_1
report_timing_summary -file [file join $out timing_summary.rpt]
set f [open [file join $out timing_summary.rpt]]
set report [read $f]
close $f
if {![string match "*All user specified timing constraints are met.*" $report]} {
    error "Responder timing did not close"
}
file copy $bit [file join $out system_wrapper.bit]
close_project
puts "PSAXI-BOARD-IMPLEMENTED"
