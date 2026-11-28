# flow.tcl -- mixed-weight (TGn A-F) PS-free ZCU102 jtag_full build, timing-closure attempt
# Non-project implementation flow from the opt_design checkpoint of the mixed-weight build
# (same RTL and block design as the TGn-B build, six mixed MEM images; opt_design default).
# Same steps as the Vivado project flow (place -> phys_opt -> route -> bitstream) with
# explicit directives / optional incremental reference / optional post-route phys_opt.
#
#   vivado -mode batch -source flow.tcl -tclargs -name <attempt> -optdcp <system_wrapper_opt.dcp>
#          [-refdcp <routed TGn-B dcp>] [-incr 0|1] [-place_dir X] [-physopt_dir X|none] [-route_dir X]
#          [-post_dir X|none] [-post2_dir X|none] [-threads N] [-startdcp file -from place|physopt|route|post]
#          [-final 0|1] [-outroot dir] [-resdir dir]
#
# Output: <outroot>/<name>/ (checkpoints, reports, result.json, flow.log); outroot defaults to
# <repository>/work/timing_closure.  With -final 1 and timing met, the bitstream/.ltx/reports are written
# to <resdir> (default <outroot>/results).  An attempt directory that already holds a flow.log is refused.
#
# Differences to the script of the campaign: input checkpoints and output directories are options instead of
# fixed workstation paths, and an existing flow.log is refused (the campaign script appended to it).
set HERE [file dirname [file normalize [info script]]]
set REPO [file normalize [file join $HERE .. ..]]

array set A {-name att1 -incr 0 -place_dir default -physopt_dir default -route_dir default
             -post_dir none -post2_dir none -threads 4 -startdcp "" -from place -final 1 -refdcp ""
             -seed "" -incr_dir "" -optdcp "" -outroot "" -resdir ""}
if {[llength $argv] % 2} {error "key value pairs expected"}
foreach {k v} $argv { if {![info exists A($k)]} {error "unknown option $k"}; set A($k) $v }
# run_attempt.cmd starts Vivado inside the attempt folder: relative paths are taken from the directory it was called from
if {[info exists ::env(RGBRN_TC_CWD)] && $::env(RGBRN_TC_CWD) ne ""} {
    foreach k {-optdcp -startdcp -refdcp -resdir} {
        if {$A($k) ne ""} {set A($k) [file normalize [file join $::env(RGBRN_TC_CWD) $A($k)]]}
    }
}
set SCR $A(-outroot); if {$SCR eq ""} {set SCR [file join $REPO work timing_closure]}
set SCR [file normalize $SCR]
set RES $A(-resdir); if {$RES eq ""} {set RES [file join $SCR results]}
set OPT_DCP $A(-optdcp)
set dcp $A(-startdcp); if {$dcp eq ""} {set dcp $OPT_DCP}
if {$dcp eq "" || ![file exists $dcp]} {error "start checkpoint missing: give -optdcp <system_wrapper_opt.dcp of the mixed build> or -startdcp"}
if {$A(-incr) && ($A(-refdcp) eq "" || ![file exists $A(-refdcp)])} {error "-incr 1 needs -refdcp <routed checkpoint of the TGn-B build>"}
set OUT [file join $SCR $A(-name)]
if {[file exists [file join $OUT flow.log]]} {error "attempt directory already used (flow.log exists): $OUT"}
file mkdir $OUT
set T0 [clock seconds]
set LOGF [open $OUT/flow.log a]
proc L {m} {
    global LOGF T0
    set t [clock format [clock seconds] -format {%Y-%m-%d %H:%M:%S}]
    puts $LOGF "$t (+[expr {[clock seconds]-$T0}]s) $m"; flush $LOGF
    puts "== $m"
}
L "attempt $A(-name) vivado [version -short] args: [array get A]"
set_param general.maxThreads $A(-threads)
if {$A(-seed) ne ""} { L "placer seed param: $A(-seed) -> [catch {set_param place.seed $A(-seed)} em] $em" }

proc dirargs {d} {
    if {$d eq "default" || $d eq ""} {return ""}
    if {[string match sub:* $d]} { return [list -subdirective [split [string range $d 4 end] ,]] }
    return [list -directive $d]
}
# run "cmd args"; if the directive is rejected (invalid value in this Vivado version) log it and retry with a fallback directive
proc run_dir {cmd d fb} {
    set a [dirargs $d]
    L "$cmd $a"
    if {[catch {eval $cmd $a} e]} {
        L "ERROR from $cmd $a : [string range $e 0 300]"
        if {[string match -nocase "*directive*" $e] || [string match -nocase "*invalid*" $e]} {
            set a [dirargs $fb]
            L "FALLBACK: $cmd $a"
            eval $cmd $a
        } else { error $e }
    }
}

