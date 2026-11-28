# bu_hw.tcl -- target selection, whitelisted PS / DDR / PL accesses, FPGA programming, psu_init procedures,
# AXI timeout block. Every hardware command goes through ::bu::hw / ::bu::hwq (listed, and simulated in dry run).

# ---------------------------------------------------------------- connection and targets
proc ::bu::connect_hw {} {
    if {[catch {::bu::hw TGT "connect to the already running hw_server" connect -url $::bu::o(url)} m]} { fail "connect failed: $m" }
    set ::bu::connected 1
}
proc ::bu::disconnect_hw {} {
    if {$::bu::connected} {
        set ::bu::connected 0
        catch {::bu::hw TGT "disconnect" disconnect}
    }
}
proc ::bu::tfilter {name} {
    return [format {name =~ "%s" && jtag_cable_serial =~ "%s*"} $name $::bu::o(serial)]
}
proc ::bu::sel_target {which} {
    set name [expr {$which eq "psu" ? "PSU" : "PL"}]
    if {[catch {hw TGT "select the $name target on cable $::bu::o(serial)" targets -set -nocase -timeout 10 -filter [tfilter $name]} m]} {
        fail "cannot select the $name target: $m"
    }
    set ::bu::cur $which
}
proc ::bu::need {which} { if {$::bu::cur ne $which} { sel_target $which } }

proc ::bu::require_cores_halted {} {
    set l [hw TGT "state of the A53 cores (read only; they are never resumed)" targets -nocase -timeout 5 -filter [tfilter "Cortex-A53*"] -target-properties]
    require [expr {[llength $l] == 4}] "four Cortex-A53 targets listed (found [llength $l])"
    foreach t $l {
        set n [dict get $t name]
        set s [expr {[dict exists $t suspended] ? [dict get $t suspended] : "?"}]
        set r [expr {[dict exists $t state_reason] ? [dict get $t state_reason] : ""}]
        require [expr {[string is true -strict $s]}] "$n halted (suspended=$s, $r)"
    }
}

# ---------------------------------------------------------------- debug-port health after PL traffic
# A PL write is posted: if it never completes, the NEXT access through the debug port is the one that fails.
# So after the first PL access of a stage, any failed PS or DDR access also writes the PL lockout, and the
# unfinished-access marker of a PL write is cleared only by a later successful read.
proc ::bu::port_fail {what} {
    if {$::bu::pl_touched && !$::bu::pl_failed} {
        set ::bu::pl_failed 1
        set ::bu::pl_gate ""
        state_write PL_LOCKOUT "[ts] stage $::bu::stage: debug-port access failed after PL traffic: $what"
        log "!!!! DEBUG-PORT FAILURE AFTER PL TRAFFIC: $what. Lockout written; no further PL access; do not retry."
    }
    fail $what
}
proc ::bu::port_ok {} { if {$::bu::pl_touched} { state_delete PL_INFLIGHT } }

