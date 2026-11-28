# bu_common.tcl -- options, logging, PASS/STOP, hashing, state files, live/dry dispatch.
# DEFAULT IS DRY RUN: without -live no hardware command is executed (every access is only listed).
# All procedures live in ::bu and stage scripts call them fully qualified. No procedure here is named like
# an xsdb command (xsdb "stop", "con", "rst" act on the processors; this harness never calls them).

namespace eval ::bu {
    variable o
    variable stage ""
    variable here ""
    variable ws ""
    variable rundir ""
    variable statedir ""
    variable logfd ""
    variable cmdfd ""
    variable ncmd 0
    variable nquiet 0
    variable connected 0
    variable cur ""
    variable pl_failed 0
    variable pl_touched 0
    variable pl_gate ""
    variable warnings {}
}

proc ::bu::parse_args {argl} {
    variable o
    array unset o
    array set o {
        live 0 check_only 0 prior auto atb on atb_prescale keep iso_restore on set_pl0 0 hb_selftest 1 smmu 0 hb 0
        url tcp:127.0.0.1:3121 serial {} out {} state {} sim_fault {} bit {} iq {}
    }
    if {[info exists ::env(RGBRN_JTAG_SERIAL)]} { set o(serial) $::env(RGBRN_JTAG_SERIAL) }
    set seen_live 0
    set seen_dry 0
    for {set i 0} {$i < [llength $argl]} {incr i} {
        set a [lindex $argl $i]
        switch -- $a {
            -live           { set o(live) 1 ; set seen_live 1 }
            -dry-run        { set seen_dry 1 }
            -check-only     { set o(check_only) 1 }
            -set-pl0        { set o(set_pl0) 1 }
            -no-hb-selftest { set o(hb_selftest) 0 }
            -smmu           { set o(smmu) 1 }
            -hb             { set o(hb) 1 }
            -prior - -atb - -atb-prescale - -iso-restore - -url - -serial - -out - -state-dir - -sim-fault - -bit - -iq {
                incr i
                if {$i >= [llength $argl]} { error "option $a needs a value" }
                set v [lindex $argl $i]
                switch -- $a {
                    -prior        { set o(prior) $v }
                    -atb          { set o(atb) $v }
                    -atb-prescale { set o(atb_prescale) $v }
                    -iso-restore  { set o(iso_restore) $v }
                    -url          { set o(url) $v }
                    -serial       { set o(serial) $v }
                    -out          { set o(out) $v }
                    -state-dir    { set o(state) $v }
                    -sim-fault    { lappend o(sim_fault) $v }
                    -bit          { set o(bit) $v }
                    -iq           { set o(iq) $v }
                }
            }
            default { error "unknown option '$a'" }
        }
    }
    if {$seen_live && $seen_dry} { error "give -live or -dry-run, not both" }
    if {$o(live) && $o(serial) eq ""} { error "live mode requires an explicit JTAG cable serial" }
    if {$o(live) && [llength $o(sim_fault)]} { error "-sim-fault works only in a dry run" }
    if {[lsearch -exact {auto none psfree psaxi g3} $o(prior)] < 0} { error "-prior must be auto|none|psfree|psaxi|g3" }
    if {[lsearch -exact {on off} $o(atb)] < 0} { error "-atb must be on|off" }
    if {[lsearch -exact {on off} $o(iso_restore)] < 0} { error "-iso-restore must be on|off" }
    if {$o(atb_prescale) ne "keep" &&
        (![string is integer -strict $o(atb_prescale)] || $o(atb_prescale) < 0 || $o(atb_prescale) > 0xFFFF)} {
        error "-atb-prescale must be keep or 0..0xFFFF"
    }
}

