# bu_checks.tcl -- read-only precondition checks shared by the stages (PS registers and PL TAP only).

proc ::bu::check_lockout {} {
    foreach n {PL_LOCKOUT PL_INFLIGHT} {
        set p [state_path $n]
        if {[file exists $p]} {
            fail "$p exists: a PL access failed or never finished. No stage may run. Remove the file only after review and a PS reset or power cycle."
        }
    }
    log "  ok: no PL lockout or unfinished PL access recorded"
}
# lockout check, connect, select PSU, cores halted
proc ::bu::begin_session {} {
    check_lockout
    connect_hw
    sel_target psu
    require_cores_halted
}

# what the PL holds now: none | psfree | name from the state file | unknown
proc ::bu::pl_design {} {
    set st [fpga_state]
    if {[string match -nocase "*not configured*" $st]} { return none }
    set j [hw TGT "PS-free design loaded? (its JTAG2AXI debug core is listed)" targets -nocase -timeout 1 -filter [tfilter JTAG2AXI] -target-properties]
    if {[llength $j] > 0} { log "  PL holds a PS-free JTAG-to-AXI design"; return psfree }
    set lp [state_read last_programmed]
    if {$lp ne ""} { log "  PL configured, no JTAG2AXI; state file says last programmed: $lp"; return $lp }
    return unknown
}
proc ::bu::resolve_prior {allowed} {
    set seen [pl_design]
    set p $::bu::o(prior)
    if {$p eq "auto"} {
        set p $seen
    } else {
        if {$seen eq "psfree" && $p ne "psfree"} { fail "-prior $p contradicts the detected PS-free design" }
        if {$seen eq "none" && $p ne "none"} { fail "-prior $p contradicts the unconfigured PL" }
        log "  operator states the PL holds: $p (detected: $seen)"
    }
    require [expr {[lsearch -exact $allowed $p] >= 0}] "PL contents '$p' are allowed here (allowed: $allowed; state it with -prior)"
    return $p
}

proc ::bu::check_boot_mode {} {
    set bm [ps_rd $::bu::reg::BOOT_MODE_USER]
    require [expr {($bm & 0xF) == 0xE}] "boot mode 0xE (SD), the route-B state"
}
proc ::bu::check_ddr {} {
    set rst [ps_rd $::bu::reg::CRF_RST_DDR_SS]
    require [expr {($rst & 0x8) == 0}] "DDR controller not held in reset"
    set st [ps_rd $::bu::reg::DDRC_STAT]
    require [expr {($st & 0x7) == 1}] "DDR controller operating mode normal"
    set pg [ps_rd $::bu::reg::DDRPHY_PGSR0]
    require [expr {($pg & 0x80000001) == 0x80000001 && ($pg & 0x7FFC0000) == 0}] "DDR PHY locked, initialised, no training error bit"
}
proc ::bu::check_widths {need_hp0} {
    set fs [ps_rd $::bu::reg::FPD_AFI_FS]
    require [expr {($fs & 0x300) == 0}] "M_AXI_HPM0_FPD is 32 bit (afi_fs bits 9:8 = 0)"
    if {$need_hp0} {
        # reset bit first: the AFIFM2 registers are read only when their block is out of reset
        set x [ps_rd $::bu::reg::CRF_RST_FPD_TOP]
        require [expr {($x & 0x200) == 0}] "AFI_FM2 (HP0) block reset released"
        set r [ps_rd $::bu::reg::AFIFM2_RDCTRL]
        set w [ps_rd $::bu::reg::AFIFM2_WRCTRL]
        require [expr {($r & 3) == 1 && ($w & 3) == 1}] "S_AXI_HP0_FPD is 64 bit (RDCTRL, WRCTRL bits 1:0 = 1)"
    }
}
# True if addr belongs to a block that is held in reset now (reads the reset register; sources in bu_regs.tcl).
# Such a register is never read: an access to a block in reset may not answer.
proc ::bu::block_in_reset {addr} {
    foreach {rst mask regs} [list \
            $::bu::reg::CRF_RST_DDR_SS   0x00000008 [list $::bu::reg::DDRC_STAT $::bu::reg::DDRPHY_PGSR0] \
            $::bu::reg::CRF_RST_FPD_TOP  0x00000200 [list $::bu::reg::AFIFM2_RDCTRL $::bu::reg::AFIFM2_WRCTRL] \
            $::bu::reg::CRL_RST_LPD_IOU2 0x00040000 [list $::bu::reg::GPIO_DATA_5 $::bu::reg::GPIO_DIRM_5 $::bu::reg::GPIO_OEN_5]] {
        if {[lsearch -exact -integer $regs [expr {$addr}]] >= 0} { return [expr {([ps_rd $rst] & $mask) != 0}] }
    }
    return 0
}
proc ::bu::check_gpio_block {} {
    set v [ps_rd $::bu::reg::CRL_RST_LPD_IOU2]
    require [expr {($v & 0x00040000) == 0}] "GPIO block out of reset"
}
proc ::bu::check_aib {} {
    set q [ps_rd $::bu::reg::AIB_REQ]
    set a [ps_rd $::bu::reg::AIB_ACK]
    require [expr {($q & 1) == 0 && ($a & 1) == 0}] "AXI isolation block of the HPM0 path not requested and not isolating"
}
proc ::bu::check_isolation_removed {} {
    set s [ps_rd $::bu::reg::REQ_PWRUP_STATUS]
    require [expr {($s & 0x00800000) == 0}] "PL power-up request completed (PS-PL isolation removal)"
    set p [ps_rd $::bu::reg::PWR_STATE]
    require [expr {($p & 0x00800000) != 0}] "PL power island reported on"
}
proc ::bu::check_pl_reset_gpio {} {
    check_gpio_block
    foreach r [list $::bu::reg::GPIO_DIRM_5 $::bu::reg::GPIO_OEN_5 $::bu::reg::GPIO_DATA_5] {
        set v [ps_rd $r]
        require [expr {($v & 0x80000000) != 0}] "[lindex [ps_info $r] 0] bit 31 set (pl_resetn0 driven high)"
    }
}
proc ::bu::report_csu {} {
    set v [ps_rd $::bu::reg::CSU_PCAP_STATUS]
    if {!($v & 0x8)} { warn "CSU PCAP_STATUS PL_DONE is 0 although the PL TAP reports done" } else { log "  CSU reports PL_DONE" }
}

