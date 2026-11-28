# Reuse an immutable synthesized DCP without repeating synthesis.
# vivado -mode batch -source route_from_synth.tcl -tclargs \
#   -input .../synthesized.dcp -period 5 -out .../fresh_route_directory
set root [file normalize [file join [file dirname [info script]] ..]]
set opts [dict create -input {} -period 5 -clock-site BUFGCE_X0Y48 -out {}]
if {[llength $argv] % 2} {error "Expected option/value pairs"}
foreach {key value} $argv {
    if {![dict exists $opts $key]} {error "Unknown option $key"}
    dict set opts $key $value
}
set input [file normalize [dict get $opts -input]]
set period [dict get $opts -period]
set clock_site [dict get $opts -clock-site]
if {![regexp {^BUFGCE_X[0-9]+Y[0-9]+$} $clock_site]} {error "Clock source must name a BUFGCE site on the target device"}
if {![file isfile $input] || [file extension $input] ne ".dcp"} {error "-input must name a completed synthesis DCP"}
if {![string is double -strict $period] || $period <= 0} {error "Clock period must be positive"}
set out [dict get $opts -out]
if {$out eq {}} {
    set out [file join $root project route_[clock format [clock seconds] -format %Y%m%d_%H%M%S]]
}
set out [file normalize $out]
if {[file exists $out]} {error "Refusing to overwrite an existing route directory: $out"}
set workspace [file dirname [file dirname $root]]
set under_new [string first [string tolower ${root}/] [string tolower ${out}/]]
set under_verification [string first [string tolower [file join $workspace verification]/] [string tolower ${out}/]]
# Portable release: generated routes may also live in the repository's 4_fpga directory (as for build.tcl), so
# multi-GB run outputs stay outside the hardware source tree.
set under_release [string first [string tolower [file normalize [file join $workspace .. 4_fpga]]/] [string tolower ${out}/]]
if {$under_new != 0 && $under_verification != 0 && $under_release != 0} {error "Route output must be in the new project, the repository 4_fpga directory, or workspace verification"}
# The original workspace defaulted to a machine-specific Anaconda path; this release always requires CF_PYTHON
# (Python 3.11+) so the tree stays portable.
if {![info exists ::env(CF_PYTHON)] || $::env(CF_PYTHON) eq {}} {error "Set CF_PYTHON to a Python 3.11+ executable"}
set python $::env(CF_PYTHON)
if {![file isfile $python]} {error "Set CF_PYTHON to a Python 3.11+ executable"}
file mkdir $out
set reports [file join $out reports]
file mkdir $reports
set frozen [file join $out input_synthesized.dcp]
set hashcode {import hashlib,sys; print(hashlib.file_digest(open(sys.argv[1],'rb'),'sha256').hexdigest())}
set before_hash [exec $python -E -B -c $hashcode $input]
file copy $input $frozen
set copied_hash [exec $python -E -B -c $hashcode $frozen]
set after_hash [exec $python -E -B -c $hashcode $input]
if {$before_hash ne $copied_hash || $before_hash ne $after_hash} {error "Synthesis checkpoint changed during capture"}
foreach name {source_manifest.json build_config.json pipeline_source_comparison.json} {
    set metadata [file join [file dirname $input] $name]
    if {[file isfile $metadata]} {file copy $metadata [file join $out synthesis_$name]}
}
file copy [info script] [file join $out route_workflow.tcl]
set constraints [file join $out timing.xdc]
set handle [open $constraints w]
puts $handle [format {create_clock -name clk -period %.6f [get_ports clk]} $period]
puts $handle [format {set_property HD.CLK_SRC %s [get_ports clk]} $clock_site]
puts $handle {set_propagated_clock [get_clocks clk]}
# Additional setup margin does not override the same-edge hold clock model.
puts $handle [format {set_clock_uncertainty -setup %.6f [get_clocks clk]} [expr {$period*0.02}]]
puts $handle [format {set_input_delay -clock clk -max %.6f [get_ports -filter {DIRECTION == IN && NAME != clk}]} [expr {$period*0.10}]]
puts $handle {set_input_delay -clock clk -min 0.000000 [get_ports -filter {DIRECTION == IN && NAME != clk}]}
puts $handle [format {set_output_delay -clock clk -max %.6f [all_outputs]} [expr {$period*0.10}]]
puts $handle {set_output_delay -clock clk -min 0.000000 [all_outputs]}
close $handle
set handle [open [file join $out route_input.json] w]
puts $handle [format {{"input_checkpoint":"%s","checkpoint_sha256":"%s","period_ns":%s,"mode":"out_of_context","clock_site":"%s","old_timing_constraints_reset":true,"false_paths":false,"multicycle_paths":false,"io_delay_fraction":0.10,"clock_uncertainty_fraction":0.02,"clock_uncertainty_scope":"setup_only","hold_uncertainty_model":"vivado_default"}} $input $before_hash $period $clock_site]
close $handle
open_checkpoint $frozen
if {[llength [get_sites -quiet $clock_site]] != 1} {error "Clock source site does not exist on the target device: $clock_site"}
if {[llength [get_cells -hierarchical -filter {IS_BLACKBOX == 1}]]} {error "Input synthesis checkpoint contains black-box cells"}
# Clear every inherited constraint, including invalid constraints, before the
# selected period and explicit min/max IO delays are reloaded.
reset_timing -invalid -clock_reservation
read_xdc -mode out_of_context [list $constraints]
if {[llength [get_clocks]] != 1 || [get_property PERIOD [get_clocks clk]] != $period} {
    error "Clock constraint does not match requested route period"
}
report_clocks -file [file join $reports clocks.rpt]
report_utilization -file [file join $reports utilization_input_synth_flat.rpt]
check_timing -verbose -file [file join $reports check_timing_before_route.rpt]
opt_design
report_utilization -file [file join $reports utilization_opt_flat.rpt]
write_checkpoint [file join $out optimized.dcp]
place_design
phys_opt_design
route_design
write_checkpoint [file join $out routed.dcp]
report_route_status -file [file join $reports route_status.rpt]
report_utilization -hierarchical -file [file join $reports utilization_route.rpt]
report_utilization -file [file join $reports utilization_route_flat.rpt]
report_timing_summary -delay_type min_max -report_unconstrained -check_timing_verbose -max_paths 20 -file [file join $reports timing_route.rpt]
report_timing -delay_type max -path_type full_clock_expanded -max_paths 20 -file [file join $reports setup_paths.rpt]
report_timing -delay_type min -path_type full_clock_expanded -max_paths 20 -file [file join $reports hold_paths.rpt]
set registers [all_registers -clock clk -cells]
report_timing -from $registers -to $registers -delay_type max -path_type full_clock_expanded -max_paths 20 -file [file join $reports internal_setup_paths.rpt]
report_timing -from $registers -to $registers -delay_type min -path_type full_clock_expanded -max_paths 20 -file [file join $reports internal_hold_paths.rpt]
report_property [get_clocks clk] -file [file join $reports clock_properties.rpt]
report_property [get_ports clk] -file [file join $reports clock_port_properties.rpt]
report_property [get_sites $clock_site] -file [file join $reports clock_site_properties.rpt]
set propagated [expr {[get_property IS_PROPAGATED [get_clocks clk]] ? "true" : "false"}]
set virtual [expr {[get_property IS_VIRTUAL [get_clocks clk]] ? "true" : "false"}]
set handle [open [file join $out clock_context.json] w]
puts $handle [format {{"port":"clk","clock":"clk","hd_clk_src":"%s","propagated":%s,"is_virtual":%s,"period_ns":%s,"site_exists":true,"clock_region":"%s","source_kind":"external_global_ooc"}} [get_property HD.CLK_SRC [get_ports clk]] $propagated $virtual [get_property PERIOD [get_clocks clk]] [get_clock_regions -of_objects [get_sites $clock_site]]]
close $handle
report_pulse_width -all_violators -file [file join $reports pulse_width.rpt]
check_timing -verbose -file [file join $reports check_timing_route.rpt]
report_drc -file [file join $reports drc.rpt]
set maxpath [get_timing_paths -delay_type max -max_paths 1]
set minpath [get_timing_paths -delay_type min -max_paths 1]
if {[llength $maxpath] == 0 || [llength $minpath] == 0} {error "No constrained setup/hold paths found"}
set wns [get_property SLACK $maxpath]
set whs [get_property SLACK $minpath]
set internal_wns [get_property SLACK [get_timing_paths -from $registers -to $registers -delay_type max -max_paths 1]]
set internal_whs [get_property SLACK [get_timing_paths -from $registers -to $registers -delay_type min -max_paths 1]]
set ram18 [llength [get_cells -hierarchical -filter {REF_NAME == RAMB18E2}]]
set ram36 [llength [get_cells -hierarchical -filter {REF_NAME == RAMB36E2}]]
set dsps [llength [get_cells -hierarchical -filter {REF_NAME == DSP48E2}]]
set blackboxes [llength [get_cells -quiet -hierarchical -filter {IS_BLACKBOX == 1}]]
set luts [llength [get_cells -quiet -hierarchical -filter {REF_NAME =~ LUT*}]]
set ffs [llength [get_cells -quiet -hierarchical -filter {REF_NAME =~ FD*}]]
if {$ram18+$ram36 == 0} {error "No physical BRAM primitives remain in the routed design"}
set handle [open [file join $out route_result.json] w]
puts $handle [format {{"status":"COMPLETED","stage":"route","period_ns":%s,"setup_slack_ns":%s,"hold_slack_ns":%s,"internal_setup_slack_ns":%s,"internal_hold_slack_ns":%s,"RAMB18E2":%d,"RAMB36E2":%d,"DSP48E2":%d,"blackbox_count":%d,"LUT_primitives":%d,"FF_primitives":%d,"timing_reports_require_review":true}} $period $wns $whs $internal_wns $internal_whs $ram18 $ram36 $dsps $blackboxes $luts $ffs]
close $handle
puts "CF-ROUTE-COMPLETED: setup_slack=$wns hold_slack=$whs RAMB18E2=$ram18 RAMB36E2=$ram36 DSP48E2=$dsps out=$out"
close_design
