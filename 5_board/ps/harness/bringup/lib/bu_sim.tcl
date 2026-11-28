# bu_sim.tcl -- DRY RUN model, loaded only without -live. It answers every listed command with plausible
# values (today's read-only logs phase2/phase3a where they exist) so that a whole stage path can be listed
# and its STOP logic exercised with -sim-fault <name>. It proves nothing about the hardware.

namespace eval ::bu::sim {
    variable t 1000000000
    variable R
    variable D
    variable written
    variable pl psfree
    variable faults {}
    variable B
    variable bram
    variable ops {}
    variable ir 0
    variable npl 0
    variable iso 0
    variable wedged 0
}
proc ::bu::sim::f {name} { return [expr {[lsearch -exact $::bu::sim::faults $name] >= 0}] }
proc ::bu::sim::now {} { return $::bu::sim::t }
proc ::bu::sim::advance {us} { variable t ; set t [expr {$t + $us}] }
proc ::bu::sim::rs {name val} { variable R ; set R([expr {[set ::bu::reg::$name]}]) [expr {$val}] }
proc ::bu::sim::rg {name} { variable R ; return $R([expr {[set ::bu::reg::$name]}]) }

proc ::bu::sim::init {stage} {
    variable R ; variable D ; variable written ; variable pl ; variable faults ; variable bram ; variable npl ; variable t ; variable ops
    variable iso ; variable wedged
    array unset R ; array unset D ; array unset written
    set faults $::bu::o(sim_fault)
    set npl 0 ; set bram 0 ; set t 1000000000 ; set ops {} ; set iso 0 ; set wedged 0
    set after_s1 [expr {$stage ne "s1" && ![f no_s1]}]
    set after_cfg [expr {$stage in {s3 s4 s9}}]
    foreach {name val} [list \
            CRF_RST_FPD_TOP [expr {[f afi_in_reset] ? 0x000F9F80 : 0x000F8000}] CRL_RST_LPD_TOP 0x00000A93 \
            FPD_AFI_FS [expr {$after_s1 ? 0x00000800 : 0x00000A00}] \
            AFIFM2_RDCTRL [expr {$after_s1 && ![f widths_hp0] ? 0x000003B1 : 0x000003B0}] \
            AFIFM2_WRCTRL [expr {$after_s1 && ![f widths_hp0] ? 0x000003B1 : 0x000003B0}] \
            BOOT_MODE_USER [expr {[f boot_jtag] ? 0 : 0xE}] CRF_RST_DDR_SS [expr {[f ddr_in_reset] ? 0x0000000B : 0x00000003}] \
            DDRC_STAT [expr {[f ddr_not_ready] ? 0 : 1}] DDRPHY_PGSR0 0x80004CFF \
            PWR_STATE [expr {[f pl_power_off] ? 0x007FFCBF : 0x00FFFCBF}] REQ_PWRUP_STATUS 0 REQ_PWRUP_INT_EN 0 \
            GPIO_DATA_5 [expr {$after_cfg ? 0x80000000 : 0}] GPIO_DIRM_5 [expr {$after_cfg ? 0x80000000 : 0}] \
            GPIO_OEN_5 [expr {$after_cfg ? 0x80000000 : 0}] \
            CRL_RST_LPD_IOU2 [expr {[f gpio_in_reset] ? 0x00040000 : 0}] \
            CSU_PCAP_STATUS [expr {[f csu_not_done] ? 0x7 : 0xF}] \
            CRL_PL0_REF_CTRL [expr {[f pl0_off] ? 0x00010F00 : ([f pl0_fast] ? 0x01010400 : ([f pl0_dpll] ? 0x01010403 : ([f pl0_rpll] ? 0x01010B02 : 0x01010F00)))}] \
            CRL_IOPLL_CTRL 0x00015A00 CRL_IOPLL_FRAC 0 CRL_RPLL_CTRL [expr {[f pl0_rpll] ? 0x00014000 : 0x00012D00}] CRL_RPLL_FRAC 0 \
            CRL_PLL_STATUS [expr {[f pll_unlocked] ? 0x18 : 0x1B}] \
            CRF_DPLL_CTRL 0x00014000 CRF_DPLL_FRAC 0 CRF_PLL_STATUS 0x0000003F CRF_DPLL_TO_LPD 0x00000300 \
            REQ_ISO_STATUS 0 REQ_ISO_INT_EN 0 REQ_ISO_TRIG 0 \
            AIB_ERR_ISR 0 AIB_REQ [expr {[f aib_set] ? 1 : 0}] AIB_ACK [expr {[f aib_set] ? 1 : 0}] \
            ATB_ERR_ISR 0 ATB_CMD_STORE_EN 7 ATB_RESP_EN [expr {[f atb_prearmed] ? 2 : 0}] ATB_RESP_TYPE 7 \
            ATB_PRESCALE [expr {[f atb_prearmed] ? 0x00010010 : 0x0000FFFF}] \
            SMMU_SCR0 0x00200001 SMMU_NSCR0 0x00200001] {
        rs $name $val
    }
    switch -- $stage {
        s1 - s2 { set pl psfree }
        s3      { set pl psaxi }
        default { set pl g3 }
    }
    if {[f pl_g3]} { set pl g3 }
    if {[f pl_none]} { set pl none }
    if {[f pl_unknown]} { set pl unknown }
    if {[f pl_psfree]} { set pl psfree }
    reset_pl
}
proc ::bu::sim::state_default {name} {
    variable pl
    if {$name eq "s1_pass" && $::bu::stage ne "s1" && ![f no_s1]} { return "dry-run default" }
    if {$name eq "s2_pass" && $pl in {psaxi g3} && ![f no_s2]} { return "dry-run default" }
    if {$name eq "last_programmed" && $pl in {psaxi g3}} { return $pl }
    if {$name eq "g3_loaded" && $pl eq "g3" && ![f no_g3_state]} { return "dry-run default" }
    return ""
}

