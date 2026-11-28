# =============================================================================
# smoke_check.tcl -- self-test of the PS-free JTAG-to-AXI infrastructure on the
#                    'smoke' bitstream (clk_wiz + jtag_axi + SmartConnect +
#                    AXI BRAM IQ/REC + psfree_reset/psfree_status, no PS).
#
# Layout expected (see build_zcu102_jtag.tcl -variant smoke):
#   IQ  BRAM 32-bit @ 0x00000000 (256 KB, 32-bit words, little endian)
#   REC BRAM 64-bit @ 0x00040000 (256 KB; a 64-bit record R at A = word
#                    A[31:0] then word A+4[63:32])
#   psfree_status   @ 0x00080000 (+0x00 lock/reset bits, +0x04 100 MHz counter,
#                    +0x08 CE counter, +0x0C scratch, +0x10 write counter,
#                    +0x3C ID = 0x50534652)
#
# Usage (batch Vivado):
#   vivado -mode batch -nolog -nojournal -notrace -source smoke_check.tcl \
#          -tclargs -bit <bit> -ltx <ltx> -outdir <dir> -name <name> \
#                   [-status-base 0x00080000] [-iq-base 0x00000000]
#                   [-rec-base 0x00040000] [-no-program 1] [-dry 1]
#                   [-url localhost:3121] [-cable <serial>]
#                   [-device xczu9*] [-max-beats 256]
#
# Prints "CHECK <id> PASS|FAIL ..." per check, one RESULT_JSON line, and
# exits 0 only if every check passed.  -dry 1 runs the pure-Tcl self test and
# prints the planned hardware checks without touching the board.
# =============================================================================
set ::SMOKE_HERE [file dirname [file normalize [info script]]]
source [file join $::SMOKE_HERE hwaxi_lib.tcl]

namespace eval ::smoke {
    variable fails 0
    variable count 0
}

proc ::smoke::check {id plan body {run_in_dry 0}} {
    variable fails
    variable count
    incr count
    if {$::hwaxi::state(DRY) && !$run_in_dry} {
        ::hwaxi::log "CHECK $id DRY-RUN (planned): $plan"
        puts "CHECK $id DRY-RUN: $plan"
        ::hwaxi::result_check $id DRY_RUN "planned, not executed: $plan"
        return 1
    }
    set t0 [clock milliseconds]
    if {[catch {uplevel 1 $body} msg]} {
        incr fails
        set msg [string map [list "\n" " "] $msg]
        ::hwaxi::log "CHECK $id FAIL: $msg"
        puts "CHECK $id FAIL: $msg"
        ::hwaxi::result_check $id FAIL [string range $msg 0 900]
        return 0
    }
    set dt [expr {[clock milliseconds] - $t0}]
    set msg [string map [list "\n" " "] $msg]
    ::hwaxi::log "CHECK $id PASS ($dt ms): $msg"
    puts "CHECK $id PASS: $msg"
    ::hwaxi::result_check $id PASS $msg
    return 1
}

proc ::smoke::iq_pattern {n} {
    set words {}
    for {set i 0} {$i < $n} {incr i} {
        lappend words [expr {(0xA5000000 + ($i * 2654435761)) & 0xFFFFFFFF}]
    }
    return $words
}

proc ::smoke::rec_lo_pattern {n} {
    set words {}
    for {set i 0} {$i < $n} {incr i} {
        lappend words [expr {(0x5A5A0000 + ($i * 2654435761)) & 0xFFFFFFFF}]
    }
    return $words
}

proc ::smoke::rec_hi_pattern {n} {
    set words {}
    for {set i 0} {$i < $n} {incr i} {
        lappend words [expr {(0xF0000000 | (($i * 16777619) & 0x00FFFFFF)) & 0xFFFFFFFF}]
    }
    return $words
}

