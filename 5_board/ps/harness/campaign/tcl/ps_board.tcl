# ps_board.tcl -- g3 board primitives on one persistent xsdb session.
# Requires ps_common.tcl and ps_safety.tcl.  All hardware access goes through ::pssafe
# (led_bscan runs the bring-up scripts' own boundary-scan code, which uses only the PL TAP).
#
# Order enforced before any receiver register is touched (PS_TEST_PLAN phase 5, bring-up s3):
#   program (5.1 previous design check, PS-PL isolation restore, 5.2 hash + fpga -file + config
#   status, 5.3 psu_init isolation removal + PL reset, 5.4 PS read-back)
#   -> LED gate 5.5: led_confirm (operator/camera) or led_bscan (PL-TAP heartbeat)
#   -> release_check (PS preconditions, AXI timeout block, 5.6 single ID read opens the PL gate,
#      5.7) -> campaigns.
# Alternative after the bring-up stage s3 (same power-up, no later programming): adopt_bringup
# -> release_check.

namespace eval ::psboard {
    variable CABLE $::psc::C(CABLE_SERIAL)
    variable PROG [dict create]
    variable LED [dict create]
    variable ID_OK 0
    variable EPOCH 0
    variable PSU_INIT ""
    variable RELEASE [dict create]
    variable APPROVED [dict create $::psc::C(G3_BIT_SHA) "g3 (PS-containing V3, TGn-B weights)"]
    variable PSU_ACCESSES {}
    variable ISO_RESTORE 1       ;# PS-PL isolation restore before programming (bring-up default)
    variable ATB 1               ;# arm and check the AXI timeout block (bring-up default)
    variable ATB_PRESCALE keep   ;# keep the prescaler value (reset 0xFFFF, longest) or 0..0xFFFF
    variable BRINGUP_DIR [file normalize [file join $::psc::CAMPAIGN .. bringup]]
}

proc ::psboard::sleep {ms} {
    if {!$::pssafe::DRY && $ms > 0} { after $ms }
}

# ---------------------------------------------------------------- targets
proc ::psboard::connect {url} {
    ::pssafe::hw "connect -url $url" [list connect -url $url]
    ::psc::log "connected: $url"
}

proc ::psboard::target_props {} {
    variable CABLE
    set all [::pssafe::hw "targets -target-properties" {targets -target-properties}]
    set mine {}
    set seen {}
    foreach p $all {
        set ser ""
        set cname ""
        if {[dict exists $p jtag_cable_serial]} { set ser [dict get $p jtag_cable_serial] }
        if {[dict exists $p jtag_cable_name]} { set cname [dict get $p jtag_cable_name] }
        lappend seen "[dict get $p name]/$ser"
        if {$CABLE eq "" || [string match -nocase "${CABLE}*" $ser] || [string first $CABLE $cname] >= 0} {
            lappend mine $p
        }
    }
    if {![llength $mine]} { ::pssafe::fail "no debug target on cable $CABLE (seen: [join $seen {; }])" }
    return $mine
}

proc ::psboard::find_target {pattern} {
    set hits {}
    foreach p [::psboard::target_props] {
        if {[string match $pattern [dict get $p name]]} { lappend hits [dict get $p target_id] }
    }
    if {[llength $hits] != 1} { ::pssafe::fail "expected exactly one target '$pattern' on the cable, found [llength $hits]" }
    return [lindex $hits 0]
}

proc ::psboard::select {pattern} {
    set id [::psboard::find_target $pattern]
    ::pssafe::hw "targets $id ($pattern)" [list targets $id]
    return $id
}

proc ::psboard::select_psu {} { return [::psboard::select PSU] }