# ---------------------------------------------------------------- PS registers (whitelist in bu_regs.tcl)
proc ::bu::ps_info {addr} {
    set a [expr {$addr}]
    if {![dict exists $::bu::reg::ps $a]} { error "internal: PS address [hex $a] is not in the whitelist" }
    return [dict get $::bu::reg::ps $a]
}
proc ::bu::ps_rd {addr} {
    lassign [ps_info $addr] name access src
    need psu
    if {[catch {hw PS-RD $name mrd -force -value [hex $addr]} r]} { port_fail "PS read of $name [hex $addr] failed: $r" }
    port_ok
    set v [expr {[lindex $r 0] & 0xFFFFFFFF}]
    log "  [format %-18s $name] [hex $addr] = [hex $v]"
    return $v
}
# read-modify-write through xsdb init_ps (the same mask_write that psu_init uses), then read back
proc ::bu::ps_mask_write {addr mask val} {
    lassign [ps_info $addr] name access src
    if {$access ne "w"} { error "internal: $name is not writable" }
    need psu
    set op [format {mask_write 0X%08X 0x%08X 0x%08X} $addr $mask $val]
    if {[catch {hw PS-WR "$name  \[$src\]" init_ps $op} m]} { port_fail "write of $name failed: $m" }
    set rb [ps_rd $addr]
    require [expr {($rb & $mask) == ($val & $mask)}] "$name read-back: bits [hex $mask] = [hex [expr {$val & $mask}]]"
}
proc ::bu::ps_w1c {addr bits} {
    lassign [ps_info $addr] name access src
    if {$access ne "w1c"} { error "internal: $name is not a write-1-to-clear register" }
    need psu
    if {[catch {hw PS-WR "$name write-1-to-clear  \[$src\]" mwr -force [hex $addr] [hex $bits]} m]} { port_fail "write of $name failed: $m" }
}
proc ::bu::ps_w1 {addr val} {
    lassign [ps_info $addr] name access src
    if {$access ne "w1"} { error "internal: $name is not a request register" }
    need psu
    if {[catch {hw PS-WR "$name request  \[$src\]" mwr -force [hex $addr] [hex $val]} m]} { port_fail "write of $name failed: $m" }
}
# before reprogramming: put the PS-PL isolation back (PMU request), as AMD's PL loaders do (bu_regs.tcl)
proc ::bu::iso_restore {} {
    if {$::bu::o(iso_restore) ne "on"} {
        log "PS-PL isolation left unchanged before programming (-iso-restore off)"
        return
    }
    log "---- PS-PL isolation restore before programming (removed again after programming) ----"
    ps_rd $::bu::reg::REQ_ISO_STATUS
    ps_w1 $::bu::reg::REQ_ISO_INT_EN 0x4
    ps_w1 $::bu::reg::REQ_ISO_TRIG 0x4
    set t0 [now_us]
    while 1 {
        set s [ps_rd $::bu::reg::REQ_ISO_STATUS]
        if {($s & 0x4) == 0} break
        if {[now_us] - $t0 > 1000000} { fail "the PMU did not complete the isolation request within 1 s: PL not programmed" }
        nsleep 10
    }
    log "  ok: PS-PL isolation request completed"
}

# ---------------------------------------------------------------- DDR (only the bring-up windows)
proc ::bu::ddr_guard {addr nwords} {
    set a [expr {$addr}]
    set e [expr {$a + 4 * $nwords - 1}]
    foreach {lo hi} $::bu::reg::ddr_windows {
        if {($a % 4) == 0 && $nwords > 0 && $a >= $lo && $e <= $hi} return
    }
    error "internal: DDR range [hex $a]..[hex $e] is outside the bring-up windows"
}
proc ::bu::ddr_rd {addr n note} {
    ddr_guard $addr $n
    need psu
    if {[catch {hw DDR-RD $note mrd -force -value [hex $addr] $n} r]} { port_fail "DDR read at [hex $addr] failed: $r" }
    port_ok
    if {[llength $r] != $n} { fail "DDR read at [hex $addr]: [llength $r] words returned, expected $n" }
    set out {}
    foreach v $r { lappend out [expr {$v & 0xFFFFFFFF}] }
    return $out
}
proc ::bu::ddr_wr {addr words note} {
    ddr_guard $addr [llength $words]
    need psu
    set hl {}
    foreach w $words { lappend hl [hex $w] }
    if {[catch {hw DDR-WR $note mwr -force [hex $addr] $hl} m]} { port_fail "DDR write at [hex $addr] failed: $m" }
}
proc ::bu::ddr_wr_file {addr file nwords note} {
    ddr_guard $addr $nwords
    need psu
    if {[catch {hw DDR-WR $note mwr -force -bin -file $file [hex $addr] $nwords} m]} { port_fail "DDR load at [hex $addr] failed: $m" }
}
proc ::bu::ddr_rd_file {addr file nwords note} {
    ddr_guard $addr $nwords
    need psu
    if {[catch {hw DDR-RD $note mrd -force -bin -file $file [hex $addr] $nwords} m]} { port_fail "DDR dump at [hex $addr] failed: $m" }
    port_ok
}