# --- pure Tcl self test: runs even in -dry 1 --------------------------------
proc ::smoke::chk_tcl_selfcheck {} {
    # 1. JSON writer/parser round trip (used for case files and result files)
    set obj [::hwjson::jobj schema "hwaxi.case/1" name "dry test" count 3 \
        nested [::hwjson::jarr [::hwjson::jobj id a status PASS] [::hwjson::jobj id b status FAIL]]]
    set txt [::hwjson::write $obj]
    set back [::hwjson::parse $txt]
    if {[dict get $back schema] ne "hwaxi.case/1"} { error "json schema round trip failed" }
    if {[dict get $back name] ne "dry test"} { error "json string round trip failed" }
    if {[llength [dict get $back nested]] != 2} { error "json array round trip failed" }
    if {[dict get [lindex [dict get $back nested] 1] status] ne "FAIL"} { error "json nested object round trip failed" }
    # 2. 64-bit record formatting (16 hex digits per line, like sys_records.txt)
    set r1 [expr {0x0123456789ABCDEF}]
    set r2 [expr {0xFFFFFFFFFFFFFFFF}]
    if {[::hwaxi::hex64 $r1] ne "0123456789abcdef"} { error "64-bit hex format failed: [::hwaxi::hex64 $r1]" }
    if {[::hwaxi::hex64 $r2] ne "ffffffffffffffff"} { error "64-bit hex format failed: [::hwaxi::hex64 $r2]" }
    # 3. 32-bit half pairing: R = lo + hi*2^32
    set recs [::hwaxi::words_to_records [list 0x89ABCDEF 0x01234567 0x00000001 0x00000000]]
    if {[lindex $recs 0] != 0x0123456789ABCDEF} { error "record pairing failed: [::hwaxi::hex64 [lindex $recs 0]]" }
    if {[lindex $recs 1] != 1} { error "record pairing failed for small value" }
    # 4. hex helpers
    if {[::hwaxi::hex32 0xFFFFFFFF] ne "ffffffff"} { error "hex32 failed" }
    if {[::hwaxi::hex32 0x0000002A] ne "0000002a"} { error "hex32 padding failed" }
    if {[::hwaxi::to_int 0x00040000] != 262144} { error "to_int hex failed" }
    if {[::hwaxi::to_int 65536] != 65536} { error "to_int decimal failed" }
    # 5. word file reader (stimulus -> IQ word file path)
    set tmp [file join $::hwaxi::state(OUTDIR) "_smoke_selftest_words.hex"]
    set fh [open $tmp w]
    puts $fh "deadbeef"
    puts $fh "0000ffff"
    close $fh
    set got [::hwaxi::read_words_file $tmp]
    file delete -force $tmp
    if {$got ne [list [expr {0xdeadbeef}] [expr {0x0000ffff}]]} { error "read_words_file failed: $got" }
    return "json+64bit-format+record-pairing+hex+word-file self test ok"
}

# --- hardware checks -------------------------------------------------------
proc ::smoke::chk_status_id {base} {
    set addr [expr {$base + 0x3C}]
    set v [::hwaxi::read32 $addr]
    ::hwaxi::result_set status_id [::hwaxi::hex32 $v]
    if {$v != 0x50534652} {
        error [format "status ID mismatch at 0x%08x: got 0x%08x expected 0x50534652" $addr $v]
    }
    return [format "ID=0x%08x at 0x%08x" $v $addr]
}

proc ::smoke::chk_status_bits {base} {
    set addr [expr {$base + 0x00}]
    set v [::hwaxi::read32 $addr]
    ::hwaxi::result_set status_ctrl [::hwaxi::hex32 $v]
    ::hwaxi::result_set mmcm_locked [expr {($v >> 0) & 1}]
    ::hwaxi::result_set aresetn [expr {($v >> 1) & 1}]
    ::hwaxi::result_set ce_reset [expr {($v >> 2) & 1}]
    if {![expr {($v >> 0) & 1}]} { error [format "MMCM not locked at 0x%08x (value 0x%08x)" $addr $v] }
    if {![expr {($v >> 1) & 1}]} { error [format "AXI aresetn not released at 0x%08x (value 0x%08x)" $addr $v] }
    if {[expr {($v >> 2) & 1}]} { error [format "CE domain still in reset at 0x%08x (value 0x%08x)" $addr $v] }
    return [format "value=0x%08x locked=1 aresetn=1 ce_reset=0 ce_sync=0x%02x" $v [expr {($v >> 8) & 0xFF}]]
}

