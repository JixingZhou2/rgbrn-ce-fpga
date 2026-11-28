# ps_session.tcl -- load the campaign harness into ONE persistent xsdb session.
#
#   interactive :  xsdb% source <campaign>/tcl/ps_session.tcl
#                  xsdb% ::camp::session_open <logdir>                 (connect, select PSU, load g3 psu_init)
#                  xsdb% ::camp::program_g3 "<statement if the loaded design is unknown>"
#                  xsdb% ::psboard::led_bscan <dir>      (PL-TAP heartbeat; or ::psboard::led_confirm "<who saw it, how>")
#                  xsdb% ::psboard::release_check
#                  xsdb% ::camp::run_job <job.json> <run dir>
#   after bring-up s3 passed (nothing programmed since):  session_open, then
#                  xsdb% ::psboard::adopt_bringup
#                  xsdb% ::psboard::release_check
#   command queue: <campaign>\run_session.ps1 -Queue <queue dir> -LogDir <log dir> -Live
#                  (checks hw_server on 3121, one JTAG client, no lockout; runs
#                  xsdb.bat <campaign>/tcl/ps_session.tcl serve <queue dir> <log dir> <url>)
#                  then drop Tcl command files into <queue dir>/inbox (write name.tmp, rename to name.tcl);
#                  results appear in <queue dir>/outbox/name.json; create <queue dir>/stop to end.
# Rules (PS_TEST_PLAN section 0): one JTAG client (end this session before any bring-up stage, and vice versa),
# no blind retry, never run B20 scripts, never resume Linux.  Once the power logger runs on A53 #0 the
# bring-up stages refuse to run (they require all four cores halted).
# Shared PL state (::camp::CFG state_dir = harness/bringup/state): a PL_LOCKOUT or foreign PL_INFLIGHT
# file there blocks PL access, programming and the logger start in this harness and in the bring-up.

set ::PSC_DIR [file dirname [file normalize [info script]]]
foreach ::PSC_F {ps_json ps_common ps_safety ps_board ps_power ps_campaign} {
    source [file join $::PSC_DIR $::PSC_F.tcl]
}
unset ::PSC_F

proc ::camp::session_open {logdir {url ""}} {
    variable CFG
    if {$url eq ""} { set url [dict get $CFG url] }
    file mkdir $logdir
    set stamp [clock format [clock seconds] -format %Y%m%d_%H%M%S]
    ::psc::open_log [file join $logdir "session_$stamp.log"]
    ::pssafe::open_trace [file join $logdir "hw_trace_session_$stamp.log"]
    ::psc::dump_constants [file join $logdir "constants_$stamp.csv"]
    ::pssafe::set_state_dir [dict get $CFG state_dir]
    foreach b [::pssafe::blockers] {
        ::psc::log "WARNING $b: PL access, programming and the logger start are refused until a person has reviewed it"
    }
    if {!$::pssafe::DRY && $::psboard::CABLE eq ""} { error "live mode requires RGBRN_JTAG_SERIAL" }
    ::psboard::connect $url
    ::psboard::select_psu
    ::psboard::load_psu_init [dict get $CFG psu_init]
    return [::camp::status]
}

# ---------------------------------------------------------------- optional command queue
namespace eval ::camp {
    variable SERVE_STOP 0
}

proc ::camp::serve_stop {} { set ::camp::SERVE_STOP 1; return stopping }

proc ::camp::serve_once {dir} {
    set files [lsort [glob -nocomplain -directory [file join $dir inbox] *.tcl]]
    if {![llength $files]} { return 0 }
    set f [lindex $files 0]
    set name [file rootname [file tail $f]]
    set running [file join $dir running "$name.tcl"]
    file rename -force $f $running
    ::psc::log "queue: $name start"
    set t0 [clock milliseconds]
    set code [catch {uplevel #0 [list source $running]} result opts]
    set einfo ""
    if {$code == 1} { set einfo [dict get $opts -errorinfo] }
    set doc [::psjson::jobj name [::psjson::jstr $name] code $code result [::psjson::jstr $result] \
        error_info [::psjson::jstr $einfo] ms [expr {[clock milliseconds] - $t0}] aborted $::pssafe::ABORTED \
        abort_reason [::psjson::jstr $::pssafe::ABORT_REASON] gate [::psjson::jstr $::pssafe::GATE] \
        finished [::psjson::jstr [::psc::iso]]]
    ::psc::write_text [file join $dir outbox "$name.json.tmp"] "[::psjson::write $doc]\n" lf
    file rename -force [file join $dir outbox "$name.json.tmp"] [file join $dir outbox "$name.json"]
    file rename -force $running [file join $dir done "$name.tcl"]
    ::psc::log "queue: $name done (code $code)"
    return 1
}

proc ::camp::serve {dir {idle_ms 200}} {
    variable SERVE_STOP
    set dir [file normalize $dir]
    foreach s {inbox running done outbox} { file mkdir [file join $dir $s] }
    set SERVE_STOP 0
    ::psc::log "command queue on $dir (create $dir/stop to end)"
    set beat 0
    while {!$SERVE_STOP && ![file exists [file join $dir stop]]} {
        if {![::camp::serve_once $dir]} {
            if {[clock milliseconds] - $beat > 2000} {
                set beat [clock milliseconds]
                ::psc::write_text [file join $dir heartbeat.txt] "[::psc::iso] aborted=$::pssafe::ABORTED gate=$::pssafe::GATE\n" lf
            }
            after $idle_ms
        }
    }
    ::psc::log "command queue stopped"
    if {$::pssafe::MARKER} {
        ::psc::log "WARNING: PL_INFLIGHT of this session remains ([::pssafe::state_path PL_INFLIGHT]): review before any PL access"
    }
}

# script arguments (xsdb may or may not put the script path first, as the bring-up scripts also allow for)
set ::PSC_ARGS [expr {[info exists ::argv] ? $::argv : ""}]
if {[llength $::PSC_ARGS] && [file normalize [lindex $::PSC_ARGS 0]] eq [file normalize [info script]]} {
    set ::PSC_ARGS [lrange $::PSC_ARGS 1 end]
}
if {[lindex $::PSC_ARGS 0] eq "serve"} {
    if {[llength $::PSC_ARGS] < 3} {
        puts "usage: ps_session.tcl serve <queue dir> <log dir> ?url?"
    } else {
        ::camp::session_open [lindex $::PSC_ARGS 2] [lindex $::PSC_ARGS 3]
        ::camp::serve [lindex $::PSC_ARGS 1]
    }
}
