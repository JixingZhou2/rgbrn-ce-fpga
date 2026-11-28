# =============================================================================
# board_case_hwaxi.tcl -- run one full-design board case over JTAG-to-AXI.
#
# Driven by a resolved JSON job file (normally produced by board_case.py from
# a user case file + stimulus.txt; the job schema is documented in README.md):
#   {
#     "schema": "hwaxi.case/1",
#     "name": "...",
#     "bit": "...", "ltx": "...",                 (optional, -bit/-ltx override)
#     "iq_words_file": "<8 hex digits per line>", (word i = (I16<<16)|Q16)
#     "iq_base": "0x00000000",
#     "rec_base": "0x00040000",
#     "rec_bytes": 262144,
#     "reg_writes": [ {"addr": "0x00080000", "value": "0x00000002", "name": "..."}, ... ],
#     "run_write": {"addr": "0x00080000", "value": "0x00000001"},
#     "settle_ms": 5,
#     "end_poll": {"addr": "0x00080004", "mask": "0x10", "value": "0x10",
#                  "timeout_ms": 120000, "interval_ms": 20},
#     "dma_idle_poll": {"addr": "0x00090034", "mask": "0x1002", "value": "0x1002",
#                       "timeout_ms": 120000, "interval_ms": 20},
#     "s2mm_length_addr": "0x00090058",
#     "read_regs": [ {"name": "bridge_status", "addr": "0x00080004"}, ... ],
#     "records_file": "<16 hex digits per line>",
#     "verify_iq_words": 16,
#     "verify_iq_full": 1,          (1 = read back + compare the whole IQ buffer)
#     "sample_count": 32768,
#     "end_record_check": 1
#   }
#
# Steps: program bit+ltx (unless -no-program 1), write IQ words to the IQ BRAM,
# replay the register sequence, settle, start the run, poll END + DMA idle,
# read counters/registers and S2MM_LENGTH, read the record BRAM and write the
# records file (16 hex digits per line), print RESULT_JSON.
#
# Usage (batch Vivado):
#   vivado -mode batch -nolog -nojournal -notrace -source board_case_hwaxi.tcl \
#          -tclargs -case <job.json> -outdir <dir> [-name <name>]
#                   [-bit <bit>] [-ltx <ltx>] [-dry 1] [-no-program 1]
#                   [-url localhost:3121] [-cable <serial>]
#                   [-device xczu9*] [-max-beats 256]
#
# -dry 1 parses and validates the whole job (addresses, IQ word file, register
# list) and prints the plan without touching the board.
# =============================================================================
set ::BC_HERE [file dirname [file normalize [info script]]]
source [file join $::BC_HERE hwaxi_lib.tcl]

namespace eval ::bc {
    variable CASE {}
}

proc ::bc::cv {key {default ""}} {
    variable CASE
    if {[dict exists $CASE $key]} { return [dict get $CASE $key] }
    return $default
}

proc ::bc::cvint {key {default 0}} {
    set v [::bc::cv $key $default]
    if {$v eq ""} { return $default }
    return [::hwaxi::to_int $v]
}

proc ::bc::cvflag {key {default 0}} {
    set v [::bc::cv $key $default]
    if {$v eq ""} { return $default }
    return [::hwaxi::to_bool $v $default]
}

proc ::bc::subint {dictobj key {default 0}} {
    if {![dict exists $dictobj $key]} { return $default }
    set v [dict get $dictobj $key]
    if {$v eq ""} { return $default }
    return [::hwaxi::to_int $v]
}

proc ::bc::load_case {path} {
    variable CASE
    if {![file exists $path]} { error "case/job file not found: $path" }
    set fh [open $path r]
    fconfigure $fh -encoding utf-8
    set text [read $fh]
    close $fh
    set CASE [::hwjson::parse $text]
    if {![dict exists $CASE schema]} { error "case file has no 'schema' field: $path" }
    return $CASE
}

