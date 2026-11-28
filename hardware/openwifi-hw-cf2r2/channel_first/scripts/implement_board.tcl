# Assemble a previously verified/synthesized CF core into the real ZCU102 RX,
# PS and DMA design, then implement under its actual 100 MHz RX and 200/225/250 MHz CE clocks.
# All outputs are evidence: a successful Vivado route alone is NOT signoff.
# vivado -mode batch -source implement_board.tcl -tclargs \
#   -core <clean-export>/cf_profile_top_netlist.dcp -out <fresh-directory>
# -rebuild-board 1 resets only the RX module-reference and parent synthesis.
# -resume-board <successful-synth-directory> consumes its frozen board DCP.
# -resume-routed <route-directory> rebuilds reports from the routed DCP.
# -incremental <routed.dcp> supplies physical guidance for a complete new route.
# -threads defaults to 4 independently of -jobs (1/2 concurrent synthesis runs).
# Explicit implementation controls. Defaults preserve the previous commands.
proc cf_validate_physical_options {place phys route post resume} {
    if {$place ni {Default Explore}} {error "-place-directive must be Default or Explore"}
    if {$phys ni {Default Explore AggressiveFanoutOpt}} {error "-physopt-directive must be Default, Explore, or AggressiveFanoutOpt"}
    if {$route ni {Default Explore}} {error "-route-directive must be Default or Explore"}
    if {$post ni {None ExploreWithHoldFix}} {error "-postroute-physopt must be None or ExploreWithHoldFix"}
    if {$resume ne {} && ($place ne "Default" || $phys ne "Default" || $route ne "Default" || $post ne "None")} {
        error "-resume-routed only regenerates reports; physical directive overrides are prohibited"
    }
    return [list $place $phys $route $post]
}
proc cf_run_place {directive} {
    if {$directive eq "Default"} {place_design} else {place_design -directive $directive}
}
proc cf_run_postplace {directive} {
    if {$directive eq "Default"} {phys_opt_design} else {phys_opt_design -directive $directive}
}
proc cf_run_route {directive} {
    if {$directive eq "Default"} {route_design} else {route_design -directive $directive}
}
proc cf_current_slacks {label} {
    set result {}
    foreach type {max min} {
        set paths [get_timing_paths -delay_type $type -max_paths 1]
        if {[llength $paths] != 1} {error "Missing actual $type timing path for $label"}
        set slack [get_property SLACK $paths]
        if {![regexp {^[+-]?([0-9]+([.][0-9]*)?|[.][0-9]+)([eE][+-]?[0-9]+)?$} $slack]} {
            error "Non-finite $type timing measurement for $label: $slack"
        }
        dict set result $type $slack
    }
    return $result
}
proc cf_optional_postroute {directive} {
    global cf_out cf_reports cf_phase
    set before [cf_current_slacks first_route]
    set record [dict create status NOT_REQUESTED before_max [dict get $before max] before_min [dict get $before min] after_max [dict get $before max] after_min [dict get $before min] before_checkpoint {} before_sha {}]
    if {$directive eq "None"} {return $record}
    if {$directive ne "ExploreWithHoldFix"} {error "Unsupported post-route directive"}
    dict set record status SKIPPED_ALREADY_NONNEGATIVE_MAX_MIN
    if {[dict get $before max] >= 0 && [dict get $before min] >= 0} {return $record}
    set cf_phase save_before_postroute
    set baseline [file join $cf_out board_routed_before_postopt.dcp]
    write_checkpoint $baseline
    dict set record before_checkpoint $baseline
    dict set record before_sha [cf_capture_checkpoint $baseline [file join $cf_out board_before_postopt_binding.json]]
    report_timing -delay_type max -path_type full_clock_expanded -max_paths 10 -file [file join $cf_reports setup_before_postopt.rpt]
    report_timing -delay_type min -path_type full_clock_expanded -max_paths 10 -file [file join $cf_reports hold_before_postopt.rpt]
    set cf_phase postroute_physical_optimization
    phys_opt_design -directive ExploreWithHoldFix
    set cf_phase postroute_rerouting
    # Exactly one explicitly selected optimization/re-route attempt. No loop,
    # clock change, exception, or negative-slack acceptance is introduced.
    route_design -directive Explore -tns_cleanup
    set after [cf_current_slacks postroute_reroute]
    dict set record status EXECUTED_ONCE
    dict set record after_max [dict get $after max]
    dict set record after_min [dict get $after min]
    return $record
}
proc cf_save_postroute_record {record checkpoint_sha} {
    global cf_out
    set path_json null; set sha_json null; set optimize_json null; set route_json null
    if {[dict get $record before_checkpoint] ne {}} {
        set path_json [cf_json_string [dict get $record before_checkpoint]]
        set sha_json [cf_json_string [dict get $record before_sha]]
        set optimize_json [cf_json_string {phys_opt_design -directive ExploreWithHoldFix}]
        set route_json [cf_json_string {route_design -directive Explore -tns_cleanup}]
    }
    cf_write_text [file join $cf_out postroute_optimization.json] [format {{"schema_version":1,"status":%s,"signed_off":false,"before_setup_slack_ns":%s,"before_hold_slack_ns":%s,"after_setup_slack_ns":%s,"after_hold_slack_ns":%s,"before_checkpoint":%s,"before_checkpoint_sha256":%s,"final_checkpoint_sha256":%s,"optimization_command":%s,"reroute_command":%s,"constraints_changed":false}} [cf_json_string [dict get $record status]] [dict get $record before_max] [dict get $record before_min] [dict get $record after_max] [dict get $record after_min] $path_json $sha_json [cf_json_string $checkpoint_sha] $optimize_json $route_json]
}

set cf_root [file normalize [file join [file dirname [info script]] ..]]
if {[file tail $cf_root] ne "channel_first" || [file tail [file dirname $cf_root]] ne "openwifi-hw-cf2r2"} {error "CF2 board implementation requires its independent source tree"}
set cf_opts [dict create -project [file join $cf_root board_impl zcu102_channel_first.xpr] -core {} -out {} -jobs 2 -threads 4 -stage route -resume-board {} -resume-routed {} -rebuild-board 0 -incremental {} -ce-mhz 200 -place-directive Default -physopt-directive Default -route-directive Default -postroute-physopt None]
set cf_project_explicit 0
if {[llength $argv] % 2} {error "Expected option/value pairs"}
foreach {cf_key cf_value} $argv {
    if {![dict exists $cf_opts $cf_key]} {error "Unknown option: $cf_key"}
    dict set cf_opts $cf_key $cf_value
    if {$cf_key eq "-project"} {set cf_project_explicit 1}
}
set cf_project [file normalize [dict get $cf_opts -project]]
set cf_core [file normalize [dict get $cf_opts -core]]
set cf_out [dict get $cf_opts -out]
set cf_jobs [dict get $cf_opts -jobs]
set cf_threads [dict get $cf_opts -threads]
set cf_stage [dict get $cf_opts -stage]
set cf_ce_mhz [dict get $cf_opts -ce-mhz]
if {$cf_ce_mhz ni {200 225 250}} {error "-ce-mhz must be 200, 225, or 250"}
if {!$cf_project_explicit} {set cf_project [file join $cf_root board_impl_$cf_ce_mhz zcu102_channel_first.xpr]}
set cf_expected_core_period [expr {1000.0/$cf_ce_mhz}]
set cf_expected_rx_period 10.0
set cf_rebuild_board [dict get $cf_opts -rebuild-board]
if {$cf_rebuild_board ni {0 1}} {error "-rebuild-board must be 0 or 1"}
set cf_resume_board [dict get $cf_opts -resume-board]
if {$cf_resume_board ne {}} {set cf_resume_board [file normalize $cf_resume_board]}
set cf_resume_routed [dict get $cf_opts -resume-routed]
if {$cf_resume_routed ne {}} {set cf_resume_routed [file normalize $cf_resume_routed]}
if {$cf_resume_routed ne {} && ($cf_resume_board ne {} || $cf_stage ne "route")} {error "-resume-routed requires route stage and cannot be combined with -resume-board"}
if {$cf_rebuild_board && ($cf_resume_board ne {} || $cf_resume_routed ne {})} {error "-rebuild-board cannot be combined with checkpoint recovery"}
set cf_place_directive [dict get $cf_opts -place-directive]
set cf_physopt_directive [dict get $cf_opts -physopt-directive]
set cf_route_directive [dict get $cf_opts -route-directive]
set cf_postroute_physopt [dict get $cf_opts -postroute-physopt]
cf_validate_physical_options $cf_place_directive $cf_physopt_directive $cf_route_directive $cf_postroute_physopt $cf_resume_routed
set cf_incremental [dict get $cf_opts -incremental]
if {$cf_incremental ne {}} {
    set cf_incremental [file normalize $cf_incremental]
    if {![file isfile $cf_incremental] || [file extension $cf_incremental] ne ".dcp"} {error "-incremental requires an existing routed DCP"}
    if {$cf_stage ne "route" || $cf_resume_routed ne {}} {error "-incremental applies only to a new route, not report recovery"}
    if {[string first [string tolower ${cf_root}/] [string tolower $cf_incremental]] != 0} {error "Incremental reference must be inside the independent channel_first tree"}
}
if {$cf_out eq {}} {error "An explicit fresh -out directory is required"}
set cf_out [file normalize $cf_out]
if {![string is integer -strict $cf_jobs] || $cf_jobs < 1 || $cf_jobs > 2} {error "-jobs must be 1 or 2"}
if {![string is integer -strict $cf_threads] || $cf_threads < 1 || $cf_threads > 8} {error "-threads must be an integer from 1 to 8"}
if {$cf_stage ni {synth link route}} {error "-stage must be synth, link, or route"}
if {![file isfile $cf_project] || ($cf_stage ne "synth" && ![file isfile $cf_core])} {error "Project and (for link/route) completed clean core checkpoint are required"}
if {[string first [string tolower ${cf_root}/] [string tolower $cf_project]] != 0} {error "Only independent channel_first board projects are accepted"}
set cf_clock_profile [file join [file dirname $cf_project] cf_config board_clock_profile.json]
if {![file isfile $cf_clock_profile]} {error "Missing validated clock profile; prepare a fresh board project with build_zcu102.tcl -ce-mode dcp -ce-mhz $cf_ce_mhz"}
if {[string first [string tolower ${cf_root}/] [string tolower ${cf_out}/]] != 0} {error "Output must remain inside the new channel_first tree"}
if {[file exists $cf_out]} {error "Refusing to overwrite output directory: $cf_out"}
# Portable release: CF_PYTHON (Python 3.11+) is required; the original
# workspace default was a machine-specific Anaconda path.
if {![info exists ::env(CF_PYTHON)] || $::env(CF_PYTHON) eq {}} {error "Set CF_PYTHON to a Python 3.11+ executable"}
set cf_python $::env(CF_PYTHON)
if {![file isfile $cf_python]} {error "CF_PYTHON is not a file: $cf_python"}

