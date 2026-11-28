# ps_safety.tcl -- safety layer.  EVERY hardware command of the campaign harness goes through this file.
#
# Conventions (PS_TEST_PLAN H2 and rule 4; board_20261120/STATUS.md lesson: one stalled PL read
# latched "AXI AP transaction error" and only a power cycle recovered the board):
#   * per-access catch, no retry: the first bus/DMA/timeout error sets a STICKY abort flag;
#     after it every access is refused until an operator calls ::pssafe::clear_abort "<why>"
#   * address + value whitelist: only the registers / DDR windows listed in install_rules
#     (each rule cites its source through the ::psc constants)
#   * PL gate: PL addresses are refused unless ::psboard has opened the gate after programming,
#     release checks, LED confirmation and a single ID read
#   * dry run (::pssafe::set_dry 1): every command and address is checked and logged, nothing is
#     sent to xsdb
#   * shared lockout of the bring-up scripts (harness/bringup lib/bu_common.tcl, lib/bu_hw.tcl), same
#     folder and file names: <state>/PL_LOCKOUT.txt is written when a PL access fails, or any access
#     fails after this session has touched the PL; <state>/PL_INFLIGHT.txt exists while a PL access, or
#     a PL transaction (::pssafe::pl_txn: release, one batch, clock check), is not confirmed finished.
#     If either file exists (a PL_INFLIGHT of another session, or one left by an abort of this session),
#     PL access, programming and the power-logger start are refused until a person has reviewed and
#     removed it
# Requires: ps_common.tcl.

namespace eval ::pssafe {
    variable DRY 0
    variable ABORTED 0
    variable ABORT_REASON ""
    variable ABORT_TIME ""
    variable GATE closed
    variable SCOPES {pl ddr ps}
    variable RULES {}
    variable AUDIT [dict create]
    variable HWLOG {}
    variable ABORT_HOOKS {}
    variable ACCESS_HOOKS {}
    variable TRACECH ""
    variable VERBOSE 0
    variable NACCESS 0
    variable SIM [dict create]
    variable SIMBIN [dict create]
    variable SIMBATCH [dict create]
    variable STATE_DIR ""        ;# shared PL_LOCKOUT / PL_INFLIGHT folder (bring-up convention)
    variable TOKEN "campaign pid [pid] session [clock microseconds]"
    variable MARKER 0            ;# this session wrote PL_INFLIGHT and has not removed it yet
    variable PL_TOUCHED 0        ;# a PL access has been issued in this session
    variable PENDING_WRITE 0     ;# a PL write not yet followed by a successful read
    variable TXN 0
}

# ---------------------------------------------------------------- whitelist
proc ::pssafe::rule {name scope lo hi perm check} {
    variable RULES
    lappend RULES [dict create name $name scope $scope lo [expr {$lo}] hi [expr {$hi}] perm $perm check $check]
}