# PL clock 0 frequency from the PS clock registers (psaxi runs on pl_clk0)
proc ::bu::pll_hz {which} {
    switch -- $which {
        IOPLL { set c $::bu::reg::CRL_IOPLL_CTRL ; set f $::bu::reg::CRL_IOPLL_FRAC ; set s $::bu::reg::CRL_PLL_STATUS ; set bit 0 }
        RPLL  { set c $::bu::reg::CRL_RPLL_CTRL  ; set f $::bu::reg::CRL_RPLL_FRAC  ; set s $::bu::reg::CRL_PLL_STATUS ; set bit 1 }
        DPLL  { set c $::bu::reg::CRF_DPLL_CTRL  ; set f $::bu::reg::CRF_DPLL_FRAC  ; set s $::bu::reg::CRF_PLL_STATUS ; set bit 1 }
    }
    set cv [ps_rd $c]
    set sv [ps_rd $s]
    require [expr {($cv & 0x9) == 0}] "$which neither in reset nor bypassed"
    require [expr {(($cv >> 20) & 7) < 4}] "$which runs from the PS reference clock"
    require [expr {($cv & 0x00020000) == 0}] "$which CLKOUTDIV bit clear (psu_init never sets it)"
    require [expr {($sv >> $bit) & 1}] "$which locked"
    set fr [ps_rd $f]
    set frac [expr {($fr & 0x80000000) ? ($fr & 0xFFFF) / 65536.0 : 0.0}]
    set hz [expr {$::bu::reg::PS_REF_HZ * ((($cv >> 8) & 0x7F) + $frac) / (($cv & 0x00010000) ? 2.0 : 1.0)}]
    if {$which eq "DPLL"} {
        set d [expr {([ps_rd $::bu::reg::CRF_DPLL_TO_LPD] >> 8) & 0x3F}]
        require [expr {$d > 0}] "DPLL_TO_LPD divisor non-zero"
        set hz [expr {$hz / $d}]
    }
    return $hz
}
proc ::bu::pl0_hz {} {
    set c [ps_rd $::bu::reg::CRL_PL0_REF_CTRL]
    if {!(($c >> 24) & 1)} { log "  PL clock 0 is not active (CLKACT = 0)"; return 0.0 }
    set d0 [expr {($c >> 8) & 0x3F}]
    set d1 [expr {($c >> 16) & 0x3F}]
    require [expr {$d0 > 0 && $d1 > 0}] "PL0 dividers non-zero"
    switch -- [expr {$c & 7}] {
        0 { set f [pll_hz IOPLL] }
        2 { set f [pll_hz RPLL] }
        3 { set f [pll_hz DPLL] }
        default { fail "PL0 source select [expr {$c & 7}] not understood" }
    }
    set hz [expr {$f / $d0 / $d1}]
    log [format "  pl_clk0 = %.3f MHz (computed from the PS registers)" [expr {$hz / 1e6}]]
    return $hz
}
proc ::bu::check_pl0 {} {
    set hz [pl0_hz]
    if {($hz < 1.0e6 || $hz > 150.0e6) && $::bu::o(set_pl0) && !$::bu::o(check_only)} {
        log "-set-pl0: writing PL0_REF_CTRL as the g3 psu_init does (IOPLL divided by 15; PSU:864-882)"
        set iop [pll_hz IOPLL]
        require [expr {abs($iop - 1499.85e6) < 2.0e6}] "IOPLL configured as in the g3 psu_init (about 1500 MHz)"
        ps_mask_write $::bu::reg::CRL_PL0_REF_CTRL 0x013F3F07 0x01010F00
        set hz [pl0_hz]
    }
    require [expr {$hz >= 1.0e6 && $hz <= 150.0e6}] "pl_clk0 active, 1..150 MHz (psaxi met timing at 96.97 MHz with 6.6 ns setup slack); otherwise rerun with -set-pl0"
}

# all PS-side conditions after programming, isolation removal and reset configuration
proc ::bu::ps_checks_after_program {design} {
    check_isolation_removed
    check_aib
    check_pl_reset_gpio
    check_widths [expr {$design eq "g3"}]
    if {$design eq "g3"} { check_ddr } else { check_pl0 }
    report_csu
    gate_pass psregs
}
