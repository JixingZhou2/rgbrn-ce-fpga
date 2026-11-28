# bu_run.tcl -- one DMA playback through the g3 bridge: register order of tb_system.sv (TB:362-445),
# preceded by the plan's AXI DMA soft reset (DMACR bit 2, DMAH). Every access needs the open g3 PL gate.

proc ::bu::dma_reset {} {
    set D $::bu::reg::DMA
    pl_wr [expr {$D + 0x00}] $::bu::reg::DMA_RESET "MM2S_DMACR soft reset (resets the whole DMA)"
    pl_poll [expr {$D + 0x00}] 0x4 0 500 5 "MM2S reset complete"
    pl_poll [expr {$D + 0x30}] 0x4 0 500 5 "S2MM reset complete"
    foreach {off nm} {0x04 MM2S_DMASR 0x34 S2MM_DMASR} {
        set s [pl_rd [expr {$D + $off}] $nm]
        require [expr {($s & 0x1) == 1 && ($s & $::bu::reg::DMA_ERRS) == 0}] "$nm halted without error after reset"
    }
}

proc ::bu::rx_config {} {
    foreach {off val} {0x04 0x00000001 0x08 0x00400000 0x0C 100 0x10 0x06A4E001 0x14 0x00000304 0x48 22 0x00 1 0x00 0} {
        pl_wr [expr {$::bu::reg::RX + $off}] $val "openofdm_rx setup (TB:362-370)"
    }
}

# Play nsamp samples from iq_base into records at rec_base. coarse_ms > 0: do not poll END before then.
# Returns a dict with times, counters and DMA status.
proc ::bu::playback {nsamp rec_mask drain coarse_ms end_timeout_ms rec_bytes} {
    set B $::bu::reg::BRG
    set D $::bu::reg::DMA
    dma_reset
    rx_config
    pl_wr [expr {$B + 0x00}] 0x2 "bridge soft reset"
    pl_wr [expr {$B + 0x18}] $rec_mask "REC_MASK"
    pl_wr [expr {$B + 0x1C}] $drain "DRAIN clocks"
    pl_wr [expr {$D + 0x30}] 0x1001 "S2MM_DMACR run, IOC irq enable"
    pl_wr [expr {$D + 0x48}] $::bu::reg::rec_base "S2MM_DA"
    pl_wr [expr {$D + 0x4C}] 0 "S2MM_DA_MSB"
    pl_wr [expr {$D + 0x58}] $rec_bytes "S2MM_LENGTH (arms the record channel)"
    pl_wr [expr {$D + 0x00}] 0x1001 "MM2S_DMACR run, IOC irq enable"
    pl_wr [expr {$D + 0x18}] $::bu::reg::iq_base "MM2S_SA"
    pl_wr [expr {$D + 0x1C}] 0 "MM2S_SA_MSB"
    pl_wr [expr {$D + 0x28}] [expr {4 * $nsamp}] "MM2S_LENGTH (starts the sample stream)"
    nsleep 10
    foreach {off nm} {0x04 MM2S_DMASR 0x34 S2MM_DMASR} {
        set s [pl_rd [expr {$D + $off}] $nm]
        require [expr {($s & $::bu::reg::DMA_ERRS) == 0 && ($s & 0x1) == 0}] "$nm running without error"
    }
    set t0a [now_us]
    pl_wr [expr {$B + 0x00}] 0x1 "bridge run"
    set t0b [now_us]
    if {$coarse_ms > 0} {
        set s [pl_rd [expr {$B + 0x04}] "bridge STATUS just after run"]
        require [expr {($s & 0x10) == 0}] "END not set at the start of the run"
        nsleep [expr {int($coarse_ms - ([now_us] - $t0a) / 1000)}]
    }
    set hit [pl_poll [expr {$B + 0x04}] 0x10 0x10 $end_timeout_ms 10 "END record written (STATUS bit 4)"]
    lassign $hit status t_miss t_hit reads
    set done [expr {$::bu::reg::DMA_IOC | $::bu::reg::DMA_IDLE}]
    pl_poll [expr {$D + 0x34}] $done $done 2000 5 "S2MM idle and complete" $::bu::reg::DMA_ERRS
    set res [dict create t0a $t0a t0b $t0b t_miss $t_miss t_hit $t_hit polls $reads]
    foreach {key addr nm} [list \
            status     [expr {$B + 0x04}] STATUS \
            samples    [expr {$B + 0x24}] SAMPLES \
            underflow  [expr {$B + 0x28}] UNDERFLOW \
            records    [expr {$B + 0x2C}] RECORDS \
            drops      [expr {$B + 0x30}] DROPS \
            pkts       [expr {$B + 0x34}] PKTS \
            fcs_ok     [expr {$B + 0x38}] FCS_OK \
            mm2s_sr    [expr {$D + 0x04}] MM2S_DMASR \
            s2mm_sr    [expr {$D + 0x34}] S2MM_DMASR \
            s2mm_bytes [expr {$D + 0x58}] S2MM_LENGTH] {
        dict set res $key [pl_rd $addr $nm]
    }
    pl_wr [expr {$D + 0x34}] $::bu::reg::DMA_IOC "clear S2MM completion flag"
    pl_wr [expr {$D + 0x04}] $::bu::reg::DMA_IOC "clear MM2S completion flag"
    pl_rd [expr {$D + 0x34}] "S2MM_DMASR after the clear (confirms the two writes)"
    atb_check "after the playback"
    foreach sr {mm2s_sr s2mm_sr} {
        set v [dict get $res $sr]
        require [expr {($v & $::bu::reg::DMA_ERRS) == 0 && ($v & 0x1002) == 0x1002}] "$sr complete, idle, no DMA error ([hex $v])"
    }
    return $res
}

