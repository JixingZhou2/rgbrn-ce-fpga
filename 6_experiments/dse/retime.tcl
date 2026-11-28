# Static re-timing of a ROUTED out-of-context checkpoint at another clock period.
# No re-placement and no re-routing: the same routed netlist is analysed against a new clock constraint.
# The constraint file is generated with exactly the formulas of route_from_synth.tcl / build.tcl:
#   setup uncertainty = 2 % of the period, input/output max delay = 10 % of the period, min delays = 0,
#   propagated clock, HD.CLK_SRC = BUFGCE_X0Y48.
# usage: vivado -mode batch -source retime.tcl -tclargs <routed.dcp> <period_ns> <fresh out dir>
if {[llength $argv] != 3} {error "usage: -tclargs <routed.dcp> <period_ns> <out_dir>"}
lassign $argv ckpt period out
set clock_site BUFGCE_X0Y48
set ckpt [file normalize $ckpt]
set out [file normalize $out]
if {![file isfile $ckpt]} {error "routed checkpoint not found: $ckpt"}
if {[file exists $out]} {error "Refusing to overwrite an existing directory: $out"}
file mkdir $out
set constraints [file join $out timing.xdc]
set handle [open $constraints w]
puts $handle [format {create_clock -name clk -period %.6f [get_ports clk]} $period]
puts $handle [format {set_property HD.CLK_SRC %s [get_ports clk]} $clock_site]
puts $handle {set_propagated_clock [get_clocks clk]}
puts $handle [format {set_clock_uncertainty -setup %.6f [get_clocks clk]} [expr {$period*0.02}]]
puts $handle [format {set_input_delay -clock clk -max %.6f [get_ports -filter {DIRECTION == IN && NAME != clk}]} [expr {$period*0.10}]]
puts $handle {set_input_delay -clock clk -min 0.000000 [get_ports -filter {DIRECTION == IN && NAME != clk}]}
puts $handle [format {set_output_delay -clock clk -max %.6f [all_outputs]} [expr {$period*0.10}]]
puts $handle {set_output_delay -clock clk -min 0.000000 [all_outputs]}
close $handle
open_checkpoint $ckpt
reset_timing -invalid -clock_reservation
read_xdc -mode out_of_context [list $constraints]
if {[llength [get_clocks]] != 1 || [get_property PERIOD [get_clocks clk]] != $period} {
    error "Clock constraint does not match the requested period"
}
report_clocks -file [file join $out clocks.rpt]
report_timing_summary -delay_type min_max -report_unconstrained -check_timing_verbose -max_paths 20 -file [file join $out timing_retimed.rpt]
report_route_status -file [file join $out route_status.rpt]
set registers [all_registers -clock clk -cells]
report_timing -from $registers -to $registers -delay_type max -path_type full_clock_expanded -max_paths 10 -file [file join $out internal_setup_paths.rpt]
report_timing -from $registers -to $registers -delay_type min -path_type full_clock_expanded -max_paths 10 -file [file join $out internal_hold_paths.rpt]
set wns [get_property SLACK [get_timing_paths -delay_type max -max_paths 1]]
set whs [get_property SLACK [get_timing_paths -delay_type min -max_paths 1]]
set iwns [get_property SLACK [get_timing_paths -from $registers -to $registers -delay_type max -max_paths 1]]
set iwhs [get_property SLACK [get_timing_paths -from $registers -to $registers -delay_type min -max_paths 1]]
set handle [open [file join $out retime_result.json] w]
puts $handle [format {{"status":"COMPLETED","input_checkpoint":"%s","period_ns":%s,"setup_slack_ns":%s,"hold_slack_ns":%s,"internal_setup_slack_ns":%s,"internal_hold_slack_ns":%s,"note":"static re-timing of the routed netlist; no re-placement or re-routing"}} $ckpt $period $wns $whs $iwns $iwhs]
close $handle
puts "CF-RETIME-COMPLETED: period=$period setup_slack=$wns hold_slack=$whs internal_setup=$iwns internal_hold=$iwhs out=$out"
close_design
