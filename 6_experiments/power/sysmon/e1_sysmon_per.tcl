# =============================================================================
# board_per_batch.tcl -- P0-2 board PER campaign, ONE hw_axi session.
#
# Programs the PS-free full bitstream ONCE (JTAG-to-AXI), then loops all
# batches from the job JSON built by harness/run_per_campaign.py:
#   IQ write 16200 x 32-bit words (64800 B, 256-beat bursts)
#   IQ header/tail check (first+last 8 words every batch; full 16200-word
#   readback for the first batch of every SNR point)
#   openofdm_rx config + bridge soft reset (REC_MASK=0, END records only)
#   + DRAIN=20000 -> DMA S2MM armed (rec_bytes=4096) -> DMA MM2S (64800 B)
#   -> settle 5 ms -> bridge CTRL run -> poll bridge STATUS[4] (END)
#   -> poll DMA S2MM idle -> read bridge regs (16-word burst) and DMA regs
#   (10-word burst) -> assert -> write CSV row + JSONL line (flushed).
# A failing batch is recorded and the campaign CONTINUES (no abort).
#
# Artefacts: board_per_batches.csv, board_per_runs.jsonl (written by this
# script), summary.json (written by the Python driver), RESULT_JSON line.
#
# Usage (batch Vivado):
#   vivado -mode batch -nolog -nojournal -notrace -source board_per_batch.tcl ^
#     -tclargs -job <job.json> [-dry 1] [-cable <serial>] [-url localhost:3121]
# =============================================================================
set ::PER_HERE [file dirname [file normalize [info script]]]
# shared JTAG-to-AXI library of the board harness (5_board/harness), found relative to the repository root
source [file join $::PER_HERE .. .. .. 5_board harness hwaxi_lib.tcl]

namespace eval ::per {
    variable JOB {}
    variable CSVFD ""
    variable JSONLFD ""
    variable CSVFILE ""
    variable JSONLFILE ""
    variable PASSED 0
    variable FAILED 0
    variable FULL_VERIFIES 0
    variable TOTAL_MS 0
    variable FAILS {}
    variable DONE 0
    variable RECDIR ""
    variable PAIREDFD ""
    variable PAIREDFILE ""
    variable RECORDS_EXPORTED 0
    variable FCS_ROWS 0
}

proc ::per::jget {key {default ""}} {
    variable JOB
    if {[dict exists $JOB $key]} { return [dict get $JOB $key] }
    return $default
}

proc ::per::jint {key {default 0}} {
    set v [::per::jget $key $default]
    if {$v eq ""} { return $default }
    return [::hwaxi::to_int $v]
}

proc ::per::csv_escape {s} {
    set s [string map [list "\r" " " "\n" " "] $s]
    if {[string first "," $s] >= 0 || [string first "\"" $s] >= 0} {
        return "\"[string map [list "\"" "\"\""] $s]\""
    }
    return $s
}

proc ::per::csv_row {fields} {
    set out {}
    foreach f $fields { lappend out [::per::csv_escape $f] }
    return [join $out ","]
}

proc ::per::csv_append {fields} {
    variable CSVFD
    puts $CSVFD [::per::csv_row $fields]
    flush $CSVFD
}

proc ::per::jsonl_append {obj} {
    variable JSONLFD
    puts $JSONLFD [::hwjson::write $obj]
    flush $JSONLFD
}

# Validate the job before any hardware access (also used by -dry 1).
proc ::per::validate_job {} {
    variable JOB
    if {![dict exists $JOB schema]} { error "job has no schema" }
    if {[::per::jget schema] ne "p0_2.batch_job/1"} {
        error "unexpected job schema: [::per::jget schema]"
    }
    set batches [::per::jget batches]
    if {[llength $batches] < 1} { error "job has no batches" }
    set i 0
    foreach b $batches {
        incr i
        foreach k {case_id point batch iq_words_file samples expected_pkts} {
            if {![dict exists $b $k]} { error "batch $i missing field '$k'" }
        }
        set f [dict get $b iq_words_file]
        if {![file exists $f]} { error "batch $i IQ words file missing: $f" }
        set ns [dict get $b samples]
        if {$ns < 1 || $ns > 65536} {
            error "batch $i samples=$ns out of range 1..65536"
        }
        if {![dict exists $b mm2s_bytes]} {
            error "batch $i missing field 'mm2s_bytes'"
        }
        if {[dict exists $b export_records] && [::hwaxi::to_bool [dict get $b export_records] 0]} {
            if {![dict exists $b rec_mask] || ![dict exists $b rec_bytes]} {
                error "batch $i export_records needs rec_mask and rec_bytes"
            }
        }
    }
    set n [llength $batches]
    set limit [::per::jint max_batches 0]
    if {$limit > 0 && $limit < $n} { set n $limit }
    ::hwaxi::log [format "job validated: %d batches total, running %d, csv=%s jsonl=%s" \
        [llength $batches] $n [::per::jget csv_file] [::per::jget jsonl_file]]
}

