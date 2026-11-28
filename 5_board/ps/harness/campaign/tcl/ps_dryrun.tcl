# ps_dryrun.tcl -- offline dry run of the whole campaign flow: every hardware command and address is checked
# against the whitelist and logged; NOTHING is sent to xsdb.  Runs under plain tclsh (Tcl 8.6, also Python's
# tkinter.Tcl) or xsdb; connect/mrd/mwr/targets/fpga/rst/con are never called in this mode.
#
# usage: ps_dryrun.tcl <outdir> -smoke F -sanity F -csi F -per F -afs F
#                      ?-afm F? ?-mixbit F -mixsha H -mixsanity F -mixcsi F -afsmix F -afmmix F?
# Outputs in <outdir>: dryrun.log, dryrun_trace.log, address_listing.csv, hw_commands.txt,
#   psu_init_accesses.txt, whitelist_battery.csv, constants.csv, dryrun_result.json, one run directory per job.

set ::DRYDIR [file dirname [file normalize [info script]]]
if {![llength [info commands ::camp::run_job]]} {
    set ::dry_saved_argv [expr {[info exists ::argv] ? $::argv : ""}]
    set ::argv {}
    source [file join $::DRYDIR ps_session.tcl]
    set ::argv $::dry_saved_argv
}

proc ::camp::dryrun {args} {
    variable CFG
    set outdir [file normalize [lindex $args 0]]
    array set o [lrange $args 1 end]
    ::pssafe::set_dry 1
    ::pssafe::sim_reset
    file mkdir $outdir
    ::psc::open_log [file join $outdir dryrun.log]
    ::pssafe::open_trace [file join $outdir dryrun_trace.log]
    ::psc::dump_constants [file join $outdir constants.csv]
    set results {}
    ::psboard::connect [dict get $CFG url]
    ::psboard::select_psu
    ::psboard::load_psu_init [dict get $CFG psu_init]
    if {[info exists o(-mixsha)]} { ::camp::approve_mixed_bitstream $o(-mixsha) "dry run only, no hardware" }
    # first programming, release and clock check (phase 5)
    ::camp::program_g3 "dry run: no hardware attached"
    ::psboard::led_confirm "dry run: no hardware, no LED observed"
    ::psboard::release_check
    lappend results clock_check [::psboard::clock_check [file join $outdir clock_check]]
    # phase 6 smoke
    if {[info exists o(-smoke)]} { lappend results phase6 [::camp::phase6_smoke $o(-smoke) $o(-sanity) [file join $outdir phase6]] }
    # phase 7 power + PER
    if {[info exists o(-per)]} {
        ::camp::phase7_start [file join $outdir phase7] "dry run"
        ::psboard::led_confirm "dry run: no hardware, no LED observed"
        lappend results phase7 [::camp::phase7_run $o(-per) [file join $outdir phase7]]
    }
    # phase 8 CSI (re-program)
    if {[info exists o(-csi)]} {
        ::camp::program_g3 "dry run"
        ::psboard::led_confirm "dry run: no hardware, no LED observed"
        lappend results phase8 [::camp::phase8_csi $o(-csi) $o(-sanity) [file join $outdir phase8]]
    }
    # phase 9 A-F stages
    foreach {key sanitykey sha} [list -afs -sanity $::psc::C(G3_BIT_SHA) -afm -sanity $::psc::C(G3_BIT_SHA) \
                                      -afsmix -mixsanity mix -afmmix -mixsanity mix] {
        if {![info exists o($key)]} continue
        if {$sha eq "mix"} {
            ::psboard::program $o(-mixbit) $o(-mixsha) "dry run"
        } else {
            ::camp::program_g3 "dry run"
        }
        ::psboard::led_confirm "dry run: no hardware, no LED observed"
        lappend results phase9$key [::camp::phase9_run $o($sanitykey) $o($key) [file join $outdir "phase9$key"]]
    }
    if {[info exists o(-mixcsi)]} {
        ::psboard::program $o(-mixbit) $o(-mixsha) "dry run"
        ::psboard::led_confirm "dry run: no hardware, no LED observed"
        lappend results mixed_csi [::camp::mixed_csi $o(-mixcsi) $o(-mixsanity) [file join $outdir mixed_csi]]
    }
    set npsu [llength $::psboard::PSU_ACCESSES]
    ::psc::write_text [file join $outdir psu_init_accesses.txt] "[join $::psboard::PSU_ACCESSES \n]\n"
    set nkeys [::pssafe::write_audit [file join $outdir address_listing.csv]]
    ::pssafe::write_hwlog [file join $outdir hw_commands.txt]
    # whitelist battery: every address outside the listed set must be refused
    set bat [::camp::whitelist_battery [file join $outdir whitelist_battery.csv]]
    # a refused access through the guarded path must lock the harness before any command
    set before $::pssafe::NACCESS
    set code [catch {::pssafe::rd 0xA0030000 1 dry_reject_probe} msg]
    set guard_ok [expr {$code == 1 && $::pssafe::ABORTED && $::pssafe::NACCESS == $before}]
    set code2 [catch {::pssafe::rd $::psc::C(PS_BOOT_MODE_USER) 1 after_abort} msg2]
    set locked_ok [expr {$code2 == 1 && [string match "PSABORT*" $msg2]}]
    ::pssafe::clear_abort "dry run: guard test finished, no hardware was accessed"
    set status [expr {[dict get $bat failures] == 0 && $guard_ok && $locked_ok ? "PASS" : "FAIL"}]
    set doc [::psjson::jobj schema tcas1_psboard.dryrun/1 status $status accesses $::pssafe::NACCESS \
        distinct_access_keys $nkeys hw_commands [llength $::pssafe::HWLOG] psu_init_accesses $npsu \
        battery_cases [dict get $bat cases] battery_failures [dict get $bat failures] guard_locks $guard_ok \
        locked_after_reject $locked_ok results [::psjson::jstr $results]]
    ::psc::write_text [file join $outdir dryrun_result.json] "[::psjson::write $doc]\n" lf
    ::psc::log "dry run $status: $::pssafe::NACCESS accesses, $nkeys distinct, battery [dict get $bat cases] cases / [dict get $bat failures] failures"
    ::pssafe::close_trace
    ::psc::close_log
    return $status
}