proc cf_json_string {value} {
    return "\"[string map [list \\ \\\\ \" \\\" \n \\n \r \\r \t \\t] $value]\""
}
proc cf_json_bool {value} {if {$value} {return true}; return false}
proc cf_write_text {path text} {
    set cf_filehandle [open $path w]
    puts $cf_filehandle $text
    close $cf_filehandle
}
proc cf_resource_count {ref {prefix {}}} {
    set filter [format {REF_NAME == "%s"} $ref]
    if {$prefix ne {}} {append filter [format { && NAME =~ "%s/*"} $prefix]}
    return [llength [get_cells -quiet -hierarchical -filter $filter]]
}
proc cf_clock_at {pin expected} {
    set found [get_clocks -quiet -of_objects [get_pins $pin]]
    if {[llength $found] != 1} {error "Expected exactly one clock at $pin, got: $found"}
    if {abs([get_property PERIOD $found] - $expected) > 0.005} {error "Wrong actual clock period at $pin: [get_property PERIOD $found] ns"}
    if {[get_property IS_VIRTUAL $found]} {error "Virtual clock at actual logic pin $pin"}
    return [get_property NAME $found]
}
proc cf_register_clock {pattern expected} {
    # Rebuilt synthesis hierarchy need not preserve an RTL module's clk pin.
    # Probe real sequential clock pins, whose physical timing is relevant.
    set cf_regs [get_cells -quiet -hierarchical -filter [format {IS_SEQUENTIAL == 1 && NAME =~ "%s"} $pattern]]
    if {[llength $cf_regs] == 0} {error "No actual clocked registers match $pattern"}
    set cf_pins [get_pins -quiet -of_objects $cf_regs -filter {REF_PIN_NAME == C}]
    if {[llength $cf_pins] == 0} {error "No actual register C pins match $pattern"}
    return [cf_clock_at $cf_pins $expected]
}
proc cf_clock_signature {} {
    set signature {}
    foreach name [lsort [get_property NAME [get_clocks]]] {
        set c [get_clocks $name]
        lappend signature [list $name [get_property PERIOD $c] [get_property IS_GENERATED $c] [get_property MASTER_CLOCK $c]]
    }
    return $signature
}
proc cf_capture_checkpoint {checkpoint binding} {
    global cf_python cf_out
    # Capture identity immediately after writing, before reports can fail.
    # Recovery must validate this original record, not invent a fresh baseline.
    return [exec $cf_python -E -B -c {
import hashlib,json,sys
from pathlib import Path
checkpoint,binding,out=map(Path,sys.argv[1:])
sha=lambda p:hashlib.file_digest(p.open('rb'),'sha256').hexdigest()
profile=json.loads((out/'clock_profile_binding.json').read_text())
assert profile['status']=='PASS'
record={'schema_version':1,'status':'CAPTURED','checkpoint':str(checkpoint),
        'checkpoint_sha256':sha(checkpoint),'board_sources_sha256':sha(out/'board_sources.json'),
        'clock_profile_sha256':profile['profile_sha256'],
        'core_binding_sha256':sha(out/'core_binding.json') if (out/'core_binding.json').is_file() else None}
with binding.open('x',encoding='utf-8') as stream: stream.write(json.dumps(record,indent=2)+'\n')
print(record['checkpoint_sha256'])
} $checkpoint $binding $cf_out]
}
# Private candidate for adoption after the running board flow exits.
# Read-only report procedures; no constraints or netlist properties are changed.
proc cf_leaf_driver_data {pin} {
    set nets [get_nets -segments -of_objects $pin]
    set rows {}
    if {[llength $nets]} {
        foreach driver [lsort -unique [get_pins -leaf -of_objects $nets -filter {DIRECTION == OUT}]] {
            set cell [get_cells -quiet -of_objects $driver]
            if {[llength $cell] != 1} {error "Expected one leaf driver cell for $driver"}
            lappend rows [dict create pin [get_property NAME $driver] cell [get_property NAME $cell] ref_name [get_property REF_NAME $cell] ref_pin_name [get_property REF_PIN_NAME $driver]]
        }
    }
    return $rows
}
proc cf_driver_json_array {drivers} {
    set rows {}
    foreach driver $drivers {
        set fields {}
        foreach key {pin cell ref_name ref_pin_name} {
            lappend fields "[cf_json_string $key]:[cf_json_string [dict get $driver $key]]"
        }
        lappend rows "\{[join $fields ,]\}"
    }
    return [format {[%s]} [join $rows ,]]
}
proc cf_report_rx_timing {stem scope query delay reports} {
    global cf_python
    set path [get_timing_paths {*}$query -delay_type $delay -max_paths 1]
    if {[llength $path] != 1} {error "Missing timed $delay path for $stem $scope; investigate any timing exception"}
    set slack [get_property SLACK $path]
    if {![regexp {^[+-]?([0-9]+([.][0-9]*)?|[.][0-9]+)([eE][+-]?[0-9]+)?$} $slack]} {
        error "Non-finite timing slack for $stem $scope $delay: $slack"
    }
    set start [get_property STARTPOINT_PIN $path]
    set endpoint [get_property ENDPOINT_PIN $path]
    set report_name ${stem}_${scope}_${delay}.rpt
    set report_path [file join $reports $report_name]
    report_timing {*}$query -delay_type $delay -path_type full_clock_expanded -max_paths 3 -file $report_path
    set handle [open $report_path r]; set body [read $handle]; close $handle
    if {![regexp {Design State[ \t]*:[ \t]*Routed([\r\n]|$)} $body]} {error "Synchronizer timing report is not from a Routed design: $report_name"}
    if {![regexp {Path Type:[ \t]+(Setup|Hold|Recovery|Removal)([ \t]|$)} $body unused actual_type] ||
        ![regexp {Source:[ \t]+([^\r\n \t]+)} $body unused report_start] ||
        ![regexp {Destination:[ \t]+([^\r\n \t]+)} $body unused report_end] ||
        ![regexp {Slack \([^)]*\)[ \t]*:[ \t]*([+-]?[0-9]+[.][0-9]+)ns} $body unused report_slack]} {
        error "Incomplete synchronizer timing report: $report_name"
    }
    if {$scope in {stage0_async stage1_async}} {
        set expected_type [expr {$delay eq "min" ? "Removal" : "Recovery"}]
    } else {
        set expected_type [expr {$delay eq "min" ? "Hold" : "Setup"}]
    }
    if {$actual_type ne $expected_type || $start ne $report_start || $endpoint ne $report_end || abs($slack-$report_slack)>0.00051} {
        error "Actual timing path and report disagree for $stem $scope $delay"
    }
    set report_sha [exec $cf_python -E -B -c {import hashlib,sys; print(hashlib.file_digest(open(sys.argv[1],'rb'),'sha256').hexdigest())} $report_path]
    # Preserve negative measured slack as diagnostic evidence. The independent
    # auditor rejects it; this reporting procedure never grants timing signoff.
    return [format {{"scope":%s,"delay_type":%s,"slack_ns":%s,"report":%s,"report_sha256":%s,"startpoint_pin":%s,"endpoint_pin":%s,"path_type":%s}} [cf_json_string $scope] [cf_json_string $delay] $slack [cf_json_string $report_name] [cf_json_string $report_sha] [cf_json_string $start] [cf_json_string $endpoint] [cf_json_string $actual_type]]
}
proc cf_report_rx_synchronizers {adapter out reports checkpoint_sha} {
    set pairs {}
    foreach stem {stream_error_rx global_reset_rx} {
        set is_reset [expr {$stem eq "global_reset_rx"}]
        set kind [expr {$is_reset ? "async_reset_sync" : "data_sync"}]
        set stages {}; set async_rows {}
        foreach index {0 1} {
            set name [format {%s/%s_reg[%d]} $adapter $stem $index]
            set cell [get_cells -quiet -hierarchical -filter [format {NAME == "%s"} $name]]
            if {[llength $cell] != 1} {error "Missing routed synchronizer stage $name"}
            set cells($index) $cell
            set pins {}; set refs {C D Q}
            if {$is_reset} {lappend refs PRE}
            foreach ref $refs {
                set pin [get_pins -quiet -of_objects $cell -filter [format {REF_PIN_NAME == %s} $ref]]
                if {[llength $pin] != 1} {error "Missing routed synchronizer $ref pin at $name"}
                set stage_pins($index,$ref) $pin
                lappend pins "[cf_json_string $ref]:[cf_json_string [get_property NAME $pin]]"
            }
            set clocks {}
            foreach c [get_clocks -of_objects $stage_pins($index,C)] {
                lappend clocks [format {{"name":%s,"period_ns":%s,"master_clock":%s}} [cf_json_string [get_property NAME $c]] [get_property PERIOD $c] [cf_json_string [get_property MASTER_CLOCK $c]]]
            }
            set extra {}
            set actual_async [get_pins -quiet -of_objects $cell -filter {REF_PIN_NAME == CLR || REF_PIN_NAME == PRE}]
            if {$is_reset} {
                if {$actual_async ne $stage_pins($index,PRE)} {error "Unexpected asynchronous pins on reset synchronizer $name"}
                set pre_drivers($index) [cf_leaf_driver_data $stage_pins($index,PRE)]
                if {[llength $pre_drivers($index)] != 1} {error "Reset synchronizer PRE must have exactly one real leaf driver: $name"}
                set extra ",[cf_json_string pre_leaf_drivers]:[cf_driver_json_array $pre_drivers($index)]"
            } elseif {[llength $actual_async]} {
                error "Data status synchronizer unexpectedly has asynchronous control pins: $name"
            }
            foreach pin $actual_async {lappend async_rows [cf_json_string [get_property NAME $pin]]}
            lappend stages [format {{"cell":%s,"ref_name":%s,"async_reg":%s,"pins":{%s},"clocks":[%s]%s}} [cf_json_string $name] [cf_json_string [get_property REF_NAME $cell]] [cf_json_string [get_property ASYNC_REG $cell]] [join $pins ,] [join $clocks ,] $extra]
        }
        set extra {}
        if {$is_reset} {
            if {$pre_drivers(0) ne $pre_drivers(1)} {error "Reset synchronizer stages have different PRE leaf drivers"}
            set ground [cf_leaf_driver_data $stage_pins(0,D)]
            if {[llength $ground] != 1 || [dict get [lindex $ground 0] ref_name] ne "GND" || [dict get [lindex $ground 0] ref_pin_name] ne "G"} {
                error "Reset synchronizer stage0 D is not driven solely by an actual GND/G primitive"
            }
            set extra ",[cf_json_string stage0_d_leaf_drivers]:[cf_driver_json_array $ground]"
        }
        set load_names {}; set load_rows {}
        set nets [get_nets -segments -of_objects $stage_pins(0,Q)]
        if {[llength $nets]} {
            foreach pin [lsort -unique [get_pins -leaf -of_objects $nets -filter {DIRECTION == IN}]] {
                lappend load_names [get_property NAME $pin]
                lappend load_rows [cf_json_string [get_property NAME $pin]]
            }
        }
        set endpoint_rows {}
        foreach pin [lsort -unique [all_fanout -flat -endpoints_only $stage_pins(0,Q)]] {
            lappend endpoint_rows [cf_json_string [get_property NAME $pin]]
        }
        set direct_only [expr {[lsort -unique $load_names] eq [list [get_property NAME $stage_pins(1,D)]]}]
        set timing_rows {}; set scopes {into_first first_to_second}
        if {$is_reset} {set scopes {first_to_second stage0_async stage1_async}}
        foreach scope $scopes {
            switch -- $scope {
                into_first {set query [list -to $stage_pins(0,D)]}
                first_to_second {set query [list -from $cells(0) -to $stage_pins(1,D)]}
                stage0_async {set query [list -to $stage_pins(0,PRE)]}
                stage1_async {set query [list -to $stage_pins(1,PRE)]}
            }
            foreach delay {min max} {lappend timing_rows [cf_report_rx_timing $stem $scope $query $delay $reports]}
        }
        lappend pairs [format {{"name":%s,"kind":%s,"stages":[%s],"stage0_q_leaf_load_pins":[%s],"stage0_q_fanout_endpoints":[%s],"stage0_only_stage1_load":%s,"timing":[%s],"asynchronous_reset_pins":[%s]%s}} [cf_json_string $stem] [cf_json_string $kind] [join $stages ,] [join $load_rows ,] [join $endpoint_rows ,] [cf_json_bool $direct_only] [join $timing_rows ,] [join $async_rows ,] $extra]
    }
    cf_write_text [file join $out rx_status_synchronizers.json] [format {{"schema_version":2,"scope":"read-only routed synchronizer connectivity and min/max timing","checkpoint_sha256":%s,"timing_exceptions_added":false,"synchronizers":[%s]}} [cf_json_string $checkpoint_sha] [join $pairs ,]]
}