proc ::per::write_header {} {
    variable CSVFILE
    variable JSONLFILE
    variable CSVFD
    variable JSONLFD
    set CSVFD [open $CSVFILE w]
    set JSONLFD [open $JSONLFILE w]
    ::per::open_paired
    ::per::csv_append [list point snr_db mcs batch packets fcs_ok underflow drops \
        samples elapsed_ms status case_id records s2mm_length]
}

# The proven register sequence (tb_system.sv order, REC_MASK=0 for END-only).
proc ::per::write_regs {batch} {
    variable JOB
    if {[::per::jint dma_clean_restart 0]} {
        # reset both AXI DMA channels (DMACR bit1) and clear all DMASR bits so a
        # previous failed/halted batch can never wedge the next one
        ::hwaxi::write32 0x00090000 0x00000002
        ::hwaxi::write32 0x00090030 0x00000002
        ::hwaxi::sleep_ms 1
        ::hwaxi::write32 0x00090000 0x00000000
        ::hwaxi::write32 0x00090030 0x00000000
        ::hwaxi::sleep_ms 1
        ::hwaxi::write32 0x00090004 0x00007771
        ::hwaxi::write32 0x00090034 0x00007771
        ::hwaxi::sleep_ms 1
    }
    set writes [::per::jget reg_writes]
    set mm2s [dict get $batch mm2s_bytes]
    foreach w $writes {
        set name [dict get $w name]
        set val [dict get $w value]
        if {$name eq "dma_mm2s_length"} { set val $mm2s }
        if {$name eq "bridge_rec_mask" && [dict exists $batch rec_mask]} {
            set val [dict get $batch rec_mask]
        }
        if {$name eq "dma_s2mm_length" && [dict exists $batch rec_bytes]} {
            set val [dict get $batch rec_bytes]
        }
        ::hwaxi::write32 [::hwaxi::to_int [dict get $w addr]] [::hwaxi::to_int $val]
    }
    return [llength $writes]
}

