# bu_bscan.tcl -- observe led_8bits through the PL TAP with the boundary-scan SAMPLE instruction.
# Replaces the operator's heartbeat-LED check. SAMPLE only captures pin values while the design keeps
# running; EXTEST (0x9A6) and the configuration instructions (JPROGRAM 0x90B, ...) are never used.
# Cell numbers and opcodes: BSDL (see bu_regs.tcl). LED0 = bridge heartbeat, held at 0 while the bridge
# reset is asserted, so a blinking LED0 at the right rate shows: MMCM clock running at ~100 MHz and the
# receiver-domain reset released (BR:518-535).

# string of captured bits, first character = first bit shifted out = bit 0
proc ::bu::bits2int {s} {
    set v 0
    for {set i [expr {[string length $s] - 1}]} {$i >= 0} {incr i -1} {
        set v [expr {($v << 1) | ([string index $s $i] eq "1" ? 1 : 0)}]
    }
    return $v
}

proc ::bu::bscan_heartbeat {dur_ms zero_leds tag} {
    return [bscan_analyse [bscan_sample $dur_ms] $dur_ms $zero_leds $tag]
}

# PS-to-PL causality (g3, freshly programmed and idle): pl_resetn0 = EMIO GPIO bank 5 bit 31, the line that
# psu_ps_pl_reset_config pulses, drives both proc_sys_reset blocks (g3 system.bd net
# zynq_ultra_ps_e_0_pl_resetn0 -> rst_100/rst_200 ext_reset_in; rst_100/peripheral_aresetn -> bridge aresetn).
# Held low by the PS, every LED must read 0 for 2 s; the caller's heartbeat check afterwards must see it run
# again. A heartbeat that ignores the PS line means the PS signals do not reach the PL (isolation, wiring),
# and then the first AXI access could hang: STOP. The line is released even when the check fails.
proc ::bu::reset_hold_check {tag} {
    log "---- PL reset held by the PS (GPIO bit 31 low): the heartbeat must stop ----"
    ps_mask_write $::bu::reg::GPIO_DATA_5 0x80000000 0x00000000
    try {
        nsleep 50
        set samples [bscan_sample 2000]
    } finally {
        ps_mask_write $::bu::reg::GPIO_DATA_5 0x80000000 0x80000000
        nsleep 100
    }
    set csv [open [file join $::bu::rundir bscan_${tag}_held.csv] w]
    puts $csv "t_us,led_out_0to7,led_in_0to7,led_tristate_0to7"
    set lit 0 ; set prev "" ; set max_gap 0
    foreach s $samples {
        lassign $s t o in c
        puts $csv "$t,$o,$in,$c"
        if {$o ne "00000000" || $in ne "00000000"} { incr lit }
        if {$prev ne "" && $t - $prev > $max_gap} { set max_gap [expr {$t - $prev}] }
        set prev $t
    }
    close $csv
    log "  held in reset: [llength $samples] samples, max gap [expr {$max_gap / 1000}] ms, $lit samples with an LED on"
    require [expr {[llength $samples] >= 50 && $max_gap <= 200000}] "reset held: at least 50 samples, largest sample gap <= 200 ms"
    require [expr {$lit == 0}] "all LEDs off while the PS holds pl_resetn0 low: the PS reset reaches the PL"
}

# dur_ms of SAMPLE captures through the PL TAP: list of {time_us led_out led_in led_tristate}
proc ::bu::bscan_sample {dur_ms} {
    set n $::bu::reg::IR_LEN
    set filt [format {jtag_cable_serial =~ "%s*" && idcode == "%s" && irlen == %d} $::bu::o(serial) $::bu::reg::JTAG_IDCODE_DEV $n]
    if {[catch {hw JTAG "select the XCZU9EG TAP on cable $::bu::o(serial)" jtag targets -set -filter $filt} m]} { fail "JTAG target: $m" }
    if {[catch {hw JTAG "new JTAG sequence object" jtag sequence} seq]} { fail "jtag sequence: $seq" }
    set samples {}
    try {
        # 1) IDCODE with the public instruction: proves the TAP, the IR bit order and the chain handling
        hw JTAG "IR = IDCODE" $seq irshift -state IDLE -integer $n [format 0x%03X $::bu::reg::IR_IDCODE]
        hw JTAG "read 32 data bits" $seq drshift -state IDLE -capture -tdi 0 32
        if {[catch {hw JTAG "run" $seq run -bits} r]} { fail "JTAG IDCODE read: $r" }
        set id [bits2int [lindex $r 0]]
        log "  JTAG IDCODE = [hex $id]"
        require [expr {($id & 0x0FFFFFFF) == $::bu::reg::IDCODE_LOW28}] "IDCODE belongs to the XCZU9EG (low 28 bits [hex $::bu::reg::IDCODE_LOW28])"
        hw JTAG "clear sequence" $seq clear
        # 2) SAMPLE
        hw JTAG "IR = SAMPLE (observe only)" $seq irshift -capture -state IDLE -integer $n [format 0x%03X $::bu::reg::IR_SAMPLE]
        hw JTAG "capture the $::bu::reg::BSR_LEN-bit boundary register" $seq drshift -capture -state IDLE -tdi 0 $::bu::reg::BSR_LEN
        set t0 [now_us]
        set first 1
        while {[now_us] - $t0 < $dur_ms * 1000} {
            set ta [now_us]
            if {$first} {
                set code [catch {hw JTAG "run = one pin sample (repeated for $dur_ms ms)" $seq run -bits} r]
            } else {
                set code [catch {hwq $seq run -bits} r]
            }
            if {$code} { fail "JTAG SAMPLE: $r" }
            set tb [now_us]
            lassign $r irb dr
            if {[string length $irb] != $n || [string length $dr] != $::bu::reg::BSR_LEN} {
                fail "unexpected capture lengths [string length $irb] / [string length $dr]"
            }
            if {$first} {
                log "  IR capture bits (bit 0 first) = $irb"
                require [expr {[string range $irb 0 1] eq "10"}] "IR capture ends in 01 (IEEE 1149.1)"
                # The configured ZCU102 returned bit 11 clear through this TAP even when
                # fpga -config-status reported DONE and EOS. Use check_config for these
                # flags and the sampled LEDs for the receiver clock and reset.
                set first 0
            }
            set o "" ; set in "" ; set c ""
            foreach i $::bu::reg::LED_OUT j $::bu::reg::LED_IN k $::bu::reg::LED_CTRL {
                append o [string index $dr $i]
                append in [string index $dr $j]
                append c [string index $dr $k]
            }
            lappend samples [list [expr {($ta + $tb) / 2}] $o $in $c]
            nsleep 15
        }
    } finally {
        catch {
            hw JTAG "clear sequence" $seq clear
            hw JTAG "IR = BYPASS" $seq irshift -state IDLE -integer $n [format 0x%03X $::bu::reg::IR_BYPASS]
            hw JTAG "run" $seq run
            hw JTAG "delete sequence" $seq delete
        }
    }
    return $samples
}

