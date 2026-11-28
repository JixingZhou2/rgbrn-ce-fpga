# E6: hierarchical utilization of the routed PS-free board design (jtf3),
# to locate the channel-first CE engine subtree inside dot11_i and report its share.
#
# Usage: vivado -mode batch -source e6_hier_util.tcl -tclargs <system_wrapper_routed.dcp> <output-dir>
# The routed checkpoint is produced by 4_fpga/rebuild_board_psfree.ps1 (-weights v3, project directory
# <project>/zcu102_jtag.runs/impl_1/system_wrapper_routed.dcp) and is not distributed (about 100 MB).
# The reports written here contain host/path strings and are therefore not tracked; feed
# e6_hier_util.rpt to parse_e6_share.py.
if {[llength $argv] < 2} { error "usage: e6_hier_util.tcl <system_wrapper_routed.dcp> <output-dir>" }
set dcp [lindex $argv 0]
set out [lindex $argv 1]
file mkdir $out
set t0 [clock seconds]
open_checkpoint $dcp
puts "E6-CHECKPOINT opened in [expr {[clock seconds]-$t0}] s"
puts "E6-DESIGN [get_property TOP [current_design]] state [get_property DESIGN_STATE [current_design]]"
report_utilization -hierarchical -hierarchical_depth 10 -file $out/e6_hier_util.rpt
puts "E6-HIER-WRITTEN"
report_utilization -file $out/e6_flat_util.rpt
puts "E6-FLAT-WRITTEN"
# explicit sub-reports for the receiver subtree and the CE adapter (names fixed in RTL)
foreach cell {system_i/openofdm_rx_0/inst/dot11_i} {
    if {[llength [get_cells -quiet $cell]]} {
        report_utilization -cells $cell -file $out/e6_dot11_subtree.rpt
        puts "E6-SUBTREE $cell ok"
    } else {
        puts "E6-SUBTREE $cell missing"
    }
}
set dt [expr {[clock seconds]-$t0}]
puts "E6-DONE elapsed_s=$dt"
close_project
exit 0