# Run one batch.  Returns a dict with the measured facts; raises on any
# hardware/verification error (the caller records FAIL and continues).
proc ::per::run_batch {b} {
    variable FULL_VERIFIES
    set t0 [clock milliseconds]
    set iq_base [::per::jint iq_base]
    set br [::per::jint bridge_base]
    set dm [::per::jint dma_base]
    set nv 8
    set samples [dict get $b samples]
    set words [::hwaxi::read_words_file [dict get $b iq_words_file]]
    if {[llength $words] != $samples} {
        error "IQ words file has [llength $words] words, expected $samples"
    }
    # ---- IQ BRAM write + integrity check ----
    ::hwaxi::write_words $iq_base $words 256
    set headg [::hwaxi::read_words $iq_base $nv]
    set tailStart [expr {$samples - $nv}]
    set tailg [::hwaxi::read_words [expr {$iq_base + 4 * $tailStart}] $nv]
    set verifyMode "head_tail"
    set verifyWords [expr {2 * $nv}]
    set verifyBad 0
    for {set k 0} {$k < $nv} {incr k} {
        if {[lindex $headg $k] != [lindex $words $k]} { incr verifyBad }
        if {[lindex $tailg $k] != [lindex $words [expr {$tailStart + $k}]]} { incr verifyBad }
    }
    if {[dict exists $b full_verify] && [::hwaxi::to_bool [dict get $b full_verify] 0]} {
        set back [::hwaxi::read_words $iq_base $samples]
        if {[llength $back] != $samples} {
            error "full IQ readback returned [llength $back] words, expected $samples"
        }
        for {set k 0} {$k < $samples} {incr k} {
            if {[lindex $back $k] != [lindex $words $k]} { incr verifyBad }
        }
        set verifyMode "full"
        set verifyWords $samples
        incr FULL_VERIFIES
    }
    if {$verifyBad != 0} {
        error "IQ readback verification failed: $verifyBad mismatched words (mode $verifyMode)"
    }
    # ---- register sequence (per-batch MM2S length) ----
    ::per::write_regs $b
    ::hwaxi::sleep_ms [::per::jint settle_ms 5]
    # ---- start run and wait for the END record ----
    ::hwaxi::write32 [expr {$br + 0x00}] 0x00000001
    set endres [::hwaxi::poll_reg [expr {$br + 0x04}] 0x10 0x10 \
        [::per::jint end_timeout_ms 20000] [::per::jint poll_interval_ms 2]]
    if {![dict get $endres ok]} {
        error [format "END timeout: bridge STATUS=0x%08x after %d polls / %d ms" \
            [dict get $endres value] [dict get $endres polls] [dict get $endres elapsed_ms]]
    }
    set endMs [dict get $endres elapsed_ms]
    # ---- DMA S2MM idle ----
    set dres [::hwaxi::poll_reg [expr {$dm + 0x34}] 0x1002 0x1002 \
        [::per::jint dma_timeout_ms 20000] [::per::jint poll_interval_ms 2]]
    if {![dict get $dres ok]} {
        error [format "DMA idle timeout: S2MM_DMASR=0x%08x after %d polls / %d ms" \
            [dict get $dres value] [dict get $dres polls] [dict get $dres elapsed_ms]]
    }
    # ---- read all facts with two burst reads ----
    set bregs [::hwaxi::_read_burst $br 16]
    set dregs [::hwaxi::_read_burst [expr {$dm + 0x34}] 10]
    if {[llength $bregs] != 16} { error "bridge register burst read returned [llength $bregs] words" }
    if {[llength $dregs] != 10} { error "DMA register burst read returned [llength $dregs] words" }
    set vSamples   [lindex $bregs 9]
    set vUnderflow [lindex $bregs 10]
    set vRecords   [lindex $bregs 11]
    set vDrops     [lindex $bregs 12]
    set vPkts      [lindex $bregs 13]
    set vFcsOk     [lindex $bregs 14]
    set vId        [lindex $bregs 15]
    set vS2mmSr    [lindex $dregs 0]
    set vS2mmLen   [lindex $dregs 9]
    set mm2sSr ""
    catch {set mm2sSr [::hwaxi::read32 [expr {$dm + 0x04}]]}
    set exportFcs 0
    if {[dict exists $b export_records] && [::hwaxi::to_bool [dict get $b export_records] 0]} {
        set exportFcs [::per::export_records $b $vS2mmLen $vPkts]
    }
    set ms [expr {[clock milliseconds] - $t0}]
    return [dict create samples $vSamples underflow $vUnderflow records $vRecords \
        drops $vDrops pkts $vPkts fcs_ok $vFcsOk id $vId s2mm_sr $vS2mmSr \
        s2mm_len $vS2mmLen mm2s_sr $mm2sSr end_ms $endMs elapsed_ms $ms \
        verify_mode $verifyMode verify_words $verifyWords verify_mismatches $verifyBad \
        export_fcs $exportFcs]
}

proc ::per::batch_row {b idx f} {
    return [list [dict get $b point] [dict get $b snr_db] [dict get $b mcs] \
        [dict get $b batch] [dict get $f pkts] [dict get $f fcs_ok] \
        [dict get $f underflow] [dict get $f drops] [dict get $f samples] \
        [dict get $f elapsed_ms] [dict get $f status] [dict get $b case_id] \
        [dict get $f records] [dict get $f s2mm_len]]
}

# Optional per-batch record export (paired-PER evidence): read the S2MM record
# stream back from the record BRAM, write <case_id>_fcs_records.txt (16 hex
# digits/line, same format as the CE/golden streams) and append one row per FCS
# record to the paired packet CSV (packet_ordinal = FCS-record order,
# sample_index = record timestamp, fcs_ok = payload bit 0).
proc ::per::open_paired {} {
    variable RECDIR
    variable PAIREDFD
    variable PAIREDFILE
    set RECDIR [::per::jget record_export_dir ""]
    set PAIREDFILE [::per::jget paired_csv_file ""]
    if {$RECDIR eq "" || $PAIREDFILE eq ""} { return 0 }
    file mkdir $RECDIR
    set PAIREDFD [open $PAIREDFILE w]
    puts $PAIREDFD "point,snr_db,batch,packet_ordinal,sample_index,fcs_ok"
    flush $PAIREDFD
    return 1
}