# each case: expected(1 allow, 0 refuse) dir address words values scope
proc ::camp::whitelist_battery {path} {
    upvar #0 ::psc::C C
    set br $C(BR_BASE)
    set d $C(DMA_BASE)
    set rx $C(RX_BASE)
    set cases {}
    # allowed
    foreach off {0x00 0x04 0x08 0x0C 0x10 0x14 0x48 0x7C} { lappend cases [list 1 r [expr {$rx + $off}] 1 {} base] }
    foreach off {0x00 0x04 0x08 0x18 0x1C 0x24 0x28 0x2C 0x30 0x34 0x38 0x3C} { lappend cases [list 1 r [expr {$br + $off}] 1 {} base] }
    foreach off {0x00 0x04 0x18 0x1C 0x28 0x30 0x34 0x48 0x4C 0x58} { lappend cases [list 1 r [expr {$d + $off}] 1 {} base] }
    lappend cases [list 1 w [expr {$br + 0x00}] 1 1 base] [list 1 w [expr {$br + 0x00}] 1 2 base] \
        [list 1 w [expr {$br + 0x18}] 1 0xBE base] [list 1 w [expr {$br + 0x1C}] 1 20000 base] \
        [list 1 w [expr {$d + 0x18}] 1 $C(IQ_BASE) base] [list 1 w [expr {$d + 0x48}] 1 $C(REC_BASE) base] \
        [list 1 w [expr {$d + 0x28}] 1 84000 base] [list 1 w [expr {$d + 0x58}] 1 262144 base] \
        [list 1 r [expr {$br + 0x24}] 7 {} base] [list 1 w $C(IQ_BASE) 21000 {} base] [list 1 r $C(REC_BASE) 5402 {} base] \
        [list 1 r $C(PWR_LOG_BASE) 6 {} base] [list 1 r $C(PWR_LOG_BASE) 1080008 {} base] \
        [list 1 r $C(PS_BOOT_MODE_USER) 1 {} base] [list 1 r $C(PS_AFI_FS) 1 {} base] \
        [list 1 w $C(PS_MIO14) 1 0x40 power] [list 1 w $C(PS_I2C0_REF) 1 0x01010F00 power] \
        [list 1 w $C(OCM_APP_BASE) 1408 {} power] [list 1 w $C(PWR_LOG_BASE) 8 {0 0 0 0 0 0 0 0} power]
    foreach reg {PS_PWR_STATE PS_AIB_REQ PS_AIB_ACK PS_RST_LPD_IOU2 PS_REQ_ISO_STAT PS_ATB_ERR_ISR PS_ATB_CMD_STORE
                 PS_ATB_RESP_EN PS_ATB_RESP_TYPE PS_ATB_PRESCALE PS_DDRPHY_PGSR0} {
        lappend cases [list 1 r $C($reg) 1 {} base]
    }
    lappend cases [list 1 w $C(PS_REQ_ISO_INT_EN) 1 4 iso] [list 1 w $C(PS_REQ_ISO_TRIG) 1 4 iso] \
        [list 1 w $C(PS_ATB_ERR_ISR) 1 2 atb] [list 1 w $C(PS_ATB_RESP_EN) 1 2 atb] [list 1 w $C(PS_ATB_RESP_EN) 1 0 atb] \
        [list 1 w $C(PS_ATB_CMD_STORE) 1 7 atb] [list 1 w $C(PS_ATB_RESP_TYPE) 1 7 atb] \
        [list 1 w $C(PS_ATB_PRESCALE) 1 0x10100 atb] [list 1 w $C(PS_ATB_PRESCALE) 1 0x1FFFF atb] \
        [list 1 w $C(PS_GPIO5_DATA) 1 0 plreset]
    lappend cases [list 0 w $C(PS_GPIO5_DIRM) 1 0 plreset] [list 0 w $C(PS_GPIO5_OEN) 1 0 plreset] \
        [list 0 w $C(PS_GPIO5_DATA) 1 0 atb]
    lappend cases [list 0 w $C(PS_REQ_ISO_INT_EN) 1 4 base] [list 0 w $C(PS_REQ_ISO_TRIG) 1 4 base] \
        [list 0 w $C(PS_REQ_ISO_TRIG) 1 0x00800000 iso] [list 0 w $C(PS_REQ_ISO_INT_EN) 1 0xFFFFFFFF iso] \
        [list 0 r $C(PS_REQ_ISO_TRIG) 1 {} iso] [list 0 w $C(PS_REQ_ISO_STAT) 1 4 iso] \
        [list 0 w $C(PS_ATB_RESP_EN) 1 2 base] [list 0 w $C(PS_ATB_RESP_EN) 1 8 atb] [list 0 w $C(PS_ATB_ERR_ISR) 1 7 atb] \
        [list 0 w $C(PS_ATB_PRESCALE) 1 0x20000 atb] [list 0 w $C(PS_PWR_STATE) 1 0 iso] [list 0 w $C(PS_AIB_REQ) 1 0 atb] \
        [list 0 w $C(PS_RST_LPD_IOU2) 1 0 power] [list 0 w 0xFD616004 1 0 atb] [list 0 w 0xFFD80120 1 4 iso]
    # refused
    foreach a [list 0xA0030000 0xA0040000 0xA0000018 0xA0000044 0xA000004C 0xA0000080 0xA001000C 0xA0010010 \
                    0xA0010014 0xA0010020 0xA0010040 0xA0020008 0xA0020010 0xA002002C 0xA0020038 0xA002003C \
                    0xA0020050 0xA002005C 0xB0000000 0x80000000 0x00000000 0x5FFFFFFC 0x61100000 0x62000000 \
                    0x70000000 0x7FFFF000 0xFF5E0204 0xFF5E0000 0xFD1A0104 0xFF0A002C 0xFFD80118 0xFFD80120 \
                    0xFFCA0010 0xFD070000 0xFFFEA000 0xFFFF0000] {
        lappend cases [list 0 r $a 1 {} base]
        lappend cases [list 0 w $a 1 0 base]
    }
    lappend cases [list 0 r 0xA0010002 1 {} base] [list 0 r 0xA0010038 3 {} base] [list 0 r 0x610FFFFC 2 {} base] \
        [list 1 r 0x60FFFFFC 2 {} base] \
        [list 0 w [expr {$br + 0x00}] 1 3 base] [list 0 w [expr {$br + 0x08}] 1 4 base] [list 0 w [expr {$br + 0x04}] 1 0 base] \
        [list 0 w [expr {$br + 0x18}] 1 0xFF base] [list 0 w [expr {$br + 0x1C}] 1 100 base] \
        [list 0 w [expr {$rx + 0x04}] 1 0 base] [list 0 w [expr {$rx + 0x7C}] 1 0 base] \
        [list 0 w [expr {$d + 0x00}] 1 0x2 base] [list 0 w [expr {$d + 0x18}] 1 0x00000000 base] \
        [list 0 w [expr {$d + 0x18}] 1 $C(REC_BASE) base] [list 0 w [expr {$d + 0x48}] 1 $C(IQ_BASE) base] \
        [list 0 w [expr {$d + 0x48}] 1 0x01000000 base] [list 0 w [expr {$d + 0x4C}] 1 1 base] \
        [list 0 w [expr {$d + 0x28}] 1 0x02000000 base] [list 0 w [expr {$d + 0x58}] 1 0x00200000 base] \
        [list 0 w [expr {$d + 0x58}] 1 12 base] [list 0 w [expr {$br + 0x24}] 7 {} base] \
        [list 0 w $C(PWR_LOG_BASE) 8 {0 0 0 0 0 0 0 0} base] [list 0 w $C(PWR_LOG_BASE) 1 1 power] \
        [list 0 w $C(PWR_LOG_BASE) 9 {0 0 0 0 0 0 0 0 0} power] [list 0 w $C(PS_MIO14) 1 0x00 power] \
        [list 0 w $C(PS_MIO14) 1 0x40 base] [list 0 w $C(OCM_APP_BASE) 1409 {} power] [list 0 w $C(OCM_APP_BASE) 1 0 base] \
        [list 0 w $C(PS_GPIO5_DATA) 1 0x80000000 base] [list 0 w $C(PS_AFI_FS) 1 0 power] \
        [list 0 w $C(PS_REQ_PWRUP_STAT) 1 0 power] [list 0 r 0x100000000 1 {} base] [list 0 r 0x400000000 1 {} base]
    set out [list "expected,access,address,words,values,scope,result,reason"]
    set fails 0
    foreach c $cases {
        lassign $c exp dir addr n vals scope
        set a [expr {$addr}]
        set v {}
        foreach x $vals { lappend v [expr {$x}] }
        if {$scope ne "base"} {
            set why [::pssafe::with_scope $scope { ::pssafe::check $dir $a $n $v }]
        } else {
            set why [::pssafe::check $dir $a $n $v]
        }
        set allowed [expr {$why eq ""}]
        if {$allowed != $exp} { incr fails }
        lappend out [::psc::csv_line [list $exp $dir [format 0x%llX $a] $n $vals $scope \
            [expr {$allowed == $exp ? "ok" : "UNEXPECTED"}] $why]]
    }
    ::psc::write_text $path "[join $out \n]\n"
    return [dict create cases [llength $cases] failures $fails]
}

set ::dry_args [expr {[info exists ::argv] ? $::argv : ""}]
if {[llength $::dry_args] && [file normalize [lindex $::dry_args 0]] eq [file normalize [info script]]} {
    set ::dry_args [lrange $::dry_args 1 end]
}
if {[llength $::dry_args] >= 3 && [string match "-*" [lindex $::dry_args 1]]} {
    set ::dry_status [::camp::dryrun {*}$::dry_args]
    puts "DRYRUN $::dry_status"
}
