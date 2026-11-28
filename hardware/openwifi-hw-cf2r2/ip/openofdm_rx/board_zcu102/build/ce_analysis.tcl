# ce_analysis.tcl -- resources and timing of the channel-estimation module in the routed ZCU102 design
# (batch Vivado on a copy of the impl_1 routed checkpoint; the project is not opened)
#   util_ce_hier.rpt   chan_est_inst hierarchy, 3 levels (u_core / u_rtl / PEs, pre/post-processing, SNR estimator)
#   util_pe0.rpt       one PE (g_pe[0].u_pe) in detail
#   util_rx_hier.rpt   openofdm_rx hierarchy, 2 levels (dot11_i children: sync_short / sync_long / equalizer / decoder ...)
#   util_top_hier.rpt  whole design to the depth of chan_est_inst
#   timing_ce_*.rpt    worst paths inside the CE module, into it and out of it; timing_top.rpt worst paths of the design
#   power_hier.rpt     power by hierarchy
#
# usage (batch Vivado 2025.2; the routed checkpoint is only copied, never modified):
#   vivado -mode batch -source ce_analysis.tcl -tclargs -dcp <routed.dcp> -out <report dir>
#   -dcp  routed checkpoint of a ZCU102 board design (block design "system" with the cells
#         openofdm_rx_0 and clk_wiz_0, as created by build_zcu102.tcl and build_zcu102_jtag.tcl)
#   -out  report directory (created if missing)
# Portable release: the workstation-specific checkpoint/output paths of the original script
# became the two arguments above.
set DCP ""
set OUT ""
if {[llength $argv] % 2} {error "Expected -dcp/-out value pairs"}
foreach {key value} $argv {
    switch -- $key {
        -dcp    {set DCP [file normalize $value]}
        -out    {set OUT [file normalize $value]}
        default {error "Unknown option: $key"}
    }
}
if {$DCP eq "" || $OUT eq ""} {error "usage: -tclargs -dcp <routed.dcp> -out <report dir>"}
if {![file isfile $DCP]} {error "routed checkpoint not found: $DCP"}
file mkdir $OUT
set LOGF [open $OUT/ce_analysis_log.txt w]
proc L {m} { global LOGF; puts $LOGF "[clock format [clock seconds] -format {%H:%M:%S}] $m"; flush $LOGF; puts "== $m" }
if {[info exists ::env(NoDefaultCurrentDirectoryInExePath)]} { unset ::env(NoDefaultCurrentDirectoryInExePath) }

file copy -force $DCP $OUT/system_wrapper_routed_copy.dcp
L "open_checkpoint"
open_checkpoint $OUT/system_wrapper_routed_copy.dcp
set ce  [get_cells -hier -filter {NAME =~ *equalizer_inst/chan_est_inst}]
set rx  [get_cells -hier -filter {NAME =~ *openofdm_rx_0/inst}]
set d11 [get_cells -hier -filter {NAME =~ *openofdm_rx_0/inst/dot11_i}]
L "chan_est cell: $ce"
L "receiver cell: $rx"

# ---- utilization ----
report_utilization -hierarchical -hierarchical_depth 3 -cells $ce -file $OUT/util_ce_hier.rpt
report_utilization -cells $ce -file $OUT/util_ce.rpt
set pe0 [get_cells -quiet $ce/u_core/u_rtl/g_pe\[0\].u_pe]
if {$pe0 ne ""} { report_utilization -hierarchical -hierarchical_depth 2 -cells $pe0 -file $OUT/util_pe0.rpt; L "pe0: $pe0" }
report_utilization -hierarchical -hierarchical_depth 2 -cells $rx -file $OUT/util_rx_hier.rpt
report_utilization -hierarchical -hierarchical_depth 6 -file $OUT/util_top_hier.rpt
report_utilization -cells $rx -file $OUT/util_rx.rpt

# primitive counts of the CE module (LUT / FF / DSP / RAM / SRL)
set prims [get_cells -hier -filter "NAME =~ $ce/* && IS_PRIMITIVE"]
set cnt [dict create]
foreach c $prims { set g [get_property PRIMITIVE_GROUP $c]; set s [get_property PRIMITIVE_SUBGROUP $c]; dict incr cnt "$g/$s" }
set fp [open $OUT/prims_ce.txt w]
foreach k [lsort [dict keys $cnt]] { puts $fp "[format %8d [dict get $cnt $k]]  $k" }
close $fp
L "CE primitives: [llength $prims]"

# ---- timing ----
set ceregs [get_cells -hier -filter "NAME =~ $ce/* && IS_SEQUENTIAL"]
L "CE sequential cells: [llength $ceregs]"
report_timing -from $ceregs -to $ceregs -max_paths 8 -sort_by slack -file $OUT/timing_ce_internal.rpt
report_timing -from $ceregs -max_paths 4 -sort_by slack -file $OUT/timing_ce_from.rpt
report_timing -to $ceregs -max_paths 4 -sort_by slack -file $OUT/timing_ce_to.rpt
report_timing -max_paths 8 -sort_by slack -file $OUT/timing_top.rpt
report_timing_summary -no_detailed_paths -file $OUT/timing_summary_short.rpt
set p [get_timing_paths -from $ceregs -to $ceregs -max_paths 1]
L "CE internal worst slack: [get_property SLACK $p] (start [get_property STARTPOINT_PIN $p] end [get_property ENDPOINT_PIN $p] logic levels [get_property LOGIC_LEVELS $p])"
set p [get_timing_paths -max_paths 1]
L "design worst slack: [get_property SLACK $p] (start [get_property STARTPOINT_PIN $p] end [get_property ENDPOINT_PIN $p])"
set clk [get_clocks clk_out1_system_clk_wiz_0_0]
L "clock [get_property NAME $clk] period [get_property PERIOD $clk]"
# achievable frequency estimate of the CE module: period - worst internal slack
set ws [get_property SLACK [get_timing_paths -from $ceregs -to $ceregs -max_paths 1]]
L "CE internal min period estimate: [expr {[get_property PERIOD $clk] - $ws}] ns"

# ---- power by hierarchy ----
catch {report_power -hierarchical_depth 8 -file $OUT/power_hier.rpt}
L "CE-ANALYSIS-DONE"
close $LOGF
file delete -force $OUT/system_wrapper_routed_copy.dcp
exit 0
