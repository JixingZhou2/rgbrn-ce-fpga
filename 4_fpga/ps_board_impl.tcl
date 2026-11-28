# SPDX-License-Identifier: Apache-2.0
# Implement the PS-based receiver built by build_zcu102.tcl in RTL mode.
# Arguments: project.xpr v3|mixed synth|route report_directory
if {[llength $argv] != 4} { error "Expected project.xpr weights stage report_directory" }
lassign $argv project weights stage out
if {$weights ni {v3 mixed} || $stage ni {synth route}} { error "Invalid board weights or stage" }
if {[version -short] ne "2025.2"} { error "Vivado 2025.2 is required for this build" }
open_project $project
config_ip_cache -disable_cache
set synth [get_runs synth_1]
set impl [get_runs impl_1]
set_property AUTO_INCREMENTAL_CHECKPOINT 0 $synth
set_property STEPS.OPT_DESIGN.ARGS.DIRECTIVE Explore $impl
if {$stage eq "synth"} {
    launch_runs synth_1 -jobs 1
    wait_on_run synth_1
    if {[get_property PROGRESS $synth] ne "100%"} { error "Board synthesis failed" }
    close_project
    puts "PS-BOARD-SYNTHESIZED"
    exit 0
}

file mkdir $out
set run_dir [get_property DIRECTORY $impl]
if {$weights eq "v3"} {
    set_property STEPS.PLACE_DESIGN.ARGS.DIRECTIVE Auto_1 $impl
    set_property STEPS.PHYS_OPT_DESIGN.IS_ENABLED 1 $impl
    set_property STEPS.PHYS_OPT_DESIGN.ARGS.DIRECTIVE AggressiveExplore $impl
    set_property STEPS.ROUTE_DESIGN.ARGS.DIRECTIVE NoTimingRelaxation $impl
    launch_runs impl_1 -to_step route_design -jobs 1
    wait_on_run impl_1
    set routed $run_dir/system_wrapper_routed.dcp
    if {![file isfile $routed]} { error "Project routing failed; inspect $run_dir/runme.log" }
    close_project
    open_checkpoint $routed
} else {
    launch_runs impl_1 -to_step opt_design -jobs 1
    wait_on_run impl_1
    set optimized $run_dir/system_wrapper_opt.dcp
    if {![file isfile $optimized]} { error "Project optimization failed; inspect $run_dir/runme.log" }
    close_project
    set_param general.maxThreads 4
    open_checkpoint $optimized
    place_design -directive AltSpreadLogic_high
    write_checkpoint -force [file join $out placed.dcp]
    phys_opt_design -directive AggressiveExplore
    route_design -directive AlternateCLBRouting
    write_checkpoint -force [file join $out routed.dcp]
}

report_timing_summary -max_paths 20 -report_unconstrained -file [file join $out timing_summary.rpt]
report_bus_skew -warn_on_violation -file [file join $out bus_skew.rpt]
report_route_status -file [file join $out route_status.rpt]
report_utilization -file [file join $out utilization.rpt]
report_utilization -hierarchical -hierarchical_depth 10 -file [file join $out utilization_hier.rpt]
report_clocks -file [file join $out clocks.rpt]
report_drc -file [file join $out drc.rpt]
set f [open [file join $out netlist_facts.txt] w]
puts $f "part [get_property PART [current_design]]"
puts $f "PS8 [llength [get_cells -quiet -hierarchical -filter {REF_NAME == PS8}]]"
puts $f "black_boxes [llength [get_cells -quiet -hierarchical -filter {IS_BLACKBOX == 1}]]"
foreach name [lsort [get_clocks]] { puts $f "clock $name [get_property PERIOD $name]" }
close $f

set f [open [file join $out timing_summary.rpt] r]
set timing_report [read $f]
close $f
if {![string match "*All user specified timing constraints are met.*" $timing_report]} {
    error "Setup, hold or pulse-width timing did not close; inspect the routed reports"
}
write_bitstream -force [file join $out candidate.bit]
close_project
puts "PS-BOARD-IMPLEMENTED"
exit 0