proc ::pssafe::install_rules {} {
    variable RULES
    set RULES {}
    upvar #0 ::psc::C C
    set rx $C(RX_BASE)
    set br $C(BR_BASE)
    set dm $C(DMA_BASE)
    foreach {name off perm check} [list \
        rx_ctrl RX_CTRL rw {in 0 1} \
        rx_reg1 RX_REG1 rw [list in $C(RXV_REG1)] \
        rx_reg2 RX_REG2 rw [list in $C(RXV_REG2)] \
        rx_sens RX_SENS rw [list in $C(RXV_SENS)] \
        rx_fc   RX_FC   rw [list in $C(RXV_FC)] \
        rx_trig RX_TRIG rw [list in $C(RXV_TRIG)] \
        rx_sym  RX_SYM  rw [list in $C(RXV_SYM)] \
        rx_rev  RX_REV  r  {any}] {
        ::pssafe::rule $name pl [expr {$rx + $C($off)}] [expr {$rx + $C($off) + 3}] $perm $check
    }
    foreach {name off perm check} [list \
        br_ctrl     BR_CTRL     rw [list in $C(CTRL_RUN) $C(CTRL_SOFTRST)] \
        br_status   BR_STATUS   r  {any} \
        br_div      BR_DIV      r  {any} \
        br_rec_mask BR_REC_MASK rw {in 0x00 0x04 0xBE} \
        br_drain    BR_DRAIN    rw [list in $C(DRAIN_DEFAULT) $C(DRAIN_CLOCKCHK)] \
        br_samples  BR_SAMPLES  r {any} \
        br_uflow    BR_UNDERFLOW r {any} \
        br_records  BR_RECORDS  r {any} \
        br_drops    BR_DROPS    r {any} \
        br_pkts     BR_PKTS     r {any} \
        br_fcsok    BR_FCS_OK   r {any} \
        br_id       BR_ID       r {any}] {
        ::pssafe::rule $name pl [expr {$br + $C($off)}] [expr {$br + $C($off) + 3}] $perm $check
    }
    foreach {name off perm check} [list \
        mm2s_dmacr MM2S_DMACR rw [list in $C(DMACR_RESET) $C(DMACR_RUN_IOC)] \
        mm2s_dmasr MM2S_DMASR rw [list in $C(DMASR_IRQ_W1C)] \
        mm2s_sa    MM2S_SA    rw [list in $C(IQ_BASE)] \
        mm2s_samsb MM2S_SA_MSB rw {in 0} \
        mm2s_len   MM2S_LENGTH rw [list range 4 $C(IQ_SIZE) 4] \
        s2mm_dmacr S2MM_DMACR rw [list in $C(DMACR_RESET) $C(DMACR_RUN_IOC)] \
        s2mm_dmasr S2MM_DMASR rw [list in $C(DMASR_IRQ_W1C)] \
        s2mm_da    S2MM_DA    rw [list in $C(REC_BASE)] \
        s2mm_damsb S2MM_DA_MSB rw {in 0} \
        s2mm_len   S2MM_LENGTH rw [list range 8 $C(REC_SIZE) 8]] {
        ::pssafe::rule $name pl [expr {$dm + $C($off)}] [expr {$dm + $C($off) + 3}] $perm $check
    }
    # DDR windows used by the campaign (all below DDR_TOP)
    ::pssafe::rule ddr_iq  ddr $C(IQ_BASE)  [expr {$C(IQ_BASE) + $C(IQ_SIZE) - 1}]   rw {any}
    ::pssafe::rule ddr_rec ddr $C(REC_BASE) [expr {$C(REC_BASE) + $C(REC_SIZE) - 1}] rw {any}
    ::pssafe::rule ddr_pwrlog ddr $C(PWR_LOG_BASE) [expr {$C(PWR_LOG_LIMIT) - 1}]    r  {any}
    # PS registers, read only
    foreach {name reg} {
        ps_boot_mode PS_BOOT_MODE_USER ps_pwrup_stat PS_REQ_PWRUP_STAT ps_gpio5_data PS_GPIO5_DATA
        ps_gpio5_dirm PS_GPIO5_DIRM ps_gpio5_oen PS_GPIO5_OEN ps_afi_fs PS_AFI_FS
        ps_afifm2_rd PS_AFIFM2_RDCTRL ps_afifm2_wr PS_AFIFM2_WRCTRL ps_rst_fpd PS_RST_FPD_TOP
        ps_rst_lpd PS_RST_LPD_TOP ps_rst_ddr PS_RST_DDR_SS ps_ddrc_stat PS_DDRC_STAT ps_pgsr0 PS_DDRPHY_PGSR0
        ps_pwr_state PS_PWR_STATE ps_aib_req PS_AIB_REQ ps_aib_ack PS_AIB_ACK ps_rst_iou2 PS_RST_LPD_IOU2
        ps_iso_stat PS_REQ_ISO_STAT ps_atb_isr PS_ATB_ERR_ISR ps_atb_cmd PS_ATB_CMD_STORE
        ps_atb_resp_en PS_ATB_RESP_EN ps_atb_resp_type PS_ATB_RESP_TYPE ps_atb_prescale PS_ATB_PRESCALE
    } {
        ::pssafe::rule $name ps $C($reg) [expr {$C($reg) + 3}] r {any}
    }
    # PS-PL isolation request before programming (scope "iso", ::psboard::iso_restore only)
    ::pssafe::rule iso_int_en iso $C(PS_REQ_ISO_INT_EN) [expr {$C(PS_REQ_ISO_INT_EN) + 3}] w [list in $C(PS_ISO_PL_NONPCAP)]
    ::pssafe::rule iso_trig   iso $C(PS_REQ_ISO_TRIG)   [expr {$C(PS_REQ_ISO_TRIG) + 3}]   w [list in $C(PS_ISO_PL_NONPCAP)]
    # PL reset line pl_resetn0 (EMIO bank 5 bit 31), pulsed by ::psboard::reset_hold_check only (read-modify-write
    # of bit 31, as psu_ps_pl_reset_config and the bring-up reset_hold_check do)
    ::pssafe::rule plreset_gpio plreset $C(PS_GPIO5_DATA) [expr {$C(PS_GPIO5_DATA) + 3}] w {any}
    # AXI timeout block (scope "atb", ::psboard::atb_arm only; read-modify-write of bit 1 / the prescaler)
    ::pssafe::rule atb_isr       atb $C(PS_ATB_ERR_ISR)   [expr {$C(PS_ATB_ERR_ISR) + 3}]   w [list in $C(PS_ATB_AFIFS0)]
    ::pssafe::rule atb_cmd       atb $C(PS_ATB_CMD_STORE) [expr {$C(PS_ATB_CMD_STORE) + 3}] w {range 0 7 1}
    ::pssafe::rule atb_resp_en   atb $C(PS_ATB_RESP_EN)   [expr {$C(PS_ATB_RESP_EN) + 3}]   w {range 0 7 1}
    ::pssafe::rule atb_resp_type atb $C(PS_ATB_RESP_TYPE) [expr {$C(PS_ATB_RESP_TYPE) + 3}] w {range 0 7 1}
    ::pssafe::rule atb_prescale  atb $C(PS_ATB_PRESCALE)  [expr {$C(PS_ATB_PRESCALE) + 3}]  w {range 0 0x1FFFF 1}
    # power-logger start only (scope "power", enabled inside ::pssafe::with_scope power {...})
    ::pssafe::rule pwr_mio14 power $C(PS_MIO14) [expr {$C(PS_MIO14) + 3}] rw [list masked $C(PS_MIO_MASK) $C(PS_MIO_VAL)]
    ::pssafe::rule pwr_mio15 power $C(PS_MIO15) [expr {$C(PS_MIO15) + 3}] rw [list masked $C(PS_MIO_MASK) $C(PS_MIO_VAL)]
    ::pssafe::rule pwr_i2c0ref power $C(PS_I2C0_REF) [expr {$C(PS_I2C0_REF) + 3}] rw [list masked $C(PS_I2C0_REF_MASK) $C(PS_I2C0_REF_VAL)]
    ::pssafe::rule pwr_ocm power $C(OCM_APP_BASE) [expr {$C(OCM_APP_BASE) + $C(OCM_APP_SIZE) - 1}] rw {any}
    ::pssafe::rule pwr_hdr_clear power $C(PWR_LOG_BASE) [expr {$C(PWR_LOG_BASE) + $C(PWR_HDR_BYTES) - 1}] w {in 0}
    return [llength $RULES]
}

proc ::pssafe::in_pl {addr} {
    return [expr {$addr >= $::psc::C(PL_LO) && $addr <= $::psc::C(PL_HI)}]
}