# ---------------------------------------------------------------- logging, STOP, checks
proc ::bu::ts {} {
    set us [clock microseconds]
    return [format "%s.%03d" [clock format [expr {$us / 1000000}] -format {%Y-%m-%d %H:%M:%S}] [expr {($us / 1000) % 1000}]]
}
proc ::bu::log {msg} {
    variable logfd
    set line "[ts] $msg"
    puts $line
    flush stdout
    if {$logfd ne ""} { puts $logfd $line ; flush $logfd }
}
proc ::bu::warn {msg} {
    variable warnings
    lappend warnings $msg
    log "WARNING: $msg"
}
# STOP: ends the stage; nothing after it runs
proc ::bu::fail {msg} {
    return -code error -errorcode {BU STOP} $msg
}
proc ::bu::require {ok msg} {
    if {$ok} { log "  ok: $msg" } else { return -code error -errorcode {BU STOP} "check failed: $msg" }
}
proc ::bu::hex {v} { return [format 0x%08X [expr {$v & 0xFFFFFFFF}]] }

# ---------------------------------------------------------------- stage frame
proc ::bu::main {stage_ here_ argl body} {
    set rc [catch {::bu::setup $stage_ $here_ $argl} msg opts]
    if {$rc == 0} {
        set rc [catch {uplevel #0 $body} msg opts]
    }
    set ex [::bu::finish $rc $msg $opts]
    exit $ex
}

proc ::bu::setup {stage_ here_ argl} {
    variable o
    variable stage
    variable here
    variable ws
    variable rundir
    variable statedir
    variable logfd
    variable cmdfd
    set stage $stage_
    set here [file normalize $here_]
    set ws [file normalize [file join $here .. .. .. ..]]
    parse_args $argl
    if {$o(out) ne ""} {
        set rundir [file normalize $o(out)]
    } else {
        set tag [clock format [clock seconds] -format %Y%m%d_%H%M%S]
        if {!$o(live)} { append tag _dry }
        set rundir [file join $ws work ps_board bringup ${stage}_$tag]
    }
    file mkdir $rundir
    if {$o(state) ne ""} {
        set statedir [file normalize $o(state)]
    } elseif {$o(live)} {
        set statedir [file join $ws work ps_board state]
    } else {
        set statedir [file join $rundir state]
    }
    file mkdir $statedir
    set logfd [open [file join $rundir log.txt] a]
    set cmdfd [open [file join $rundir commands.txt] a]
    if {$o(live)} {
        log "==== $stage : LIVE (hardware accesses will be performed) ===="
    } else {
        log "==== $stage : DRY RUN (nothing is performed; add -live to run on the board) ===="
    }
    log "options: [array get o]"
    log "run folder $rundir ; state folder $statedir"
    if {$o(live)} {
        foreach c {connect disconnect targets mrd mwr fpga jtag init_ps configparams} {
            if {[uplevel #0 [list namespace which -command $c]] eq "" && [info commands ::xsdb::$c] eq ""} {
                fail "live mode needs xsdb: command '$c' is not available"
            }
        }
    } else {
        uplevel #0 [list source [file join $here lib bu_sim.tcl]]
        ::bu::sim::init $stage
    }
}

proc ::bu::finish {rc msg opts} {
    variable pl_failed
    variable stage
    variable warnings
    variable logfd
    variable cmdfd
    variable ncmd
    variable nquiet
    # rc 2 = the stage body used "return" (check-only end): a normal end
    if {$pl_failed} {
        # a recorded PL or debug-port failure decides, even if some caller swallowed the error
        set ex 2
        if {$rc == 0 || $rc == 2} { set msg "a PL access, or the debug port after PL traffic, failed in this stage" }
    } elseif {$rc == 0 || $rc == 2} {
        set ex 0
    } elseif {$rc == 1 && [dict exists $opts -errorcode] && [lrange [dict get $opts -errorcode] 0 1] eq {BU STOP}} {
        set ex 1
    } else {
        set ex 3
    }
    catch {::bu::disconnect_hw}
    foreach w $warnings { log "warning (summary): $w" }
    if {$::bu::pl_touched && !$pl_failed && [file exists [state_path PL_INFLIGHT]]} {
        log "NOTE: a PL write of this stage was not confirmed by a later read. Every later stage stays blocked until [state_path PL_INFLIGHT] has been reviewed (run s9 first)."
    }
    log "commands listed: $ncmd (plus $nquiet repeated poll/sample commands); exit code $ex"
    if {$ex == 0} {
        log "==== PASS $stage ===="
    } elseif {$ex == 3} {
        log "==== STOP $stage (script or usage error, exit 3): $msg"
        if {[dict exists $opts -errorinfo]} { log [dict get $opts -errorinfo] }
    } else {
        log "==== STOP $stage (exit $ex): $msg ===="
    }
    if {$ex == 2} {
        log "A PL ACCESS FAILED: run no stage that touches the PL until [state_path PL_LOCKOUT] has been reviewed."
        log "Do not retry and do not power cycle at once: an armed AXI timeout block may still complete a stalled access. Wait a few minutes, then run s9 (read only) once."
    }
    if {$cmdfd ne ""} { close $cmdfd ; set cmdfd "" }
    if {$logfd ne ""} { close $logfd ; set logfd "" }
    return $ex
}

# ---------------------------------------------------------------- hashes and state files
proc ::bu::sha256 {path} {
    if {![file exists $path]} { fail "missing file $path" }
    if {$::tcl_platform(platform) ne "windows"} {
        if {[catch {exec sha256sum -- $path} out]} { fail "sha256sum failed: $out" }
        return [string toupper [lindex $out 0]]
    }
    if {[catch {exec certutil -hashfile [file nativename $path] SHA256} out]} { fail "certutil failed: $out" }
    foreach line [split $out "\n"] {
        set h [string map [list " " "" "\r" ""] $line]
        if {[regexp {^[0-9a-fA-F]{64}$} $h]} { return [string toupper $h] }
    }
    fail "no SHA-256 in certutil output for $path"
}
proc ::bu::verify_sha {path want label} {
    set got [sha256 $path]
    log "$label: $path"
    log "  SHA-256 $got"
    require [expr {$got eq [string toupper $want]}] "$label SHA-256 is the expected [string range $want 0 15]..."
}
proc ::bu::state_path {name} { return [file join $::bu::statedir $name.txt] }
proc ::bu::state_write {name text} {
    set f [open [state_path $name] w]
    puts $f $text
    close $f
}
proc ::bu::state_read {name} {
    set p [state_path $name]
    if {[file exists $p]} {
        set f [open $p r]
        set t [string trim [read $f]]
        close $f
        return $t
    }
    if {!$::bu::o(live)} { return [::bu::sim::state_default $name] }
    return ""
}
proc ::bu::state_delete {name} { file delete -force [state_path $name] }

# ---------------------------------------------------------------- time (virtual in dry run)
proc ::bu::now_us {} {
    if {$::bu::o(live)} { return [clock microseconds] }
    return [::bu::sim::now]
}
proc ::bu::nsleep {ms} {
    if {$::bu::o(live)} { after $ms } else { ::bu::sim::advance [expr {$ms * 1000}] }
}

# ---------------------------------------------------------------- command dispatch
proc ::bu::logcmd {kind note words} {
    variable ncmd
    variable cmdfd
    incr ncmd
    set line [format {[%04d] %-6s %s} $ncmd $kind $words]
    if {$note ne ""} { append line "   # $note" }
    if {$cmdfd ne ""} { puts $cmdfd $line ; flush $cmdfd }
    if {$::bu::o(live)} { log "CMD $line" } else { log "DRY $line" }
}
# every hardware command goes through hw (listed) or hwq (repeats of a listed command: counted only)
proc ::bu::hw {kind note args} {
    logcmd $kind $note $args
    if {!$::bu::o(live)} { return [::bu::sim::do $args] }
    return [uplevel #0 $args]
}
proc ::bu::hwq {args} {
    variable nquiet
    incr nquiet
    if {!$::bu::o(live)} { return [::bu::sim::do $args] }
    return [uplevel #0 $args]
}
