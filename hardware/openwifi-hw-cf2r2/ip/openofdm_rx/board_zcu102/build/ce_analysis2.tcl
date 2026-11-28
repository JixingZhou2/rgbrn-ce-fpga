# ce_analysis2.tcl -- second pass of the channel-estimator analysis on the routed ZCU102 design (batch Vivado on a copy
# of the impl_1 routed checkpoint; the project is not opened): the hierarchy below u_rtl (64 processing elements,
# SNR estimator, pre/post-processing blocks), the u_core children, and a per-module primitive count of the receiver.
#   util_rtl_hier.rpt   u_rtl and its children (depth 2)
#   util_core_hier.rpt  u_core and its children (depth 2)
#   util_eq_hier.rpt    equalizer_inst and its children (depth 2)
#   pe_stats.txt        LUT / FF / DSP statistics over the 64 PEs (min, max, mean, sum)
#   timing_ce_paths.txt worst 20 paths inside the CE module with source / destination modules
#
# usage (batch Vivado 2025.2; the routed checkpoint is only copied, never modified):
#   vivado -mode batch -source ce_analysis2.tcl -tclargs -dcp <routed.dcp> -out <report dir>
# Arguments as for ce_analysis.tcl (the workstation-specific paths of the original script
# became the two arguments).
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
set LOGF [open $OUT/ce_analysis2_log.txt w]
proc L {m} { global LOGF; puts $LOGF "[clock format [clock seconds] -format {%H:%M:%S}] $m"; flush $LOGF; puts "== $m" }
if {[info exists ::env(NoDefaultCurrentDirectoryInExePath)]} { unset ::env(NoDefaultCurrentDirectoryInExePath) }

file copy -force $DCP $OUT/system_wrapper_routed_copy2.dcp
L "open_checkpoint"
open_checkpoint $OUT/system_wrapper_routed_copy2.dcp
set ce  [get_cells -hier -filter {NAME =~ *equalizer_inst/chan_est_inst}]
set eq  [get_cells -hier -filter {NAME =~ *dot11_i/equalizer_inst}]
set rtl [get_cells -quiet $ce/u_core/u_rtl]
set core [get_cells -quiet $ce/u_core]
L "chan_est cell: $ce"
L "u_rtl cell: $rtl"

report_utilization -hierarchical -hierarchical_depth 2 -cells $rtl -file $OUT/util_rtl_hier.rpt
report_utilization -hierarchical -hierarchical_depth 2 -cells $core -file $OUT/util_core_hier.rpt
report_utilization -hierarchical -hierarchical_depth 2 -cells $eq -file $OUT/util_eq_hier.rpt
L "hierarchy reports written"

# ---- statistics over the 64 PEs (leaf primitives by REF_NAME; LUT = LUT1..LUT6 primitives, not LUT sites) ----
set penames {}
foreach c [get_cells -quiet $rtl/*] {
    set n [get_property NAME $c]
    if {[string match "*g_pe\[*\].u_pe" $n]} { lappend penames $n }
}
set penames [lsort -dictionary $penames]
L "PE cells: [llength $penames]"
set fp [open $OUT/pe_stats.txt w]
puts $fp "# pe  LUTprims  FF  DSP48E2  CARRY8  SRL  LUTRAM   (leaf primitives below each g_pe\[i\].u_pe of the routed design)"
set lutl {}; set ffl {}; set dspl {}
foreach pe $penames {
    set prims [get_cells -hier -filter "NAME =~ $pe/* && IS_PRIMITIVE"]
    set nlut 0; set nff 0; set ndsp 0; set ncar 0; set nsrl 0; set nram 0
    foreach c $prims {
        set r [get_property REF_NAME $c]
        if {[string match "LUT*" $r]} { incr nlut } \
        elseif {[string match "FD*" $r]} { incr nff } \
        elseif {$r eq "DSP_OUTPUT"} { incr ndsp } \
        elseif {$r eq "CARRY8"} { incr ncar } \
        elseif {[string match "SRL*" $r]} { incr nsrl } \
        elseif {[string match "RAM*" $r]} { incr nram }
    }
    set name [lindex [split $pe /] end]
    puts $fp "$name $nlut $nff $ndsp $ncar $nsrl $nram"
    lappend lutl $nlut; lappend ffl $nff; lappend dspl $ndsp
}
proc stats {l} {
    if {[llength $l] == 0} { return "none" }
    set s 0; foreach v $l { set s [expr {$s + $v}] }
    set sorted [lsort -integer $l]
    return [format "min %d max %d mean %.1f sum %d" [lindex $sorted 0] [lindex $sorted end] [expr {double($s) / [llength $l]}] $s]
}
puts $fp "# LUT prims: [stats $lutl]"
puts $fp "# FF       : [stats $ffl]"
puts $fp "# DSP48E2  : [stats $dspl]"
close $fp
L "PE LUT prims: [stats $lutl]"
L "PE FF: [stats $ffl]"
L "PE DSP48E2: [stats $dspl]"

# ---- DSP primitives of the CE module: DSP48E2 count (the DSP-group primitive count of pass 1 includes sub-primitives) ----
set dsp48 [get_cells -hier -filter "NAME =~ $ce/* && IS_PRIMITIVE && REF_NAME == DSP_OUTPUT"]
L "CE DSP48E2 blocks (DSP_OUTPUT sub-primitives): [llength $dsp48]"
set fp [open $OUT/prims_ce_ref.txt w]
set cnt [dict create]
foreach c [get_cells -hier -filter "NAME =~ $ce/* && IS_PRIMITIVE"] { dict incr cnt [get_property REF_NAME $c] }
foreach k [lsort [dict keys $cnt]] { puts $fp "[format %8d [dict get $cnt $k]]  $k" }
close $fp

# ---- worst paths inside the CE module with their modules ----
set ceregs [get_cells -hier -filter "NAME =~ $ce/* && IS_SEQUENTIAL"]
set paths [get_timing_paths -from $ceregs -to $ceregs -max_paths 20 -sort_by slack]
set fp [open $OUT/timing_ce_paths.txt w]
puts $fp "# slack_ns  data_path_ns  logic_levels  startpoint  ->  endpoint"
foreach p $paths {
    puts $fp [format "%.3f %.3f %d %s -> %s" [get_property SLACK $p] [get_property DATAPATH_DELAY $p] [get_property LOGIC_LEVELS $p] \
        [get_property STARTPOINT_PIN $p] [get_property ENDPOINT_PIN $p]]
}
close $fp
# paths from the CE module into the rest of the receiver and vice versa (first such path among the 60 worst)
set p ""
foreach q [get_timing_paths -from $ceregs -max_paths 60 -sort_by slack] { if {![string match *chan_est_inst* [get_property ENDPOINT_PIN $q]]} { set p $q; break } }
if {$p ne ""} { L "worst CE -> outside path: slack [get_property SLACK $p] [get_property STARTPOINT_PIN $p] -> [get_property ENDPOINT_PIN $p]" } else { L "CE -> outside: none among the 60 worst paths from the CE" }
set p ""
foreach q [get_timing_paths -to $ceregs -max_paths 60 -sort_by slack] { if {![string match *chan_est_inst* [get_property STARTPOINT_PIN $q]]} { set p $q; break } }
if {$p ne ""} { L "worst outside -> CE path: slack [get_property SLACK $p] [get_property STARTPOINT_PIN $p] -> [get_property ENDPOINT_PIN $p]" } else { L "outside -> CE: none among the 60 worst paths into the CE" }
L "CE-ANALYSIS2-DONE"
close $LOGF
file delete -force $OUT/system_wrapper_routed_copy2.dcp
exit 0