# per core {suspended state_reason}; "suspended" is the xsdb target property (xsdb.tcl lines 2413-2438)
proc ::psboard::a53_states {props} {
    set d [dict create]
    foreach p $props {
        if {[regexp {Cortex-A53 #([0-3])} [dict get $p name] -> n]} {
            set sus [expr {[dict exists $p suspended] ? [dict get $p suspended] : "?"}]
            set why [expr {[dict exists $p state_reason] ? [dict get $p state_reason] : ""}]
            dict set d $n [list $sus $why]
        }
    }
    return $d
}
proc ::psboard::core_state {st n} {
    if {![dict exists $st $n]} { return {absent {}} }
    return [dict get $st $n]
}
# halted / running only on an explicit suspended flag (an unknown state is neither)
proc ::psboard::core_halted {st n} {
    return [string is true -strict [lindex [::psboard::core_state $st $n] 0]]
}
proc ::psboard::core_running {st n} {
    return [string is false -strict [lindex [::psboard::core_state $st $n] 0]]
}

proc ::psboard::has_jtag2axi {props} {
    foreach p $props { if {[string match -nocase "*JTAG2AXI*" [dict get $p name]]} { return 1 } }
    return 0
}

proc ::psboard::fpga_state {} {
    ::psboard::select PL
    set s [::pssafe::hw "fpga -state" {fpga -state}]
    ::psboard::select_psu
    return [string trim $s]
}

proc ::psboard::config_status_ok {text} {
    set eos [regexp {END OF STARTUP \(EOS\) STATUS \(Bits \[4\]\):\s*1} $text]
    set done [regexp {DONE PIN \(Bits \[14\]\):\s*1} $text]
    set crcbad [regexp {CRC ERROR \(Bits \[0\]\):\s*1} $text]
    return [expr {$eos && $done && !$crcbad}]
}

# ---------------------------------------------------------------- g3 psu_init procs (5.3)
proc ::psboard::load_psu_init {path} {
    variable PSU_INIT
    set sha [::psc::sha256 $path]
    if {$sha ne $::psc::C(G3_PSU_SHA)} { error "psu_init.tcl SHA-256 $sha is not the g3 file" }
    uplevel #0 [list source $path]
    foreach p {psu_ps_pl_isolation_removal psu_ps_pl_reset_config} {
        if {![llength [info commands ::$p]]} { error "psu_init.tcl lacks proc $p" }
    }
    set PSU_INIT [file normalize $path]
    ::psc::log "loaded g3 psu_init.tcl $path (sha256 verified); psu_init itself is never called (route B)"
}

# parse the mask_write / mask_poll lines of a psu_init data block (for review and the dry-run listing)
proc ::psboard::psu_block_accesses {datavar} {
    upvar #0 $datavar data
    if {![info exists data]} { error "psu_init data block $datavar not found (load_psu_init first)" }
    set out {}
    foreach line [split $data \n] {
        if {[regexp {^\s*(mask_write|mask_poll)\s+(0[xX][0-9A-Fa-f]+)\s+(\S+)(?:\s+(\S+))?} $line -> op addr mask val]} {
            lappend out [list $op [expr {$addr}] [string trim $mask U] [string trim $val U]]
        }
    }
    return $out
}

proc ::psboard::run_psu_proc {proc datavar allowed} {
    variable PSU_ACCESSES
    set acc [::psboard::psu_block_accesses $datavar]
    if {![llength $acc]} { ::pssafe::fail "empty psu_init block $datavar" }
    foreach a $acc {
        lassign $a op addr mask val
        set listed 0
        foreach x $allowed { if {$x == $addr} { set listed 1 } }
        if {!$listed} {
            ::pssafe::fail "psu_init block $datavar touches [::psc::xaddr $addr], not in the expected set"
        }
        set line "psu_init $proc: $op [::psc::xaddr $addr] $mask $val"
        lappend PSU_ACCESSES $line
        ::pssafe::trace $line
    }
    ::pssafe::hw "$proc (g3 psu_init.tcl)" [list $proc]
}

proc ::psboard::psu_isolation_and_reset {} {
    ::psboard::run_psu_proc psu_ps_pl_isolation_removal psu_ps_pl_isolation_removal_data \
        [list 0xFFD80118 0xFFD80120 0xFFD80110]
    ::psboard::run_psu_proc psu_ps_pl_reset_config psu_ps_pl_reset_config_data \
        [list 0xFF0A002C 0xFF0A0344 0xFF0A0348 0xFF0A0054]
}

# ---------------------------------------------------------------- PS-only preconditions (no PL access)
proc ::psboard::check_ps {} {
    upvar #0 ::psc::C C
    set checks {}
    set ok 1
    set props [::psboard::target_props]
    set add {{name pass detail} {
        upvar 1 checks checks ok ok
        lappend checks [dict create name $name ok $pass detail $detail]
        if {!$pass} { set ok 0 }
    }}
    apply $add "no JTAG2AXI core (g3 has no debug core)" [expr {![::psboard::has_jtag2axi $props]}] ""
    set st [::psboard::a53_states $props]
    foreach n {0 1 2 3} {
        set s [join [::psboard::core_state $st $n] " "]
        if {$n == 0 && [info exists ::pspow::ACTIVE] && $::pspow::ACTIVE} {
            apply $add "A53 #0 runs the power logger" [::psboard::core_running $st $n] $s
        } else {
            apply $add "A53 #$n halted (route B: never resume Linux)" [::psboard::core_halted $st $n] $s
        }
    }
    set fs [::psboard::fpga_state]
    apply $add "PL configured" [expr {$fs eq "FPGA is configured"}] $fs
    ::psboard::select_psu
    set v [::pssafe::rd1 $C(PS_REQ_PWRUP_STAT) pre_pwrup]
    apply $add "PS-PL isolation removed (REQ_PWRUP_STATUS bit 23 clear)" [expr {($v & $C(PS_PWRUP_PL_BIT)) == 0}] [::psc::xaddr $v]
    set v [::pssafe::rd1 $C(PS_PWR_STATE) pre_pwr_state]
    apply $add "PL power island on (PWR_STATE bit 23)" [expr {($v & $C(PS_PWRUP_PL_BIT)) != 0}] [::psc::xaddr $v]
    set q [::pssafe::rd1 $C(PS_AIB_REQ) pre_aib_req]
    set a [::pssafe::rd1 $C(PS_AIB_ACK) pre_aib_ack]
    apply $add "AXI isolation block of the HPM0 path inactive (request and acknowledge bit 0)" \
        [expr {($q & $C(PS_AIB_AFIFS0)) == 0 && ($a & $C(PS_AIB_AFIFS0)) == 0}] "[::psc::xaddr $q] [::psc::xaddr $a]"
    # registers of a block held in reset are not read (an access may not answer; bring-up block_in_reset)
    set v [::pssafe::rd1 $C(PS_RST_LPD_IOU2) pre_rst_iou2]
    set gpio_on [expr {($v & $C(PS_GPIO_RESET_BIT)) == 0}]
    apply $add "GPIO block out of reset" $gpio_on [::psc::xaddr $v]
    if {$gpio_on} {
        foreach {reg tag} {PS_GPIO5_DATA data PS_GPIO5_DIRM dirm PS_GPIO5_OEN oen} {
            set v [::pssafe::rd1 $C($reg) pre_gpio_$tag]
            apply $add "pl_resetn0 released: GPIO bank 5 $tag bit 31" [expr {($v & $C(PS_GPIO5_BIT)) != 0}] [::psc::xaddr $v]
        }
    }
    set v [::pssafe::rd1 $C(PS_AFI_FS) pre_afi_fs]
    apply $add "HPM0 FPD width 32 bit (afi_fs \[9:8\] = 0)" [expr {($v & $C(PS_AFI_FS_MASK)) == 0}] [::psc::xaddr $v]
    set v [::pssafe::rd1 $C(PS_RST_FPD_TOP) pre_rst_fpd]
    set fm2_on [expr {($v & $C(PS_AFI_FM2_RST)) == 0}]
    apply $add "AFI FM2 (HP0) out of reset" $fm2_on [::psc::xaddr $v]
    if {$fm2_on} {
        set v [::pssafe::rd1 $C(PS_AFIFM2_RDCTRL) pre_hp0rd]
        apply $add "HP0 read width 64 bit (AFIFM2 RDCTRL \[1:0\] = 1)" [expr {($v & 3) == 1}] [::psc::xaddr $v]
        set v [::pssafe::rd1 $C(PS_AFIFM2_WRCTRL) pre_hp0wr]
        apply $add "HP0 write width 64 bit (AFIFM2 WRCTRL \[1:0\] = 1)" [expr {($v & 3) == 1}] [::psc::xaddr $v]
    }
    set v [::pssafe::rd1 $C(PS_RST_DDR_SS) pre_rst_ddr]
    set ddr_on [expr {($v & $C(PS_RST_DDR_BIT)) == 0}]
    apply $add "DDR block out of reset" $ddr_on [::psc::xaddr $v]
    if {$ddr_on} {
        set v [::pssafe::rd1 $C(PS_DDRC_STAT) pre_ddrc]
        apply $add "DDR controller in normal mode (DDRC_STAT \[3:0\] = 1)" [expr {($v & 0xF) == 1}] [::psc::xaddr $v]
        set v [::pssafe::rd1 $C(PS_DDRPHY_PGSR0) pre_pgsr0]
        apply $add "DDR PHY locked and trained without error bits (PGSR0)" \
            [expr {($v & $C(PGSR0_OK_MASK)) == $C(PGSR0_OK_MASK) && ($v & $C(PGSR0_ERR_MASK)) == 0}] [::psc::xaddr $v]
    }
    foreach c $checks {
        ::psc::log [format "  precondition %-4s %s %s" [expr {[dict get $c ok] ? "ok" : "FAIL"}] [dict get $c name] [dict get $c detail]]
    }
    return [dict create ok $ok checks $checks]
}

proc ::psboard::require_ps {why} {
    set r [::psboard::check_ps]
    if {![dict get $r ok]} {
        set bad {}
        foreach c [dict get $r checks] { if {![dict get $c ok]} { lappend bad [dict get $c name] } }
        ::pssafe::fail "PS preconditions failed ($why): [join $bad {; }]"
    }
    return $r
}

# ---------------------------------------------------------------- programming (5.1-5.4)
proc ::psboard::approved_name {sha} {
    variable APPROVED
    if {[dict exists $APPROVED $sha]} { return [dict get $APPROVED $sha] }
    return ""
}

proc ::psboard::approve_bitstream {sha reason} {
    variable APPROVED
    set sha [string tolower $sha]
    if {![regexp {^[0-9a-f]{64}$} $sha]} { error "approve_bitstream: need a full SHA-256" }
    if {[dict exists $::psc::DENY_BITS $sha]} { error "refused: [dict get $::psc::DENY_BITS $sha] (PS-free design)" }
    if {[string length [string trim $reason]] < 10} { error "approve_bitstream: give the reason (build report, timing)" }
    dict set APPROVED $sha $reason
    ::psc::log "bitstream approved by operator: $sha ($reason)"
}

proc ::psboard::check_idle_51 {} {
    upvar #0 ::psc::C C
    ::psc::log "5.1 check: bridge idle or done, DMA halted or idle"
    set st [::pssafe::rd1 [expr {$C(BR_BASE) + $C(BR_STATUS)}] p51_status]
    set state [expr {$st & $C(STAT_STATE)}]
    if {$state != $C(ST_IDLE) && $state != $C(ST_DONE)} {
        ::pssafe::fail "5.1: bridge state $state (STATUS [::psc::xaddr $st]) - do not program"
    }
    foreach r {MM2S_DMASR S2MM_DMASR} {
        set v [::pssafe::rd1 [expr {$C(DMA_BASE) + $C($r)}] p51_dma]
        if {!($v & ($C(DMASR_HALTED) | $C(DMASR_IDLE))) || ($v & $C(DMASR_ERR))} {
            ::pssafe::fail "5.1: $r [::psc::xaddr $v] must be halted or idle without DMA errors before programming"
        }
    }
    ::psboard::atb_check "pre-program idle check"
}

proc ::psboard::program {bit sha {previous_ok ""}} {
    variable PROG
    variable LED
    variable ID_OK
    variable EPOCH
    variable PSU_INIT
    ::pssafe::check_abort
    ::pssafe::require_no_blockers "programming"
    set sha [string tolower $sha]
    if {[dict exists $::psc::DENY_BITS $sha]} { error "refused: [dict get $::psc::DENY_BITS $sha]" }
    if {[::psboard::approved_name $sha] eq ""} { error "refused: bitstream $sha is not approved (approve_bitstream)" }
    if {$PSU_INIT eq ""} { error "load_psu_init first (g3 psu_init.tcl)" }
    if {![file isfile $bit]} { error "bitstream not found: $bit" }
    set got [::psc::sha256 $bit]
    if {$got ne $sha} { error "bitstream file SHA-256 $got does not match $sha" }
    # 5.1: what is loaded now?
    set fs [::psboard::fpga_state]
    set props [::psboard::target_props]
    if {$fs ne "FPGA is configured"} {
        set prev "unconfigured"
    } elseif {[::psboard::has_jtag2axi $props]} {
        set prev "JTAG-to-AXI design (no PS AXI master, nothing outstanding from the PS)"
    } elseif {[dict size $PROG] && $::pssafe::GATE eq "open"} {
        ::psboard::require_ps "5.1, before reading the loaded design"
        ::psboard::check_idle_51
        set prev "previous g3 session idle"
    } elseif {$previous_ok ne ""} {
        set prev "operator statement: $previous_ok"
    } else {
        error "5.1: the loaded design is unknown to this session. Pass a statement why nothing is outstanding (third argument)."
    }
    ::psc::log "5.1 previous design: $prev"
    ::pssafe::gate_close "programming"
    set PROG [dict create]
    set LED [dict create]
    set ID_OK 0
    set name [expr {$sha eq $::psc::C(G3_BIT_SHA) ? "g3" : "mixed"}]
    ::psboard::select_psu
    # psu_ps_pl_reset_config (after programming) writes the GPIO block: it must be out of reset
    set v [::pssafe::rd1 $::psc::C(PS_RST_LPD_IOU2) p52_rst_iou2]
    if {$v & $::psc::C(PS_GPIO_RESET_BIT)} { ::pssafe::fail "GPIO block held in reset ([::psc::xaddr $v]): PL not programmed" }
    ::psboard::iso_restore
    ::psboard::record_programming "$name-incomplete"
    ::psboard::select PL
    set t0 [clock milliseconds]
    ::pssafe::hw "fpga -file $bit" [list fpga -file $bit]
    set cs [::pssafe::hw "fpga -config-status" {fpga -config-status}]
    set pms [expr {[clock milliseconds] - $t0}]
    if {![::psboard::config_status_ok $cs]} { ::pssafe::fail "configuration status bad (EOS/DONE/CRC): $cs" }
    ::psboard::select_psu
    ::psboard::psu_isolation_and_reset
    ::psboard::sleep 100
    # 5.4 read-back
    upvar #0 ::psc::C C
    set v [::pssafe::rd1 $C(PS_REQ_PWRUP_STAT) p54_pwrup]
    if {$v & $C(PS_PWRUP_PL_BIT)} { ::pssafe::fail "5.4: PL power-up status bit 23 still set ([::psc::xaddr $v])" }
    foreach reg {PS_GPIO5_DATA PS_GPIO5_DIRM PS_GPIO5_OEN} {
        set v [::pssafe::rd1 $C($reg) p54_gpio]
        if {!($v & $C(PS_GPIO5_BIT))} { ::pssafe::fail "5.4: $reg bit 31 clear ([::psc::xaddr $v])" }
    }
    set fs [::psboard::fpga_state]
    if {$fs ne "FPGA is configured"} { ::pssafe::fail "5.4: $fs" }
    ::psboard::record_programming $name
    incr EPOCH
    set PROG [dict create sha $sha bit [file normalize $bit] time [::psc::iso] time_ms [clock milliseconds] \
        epoch $EPOCH previous $prev program_ms $pms adopted 0]
    ::psc::log "programmed $sha in $pms ms (epoch $EPOCH)"
    ::psc::log "LED GATE (5.5): ::psboard::led_bscan <dir> (PL-TAP heartbeat), or confirm led_8bits\[0\] blinks at about 0.75 Hz and ::psboard::led_confirm \"<who saw it, how>\". No PL access before that."
    return $PROG
}

# the bring-up scripts' state files (bu::program): what the PL holds; a g3_loaded record of s3 is void
# after any new programming
proc ::psboard::record_programming {what} {
    if {$::pssafe::DRY || $::pssafe::STATE_DIR eq ""} { return }
    ::pssafe::state_delete g3_loaded
    ::pssafe::state_write last_programmed $what
}

# PS-PL isolation restore through the PMU before programming, as AMD's PL loaders do (bring-up
# ::bu::iso_restore); psu_ps_pl_isolation_removal removes it again after programming
proc ::psboard::iso_restore {} {
    variable ISO_RESTORE
    upvar #0 ::psc::C C
    if {!$ISO_RESTORE} {
        ::psc::log "PS-PL isolation left unchanged before programming (::psboard::ISO_RESTORE = 0)"
        return off
    }
    ::psc::log "PS-PL isolation restore before programming (PMU request; removed again after programming)"
    ::pssafe::rd1 $C(PS_REQ_ISO_STAT) iso_status
    ::pssafe::with_scope iso {
        ::pssafe::wr $C(PS_REQ_ISO_INT_EN) $C(PS_ISO_PL_NONPCAP) iso_int_en
        ::pssafe::wr $C(PS_REQ_ISO_TRIG) $C(PS_ISO_PL_NONPCAP) iso_trig
    }
    set p [::pssafe::poll $C(PS_REQ_ISO_STAT) $C(PS_ISO_PL_NONPCAP) 0 $C(ISO_TIMEOUT_MS) 10 iso_poll]
    if {![dict get $p ok]} {
        ::pssafe::fail "the PMU did not complete the PS-PL isolation request within $C(ISO_TIMEOUT_MS) ms: PL not programmed"
    }
    return done
}

# read-modify-write with read-back (current scope must permit the write)
proc ::psboard::rmw {addr mask val tag} {
    set old [::pssafe::rd1 $addr $tag]
    set new [expr {($old & ~$mask & 0xFFFFFFFF) | ($val & $mask)}]
    ::pssafe::wr $addr $new $tag
    set back [::pssafe::rd1 $addr $tag]
    if {($back & $mask) != ($val & $mask)} {
        ::pssafe::fail "$tag: [::psc::xaddr $addr] reads [::psc::xaddr $back] after writing [::psc::xaddr $new]"
    }
    return $back
}

# AXI timeout block, FPD AFIFS0 (HPM0): best-effort backstop, same order as bring-up ::bu::atb_arm
proc ::psboard::atb_arm {} {
    variable ATB
    variable ATB_PRESCALE
    upvar #0 ::psc::C C
    if {!$ATB} { ::psc::log "AXI timeout block left unchanged (::psboard::ATB = 0)"; return off }
    set bit $C(PS_ATB_AFIFS0)
    set ren [::pssafe::rd1 $C(PS_ATB_RESP_EN) atb_read]
    ::pssafe::rd1 $C(PS_ATB_CMD_STORE) atb_read
    ::pssafe::rd1 $C(PS_ATB_RESP_TYPE) atb_read
    set pre [::pssafe::rd1 $C(PS_ATB_PRESCALE) atb_read]
    ::pssafe::rd1 $C(PS_ATB_ERR_ISR) atb_read
    set kept [expr {($ren & $bit) && ($pre & $C(PS_ATB_PRE_EN))}]
    ::pssafe::with_scope atb {
        if {$kept} {
            ::psc::log "AXI timeout block: AFIFS0 timeout response already enabled (kept as found)"
            ::pssafe::wr $C(PS_ATB_ERR_ISR) $bit atb_clear
        } else {
            ::psboard::rmw $C(PS_ATB_RESP_EN) $bit 0 atb_resp_off
            ::psboard::rmw $C(PS_ATB_RESP_TYPE) $bit $bit atb_resp_type
            ::psboard::rmw $C(PS_ATB_CMD_STORE) $bit $bit atb_cmd_store
            if {$pre & $C(PS_ATB_PRE_EN)} {
                ::psc::log "AXI timeout block: prescaler already enabled, value kept"
            } elseif {$ATB_PRESCALE eq "keep"} {
                ::psboard::rmw $C(PS_ATB_PRESCALE) $C(PS_ATB_PRE_EN) $C(PS_ATB_PRE_EN) atb_prescale
            } else {
                ::psboard::rmw $C(PS_ATB_PRESCALE) 0x0001FFFF [expr {$C(PS_ATB_PRE_EN) | $ATB_PRESCALE}] atb_prescale
            }
            ::pssafe::wr $C(PS_ATB_ERR_ISR) $bit atb_clear
            ::psboard::rmw $C(PS_ATB_RESP_EN) $bit $bit atb_resp_on
        }
    }
    set isr [::pssafe::rd1 $C(PS_ATB_ERR_ISR) atb_check]
    if {$isr & $bit} { ::pssafe::fail "AXI timeout block flag of AFIFS0 set before the PL access (ERR_ATB_ISR [::psc::xaddr $isr])" }
    return [expr {$kept ? "kept" : "armed"}]
}

# a set flag means the block terminated a PL access: same lockout as the bring-up
proc ::psboard::atb_check {tag} {
    variable ATB
    upvar #0 ::psc::C C
    if {!$ATB} { return }
    set isr [::pssafe::rd1 $C(PS_ATB_ERR_ISR) atb_check]
    if {$isr & $C(PS_ATB_AFIFS0)} {
        ::pssafe::lockout "AXI timeout block terminated a PL access ($tag), ERR_ATB_ISR [::psc::xaddr $isr]"
        ::pssafe::fail "AXI timeout block terminated a PL access ($tag)"
    }
}

# LED gate 5.5 through the PL TAP with the bring-up scripts' boundary-scan SAMPLE code (lib/bu_bscan.tcl),
# only right after this session's own programming (design fresh and idle), as in bring-up s3:
#   (a) the PS holds pl_resetn0 low: all led_8bits must read 0 for 2 s (a heartbeat that ignores the PS
#       reset line means the PS signals do not reach the PL, and the first AXI access could hang);
#   (b) after the release, LED0 heartbeat 0.671 s +- 4 % and LED1..7 zero for 6 s.
# Their library is sourced into this session; only the PL TAP and the PS GPIO data register are used.
proc ::psboard::led_bscan {outdir} {
    variable PROG
    variable RELEASE
    variable BRINGUP_DIR
    if {![dict size $PROG]} { error "led_bscan: program first" }
    if {[dict get $PROG adopted] || ([dict size $RELEASE] && [dict get $RELEASE epoch] == [dict get $PROG epoch])} {
        error "led_bscan: only right after this session's own programming, before any release (it pulses the PL reset); for an adopted design use adopt_bringup or led_confirm"
    }
    ::pssafe::check_abort
    ::pssafe::require_no_blockers "led_bscan"
    if {$::pssafe::DRY} {
        ::psboard::led_confirm "dry run: boundary-scan reset-hold and heartbeat check not run"
        return DRY
    }
    set lib [file join $BRINGUP_DIR lib]
    set shas {}
    foreach f {bu_regs bu_common bu_bscan} {
        set path [file join $lib $f.tcl]
        if {![file isfile $path]} { error "led_bscan: bring-up library $path not found" }
        lappend shas "$f.tcl [string range [::psc::sha256 $path] 0 15]"
        uplevel #0 [list source $path]
    }
    file mkdir $outdir
    set ::bu::o(live) 1
    set ::bu::o(serial) $::psc::C(CABLE_SERIAL)
    set ::bu::rundir [file normalize $outdir]
    set ::bu::logfd [open [file join $outdir bscan_log.txt] a]
    set ::bu::cmdfd [open [file join $outdir bscan_commands.txt] a]
    ::psc::log "boundary-scan LED checks with the bring-up library ([join $shas {, }])"
    set code [catch {
        set held [::psboard::reset_hold_check]
        ::bu::bscan_heartbeat 6000 {1 2 3 4 5 6 7} campaign
    } res]
    foreach v {logfd cmdfd} {
        catch {close [set ::bu::$v]}
        set ::bu::$v ""
    }
    if {$code} { error "boundary-scan LED check FAILED: $res (no PL access; log in $outdir)" }
    ::psboard::select_psu
    if {![dict get $res ok]} { error "boundary-scan heartbeat check FAILED: [dict get $res reason] (no PL access; log in $outdir)" }
    ::psboard::led_confirm [format "PL-TAP boundary scan (bu_bscan.tcl): all LEDs off in %d samples while the PS held pl_resetn0 low; then %d LED0 edges in %d samples, half period %.4f s (bridge clock %.2f MHz), LED1..7 zero; %s" \
        $held [dict get $res edges] [dict get $res samples] [dict get $res half] [dict get $res mhz] $outdir]
    return PASS
}

# bring-up ::bu::reset_hold_check through this harness's safety layer: GPIO bank 5 bit 31 low (as the
# psu_ps_pl_reset_config pulse), 2 s of boundary-scan samples with every LED off, then released again (also
# when sampling fails).  Returns the number of samples; needs the bring-up library loaded (led_bscan).
proc ::psboard::reset_hold_check {} {
    upvar #0 ::psc::C C
    ::psboard::select_psu
    ::pssafe::with_scope plreset {
        try {
            ::psboard::rmw $C(PS_GPIO5_DATA) $C(PS_GPIO5_BIT) 0 pl_reset_hold
            ::psboard::sleep 50
            set samples [::bu::bscan_sample 2000]
        } finally {
            ::psboard::select_psu
            ::psboard::rmw $C(PS_GPIO5_DATA) $C(PS_GPIO5_BIT) $C(PS_GPIO5_BIT) pl_reset_release
            ::psboard::sleep 100
        }
    }
    set lit 0
    set prev ""
    set max_gap 0
    set rows [list "t_us,led_out_0to7,led_in_0to7,led_tristate_0to7"]
    foreach s $samples {
        lassign $s t o in c
        lappend rows "$t,$o,$in,$c"
        if {$o ne "00000000" || $in ne "00000000"} { incr lit }
        if {$prev ne "" && $t - $prev > $max_gap} { set max_gap [expr {$t - $prev}] }
        set prev $t
    }
    ::psc::write_text [file join $::bu::rundir bscan_campaign_held.csv] "[join $rows \n]\n"
    set n [llength $samples]
    ::psc::log "PL reset held by the PS: $n samples, largest gap [expr {$max_gap / 1000}] ms, $lit with an LED on"
    if {$n < 50 || $max_gap > 200000} { error "reset-hold check: only $n samples or gap [expr {$max_gap / 1000}] ms" }
    if {$lit} { error "reset-hold check: an LED on in $lit of $n samples while pl_resetn0 is held low (PS reset does not reach the PL)" }
    return $n
}

proc ::psboard::led_confirm {text} {
    variable PROG
    variable LED
    if {![dict size $PROG]} { error "nothing programmed in this session" }
    if {[string length [string trim $text]] < 10} { error "led_confirm: say who observed led_8bits\[0\] blinking and how" }
    set LED [dict create text $text time [::psc::iso] epoch [dict get $PROG epoch]]
    ::psc::log "LED gate confirmed (epoch [dict get $PROG epoch]): $text"
}

# For programming done by another tool in the same session (e.g. the bring-up scripts): records the facts,
# still requires the LED gate and release_check afterwards.
proc ::psboard::adopt_programmed {sha statement} {
    variable PROG
    variable LED
    variable ID_OK
    variable EPOCH
    set sha [string tolower $sha]
    if {[::psboard::approved_name $sha] eq ""} { error "adopt: bitstream $sha not approved" }
    if {[string length [string trim $statement]] < 20} { error "adopt: describe who programmed it, when, with which hash check" }
    set props [::psboard::target_props]
    if {[::psboard::has_jtag2axi $props]} { error "adopt refused: a JTAG2AXI core is visible, that is not g3" }
    ::pssafe::gate_close "adopt"
    incr EPOCH
    set PROG [dict create sha $sha bit "(adopted)" time [::psc::iso] time_ms [clock milliseconds] epoch $EPOCH previous "adopted: $statement" program_ms -1 adopted 1]
    set LED [dict create]
    set ID_OK 0
    ::psc::log "adopted programming (epoch $EPOCH): $statement"
    return $PROG
}

# g3 programmed and checked by the bring-up stage s3 (its state files in the shared folder): requires
# last_programmed = g3, a g3_loaded record of the pinned bitstream not older than the last programming,
# no lockout, the PS preconditions and a good configuration status.  The s3 boundary-scan heartbeat
# stands for the LED gate.  Then run release_check.
proc ::psboard::adopt_bringup {} {
    upvar #0 ::psc::C C
    ::pssafe::check_abort
    if {$::pssafe::DRY} { error "adopt_bringup is for a live board only" }
    if {$::pssafe::STATE_DIR eq ""} { error "adopt refused: no state folder configured" }
    ::pssafe::require_no_blockers "adopt of the bring-up g3"
    set lp [::pssafe::state_read last_programmed]
    if {$lp ne "g3"} { error "adopt refused: state last_programmed is '$lp' (want g3)" }
    set gl [::pssafe::state_read g3_loaded]
    set short [string toupper [string range $C(G3_BIT_SHA) 0 15]]
    if {[string first " g3 $short programmed and checked" $gl] < 0} {
        error "adopt refused: no s3 record of g3 ($short) in state g3_loaded: '$gl'"
    }
    set tg [file mtime [::pssafe::state_path g3_loaded]]
    if {$tg < [file mtime [::pssafe::state_path last_programmed]]} {
        error "adopt refused: g3_loaded is older than the last programming (s3 did not pass for the loaded design)"
    }
    set age [expr {[clock seconds] - $tg}]
    ::psboard::require_ps "adopt"
    ::psboard::select PL
    set cs [::pssafe::hw "fpga -config-status" {fpga -config-status}]
    ::psboard::select_psu
    if {![::psboard::config_status_ok $cs]} { ::pssafe::fail "adopt: configuration status bad (EOS/DONE/CRC): $cs" }
    ::psboard::adopt_programmed $C(G3_BIT_SHA) "bring-up s3 record, written $age s ago: $gl"
    ::psboard::led_confirm "bring-up s3 PL-TAP boundary-scan heartbeat check (state g3_loaded): $gl"
    ::psc::log "adopted the bring-up g3; the Viterbi evaluation window started at the s3 programming, at least $age s ago"
    return [dict create age_s $age record $gl]
}

# ---------------------------------------------------------------- release (5.6, 5.7)
proc ::psboard::release_check {} {
    variable PROG
    variable LED
    variable ID_OK
    variable RELEASE
    upvar #0 ::psc::C C
    ::pssafe::check_abort
    if {![dict size $PROG]} { error "release_check: program (or adopt) first" }
    if {![dict size $LED] || [dict get $LED epoch] != [dict get $PROG epoch]} {
        error "release_check: LED gate not confirmed for this programming (5.5)"
    }
    ::pssafe::require_no_blockers "release"
    # first release after this session's programming: reset state (5.7); a design that has already run
    # (adopted, or released before in this epoch) must be idle or done with the DMA halted or idle
    set fresh [expr {![dict get $PROG adopted] && (![dict size $RELEASE] || [dict get $RELEASE epoch] != [dict get $PROG epoch])}]
    ::psboard::require_ps "release"
    ::psboard::select PL
    set cs [::pssafe::hw "fpga -config-status" {fpga -config-status}]
    ::psboard::select_psu
    if {![::psboard::config_status_ok $cs]} { ::pssafe::fail "release: configuration status bad (EOS/DONE/CRC): $cs" }
    ::psboard::atb_arm
    ::pssafe::pl_txn {
        ::pssafe::gate_probe
        set id [::pssafe::rd1 [expr {$C(BR_BASE) + $C(BR_ID)}] p56_id]
        ::psboard::atb_check "bridge ID read"
        if {$id != $C(BR_ID_VALUE)} { ::pssafe::fail "5.6: bridge ID [::psc::xaddr $id] != [::psc::xaddr $C(BR_ID_VALUE)]" }
        ::pssafe::gate_open "bridge ID [::psc::xaddr $id]"
        set st [::pssafe::rd1 [expr {$C(BR_BASE) + $C(BR_STATUS)}] p57_status]
        set state [expr {$st & $C(STAT_STATE)}]
        if {$state != $C(ST_IDLE) && ($fresh || $state != $C(ST_DONE))} {
            ::pssafe::fail "5.7: bridge not idle after release (STATUS [::psc::xaddr $st])"
        }
        set sr {}
        set ok_bits [expr {$fresh ? $C(DMASR_HALTED) : ($C(DMASR_HALTED) | $C(DMASR_IDLE))}]
        foreach r {MM2S_DMASR S2MM_DMASR} {
            set v [::pssafe::rd1 [expr {$C(DMA_BASE) + $C($r)}] p57_dma]
            if {($v & $C(DMASR_ERR)) || !($v & $ok_bits)} {
                ::pssafe::fail "5.7: $r [::psc::xaddr $v] (expected [expr {$fresh ? "halted" : "halted or idle"}], no errors)"
            }
            lappend sr $v
        }
        set rev [::pssafe::rd1 [expr {$C(RX_BASE) + $C(RX_REV)}] p57_rxrev]
        if {$rev != 0xCAFE0001} { ::pssafe::fail "5.7: receiver revision [::psc::xaddr $rev] != 0xCAFE0001" }
        ::psboard::atb_check "release reads"
    }
    set ID_OK 1
    set RELEASE [dict create time [::psc::iso] id [::psc::hex32 $id] bridge_status [::psc::hex32 $st] \
        mm2s_sr [::psc::hex32 [lindex $sr 0]] s2mm_sr [::psc::hex32 [lindex $sr 1]] rx_rev [::psc::hex32 $rev] \
        epoch [dict get $PROG epoch] check [expr {$fresh ? "after_reset" : "ready"}]]
    ::psc::log "release check passed: $RELEASE"
    return $RELEASE
}

# state required before each campaign job
proc ::psboard::ensure_ready {sha} {
    variable PROG
    variable LED
    variable ID_OK
    ::pssafe::check_abort
    ::pssafe::require_no_blockers "job start"
    set sha [string tolower $sha]
    if {![dict size $PROG]} { error "board not ready: nothing programmed in this session" }
    if {[dict get $PROG sha] ne $sha} { error "board not ready: loaded [dict get $PROG sha], job needs $sha" }
    if {![dict size $LED] || [dict get $LED epoch] != [dict get $PROG epoch]} { error "board not ready: LED gate not confirmed" }
    if {!$ID_OK || $::pssafe::GATE ne "open"} { error "board not ready: run release_check (gate $::pssafe::GATE)" }
    ::psboard::require_ps "job start"
}

# ---------------------------------------------------------------- one replay run
proc ::psboard::words_of {data} {
    binary scan $data iu* w
    return $w
}

proc ::psboard::verify_iq_full {binfile n tmpdir} {
    set tmp [file join $tmpdir iq_readback.bin]
    ::pssafe::rd_bin $::psc::C(IQ_BASE) $n $tmp iq_verify_full
    set a [::psc::read_bin $binfile]
    set b [::psc::read_bin $tmp]
    if {$a eq $b} { file delete -force $tmp; return 0 }
    set wa [::psboard::words_of $a]
    set wb [::psboard::words_of $b]
    set bad 0
    foreach x $wa y $wb { if {$x ne $y} { incr bad } }
    if {$bad == 0} { set bad 1 }
    ::pssafe::fail "IQ read-back mismatch: $bad of $n words differ (copy kept at $tmp)"
}

# write one IQ buffer and verify it: first and last 8 words always, all words if full
proc ::psboard::load_iq {binfile n full tmpdir} {
    set base [expr {$::psc::C(IQ_BASE)}]
    ::pssafe::wr_bin $base $binfile $n iq_write
    set words [::psboard::words_of [::psc::read_bin $binfile]]
    set nh [expr {$n < 8 ? $n : 8}]
    set head [::pssafe::rd $base $nh iq_head]
    set tail [::pssafe::rd [expr {$base + 4 * ($n - $nh)}] $nh iq_tail]
    set bad 0
    for {set i 0} {$i < $nh} {incr i} {
        if {[lindex $head $i] != [lindex $words $i]} { incr bad }
        if {[lindex $tail $i] != [lindex $words [expr {$n - $nh + $i}]]} { incr bad }
    }
    if {$bad} { ::pssafe::fail "IQ head/tail read-back mismatch ($bad words)" }
    if {$full} {
        ::psboard::verify_iq_full $binfile $n $tmpdir
        return [dict create mode full words $n mismatches 0]
    }
    return [dict create mode head_tail words [expr {2 * $nh}] mismatches 0]
}

proc ::psboard::prefill_rec {bytes tmpdir} {
    set z [file join $tmpdir [format zero_%d.bin $bytes]]
    if {![file isfile $z] || [file size $z] != $bytes} { ::psc::write_bin $z [string repeat \x00 $bytes] }
    ::pssafe::wr_bin $::psc::C(REC_BASE) $z [expr {$bytes / 4}] rec_prefill
}

proc ::psboard::dma_reset {} {
    upvar #0 ::psc::C C
    set d $C(DMA_BASE)
    ::pssafe::wr [expr {$d + $C(MM2S_DMACR)}] $C(DMACR_RESET) dma_reset_mm2s
    ::pssafe::wr [expr {$d + $C(S2MM_DMACR)}] $C(DMACR_RESET) dma_reset_s2mm
    foreach r {MM2S_DMACR S2MM_DMACR} {
        set p [::pssafe::poll [expr {$d + $C($r)}] $C(DMACR_RESET) 0 1000 1 dma_reset_poll]
        if {![dict get $p ok]} { ::pssafe::fail "DMA reset bit stuck ($r [::psc::xaddr [dict get $p value]])" }
    }
    ::pssafe::wr [expr {$d + $C(MM2S_DMASR)}] $C(DMASR_IRQ_W1C) dma_status_clear
    ::pssafe::wr [expr {$d + $C(S2MM_DMASR)}] $C(DMASR_IRQ_W1C) dma_status_clear
    foreach r {MM2S_DMASR S2MM_DMASR} {
        set v [::pssafe::rd1 [expr {$d + $C($r)}] dma_status_after_reset]
        if {($v & $C(DMASR_ERR)) || !($v & $C(DMASR_HALTED))} { ::pssafe::fail "after reset $r = [::psc::xaddr $v]" }
    }
}

# the section-1 / tb_system register sequence: list of {name addr value}
proc ::psboard::sequence {rec_mask drain rec_bytes nbytes} {
    upvar #0 ::psc::C C
    set rx $C(RX_BASE)
    set br $C(BR_BASE)
    set d $C(DMA_BASE)
    set s {}
    foreach {name addr val} [list \
        rx_slv_reg1_smoothing [expr {$rx + $C(RX_REG1)}] $C(RXV_REG1) \
        rx_slv_reg2           [expr {$rx + $C(RX_REG2)}] $C(RXV_REG2) \
        rx_sensitivity        [expr {$rx + $C(RX_SENS)}] $C(RXV_SENS) \
        rx_fc                 [expr {$rx + $C(RX_FC)}]   $C(RXV_FC) \
        rx_trigger            [expr {$rx + $C(RX_TRIG)}] $C(RXV_TRIG) \
        rx_sym                [expr {$rx + $C(RX_SYM)}]  $C(RXV_SYM) \
        rx_start_1            [expr {$rx + $C(RX_CTRL)}] 1 \
        rx_start_0            [expr {$rx + $C(RX_CTRL)}] 0 \
        bridge_ctrl_reset     [expr {$br + $C(BR_CTRL)}] $C(CTRL_SOFTRST) \
        bridge_rec_mask       [expr {$br + $C(BR_REC_MASK)}] $rec_mask \
        bridge_drain          [expr {$br + $C(BR_DRAIN)}] $drain \
        dma_s2mm_dmacr        [expr {$d + $C(S2MM_DMACR)}] $C(DMACR_RUN_IOC) \
        dma_s2mm_da           [expr {$d + $C(S2MM_DA)}] $C(REC_BASE) \
        dma_s2mm_da_msb       [expr {$d + $C(S2MM_DA_MSB)}] 0 \
        dma_s2mm_length       [expr {$d + $C(S2MM_LENGTH)}] $rec_bytes \
        dma_mm2s_dmacr        [expr {$d + $C(MM2S_DMACR)}] $C(DMACR_RUN_IOC) \
        dma_mm2s_sa           [expr {$d + $C(MM2S_SA)}] $C(IQ_BASE) \
        dma_mm2s_sa_msb       [expr {$d + $C(MM2S_SA_MSB)}] 0 \
        dma_mm2s_length       [expr {$d + $C(MM2S_LENGTH)}] $nbytes] {
        lappend s [list $name [expr {$addr}] [expr {$val}]]
    }
    return $s
}

proc ::psboard::configure_and_arm {rec_mask drain rec_bytes nbytes} {
    foreach w [::psboard::sequence $rec_mask $drain $rec_bytes $nbytes] {
        lassign $w name addr val
        ::pssafe::wr $addr $val $name
    }
}

proc ::psboard::start_run {} {
    upvar #0 ::psc::C C
    ::pssafe::wr [expr {$C(BR_BASE) + $C(BR_CTRL)}] $C(CTRL_RUN) bridge_run
}

# reads of a still-answering PL taken before a timeout abort, for diagnosis (not a retry)
proc ::psboard::snapshot {why} {
    upvar #0 ::psc::C C
    set br $C(BR_BASE)
    set d $C(DMA_BASE)
    set st [::pssafe::rd1 [expr {$br + $C(BR_STATUS)}] diag_status]
    set cnt [::pssafe::rd [expr {$br + $C(BR_SAMPLES)}] 7 diag_counters]
    set mm [::pssafe::rd1 [expr {$d + $C(MM2S_DMASR)}] diag_mm2s]
    set sm [::pssafe::rd1 [expr {$d + $C(S2MM_DMASR)}] diag_s2mm]
    set s "bridge STATUS [::psc::xaddr $st] samples/uflow/records/drops/pkts/ok/id $cnt MM2S_DMASR [::psc::xaddr $mm] S2MM_DMASR [::psc::xaddr $sm]"
    ::psc::log "diagnostic snapshot ($why): $s"
    set err ""
    if {($mm | $sm) & $C(DMASR_ERR)} { set err [format " (DMA error bits: MM2S_DMASR 0x%08X S2MM_DMASR 0x%08X)" $mm $sm] }
    return $err
}

proc ::psboard::wait_end {timeout_ms interval_ms} {
    upvar #0 ::psc::C C
    set p [::pssafe::poll [expr {$C(BR_BASE) + $C(BR_STATUS)}] $C(STAT_END) $C(STAT_END) $timeout_ms $interval_ms poll_end]
    if {![dict get $p ok]} {
        set err [::psboard::snapshot "END timeout"]
        ::pssafe::fail [format "END timeout: bridge STATUS 0x%08X after %d polls / %d ms%s" [dict get $p value] [dict get $p polls] [dict get $p elapsed_ms] $err]
    }
    return $p
}

proc ::psboard::wait_dma {timeout_ms interval_ms} {
    upvar #0 ::psc::C C
    set d $C(DMA_BASE)
    set p [::pssafe::poll [expr {$d + $C(S2MM_DMASR)}] $C(DMASR_DONE) $C(DMASR_DONE) $timeout_ms $interval_ms poll_dma $C(DMASR_ERR)]
    if {[dict get $p err]} { ::pssafe::fail [format "S2MM DMA error: DMASR 0x%08X" [dict get $p value]] }
    if {![dict get $p ok]} {
        ::psboard::snapshot "DMA idle timeout"
        ::pssafe::fail [format "DMA idle timeout: S2MM_DMASR 0x%08X" [dict get $p value]]
    }
    set mm [::pssafe::rd1 [expr {$d + $C(MM2S_DMASR)}] mm2s_final]
    if {$mm & $C(DMASR_ERR)} { ::pssafe::fail [format "MM2S DMA error: DMASR 0x%08X" $mm] }
    if {($mm & $C(DMASR_DONE)) != $C(DMASR_DONE)} { ::pssafe::fail [format "MM2S not done: DMASR 0x%08X" $mm] }
    return [dict create s2mm_sr [dict get $p value] mm2s_sr $mm elapsed_ms [dict get $p elapsed_ms]]
}

proc ::psboard::read_counters {} {
    upvar #0 ::psc::C C
    set v [::pssafe::rd [expr {$C(BR_BASE) + $C(BR_SAMPLES)}] 7 counters]
    set d [dict create]
    foreach n {samples underflow records drops pkts fcs_ok id} x $v { dict set d $n $x }
    return $d
}

proc ::psboard::read_s2mm_length {} {
    upvar #0 ::psc::C C
    return [::pssafe::rd1 [expr {$C(DMA_BASE) + $C(S2MM_LENGTH)}] s2mm_length]
}

# read len bytes of 64-bit records into a binary file; returns the 32-bit words (low, high, ...)
proc ::psboard::read_records {len binpath} {
    ::pssafe::rd_bin $::psc::C(REC_BASE) [expr {$len / 4}] $binpath rec_read
    return [::psboard::words_of [::psc::read_bin $binpath]]
}

# PS_TEST_PLAN 5.8: DRAIN 500,000,000, play 1,000 samples, END after 5.0 s => 100 MHz receiver clock
proc ::psboard::clock_check {outdir} {
    variable PROG
    upvar #0 ::psc::C C
    ::psboard::ensure_ready [dict get $PROG sha]
    file mkdir $outdir
    set tmp [file join $outdir tmp]
    set n $C(CLOCKCHK_SAMPLES)
    set zf [file join $tmp clockcheck_zero.bin]
    ::psc::write_bin $zf [string repeat \x00 [expr {4 * $n}]]
    ::psboard::load_iq $zf $n 1 $tmp
    ::psboard::prefill_rec 4096 $tmp
    ::pssafe::pl_txn {
        ::psboard::dma_reset
        ::psboard::configure_and_arm 0x00 $C(DRAIN_CLOCKCHK) 4096 [expr {4 * $n}]
        ::psboard::sleep $C(SETTLE_MS)
        set t0 [clock milliseconds]
        ::psboard::start_run
        ::psboard::wait_end 15000 $C(POLL_MS)
        set el [expr {[clock milliseconds] - $t0}]
        ::psboard::wait_dma $C(DMA_TIMEOUT_MS) $C(POLL_MS)
        set cnt [::psboard::read_counters]
        set len [::psboard::read_s2mm_length]
        ::pssafe::wr [expr {$C(BR_BASE) + $C(BR_DRAIN)}] $C(DRAIN_DEFAULT) drain_restore
        set drain_back [::pssafe::rd1 [expr {$C(BR_BASE) + $C(BR_DRAIN)}] drain_readback]
    }
    ::psboard::atb_check "clock check"
    if {$::pssafe::DRY} { set el $C(CLOCKCHK_MS) }
    set ok [expr {abs($el - $C(CLOCKCHK_MS)) <= $C(CLOCKCHK_TOL_MS) && [dict get $cnt samples] == $n \
        && [dict get $cnt underflow] == 0 && [dict get $cnt id] == $C(BR_ID_VALUE) && $len == 8 \
        && $drain_back == $C(DRAIN_DEFAULT)}]
    set res [::psjson::jobj schema tcas1_psboard.clock_check/1 time [::psc::iso] elapsed_ms $el \
        expected_ms $C(CLOCKCHK_MS) tolerance_ms $C(CLOCKCHK_TOL_MS) samples [dict get $cnt samples] \
        underflow [dict get $cnt underflow] records [dict get $cnt records] s2mm_length $len \
        drain_cycles $C(DRAIN_CLOCKCHK) status [expr {$ok ? "PASS" : "FAIL"}]]
    ::psc::write_text [file join $outdir clock_check.json] "[::psjson::write $res]\n" lf
    ::psc::log "clock check: END after $el ms (expected $C(CLOCKCHK_MS) +- $C(CLOCKCHK_TOL_MS)), samples [dict get $cnt samples] -> [expr {$ok ? {PASS} : {FAIL}}]"
    return [expr {$ok ? "PASS" : "FAIL"}]
}