# Validate the resolved job without any hardware access.
proc ::bc::validate_case {} {
    set iq_base [::bc::cvint iq_base 0]
    set rec_base [::bc::cvint rec_base 0]
    set rec_bytes [::bc::cvint rec_bytes 262144]
    if {$rec_bytes <= 0 || ($rec_bytes % 8) != 0} {
        error "rec_bytes must be a positive multiple of 8, got $rec_bytes"
    }
    set iqf [::bc::cv iq_words_file ""]
    set words {}
    if {$iqf ne ""} {
        if {![file exists $iqf]} { error "IQ words file not found: $iqf" }
        set words [::hwaxi::read_words_file $iqf]
    }
    set n [llength $words]
    if {$n < 1 && !$::hwaxi::state(DRY)} {
        error "IQ word file is empty or missing: '$iqf' (check the stimulus file)"
    }
    if {$n < 1} { ::hwaxi::log "DRY: no IQ words file to validate" }
    if {4 * $n > 0x40000} {
        error "IQ data ($n words = [expr {4 * $n}] bytes) does not fit the 256 KB IQ BRAM"
    }
    set writes [::bc::cv reg_writes ""]
    if {$writes eq ""} { error "case has no reg_writes" }
    set nw 0
    foreach w $writes {
        if {![dict exists $w addr] || ![dict exists $w value]} {
            error "reg_writes entry without addr/value: $w"
        }
        set a [::hwaxi::to_int [dict get $w addr]]
        set v [::hwaxi::to_int [dict get $w value]]
        if {$a < 0 || $a > 0xFFFFFFFF} { error "register address out of 32-bit range: [format 0x%08x $a]" }
        if {$v < 0 || $v > 0xFFFFFFFF} { error "register value out of 32-bit range: [format 0x%08x $v]" }
        incr nw
    }
    if {$nw < 1} { error "case reg_writes is empty" }
    set rw [::bc::cv run_write ""]
    if {$rw eq ""} { error "case has no run_write" }
    if {![dict exists $rw addr] || ![dict exists $rw value]} { error "run_write needs addr/value: $rw" }
    foreach p {end_poll dma_idle_poll} {
        set pd [::bc::cv $p ""]
        if {$pd eq ""} { error "case has no $p" }
        foreach k {addr mask value} {
            if {![dict exists $pd $k]} { error "$p needs '$k': $pd" }
        }
        if {[::bc::subint $pd timeout_ms 0] <= 0} {
            error "$p.timeout_ms must be positive"
        }
    }
    set s2l [::bc::cvint s2mm_length_addr 0]
    if {$s2l <= 0} { error "case has no s2mm_length_addr" }
    if {[::bc::cvint iq_base 0] >= [::bc::cvint rec_base 0]} {
        error "iq_base must be below rec_base"
    }
    return [list words $n reg_writes $nw rec_bytes $rec_bytes]
}