proc ::smoke::chk_scratch {base} {
    set addr [expr {$base + 0x0C}]
    set results {}
    foreach pat {0x00000000 0xFFFFFFFF 0xA5A5A5A5 0x5A5A5A5A 0x1234ABCD} {
        ::hwaxi::write32 $addr $pat
        set rd [::hwaxi::read32 $addr]
        if {$rd != $pat} {
            error [format "scratch readback mismatch at 0x%08x: wrote 0x%08x read 0x%08x" $addr $pat $rd]
        }
        lappend results [::hwaxi::hex32 $rd]
    }
    return "patterns [join $results {, }] read back correctly"
}

proc ::smoke::chk_iq_bram {base} {
    set n 512
    set pat [::smoke::iq_pattern $n]
    ::hwaxi::write_words $base $pat
    set rd [::hwaxi::read_words $base $n]
    if {[llength $rd] != $n} { error "IQ read returned [llength $rd] words, expected $n" }
    set bad 0
    set first_bad ""
    for {set i 0} {$i < $n} {incr i} {
        if {[lindex $rd $i] != [lindex $pat $i]} {
            if {$bad == 0} {
                set first_bad [format "word %d: wrote 0x%08x read 0x%08x" $i [lindex $pat $i] [lindex $rd $i]]
            }
            incr bad
        }
    }
    if {$bad} { error "IQ BRAM $bad/$n words mismatched; first: $first_bad" }
    ::hwaxi::result_set iq_words_checked $n
    return [format "%d words (%d bytes) written+read back OK at 0x%08x" $n [expr {4 * $n}] $base]
}

proc ::smoke::chk_rec_halves {base} {
    set n 128
    set lo [::smoke::rec_lo_pattern $n]
    set hi [::smoke::rec_hi_pattern $n]
    # low halves at A (stride 8), high halves at A+4 (stride 8): separate writes
    set bad 0
    set first_bad ""
    for {set i 0} {$i < $n} {incr i} {
        set a [expr {$base + 8 * $i}]
        ::hwaxi::write32 $a [lindex $lo $i]
        ::hwaxi::write32 [expr {$a + 4}] [lindex $hi $i]
    }
    for {set i 0} {$i < $n} {incr i} {
        set a [expr {$base + 8 * $i}]
        set rlo [::hwaxi::read32 $a]
        set rhi [::hwaxi::read32 [expr {$a + 4}]]
        if {$rlo != [lindex $lo $i] || $rhi != [lindex $hi $i]} {
            if {$bad == 0} {
                set first_bad [format "record %d at 0x%08x: wrote/read lo 0x%08x/0x%08x hi 0x%08x/0x%08x" \
                    $i $a [lindex $lo $i] $rlo [lindex $hi $i] $rhi]
            }
            incr bad
        }
    }
    if {$bad} { error "REC BRAM halves $bad/$n records mismatched; first: $first_bad" }
    ::hwaxi::result_set rec_records_halves_checked $n
    return [format "%d records (2 x 512 bytes) low@A / high@A+4 write+read OK at 0x%08x" $n $base]
}

