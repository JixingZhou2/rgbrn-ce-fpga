# ps_power.tcl -- INA226 logger of sc_power_20261124 on Cortex-A53 #0 alongside route B (PLAN H7, phase 7).
# Requires ps_common.tcl, ps_safety.tcl, ps_board.tcl.
#
# Start = the route of sc_power_20261124/sc_ocm_boot2.xsdb that worked on 2026-11-25 (route B of the plan):
#   stop core 0 (it is already halted in route B), force I2C0 pins and reference clock, write the unchanged
#   logger image app_ocm.bin into OCM at 0xFFFC0000, processor reset of core 0 only, run.
# Differences from sc_ocm_boot2.xsdb (all added checks):
#   * the three I2C0 registers are read-modify-written with the g3 psu_init masks and values
#   * the whole image is read back and compared before the reset
#   * the log header is zeroed first, so an old "POWR" header cannot pass as a running logger
#   * after "rst -processor -stop" the PC is checked; if it is not 0xFFFC0000 it is set explicitly,
#     and "con" is issued only when PC reads back 0xFFFC0000
#   * cores 1-3 are never resumed; after the start, core 0 is never stopped: all later accesses use PSU
# Consequence: OCM (including the Linux firmware region) is overwritten, so Linux can never be resumed
# afterwards.  That matches route B ("never resume Linux").

namespace eval ::pspow {
    variable ACTIVE 0          ;# the logger runs on A53 #0 (preconditions then expect core 0 running)
    variable SAMPLING 0        ;# take a header sample before and after every batch (phase 7)
    variable DIR ""
    variable LAST [dict create]
    variable INVALID {}
    variable HEADER_FIELDS {magic version count errors nrails status}
}

proc ::pspow::header {{tag pwr_header}} {
    variable HEADER_FIELDS
    set v [::pssafe::rd $::psc::C(PWR_LOG_BASE) 6 $tag]
    set d [dict create]
    foreach n $HEADER_FIELDS x $v { dict set d $n $x }
    return $d
}

proc ::pspow::parse_pc {text} {
    if {[regexp -nocase {\mpc\s*:\s*(?:0x)?([0-9a-f]+)} $text -> h]} { return [expr {"0x$h" + 0}] }
    return -1
}