proc ::bu::sim::do {words} {
    variable t
    set t [expr {$t + 700}]
    set c [lindex $words 0]
    set rest [lrange $words 1 end]
    if {[string match simseq* $c]} { return [seqop $rest] }
    switch -- $c {
        connect    { return tcfchan#sim }
        disconnect { return "" }
        targets    { return [tgt $rest] }
        jtag       { return [jt $rest] }
        mrd        { return [mrd $rest] }
        mwr        { return [mwr $rest] }
        init_ps    { return [initps [lindex $rest 0]] }
        fpga       { return [sfpga $rest] }
        psu_ps_pl_isolation_removal { return [psinit psu_ps_pl_isolation_removal_data] }
        psu_ps_pl_reset_config      { return [psinit psu_ps_pl_reset_config_data] }
        default    { error "sim: unmodelled command: $words" }
    }
}

# ---------------------------------------------------------------- targets and JTAG
proc ::bu::sim::tgt {a} {
    variable pl
    set isset 0 ; set filter ""
    for {set i 0} {$i < [llength $a]} {incr i} {
        switch -- [lindex $a $i] {
            -set { set isset 1 }
            -nocase - -target-properties { }
            -timeout { incr i }
            -filter { incr i ; set filter [lindex $a $i] }
            default { error "sim targets: unexpected '[lindex $a $i]'" }
        }
    }
    if {$isset} {
        if {[f no_cable]} { error "no targets found with \"$filter\" (simulated)" }
        return ""
    }
    if {$filter eq ""} { return "(simulated target list)" }
    if {[string match *Cortex-A53* $filter]} {
        set out {}
        for {set k 0} {$k < ([f one_core_missing] ? 3 : 4)} {incr k} {
            set s [expr {($k == 0 && [f cores_running]) ? 0 : 1}]
            lappend out [dict create name "Cortex-A53 #$k" suspended $s state_reason [expr {$s ? "External Debug Request" : "Running"}]]
        }
        return $out
    }
    if {[string match *JTAG2AXI* $filter]} {
        if {$pl eq "psfree"} { return [list [dict create name JTAG2AXI]] }
        return {}
    }
    error "sim targets: unmodelled filter $filter"
}
proc ::bu::sim::jt {a} {
    variable ops
    switch -- [lindex $a 0] {
        targets { if {[f no_jtag]} { error "target list is empty (simulated)" } ; return "" }
        sequence { set ops {} ; return simseq0 }
        default { error "sim jtag: unmodelled $a" }
    }
}
proc ::bu::sim::seqop {a} {
    variable ops ; variable ir ; variable t
    set cap [expr {[lsearch -exact $a -capture] >= 0}]
    switch -- [lindex $a 0] {
        irshift { lappend ops [list ir $cap [expr {[lindex $a end]}]] }
        drshift { lappend ops [list dr $cap [lindex $a end]] }
        clear - delete { set ops {} }
        run {
            set t [expr {$t + ([f slow_jtag] ? 250000 : 3000)}]
            set res {}
            foreach op $ops {
                lassign $op kind c val
                if {$kind eq "ir"} {
                    set ir $val
                    if {$c} { lappend res [ircapture] }
                } elseif {$c} {
                    if {$ir == $::bu::reg::IR_IDCODE} {
                        lappend res [bits [expr {[f idcode_bad] ? 0x04A47093 : 0x24738093}] $val]
                    } elseif {$ir == $::bu::reg::IR_SAMPLE} {
                        lappend res [boundary]
                    } else {
                        error "sim: DR capture with IR [format 0x%03X $ir] is not modelled"
                    }
                }
            }
            return $res
        }
        default { error "sim jtag sequence: unmodelled $a" }
    }
    return ""
}
proc ::bu::sim::bits {v n} {
    set s ""
    for {set i 0} {$i < $n} {incr i} { append s [expr {($v >> $i) & 1}] }
    return $s
}
proc ::bu::sim::ircapture {} {
    variable pl
    if {[f ir_done_unset]} { return "101011100000" }
    return "10000000000[expr {($pl ne {none} && ![f done_low]) ? 1 : 0}]"
}
proc ::bu::sim::boundary {} {
    variable pl ; variable t
    set v [string repeat 0 $::bu::reg::BSR_LEN]
    set driving [expr {$pl in {g3 psfree}}]
    set running [expr {$pl eq "psfree" || ($pl eq "g3" && ([reset_released] || [f reset_not_wired]))}]
    set half 671021.0
    if {[f hb_slow]} { set half [expr {$half * 2}] }
    set hb [expr {($running && ![f hb_stuck]) ? (int($t / $half) % 2) : 0}]
    for {set k 0} {$k < 8} {incr k} {
        set cell_c [lindex $::bu::reg::LED_CTRL $k]
        set cell_o [lindex $::bu::reg::LED_OUT $k]
        set cell_i [lindex $::bu::reg::LED_IN $k]
        set val 0
        if {$k == 0} { set val $hb }
        if {$k == 1 && $running && [f hb_wrong_leds]} { set val 1 }
        if {$k == 7 && $pl eq "psfree"} { set val 1 }
        set v [string replace $v $cell_c $cell_c [expr {(!$driving || [f bscan_ctrl_set]) ? 1 : 0}]]
        set v [string replace $v $cell_o $cell_o [expr {[f bscan_out_dead] ? 0 : $val}]]
        set v [string replace $v $cell_i $cell_i [expr {$driving ? $val : 0}]]
    }
    return $v
}

# ---------------------------------------------------------------- memory
proc ::bu::sim::mrd {a} {
    set bin 0 ; set file ""
    set i 0
    while {[string index [lindex $a $i] 0] eq "-"} {
        switch -- [lindex $a $i] {
            -force - -value { }
            -bin { set bin 1 }
            -file { incr i ; set file [lindex $a $i] }
            default { error "sim mrd: option [lindex $a $i]" }
        }
        incr i
    }
    set addr [expr {[lindex $a $i]}]
    set n [expr {[llength $a] > $i + 1 ? [lindex $a [expr {$i + 1}]] : 1}]
    dapcheck $addr
    set out {}
    for {set k 0} {$k < $n} {incr k} { lappend out [rdword [expr {$addr + 4 * $k}]] }
    if {$bin} {
        set fd [open $file wb]
        puts -nonewline $fd [binary format i* $out]
        close $fd
        return ""
    }
    return $out
}
proc ::bu::sim::mwr {a} {
    set bin 0 ; set file ""
    set i 0
    while {[string index [lindex $a $i] 0] eq "-"} {
        switch -- [lindex $a $i] {
            -force { }
            -bin { set bin 1 }
            -file { incr i ; set file [lindex $a $i] }
            default { error "sim mwr: option [lindex $a $i]" }
        }
        incr i
    }
    set addr [expr {[lindex $a $i]}]
    dapcheck $addr
    if {$bin} {
        set n [lindex $a [expr {$i + 1}]]
        set fd [open $file rb]
        binary scan [read $fd [expr {4 * $n}]] iu* words
        close $fd
    } else {
        set words [lindex $a [expr {$i + 1}]]
    }
    set k 0
    foreach w $words { wrword [expr {$addr + 4 * $k}] [expr {$w & 0xFFFFFFFF}] ; incr k }
    return ""
}
proc ::bu::sim::rdword {a} {
    variable R ; variable D ; variable written
    if {$a >= 0xA0000000 && $a < 0xB0000000} { return [plrd $a] }
    if {$a < 0x80000000} {
        if {![info exists D($a)]} { set D($a) [expr {(($a * 2654435761) ^ 0x5A5A5A5A) & 0xFFFFFFFF}] }
        if {[f ddr_mismatch] && $a == 0x60000004 && [info exists written($a)] && $written($a) == 1} {
            set written($a) 2
            return [expr {$D($a) ^ 1}]
        }
        return $D($a)
    }
    if {[info exists R($a)]} {
        foreach {rst mask regs} {CRF_RST_DDR_SS 0x8 {DDRC_STAT DDRPHY_PGSR0}
                                 CRF_RST_FPD_TOP 0x200 {AFIFM2_RDCTRL AFIFM2_WRCTRL}
                                 CRL_RST_LPD_IOU2 0x40000 {GPIO_DATA_5 GPIO_DIRM_5 GPIO_OEN_5}} {
            foreach n $regs {
                if {$a == [set ::bu::reg::$n] && ([rg $rst] & $mask)} {
                    error "Memory read error: $n read while its block is in reset (simulated hang)"
                }
            }
        }
        if {[f ps_read_error] && $a == $::bu::reg::AIB_REQ} { error "Memory read error at [format 0x%08X $a] (simulated)" }
        if {[f csu_read_error] && $a == $::bu::reg::CSU_PCAP_STATUS} { error "PCAP status read failed (simulated)" }
        return $R($a)
    }
    error "sim: unmodelled address [format 0x%08X $a]"
}
proc ::bu::sim::wrword {a v} {
    variable R ; variable D ; variable written
    if {$a >= 0xA0000000 && $a < 0xB0000000} { plwr $a $v ; return }
    if {$a < 0x80000000} { set D($a) $v ; set written($a) 1 ; return }
    if {$a == $::bu::reg::ATB_ERR_ISR} { set R($a) [expr {$R($a) & ~$v}] ; return }
    if {$a == $::bu::reg::REQ_ISO_INT_EN} { set R($a) $v ; return }
    if {$a == $::bu::reg::REQ_ISO_TRIG} {
        variable iso
        if {$v & [rg REQ_ISO_INT_EN] & 0x4} {
            if {[f iso_restore_stuck]} { rs REQ_ISO_STATUS 0x4 } else { set iso 1 }
        }
        return
    }
    error "sim: unexpected mwr to [format 0x%08X $a]"
}
proc ::bu::sim::apply_mask_write {a m v} {
    variable R
    if {[f afi_width_bad] && $a == $::bu::reg::FPD_AFI_FS} return
    if {![info exists R($a)]} return
    set R($a) [expr {($R($a) & ~$m & 0xFFFFFFFF) | ($v & $m)}]
}
proc ::bu::sim::initps {s} {
    if {![regexp {^mask_write\s+(\S+)\s+(\S+)\s+(\S+)$} $s -> a m v]} { error "sim init_ps: unmodelled '$s'" }
    dapcheck [expr {$a}]
    if {[f reset_assert_error] && $a == $::bu::reg::GPIO_DATA_5 && $v == 0} { error "GPIO reset assertion failed (simulated)" }
    apply_mask_write [expr {$a}] [expr {$m}] [expr {$v}]
    return ""
}
# the debug port: once wedged, every host access fails; ddr_dies_after_pl: DDR accesses fail after PL traffic
proc ::bu::sim::dapcheck {a} {
    variable wedged ; variable npl
    if {$wedged} { error "Memory access error at [format 0x%08X $a]: AXI AP transaction timeout (simulated wedged debug port)" }
    if {[f ddr_dies_after_pl] && $npl > 0 && $a < 0x80000000} { error "Memory access error at [format 0x%08X $a] (simulated DDR path failure)" }
}
proc ::bu::sim::psinit {var} {
    variable t ; variable iso ; variable wedged
    if {$wedged} { error "psu_init operation failed: AXI AP transaction timeout (simulated wedged debug port)" }
    if {$var eq "psu_ps_pl_isolation_removal_data" && ![f iso_timeout]} { set iso 0 }
    foreach op [::bu::psu_ops $var] {
        lassign $op c a m v
        if {$c eq "mask_write"} {
            apply_mask_write $a $m $v
        } elseif {$c eq "mask_poll"} {
            if {[f iso_timeout]} { error "Timeout Reached. Mask poll failed at ADDRESS: 0XFFD80110 MASK: 0x00800000 (simulated)" }
        } else {
            set t [expr {$t + 1000 * $m}]
        }
    }
    return ""
}

# ---------------------------------------------------------------- FPGA
proc ::bu::sim::sfpga {a} {
    variable pl
    switch -- [lindex $a 0] {
        -state { return [expr {$pl eq "none" ? "FPGA is not configured" : "FPGA is configured"}] }
        -config-status {
            set ok [expr {($pl ne "none" && ![f done_low]) ? 1 : 0}]
            return "CONFIG STATUS: 0\n   CRC ERROR (Bits \[0\]): 0\n   PLL LOCK STATUS (Bits \[2\]): 1\n   END OF STARTUP (EOS) STATUS (Bits \[4\]): $ok\n   DONE INTERNAL SIGNAL STATUS (Bits \[13\]): $ok\n   DONE PIN (Bits \[14\]): $ok\n   IDCODE ERROR (Bits \[15\]): 0"
        }
        -file {
            set file [lindex $a 1]
            if {[string match *psaxi* $file]} { set pl psaxi } elseif {[string match *channel_first/g3/* $file]} { set pl g3 } else { set pl unknown }
            reset_pl
            return ""
        }
        default { error "sim fpga: unmodelled $a" }
    }
}

# ---------------------------------------------------------------- PL: psaxi BRAM, g3 bridge / DMA / receiver
proc ::bu::sim::reset_pl {} {
    variable B
    array unset B
    array set B {run 0 state 0 div 5 mask 0xBE drain 20000 samples 0 uf 0 records 0 drops 0 pkts 0 fcs 0 end_done 0 in_done 0
                 t_play 0 t_end 0 mm_cr 0x00010002 mm_sr 0x00000001 mm_sa 0 mm_len 0 s2_cr 0x00010002 s2_sr 0x00000001 s2_da 0 s2_len 0}
}
proc ::bu::sim::reset_released {} {
    return [expr {([rg GPIO_DATA_5] & [rg GPIO_DIRM_5] & [rg GPIO_OEN_5] & 0x80000000) != 0}]
}
proc ::bu::sim::plcheck {a} {
    variable pl ; variable npl ; variable iso ; variable wedged
    set hang "Memory access error at [format 0x%08X $a]: AXI AP transaction timeout (simulated hang)"
    if {$pl ni {psaxi g3}} { error $hang }
    if {$iso} { error $hang }
    if {[rg FPD_AFI_FS] & 0x300} { error $hang }
    if {[rg REQ_PWRUP_STATUS] & 0x00800000} { error $hang }
    if {[rg AIB_REQ] & 1} { error "Memory access error: SLVERR from the AXI isolation block (simulated)" }
    if {$pl eq "g3" && ![reset_released]} { error $hang }
    if {[f pl_error] && $npl == 0} { incr npl ; if {[f dap_wedged]} { set wedged 1 } ; error $hang }
    incr npl
    if {[f atb_fired] && $npl == 1} { rs ATB_ERR_ISR 2 }
    # the first PL access completes, then the debug port stops answering
    if {[f port_dies_after_pl] && $npl == 1} { set wedged 1 }
}
proc ::bu::sim::plrd {a} {
    variable pl ; variable bram ; variable B
    plcheck $a
    if {$pl eq "psaxi"} {
        if {$a != 0xA0010000} { error "sim: psaxi read at [format 0x%08X $a]" }
        return [expr {[f bram_dirty] ? 0x12345678 : $bram}]
    }
    bridge_update
    set off [expr {$a & 0xFFFF}]
    set base [expr {$a & 0xFFFF0000}]
    if {$base == 0xA0000000} { return [expr {$off == 0x7C ? 0xCAFE0001 : 0}] }
    if {$base == 0xA0010000} {
        if {$off == 0x00} { return $B(run) }
        if {$off == 0x04} { return [expr {$B(state) | ($B(in_done) << 3) | ($B(end_done) << 4) | 0x180 | ($B(run) << 9)}] }
        foreach {o k} {0x08 div 0x18 mask 0x1C drain 0x24 samples 0x28 uf 0x2C records 0x30 drops 0x34 pkts 0x38 fcs} {
            if {$off == $o} { return [expr {$B($k)}] }
        }
        if {$off == 0x3C} { return [expr {[f id_bad] ? 0 : 0x0FD12409}] }
        return 0
    }
    if {$base == 0xA0020000} {
        foreach {o k} {0x00 mm_cr 0x04 mm_sr 0x18 mm_sa 0x28 mm_len 0x30 s2_cr 0x34 s2_sr 0x48 s2_da 0x58 s2_len} {
            if {$off == $o} { return [expr {$B($k)}] }
        }
        return 0
    }
    error "sim: unmodelled PL read [format 0x%08X $a]"
}
proc ::bu::sim::plwr {a v} {
    variable pl ; variable bram ; variable B ; variable t
    plcheck $a
    # a posted write that never completes: accepted here, the NEXT access through the debug port fails
    if {[f posted_write_hang]} { variable wedged ; set wedged 1 ; return }
    if {$pl eq "psaxi"} {
        if {$a != 0xA0010000} { error "sim: psaxi write at [format 0x%08X $a]" }
        set bram $v ; return
    }
    bridge_update
    set off [expr {$a & 0xFFFF}]
    set base [expr {$a & 0xFFFF0000}]
    if {$base == 0xA0000000} return
    if {$base == 0xA0010000} {
        if {$off == 0x00} {
            if {$v & 2} { foreach k {state samples uf records drops pkts fcs end_done in_done} { set B($k) 0 } }
            set B(run) [expr {$v & 1}]
            if {$B(run) && $B(state) == 0} {
                set B(state) 1
                set n [expr {$B(mm_len) / 4}]
                set play [expr {$n * 0.05}]
                set us [expr {$play + $B(drain) / 100.01}]
                if {[f clock_slow]} { set us [expr {$us * 1.3}] }
                set B(t_play) [expr {$t + int($play)}]
                set B(t_end) [expr {$t + int($us)}]
            }
            return
        }
        foreach {o k} {0x08 div 0x18 mask 0x1C drain} { if {$off == $o} { set B($k) $v } }
        return
    }
    if {$base == 0xA0020000} {
        if {($off == 0x00 || $off == 0x30) && ($v & 4)} {
            set B(mm_cr) 0x00010002 ; set B(s2_cr) 0x00010002 ; set B(mm_sr) 1 ; set B(s2_sr) 1 ; set B(mm_len) 0 ; set B(s2_len) 0
            return
        }
        if {$off == 0x00} { set B(mm_cr) $v ; set B(mm_sr) [expr {$v & 1 ? $B(mm_sr) & ~1 : $B(mm_sr) | 1}] }
        if {$off == 0x30} { set B(s2_cr) $v ; set B(s2_sr) [expr {$v & 1 ? $B(s2_sr) & ~1 : $B(s2_sr) | 1}] }
        if {$off == 0x04} { set B(mm_sr) [expr {$B(mm_sr) & ~($v & 0x7000)}] }
        if {$off == 0x34} { set B(s2_sr) [expr {$B(s2_sr) & ~($v & 0x7000)}] }
        foreach {o k} {0x18 mm_sa 0x28 mm_len 0x48 s2_da 0x58 s2_len} { if {$off == $o} { set B($k) $v } }
        return
    }
    error "sim: unmodelled PL write [format 0x%08X $a]"
}
proc ::bu::sim::bridge_update {} {
    variable B ; variable t
    if {$B(state) != 1 && $B(state) != 3} return
    if {$t < $B(t_end)} {
        if {$t >= $B(t_play)} { set B(state) 3 ; set B(in_done) 1 }
        return
    }
    set B(state) 5 ; set B(end_done) 1 ; set B(in_done) 1
    set n [expr {$B(mm_len) / 4}]
    if {$B(mask) == 0xBE && $n == 16200} {
        set fd [open [file join $::bu::ws $::bu::art::rec_ref] r]
        set recs [split [string trim [read $fd]] "\n"]
        close $fd
        set words {}
        foreach r $recs {
            set r [string trim $r]
            lappend words [expr {"0x[string range $r 8 15]"}] [expr {"0x[string range $r 0 7]"}]
        }
        if {[f smoke_records]} { lset words 200 [expr {[lindex $words 200] ^ 1}] }
        set B(samples) 16200 ; set B(pkts) 10 ; set B(fcs) [expr {[f smoke_fcs] ? 7 : 8}] ; set B(records) [llength $recs]
    } else {
        set words [list $n [expr {0xF0000000 | ($n & 0xFFFFFF)}]]
        set B(samples) $n ; set B(records) 1
    }
    set k 0
    foreach w $words { wrword [expr {$B(s2_da) + 4 * $k}] $w ; incr k }
    set B(s2_len) [expr {4 * [llength $words]}]
    set B(mm_sr) 0x1002
    set B(s2_sr) [expr {[f dma_error] ? 0x4011 : 0x1002}]
}