# timing summary parse -> dict
proc parse_ts {f} {
    set fp [open $f r]; set txt [read $fp]; close $fp
    set lines [split $txt "\n"]
    set res [dict create wns "" tns "" tnsfail "" whs "" ths "" thsfail "" wpws "" tpws "" met ""]
    for {set i 0} {$i < [llength $lines]} {incr i} {
        if {[string match "*WNS(ns)*TNS(ns)*TNS Failing Endpoints*" [lindex $lines $i]]} {
            set vals [regexp -inline -all {[-+]?[0-9]+\.?[0-9]*} [lindex $lines [expr {$i+2}]]]
            dict set res wns [lindex $vals 0]; dict set res tns [lindex $vals 1]; dict set res tnsfail [lindex $vals 2]
            dict set res whs [lindex $vals 4]; dict set res ths [lindex $vals 5]; dict set res thsfail [lindex $vals 6]
            dict set res wpws [lindex $vals 8]; dict set res tpws [lindex $vals 9]
            break
        }
    }
    dict set res met [expr {[string match "*All user specified timing constraints are met*" $txt] ? 1 : 0}]
    return $res
}
proc quick_ts {tag} {
    global OUT
    set f $OUT/ts_$tag.rpt
    # (-no_detailed_paths cannot be combined with -max_paths in Vivado 2025.2; the earlier form aborted att1_incr
    #  right after place_design on 2026-11-26 01:03)
    report_timing_summary -delay_type min_max -no_detailed_paths -file $f
    set d [parse_ts $f]
    L "TIMING $tag: WNS=[dict get $d wns] TNS=[dict get $d tns] fail=[dict get $d tnsfail] WHS=[dict get $d whs] THS=[dict get $d ths] WPWS=[dict get $d wpws] met=[dict get $d met]"
    return $d
}
proc closed {d} {
    return [expr {[dict get $d wns] >= 0 && [dict get $d tns] == 0 && [dict get $d whs] >= 0 && [dict get $d ths] == 0 && [dict get $d wpws] >= 0 && [dict get $d tpws] == 0}]
}
proc reuse {tag} {
    global OUT
    catch {report_incremental_reuse -file $OUT/incr_reuse_$tag.rpt}
    if {[file exists $OUT/incr_reuse_$tag.rpt]} {
        set fp [open $OUT/incr_reuse_$tag.rpt r]; set t [read $fp]; close $fp
        foreach ln [split $t "\n"] { if {[regexp -nocase {reuse|fixed|percentage|%} $ln]} { L "REUSE($tag): [string trim $ln]" } }
    }
}