proc cf_bind_banks {mode output_name} {
    global cf_python cf_root cf_core cf_out
    set helper [file join $cf_root scripts board_bank_binding.py]
    set manifest [file join $cf_out board_sources.json]
    set binding [file join $cf_out bank_binding.json]
    if {$mode eq "capture"} {
        set receiver [file join [file dirname $cf_root] ip openofdm_rx verilog]
        puts [exec $cf_python -E -B $helper capture \
            --adapter [file join $receiver ce_core_cf_adapter.sv] \
            --chan-est [file join $receiver chan_est.v] \
            --dcp-config [file join [file dirname $cf_core] build_config.json] \
            --board-sources $manifest --output $binding]
    } elseif {$mode eq "check"} {
        puts [exec $cf_python -E -B $helper check --binding $binding \
            --board-sources $manifest --output [file join $cf_out $output_name]]
    } else {error "Unknown bank-binding operation: $mode"}
}

proc cf_verify_actual_mmcm {output} {
    global cf_mmcm_profile cf_clock_profile_sha cf_coreclock cf_rxclock
    set cells [get_cells -hierarchical -filter {REF_NAME == MMCME4_ADV}]
    if {[llength $cells] != 1} {error "Expected exactly one physical MMCME4_ADV"}
    set cell [get_property NAME $cells]
    set parameters {}; set rows {}
    foreach key {DIVCLK_DIVIDE CLKFBOUT_MULT_F CLKOUT0_DIVIDE_F CLKOUT1_DIVIDE CLKIN1_PERIOD CLKOUT0_PHASE CLKOUT1_PHASE CLKFBOUT_PHASE} {
        set value [get_property $key $cells]
        if {![string is double -strict $value] || abs($value-[dict get $cf_mmcm_profile $key])>0.000001} {error "Actual MMCM $key differs from generated clock profile: $value"}
        dict set parameters $key $value
        lappend rows "[cf_json_string $key]:$value"
    }
    set input_name [cf_clock_at [get_pins $cell/CLKIN1] [expr {1000.0/300.0}]]
    set input_period [get_property PERIOD [get_clocks $input_name]]
    if {abs($input_period-[dict get $parameters CLKIN1_PERIOD])>0.0011} {error "Actual MMCM input constraint does not match generated configuration"}
    set rx_source $cell/CLKOUT0
    set ce_source $cell/CLKOUT1
    foreach {name source} [list $cf_rxclock $rx_source $cf_coreclock $ce_source] {
        set clock [get_clocks $name]
        if {![get_property IS_GENERATED $clock] || [get_property MASTER_CLOCK $clock] ne $input_name ||
            [get_property SOURCE_PINS $clock] ne $source} {error "Clock $name is not generated by the expected actual MMCM output $source"}
    }
    set rx_expected [expr {$input_period*[dict get $parameters DIVCLK_DIVIDE]*[dict get $parameters CLKOUT0_DIVIDE_F]/[dict get $parameters CLKFBOUT_MULT_F]}]
    set ce_expected [expr {$input_period*[dict get $parameters DIVCLK_DIVIDE]*[dict get $parameters CLKOUT1_DIVIDE]/[dict get $parameters CLKFBOUT_MULT_F]}]
    set rx_period [get_property PERIOD [get_clocks $cf_rxclock]]
    set ce_period [get_property PERIOD [get_clocks $cf_coreclock]]
    if {abs($rx_period-$rx_expected)>0.0011 || abs($ce_period-$ce_expected)>0.0011} {error "Actual generated periods disagree with physical MMCM M/D/O parameters"}
    cf_write_text $output [format {{"schema_version":1,"status":"PASS","profile_sha256":%s,"cell":%s,"primitive":"MMCME4_ADV","parameters":{%s},"input_clock":{"name":%s,"period_ns":%s},"rx_clock":{"name":%s,"period_ns":%s,"source_pin":%s},"ce_clock":{"name":%s,"period_ns":%s,"source_pin":%s},"calculated":{"rx_period_ns":%s,"ce_period_ns":%s}}} [cf_json_string $cf_clock_profile_sha] [cf_json_string $cell] [join $rows ,] [cf_json_string $input_name] $input_period [cf_json_string $cf_rxclock] $rx_period [cf_json_string $rx_source] [cf_json_string $cf_coreclock] $ce_period [cf_json_string $ce_source] $rx_expected $ce_expected]
}