# ---------------------------------------------------------------- PL: gate, accesses, failure handling
proc ::bu::gate_reset {} {
    variable gate
    set ::bu::pl_gate ""
    array unset gate
    array set gate {psregs 0 cfg 0 hb 0}
}
proc ::bu::gate_pass {flag} {
    variable gate
    set gate($flag) 1
}
proc ::bu::pl_open {design} {
    variable gate
    if {$::bu::pl_failed} { fail "a PL access already failed in this stage" }
    if {![info exists gate(psregs)] || !$gate(psregs)} { error "internal: PL gate opened without the PS register checks" }
    if {!$gate(cfg)} { error "internal: PL gate opened without checking FPGA configuration status" }
    if {$design eq "g3" && !$gate(hb)} { error "internal: g3 PL gate opened without the heartbeat check" }
    set ::bu::pl_gate $design
    logcmd GATE "PL gate OPEN for $design: all precondition checks passed" {}
}
proc ::bu::pl_guard {addr} {
    if {$::bu::pl_failed} { error "internal: PL access after a PL failure" }
    if {$::bu::pl_gate eq ""} { error "internal: PL access [hex $addr] with the gate closed" }
    set a [expr {$addr}]
    foreach w [set ::bu::reg::${::bu::pl_gate}_pl] { if {$w == $a} return }
    error "internal: PL address [hex $a] is not whitelisted for $::bu::pl_gate"
}
proc ::bu::pl_rd {addr note {quiet 0}} {
    pl_guard $addr
    need psu
    state_write PL_INFLIGHT "[ts] stage $::bu::stage: read [hex $addr] ($note) started and not finished"
    set ::bu::pl_touched 1
    if {$quiet} {
        set code [catch {hwq mrd -force -value [hex $addr]} r]
    } else {
        set code [catch {hw PL-RD $note mrd -force -value [hex $addr]} r]
    }
    if {$code} { pl_fail "read [hex $addr] ($note): $r" }
    state_delete PL_INFLIGHT
    set v [expr {[lindex $r 0] & 0xFFFFFFFF}]
    if {!$quiet} { log "  PL read  [hex $addr] = [hex $v]   $note" }
    return $v
}
proc ::bu::pl_wr {addr val note} {
    pl_guard $addr
    need psu
    state_write PL_INFLIGHT "[ts] stage $::bu::stage: write [hex $addr] = [hex $val] ($note) not yet confirmed by a later read"
    set ::bu::pl_touched 1
    if {[catch {hw PL-WR $note mwr -force [hex $addr] [hex $val]} m]} { pl_fail "write [hex $addr] ($note): $m" }
    log "  PL write [hex $addr] = [hex $val]   $note"
}
# poll until (value & mask) == (want & mask). Returns {value time_of_last_miss time_after_hit reads}.
# errmask: any of these bits set in a read value ends the stage at once.
proc ::bu::pl_poll {addr mask want timeout_ms interval_ms note {errmask 0}} {
    set t0 [now_us]
    set last_miss $t0
    set n 0
    while 1 {
        set ta [now_us]
        set v [pl_rd $addr $note [expr {$n > 0}]]
        set tb [now_us]
        incr n
        if {($v & $errmask) != 0} { fail "error bits in [hex $addr] = [hex $v] while waiting: $note" }
        if {($v & $mask) == ($want & $mask)} {
            log "  PL poll  [hex $addr] reached [hex $v] after $n reads   $note"
            return [list $v $last_miss $tb $n]
        }
        if {($tb - $t0) > $timeout_ms * 1000} { fail "timeout of $timeout_ms ms polling [hex $addr] ($note), last value [hex $v]" }
        set last_miss $ta
        nsleep $interval_ms
    }
}
proc ::bu::pl_fail {what} {
    set ::bu::pl_failed 1
    set ::bu::pl_gate ""
    state_write PL_LOCKOUT "[ts] stage $::bu::stage: $what"
    state_delete PL_INFLIGHT
    log "!!!! PL ACCESS FAILURE: $what"
    post_mortem
    fail "PL access failed: $what"
}
proc ::bu::post_mortem {} {
    log "post-mortem: PS registers only (no PL access); ends at the first read that fails"
    foreach a [list $::bu::reg::ATB_ERR_ISR $::bu::reg::AIB_ERR_ISR $::bu::reg::REQ_PWRUP_STATUS $::bu::reg::PWR_STATE] {
        if {[catch {ps_rd $a} m]} {
            log "  PS read failed too ($m): the debug port may be stuck. Do not retry; do not kill-and-restart blindly."
            return
        }
    }
    log "  the PS debug path still answers; see the values above"
}