# first rule (in an active scope) that contains addr and permits dir ("r"/"w"); "" when none
proc ::pssafe::lookup {addr dir} {
    variable RULES
    variable SCOPES
    foreach r $RULES {
        if {$addr < [dict get $r lo] || $addr > [dict get $r hi]} { continue }
        if {[lsearch -exact $SCOPES [dict get $r scope]] < 0} { continue }
        if {[string first $dir [dict get $r perm]] < 0} { continue }
        return $r
    }
    return ""
}

proc ::pssafe::value_ok {check v} {
    set kind [lindex $check 0]
    switch -- $kind {
        any { return 1 }
        in {
            foreach x [lrange $check 1 end] { if {$v == $x} { return 1 } }
            return 0
        }
        range {
            lassign $check -> lo hi step
            return [expr {$v >= $lo && $v <= $hi && ($v % $step) == 0}]
        }
        masked {
            lassign $check -> mask want
            return [expr {($v & $mask) == ($want & $mask)}]
        }
        default { return 0 }
    }
}

# Pure check, no side effects: "" when allowed, otherwise the reason.
#   dir r|w ; addr byte address ; n 32-bit words ; values list (writes of registers), "" for bulk writes
proc ::pssafe::check {dir addr n {values ""}} {
    if {![string is wideinteger -strict $addr]} { return "address '$addr' is not an integer" }
    if {$addr < 0 || $addr > 0xFFFFFFFF} { return "address [format 0x%llX $addr] outside 32-bit space" }
    if {$addr % 4} { return "address [::psc::xaddr $addr] not word aligned" }
    if {$n < 1} { return "word count $n < 1" }
    set end [expr {$addr + 4 * $n}]
    set pos $addr
    set k 0
    while {$pos < $end} {
        set r [::pssafe::lookup $pos $dir]
        if {$r eq ""} { return "$dir [::psc::xaddr $pos] not in the whitelist (active scopes [join $::pssafe::SCOPES ,])" }
        set chk [dict get $r check]
        if {[lindex $chk 0] eq "any"} {
            set next [expr {min($end, [dict get $r hi] + 1)}]
            incr k [expr {($next - $pos) / 4}]
            set pos $next
            continue
        }
        if {$dir eq "w"} {
            if {$k >= [llength $values]} { return "bulk write to value-restricted register [dict get $r name] refused" }
            set v [lindex $values $k]
            if {![::pssafe::value_ok $chk $v]} {
                return "value [format 0x%08X $v] not allowed for [dict get $r name] at [::psc::xaddr $pos] ($chk)"
            }
        }
        set pos [expr {$pos + 4}]
        incr k
    }
    return ""
}