# Python's standard JSON/SHA parser checks immutable evidence before consuming
# the netlist. The six MEMs and every canonical arithmetic/CF RTL file must
# still match the synthesis capture; workflow scripts may have evolved.
set cf_binding_code {
import hashlib,json,re,sys
from pathlib import Path
core,project,out,root=map(Path,sys.argv[1:])
sys.path.insert(0,str(root/'scripts'))
from cf2_architecture import ARCHITECTURE,DEFAULT_ENGINE_PE,ENGINE_OWNERS,require_architecture,require_core_paths,require_tree
require_tree(root)
sha=lambda p:hashlib.file_digest(p.open('rb'),'sha256').hexdigest()
export=json.loads((core.parent/'export_result.json').read_text())
require_architecture(export,'clean core export')
assert export['status']=='PASS' and export['timing_constraints_cleared'] and export['physical_data_excluded']
assert export['RAMB18E2']+2*export['RAMB36E2']==1080, 'CF2 B64/M4 board core requires 1080 physical RAM18 equivalents'
assert export['blackbox_count']==0 and Path(export['whole_checkpoint']).resolve()==core.resolve()
assert sha(core)==export['whole_sha256'], 'Clean whole DCP hash mismatch'
assert sha(Path(export['input_checkpoint']))==export['input_sha256'], 'Synthesis DCP hash mismatch'
config=json.loads((core.parent/'build_config.json').read_text())
require_architecture(config,'core build configuration')
assert config['interface']=='stream' and config['synthesis_top']=='cf_profile_top'
assert config['banks']==[64,4]*7+[64], 'Board stub requires the frozen B64/M4 profile'
manifest=require_architecture(json.loads((core.parent/'source_manifest.json').read_text()),'core synthesis source manifest')
layout={'bnn_weights.mem':(2688,64),'bnn_rsign.mem':(896,16),'bnn_rprelu.mem':(896,48),
        'bnn_affine.mem':(960,36),'bnn_fp_layers.mem':(2008,16),'bnn_snr.mem':(128,60)}
items=[]; rtl=[]; mem=[]; words=0
for item in manifest['files']:
    source=Path(item['source']); snapshot=Path(item['snapshot'])
    is_rtl=source.is_relative_to(root/'rtl')
    is_mem=source.suffix=='.mem' and source.name.startswith('bnn_')
    if not (is_rtl or is_mem): continue
    assert sha(source)==item['source_sha256'], 'Canonical source changed after synthesis: '+str(source)
    assert sha(snapshot)==item['snapshot_sha256'], 'Frozen synthesis source changed: '+str(snapshot)
    row={'source':str(source),'snapshot':str(snapshot),'source_sha256':sha(source),'snapshot_sha256':sha(snapshot)}
    if is_mem:
        target=project.parent/'cf_config'/'params'/source.name
        assert sha(target)==sha(snapshot), 'Board/synth parameter mismatch: '+source.name
        clean=re.sub(r'/\*.*?\*/','',target.read_text(),flags=re.S)
        clean=re.sub(r'//[^\n]*','',clean)
        tokens=clean.split()
        depth,width=layout[source.name]; initialized=set(); address=0
        for token in tokens:
            if token.startswith('@'):
                assert re.fullmatch(r'@[0-9a-fA-F]+',token), 'Invalid MEM address: '+token
                address=int(token[1:],16); continue
            assert re.fullmatch(r'[0-9a-fA-F]+',token), 'Invalid MEM word: '+token
            assert 0<=address<depth and address not in initialized and int(token,16)<(1<<width), 'Invalid/duplicate MEM address or value: '+source.name
            initialized.add(address); address+=1
        assert len(initialized)==depth, 'Incomplete MEM: '+source.name
        words+=depth; mem.append(source.name); row.update(board_copy=str(target),words=depth,width=width)
    else: rtl.append(str(source.relative_to(root)))
    items.append(row)
require_core_paths([root/name for name in rtl],root)
assert len(rtl)==14 and len(mem)==6 and words==7576, (len(rtl),len(mem),words)
header=(project.parent/'cf_config'/'cf_board_config.vh').read_text()
assert '`define CF_USE_SYNTH_DCP' in header
assert (project.parent/'cf_config'/'params').as_posix()+'/' in header
result={'status':'PASS','architecture':ARCHITECTURE,'spatial_lanes':2,'banks_per_lane':True,'engine_pe':list(DEFAULT_ENGINE_PE),'engine_owners':ENGINE_OWNERS,'core_checkpoint':str(core),'core_sha256':sha(core),
        'input_checkpoint_sha256':export['input_sha256'],'profile':config['banks'],
        'rtl_count':len(rtl),'parameter_files':mem,'parameter_words':words,'files':items,
        'core_primitives':{name:export[name] for name in ('RAMB18E2','RAMB36E2','DSP48E2')},
        'export_result_sha256':sha(core.parent/'export_result.json'),
        'source_manifest_sha256':sha(core.parent/'source_manifest.json')}
(out/'core_binding.json').write_text(json.dumps(result,indent=2)+'\n')
print('CF2-BOARD-BINDING-PASS rtl=14 memories=6 words=7576')
}
file mkdir $cf_out
set cf_reports [file join $cf_out reports]
file mkdir $cf_reports
file copy [info script] [file join $cf_out implementation_workflow.tcl]
cf_write_text [file join $cf_out physical_strategy.json] [format {{"schema_version":1,"place_directive":%s,"postplace_physopt_directive":%s,"route_directive":%s,"postroute_physopt_directive":%s,"postroute_condition":"at most once if actual first-route max or min slack is negative","postroute_reroute_directive":"Explore -tns_cleanup","timing_exceptions_added":false}} [cf_json_string $cf_place_directive] [cf_json_string $cf_physopt_directive] [cf_json_string $cf_route_directive] [cf_json_string $cf_postroute_physopt]]
set cf_physical_strategy_sha [exec $cf_python -E -B -c {import hashlib,sys; print(hashlib.file_digest(open(sys.argv[1],'rb'),'sha256').hexdigest())} [file join $cf_out physical_strategy.json]]
set cf_phase binding
set cf_code [catch {
    puts [exec $cf_python -E -B [file join $cf_root scripts board_clock_profile.py] validate --profile $cf_clock_profile --project $cf_project --ce-mhz $cf_ce_mhz --output [file join $cf_out clock_profile_binding.json]]
    file copy $cf_clock_profile [file join $cf_out clock_profile.json]
    set cf_clock_profile_sha [exec $cf_python -E -B -c {import json,sys; print(json.load(open(sys.argv[1]))['profile_sha256'])} [file join $cf_out clock_profile_binding.json]]
    set cf_mmcm_profile [exec $cf_python -E -B -c {import json,sys; d=json.load(open(sys.argv[1]))['mmcm']; print(' '.join(str(v) for k,v in d.items() if k!='primitive' for v in (k,v)))} $cf_clock_profile]
    if {$cf_stage ne "synth"} {
        puts [exec $cf_python -E -B -c $cf_binding_code $cf_core $cf_project $cf_out $cf_root]
        set cf_expected_resources [exec $cf_python -E -B -c {import json,sys; d=json.load(open(sys.argv[1]))['core_primitives']; print(d['RAMB18E2'],d['RAMB36E2'],d['DSP48E2'])} [file join $cf_out core_binding.json]]
        foreach cf_name {export_result.json source_manifest.json build_config.json} {
            file copy [file join [file dirname $cf_core] $cf_name] [file join $cf_out core_$cf_name]
        }
    }
    set cf_phase synthesis
    set_param general.maxThreads $cf_threads
    cf_write_text [file join $cf_out execution_limits.json] [format {{"launch_jobs":%d,"general_max_threads":%d}} $cf_jobs [get_param general.maxThreads]]
    if {$cf_resume_routed ne {}} {
        # A report/API failure must not force another placement/routing run.
        # Restore the completed physical checkpoint into fresh evidence only
        # after verifying its exact source and core binding again.
        puts [exec $cf_python -E -B -c {
import hashlib,json,shutil,sys
from pathlib import Path
previous,out=map(Path,sys.argv[1:])
sha=lambda p:hashlib.file_digest(p.open('rb'),'sha256').hexdigest()
checkpoint=previous/'board_routed.dcp'
assert checkpoint.is_file(), 'Missing completed routed checkpoint'
original=json.loads((previous/'board_routed_binding.json').read_text())
assert original['status']=='CAPTURED' and Path(original['checkpoint']).resolve()==checkpoint.resolve()
assert sha(checkpoint)==original['checkpoint_sha256'], 'Routed checkpoint changed since it was originally saved'
assert sha(previous/'board_sources.json')==original['board_sources_sha256'], 'Original routed source binding changed'
assert sha(previous/'core_binding.json')==original['core_binding_sha256'], 'Original routed core binding changed'
if (previous/'board_result.json').exists():
    assert json.loads((previous/'board_result.json').read_text())['routed_checkpoint_sha256']==original['checkpoint_sha256'], 'Completed route hash differs from original capture'
previous_clock=json.loads((previous/'clock_profile_binding.json').read_text())
assert original['clock_profile_sha256']==previous_clock['profile_sha256']
assert previous_clock==json.loads((out/'clock_profile_binding.json').read_text()), 'Routed checkpoint clock profile changed'
assert sha(previous/'clock_profile.json')==previous_clock['profile_sha256'], 'Previous routed clock profile was modified'
if (previous/'failure.json').exists():
    assert json.loads((previous/'failure.json').read_text())['phase']=='reports', 'Only report failures can use routed recovery'
link=json.loads((previous/'link_result.json').read_text())
assert link['status']=='PASS' and link['blackbox_count']==0
assert json.loads((previous/'optimized_resource_check.json').read_text())['status']=='PASS'
old=json.loads((previous/'core_binding.json').read_text())
new=json.loads((out/'core_binding.json').read_text())
assert old==new, 'Routed checkpoint core binding no longer matches'
rows=json.loads((previous/'board_sources.json').read_text())['files']
assert len(rows)>30
for row in rows:
    assert sha(Path(row['source']))==row['sha256'], 'Routed board source changed: '+row['source']
for name in ('board_sources.txt','board_sources.json','synthesis_status.txt','synthesis_compile_order.rpt',
             'link_result.json','optimized_resource_check.json'):
    shutil.copy2(previous/name,out/name)
for name in ('board_resume_binding.json','incremental_reference.json','incremental_clock_preservation.json'):
    if (previous/name).exists(): shutil.copy2(previous/name,out/name)
for name in ('incremental_reuse_initial.rpt','incremental_reuse_final.rpt'):
    if (previous/'reports'/name).exists(): shutil.copy2(previous/'reports'/name,out/'reports'/name)
result={'status':'PASS','checkpoint':str(checkpoint),'checkpoint_sha256':sha(checkpoint),
        'previous_evidence':str(previous),'files_checked':len(rows),
        'source_manifest_sha256':sha(previous/'board_sources.json'),
        'original_checkpoint_binding':str(previous/'board_routed_binding.json'),
        'original_checkpoint_binding_sha256':sha(previous/'board_routed_binding.json'),
        'clock_profile_sha256':previous_clock['profile_sha256'],
        'core_binding_sha256':sha(previous/'core_binding.json'),
        'link_result_sha256':sha(previous/'link_result.json')}
(out/'board_routed_recovery.json').write_text(json.dumps(result,indent=2)+'\n')
print('CF-BOARD-ROUTED-RECOVERY-PASS sources='+str(len(rows)))
} $cf_resume_routed $cf_out]
        open_checkpoint [file join $cf_resume_routed board_routed.dcp]
        if {[get_property TOP [current_design]] ne "system_wrapper"} {error "Unexpected routed board top"}
        if {[get_property PART [current_design]] ne "xczu9eg-ffvb1156-2-e"} {error "Unexpected routed board part"}
        set cf_cell_path [exec $cf_python -E -B -c {import json,sys; print(json.load(open(sys.argv[1]))['core_cell'])} [file join $cf_out link_result.json]]
        set cf_adapter_path [file dirname $cf_cell_path]
        set cf_rx_clock_pattern $cf_adapter_path/age_reg*
        set cf_core_clock_pattern $cf_cell_path/u_core/input_bin_reg*
    } elseif {$cf_resume_board ne {}} {
        # Resume the frozen, fully linked vendor-IP board synthesis rather than
        # interpreting project run-state modified by a prior DCP merge.
        puts [exec $cf_python -E -B -c {
import hashlib,json,shutil,sys
from pathlib import Path
previous,out,project=map(Path,sys.argv[1:])
sha=lambda p:hashlib.file_digest(p.open('rb'),'sha256').hexdigest()
assert not (previous/'failure.json').exists(), 'Failed synthesis evidence cannot be resumed'
checkpoint=previous/'board_blackbox_synthesized.dcp'
assert checkpoint.is_file(), 'Missing frozen board synthesis checkpoint'
original=json.loads((previous/'board_synthesized_binding.json').read_text())
assert original['status']=='CAPTURED' and Path(original['checkpoint']).resolve()==checkpoint.resolve()
assert sha(checkpoint)==original['checkpoint_sha256'], 'Frozen board checkpoint changed since it was originally saved'
assert sha(previous/'board_sources.json')==original['board_sources_sha256'], 'Original frozen source binding changed'
if original['core_binding_sha256'] is not None:
    assert sha(previous/'core_binding.json')==original['core_binding_sha256'], 'Original frozen core binding changed'
previous_clock=json.loads((previous/'clock_profile_binding.json').read_text())
assert original['clock_profile_sha256']==previous_clock['profile_sha256']
assert previous_clock==json.loads((out/'clock_profile_binding.json').read_text()), 'Frozen board synthesis clock profile changed'
assert sha(previous/'clock_profile.json')==previous_clock['profile_sha256'], 'Previous synthesis clock profile was modified'
recheck=json.loads((previous/'board_sources_recheck.json').read_text())
rows=json.loads((previous/'board_sources.json').read_text())['files']
assert recheck['status']=='PASS' and recheck['changed']==[] and recheck['files_checked']==len(rows)>30
assert 'Complete' in (previous/'synthesis_status.txt').read_text()
for row in rows:
    assert sha(Path(row['source']))==row['sha256'], 'Frozen board source changed: '+row['source']
# The DCP carries the actual synthesized vendor IP and timing constraints.
# These project dependency hashes are additional recovery-time provenance;
# modification timestamps reject an IP/BD/XDC edited after board synthesis.
deps=[]
for path in sorted(project.parent.rglob('*')):
    if not path.is_file() or path.suffix.lower() not in ('.xci','.bd','.xdc'): continue
    assert path.stat().st_mtime_ns<=checkpoint.stat().st_mtime_ns, 'Board dependency newer than checkpoint: '+str(path)
    deps.append({'source':str(path),'sha256':sha(path),'mtime_ns':path.stat().st_mtime_ns})
assert deps, 'Missing board IP/BD/constraint inventory'
for name in ('board_sources.txt','board_sources.json','synthesis_status.txt','synthesis_compile_order.rpt'):
    shutil.copy2(previous/name,out/name)
result={'status':'PASS','checkpoint':str(checkpoint),'checkpoint_sha256':sha(checkpoint),
        'previous_evidence':str(previous),'previous_sources_sha256':sha(previous/'board_sources.json'),
        'previous_recheck_sha256':sha(previous/'board_sources_recheck.json'),'files_checked':len(rows),
        'original_checkpoint_binding':str(previous/'board_synthesized_binding.json'),
        'original_checkpoint_binding_sha256':sha(previous/'board_synthesized_binding.json'),
        'clock_profile_sha256':previous_clock['profile_sha256'],
        'dependency_snapshot_scope':'recovery-time hashes; every dependency predates frozen checkpoint',
        'project_dependencies':deps}
(out/'board_resume_binding.json').write_text(json.dumps(result,indent=2)+'\n')
print('CF-BOARD-FROZEN-SYNTHESIS-PASS sources='+str(len(rows))+' dependencies='+str(len(deps)))
} $cf_resume_board $cf_out $cf_project]
        open_checkpoint [file join $cf_resume_board board_blackbox_synthesized.dcp]
        if {[get_property TOP [current_design]] ne "system_wrapper"} {error "Unexpected frozen board top"}
        if {[get_property PART [current_design]] ne "xczu9eg-ffvb1156-2-e"} {error "Unexpected frozen board part"}
    } else {
    open_project $cf_project
    if {[get_property TOP [get_filesets sources_1]] ne "system_wrapper"} {error "Unexpected board top"}
    if {[get_property PART [current_project]] ne "xczu9eg-ffvb1156-2-e"} {error "Unexpected board part"}
    update_compile_order -fileset sources_1
    report_compile_order -used_in synthesis -file [file join $cf_out synthesis_compile_order.rpt]
    set cf_stable_sources {}
    set cf_tree [file dirname $cf_root]
    foreach cf_f [get_files -all] {
        set cf_p [file normalize [get_property NAME $cf_f]]
        if {![file isfile $cf_p]} {continue}
        if {[string first [string tolower ${cf_tree}/ip/openofdm_rx/verilog/] [string tolower $cf_p]] == 0 ||
            [string first [string tolower ${cf_tree}/ip/openofdm_rx/board_zcu102/] [string tolower $cf_p]] == 0 ||
            [string first [string tolower ${cf_root}/rtl/] [string tolower $cf_p]] == 0 ||
            [string first [string tolower [file dirname $cf_project]/cf_config/] [string tolower $cf_p]] == 0 ||
            ([string first [string tolower [file dirname $cf_project]/] [string tolower $cf_p]] == 0 &&
             [string tolower [file extension $cf_p]] in {.xci .bd .xdc})} {
            lappend cf_stable_sources $cf_p
        }
    }
    cf_write_text [file join $cf_out board_sources.txt] [join [lsort -unique $cf_stable_sources] \n]
    puts [exec $cf_python -E -B -c {
import hashlib,json,sys
from pathlib import Path
out=Path(sys.argv[1]); paths=[Path(s) for s in (out/'board_sources.txt').read_text().splitlines() if s]
assert len(paths)>30, 'Incomplete board source inventory'
rows=[{'source':str(p),'sha256':hashlib.file_digest(p.open('rb'),'sha256').hexdigest()} for p in paths]
(out/'board_sources.json').write_text(json.dumps({'files':rows},indent=2)+'\n')
print('CF-BOARD-SOURCES-CAPTURED files='+str(len(rows)))
} $cf_out]
    if {$cf_stage ne "synth"} {cf_bind_banks capture {}}
    if {$cf_rebuild_board} {
        # Explicitly rebuild the changed RX module reference and parent while
        # retaining the independent vendor-IP OOC results and clean CF DCP.
        set cf_rx_run [get_runs -quiet system_openofdm_rx_0_0_synth_1]
        if {[llength $cf_rx_run] != 1} {error "Expected exactly one RX module-reference synthesis run"}
        reset_run $cf_rx_run
        reset_run synth_1
        puts "CF-BOARD-RESET-RX-AND-PARENT-SYNTHESIS"
    }
    set cf_run [get_runs synth_1]
    if {[string match *Complete* [get_property STATUS $cf_run]]} {
        if {[get_property NEEDS_REFRESH $cf_run]} {error "Existing synthesis is stale; explicit reset/rebuild is required"}
        puts "CF-BOARD-REUSING-COMPLETED-SYNTHESIS"
    } else {
        launch_runs synth_1 -jobs $cf_jobs
        wait_on_run synth_1
    }
    set cf_run [get_runs synth_1]
    cf_write_text [file join $cf_out synthesis_status.txt] [get_property STATUS $cf_run]
    if {![string match *Complete* [get_property STATUS $cf_run]] || [get_property NEEDS_REFRESH $cf_run]} {
        error "Board synthesis failed or is stale: [get_property STATUS $cf_run]"
    }
    open_run synth_1
    write_checkpoint [file join $cf_out board_blackbox_synthesized.dcp]
    set cf_board_synthesized_sha [cf_capture_checkpoint [file join $cf_out board_blackbox_synthesized.dcp] [file join $cf_out board_synthesized_binding.json]]
    }
    if {$cf_stage ne "synth"} {
        # A fresh source policy check before linking also catches mutations
        # during parent/RX synthesis. Recovery paths capture their copied manifest.
        if {![file isfile [file join $cf_out bank_binding.json]]} {cf_bind_banks capture {}}
        cf_bind_banks check bank_binding_prelink_recheck.json
    }
    report_utilization -file [file join $cf_reports utilization_board_before_link.rpt]
    if {$cf_stage ne "synth" && $cf_resume_routed eq {}} {
        set cf_phase link
        # Vivado module-reference OOC synthesis namespaces child references.
        # Both forms below identify this exact, single declared board stub;
        # arbitrary black boxes are never accepted as the CF core.
        set cf_cells [get_cells -quiet -hierarchical -filter {IS_BLACKBOX == 1}]
        if {[llength $cf_cells] != 1} {error "Expected exactly one board black box, got [llength $cf_cells]"}
        if {[get_property REF_NAME $cf_cells] ni {cf_profile_top system_openofdm_rx_0_0_cf_profile_top}} {
            error "Unexpected unresolved module instead of the declared CF stub: [get_property REF_NAME $cf_cells]"
        }
        if {![get_property IS_BLACKBOX $cf_cells]} {error "Expected an unresolved cf_profile_top black box"}
        set cf_cell_path [get_property NAME $cf_cells]
        set cf_adapter_path [file dirname $cf_cell_path]
        set cf_rx_clock_pattern $cf_adapter_path/age_reg*
        set cf_core_clock_pattern $cf_cell_path/u_core/input_bin_reg*
        # Verify the receiver-domain probe before the expensive DCP merge.
        set cf_rxclock [cf_register_clock $cf_rx_clock_pattern $cf_expected_rx_period]
        report_property $cf_cells -file [file join $cf_reports stub_before_link.rpt]
        read_checkpoint -cell $cf_cell_path $cf_core
        # read_checkpoint invalidates existing object handles: query everything
        # again using names, including the parent and timing objects.
        unset cf_cells
        set cf_cells [get_cells -quiet $cf_cell_path]
        if {[llength $cf_cells] != 1 || [get_property IS_BLACKBOX $cf_cells]} {error "Core DCP was not resolved"}
        # Preserve the expensive merged netlist even if a later audit fails.
        write_checkpoint [file join $cf_out board_linked.dcp]
        set cf_blackboxes [llength [get_cells -quiet -hierarchical -filter {IS_BLACKBOX == 1}]]
        if {$cf_blackboxes != 0} {error "Unresolved board black boxes remain: $cf_blackboxes"}
        set cf_ram18 [cf_resource_count RAMB18E2 $cf_cell_path]
        set cf_ram36 [cf_resource_count RAMB36E2 $cf_cell_path]
        set cf_dsp [cf_resource_count DSP48E2 $cf_cell_path]
        if {$cf_ram18 + $cf_ram36 == 0 || $cf_dsp == 0} {error "Linked core lacks real BRAM/DSP primitives"}
        if {[list $cf_ram18 $cf_ram36 $cf_dsp] ne $cf_expected_resources} {
            error "Linked core primitive counts differ from the clean export: got [list $cf_ram18 $cf_ram36 $cf_dsp], expected $cf_expected_resources"
        }
        set cf_coreclock [cf_register_clock $cf_core_clock_pattern $cf_expected_core_period]
        set cf_rxclock [cf_register_clock $cf_rx_clock_pattern $cf_expected_rx_period]
        if {$cf_coreclock eq $cf_rxclock} {error "RX and core unexpectedly share one clock"}
        cf_verify_actual_mmcm [file join $cf_out actual_mmcm_linked.json]
        cf_write_text [file join $cf_out link_result.json] [format {{"status":"PASS","core_cell":%s,"adapter_cell":%s,"blackbox_count":0,"core_RAMB18E2":%d,"core_RAMB36E2":%d,"core_DSP48E2":%d,"coreclk_name":%s,"rxclk_name":%s,"coreclk_period_ns":%s,"rxclk_period_ns":%s}} [cf_json_string $cf_cell_path] [cf_json_string $cf_adapter_path] $cf_ram18 $cf_ram36 $cf_dsp [cf_json_string $cf_coreclock] [cf_json_string $cf_rxclock] [get_property PERIOD [get_clocks $cf_coreclock]] [get_property PERIOD [get_clocks $cf_rxclock]]]
        report_utilization -file [file join $cf_reports utilization_linked_flat.rpt]
        report_utilization -hierarchical -file [file join $cf_reports utilization_linked.rpt]
        report_clocks -file [file join $cf_reports clocks_linked.rpt]
        check_timing -verbose -file [file join $cf_reports check_timing_linked.rpt]
    }
    if {$cf_stage eq "route"} {
        if {$cf_resume_routed eq {}} {
        set cf_phase optimization
        opt_design
        write_checkpoint [file join $cf_out board_optimized.dcp]
        report_utilization -file [file join $cf_reports utilization_optimized_flat.rpt]
        # Resource over-subscription is a real failure. Do not spend a long
        # placement run trying to claim closure on a device that cannot fit.
        puts [exec $cf_python -E -B -c {
import json,sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from audit_implementation import parse_utilization
out=Path(sys.argv[2])
u=parse_utilization((out/'reports/utilization_optimized_flat.rpt').read_text())
over={k:v for k,v in u['resources'].items() if v['used']>v['available']}
result={'status':'FAIL_RESOURCE' if over else 'PASS','over_capacity':over,'utilization':u}
(out/'optimized_resource_check.json').write_text(json.dumps(result,indent=2)+'\n')
print('CF-BOARD-OPT-RESOURCES '+result['status']+' '+json.dumps(over))
sys.exit(bool(over))
} [file join $cf_root scripts] $cf_out]
        if {$cf_incremental ne {}} {
            set cf_phase incremental_reference
            puts [exec $cf_python -E -B -c {
import hashlib,json,sys
from pathlib import Path
reference,out=map(Path,sys.argv[1:])
sha=lambda p:hashlib.file_digest(p.open('rb'),'sha256').hexdigest()
result={'status':'REFERENCE_CAPTURED','purpose':'Physical placement/routing reference only; no prior signoff is inherited',
        'directive':'TimingClosure',
        'reference_checkpoint':str(reference),'reference_sha256':sha(reference),
        'new_board_sources_sha256':sha(out/'board_sources.json'),'new_core_binding_sha256':sha(out/'core_binding.json')}
(out/'incremental_reference.json').write_text(json.dumps(result,indent=2)+'\n')
print('CF-BOARD-INCREMENTAL-REFERENCE-CAPTURED '+result['reference_sha256'])
} $cf_incremental $cf_out]
            set cf_clock_before_incremental [cf_clock_signature]
            read_checkpoint -incremental -directive TimingClosure $cf_incremental
            if {[cf_clock_signature] ne $cf_clock_before_incremental} {error "Incremental reference changed the new board's clocks"}
            cf_write_text [file join $cf_out incremental_clock_preservation.json] [format {{"status":"PASS","actual_clock_signature_unchanged":true,"signature":%s}} [cf_json_string $cf_clock_before_incremental]]
            report_incremental_reuse -file [file join $cf_reports incremental_reuse_initial.rpt]
        }
        set cf_phase placement
        cf_run_place $cf_place_directive
        set cf_placed_maxpath [get_timing_paths -delay_type max -max_paths 1]
        set cf_placed_minpath [get_timing_paths -delay_type min -max_paths 1]
        if {[llength $cf_placed_maxpath] != 1 || [llength $cf_placed_minpath] != 1} {error "No setup/hold timing paths after placement"}
        set cf_placed_wns [get_property SLACK $cf_placed_maxpath]
        set cf_placed_whs [get_property SLACK $cf_placed_minpath]
        puts "CF-BOARD-PLACED-TIMING: setup=$cf_placed_wns hold=$cf_placed_whs (placement estimate; not routed signoff)"
        cf_write_text [file join $cf_out placement_timing.json] [format {{"status":"PLACEMENT_ESTIMATE","signed_off":false,"setup_slack_ns":%s,"hold_slack_ns":%s}} $cf_placed_wns $cf_placed_whs]
        write_checkpoint [file join $cf_out board_placed_initial.dcp]
        report_timing_summary -delay_type min_max -report_unconstrained -max_paths 10 -file [file join $cf_reports timing_placed_initial.rpt]
        report_timing -delay_type max -path_type full_clock_expanded -max_paths 10 -file [file join $cf_reports setup_placed_initial.rpt]
        cf_run_postplace $cf_physopt_directive
        write_checkpoint [file join $cf_out board_placed.dcp]
        set cf_phase routing
        cf_run_route $cf_route_directive
        set cf_postroute_record [cf_optional_postroute $cf_postroute_physopt]
        write_checkpoint [file join $cf_out board_routed.dcp]
        } else {
            file copy [file join $cf_resume_routed board_routed.dcp] [file join $cf_out board_routed.dcp]
            set cf_postroute_record [cf_optional_postroute None]
            dict set cf_postroute_record status RECOVERED_REPORTS_ONLY
        }
        set cf_routed_checkpoint_sha [cf_capture_checkpoint [file join $cf_out board_routed.dcp] [file join $cf_out board_routed_binding.json]]
        cf_save_postroute_record $cf_postroute_record $cf_routed_checkpoint_sha
        set cf_postroute_record_sha [exec $cf_python -E -B -c {import hashlib,sys; print(hashlib.file_digest(open(sys.argv[1],'rb'),'sha256').hexdigest())} [file join $cf_out postroute_optimization.json]]
        set cf_phase reports
        report_route_status -file [file join $cf_reports route_status.rpt]
        if {$cf_incremental ne {}} {report_incremental_reuse -file [file join $cf_reports incremental_reuse_final.rpt]}
        report_utilization -file [file join $cf_reports utilization_route_flat.rpt]
        report_utilization -hierarchical -file [file join $cf_reports utilization_route.rpt]
        report_timing_summary -delay_type min_max -report_unconstrained -check_timing_verbose -max_paths 30 -file [file join $cf_reports timing_route.rpt]
        report_timing -delay_type max -path_type full_clock_expanded -max_paths 30 -file [file join $cf_reports setup_paths.rpt]
        report_timing -delay_type min -path_type full_clock_expanded -max_paths 30 -file [file join $cf_reports hold_paths.rpt]
        report_pulse_width -all_violators -file [file join $cf_reports pulse_width.rpt]
        check_timing -verbose -file [file join $cf_reports check_timing_route.rpt]
        # Unconsumed PS EMIO clock outputs can appear in no_clock, including
        # peripherals routed through MIO. Record exact connectivity so an
        # auditor can distinguish these from an actually unclocked circuit.
        set cf_ps_cells [get_cells -quiet -hierarchical -filter {REF_NAME == PS8}]
        if {[llength $cf_ps_cells] != 1} {error "Expected exactly one physical PS8 instance"}
        set cf_ps_rows {}
        foreach cf_ps_refpin {EMIOENET0MDIOMDC EMIOENET1MDIOMDC EMIOENET2MDIOMDC EMIOENET3MDIOMDC EMIOSDIO0CLKOUT EMIOSDIO1CLKOUT EMIOSPI0SCLKO EMIOSPI1SCLKO} {
            set cf_ps_pin [get_pins -quiet [get_property NAME $cf_ps_cells]/$cf_ps_refpin]
            if {[llength $cf_ps_pin] != 1} {error "Missing expected PS8 clock output $cf_ps_refpin"}
            set cf_ps_nets [get_nets -segments -of_objects $cf_ps_pin]
            set cf_ps_netnames {}
            foreach cf_n $cf_ps_nets {lappend cf_ps_netnames [cf_json_string [get_property NAME $cf_n]]}
            set cf_ps_loads {}
            if {[llength $cf_ps_nets]} {
                foreach cf_l [get_pins -leaf -of_objects $cf_ps_nets -filter {DIRECTION == IN}] {
                    lappend cf_ps_loads [cf_json_string [get_property NAME $cf_l]]
                }
            }
            set cf_ps_endpoints {}
            foreach cf_e [all_fanout -flat -endpoints_only $cf_ps_pin] {
                lappend cf_ps_endpoints [cf_json_string [get_property NAME $cf_e]]
            }
            lappend cf_ps_rows [format {{"pin":%s,"ref_pin_name":%s,"direction":%s,"nets":[%s],"leaf_load_pins":[%s],"fanout_endpoints":[%s]}} [cf_json_string [get_property NAME $cf_ps_pin]] [cf_json_string [get_property REF_PIN_NAME $cf_ps_pin]] [cf_json_string [get_property DIRECTION $cf_ps_pin]] [join $cf_ps_netnames ,] [join $cf_ps_loads ,] [join $cf_ps_endpoints ,]]
        }
        cf_write_text [file join $cf_out ps_unused_clock_connectivity.json] [format {{"schema_version":1,"scope":"actual routed PS8 clock-output connectivity; no automatic timing waiver","ps8_cell":%s,"ps8_ref_name":%s,"checkpoint_sha256":%s,"pins":[%s]}} [cf_json_string [get_property NAME $cf_ps_cells]] [cf_json_string [get_property REF_NAME $cf_ps_cells]] [cf_json_string $cf_routed_checkpoint_sha] [join $cf_ps_rows ,]]
        set cf_ps_connectivity_sha [exec $cf_python -E -B -c {import hashlib,sys; print(hashlib.file_digest(open(sys.argv[1],'rb'),'sha256').hexdigest())} [file join $cf_out ps_unused_clock_connectivity.json]]
        cf_report_rx_synchronizers $cf_adapter_path $cf_out $cf_reports $cf_routed_checkpoint_sha
        set cf_rx_sync_sha [exec $cf_python -E -B -c {import hashlib,sys; print(hashlib.file_digest(open(sys.argv[1],'rb'),'sha256').hexdigest())} [file join $cf_out rx_status_synchronizers.json]]
        report_clocks -file [file join $cf_reports clocks.rpt]
        report_clock_interaction -delay_type min_max -file [file join $cf_reports clock_interaction.rpt]
        report_cdc -details -all_checks_per_endpoint -show_waiver -file [file join $cf_reports cdc.rpt]
        report_cdc -name cf_board_cdc_unwaived -details -all_checks_per_endpoint -no_waiver -file [file join $cf_reports cdc_unwaived.rpt]
        set cf_cdc_rows {}
        foreach cf_v [get_cdc_violations -name cf_board_cdc_unwaived] {
            set cf_properties {}
            foreach cf_property [list_property $cf_v] {
                lappend cf_properties "[cf_json_string $cf_property]:[cf_json_string [get_property $cf_property $cf_v]]"
            }
            lappend cf_cdc_rows "\{[join $cf_properties ,]\}"
        }
        set cf_cdc_report_sha [exec $cf_python -E -B -c {import hashlib,sys; print(hashlib.file_digest(open(sys.argv[1],'rb'),'sha256').hexdigest())} [file join $cf_reports cdc_unwaived.rpt]]
        cf_write_text [file join $cf_out cdc_objects.json] [format {{"report_name":"cf_board_cdc_unwaived","query":"get_cdc_violations -name cf_board_cdc_unwaived","query_mode":"attempted_named_query_in_batch","named_result_availability":"unconfirmed","unwaived_report_sha256":%s,"objects":[%s]}} [cf_json_string $cf_cdc_report_sha] [join $cf_cdc_rows ,]]
        report_bus_skew -delay_type min_max -warn_on_violation -file [file join $cf_reports bus_skew.rpt]
        report_drc -file [file join $cf_reports drc.rpt]
        report_methodology -file [file join $cf_reports methodology.rpt]
        report_exceptions -coverage -file [file join $cf_reports exceptions.rpt]
        report_exceptions -ignored -file [file join $cf_reports exceptions_ignored.rpt]
        report_exceptions -scope_override -file [file join $cf_reports exceptions_scope_override.rpt]
        report_io -file [file join $cf_reports io.rpt]
        report_high_fanout_nets -timing -load_types -max_nets 30 -file [file join $cf_reports high_fanout.rpt]
        report_compile_order -constraints -used_in implementation -file [file join $cf_reports constraints_order.rpt]
        write_xdc -constraints ALL [file join $cf_out constraints_applied.xdc]
        write_xdc -constraints INVALID [file join $cf_out constraints_invalid.xdc]
        report_property [current_design] -file [file join $cf_reports design_properties.rpt]
        set cf_coreclock [cf_register_clock $cf_core_clock_pattern $cf_expected_core_period]
        set cf_rxclock [cf_register_clock $cf_rx_clock_pattern $cf_expected_rx_period]
        cf_verify_actual_mmcm [file join $cf_out actual_mmcm.json]
        set cf_maxpath [get_timing_paths -delay_type max -max_paths 1]
        set cf_minpath [get_timing_paths -delay_type min -max_paths 1]
        if {[llength $cf_maxpath] != 1 || [llength $cf_minpath] != 1} {error "No complete setup/hold timing coverage"}
        set cf_wns [get_property SLACK $cf_maxpath]
        set cf_whs [get_property SLACK $cf_minpath]
        set cf_blackboxes [llength [get_cells -quiet -hierarchical -filter {IS_BLACKBOX == 1}]]
        set cf_ports {}
        foreach cf_p [lsort [get_ports]] {
            set cf_port [get_ports $cf_p]
            lappend cf_ports [format {{"name":%s,"direction":%s,"package_pin":%s,"iostandard":%s}} [cf_json_string $cf_p] [cf_json_string [get_property DIRECTION $cf_port]] [cf_json_string [get_property PACKAGE_PIN $cf_port]] [cf_json_string [get_property IOSTANDARD $cf_port]]]
        }
        set cf_clocks {}
        foreach cf_c [get_clocks] {
            set cf_sources {}
            foreach cf_s [get_property SOURCE_PINS $cf_c] {lappend cf_sources [cf_json_string $cf_s]}
            lappend cf_clocks [format {{"name":%s,"period_ns":%s,"is_virtual":%s,"is_generated":%s,"is_propagated":%s,"source_pins":[%s],"master_clock":%s}} [cf_json_string [get_property NAME $cf_c]] [get_property PERIOD $cf_c] [cf_json_bool [get_property IS_VIRTUAL $cf_c]] [cf_json_bool [get_property IS_GENERATED $cf_c]] [cf_json_bool [get_property IS_PROPAGATED $cf_c]] [join $cf_sources ,] [cf_json_string [get_property MASTER_CLOCK $cf_c]]]
        }
        cf_write_text [file join $cf_out board_context.json] [format {{"routed_design_state":"Routed","top_ports":[%s],"clocks":[%s]}} [join $cf_ports ,] [join $cf_clocks ,]]
        set cf_board_result [format {{"schema_version":1,"architecture":"channel_first_spatial2_grouped","spatial_lanes":2,"banks_per_lane":true,"engine_pe":[64,64],"engine_owners":[[0,1,2,3],[4,5,6]],"status":"COMPLETED_NEEDS_REVIEW","stage":"route","mode":"board","top":"system_wrapper","device":"xczu9eg-ffvb1156-2-e","ce_mhz":%d,"clock_profile_sha256":%s,"routed_checkpoint_sha256":%s,"ps_unused_clock_connectivity_sha256":%s,"setup_slack_ns":%s,"hold_slack_ns":%s,"blackbox_count":%d,"RAMB18E2":%d,"RAMB36E2":%d,"DSP48E2":%d,"coreclk_name":%s,"rxclk_name":%s,"coreclk_period_ns":%s,"rxclk_period_ns":%s,"timing_reports_require_review":true}} $cf_ce_mhz [cf_json_string $cf_clock_profile_sha] [cf_json_string $cf_routed_checkpoint_sha] [cf_json_string $cf_ps_connectivity_sha] $cf_wns $cf_whs $cf_blackboxes [cf_resource_count RAMB18E2] [cf_resource_count RAMB36E2] [cf_resource_count DSP48E2] [cf_json_string $cf_coreclock] [cf_json_string $cf_rxclock] [get_property PERIOD [get_clocks $cf_coreclock]] [get_property PERIOD [get_clocks $cf_rxclock]]]
        puts [exec $cf_python -E -B -c $cf_binding_code $cf_core $cf_project $cf_out $cf_root]
    } else {
        puts "CF-BOARD-STAGE-COMPLETED: stage=$cf_stage out=$cf_out (no implementation signoff)"
    }
    puts [exec $cf_python -E -B -c {
import hashlib,json,sys
from pathlib import Path
out=Path(sys.argv[1]); rows=json.loads((out/'board_sources.json').read_text())['files']
changed=[row['source'] for row in rows if hashlib.file_digest(Path(row['source']).open('rb'),'sha256').hexdigest()!=row['sha256']]
(out/'board_sources_recheck.json').write_text(json.dumps({'status':'FAIL' if changed else 'PASS','changed':changed,'files_checked':len(rows)},indent=2)+'\n')
assert not changed, 'Board source changed while synthesis/implementation was running: '+str(changed)
print('CF-BOARD-SOURCES-UNCHANGED files='+str(len(rows)))
} $cf_out]
    puts [exec $cf_python -E -B -c {
import hashlib,json,sys
from pathlib import Path
out=Path(sys.argv[1]); checked=[]
sha=lambda p:hashlib.file_digest(p.open('rb'),'sha256').hexdigest()
for name in ('board_resume_binding.json','board_routed_recovery.json'):
    path=out/name
    if not path.exists(): continue
    data=json.loads(path.read_text())
    assert data['status']=='PASS'
    assert sha(Path(data['checkpoint']))==data['checkpoint_sha256'], 'Recovery checkpoint changed during implementation'
    assert sha(Path(data['original_checkpoint_binding']))==data['original_checkpoint_binding_sha256'], 'Original checkpoint binding changed during recovery'
    assert data['clock_profile_sha256']==json.loads((out/'clock_profile_binding.json').read_text())['profile_sha256'], 'Recovery clock binding changed'
    for item in data.get('project_dependencies',[]):
        assert sha(Path(item['source']))==item['sha256'], 'Recovery dependency changed: '+item['source']
    checked.append({'binding':name,'checkpoint':data['checkpoint'],
                    'checkpoint_sha256':data['checkpoint_sha256'],
                    'project_dependencies_checked':len(data.get('project_dependencies',[]))})
(out/'board_recovery_recheck.json').write_text(json.dumps({'status':'PASS','checked':checked},indent=2)+'\n')
path=out/'incremental_reference.json'
if path.exists():
    data=json.loads(path.read_text())
    assert sha(Path(data['reference_checkpoint']))==data['reference_sha256'], 'Incremental physical reference changed during implementation'
    assert sha(out/'board_sources.json')==data['new_board_sources_sha256']
    assert sha(out/'core_binding.json')==data['new_core_binding_sha256']
    (out/'incremental_reference_recheck.json').write_text(json.dumps({'status':'PASS','reference_sha256':data['reference_sha256']},indent=2)+'\n')
print('CF-BOARD-RECOVERY-UNCHANGED bindings='+str(len(checked)))
} $cf_out]
    set cf_phase final_clock_profile_recheck
    puts [exec $cf_python -E -B [file join $cf_root scripts board_clock_profile.py] validate --profile $cf_clock_profile --project $cf_project --ce-mhz $cf_ce_mhz --output [file join $cf_out clock_profile_recheck.json]]
    puts [exec $cf_python -E -B -c {
import hashlib,json,sys
from pathlib import Path
out=Path(sys.argv[1]); sha=lambda p:hashlib.file_digest(p.open('rb'),'sha256').hexdigest()
initial=json.loads((out/'clock_profile_binding.json').read_text())
final=json.loads((out/'clock_profile_recheck.json').read_text())
assert initial==final, 'Clock profile binding changed during implementation'
assert sha(out/'clock_profile.json')==initial['profile_sha256'], 'Captured clock profile changed'
print('CF-BOARD-CLOCK-PROFILE-UNCHANGED '+initial['profile_sha256'])
} $cf_out]
    if {$cf_stage ne "synth"} {
        set cf_phase final_bank_binding_recheck
        cf_bind_banks check bank_binding_recheck.json
    }
    if {$cf_stage eq "route"} {
        set cf_phase final_routed_checkpoint_recheck
        set cf_routed_checkpoint_final_sha [exec $cf_python -E -B -c {import hashlib,sys; print(hashlib.file_digest(open(sys.argv[1],'rb'),'sha256').hexdigest())} [file join $cf_out board_routed.dcp]]
        if {$cf_routed_checkpoint_final_sha ne $cf_routed_checkpoint_sha} {error "Routed checkpoint changed during final reports/rechecks"}
        set cf_ps_connectivity_final_sha [exec $cf_python -E -B -c {import hashlib,sys; print(hashlib.file_digest(open(sys.argv[1],'rb'),'sha256').hexdigest())} [file join $cf_out ps_unused_clock_connectivity.json]]
        if {$cf_ps_connectivity_final_sha ne $cf_ps_connectivity_sha} {error "PS8 connectivity evidence changed during final reports/rechecks"}
        set cf_rx_sync_final_sha [exec $cf_python -E -B -c {import hashlib,sys; print(hashlib.file_digest(open(sys.argv[1],'rb'),'sha256').hexdigest())} [file join $cf_out rx_status_synchronizers.json]]
        if {$cf_rx_sync_final_sha ne $cf_rx_sync_sha} {error "Synchronizer evidence changed during final reports/rechecks"}
        set cf_board_result [exec $cf_python -E -B -c {
import hashlib,json,sys
from pathlib import Path
out=Path(sys.argv[1]); result=json.loads(sys.argv[2]); expected_sync,expected_strategy,expected_postroute=sys.argv[3:]
sha=lambda path:hashlib.file_digest(path.open('rb'),'sha256').hexdigest()
initial=json.loads((out/'bank_binding.json').read_text())
final=json.loads((out/'bank_binding_recheck.json').read_text())
assert initial==final, 'Bank binding changed during implementation'
assert initial['status']=='PASS', 'Bank binding is not PASS'
sync_sha=sha(out/'rx_status_synchronizers.json')
assert sync_sha==expected_sync, 'Synchronizer evidence changed before result commit'
assert sha(out/'physical_strategy.json')==expected_strategy, 'Physical strategy changed during implementation'
assert sha(out/'postroute_optimization.json')==expected_postroute, 'Post-route evidence changed before result commit'
post=json.loads((out/'postroute_optimization.json').read_text())
assert post['final_checkpoint_sha256']==result['routed_checkpoint_sha256'], 'Post-route final DCP mismatch'
if post['before_checkpoint']:
    assert sha(Path(post['before_checkpoint']))==post['before_checkpoint_sha256'], 'Pre-optimization routed DCP changed'
result.update(physical_strategy_sha256=expected_strategy, postroute_optimization_sha256=expected_postroute,
              rx_status_synchronizers_sha256=sync_sha,
              bank_binding_sha256=sha(out/'bank_binding.json'),
              bank_binding_recheck_sha256=sha(out/'bank_binding_recheck.json'))
print(json.dumps(result))
} $cf_out $cf_board_result $cf_rx_sync_sha $cf_physical_strategy_sha $cf_postroute_record_sha]
        cf_write_text [file join $cf_out board_result.json] $cf_board_result
        puts "CF-BOARD-ROUTE-COMPLETED-NEEDS-REVIEW: setup=$cf_wns hold=$cf_whs out=$cf_out"
    }
    close_project
} cf_error cf_error_options]
if {$cf_code} {
    cf_write_text [file join $cf_out failure.json] [format {{"status":"FAIL","phase":%s,"message":%s}} [cf_json_string $cf_phase] [cf_json_string $cf_error]]
    return -options $cf_error_options $cf_error
}