set stage_order {place physopt route post post2}
set from_idx [lsearch $stage_order $A(-from)]
L "open_checkpoint $dcp"
set t [clock seconds]
open_checkpoint $dcp
L "opened in [expr {[clock seconds]-$t}] s"
if {$A(-incr)} {
    L "read_checkpoint -incremental $A(-refdcp)"
    if {$A(-incr_dir) ne ""} { read_checkpoint -incremental $A(-refdcp) -directive $A(-incr_dir) } else { read_checkpoint -incremental $A(-refdcp) }
    reuse pre_place
}
set last ""
# ---- place
if {$from_idx <= 0} {
    set t [clock seconds]
    run_dir place_design $A(-place_dir) Explore
    L "place_design done in [expr {[clock seconds]-$t}] s"
    write_checkpoint -force $OUT/placed.dcp
    if {$A(-incr)} { reuse post_place }
    set last [quick_ts placed]
}
# ---- phys_opt (post place)
if {$from_idx <= 1 && $A(-physopt_dir) ne "none"} {
    set t [clock seconds]
    run_dir phys_opt_design $A(-physopt_dir) Explore
    L "phys_opt_design done in [expr {[clock seconds]-$t}] s"
    write_checkpoint -force $OUT/physopt.dcp
    set last [quick_ts physopt]
}
# ---- route
if {$from_idx <= 2} {
    set t [clock seconds]
    run_dir route_design $A(-route_dir) Explore
    L "route_design done in [expr {[clock seconds]-$t}] s"
    write_checkpoint -force $OUT/routed.dcp
    if {$A(-incr)} { reuse post_route }
    set last [quick_ts routed]
}
# ---- post-route phys_opt (optionally twice)
foreach {idx key tag} {3 -post_dir post 4 -post2_dir post2} {
    if {$from_idx <= $idx && $A($key) ne "none" && ![closed $last]} {
        set t [clock seconds]
        run_dir phys_opt_design $A($key) Explore
        L "post-route phys_opt_design done in [expr {[clock seconds]-$t}] s"
        write_checkpoint -force $OUT/${tag}_routed.dcp
        set last [quick_ts $tag]
    }
}
if {$last eq ""} { set last [quick_ts final] }
set is_closed [closed $last]
L "CLOSED=$is_closed"
# ---- reports on the final state
set REP $OUT
if {$is_closed && $A(-final)} { file mkdir $RES; set REP $RES }
report_timing_summary -max_paths 20 -report_unconstrained -file $REP/timing_summary_impl.rpt
set ts [parse_ts $REP/timing_summary_impl.rpt]
report_utilization -file $REP/utilization_impl.rpt
report_utilization -hierarchical -hierarchical_depth 4 -file $REP/utilization_hier_impl.rpt
report_clocks -file $REP/clocks_impl.rpt
report_route_status -file $REP/route_status_impl.rpt
report_clock_utilization -file $REP/clock_utilization_impl.rpt
catch {report_drc -file $REP/drc_impl.rpt}
catch {report_methodology -file $REP/methodology_impl.rpt}
catch {report_io -file $REP/io_impl.rpt}
catch {report_power -file $REP/power_impl.rpt}
if {$A(-incr)} { reuse final; catch {file copy -force $OUT/incr_reuse_final.rpt $REP/incremental_reuse_final.rpt} }
set bitp ""; set ltxp ""
if {$is_closed && $A(-final)} {
    write_bitstream -force $RES/zcu102_jtag_full.bit
    write_debug_probes -force $RES/zcu102_jtag_full.ltx
    catch {write_mem_info -force $RES/zcu102_jtag_full.mmi}
    file copy -force $OUT/[expr {[file exists $OUT/post2_routed.dcp] ? "post2_routed.dcp" : ([file exists $OUT/post_routed.dcp] ? "post_routed.dcp" : "routed.dcp")}] $OUT/final_routed.dcp
    set bitp $RES/zcu102_jtag_full.bit; set ltxp $RES/zcu102_jtag_full.ltx
    L "bitstream $bitp ([file size $bitp] B) ltx $ltxp ([file size $ltxp] B)"
}
# ---- result json
set rj [open $OUT/result.json w]
puts $rj "{"
puts $rj "  \"attempt\": \"$A(-name)\","
puts $rj "  \"incremental\": $A(-incr),"
puts $rj "  \"directives\": {\"place\": \"$A(-place_dir)\", \"phys_opt\": \"$A(-physopt_dir)\", \"route\": \"$A(-route_dir)\", \"post_route_phys_opt\": \"$A(-post_dir)\", \"post_route_phys_opt_2\": \"$A(-post2_dir)\"},"
puts $rj "  \"threads\": $A(-threads),"
puts $rj "  \"wns_ns\": [dict get $ts wns], \"tns_ns\": [dict get $ts tns], \"tns_failing_endpoints\": [dict get $ts tnsfail],"
puts $rj "  \"whs_ns\": [dict get $ts whs], \"ths_ns\": [dict get $ts ths], \"ths_failing_endpoints\": [dict get $ts thsfail],"
puts $rj "  \"wpws_ns\": [dict get $ts wpws], \"tpws_ns\": [dict get $ts tpws],"
puts $rj "  \"all_constraints_met_text\": [dict get $ts met],"
puts $rj "  \"closed\": $is_closed,"
puts $rj "  \"runtime_s\": [expr {[clock seconds]-$T0}],"
puts $rj "  \"bitstream\": \"[string map {\\ /} $bitp]\""
puts $rj "}"
close $rj
L "RESULT attempt=$A(-name) closed=$is_closed WNS=[dict get $ts wns] TNS=[dict get $ts tns] WHS=[dict get $ts whs] runtime=[expr {[clock seconds]-$T0}]s"
close $LOGF
exit 0