proc ::smoke::chk_rec_pairs {base} {
    set n 256
    set lo [::smoke::rec_lo_pattern $n]
    set hi [::smoke::rec_hi_pattern $n]
    # sequential 32-bit word stream exactly like the DMA layout: A, A+4, A+8 ...
    set stream {}
    for {set i 0} {$i < $n} {incr i} {
        lappend stream [lindex $lo $i] [lindex $hi $i]
    }
    ::hwaxi::write_words $base $stream
    set back [::hwaxi::read_words $base [expr {2 * $n}]]
    if {[llength $back] != [expr {2 * $n}]} {
        error "record stream read returned [llength $back] words, expected [expr {2 * $n}]"
    }
    set recs [::hwaxi::words_to_records $back]
    set bad 0
    set first_bad ""
    for {set i 0} {$i < $n} {incr i} {
        set want [expr {[lindex $lo $i] + [lindex $hi $i] * 0x100000000}]
        if {[lindex $recs $i] != $want} {
            if {$bad == 0} {
                set first_bad [format "record %d: wrote 0x%s read 0x%s" $i [::hwaxi::hex64 $want] [::hwaxi::hex64 [lindex $recs $i]]]
            }
            incr bad
        }
    }
    if {$bad} { error "REC BRAM 64-bit pairs $bad/$n mismatched; first: $first_bad" }
    ::hwaxi::result_set rec_records_pairs_checked $n
    return [format "%d x 64-bit records (2 KB) written as 32-bit stream and paired back OK at 0x%08x" $n $base]
}

proc ::smoke::chk_sys_counter {base} {
    set addr [expr {$base + 0x04}]
    set a [::hwaxi::read32 $addr]
    ::hwaxi::sleep_ms 5
    set b [::hwaxi::read32 $addr]
    ::hwaxi::result_set sys_counter_first [::hwaxi::hex32 $a]
    ::hwaxi::result_set sys_counter_second [::hwaxi::hex32 $b]
    if {$b <= $a} {
        error [format "100 MHz AXI counter did not advance at 0x%08x: 0x%08x -> 0x%08x" $addr $a $b]
    }
    return [format "advanced 0x%08x -> 0x%08x (+%d in ~5 ms)" $a $b [expr {$b - $a}]]
}

proc ::smoke::chk_ce_counter {base} {
    set addr [expr {$base + 0x08}]
    set a [::hwaxi::read32 $addr]
    set b $a
    set moved 0
    for {set attempt 0} {$attempt < 6} {incr attempt} {
        ::hwaxi::sleep_ms 2
        set b [::hwaxi::read32 $addr]
        set lowa [expr {$a & 0xFFFF}]
        set lowb [expr {$b & 0xFFFF}]
        set toga [expr {($a >> 31) & 1}]
        set togb [expr {($b >> 31) & 1}]
        if {$lowa != $lowb || $toga != $togb} { set moved 1; break }
        set a $b
    }
    ::hwaxi::result_set ce_counter_first [::hwaxi::hex32 $a]
    ::hwaxi::result_set ce_counter_second [::hwaxi::hex32 $b]
    if {!$moved} {
        error [format "200 MHz CE counter appears stuck at 0x%08x: two reads 0x%08x / 0x%08x (low16 and toggle bit unchanged)" $addr $a $b]
    }
    return [format "moving 0x%08x -> 0x%08x (low16/toggle changed, 200 MHz CE clock alive)" $a $b]
}

proc ::smoke::chk_write_counter {base} {
    set cnt_addr [expr {$base + 0x10}]
    set scratch [expr {$base + 0x0C}]
    set a [::hwaxi::read32 $cnt_addr]
    ::hwaxi::write32 $scratch 0x00C0FFEE
    set b [::hwaxi::read32 $cnt_addr]
    if {((($b - $a) & 0xFFFFFFFF)) != 1} {
        error [format "write counter at 0x%08x did not increment by exactly 1: 0x%08x -> 0x%08x" $cnt_addr $a $b]
    }
    return [format "incremented 0x%08x -> 0x%08x for one accepted write" $a $b]
}