proc ::per::export_records {b s2mm_len pkts} {
    variable RECDIR
    variable PAIREDFD
    variable RECORDS_EXPORTED
    variable FCS_ROWS
    if {$RECDIR eq "" || $PAIREDFD eq ""} { return 0 }
    if {$s2mm_len <= 0 || ($s2mm_len % 8) != 0} {
        error "record export: invalid S2MM_LENGTH $s2mm_len"
    }
    set nrec [expr {$s2mm_len / 8}]
    set words [::hwaxi::read_words [::per::jint rec_base] [expr {2 * $nrec}]]
    if {[llength $words] != [expr {2 * $nrec}]} {
        error "record export: short read ([llength $words] words, expected [expr {2 * $nrec}])"
    }
    set recs [::hwaxi::words_to_records $words]
    set path [file join $RECDIR [format "%s_fcs_records.txt" [dict get $b case_id]]]
    set fh [open $path w]
    set fcs 0
    set last 0
    foreach r $recs {
        puts $fh [::hwaxi::hex64 $r]
        set rtype [expr {($r >> 60) & 0xF}]
        if {$rtype == 2} {
            set ts [expr {($r >> 32) & 0xFFFFFF}]
            set fcsok [expr {$r & 1}]
            set row [list [dict get $b point] [dict get $b snr_db] [dict get $b batch] $fcs $ts $fcsok]
            puts $PAIREDFD [::per::csv_row $row]
            flush $PAIREDFD
            incr fcs
            incr FCS_ROWS
        }
        set last $r
    }
    close $fh
    set lastType [expr {($last >> 60) & 0xF}]
    if {$lastType != 15} { error "record export: last record type $lastType is not END" }
    if {$fcs != $pkts} {
        error "record export: $fcs FCS records but bridge PKTS counter is $pkts"
    }
    incr RECORDS_EXPORTED
    ::hwaxi::log [format "    record export %-16s nrec=%d fcs=%d file=%s" \
        [dict get $b case_id] $nrec $fcs $path]
    return $fcs
}

proc ::per::plan {} {
    set batches [::per::jget batches]
    set limit [::per::jint max_batches 0]
    ::hwaxi::log "DRY RUN plan (no hardware access):"
    ::hwaxi::log [format "  bitstream: %s" [::per::jget bit]]
    ::hwaxi::log [format "  batches: %d total, %d to run, rec_bytes=%d, rec_mask=0x%08x, settle_ms=%d" \
        [llength $batches] [expr {$limit > 0 ? $limit : [llength $batches]}] \
        [::per::jint rec_bytes] [::per::jint rec_mask] [::per::jint settle_ms 5]]
    ::hwaxi::log [format "  csv_file=%s" [::per::jget csv_file]]
    ::hwaxi::log [format "  jsonl_file=%s" [::per::jget jsonl_file]]
    set shown 0
    foreach b $batches {
        ::hwaxi::log [format "  batch %-16s point=%-10s tx=%d full_verify=%s iq=%s" \
            [dict get $b case_id] [dict get $b point] [dict get $b batch] \
            [expr {[dict exists $b full_verify] ? [dict get $b full_verify] : 0}] \
            [dict get $b iq_words_file]]
        incr shown
        if {$shown >= 3} { break }
    }
    ::hwaxi::log "  per-batch register sequence:"
    foreach w [::per::jget reg_writes] {
        ::hwaxi::log [format "     0x%08x <= 0x%08x  %s" \
            [::hwaxi::to_int [dict get $w addr]] [::hwaxi::to_int [dict get $w value]] \
            [dict get $w name]]
    }
}


# =============================================================================
# E1 SYSMON sampling (added 2026-11-24): the ZCU102 system monitor is exposed
# through the Vivado hardware manager as hw_sysmon nodes.  It provides measured
# die temperature and supply *voltages* (no current channel), so this gives a
# measured operating point (temperature / rails idle vs under load), not power.
# =============================================================================
set ::per::SMFILE ""
set ::per::SMFD ""
set ::per::SMSTART 0
set ::per::SMS 0

