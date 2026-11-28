# Program the PS-free V3 bitstream (zcu102_jtag_full.bit) on the ZCU102 PL; no campaign.
# Usage: vivado -mode batch -source program_pl.tcl -tclargs <path-to-zcu102_jtag_full.bit>
# (hw_server must run on localhost:3121; run_sc_power_campaign2.py passes the bitstream path.)
if {[llength $argv] < 1} { error "usage: program_pl.tcl <bitstream.bit>" }
set bit [lindex $argv 0]
if {![file exists $bit]} { error "bitstream not found: $bit" }
open_hw_manager
connect_hw_server -url localhost:3121
open_hw_target
set devs [get_hw_devices]
puts "DEVICES: $devs"
set dev ""
foreach d $devs { if {[string match "xczu9*" [get_property NAME $d]]} { set dev $d } }
if {$dev eq ""} { error "no xczu9 device" }
current_hw_device $dev
puts "PROGRAM: $bit"
set_property PROGRAM.FILE $bit $dev
program_hw_devices $dev
refresh_hw_device $dev
puts "PROGRAM-OK device=$dev"
close_hw_manager
exit 0