proc ::bc::write_iq {iq_base words} {
    variable CASE
    set n [llength $words]
    ::hwaxi::log [format "writing %d IQ words (%d bytes) to 0x%08x" $n [expr {4 * $n}] $iq_base]
    set t0 [clock milliseconds]
    ::hwaxi::write_words $iq_base $words
    set dt [expr {[clock milliseconds] - $t0}]
    ::hwaxi::log "IQ write done in $dt ms"
    ::hwaxi::result_set iq_write_bytes [expr {4 * $n}]
    ::hwaxi::result_set iq_write_ms $dt

    # Verify the IQ buffer content against the generated IQ hex file words:
    #  - verify_iq_full 1 (default): read back ALL n words, compare every word
    #    (16200 words = ~16 record-sized bursts, ~0.2 s on JTAG - cheap and it
    #    catches chunking / off-by-one / address-aliasing errors),
    #  - verify_iq_full 0: only the first and the last verify_iq_words (16).
    set full [::bc::cvflag verify_iq_full 1]
    set tv [clock milliseconds]
    set mismatches 0
    set first_mismatch ""
    set checked 0
    if {$full} {
        ::hwaxi::log "verifying IQ buffer by full readback of all $n words ..."
        set back [::hwaxi::read_words $iq_base $n]
        if {[llength $back] != $n} {
            error "IQ readback returned [llength $back] words, expected $n"
        }
        for {set i 0} {$i < $n} {incr i} {
            if {[lindex $back $i] != [lindex $words $i]} {
                if {$mismatches == 0} {
                    set first_mismatch [format "word %d: wrote 0x%08x read 0x%08x" \
                        $i [lindex $words $i] [lindex $back $i]]
                }
                incr mismatches
            }
        }
        set checked $n
        ::hwaxi::result_set iq_verify_mode full
        ::hwaxi::result_set iq_verify_words $n
    } else {
        set nv [::bc::cvint verify_iq_words 16]
        if {$nv < 1} { set nv 1 }
        if {$nv > $n} { set nv $n }
        set head_exp [lrange $words 0 [expr {$nv - 1}]]
        set tail_start [expr {$n - $nv}]
        set tail_exp [lrange $words $tail_start [expr {$n - 1}]]
        set head_got [::hwaxi::read_words $iq_base $nv]
        set tail_got [::hwaxi::read_words [expr {$iq_base + 4 * $tail_start}] $nv]
        for {set i 0} {$i < $nv} {incr i} {
            if {[lindex $head_got $i] != [lindex $head_exp $i]} {
                if {$mismatches == 0} {
                    set first_mismatch [format "head word %d: wrote 0x%08x read 0x%08x" \
                        $i [lindex $head_exp $i] [lindex $head_got $i]]
                }
                incr mismatches
            }
            if {[lindex $tail_got $i] != [lindex $tail_exp $i]} {
                if {$mismatches == 0} {
                    set first_mismatch [format "tail word %d: wrote 0x%08x read 0x%08x" \
                        [expr {$tail_start + $i}] [lindex $tail_exp $i] [lindex $tail_got $i]]
                }
                incr mismatches
            }
        }
        set checked [expr {2 * $nv}]
        ::hwaxi::result_set iq_verify_mode head_tail
        ::hwaxi::result_set iq_verify_head_words $nv
        ::hwaxi::result_set iq_verify_tail_words $nv
        ::hwaxi::result_set iq_verify_words $checked
    }
    set vms [expr {[clock milliseconds] - $tv}]
    ::hwaxi::result_set iq_verify_mismatches $mismatches
    ::hwaxi::result_set iq_verify_ms $vms
    ::hwaxi::result_set iq_verify_ok [expr {$mismatches == 0 ? 1 : 0}]
    ::hwaxi::log [format "IQ verification: mode=%s checked=%d mismatches=%d in %d ms" \
        [expr {$full ? "full" : "head_tail"}] $checked $mismatches $vms]
    if {$mismatches} {
        error "IQ readback verification FAILED: $mismatches/$checked words mismatched; first: $first_mismatch"
    }
    return [list $n $dt]
}

# One text line for a register write.  Shared by the hardware path and the
# -dry 1 plan so that a broken format/argument combination is caught without
# the board (regression: a nested [format 0x%08x] with no argument used to
# abort the first real run right after the IQ verification).
proc ::bc::reg_write_line {i w} {
    set a [::hwaxi::to_int [dict get $w addr]]
    set v [::hwaxi::to_int [dict get $w value]]
    set nm ""
    if {[dict exists $w name]} { set nm [dict get $w name] }
    return [format "reg_write %2d: 0x%08x <= 0x%08x %s" $i $a $v $nm]
}

proc ::bc::run_reg_writes {writes} {
    set i 0
    foreach w $writes {
        incr i
        ::hwaxi::log [::bc::reg_write_line $i $w]
        ::hwaxi::write32 [::hwaxi::to_int [dict get $w addr]] [::hwaxi::to_int [dict get $w value]]
    }
    return $i
}

