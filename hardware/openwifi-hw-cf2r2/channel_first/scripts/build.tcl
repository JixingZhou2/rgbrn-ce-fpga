# Standalone OOC implementation; no board programming or original-project edits.
# vivado -mode batch -source build.tcl -tclargs -interface stream -period 5 -profile 64 -stage route
# -profile accepts one full-map bank count or 15 alternating full/mid counts.
# -params selects six exported model MEMs; omission uses this project's canonical model.
proc cf2_memory_inventory {out banks phase} {
    global engine_pe
    # Count actual primitive cells by map and spatial lane. Merely adding an
    # instance or an IP configuration is not proof that synthesis kept it.
    set counts [dict create]
    for {set m 0} {$m < 15} {incr m} {
        for {set s 0} {$s < 2} {incr s} {dict set counts ${m}_${s} 0}
    }
    set fd [open [file join $out map_bram_primitives_${phase}.tsv] w]
    puts $fd "name\tprimitive\tmap_index\tspatial_lane\tRAM18_equivalents"
    set total 0
    foreach cell [get_cells -quiet -hierarchical -filter {REF_NAME == RAMB18E2 || REF_NAME == RAMB36E2}] {
        set name [get_property NAME $cell]
        set ref [get_property REF_NAME $cell]
        set map -1
        set lane -1
        if {[regexp {g_map\[([0-7])\].*g_space\[([01])\]} $name -> number lane]} {
            set map [expr {2*$number}]
        } elseif {[regexp {g_engine\[([01])\].*u_engine.*g_mid\[([0-3])\].*u_mid.*g_space\[([01])\]} $name -> engine slot lane]} {
            set owners {{0 1 2 3} {4 5 6}}
            if {$slot >= [llength [lindex $owners $engine]]} {close $fd; error "Invalid grouped intermediate-map owner: $name"}
            set number [lindex $owners $engine $slot]
            set map [expr {2*$number+1}]
        }
        if {$map < 0} {close $fd; error "BRAM primitive has no CF2 map/lane identity: $name"}
        set equivalent [expr {$ref eq "RAMB36E2" ? 2 : 1}]
        dict incr counts ${map}_${lane} $equivalent
        incr total $equivalent
        puts $fd "$name\t$ref\t$map\t$lane\t$equivalent"
    }
    close $fd
    set rows {}
    set default_profile 1
    for {set m 0} {$m < 15} {incr m} {
        set required [expr {$m % 2 ? 4 : 64}]
        if {[lindex $banks $m] != $required} {set default_profile 0}
        for {set s 0} {$s < 2} {incr s} {
            set number [dict get $counts ${m}_${s}]
            if {$number <= 0} {error "Missing physical BMG map=$m spatial_lane=$s"}
            lappend rows [format {{"map_index":%d,"spatial_lane":%d,"RAM18_equivalents":%d}} $m $s $number]
        }
    }
    if {$default_profile} {
        for {set m 0} {$m < 15} {incr m} {
            set required [expr {$m % 2 ? 4 : 64}]
            for {set s 0} {$s < 2} {incr s} {
                if {[dict get $counts ${m}_${s}] != $required} {error "Default physical BMG map/lane count differs from 64/4: map=$m lane=$s"}
            }
        }
        if {$total != 1080} {error "Default CF2 maps require 1080 actual RAM18 equivalents, got $total"}
    }
    set fd [open [file join $out map_bram_inventory_${phase}.json] w]
    puts $fd [format {{"architecture":"channel_first_spatial2_grouped","spatial_lanes":2,"banks_per_lane":true,"engine_pe":[%s],"engine_owners":[[0,1,2,3],[4,5,6]],"phase":"%s","RAM18_equivalents":%d,"map_lanes":[%s]}} [join $engine_pe ,] $phase $total [join $rows ,]]
    close $fd
    return $total
}
set root [file normalize [file join [file dirname [info script]] ..]]
if {[file tail [file dirname $root]] ne "openwifi-hw-cf2r2"} {error "CF2 build must run from openwifi-hw-cf2r2/channel_first"}
set opts [dict create -engine-pe 64,64 -spatial-lanes 2 -top {} -interface core -period 5 -profile 64 -stage route -params {} -clock-site BUFGCE_X0Y48 -threads 1 -out {}]
if {[llength $argv] % 2} {error "Expected option/value pairs"}
foreach {key value} $argv {
    if {![dict exists $opts $key]} {error "Unknown option $key"}
    dict set opts $key $value
}
set engine_pe [split [dict get $opts -engine-pe] ,]
if {[llength $engine_pe]!=2} {error "-engine-pe requires two values"}
foreach value $engine_pe {if {$value ni {32 64}} {error "Each engine PE count must be 32 or 64"}}
set spatial_lanes [dict get $opts -spatial-lanes]
if {$spatial_lanes ne "2"} {error "CF2 requires -spatial-lanes 2; profile counts are per spatial lane"}
set interface [dict get $opts -interface]
if {$interface ni {core stream}} {error "Interface must be core or stream"}
set top [dict get $opts -top]
if {$top eq {}} {
    set top [expr {$interface eq "stream" ? "ce_cf_stream" : "ce_cf_accelerator"}]
}
set period [dict get $opts -period]
set stage [dict get $opts -stage]
set threads [dict get $opts -threads]
if {![string is integer -strict $threads] || $threads < 1 || $threads > 4} {error "-threads must be an integer from 1 to 4"}
set_param general.maxThreads $threads
set clock_site [dict get $opts -clock-site]
if {![regexp {^BUFGCE_X[0-9]+Y[0-9]+$} $clock_site]} {error "Clock source must name a BUFGCE site on the target device"}
if {![regexp {^[A-Za-z_][A-Za-z0-9_]*$} $top]} {error "Invalid top module name"}
if {![string is double -strict $period] || $period <= 0} {error "Clock period must be positive"}
if {$stage ni {prepare synth route}} {error "Stage must be prepare, synth, or route"}
set banks [split [dict get $opts -profile] {,:}]   ;# ':' for shells whose launcher splits arguments at commas
if {[llength $banks] == 1} {
    set full [lindex $banks 0]
    if {$full ni {1 2 4 8 16 32 64}} {error "Full-map bank count must be a power of two from 1 to 64"}
    set mid [expr {min($full,4)}]
    set banks {}
    for {set i 0} {$i < 15} {incr i} {
        lappend banks [expr {$i % 2 ? $mid : $full}]
    }
}
if {[llength $banks] != 15} {error "Profile must have 1 or 15 bank counts"}
for {set i 0} {$i < 15} {incr i} {
    set value [lindex $banks $i]
    if {$i % 2} {
        if {$value ni {1 2 4}} {error "Binary mid-map bank count at index $i must be 1, 2, or 4 (16 channels per bank)"}
    } elseif {$value ni {1 2 4 8 16 32 64}} {
        error "Full-map bank count at index $i must be a power of two from 1 to 64"
    }
}
set out [dict get $opts -out]
if {$out eq {}} {
    set out [file join $root project build_[clock format [clock seconds] -format %Y%m%d_%H%M%S]]
}
set out [file normalize $out]
if {[file exists $out]} {error "Refusing to overwrite an existing build directory: $out"}
set workspace [file dirname [file dirname $root]]
set under_new [string first [string tolower ${root}/] [string tolower ${out}/]]
set under_verification [string first [string tolower [file join $workspace verification]/] [string tolower ${out}/]]
# Portable release: generated builds may also live in the repository's 4_fpga
# directory so multi-GB run outputs stay outside the hardware source tree.
set under_release [string first [string tolower [file normalize [file join $workspace .. 4_fpga]]/] [string tolower ${out}/]]
if {$under_new != 0 && $under_verification != 0 && $under_release != 0} {error "Build output must be in the new project, the repository 4_fpga directory, or workspace verification"}
# The original workspace defaulted to a machine-specific Anaconda path; this
# release always requires CF_PYTHON (Python 3.11+) so the tree stays portable.
if {![info exists ::env(CF_PYTHON)] || $::env(CF_PYTHON) eq {}} {error "Set CF_PYTHON to a Python 3.11+ executable"}
set python $::env(CF_PYTHON)
if {![file isfile $python]} {error "Set CF_PYTHON to a Python 3.11+ executable"}
set capture [list $python -E -B [file join $root scripts capture_build_sources.py] --root $root --out $out --spatial-lanes $spatial_lanes --engine-pe [join $engine_pe ,]]
if {[dict get $opts -params] ne {}} {lappend capture --params [file normalize [dict get $opts -params]]}
puts [exec {*}$capture]
set source [file join $out source]
set reports [file join $out reports]
file mkdir $reports
create_project cf_ooc [file join $out p] -part xczu9eg-ffvb1156-2-e
set_property target_language Verilog [current_project]
set_property include_dirs [list [file join $source rtl] [file join $source rtl arithmetic]] [get_filesets sources_1]
foreach xci [glob [file join $source ip cf_bram* *.xci]] {
    read_ip [list $xci]
    set_property GENERATE_SYNTH_CHECKPOINT false [get_files [list $xci]]
}
# Portable release: this repository ships only the .xci customizations (no
# pre-generated vendor output products), so the synthesis targets have to be
# generated before synth_design can elaborate the BMG instances.
if {$stage ne "prepare"} {
    generate_target synthesis [get_ips -quiet]
}
read_verilog -sv [list [file join $source rtl cf_pkg.sv]]
foreach path [concat [glob -nocomplain [file join $source rtl arithmetic *.sv]] [glob -nocomplain [file join $source rtl *.sv]]] {
    if {[file tail $path] ne "cf_pkg.sv"} {read_verilog -sv [list $path]}
}
# Binding SV array parameters in an explicit source wrapper also records the
# exact 15-layer profile in the build artifact rather than relying on CLI casts.
set wrapper [file join $out cf_profile_top.sv]
set handle [open $wrapper w]
if {$interface eq "stream"} {
    puts $handle {module cf_profile_top(
 input wire clk,rst,in_valid,out_ready,in_last,
 output wire in_ready,out_valid,out_last,input_protocol_error,
 input wire [31:0] in_y1,in_y2,in_tag,
 output wire [31:0] out_h,out_noise,out_tag,
 output wire [15:0] out_snr,out_g
);}
} else {
    puts $handle {module cf_profile_top(
 input wire clk,rst,in_valid,out_ready,
 output wire in_ready,out_valid,
 input wire [2047:0] in_y1,in_y2,
 input wire [31:0] in_tag,
 output wire [2047:0] out_h,
 output wire [31:0] out_noise,out_tag,
 output wire [15:0] out_snr,out_g
);}
}
puts $handle [format { %s #(.SPATIAL_LANES(2),.ENGINE_PE('{%s}),.BANKS('{%s})) u_core(.*);} $top [join $engine_pe ,] [join $banks ,]]
puts $handle {endmodule}
close $handle
read_verilog -sv [list $wrapper]
set_property top cf_profile_top [get_filesets sources_1]
set constraints [file join $out timing.xdc]
set handle [open $constraints w]
puts $handle [format {create_clock -name clk -period %.6f [get_ports clk]} $period]
puts $handle [format {set_property HD.CLK_SRC %s [get_ports clk]} $clock_site]
puts $handle {set_propagated_clock [get_clocks clk]}
# Additional design margin applies to setup. Hold keeps Vivado's physical
# clock/jitter model; an artificial same-edge margin can break fixed DSP paths.
puts $handle [format {set_clock_uncertainty -setup %.6f [get_clocks clk]} [expr {$period*0.02}]]
puts $handle [format {set_input_delay -clock clk -max %.6f [get_ports -filter {DIRECTION == IN && NAME != clk}]} [expr {$period*0.10}]]
puts $handle {set_input_delay -clock clk -min 0.000000 [get_ports -filter {DIRECTION == IN && NAME != clk}]}
puts $handle [format {set_output_delay -clock clk -max %.6f [all_outputs]} [expr {$period*0.10}]]
puts $handle {set_output_delay -clock clk -min 0.000000 [all_outputs]}
close $handle
read_xdc -mode out_of_context [list $constraints]
set handle [open [file join $out build_config.json] w]
puts $handle [format {{"architecture":"channel_first_spatial2_grouped","spatial_lanes":2,"banks_per_lane":true,"engine_pe":[%s],"engine_owners":[[0,1,2,3],[4,5,6]],"default_map_RAM18_equivalents":1080,"top":"%s","interface":"%s","synthesis_top":"cf_profile_top","period_ns":%s,"banks":[%s],"stage":"%s","mode":"out_of_context","clock_site":"%s","io_delay_fraction":0.10,"clock_uncertainty_fraction":0.02,"clock_uncertainty_scope":"setup_only","hold_uncertainty_model":"vivado_default","false_paths":false,"multicycle_paths":false,"synthesis_threads":%d}} [join $engine_pe ,] $top $interface $period [join $banks ,] $stage $clock_site $threads]
close $handle
if {$stage eq "prepare"} {
    puts "CF-BUILD-PREPARED: $out"
    close_project
    return
}
synth_design -top cf_profile_top -part xczu9eg-ffvb1156-2-e -mode out_of_context -flatten_hierarchy rebuilt
if {[llength [get_sites -quiet $clock_site]] != 1} {error "Clock source site does not exist on the target device: $clock_site"}
if {[llength [get_cells -hierarchical -filter {IS_BLACKBOX == 1}]]} {error "Synthesis contains black-box cells"}
write_checkpoint [file join $out synthesized.dcp]
set map_ram18 [cf2_memory_inventory $out $banks synth]
report_utilization -hierarchical -file [file join $reports utilization_synth.rpt]
report_utilization -file [file join $reports utilization_synth_flat.rpt]
report_timing_summary -delay_type min_max -report_unconstrained -check_timing_verbose -max_paths 20 -file [file join $reports timing_synth.rpt]
check_timing -verbose -file [file join $reports check_timing_synth.rpt]
if {$stage eq "route"} {
    opt_design
    place_design
    phys_opt_design
    route_design
    write_checkpoint [file join $out routed.dcp]
    set map_ram18 [cf2_memory_inventory $out $banks route]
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
}
set maxpath [get_timing_paths -delay_type max -max_paths 1]
set minpath [get_timing_paths -delay_type min -max_paths 1]
set wns [get_property SLACK $maxpath]
set whs [get_property SLACK $minpath]
set ram18 [llength [get_cells -hierarchical -filter {REF_NAME == RAMB18E2}]]
set ram36 [llength [get_cells -hierarchical -filter {REF_NAME == RAMB36E2}]]
set dsps [llength [get_cells -hierarchical -filter {REF_NAME == DSP48E2}]]
set blackboxes [llength [get_cells -quiet -hierarchical -filter {IS_BLACKBOX == 1}]]
set luts [llength [get_cells -quiet -hierarchical -filter {REF_NAME =~ LUT*}]]
set ffs [llength [get_cells -quiet -hierarchical -filter {REF_NAME =~ FD*}]]
if {$ram18+$ram36 == 0} {error "No physical BRAM primitives remain in the synthesized design"}
set handle [open [file join $out build_result.json] w]
puts $handle [format {{"architecture":"channel_first_spatial2_grouped","spatial_lanes":2,"banks_per_lane":true,"engine_pe":[%s],"engine_owners":[[0,1,2,3],[4,5,6]],"status":"COMPLETED","stage":"%s","period_ns":%s,"setup_slack_ns":%s,"hold_slack_ns":%s,"RAMB18E2":%d,"RAMB36E2":%d,"map_RAM18_equivalents":%d,"DSP48E2":%d,"blackbox_count":%d,"LUT_primitives":%d,"FF_primitives":%d,"timing_reports_require_review":true,"synthesis_threads":%d}} [join $engine_pe ,] $stage $period $wns $whs $ram18 $ram36 $map_ram18 $dsps $blackboxes $luts $ffs $threads]
close $handle
puts "CF-BUILD-COMPLETED: stage=$stage setup_slack=$wns hold_slack=$whs RAMB18E2=$ram18 RAMB36E2=$ram36 DSP48E2=$dsps out=$out"
close_project