# after reset release and before any run: reset values of BR:203-211, DMA halted, receiver revision
proc ::bu::g3_idle_reads {} {
    set B $::bu::reg::BRG
    set st [pl_rd [expr {$B + 0x04}] "bridge STATUS"]
    require [expr {($st & 0x277) == 0}] "bridge idle (state 0), run 0, no END, underflow or drop"
    if {$st != 0x180} { warn "bridge STATUS [hex $st] differs from the reset value 0x00000180" }
    foreach {off nm want} {0x00 CTRL 0 0x08 STROBE_DIV 5 0x18 REC_MASK 0xBE 0x1C DRAIN 20000 0x24 SAMPLES 0
                           0x28 UNDERFLOW 0 0x2C RECORDS 0 0x30 DROPS 0 0x34 PKTS 0 0x38 FCS_OK 0} {
        set v [pl_rd [expr {$B + $off}] "bridge $nm"]
        require [expr {$v == $want}] "bridge $nm = [expr {$want}] after reset"
    }
    foreach {off nm} {0x04 MM2S_DMASR 0x34 S2MM_DMASR} {
        set s [pl_rd [expr {$::bu::reg::DMA + $off}] $nm]
        require [expr {($s & 0x1) == 1 && ($s & $::bu::reg::DMA_ERRS) == 0}] "$nm halted, no error"
    }
    set rev [pl_rd [expr {$::bu::reg::RX + 0x7C}] "openofdm_rx revision"]
    require [expr {$rev == $::bu::reg::RX_REV}] "receiver revision register [hex $::bu::reg::RX_REV]"
    atb_check "idle-state reads"
}
# before a new run on a design already in use: no run in progress, DMA halted or idle without error
proc ::bu::g3_ready_reads {} {
    set st [pl_rd [expr {$::bu::reg::BRG + 0x04}] "bridge STATUS"]
    require [expr {($st & 0x7) == 0 || ($st & 0x7) == 5}] "bridge idle or done"
    foreach {off nm} {0x04 MM2S_DMASR 0x34 S2MM_DMASR} {
        set s [pl_rd [expr {$::bu::reg::DMA + $off}] $nm]
        require [expr {($s & 0x3) != 0 && ($s & $::bu::reg::DMA_ERRS) == 0}] "$nm halted or idle, no error"
    }
    atb_check "ready checks"
}

# binary S2MM dump (little-endian 32-bit words, low word first) -> 16-hex-digit records, CRLF
proc ::bu::decode_records {binfile txtfile} {
    set f [open $binfile rb]
    set data [read $f]
    close $f
    binary scan $data iu* w
    set out ""
    set hist [dict create]
    for {set i 0} {$i + 1 < [llength $w]} {incr i 2} {
        set lo [lindex $w $i]
        set hi [lindex $w [expr {$i + 1}]]
        append out [format "%08x%08x\r\n" $hi $lo]
        dict incr hist [expr {$hi >> 28}]
    }
    set f [open $txtfile wb]
    puts -nonewline $f $out
    close $f
    return $hist
}