proc ::bc::poll_dict {p name} {
    set addr [dict get $p addr]
    set mask [dict get $p mask]
    set value [dict get $p value]
    set timeout [::bc::subint $p timeout_ms 120000]
    set interval [::bc::subint $p interval_ms 20]
    ::hwaxi::log [format "poll %s: addr=%s mask=%s value=%s timeout_ms=%d interval_ms=%d" \
        $name $addr $mask $value $timeout $interval]
    set res [::hwaxi::poll_reg $addr $mask $value $timeout $interval]
    set hex [::hwaxi::hex32 [dict get $res value]]
    ::hwaxi::log [format "poll %s: ok=%d value=0x%s polls=%d elapsed_ms=%d" \
        $name [dict get $res ok] $hex [dict get $res polls] [dict get $res elapsed_ms]]
    return $res
}

proc ::bc::chk_end_record {recs samples} {
    if {[llength $recs] == 0} { error "no records returned" }
    set last [lindex $recs end]
    set want [expr {(0xF0 * 0x100000000000000) + (($samples & 0xFFFFFF) * 0x100000000) + ($samples & 0xFFFFFFFF)}]
    if {$last != $want} {
        error [format "final record is not the END record: got 0x%s expected 0x%s (samples=%d)" [::hwaxi::hex64 $last] [::hwaxi::hex64 $want] $samples]
    }
    return $last
}

# =============================================================================
# main
# =============================================================================
set opts [::hwaxi::parse_argv $argv]
set status PASS
set err ""
set exit_code 0
set records_path ""