# LED0 must toggle every HB_HALF_S seconds (+-4 %, each interval 0.60..0.74 s) and the listed LEDs must read
# 0 in every sample. Judged on the output capture cells and, only if those fail, on the pad (input) cells.
# The tri-state control cells are recorded but are no criterion: the BSDL design warning (BSDL:3949-3951) says
# they are not captured properly for pins configured as non-tristatable outputs, which is what led_8bits are.
proc ::bu::bscan_analyse {samples dur_ms zero_leds tag} {
    set n [llength $samples]
    set csv [open [file join $::bu::rundir bscan_$tag.csv] w]
    puts $csv "t_us,led_out_0to7,led_in_0to7,led_tristate_0to7"
    set prev_t "" ; set max_gap 0 ; set ctrl_set 0 ; set differ 0
    foreach s $samples {
        lassign $s t o in c
        puts $csv "$t,$o,$in,$c"
        if {$c ne "00000000"} { incr ctrl_set }
        if {$o ne $in} { incr differ }
        if {$prev_t ne "" && $t - $prev_t > $max_gap} { set max_gap [expr {$t - $prev_t}] }
        set prev_t $t
    }
    close $csv
    set why {}
    if {$n < 50} { lappend why "only $n samples" }
    if {$max_gap > 200000} { lappend why "largest sample gap [expr {$max_gap / 1000}] ms" }
    set src "output cells"
    set j [bscan_judge $samples 1 $dur_ms $zero_leds]
    if {[llength [dict get $j why]]} {
        set alt [bscan_judge $samples 2 $dur_ms $zero_leds]
        if {[llength [dict get $alt why]] == 0} { set j $alt ; set src "pad (input) cells" }
    }
    set why [concat $why [dict get $j why]]
    set half [dict get $j half]
    set ne [dict get $j edges]
    set mhz [expr {$half > 0 ? 67.108864 / $half : 0.0}]
    log [format "  boundary scan: %d samples, max gap %d ms; %s: %d LED0 edges, half period %.4f s -> bridge clock %.2f MHz" \
             $n [expr {$max_gap / 1000}] $src $ne $half $mhz]
    log "  boundary scan: output and pad cells differ in $differ samples; tri-state cells non-zero in $ctrl_set (recorded only)"
    set ok [expr {[llength $why] == 0}]
    if {!$ok} { log "  boundary scan verdict: FAIL ([join $why {; }])" } else { log "  boundary scan verdict: heartbeat OK" }
    return [dict create ok $ok reason [join $why "; "] half $half mhz $mhz edges $ne samples $n source $src]
}
# one source of LED values (column of the sample list): reasons for rejection, half period, edge count
proc ::bu::bscan_judge {samples col dur_ms zero_leds} {
    set nonzero {} ; set edges {} ; set prev_t "" ; set prev_v ""
    foreach s $samples {
        set t [lindex $s 0]
        set bits [lindex $s $col]
        foreach k $zero_leds { if {[string index $bits $k] ne "0"} { dict set nonzero $k 1 } }
        set v [string index $bits 0]
        if {$prev_t ne "" && $v ne $prev_v} { lappend edges [expr {($t + $prev_t) / 2.0}] }
        set prev_t $t ; set prev_v $v
    }
    set why {}
    if {[dict size $nonzero]} { lappend why "LED(s) [dict keys $nonzero] not 0" }
    set ne [llength $edges]
    set need [expr {max(3, int($dur_ms / 1000.0 / $::bu::reg::HB_HALF_S) - 1)}]
    set half 0.0
    if {$ne < $need} {
        lappend why "LED0 heartbeat: $ne edges, at least $need expected"
    } else {
        set bad 0
        for {set i 1} {$i < $ne} {incr i} {
            set d [expr {([lindex $edges $i] - [lindex $edges [expr {$i - 1}]]) / 1.0e6}]
            if {$d < 0.60 || $d > 0.74} { incr bad }
        }
        set half [expr {([lindex $edges end] - [lindex $edges 0]) / ($ne - 1) / 1.0e6}]
        if {$bad} { lappend why "$bad heartbeat intervals outside 0.60..0.74 s" }
        if {$half < 0.96 * $::bu::reg::HB_HALF_S || $half > 1.04 * $::bu::reg::HB_HALF_S} {
            lappend why [format "heartbeat half period %.4f s, expected %.4f s +-4%%" $half $::bu::reg::HB_HALF_S]
        }
    }
    return [dict create why $why half $half edges $ne]
}