# ---------------------------------------------------------------- abort / gate / scopes
proc ::pssafe::abort {reason} {
    variable ABORTED
    variable ABORT_REASON
    variable ABORT_TIME
    variable GATE
    variable ABORT_HOOKS
    variable MARKER
    set GATE closed
    if {$MARKER} {
        # an unfinished PL operation: from now on the file blocks this session as well (review needed)
        set MARKER 0
        ::psc::log "ABORT: PL_INFLIGHT stays in the shared state folder until a person has reviewed it"
    }
    if {!$ABORTED} {
        set ABORTED 1
        set ABORT_REASON $reason
        set ABORT_TIME [::psc::iso]
        ::psc::log "ABORT: $reason"
        ::psc::log "ABORT: harness locked. No retry. Diagnose first; a stalled PL access may need a power cycle (PS_TEST_PLAN section 6)."
        foreach h $ABORT_HOOKS { catch {uplevel #0 [list {*}$h $reason]} }
    } else {
        ::psc::log "ABORT (already locked): $reason"
    }
}

proc ::pssafe::fail {reason} {
    ::pssafe::abort $reason
    return -code error "PSABORT: $reason"
}

proc ::pssafe::check_abort {} {
    variable ABORTED
    variable ABORT_REASON
    if {$ABORTED} { return -code error "PSABORT: access refused, harness locked since $::pssafe::ABORT_TIME ($ABORT_REASON)" }
}

proc ::pssafe::clear_abort {why} {
    variable ABORTED
    variable ABORT_REASON
    if {[string length [string trim $why]] < 10} { error "clear_abort needs a written reason (what was diagnosed)" }
    ::psc::log "clear_abort: previous reason '$ABORT_REASON'; operator note: $why"
    set ABORTED 0
    set ABORT_REASON ""
    foreach b [::pssafe::blockers] { ::psc::log "clear_abort: still blocked: $b (remove only after review)" }
}

# ---------------------------------------------------------------- shared lockout state (bring-up convention)
proc ::pssafe::set_state_dir {dir} {
    variable STATE_DIR
    variable MARKER
    set dir [file normalize $dir]
    if {$MARKER && $dir ne $STATE_DIR} { error "cannot change the state folder while PL_INFLIGHT of this session exists" }
    file mkdir $dir
    set STATE_DIR $dir
    ::psc::log "shared PL state folder: $dir"
    return $dir
}
proc ::pssafe::state_path {name} {
    variable STATE_DIR
    return [file join $STATE_DIR $name.txt]
}
# text written as the bring-up scripts do (one line); a few retries because virus scanners can hold a file briefly
proc ::pssafe::state_write {name text} {
    set p [::pssafe::state_path $name]
    for {set i 1} {1} {incr i} {
        set code [catch {
            set f [open $p w]
            puts $f $text
            close $f
        } e]
        if {!$code} { return }
        if {$i >= 5} { error "cannot write $p: $e" }
        after 50
    }
}
proc ::pssafe::state_read {name} {
    set p [::pssafe::state_path $name]
    if {![file exists $p]} { return "" }
    set f [open $p r]
    set t [string trim [read $f]]
    close $f
    return $t
}
proc ::pssafe::state_delete {name} {
    file delete -force [::pssafe::state_path $name]
}
# files that forbid PL access (empty in dry mode or when no folder is set)
proc ::pssafe::blockers {} {
    variable DRY
    variable STATE_DIR
    variable MARKER
    set out {}
    if {$DRY || $STATE_DIR eq ""} { return $out }
    foreach n {PL_LOCKOUT PL_INFLIGHT} {
        if {![file exists [::pssafe::state_path $n]]} continue
        if {$n eq "PL_INFLIGHT" && $MARKER} continue
        lappend out "[::pssafe::state_path $n] exists ([string range [::pssafe::state_read $n] 0 200])"
    }
    return $out
}
proc ::pssafe::require_no_blockers {what} {
    set b [::pssafe::blockers]
    if {[llength $b]} {
        error "$what refused: [join $b {; }]. Review (a PS reset or power cycle may be needed) before removing the file."
    }
}
proc ::pssafe::lockout {what} {
    variable DRY
    variable STATE_DIR
    variable TOKEN
    variable MARKER
    if {$DRY} return
    ::psc::log "!!!! PL LOCKOUT: $what"
    if {$STATE_DIR eq ""} { ::psc::log "!!!! no state folder configured: lockout file NOT written" ; return }
    set p [::pssafe::state_path PL_LOCKOUT]
    if {![file exists $p]} {
        if {[catch {::pssafe::state_write PL_LOCKOUT "[::psc::iso] $TOKEN: $what"} e]} { ::psc::log "!!!! $e" }
    }
    if {$MARKER && [file exists $p]} {
        catch {::pssafe::state_delete PL_INFLIGHT}
        set MARKER 0
    }
    ::psc::log "!!!! run nothing that touches the PL until $p has been reviewed (bring-up s9 reads PS registers only)"
    ::psc::log "!!!! do not retry and do not power cycle at once: an armed AXI timeout block may still complete a stalled access; wait a few minutes, then run s9 once"
}
# called by _guard before a PL access in a live session
proc ::pssafe::_mark_pl {dir addr n tag} {
    variable TOKEN
    variable MARKER
    variable PL_TOUCHED
    variable PENDING_WRITE
    if {!$MARKER || ![file exists [::pssafe::state_path PL_INFLIGHT]]} {
        if {[catch {::pssafe::state_write PL_INFLIGHT "[::psc::iso] $TOKEN: PL [expr {$dir eq "w" ? "write" : "read"}] [::psc::xaddr $addr] x$n ($tag) started and not confirmed finished"} e]} {
            ::pssafe::fail "no PL access without the PL_INFLIGHT marker: $e"
        }
        set MARKER 1
    }
    set PL_TOUCHED 1
    if {$dir eq "w"} { set PENDING_WRITE 1 }
}
# a successful read (PL, PS or DDR) confirms earlier posted writes (bring-up ::bu::port_ok)
proc ::pssafe::_confirm {} {
    variable DRY
    variable MARKER
    variable PENDING_WRITE
    variable TXN
    if {$DRY} return
    set PENDING_WRITE 0
    if {$MARKER && $TXN == 0} { ::pssafe::pl_settle }
}
proc ::pssafe::pl_settle {} {
    variable MARKER
    variable PENDING_WRITE
    if {!$MARKER} return
    if {$PENDING_WRITE} {
        ::psc::log "PL_INFLIGHT kept: the last PL write is not yet confirmed by a successful read"
        return
    }
    if {[catch {::pssafe::state_delete PL_INFLIGHT} e]} {
        ::psc::log "WARNING: cannot delete PL_INFLIGHT ($e); it keeps blocking other sessions"
        return
    }
    set MARKER 0
}
# one PL operation that must finish as a whole: PL_INFLIGHT is removed only if the script ends without
# error; otherwise it stays as a blocker (also for this session) until a person has reviewed it
proc ::pssafe::pl_txn {script} {
    variable TXN
    variable MARKER
    incr TXN
    set code [catch {uplevel 1 $script} result options]
    incr TXN -1
    if {$TXN == 0} {
        if {$code == 0} {
            ::pssafe::pl_settle
        } elseif {$MARKER} {
            set MARKER 0
            ::psc::log "PL transaction not completed: PL_INFLIGHT stays in the shared state folder until reviewed"
        }
    }
    return -options $options $result
}
# a failed command: lockout when it concerned the PL or came after PL traffic (bring-up pl_fail / port_fail)
proc ::pssafe::_access_failed {dir addr n tag msg} {
    variable DRY
    variable PL_TOUCHED
    if {$DRY} return
    if {$PL_TOUCHED || [::pssafe::in_pl $addr] || [::pssafe::in_pl [expr {$addr + 4 * $n - 1}]]} {
        ::pssafe::lockout "[expr {$dir eq "w" ? "write" : "read"}] [::psc::xaddr $addr] x$n ($tag) failed: $msg"
    }
}

proc ::pssafe::gate_close {why} {
    variable GATE
    if {$GATE ne "closed"} { ::psc::log "PL gate closed ($why)" }
    set GATE closed
}
proc ::pssafe::gate_probe {} {
    variable GATE
    ::pssafe::check_abort
    set GATE probe
    ::psc::log "PL gate: probe (exactly one read of the bridge ID register is allowed)"
}
proc ::pssafe::gate_open {why} {
    variable GATE
    ::pssafe::check_abort
    set GATE open
    ::psc::log "PL gate open ($why)"
}

proc ::pssafe::with_scope {scope script} {
    variable SCOPES
    set saved $SCOPES
    if {[lsearch -exact $SCOPES $scope] < 0} { lappend SCOPES $scope }
    set code [catch {uplevel 1 $script} result options]
    set SCOPES $saved
    return -options $options $result
}

# ---------------------------------------------------------------- bookkeeping
proc ::pssafe::set_dry {on} {
    variable DRY
    set DRY [expr {$on ? 1 : 0}]
    ::psc::log "dry run mode = $DRY"
}

proc ::pssafe::open_trace {path} {
    variable TRACECH
    if {$TRACECH ne ""} { catch {close $TRACECH} }
    file mkdir [file dirname $path]
    set TRACECH [open $path a]
}
proc ::pssafe::close_trace {} {
    variable TRACECH
    if {$TRACECH ne ""} { catch {close $TRACECH} }
    set TRACECH ""
}
proc ::pssafe::trace {line} {
    variable TRACECH
    if {$TRACECH ne ""} { puts $TRACECH "[::psc::iso] $line" }
}
proc ::pssafe::flush_trace {} {
    variable TRACECH
    if {$TRACECH ne ""} { flush $TRACECH }
}

proc ::pssafe::audit {dir addr n tag} {
    variable AUDIT
    variable NACCESS
    incr NACCESS
    set key [list $dir $addr $n]
    if {[dict exists $AUDIT $key]} {
        set e [dict get $AUDIT $key]
        dict set e count [expr {[dict get $e count] + 1}]
        dict set AUDIT $key $e
    } else {
        dict set AUDIT $key [dict create count 1 tag $tag scopes $::pssafe::SCOPES]
    }
}

proc ::pssafe::write_audit {path} {
    variable AUDIT
    set out [list "access,address,words,count,first_tag,rule,scope"]
    set keys [lsort -command ::pssafe::_cmp_key [dict keys $AUDIT]]
    foreach k $keys {
        lassign $k dir addr n
        set e [dict get $AUDIT $k]
        set saved $::pssafe::SCOPES
        set ::pssafe::SCOPES [dict get $e scopes]
        set r [::pssafe::lookup $addr $dir]
        set ::pssafe::SCOPES $saved
        set rname ""
        set rscope ""
        if {$r ne ""} { set rname [dict get $r name]; set rscope [dict get $r scope] }
        lappend out [::psc::csv_line [list $dir [::psc::xaddr $addr] $n [dict get $e count] [dict get $e tag] $rname $rscope]]
    }
    ::psc::write_text $path "[join $out \n]\n"
    return [llength $keys]
}
proc ::pssafe::_cmp_key {a b} {
    lassign $a da aa na
    lassign $b db ab nb
    if {$aa != $ab} { return [expr {$aa < $ab ? -1 : 1}] }
    if {$da ne $db} { return [string compare $da $db] }
    return [expr {$na < $nb ? -1 : ($na > $nb ? 1 : 0)}]
}

proc ::pssafe::_guard {dir addr n values tag} {
    variable GATE
    variable ACCESS_HOOKS
    variable DRY
    variable STATE_DIR
    ::pssafe::check_abort
    set why [::pssafe::check $dir $addr $n $values]
    if {$why ne ""} { ::pssafe::fail "whitelist reject ($tag): $why" }
    set span_hi [expr {$addr + 4 * $n - 1}]
    set pl [expr {[::pssafe::in_pl $addr] || [::pssafe::in_pl $span_hi]}]
    if {$pl} {
        switch -- $GATE {
            open { }
            probe {
                if {!($dir eq "r" && $addr == $::psc::C(BR_BASE) + $::psc::C(BR_ID) && $n == 1)} {
                    ::pssafe::fail "PL access [::psc::xaddr $addr] ($tag) while only the ID probe is allowed"
                }
                set GATE probe_used
            }
            default { ::pssafe::fail "PL access [::psc::xaddr $addr] ($tag) while the PL gate is $GATE" }
        }
        if {!$DRY} {
            if {$STATE_DIR eq ""} { ::pssafe::fail "PL access [::psc::xaddr $addr] ($tag) with no shared state folder (::camp::session_open sets it)" }
            set b [::pssafe::blockers]
            if {[llength $b]} { ::pssafe::fail "PL access [::psc::xaddr $addr] ($tag) refused: [join $b {; }]" }
        }
    }
    foreach h $ACCESS_HOOKS {
        if {[catch {uplevel #0 [list {*}$h $dir $addr $n $tag]} e]} { ::pssafe::fail "access hook refused ($tag): $e" }
    }
    ::pssafe::audit $dir $addr $n $tag
    if {$pl && !$DRY} { ::pssafe::_mark_pl $dir $addr $n $tag }
}

# ---------------------------------------------------------------- memory access (current target)
proc ::pssafe::rd {addr {n 1} {tag ""}} {
    variable DRY
    variable VERBOSE
    set addr [expr {$addr}]
    ::pssafe::_guard r $addr $n "" $tag
    if {$DRY} {
        set v [::pssafe::sim_read $addr $n]
        ::pssafe::trace "DRY R [::psc::xaddr $addr] x$n ($tag)"
        return $v
    }
    if {[catch {mrd -force -value $addr $n} v]} {
        ::pssafe::_access_failed r $addr $n $tag $v
        ::pssafe::fail "bus error: mrd -force [::psc::xaddr $addr] $n ($tag): $v"
    }
    if {[llength $v] != $n} {
        ::pssafe::_access_failed r $addr $n $tag "short read"
        ::pssafe::fail "short read at [::psc::xaddr $addr] ($tag): got [llength $v] of $n words"
    }
    ::pssafe::_confirm
    if {$VERBOSE} { ::pssafe::trace "R [::psc::xaddr $addr] x$n = [lrange $v 0 7] ($tag)" }
    return $v
}

proc ::pssafe::rd1 {addr {tag ""}} {
    return [lindex [::pssafe::rd $addr 1 $tag] 0]
}

proc ::pssafe::wrn {addr values {tag ""}} {
    variable DRY
    set addr [expr {$addr}]
    set n [llength $values]
    set ints {}
    foreach v $values { lappend ints [expr {$v}] }
    ::pssafe::_guard w $addr $n $ints $tag
    if {$n <= 8} {
        set shown {}
        foreach v $ints { lappend shown [format 0x%08X $v] }
    } else {
        set shown "$n words"
    }
    if {$DRY} {
        ::pssafe::trace "DRY W [::psc::xaddr $addr] $shown ($tag)"
        ::pssafe::sim_write $addr $ints
        return
    }
    ::pssafe::trace "W [::psc::xaddr $addr] $shown ($tag)"
    ::pssafe::flush_trace
    if {[catch {mwr -force $addr $ints} e]} {
        ::pssafe::_access_failed w $addr $n $tag $e
        ::pssafe::fail "bus error: mwr -force [::psc::xaddr $addr] ($tag): $e"
    }
}

proc ::pssafe::wr {addr value {tag ""}} {
    ::pssafe::wrn $addr [list $value] $tag
}

# physical-address-space variants used only by the power-logger start on Cortex-A53 #0
# (same commands as sc_ocm_boot2.xsdb: -address-space PA, no -force)
proc ::pssafe::rd_pa {addr n tag} {
    variable DRY
    set addr [expr {$addr}]
    ::pssafe::_guard r $addr $n "" $tag
    if {$DRY} {
        ::pssafe::trace "DRY R(PA) [::psc::xaddr $addr] x$n ($tag)"
        return [::pssafe::sim_read $addr $n]
    }
    if {[catch {mrd -address-space PA -value $addr $n} v]} {
        ::pssafe::_access_failed r $addr $n $tag $v
        ::pssafe::fail "bus error: mrd -address-space PA [::psc::xaddr $addr] $n ($tag): $v"
    }
    if {[llength $v] != $n} {
        ::pssafe::_access_failed r $addr $n $tag "short read"
        ::pssafe::fail "short PA read at [::psc::xaddr $addr] ($tag)"
    }
    ::pssafe::_confirm
    return $v
}

proc ::pssafe::wr_pa {addr values tag} {
    variable DRY
    set addr [expr {$addr}]
    set ints {}
    foreach v $values { lappend ints [expr {$v}] }
    ::pssafe::_guard w $addr [llength $ints] $ints $tag
    set shown [expr {[llength $ints] <= 8 ? $ints : "[llength $ints] words"}]
    if {$DRY} {
        ::pssafe::trace "DRY W(PA) [::psc::xaddr $addr] $shown ($tag)"
        ::pssafe::sim_write $addr $ints
        return
    }
    ::pssafe::trace "W(PA) [::psc::xaddr $addr] $shown ($tag)"
    ::pssafe::flush_trace
    if {[catch {mwr -address-space PA $addr $ints} e]} {
        ::pssafe::_access_failed w $addr [llength $ints] $tag $e
        ::pssafe::fail "bus error: mwr -address-space PA [::psc::xaddr $addr] ($tag): $e"
    }
}

# binary block transfers (DDR / OCM windows only: value-restricted registers refuse bulk writes)
proc ::pssafe::rd_bin {addr nwords path tag} {
    variable DRY
    set addr [expr {$addr}]
    ::pssafe::_guard r $addr $nwords "" $tag
    file mkdir [file dirname $path]
    if {$DRY} {
        ::pssafe::trace "DRY R-BIN [::psc::xaddr $addr] x$nwords -> [file tail $path] ($tag)"
        ::psc::write_bin $path [::pssafe::sim_read_bin $addr $nwords]
        return
    }
    if {[file exists $path]} { file delete -force $path }
    if {[catch {mrd -force -bin -file $path $addr $nwords} e]} {
        ::pssafe::_access_failed r $addr $nwords $tag $e
        ::pssafe::fail "bus error: mrd -bin [::psc::xaddr $addr] $nwords ($tag): $e"
    }
    if {![file isfile $path] || [file size $path] != 4 * $nwords} {
        ::pssafe::_access_failed r $addr $nwords $tag "binary read: wrong file size"
        ::pssafe::fail "binary read [::psc::xaddr $addr] ($tag): file size != [expr {4 * $nwords}]"
    }
    ::pssafe::_confirm
}

proc ::pssafe::wr_bin {addr path nwords tag} {
    variable DRY
    set addr [expr {$addr}]
    if {![file isfile $path] || [file size $path] != 4 * $nwords} {
        ::pssafe::fail "binary write ($tag): $path is not exactly [expr {4 * $nwords}] bytes"
    }
    ::pssafe::_guard w $addr $nwords "" $tag
    if {$DRY} {
        ::pssafe::trace "DRY W-BIN [::psc::xaddr $addr] x$nwords <- [file tail $path] ($tag)"
        ::pssafe::sim_write_bin $addr [::psc::read_bin $path]
        return
    }
    ::pssafe::trace "W-BIN [::psc::xaddr $addr] x$nwords <- $path ($tag)"
    ::pssafe::flush_trace
    # the word count must be given: xsdb 2025.2 mwr needs "address num" with -bin (without num it errors)
    set options {-force}
    # Only the scratch DDR writes of the active power capture bypass debugger cache maintenance.
    if {[info exists ::pspow::SAMPLING] && $::pspow::SAMPLING && $tag in {iq_write rec_prefill}} {
        lappend options -bypass-cache-sync
    }
    if {[catch {mwr {*}$options -bin -file $path $addr $nwords} e]} {
        ::pssafe::_access_failed w $addr $nwords $tag $e
        ::pssafe::fail "bus error: mwr -bin [::psc::xaddr $addr] $nwords ($tag): $e"
    }
}

# timed poll: returns dict ok/err/value/polls/elapsed_ms.  A bus error aborts inside rd.
proc ::pssafe::poll {addr mask want timeout_ms interval_ms tag {errmask 0}} {
    set t0 [clock milliseconds]
    set polls 0
    while {1} {
        set v [::pssafe::rd1 $addr $tag]
        incr polls
        set el [expr {[clock milliseconds] - $t0}]
        if {$errmask != 0 && ($v & $errmask) != 0} {
            return [dict create ok 0 err 1 value $v polls $polls elapsed_ms $el]
        }
        if {($v & $mask) == $want} {
            return [dict create ok 1 err 0 value $v polls $polls elapsed_ms $el]
        }
        if {$el >= $timeout_ms} {
            return [dict create ok 0 err 0 value $v polls $polls elapsed_ms $el]
        }
        if {$interval_ms > 0} { after $interval_ms }
    }
}

# ---------------------------------------------------------------- other hardware commands
# desc: text for the log ; cmd: a list evaluated at global level ; tolerate: error substring accepted
proc ::pssafe::hw {desc cmd {tolerate ""}} {
    variable DRY
    variable HWLOG
    ::pssafe::check_abort
    lappend HWLOG [list [::psc::iso] $desc]
    ::pssafe::trace "HW $desc"
    ::pssafe::flush_trace
    if {$DRY} { return [::pssafe::sim_hw $cmd] }
    if {[catch {uplevel #0 $cmd} result]} {
        if {$tolerate ne "" && [string first $tolerate $result] >= 0} {
            ::psc::log "hardware command '$desc' reported (accepted): $result"
            return $result
        }
        ::pssafe::fail "hardware command failed: $desc: $result"
    }
    return $result
}

proc ::pssafe::write_hwlog {path} {
    variable HWLOG
    set out {}
    foreach e $HWLOG { lappend out "[lindex $e 0] [lindex $e 1]" }
    ::psc::write_text $path "[join $out \n]\n"
}

# ---------------------------------------------------------------- dry-run model (never used on hardware)
proc ::pssafe::sim_reset {} {
    variable SIM
    variable SIMBIN
    upvar #0 ::psc::C C
    set SIM [dict create]
    set SIMBIN [dict create]
    foreach {reg val} [list PS_BOOT_MODE_USER 0xE PS_REQ_PWRUP_STAT 0 PS_GPIO5_DATA 0x80000000 \
        PS_GPIO5_DIRM 0x80000000 PS_GPIO5_OEN 0x80000000 PS_AFI_FS 0x00000800 PS_AFIFM2_RDCTRL 0x3B1 \
        PS_AFIFM2_WRCTRL 0x3B1 PS_RST_FPD_TOP 0 PS_RST_LPD_TOP 0x00000A93 PS_RST_DDR_SS 0x3 \
        PS_DDRC_STAT 0x1 PS_DDRPHY_PGSR0 0x80004CFF PS_MIO14 0x40 PS_MIO15 0x40 PS_I2C0_REF 0x01010F00 \
        PS_PWR_STATE 0x00800000 PS_AIB_REQ 0 PS_AIB_ACK 0 PS_RST_LPD_IOU2 0 PS_REQ_ISO_STAT 0 \
        PS_ATB_ERR_ISR 0 PS_ATB_CMD_STORE 7 PS_ATB_RESP_EN 0 PS_ATB_RESP_TYPE 7 PS_ATB_PRESCALE 0x0000FFFF] {
        dict set SIM [expr {$C($reg)}] [expr {$val}]
    }
    ::pssafe::sim_pl_reset
}

# state of the PL registers right after programming and the PL reset pulse
proc ::pssafe::sim_pl_reset {} {
    variable SIM
    upvar #0 ::psc::C C
    dict set SIM [expr {$C(BR_BASE) + $C(BR_ID)}] [expr {$C(BR_ID_VALUE)}]
    dict set SIM [expr {$C(BR_BASE) + $C(BR_STATUS)}] 0x180
    dict set SIM [expr {$C(BR_BASE) + $C(BR_DIV)}] 5
    dict set SIM [expr {$C(RX_BASE) + $C(RX_REV)}] 0xCAFE0001
    dict set SIM [expr {$C(DMA_BASE) + $C(MM2S_DMASR)}] 1
    dict set SIM [expr {$C(DMA_BASE) + $C(S2MM_DMASR)}] 1
}

proc ::pssafe::sim_peek {addr} {
    variable SIM
    variable SIMBIN
    dict for {base data} $SIMBIN {
        set len [string length $data]
        if {$addr >= $base && $addr + 4 <= $base + $len} {
            binary scan [string range $data [expr {$addr - $base}] [expr {$addr - $base + 3}]] iu v
            return $v
        }
    }
    if {[dict exists $SIM $addr]} { return [dict get $SIM $addr] }
    return 0
}

proc ::pssafe::sim_read {addr n} {
    set out {}
    for {set i 0} {$i < $n} {incr i} {
        set a [expr {$addr + 4 * $i}]
        if {$a == $::psc::C(PWR_LOG_BASE) + 8} {
            # the logger sample count rises while the logger runs
            set c [::pssafe::sim_peek $a]
            ::pssafe::sim_write $a [list [expr {$c + 12}]]
        }
        lappend out [::pssafe::sim_peek $a]
    }
    return $out
}

proc ::pssafe::sim_write {addr values} {
    variable SIM
    variable SIMBIN
    variable SIMBATCH
    upvar #0 ::psc::C C
    set br $C(BR_BASE)
    set dm $C(DMA_BASE)
    set a $addr
    foreach v $values {
        # drop a stale binary window that covers this word
        dict for {base data} $SIMBIN {
            if {$a >= $base && $a < $base + [string length $data]} { dict unset SIMBIN $base }
        }
        if {$a == $dm + $C(MM2S_DMASR) || $a == $dm + $C(S2MM_DMASR)} {
            # interrupt bits are write-1-to-clear
            dict set SIM $a [expr {[::pssafe::sim_peek $a] & ~($v & $C(DMASR_IRQ_W1C))}]
            incr a 4
            continue
        }
        if {$a == $C(PS_ATB_ERR_ISR)} {
            dict set SIM $a [expr {[::pssafe::sim_peek $a] & ~$v}]
            incr a 4
            continue
        }
        dict set SIM $a $v
        if {($a == $dm + $C(MM2S_DMACR) || $a == $dm + $C(S2MM_DMACR))} {
            if {$v & $C(DMACR_RESET)} {
                dict set SIM [expr {$dm + $C(MM2S_DMACR)}] 0
                dict set SIM [expr {$dm + $C(S2MM_DMACR)}] 0
                dict set SIM [expr {$dm + $C(MM2S_DMASR)}] 1
                dict set SIM [expr {$dm + $C(S2MM_DMASR)}] 1
            } else {
                dict set SIM [expr {$a + 4}] 0
            }
        }
        if {$a == $br + $C(BR_CTRL)} {
            if {$v & $C(CTRL_SOFTRST)} {
                dict set SIM [expr {$br + $C(BR_STATUS)}] 0x180
                foreach r {BR_SAMPLES BR_UNDERFLOW BR_RECORDS BR_DROPS BR_PKTS BR_FCS_OK} {
                    dict set SIM [expr {$br + $C($r)}] 0
                }
            } elseif {$v & $C(CTRL_RUN)} {
                ::pssafe::sim_finish_run
            }
        }
        incr a 4
    }
}

proc ::pssafe::sim_finish_run {} {
    variable SIM
    variable SIMBATCH
    upvar #0 ::psc::C C
    set br $C(BR_BASE)
    set dm $C(DMA_BASE)
    dict set SIM [expr {$br + $C(BR_STATUS)}] 0x39D
    set samples [::pssafe::sim_peek [expr {$dm + $C(MM2S_LENGTH)}]]
    set samples [expr {$samples / 4}]
    set mask [::pssafe::sim_peek [expr {$br + $C(BR_REC_MASK)}]]
    set pkts 10
    set ok 10
    if {[dict exists $SIMBATCH pkts]} { set pkts [dict get $SIMBATCH pkts] }
    if {[dict exists $SIMBATCH fcs_ok]} { set ok [dict get $SIMBATCH fcs_ok] }
    set nfcs [expr {($mask & 0x4) ? $pkts : 0}]
    set data ""
    for {set k 0} {$k < $nfcs} {incr k} {
        set lo [expr {($k < $ok) ? 1 : 0}]
        set hi [expr {(2 << 28) | (($k * 100 + 100) & 0xFFFFFF)}]
        append data [binary format ii $lo $hi]
    }
    set hi [expr {(15 << 28) | ($samples & 0xFFFFFF)}]
    append data [binary format ii $samples $hi]
    set nrec [expr {$nfcs + 1}]
    dict set SIM [expr {$br + $C(BR_SAMPLES)}] $samples
    dict set SIM [expr {$br + $C(BR_UNDERFLOW)}] 0
    dict set SIM [expr {$br + $C(BR_RECORDS)}] $nrec
    dict set SIM [expr {$br + $C(BR_DROPS)}] 0
    dict set SIM [expr {$br + $C(BR_PKTS)}] $pkts
    dict set SIM [expr {$br + $C(BR_FCS_OK)}] $ok
    dict set SIM [expr {$dm + $C(S2MM_LENGTH)}] [expr {8 * $nrec}]
    dict set SIM [expr {$dm + $C(MM2S_DMASR)}] $C(DMASR_DONE)
    dict set SIM [expr {$dm + $C(S2MM_DMASR)}] $C(DMASR_DONE)
    ::pssafe::sim_write_bin [expr {$C(REC_BASE)}] $data
}

proc ::pssafe::sim_write_bin {addr data} {
    variable SIMBIN
    dict for {base d} $SIMBIN {
        if {$base < $addr + [string length $data] && $addr < $base + [string length $d]} { dict unset SIMBIN $base }
    }
    dict set SIMBIN $addr $data
}

proc ::pssafe::sim_read_bin {addr nwords} {
    variable SIMBIN
    set want [expr {4 * $nwords}]
    if {[dict exists $SIMBIN $addr] && [string length [dict get $SIMBIN $addr]] >= $want} {
        return [string range [dict get $SIMBIN $addr] 0 [expr {$want - 1}]]
    }
    set out ""
    foreach v [::pssafe::sim_read $addr $nwords] { append out [binary format i $v] }
    return $out
}

proc ::pssafe::sim_hw {cmd} {
    set head [lindex $cmd 0]
    if {$head eq "targets" && [lsearch -exact $cmd -target-properties] >= 0} {
        set ser $::psc::C(CABLE_SERIAL)
        set out {}
        set id 0
        foreach {name state} {"PS TAP" "" PMU "" PL "" PSU "" APU ""
            "Cortex-A53 #0" "External Debug Request, EL3(S)/A64"
            "Cortex-A53 #1" "External Debug Request, EL1(NS)/A64"
            "Cortex-A53 #2" "External Debug Request, EL1(NS)/A64"
            "Cortex-A53 #3" "External Debug Request, EL1(NS)/A64"} {
            incr id
            if {$name eq "Cortex-A53 #0" && [info exists ::pspow::ACTIVE] && $::pspow::ACTIVE} { set state "Running" }
            set p [dict create target_id $id name $name state_reason $state jtag_cable_serial $ser]
            if {[string match "Cortex-A53*" $name]} { dict set p suspended [expr {$state ne "Running"}] }
            lappend out $p
        }
        return $out
    }
    if {$head eq "fpga"} {
        if {[lsearch -exact $cmd -state] >= 0} { return "FPGA is configured" }
        if {[lsearch -exact $cmd -config-status] >= 0} {
            return "END OF STARTUP (EOS) STATUS (Bits \[4\]): 1\nDONE PIN (Bits \[14\]): 1\nCRC ERROR (Bits \[0\]): 0"
        }
        if {[lsearch -exact $cmd -file] >= 0} { ::pssafe::sim_pl_reset }
        return ""
    }
    if {$head eq "rrd"} { return "pc: 00000000fffc0000" }
    return ""
}

::pssafe::install_rules
::pssafe::sim_reset