if {[catch {
    ::hwaxi::begin $opts board_case
    set casepath [::hwaxi::require_opt $opts case]
    set casepath [file normalize $casepath]
    ::bc::load_case $casepath
    set iqf [::bc::cv iq_words_file ""]
    set iq_base [::bc::cvint iq_base 0]
    set rec_base [::bc::cvint rec_base 0]
    set rec_bytes [::bc::cvint rec_bytes 262144]
    set settle_ms [::bc::cvint settle_ms 5]
    set samples [::bc::cvint sample_count 0]
    ::hwaxi::result_set case_file $casepath
    ::hwaxi::result_set case_schema [::bc::cv schema ""]
    ::hwaxi::result_set iq_base [::hwaxi::hex32 $iq_base]
    ::hwaxi::result_set rec_base [::hwaxi::hex32 $rec_base]
    ::hwaxi::result_set rec_bytes $rec_bytes
    ::hwaxi::result_set sample_count $samples
    ::hwaxi::result_set settle_ms $settle_ms
    ::hwaxi::log "case: $casepath"

    set val [::bc::validate_case]
    set nwords [lindex $val 1]
    set nwrites [lindex $val 3]
    ::hwaxi::result_set iq_words $nwords
    ::hwaxi::result_set iq_bytes [expr {4 * $nwords}]
    ::hwaxi::result_set reg_writes $nwrites
    ::hwaxi::log "case validated: $nwords IQ words, $nwrites register writes, rec_bytes=$rec_bytes"

    if {$::hwaxi::state(DRY)} {
        ::hwaxi::log "DRY RUN plan:"
        ::hwaxi::log [format "  1. program + hw_axi bring-up (skipped)"]
        ::hwaxi::log [format "  2. write %d IQ words to 0x%08x" $nwords $iq_base]
        ::hwaxi::log [format "  3. replay %d register writes" $nwrites]
        set __dry_i 0
        foreach w [::bc::cv reg_writes] {
            incr __dry_i
            ::hwaxi::log "      [::bc::reg_write_line $__dry_i $w]"
        }
        set rw [::bc::cv run_write]
        ::hwaxi::log [format "  4. settle %d ms, then run: 0x%08x <= 0x%08x" \
            $settle_ms [::hwaxi::to_int [dict get $rw addr]] [::hwaxi::to_int [dict get $rw value]]]
        ::hwaxi::log "  5. poll END and DMA idle, read counters"
        ::hwaxi::log [format "  6. read S2MM_LENGTH, read records from 0x%08x, write records file" $rec_base]
        set rp [::bc::cv records_file [file join $::hwaxi::state(OUTDIR) [format "%s_records.txt" $::hwaxi::state(NAME)]]]
        ::hwaxi::log "  records file (planned): $rp"
        ::hwaxi::result_set records_file $rp
        ::hwaxi::result_set checks_total 0
        ::hwaxi::result_set checks_failed 0
    } else {
        set bit [::hwaxi::opt $opts bit [::bc::cv bit ""]]
        set ltx [::hwaxi::opt $opts ltx [::bc::cv ltx ""]]
        set noprogram [::hwaxi::opt_flag $opts no-program]
        if {$bit eq "" && !$noprogram} { error "-bit is required (or 'bit' in the case file) unless -dry 1 / -no-program 1" }
        if {$bit ne "" && ![file exists $bit]} { error "bitstream not found: $bit" }
        if {$ltx ne "" && ![file exists $ltx]} { error "probes file not found: $ltx" }
        set o2 [dict create]
        foreach k {bit ltx no-program url cable device max-beats target} {
            if {[dict exists $opts $k]} { dict set o2 $k [dict get $opts $k] }
        }
        dict set o2 bit $bit
        dict set o2 ltx $ltx

        # 1. JTAG bring-up + program
        set tprog [clock milliseconds]
        ::hwaxi::open_board $o2
        ::hwaxi::result_set program_ms [expr {[clock milliseconds] - $tprog}]
        ::hwaxi::result_set burst_len_words $::hwaxi::state(MAX_BEATS)
        ::hwaxi::result_set status_base [::hwaxi::hex32 [::bc::cvint status_base 0x000B0000]]

        # 2. IQ stimulus -> IQ BRAM
        set words [::hwaxi::read_words_file $iqf]
        if {[llength $words] != $nwords} {
            error "IQ word file changed while loading: [llength $words] != $nwords"
        }
        set tw [clock milliseconds]
        ::bc::write_iq $iq_base $words
        ::hwaxi::result_set iq_write_ms [expr {[clock milliseconds] - $tw}]

        # 3. register sequence (openofdm_rx config, bridge, DMA arm)
        set tr [clock milliseconds]
        set done [::bc::run_reg_writes [::bc::cv reg_writes]]
        ::hwaxi::result_set reg_writes_done $done
        ::hwaxi::assert_true [expr {$done == $nwrites}] "not all register writes completed"
        ::hwaxi::result_set reg_writes_ms [expr {[clock milliseconds] - $tr}]

        # 4. settle then run
        if {$settle_ms < 2} {
            ::hwaxi::log "WARNING: settle_ms $settle_ms < 2 ms required by the register sequence"
            ::hwaxi::sleep_ms 2
        } else {
            ::hwaxi::sleep_ms $settle_ms
        }
        set rw [::bc::cv run_write]
        set run_addr [::hwaxi::to_int [dict get $rw addr]]
        set run_val [::hwaxi::to_int [dict get $rw value]]
        ::hwaxi::log [format "RUN: 0x%08x <= 0x%08x" $run_addr $run_val]
        set trun [clock milliseconds]
        ::hwaxi::write32 $run_addr $run_val

        # 5. poll END, then DMA idle
        set endres [::bc::poll_dict [::bc::cv end_poll] end]
        ::hwaxi::result_set end_ok [dict get $endres ok]
        ::hwaxi::result_set end_status [::hwaxi::hex32 [dict get $endres value]]
        ::hwaxi::result_set end_polls [dict get $endres polls]
        ::hwaxi::result_set end_elapsed_ms [dict get $endres elapsed_ms]
        ::hwaxi::result_set end_wait_ms [dict get $endres elapsed_ms]
        if {![dict get $endres ok]} {
            error [format "END record timeout: bridge STATUS=0x%08x after %d polls / %d ms" \
                [dict get $endres value] [dict get $endres polls] [dict get $endres elapsed_ms]]
        }
        ::hwaxi::result_set run_ms [expr {[clock milliseconds] - $trun}]

        set dres [::bc::poll_dict [::bc::cv dma_idle_poll] dma_idle]
        ::hwaxi::result_set dma_idle_ok [dict get $dres ok]
        ::hwaxi::result_set dma_status [::hwaxi::hex32 [dict get $dres value]]
        ::hwaxi::result_set dma_polls [dict get $dres polls]
        ::hwaxi::result_set dma_wait_ms [dict get $dres elapsed_ms]
        if {![dict get $dres ok]} {
            error [format "DMA idle timeout: S2MM_DMASR=0x%08x after %d polls / %d ms" \
                [dict get $dres value] [dict get $dres polls] [dict get $dres elapsed_ms]]
        }

        # 6. read back registers / counters
        set regs [::hwjson::jobj]
        foreach r [::bc::cv read_regs ""] {
            if {![dict exists $r name] || ![dict exists $r addr]} { continue }
            set rn [dict get $r name]
            set ra [::hwaxi::to_int [dict get $r addr]]
            set rv [::hwaxi::read32 $ra]
            ::hwaxi::log [format "reg %-22s 0x%08x = 0x%08x (%d)" $rn $ra $rv $rv]
            set regs [::hwjson::jobj {*}[lrange $regs 1 end] $rn [::hwaxi::hex32 $rv]]
            ::hwaxi::result_set "reg_$rn" [::hwaxi::hex32 $rv]
        }
        ::hwaxi::result_set regs $regs

        # 7. S2MM_LENGTH -> record bytes
        set s2l_addr [::bc::cvint s2mm_length_addr 0]
        set s2mm_len [::hwaxi::read32 $s2l_addr]
        ::hwaxi::log [format "S2MM_LENGTH (0x%08x) = %d bytes" $s2l_addr $s2mm_len]
        ::hwaxi::result_set s2mm_length $s2mm_len
        if {$s2mm_len == 0} { error "S2MM_LENGTH is 0: the DMA received no records" }
        if {($s2mm_len % 8) != 0} { error "S2MM_LENGTH $s2mm_len is not a multiple of 8 (64-bit record beats)" }
        if {$s2mm_len > $rec_bytes} {
            error "S2MM_LENGTH $s2mm_len exceeds the record buffer ($rec_bytes bytes)"
        }
        set nrec [expr {$s2mm_len / 8}]
        ::hwaxi::result_set records $nrec

        # 8. records from the record BRAM -> file (16 hex digits per line)
        set t_rec [clock milliseconds]
        set recs [::hwaxi::read_records $rec_base $nrec]
        if {[llength $recs] != $nrec} {
            error "record read returned [llength $recs] records, expected $nrec"
        }
        set records_path [::bc::cv records_file [file join $::hwaxi::state(OUTDIR) [format "%s_records.txt" $::hwaxi::state(NAME)]]]
        set wrote [::hwaxi::write_records_file $records_path $recs]
        ::hwaxi::log "records: $wrote records written to $records_path in [expr {[clock milliseconds] - $t_rec}] ms"
        ::hwaxi::result_set records_file $records_path
        ::hwaxi::result_set records_written $wrote
        ::hwaxi::result_set records_read_ms [expr {[clock milliseconds] - $t_rec}]
        if {$wrote != $nrec} { error "records file has $wrote lines, expected $nrec" }

        # 9. structural END-record check (mirror of tb_system.sv)
        if {[::bc::cvflag end_record_check 1] && $samples > 0} {
            set endrec [::bc::chk_end_record $recs $samples]
            ::hwaxi::result_set end_record [::hwaxi::hex64 $endrec]
            ::hwaxi::log [format "END record 0x%s matches the tb_system END-record format" [::hwaxi::hex64 $endrec]]
        }
        ::hwaxi::result_set checks_total 1
        ::hwaxi::result_set checks_failed 0
    }
} e]} {
    set status ERROR
    set err $e
    if {[info exists ::bc::CASE] && [dict exists $::bc::CASE schema]} {
        catch {::hwaxi::result_set case_schema [dict get $::bc::CASE schema]}
    }
    if {[info exists ::hwaxi::state(LOGCH)] && $::hwaxi::state(LOGCH) ne ""} {
        catch {::hwaxi::log "BOARD CASE ERROR: $e"}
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