proc ::per::sysmon_init {} {
    set dir [file dirname [::per::jget csv_file]]
    set ::per::SMFILE [file join $dir sysmon.csv]
    set ::per::SMFD [open $::per::SMFILE w]
    puts $::per::SMFD "elapsed_ms,tag,pl_temp_c,pl_vccint_v,pl_vccaux_v,pl_vccbram_v,pl_vcc_psintfp_v,pl_vcc_psintlp_v,pl_vcc_psaux_v,ps_temp_c,ps_vcc_psintfp_v,ps_vcc_psintlp_v,ps_vcc_psaux_v,ps_vcco_psddr_v,ps_mgtravcc_v,ps_mgtravtt_v"
    flush $::per::SMFD
    set ::per::SMS [get_hw_sysmons]
    set ::per::SMSTART [clock milliseconds]
    ::hwaxi::log "SYSMON nodes: $::per::SMS"
    foreach sm $::per::SMS { catch {refresh_hw_sysmon $sm} e; ::hwaxi::log "SYSMON refresh $sm: <$e>" }
}

proc ::per::sm_prop {sm prop} {
    if {$sm eq ""} { return "" }
    if {[catch {set v [get_property $prop $sm]} e]} { return "" }
    return $v
}

proc ::per::sysmon_append {tag} {
    if {$::per::SMFD eq ""} { return }
    set t [expr {[clock milliseconds] - $::per::SMSTART}]
    set pl [lindex $::per::SMS 0]
    set ps [lindex $::per::SMS 1]
    foreach sm $::per::SMS { catch {refresh_hw_sysmon $sm} }
    set row [list $t $tag \
        [::per::sm_prop $pl TEMPERATURE] [::per::sm_prop $pl VCCINT] \
        [::per::sm_prop $pl VCCAUX] [::per::sm_prop $pl VCCBRAM] \
        [::per::sm_prop $pl VCC_PSINTFP] [::per::sm_prop $pl VCC_PSINTLP] \
        [::per::sm_prop $pl VCC_PSAUX] \
        [::per::sm_prop $ps TEMPERATURE] [::per::sm_prop $ps VCC_PSINTFP] \
        [::per::sm_prop $ps VCC_PSINTLP] [::per::sm_prop $ps VCC_PSAUX] \
        [::per::sm_prop $ps VCCO_PSDDR] [::per::sm_prop $ps PS_MGTRAVCC] \
        [::per::sm_prop $ps PS_MGTRAVTT]]
    puts $::per::SMFD [::per::csv_row $row]
    flush $::per::SMFD
}

# =============================================================================
# main
# =============================================================================
set opts [::hwaxi::parse_argv $argv]
set status PASS
set err ""
set exit_code 0