proc ::pspow::start {dir appbin} {
    variable ACTIVE
    variable DIR
    variable INVALID
    variable LAST
    upvar #0 ::psc::C C
    ::pssafe::check_abort
    ::pssafe::require_no_blockers "power logger start"
    if {$ACTIVE} { error "power logger already started in this session" }
    if {![file isfile $appbin]} { error "logger image missing: $appbin" }
    set sha [::psc::sha256 $appbin]
    if {$sha ne $C(APP_BIN_SHA)} { error "logger image SHA-256 $sha != $C(APP_BIN_SHA)" }
    if {[file size $appbin] != $C(OCM_APP_SIZE)} { error "logger image size [file size $appbin]" }
    file mkdir $dir
    set DIR [file normalize $dir]
    set st [::psboard::a53_states [::psboard::target_props]]
    foreach n {0 1 2 3} {
        if {![::psboard::core_halted $st $n]} {
            ::pssafe::fail "A53 #$n is running or not halted before the logger start (route B: all cores halted): [::psboard::core_state $st $n]"
        }
    }
    ::psboard::select_psu
    ::psc::log "power logger start: image $appbin (sha256 $sha)"
    # zero the old header through the PSU target
    ::pssafe::with_scope power {
        ::pssafe::wrn $C(PWR_LOG_BASE) {0 0 0 0 0 0 0 0} pwr_header_clear
    }
    ::psboard::select "Cortex-A53 #0*"
    ::pssafe::hw "stop (A53 #0; already halted in route B)" {stop} "lready stopped"
    set words [::psboard::words_of [::psc::read_bin $appbin]]
    ::pssafe::with_scope power {
        foreach {reg mask val} [list $C(PS_MIO14) $C(PS_MIO_MASK) $C(PS_MIO_VAL) \
                                     $C(PS_MIO15) $C(PS_MIO_MASK) $C(PS_MIO_VAL) \
                                     $C(PS_I2C0_REF) $C(PS_I2C0_REF_MASK) $C(PS_I2C0_REF_VAL)] {
            set old [lindex [::pssafe::rd_pa $reg 1 i2c0_read] 0]
            set new [expr {($old & ~$mask & 0xFFFFFFFF) | ($val & $mask)}]
            ::psc::log [format "  I2C0 %s: 0x%08X -> 0x%08X" [::psc::xaddr $reg] $old $new]
            ::pssafe::wr_pa $reg [list $new] i2c0_force
            set back [lindex [::pssafe::rd_pa $reg 1 i2c0_verify] 0]
            if {($back & $mask) != ($val & $mask)} { ::pssafe::fail [format "I2C0 register %s reads 0x%08X" [::psc::xaddr $reg] $back] }
        }
        set total [llength $words]
        for {set i 0} {$i < $total} {incr i 128} {
            set chunk [lrange $words $i [expr {$i + 127}]]
            ::pssafe::wr_pa [expr {$C(OCM_APP_BASE) + 4 * $i}] $chunk ocm_image
        }
        for {set i 0} {$i < $total} {incr i 128} {
            set chunk [lrange $words $i [expr {$i + 127}]]
            set back [::pssafe::rd_pa [expr {$C(OCM_APP_BASE) + 4 * $i}] [llength $chunk] ocm_verify]
            foreach x $chunk y $back {
                if {$x != $y} { ::pssafe::fail [format "OCM image verify failed near word %d" $i] }
            }
        }
    }
    ::psc::log "OCM image written and verified ([llength $words] words)"
    ::pssafe::hw "rst -processor -stop -clear-registers (A53 #0 only)" {rst -processor -stop -clear-registers}
    ::psboard::sleep 100
    set pctext [::pssafe::hw "rrd pc" {rrd pc}]
    set pc [::pspow::parse_pc $pctext]
    ::psc::log "PC after reset: [string trim $pctext]"
    if {$pc != $C(OCM_APP_BASE)} {
        ::psc::log "PC is not the logger entry; setting it explicitly"
        ::pssafe::hw "rwr pc [::psc::xaddr $C(OCM_APP_BASE)]" [list rwr pc [::psc::xaddr $C(OCM_APP_BASE)]]
        set pc [::pspow::parse_pc [::pssafe::hw "rrd pc" {rrd pc}]]
    }
    if {$pc != $C(OCM_APP_BASE)} { ::pssafe::fail "A53 #0 PC $pc is not the logger entry: con not issued" }
    ::pssafe::hw "con (A53 #0: the logger)" {con}
    ::psboard::sleep 1000
    ::psboard::select_psu
    set h1 [::pspow::header pwr_start1]
    ::psboard::sleep 1500
    set h2 [::pspow::header pwr_start2]
    ::psc::log "logger header: $h1 -> $h2"
    foreach h [list $h1 $h2] {
        if {[dict get $h magic] != $C(PWR_MAGIC) || [dict get $h version] != $C(PWR_VERSION) || [dict get $h nrails] != $C(PWR_NRAILS)} {
            if {!$::pssafe::DRY} { ::pssafe::fail "logger header invalid: $h" }
        }
        if {[dict get $h status] != $C(PWR_ST_CONF) && !$::pssafe::DRY} { ::pssafe::fail "logger status [dict get $h status] (want 2 = configured)" }
        if {[dict get $h errors] != 0 && !$::pssafe::DRY} { ::pssafe::fail "logger reports [dict get $h errors] I2C errors at start" }
    }
    if {[dict get $h2 count] <= [dict get $h1 count] && !$::pssafe::DRY} { ::pssafe::fail "logger sample count not rising: [dict get $h1 count] -> [dict get $h2 count]" }
    set ACTIVE 1
    variable SAMPLING
    set SAMPLING 1
    set INVALID {}
    set LAST [dict create]
    ::pspow::mark logger_started
    return $h2
}