proc ::smoke::chk_burst_limit {base} {
    # Write a known pattern of <len> words, read it back in ONE transaction of
    # <len> beats, compare every word.  Produces a len -> (works, ms) table in
    # the result JSON ("burst_probe"); AXI4 allows at most 256 beats.
    set n 256
    set pat [::smoke::iq_pattern $n]
    set table {}
    set entries {}
    set max_ok 0
    set last_error ""
    foreach len {256 128 64 32 16 8 4 2 1} {
        set sub [lrange $pat 0 [expr {$len - 1}]]
        set ok 0
        set ms 0
        set note ""
        if {[catch {
            ::hwaxi::write_words $base $sub $len
            set t0 [clock milliseconds]
            set rd [::hwaxi::read_words $base $len $len]
            set ms [expr {[clock milliseconds] - $t0}]
            if {[llength $rd] != $len} { error "returned [llength $rd] words, expected $len" }
            for {set i 0} {$i < $len} {incr i} {
                if {[lindex $rd $i] != [lindex $sub $i]} {
                    error [format "word %d mismatch: read 0x%08x expected 0x%08x" \
                        $i [lindex $rd $i] [lindex $sub $i]]
                }
            }
            set ok 1
        } e]} {
            set last_error $e
            set note [string map [list "\n" " "] $e]
            catch {::hwaxi::hw_reset_axi}
        }
        lappend table [format "%d:%s%s" $len [expr {$ok ? "OK" : "FAIL"}] \
            [expr {$ms > 0 ? " ($ms ms)" : ""}]]
        lappend entries [::hwjson::jobj len $len ok $ok ms $ms note $note]
        ::hwaxi::log [format "burst probe len=%3d -> %s %s%s" $len [expr {$ok ? "OK" : "FAIL"}] \
            [expr {$ms > 0 ? "(ms=$ms)" : ""}] [expr {$note eq "" ? "" : " [$note]"}]]
        if {$ok && $len > $max_ok} { set max_ok $len }
        if {$ok} { break }
    }
    ::hwaxi::result_set burst_probe [::hwjson::jarr {*}$entries]
    if {$max_ok < 1} {
        error "no burst length worked down to 1 beat: $last_error"
    }
    set ::hwaxi::state(MAX_BEATS) $max_ok
    ::hwaxi::result_set max_burst_beats $max_ok
    return [format "len->(ok,ms) table %s; max usable burst = %d beats" [join $table {, }] $max_ok]
}

proc ::smoke::chk_big_write_read {base} {
    # 4 KB write+readback across several 256-beat bursts (exercises chunking)
    set n 1024
    set pat {}
    for {set i 0} {$i < $n} {incr i} {
        lappend pat [expr {(0xC0DE0000 ^ ($i * 2654435761)) & 0xFFFFFFFF}]
    }
    ::hwaxi::write_words $base $pat
    set rd [::hwaxi::read_words $base $n]
    set bad 0
    for {set i 0} {$i < $n} {incr i} {
        if {[lindex $rd $i] != [lindex $pat $i]} { incr bad }
    }
    if {$bad} { error "chunked 4 KB write/read: $bad/$n words mismatched" }
    return [format "%d words (4 KB) across chunked bursts written+read back OK" $n]
}

# =============================================================================
# main
# =============================================================================
set opts [::hwaxi::parse_argv $argv]
set status PASS
set err ""
set exit_code 0