# ---------------------------------------------------------------- AXI timeout block (best effort)
# Arm order (disable response, set type/command store, prescaler, clear flag, enable) follows the public
# Linux ATB driver patch (lwn.net/Articles/1022531, not AMD documentation); registers and bits: bu_regs.tcl.
# Documented purpose: UG1085 "AXI Timeout Block", WP516 p.5. Effectiveness for a stalled DAP access through
# HPM0 has NOT been verified anywhere here, and no AMD source read here gives the timeout length. By default
# only the prescaler ENABLE bit is set and its value stays at the reset value 0xFFFF (FPDH:369-383), the
# longest setting, so a slow but good access is not cut off; -atb-prescale N writes another value (that
# Linux patch uses 0x100).
proc ::bu::atb_arm {} {
    if {$::bu::o(atb) ne "on"} { log "AXI timeout block left unchanged (-atb off)"; return }
    log "AXI timeout block, FPD AFIFS0 (HPM0): best-effort backstop only; no gate relies on it"
    set ren [ps_rd $::bu::reg::ATB_RESP_EN]
    ps_rd $::bu::reg::ATB_CMD_STORE_EN
    ps_rd $::bu::reg::ATB_RESP_TYPE
    set pre [ps_rd $::bu::reg::ATB_PRESCALE]
    ps_rd $::bu::reg::ATB_ERR_ISR
    if {($ren & 0x2) && ($pre & 0x10000)} {
        log "  AFIFS0 timeout response already enabled by someone else: kept as found"
        ps_w1c $::bu::reg::ATB_ERR_ISR 0x2
    } else {
        ps_mask_write $::bu::reg::ATB_RESP_EN 0x2 0x0
        ps_mask_write $::bu::reg::ATB_RESP_TYPE 0x2 0x2
        ps_mask_write $::bu::reg::ATB_CMD_STORE_EN 0x2 0x2
        if {$pre & 0x10000} {
            log "  prescaler already enabled: value kept"
        } elseif {$::bu::o(atb_prescale) eq "keep"} {
            ps_mask_write $::bu::reg::ATB_PRESCALE 0x00010000 0x00010000
        } else {
            ps_mask_write $::bu::reg::ATB_PRESCALE 0x0001FFFF [expr {0x10000 | $::bu::o(atb_prescale)}]
        }
        ps_w1c $::bu::reg::ATB_ERR_ISR 0x2
        ps_mask_write $::bu::reg::ATB_RESP_EN 0x2 0x2
    }
    set isr [ps_rd $::bu::reg::ATB_ERR_ISR]
    require [expr {($isr & 0x2) == 0}] "ATB AFIFS0 timeout flag clear before the PL access"
}
proc ::bu::atb_check {tag} {
    if {$::bu::o(atb) ne "on"} return
    set isr [ps_rd $::bu::reg::ATB_ERR_ISR]
    if {$isr & 0x2} { pl_fail "AXI timeout block terminated a PL access ($tag), ERR_ATB_ISR [hex $isr]" }
}