if {[catch {
    ::hwaxi::begin $opts board_per_batch
    set jobpath [::hwaxi::require_opt $opts job]
    set fh [open [file normalize $jobpath] r]
    fconfigure $fh -encoding utf-8
    set ::per::JOB [::hwjson::parse [read $fh]]
    close $fh
    set ::per::CSVFILE [::per::jget csv_file]
    set ::per::JSONLFILE [::per::jget jsonl_file]
    ::per::validate_job
    set iq_base [::per::jint iq_base]
    set br [::per::jint bridge_base]
    set dm [::per::jint dma_base]
    ::hwaxi::result_set bitstream [::per::jget bit]
    ::hwaxi::result_set bitstream_sha256 [::per::jget bitstream_sha256]
    ::hwaxi::result_set csv_file $::per::CSVFILE
    ::hwaxi::result_set jsonl_file $::per::JSONLFILE
    ::hwaxi::result_set rec_bytes [::per::jint rec_bytes]
    ::hwaxi::result_set rec_mask [::hwjson::jstr [::hwaxi::hex32 [::per::jint rec_mask]]]
    ::hwaxi::result_set batches_total [llength [::per::jget batches]]

    if {$::hwaxi::state(DRY)} {
        ::per::plan
        ::hwaxi::result_set batches_planned [::per::jint max_batches 0]
        ::hwaxi::result_set checks_total 1
        ::hwaxi::result_set checks_failed 0
    } else {
        set bit [::hwaxi::opt $opts bit [::per::jget bit]]
        set ltx [::hwaxi::opt $opts ltx [::per::jget ltx]]
        if {![file exists $bit]} { error "bitstream not found: $bit" }
        set o2 [dict create bit $bit ltx $ltx]
        foreach k {no-program url cable device max-beats target} {
            if {[dict exists $opts $k]} { dict set o2 $k [dict get $opts $k] }
        }
        set tprog [clock milliseconds]
        ::hwaxi::open_board $o2
        ::hwaxi::result_set program_ms [expr {[clock milliseconds] - $tprog}]
        ::hwaxi::result_set burst_len_words $::hwaxi::state(MAX_BEATS)
        ::per::write_header
        ::per::sysmon_init
        for {set i 0} {$i < 6} {incr i} {
            catch {::per::sysmon_append idle}
            after 5000
        }
        set batches [::per::jget batches]
        set limit [::per::jint max_batches 0]
        set idx 0
        set tstart [clock milliseconds]
        foreach b $batches {
            incr idx
            if {$limit > 0 && $idx > $limit} { break }
            set rowidx [expr {$idx - 1}]
            set t0 [clock milliseconds]
            set fact ""
            set bstat "PASS"
            set berr ""
            set vmode ""
            set vwords 0
            set vbads 0
            catch {::per::sysmon_append "pre-[dict get $b case_id]"}
            if {[catch {set fact [::per::run_batch $b]} e]} {
                set bstat "FAIL"
                set berr [string map [list "\n" " "] $e]
                set berr [string range $berr 0 400]
                incr ::per::FAILED
                lappend ::per::FAILS [::hwjson::jobj case_id [dict get $b case_id] \
                    point [dict get $b point] batch [dict get $b batch] error $berr]
                catch {::hwaxi::hw_reset_axi}
                ::hwaxi::log "BATCH [dict get $b case_id] FAIL: $berr"
                set fact [dict create samples 0 underflow 0 records 0 drops 0 \
                    pkts 0 fcs_ok 0 id 0 s2mm_sr 0 s2mm_len 0 mm2s_sr 0 \
                    end_ms 0 elapsed_ms [expr {[clock milliseconds] - $t0}] \
                    verify_mode ignore verify_words 0 verify_mismatches 0]
            } else {
                incr ::per::PASSED
                set vmode [dict get $fact verify_mode]
                set vwords [dict get $fact verify_words]
                set vbads [dict get $fact verify_mismatches]
                # per-batch assertions
                set reasons {}
                set wantPkts [dict get $b expected_pkts]
                if {[dict get $fact pkts] != $wantPkts} {
                    lappend reasons [format "PKTS=%d (want %d)" [dict get $fact pkts] $wantPkts]
                }
                if {[dict get $fact underflow] != 0} {
                    lappend reasons [format "UNDERFLOW=%d" [dict get $fact underflow]]
                }
                if {[dict get $fact drops] != 0} {
                    lappend reasons [format "DROPS=%d" [dict get $fact drops]]
                }
                if {[dict get $fact samples] != [dict get $b samples]} {
                    lappend reasons [format "SAMPLES=%d (want %d)" [dict get $fact samples] [dict get $b samples]]
                }
                if {[dict get $fact id] != 0x0FD12409} {
                    lappend reasons [format "bridge ID=0x%08x (want 0x0fd12409)" [dict get $fact id]]
                }
                if {[llength $reasons] > 0} {
                    set bstat "FAIL"
                    set berr [join $reasons "; "]
                    incr ::per::PASSED -1
                    incr ::per::FAILED
                    lappend ::per::FAILS [::hwjson::jobj case_id [dict get $b case_id] \
                        point [dict get $b point] batch [dict get $b batch] error $berr]
                    ::hwaxi::log "BATCH [dict get $b case_id] ASSERT-FAIL: $berr"
                }
            }
            set fact [dict merge $fact [dict create status $bstat]]
            set row [::per::batch_row $b $idx $fact]
            ::per::csv_append $row
            set jobj [::hwjson::jobj \
                schema "p0_2.board_per_batch/1" \
                point [dict get $b point] mcs [dict get $b mcs] snr_db [dict get $b snr_db] \
                batch [dict get $b batch] case_id [dict get $b case_id] \
                stimulus [dict get $b stimulus] stimulus_sha256 [dict get $b stimulus_sha256] \
                packets [dict get $fact pkts] expected_pkts [dict get $b expected_pkts] \
                fcs_ok [dict get $fact fcs_ok] underflow [dict get $fact underflow] \
                drops [dict get $fact drops] samples [dict get $fact samples] \
                records [dict get $fact records] s2mm_length [dict get $fact s2mm_len] \
                s2mm_dmasr [::hwaxi::hex32 [dict get $fact s2mm_sr]] \
                bridge_id [::hwaxi::hex32 [dict get $fact id]] \
                verify_mode $vmode verify_words $vwords verify_mismatches $vbads \
                elapsed_ms [dict get $fact elapsed_ms] end_wait_ms [dict get $fact end_ms] \
                status $bstat error $berr]
            ::per::jsonl_append $jobj
            catch {::per::sysmon_append "post-[dict get $b case_id]-$bstat"}
            if {$bstat eq "PASS"} {
                ::hwaxi::log [format "batch %3d/%d %-16s point=%-10s PKTS=%d FCS_OK=%d SAMPLES=%d DROPS=%d UFLOW=%d RECS=%d S2MM_LEN=%d ms=%d status=%s" \
                    $idx [llength $batches] [dict get $b case_id] [dict get $b point] \
                    [dict get $fact pkts] [dict get $fact fcs_ok] [dict get $fact samples] \
                    [dict get $fact drops] [dict get $fact underflow] [dict get $fact records] \
                    [dict get $fact s2mm_len] [dict get $fact elapsed_ms] $bstat]
            }
            set ::per::TOTAL_MS [expr {$::per::TOTAL_MS + [dict get $fact elapsed_ms]}]
        }
        for {set i 0} {$i < 4} {incr i} {
            catch {::per::sysmon_append post-run-idle}
            after 5000
        }
        set wall [expr {[clock milliseconds] - $tstart}]
        set ::per::DONE 1
        ::hwaxi::result_set batches_run [expr {$::per::PASSED + $::per::FAILED}]
        ::hwaxi::result_set batches_passed $::per::PASSED
        ::hwaxi::result_set batches_failed $::per::FAILED
        ::hwaxi::result_set full_verifies $::per::FULL_VERIFIES
        ::hwaxi::result_set ax_wall_ms $wall
        ::hwaxi::result_set batch_total_ms $::per::TOTAL_MS
        ::hwaxi::result_set failures [::hwjson::jarr {*}$::per::FAILS]
        ::hwaxi::result_set records_exported $::per::RECORDS_EXPORTED
        ::hwaxi::result_set fcs_rows $::per::FCS_ROWS
        ::hwaxi::result_set paired_csv_file $::per::PAIREDFILE
        ::hwaxi::result_set record_export_dir $::per::RECDIR
        ::hwaxi::result_set checks_total [expr {$::per::PASSED + $::per::FAILED}]
        ::hwaxi::result_set checks_failed $::per::FAILED
        if {$::per::FAILED > 0} { set status FAIL }
        if {$::per::PASSED + $::per::FAILED == 0} { set status ERROR; set err "no batches run" }
    }
} e]} {
    set status ERROR
    set err $e
    if {[info exists ::hwaxi::state(LOGCH)]} {
        catch {::hwaxi::log "CAMPAIGN ERROR: $e"}
        catch {::hwaxi::log "errorInfo: $::errorInfo"}
    }
}

if {[info exists ::per::SMFD] && $::per::SMFD ne ""} { catch {close $::per::SMFD} }
if {[info exists ::per::CSVFD] && $::per::CSVFD ne ""} { catch {close $::per::CSVFD} }
if {[info exists ::per::JSONLFD] && $::per::JSONLFD ne ""} { catch {close $::per::JSONLFD} }
if {[info exists ::per::PAIREDFD] && $::per::PAIREDFD ne ""} { catch {close $::per::PAIREDFD} }
if {[info exists ::hwaxi::state(DRY)] && $::hwaxi::state(DRY) && $status eq "PASS"} {
    set status DRY_RUN
}
catch {::hwaxi::end_board}
if {[info exists ::hwaxi::state(SCRIPT)] && $::hwaxi::state(SCRIPT) ne ""} {
    set exit_code [::hwaxi::finish $status $err]
} else {
    puts "RESULT: ERROR"
    puts "RESULT_JSON: {\"schema\":\"hwaxi.result/1\",\"status\":\"ERROR\",\"error\":\"init failed\"}"
    set exit_code 1
}
exit $exit_code