if {[catch {
    ::hwaxi::begin $opts smoke_check
    set bit [::hwaxi::opt $opts bit ""]
    set ltx [::hwaxi::opt $opts ltx ""]
    set iq_base  [::hwaxi::to_int [::hwaxi::opt $opts iq-base 0x00000000]]
    set rec_base [::hwaxi::to_int [::hwaxi::opt $opts rec-base 0x00040000]]
    set status_base [::hwaxi::to_int [::hwaxi::opt $opts status-base 0x00080000]]
    ::hwaxi::result_set iq_base [::hwaxi::hex32 $iq_base]
    ::hwaxi::result_set rec_base [::hwaxi::hex32 $rec_base]
    ::hwaxi::result_set status_base [::hwaxi::hex32 $status_base]
    ::hwaxi::log [format "addresses: IQ=0x%08x REC=0x%08x STATUS=0x%08x" $iq_base $rec_base $status_base]
    if {!$::hwaxi::state(DRY)} {
        set noprogram [::hwaxi::opt_flag $opts no-program]
        if {$bit eq "" && !$noprogram} { error "-bit is required (unless -dry 1 / -no-program 1)" }
        if {$bit ne "" && ![file exists $bit]} { error "bitstream not found: $bit" }
        if {$ltx ne "" && ![file exists $ltx]} { error "probes file not found: $ltx" }
    }

    # pure Tcl logic first: catches harness bugs even without the board
    ::smoke::check tcl_selfcheck "json/format/pairing self test (no hardware)" \
        ::smoke::chk_tcl_selfcheck 1

    ::hwaxi::open_board $opts

    ::smoke::check status_id "read psfree_status ID at +0x3C == 0x50534652" \
        [list ::smoke::chk_status_id $status_base]
    ::smoke::check status_lock_reset "MMCM locked, aresetn released, CE reset inactive at +0x00" \
        [list ::smoke::chk_status_bits $status_base]
    ::smoke::check status_scratch "scratch register write/readback patterns at +0x0C" \
        [list ::smoke::chk_scratch $status_base]
    ::smoke::check iq_bram_32 "2 KB write+readback at IQ BRAM 0x00000000 (32-bit)" \
        [list ::smoke::chk_iq_bram $iq_base]
    ::smoke::check rec_bram_halves "1 KB low/high halves write+readback at REC BRAM 0x00040000 (64-bit)" \
        [list ::smoke::chk_rec_halves $rec_base]
    ::smoke::check rec_bram_pairs "2 KB 64-bit record pairing write+readback at REC BRAM 0x00040000" \
        [list ::smoke::chk_rec_pairs $rec_base]
    ::smoke::check sys_counter "100 MHz AXI free counter advances (+0x04)" \
        [list ::smoke::chk_sys_counter $status_base]
    ::smoke::check ce_counter "200 MHz CE counter advances (+0x08)" \
        [list ::smoke::chk_ce_counter $status_base]
    ::smoke::check write_counter "status write counter increments (+0x10)" \
        [list ::smoke::chk_write_counter $status_base]
    ::smoke::check burst_limit "find working single-transaction burst length (AXI4 max 256)" \
        [list ::smoke::chk_burst_limit $iq_base]
    ::smoke::check iq_bram_4k "4 KB chunked write+readback at IQ BRAM" \
        [list ::smoke::chk_big_write_read $iq_base]

    ::hwaxi::result_set checks_total $::smoke::count
    ::hwaxi::result_set checks_failed $::smoke::fails
    if {$::smoke::fails > 0} { set status FAIL }
} e]} {
    set status ERROR
    set err $e
    if {[info exists ::hwaxi::state(LOGCH)]} {
        catch {::hwaxi::log "SMOKE ERROR: $e"}
        catch {::hwaxi::log "errorInfo: $::errorInfo"}
    }
}

if {[info exists ::hwaxi::state(DRY)] && $::hwaxi::state(DRY) && $status eq "PASS"} {
    set status DRY_RUN
}
catch {::hwaxi::end_board}
if {[info exists ::hwaxi::state(SCRIPT)] && $::hwaxi::state(SCRIPT) ne ""} {
    set exit_code [::hwaxi::finish $status $err]
} else {
    puts "RESULT: ERROR"
    puts "RESULT_JSON: {\"schema\":\"hwaxi.result/1\",\"status\":\"ERROR\",\"error\":\"initialisation failed\"}"
    set exit_code 1
}
exit $exit_code