# a new session while the logger of an earlier session still runs on A53 #0: verify it, then expect it
proc ::pspow::adopt {dir} {
    variable ACTIVE
    variable DIR
    variable SAMPLING
    upvar #0 ::psc::C C
    ::pssafe::check_abort
    set st [::psboard::a53_states [::psboard::target_props]]
    if {![::psboard::core_running $st 0]} { error "adopt: A53 #0 is not running" }
    foreach n {1 2 3} {
        if {![::psboard::core_halted $st $n]} { ::pssafe::fail "A53 #$n running or not halted (route B: never resume Linux)" }
    }
    ::psboard::select_psu
    set h1 [::pspow::header pwr_adopt1]
    ::psboard::sleep 1500
    set h2 [::pspow::header pwr_adopt2]
    if {!$::pssafe::DRY && ([dict get $h2 magic] != $C(PWR_MAGIC) || [dict get $h2 errors] != 0
        || ([dict get $h2 status] != $C(PWR_ST_FULL) && [dict get $h2 count] <= [dict get $h1 count]))} {
        error "adopt: no healthy logger (header $h1 -> $h2)"
    }
    file mkdir $dir
    set DIR [file normalize $dir]
    set ACTIVE 1
    set SAMPLING 0
    ::psc::log "power logger adopted: $h2"
    return $h2
}

proc ::pspow::stop_sampling {} {
    variable SAMPLING
    set SAMPLING 0
}

# append one header sample to power_marks.csv
proc ::pspow::mark {tag {case_id ""}} {
    variable ACTIVE
    variable DIR
    variable LAST
    variable INVALID
    upvar #0 ::psc::C C
    if {!$ACTIVE} { error "power logger not active" }
    set h [::pspow::header pwr_mark]
    set now [clock milliseconds]
    set path [file join $DIR power_marks.csv]
    if {![file exists $path]} {
        ::psc::append_line $path "tag,case_id,host_ms,iso,count,errors,status,magic,version,nrails"
    }
    ::psc::append_line $path [::psc::csv_line [list $tag $case_id $now [::psc::iso $now] [dict get $h count] \
        [dict get $h errors] [dict get $h status] [dict get $h magic] [dict get $h version] [dict get $h nrails]]]
    if {!$::pssafe::DRY} {
        set bad {}
        if {[dict get $h magic] != $C(PWR_MAGIC)} { lappend bad "magic [dict get $h magic]" }
        if {[dict get $h errors] != 0} { lappend bad "errors [dict get $h errors]" }
        if {[dict get $h status] == $C(PWR_ST_FULL)} { lappend bad "log full" }
        if {[dict size $LAST] && $now - [dict get $LAST ms] > 3000 && [dict get $h count] <= [dict get $LAST count]} {
            lappend bad "count stalled at [dict get $h count] for [expr {$now - [dict get $LAST ms]}] ms"
        }
        if {[llength $bad]} {
            lappend INVALID "$tag $case_id: [join $bad {; }]"
            ::psc::log "WARNING power logger ($tag $case_id): [join $bad {; }] -> power data of this run is suspect"
        }
        if {![dict size $LAST] || [dict get $h count] > [dict get $LAST count]} {
            set LAST [dict create ms $now count [dict get $h count]]
        }
    }
    return $h
}

# idle window with a header sample every 5 s (confirms the logger keeps running)
proc ::pspow::idle {seconds tag} {
    set t0 [clock milliseconds]
    ::psc::log "power idle window '$tag' for $seconds s"
    while {!$::pssafe::DRY && [clock milliseconds] - $t0 < $seconds * 1000} {
        set left [expr {$seconds * 1000 - ([clock milliseconds] - $t0)}]
        after [expr {$left > 5000 ? 5000 : $left}]
        ::pspow::mark "${tag}_sample"
    }
}

proc ::pspow::dump {path} {
    variable DIR
    variable INVALID
    upvar #0 ::psc::C C
    ::psboard::select_psu
    set h [::pspow::header pwr_dump_hdr]
    set cnt [dict get $h count]
    if {$cnt > $C(PWR_LOG_MAX)} { set cnt $C(PWR_LOG_MAX) }
    set nwords [expr {($C(PWR_HDR_BYTES) + $cnt * $C(PWR_SMP_BYTES) + 3) / 4}]
    ::pssafe::rd_bin $C(PWR_LOG_BASE) $nwords $path pwr_dump
    ::pspow::mark dump
    set doc [::psjson::jobj schema tcas1_psboard.power_dump/1 time [::psjson::jstr [::psc::iso]] file [::psjson::jstr $path] \
        count $cnt words $nwords header [::psjson::jstr $h] invalid [::psjson::jarr {*}[lmap x $INVALID {::psjson::jstr $x}]] \
        sha256 [::psjson::jstr [::psc::sha256 $path]]]
    ::psc::write_text "[file rootname $path]_dump.json" "[::psjson::write $doc]\n" lf
    ::psc::log "power log dumped: $cnt samples -> $path"
    return $cnt
}