# ---------------------------------------------------------------- FPGA
proc ::bu::fpga_state {} {
    need pl
    if {[catch {hw FPGA "configuration state" fpga -state} s]} { fail "fpga -state failed: $s" }
    log "  $s"
    return $s
}
proc ::bu::parse_config_status {s} {
    set d [dict create]
    foreach line [split $s "\n"] {
        if {[regexp {^\s*(.*\S)\s*:\s*(\d+)\s*$} $line -> n v]} { dict set d $n $v }
    }
    return $d
}
proc ::bu::cfg_bit {d prefix} {
    dict for {k v} $d { if {[string first $prefix $k] == 0} { return $v } }
    fail "configuration status has no field '$prefix'"
}
proc ::bu::check_config {tag} {
    need pl
    if {[catch {hw FPGA "configuration status ($tag)" fpga -config-status} s]} { fail "fpga -config-status failed: $s" }
    set d [parse_config_status $s]
    foreach {f want} {{END OF STARTUP (EOS) STATUS} 1 {DONE PIN} 1 {DONE INTERNAL SIGNAL STATUS} 1 {CRC ERROR} 0 {IDCODE ERROR} 0} {
        require [expr {[cfg_bit $d $f] == $want}] "config status $f = $want"
    }
    log "  config status PLL LOCK STATUS = [cfg_bit $d {PLL LOCK STATUS}] (reported only)"
    gate_pass cfg
}
proc ::bu::program {bit design} {
    gate_reset
    need pl
    state_delete g3_loaded
    state_write last_programmed "$design-incomplete"
    if {[catch {hw FPGA "program the PL with the $design bitstream" fpga -file $bit} m]} { fail "programming $design failed: $m" }
    set ::bu::cur ""
    check_config "after programming $design"
    state_write last_programmed $design
}

# ---------------------------------------------------------------- psu_init procedures of the g3 design
proc ::bu::load_psu_init {} {
    set p [file join $::bu::ws $::bu::art::psu]
    verify_sha $p $::bu::art::psu_sha "g3 psu_init.tcl"
    logcmd MISC "defines procedures and data only; touches no hardware" [list source $p]
    uplevel #0 [list source $p]
}
proc ::bu::psu_ops {var} {
    upvar #0 $var data
    if {![info exists data]} { fail "psu_init.tcl does not define $var" }
    set ops {}
    foreach line [split $data "\n"] {
        set t [string trim $line]
        if {$t eq "" || [string index $t 0] eq "#"} continue
        if {[regexp {^(mask_write|mask_poll)\s+(0[xX][0-9a-fA-F]+)\s+(0[xX][0-9a-fA-F]+)\s+(0[xX][0-9a-fA-F]+)$} $t -> c a m v]} {
            lappend ops [list $c [expr {$a}] [expr {$m}] [expr {$v}]]
        } elseif {[regexp {^mask_delay\s+(0[xX][0-9a-fA-F]+)\s+(\d+)$} $t -> a ms]} {
            lappend ops [list mask_delay [expr {$a}] [expr {$ms}]]
        } else {
            fail "unexpected line in psu_init data $var: $t"
        }
    }
    return $ops
}
proc ::bu::norm_ops {ops} {
    set out {}
    foreach op $ops {
        set n [list [lindex $op 0]]
        foreach x [lrange $op 1 end] { lappend n [expr {$x}] }
        lappend out $n
    }
    return $out
}
proc ::bu::fmt_op {op} {
    if {[lindex $op 0] eq "mask_delay"} { return "mask_delay [lindex $op 2] ms" }
    lassign $op c a m v
    return "$c [hex $a] [hex $m] [hex $v]"
}
proc ::bu::psu_run {procname var expected} {
    set ops [psu_ops $var]
    require [expr {$ops eq [norm_ops $expected]}] "$var holds exactly the [llength $expected] expected operations"
    need psu
    foreach op $ops { logcmd PSOP "performed by $procname in the next PSINIT line" [split [fmt_op $op] " "] }
    if {[catch {hw PSINIT "$procname of the g3 psu_init.tcl" $procname} m]} { fail "$procname failed: $m" }
}
