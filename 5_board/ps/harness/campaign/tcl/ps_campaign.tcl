# ps_campaign.tcl -- campaign runner (PS_TEST_PLAN H5, phases 6-9) for the g3 design on one persistent
# xsdb session.  Requires ps_json / ps_common / ps_safety / ps_board (ps_power for phase 7).
#
# Jobs: JSON, schema p0_2.batch_job/1 (made by py/make_ps_cases.py).  Outputs per run directory:
#   board_per_batches.csv  (point,snr_db,mcs,batch,packets,fcs_ok,underflow,drops,samples,elapsed_ms,
#                           status,case_id,records,s2mm_length)   one row per FINISHED batch
#   board_per_runs.jsonl   (same keys as the PS-free harness, schema p0_2.board_per_batch/1)
#   fcs_flags.csv          (point,snr_db,batch,packet_ordinal,sample_index,fcs_ok)
#   records/<case>_records.bin (S2MM bytes as read) and <case>_records.txt (16 hex per line, CRLF)
#   <case>_result.json     (CSI jobs: register read-back in the PS-free harness layout)
#   batches_extra.jsonl, aborted_batches.jsonl, status.json, run_meta.json, hw_trace.log, address_audit.csv
# Abort rule: the first bus, DMA, timeout, IQ-integrity or counter error locks the harness (no retry).
# A batch that aborts is not written to board_per_batches.csv, so a resumed run repeats it.

namespace eval ::camp {
    variable CFG [dict create]
    variable CHECK_IQ_SHA 1
    variable ALLOW_TEST_JOBS 0        ;# set only by the offline mock tests
    dict set CFG g3_bit [file normalize [::psc::configured RGBRN_PS_V3_BIT [file join $::psc::WS work ps_build v3 artifacts system_wrapper.bit]]]
    dict set CFG psu_init [file normalize [::psc::configured RGBRN_PS_INIT [file join $::psc::WS work ps_build v3 artifacts psu_init.tcl]]]
    dict set CFG app_bin [file normalize [::psc::configured RGBRN_PS_APP [file join $::psc::WS work power ps_app build_ocm app_ocm.bin]]]
    dict set CFG url tcp:127.0.0.1:3121
    # shared PL state folder of the bring-up scripts (PL_LOCKOUT, PL_INFLIGHT, g3_loaded, last_programmed);
    # the offline tests redirect it with the environment variable PSCAMP_STATE_DIR
    if {[info exists ::env(PSCAMP_STATE_DIR)] && $::env(PSCAMP_STATE_DIR) ne ""} {
        dict set CFG state_dir [file normalize $::env(PSCAMP_STATE_DIR)]
    } else {
        dict set CFG state_dir [file normalize [file join $::psc::WS work ps_board state]]
    }
    variable CSV_HEADER {point snr_db mcs batch packets fcs_ok underflow drops samples elapsed_ms status case_id records s2mm_length}
    variable FCS_HEADER {point snr_db batch packet_ordinal sample_index fcs_ok}
}

proc ::camp::jget {d key {default ""}} {
    if {[dict exists $d $key]} { return [dict get $d $key] }
    return $default
}

proc ::camp::approve_mixed_bitstream {sha reason} {
    ::psboard::approve_bitstream $sha "mixture weights: $reason"
}

# ---------------------------------------------------------------- job loading and checks (no hardware)
proc ::camp::load_job {path} {
    set path [file normalize $path]
    if {![file isfile $path]} { error "job file not found: $path" }
    set job [::psjson::parse [::psc::read_text $path]]
    dict set job _path $path
    dict set job _sha256 [::psc::sha256 $path]
    return $job
}

proc ::camp::validate_job {job} {
    variable CHECK_IQ_SHA
    upvar #0 ::psc::C C
    set errs {}
    foreach k {schema kind name weights bitstream_sha256 rx_base bridge_base dma_base iq_base rec_base rec_bytes
               rec_mask drain_cycles settle_ms end_timeout_ms dma_timeout_ms poll_interval_ms pkts_policy post_verify batches} {
        if {![dict exists $job $k]} { lappend errs "missing key $k" }
    }
    if {[llength $errs]} { return $errs }
    if {[dict get $job schema] ne "p0_2.batch_job/1"} { lappend errs "schema [dict get $job schema]" }
    variable ALLOW_TEST_JOBS
    if {[::camp::jget $job test_only 0] && !$::pssafe::DRY && !$ALLOW_TEST_JOBS} {
        lappend errs "test_only job (placeholder or test selection): never run on hardware"
    }
    set kind [dict get $job kind]
    if {$kind ni {smoke_csi sanity per160 csi6 af_stage csi_mixed custom}} { lappend errs "kind $kind" }
    set w [dict get $job weights]
    set sha [string tolower [dict get $job bitstream_sha256]]
    if {[dict exists $::psc::DENY_BITS $sha]} { lappend errs "bitstream is [dict get $::psc::DENY_BITS $sha] (PS-free): refused" }
    if {$w eq "v3"} {
        if {$sha ne $C(G3_BIT_SHA)} { lappend errs "V3 jobs must use g3 ($C(G3_BIT_SHA)), job has $sha" }
    } elseif {$w eq "mixed"} {
        if {$sha eq $C(G3_BIT_SHA)} { lappend errs "mixed job points at the g3 (TGn-B) bitstream" }
        if {[::psboard::approved_name $sha] eq ""} { lappend errs "mixture bitstream $sha not approved (::camp::approve_mixed_bitstream sha reason)" }
    } else {
        lappend errs "weights $w"
    }
    foreach {k c} {rx_base RX_BASE bridge_base BR_BASE dma_base DMA_BASE iq_base IQ_BASE rec_base REC_BASE} {
        if {[::psc::to_int [dict get $job $k]] != $C($c)} { lappend errs "$k [dict get $job $k] != $C($c)" }
    }
    set mask [::psc::to_int [dict get $job rec_mask]]
    if {$mask != 0x04 && $mask != 0xBE} { lappend errs "rec_mask $mask (allowed 0x04, 0xBE)" }
    set rb [::psc::to_int [dict get $job rec_bytes]]
    if {$rb < 8 || $rb > $C(REC_SIZE) || $rb % 8} { lappend errs "rec_bytes $rb" }
    if {[::psc::to_int [dict get $job drain_cycles]] != $C(DRAIN_DEFAULT)} { lappend errs "drain_cycles must be $C(DRAIN_DEFAULT)" }
    if {[::psc::to_int [dict get $job settle_ms]] < 2} { lappend errs "settle_ms < 2" }
    foreach k {end_timeout_ms dma_timeout_ms} {
        if {[::psc::to_int [dict get $job $k]] < 1000} { lappend errs "$k < 1000" }
    }
    set pol [dict get $job pkts_policy]
    if {$pol ni {fatal record}} { lappend errs "pkts_policy $pol" }
    if {$kind in {smoke_csi sanity per160 csi6 csi_mixed} && $pol ne "fatal"} { lappend errs "$kind requires pkts_policy fatal" }
    if {$kind eq "af_stage" && $pol ne "record"} { lappend errs "af_stage requires pkts_policy record (pre-fixed A-F rule)" }
    if {[dict get $job post_verify] ni {none first all}} { lappend errs "post_verify" }
    set batches [dict get $job batches]
    if {![llength $batches]} { lappend errs "no batches" }
    set seen [dict create]
    set seenpb [dict create]
    set i 0
    foreach b $batches {
        incr i
        set miss {}
        foreach k {case_id point mcs snr_db batch iq_words_file iq_sha256 samples mm2s_bytes expected_pkts full_verify} {
            if {![dict exists $b $k]} { lappend miss $k }
        }
        if {[llength $miss]} { lappend errs "batch $i missing [join $miss ,]"; continue }
        set id [dict get $b case_id]
        if {![regexp {^[A-Za-z0-9_.-]+$} $id]} { lappend errs "batch $i case_id '$id'" }
        if {[dict exists $seen $id]} { lappend errs "duplicate case_id $id" }
        dict set seen $id 1
        set pb "[dict get $b point]/[dict get $b batch]"
        if {[dict exists $seenpb $pb]} { lappend errs "duplicate point/batch $pb" }
        dict set seenpb $pb 1
        if {[string first , [dict get $b point]] >= 0} { lappend errs "$id: comma in point" }
        set n [::psc::to_int [dict get $b samples]]
        if {$n < 8 || $n > $C(MAX_SAMPLES) || 4 * $n > $C(IQ_SIZE)} { lappend errs "$id: samples $n" }
        if {[::psc::to_int [dict get $b mm2s_bytes]] != 4 * $n} { lappend errs "$id: mm2s_bytes != 4*samples" }
        set ep [::psc::to_int [dict get $b expected_pkts]]
        if {$ep < 1 || $ep > 255} { lappend errs "$id: expected_pkts $ep" }
        set f [dict get $b iq_words_file]
        if {![file isfile $f]} {
            lappend errs "$id: IQ file missing $f"
        } elseif {[file size $f] != 4 * $n} {
            lappend errs "$id: IQ file size [file size $f] != [expr {4 * $n}]"
        } elseif {$CHECK_IQ_SHA && [::psc::sha256 $f] ne [string tolower [dict get $b iq_sha256]]} {
            lappend errs "$id: IQ file SHA-256 mismatch"
        }
        if {[dict exists $b model_records] && [dict get $b model_records] ne "" && ![file isfile [dict get $b model_records]]} {
            lappend errs "$id: model records missing"
        }
    }
    if {![llength $errs] && [dict exists $job reg_writes]} {
        set b0 [lindex $batches 0]
        set want [::psboard::sequence $mask $C(DRAIN_DEFAULT) $rb [::psc::to_int [dict get $b0 mm2s_bytes]]]
        set got {}
        foreach r [dict get $job reg_writes] {
            lappend got [list [dict get $r name] [expr {[::psc::to_int [dict get $r addr]]}] [expr {[::psc::to_int [dict get $r value]]}]]
        }
        if {$got ne $want} { lappend errs "job reg_writes differ from the harness sequence" }
    }
    return $errs
}

# ---------------------------------------------------------------- one batch
proc ::camp::run_batch {job b outdir} {
    upvar #0 ::psc::C C
    set t0 [clock milliseconds]
    set tmp [file join $outdir tmp]
    set mask [::psc::to_int [dict get $job rec_mask]]
    set rb [::psc::to_int [dict get $job rec_bytes]]
    set n [::psc::to_int [dict get $b samples]]
    set full [::psc::to_int [::camp::jget $b full_verify 0]]
    set prefill [::psc::to_int [::camp::jget $job rec_prefill_bytes [expr {min($rb, 65536)}]]]
    if {$::pssafe::DRY} {
        set ex [::camp::jget $b expect [dict create]]
        set ::pssafe::SIMBATCH [dict create pkts [::psc::to_int [dict get $b expected_pkts]] \
            fcs_ok [::psc::to_int [::camp::jget $ex fcs_ok [dict get $b expected_pkts]]]]
    }
    set iqv [::psboard::load_iq [dict get $b iq_words_file] $n $full $tmp]
    ::psboard::prefill_rec $prefill $tmp
    # one PL transaction: PL_INFLIGHT stays in the shared state folder until it ends without error
    ::pssafe::pl_txn {
        ::psboard::dma_reset
        ::psboard::configure_and_arm $mask $C(DRAIN_DEFAULT) $rb [expr {4 * $n}]
        ::psboard::sleep [::psc::to_int [dict get $job settle_ms]]
        set tr [clock milliseconds]
        ::psboard::start_run
        set poll [::psc::to_int [dict get $job poll_interval_ms]]
        set e [::psboard::wait_end [::psc::to_int [dict get $job end_timeout_ms]] $poll]
        set d [::psboard::wait_dma [::psc::to_int [dict get $job dma_timeout_ms]] $poll]
        set f [::psboard::read_counters]
        set len [::psboard::read_s2mm_length]
        dict set f s2mm_len $len
        dict set f s2mm_sr [dict get $d s2mm_sr]
        dict set f mm2s_sr [dict get $d mm2s_sr]
        dict set f end_wait_ms [dict get $e elapsed_ms]
        dict set f end_status [dict get $e value]
        dict set f run_start_ms $tr
        dict set f iq_verify_mode [dict get $iqv mode]
        dict set f iq_verify_words [dict get $iqv words]
        dict set f iq_verify_mismatches [dict get $iqv mismatches]
        if {[::psc::to_int [::camp::jget $job write_case_result 0]]} {
            dict set f reg_rec_mask [::pssafe::rd1 [expr {$C(BR_BASE) + $C(BR_REC_MASK)}] readback_mask]
            dict set f reg_drain [::pssafe::rd1 [expr {$C(BR_BASE) + $C(BR_DRAIN)}] readback_drain]
        }
        ::psboard::atb_check "batch [dict get $b case_id]"
    }
    set binp [file join $outdir records "[dict get $b case_id]_records.bin"]
    if {$len > 0 && $len % 8 == 0 && $len <= $rb} {
        dict set f words [::psboard::read_records $len $binp]
    } else {
        dict set f words {}
    }
    dict set f records_bin $binp
    set pv [dict get $job post_verify]
    dict set f post_verify none
    if {$pv eq "all" || ($pv eq "first" && $full)} {
        ::psboard::verify_iq_full [dict get $b iq_words_file] $n $tmp
        dict set f post_verify ok
    }
    dict set f elapsed_ms [expr {[clock milliseconds] - $t0}]
    dict set f t_start_ms $t0
    dict set f t_end_ms [clock milliseconds]
    return $f
}

# records text exactly as the PS-free harness and the RTL model write it: 16 hex per line, CRLF
proc ::camp::records_text {words} {
    set out ""
    foreach {lo hi} $words { append out [format "%08x%08x\r\n" $hi $lo] }
    return $out
}

# assertions: returns dict fatal(list) recorded(list) fcs(list of {ordinal ts ok}) text nrec types
proc ::camp::evaluate {job b f} {
    upvar #0 ::psc::C C
    set fatal {}
    set rec {}
    set mask [::psc::to_int [dict get $job rec_mask]]
    set rb [::psc::to_int [dict get $job rec_bytes]]
    set n [::psc::to_int [dict get $b samples]]
    set ep [::psc::to_int [dict get $b expected_pkts]]
    set pol [dict get $job pkts_policy]
    dict with f {}
    if {$id != $C(BR_ID_VALUE)} { lappend fatal "bridge ID [::psc::xaddr $id]" }
    if {$samples != $n} { lappend fatal "SAMPLES=$samples (want $n)" }
    if {$underflow != 0} { lappend fatal "UNDERFLOW=$underflow" }
    if {$drops != 0} { lappend fatal "DROPS=$drops" }
    set fcs {}
    set text ""
    set nrec 0
    set types [dict create]
    if {$s2mm_len <= 0 || $s2mm_len % 8 || $s2mm_len > $rb} {
        lappend fatal "S2MM_LENGTH=$s2mm_len (buffer $rb)"
    } else {
        set nrec [expr {$s2mm_len / 8}]
        if {$records != $nrec} { lappend fatal "RECORDS=$records but S2MM_LENGTH/8=$nrec" }
        if {[llength $words] != 2 * $nrec} { lappend fatal "record read-back [llength $words] words, want [expr {2 * $nrec}]" }
        set text [::camp::records_text $words]
        set bad_resv 0
        set bad_type 0
        set ends 0
        set k 0
        set nfcsok 0
        foreach {lo hi} $words {
            set t [expr {($hi >> 28) & 0xF}]
            if {($hi >> 24) & 0xF} { incr bad_resv }
            dict incr types $t
            if {$t == 15} { incr ends } elseif {!($mask & (1 << $t))} { incr bad_type }
            if {$t == 2} {
                lappend fcs [list $k [expr {$hi & 0xFFFFFF}] [expr {$lo & 1}]]
                incr nfcsok [expr {$lo & 1}]
                incr k
            }
        }
        if {$bad_resv} { lappend fatal "$bad_resv records with non-zero bits 59:56" }
        if {$bad_type} { lappend fatal "$bad_type records of a type disabled by REC_MASK" }
        if {[llength $words] >= 2} {
            set lo [lindex $words end-1]
            set hi [lindex $words end]
            if {(($hi >> 28) & 0xF) != 15 || ($hi & 0xFFFFFF) != ($n & 0xFFFFFF) || $lo != $n || $ends != 1} {
                lappend fatal [format "last record %08x%08x is not the single END record for %d samples (END count %d)" $hi $lo $n $ends]
            }
        }
        if {$mask & 0x4} {
            if {[llength $fcs] != $pkts} { lappend fatal "[llength $fcs] FCS records but PKTS=$pkts" }
            if {$nfcsok != $fcs_ok} { lappend fatal "$nfcsok FCS-ok records but FCS_OK=$fcs_ok" }
        }
    }
    if {$fcs_ok > $pkts} { lappend fatal "FCS_OK=$fcs_ok > PKTS=$pkts" }
    if {$pkts > $ep} { lappend fatal "PKTS=$pkts > transmitted $ep" }
    if {$pkts < $ep} {
        if {$pol eq "fatal"} {
            lappend fatal "PKTS=$pkts (want $ep)"
        } elseif {$pkts == 0} {
            lappend fatal "PKTS=0: no packet detected in a whole batch (suspected expired evaluation window or fault)"
        } else {
            lappend rec "pkts_lt_expected PKTS=$pkts (want $ep)"
        }
    }
    set model_identical ""
    if {![llength $fatal]} {
        set ex [::camp::jget $b expect [dict create]]
        foreach {k have} [list pkts $pkts fcs_ok $fcs_ok records $nrec s2mm_length $s2mm_len] {
            if {[dict exists $ex $k] && [::psc::to_int [dict get $ex $k]] != $have && !$::pssafe::DRY} {
                lappend rec "expect_$k $have (want [dict get $ex $k])"
            }
        }
        set model [::camp::jget $b model_records ""]
        if {$model ne "" && ($mask & 0x20) && !$::pssafe::DRY} {
            set model_identical [expr {[::psc::read_bin $model] eq $text}]
            if {!$model_identical} { lappend rec "records_differ_from_rtl_model" }
        }
    }
    return [dict create fatal $fatal recorded $rec fcs $fcs text $text nrec $nrec types $types model_identical $model_identical]
}

proc ::camp::batch_row {b f status nrec} {
    return [list [dict get $b point] [dict get $b snr_db] [dict get $b mcs] [dict get $b batch] \
        [dict get $f pkts] [dict get $f fcs_ok] [dict get $f underflow] [dict get $f drops] [dict get $f samples] \
        [dict get $f elapsed_ms] $status [dict get $b case_id] [dict get $f records] [dict get $f s2mm_len]]
}

proc ::camp::runs_json {b f status error} {
    return [::psjson::jobj \
        schema "p0_2.board_per_batch/1" \
        point [::psjson::jstr [dict get $b point]] mcs [dict get $b mcs] snr_db [dict get $b snr_db] \
        batch [dict get $b batch] case_id [::psjson::jstr [dict get $b case_id]] \
        stimulus [::psjson::jstr [::camp::jget $b stimulus]] stimulus_sha256 [::psjson::jstr [::camp::jget $b stimulus_sha256]] \
        packets [dict get $f pkts] expected_pkts [dict get $b expected_pkts] \
        fcs_ok [dict get $f fcs_ok] underflow [dict get $f underflow] \
        drops [dict get $f drops] samples [dict get $f samples] \
        records [dict get $f records] s2mm_length [dict get $f s2mm_len] \
        s2mm_dmasr [::psjson::jstr [::psc::hex32 [dict get $f s2mm_sr]]] \
        bridge_id [::psjson::jstr [::psc::hex32 [dict get $f id]]] \
        verify_mode [::psjson::jstr [dict get $f iq_verify_mode]] verify_words [dict get $f iq_verify_words] \
        verify_mismatches [dict get $f iq_verify_mismatches] \
        elapsed_ms [dict get $f elapsed_ms] end_wait_ms [dict get $f end_wait_ms] \
        status [::psjson::jstr $status] error [::psjson::jstr $error]]
}

proc ::camp::case_result_json {job b f v status} {
    upvar #0 ::psc::C C
    set regs [list \
        bit [::psjson::jstr [::camp::jget $job bit]] \
        iq_base [::psjson::jstr [::psc::hex32 $C(IQ_BASE)]] rec_base [::psjson::jstr [::psc::hex32 $C(REC_BASE)]] \
        rec_bytes [::psc::to_int [dict get $job rec_bytes]] sample_count [::psc::to_int [dict get $b samples]] \
        iq_verify_mode [::psjson::jstr [dict get $f iq_verify_mode]] iq_verify_mismatches [dict get $f iq_verify_mismatches] \
        end_status [::psjson::jstr [::psc::hex32 [dict get $f end_status]]] \
        reg_bridge_rec_mask [::psjson::jstr [::psc::hex32 [::camp::jget $f reg_rec_mask 0]]] \
        reg_bridge_drain [::psjson::jstr [::psc::hex32 [::camp::jget $f reg_drain 0]]] \
        reg_bridge_samples [::psjson::jstr [::psc::hex32 [dict get $f samples]]] \
        reg_bridge_underflow [::psjson::jstr [::psc::hex32 [dict get $f underflow]]] \
        reg_bridge_records [::psjson::jstr [::psc::hex32 [dict get $f records]]] \
        reg_bridge_drops [::psjson::jstr [::psc::hex32 [dict get $f drops]]] \
        reg_bridge_pkts [::psjson::jstr [::psc::hex32 [dict get $f pkts]]] \
        reg_bridge_fcs_ok [::psjson::jstr [::psc::hex32 [dict get $f fcs_ok]]] \
        reg_bridge_id [::psjson::jstr [::psc::hex32 [dict get $f id]]] \
        reg_dma_mm2s_dmasr [::psjson::jstr [::psc::hex32 [dict get $f mm2s_sr]]] \
        reg_dma_s2mm_dmasr [::psjson::jstr [::psc::hex32 [dict get $f s2mm_sr]]] \
        reg_dma_s2mm_length [::psjson::jstr [::psc::hex32 [dict get $f s2mm_len]]] \
        s2mm_length [dict get $f s2mm_len] status [::psjson::jstr $status]]
    set sha [::psc::sha256 [file join [file dirname [dict get $f records_bin]] "[dict get $b case_id]_records.txt"]]
    return [::psjson::jobj schema tcas1_psboard.case_result/1 name [::psjson::jstr [dict get $b case_id]] \
        status [::psjson::jstr $status] checks [::psjson::jarr] \
        records [::psjson::jobj count [dict get $v nrec] sha256 [::psjson::jstr $sha]] \
        tcl_result [::psjson::jobj {*}$regs]]
}

proc ::camp::write_outputs {job b f v outdir} {
    variable CSV_HEADER
    variable FCS_HEADER
    set cid [dict get $b case_id]
    set status [expr {[llength [dict get $v recorded]] ? "FAIL" : "PASS"}]
    set error [join [dict get $v recorded] "; "]
    set recdir [file join $outdir records]
    ::psc::write_bin [file join $recdir "${cid}_records.txt"] [dict get $v text]
    set mask [::psc::to_int [dict get $job rec_mask]]
    if {$mask & 0x4} {
        set path [file join $outdir fcs_flags.csv]
        if {![file exists $path]} { ::psc::append_line $path [join $FCS_HEADER ,] }
        set fh [open $path a]
        fconfigure $fh -translation crlf
        foreach r [dict get $v fcs] {
            lassign $r k ts ok
            puts $fh [::psc::csv_line [list [dict get $b point] [dict get $b snr_db] [dict get $b batch] $k $ts $ok]]
        }
        close $fh
    }
    if {[::psc::to_int [::camp::jget $job write_case_result 0]]} {
        ::psc::write_text [file join $outdir "${cid}_result.json"] "[::psjson::write [::camp::case_result_json $job $b $f $v $status]]\n" lf
    }
    set types {}
    dict for {t c} [dict get $v types] { lappend types $t $c }
    set extra [::psjson::jobj case_id [::psjson::jstr $cid] status [::psjson::jstr $status] \
        recorded [::psjson::jarr {*}[lmap x [dict get $v recorded] {::psjson::jstr $x}]] \
        record_types [::psjson::jobj {*}$types] model_records_identical [::psjson::jstr [dict get $v model_identical]] \
        records_bin [::psjson::jstr [file tail [dict get $f records_bin]]] \
        mm2s_dmasr [::psjson::jstr [::psc::hex32 [dict get $f mm2s_sr]]] \
        post_verify [::psjson::jstr [dict get $f post_verify]] \
        t_start_ms [dict get $f t_start_ms] run_start_ms [dict get $f run_start_ms] t_end_ms [dict get $f t_end_ms]]
    ::psc::append_line [file join $outdir batches_extra.jsonl] [::psjson::write $extra]
    ::psc::append_line [file join $outdir board_per_runs.jsonl] [::psjson::write [::camp::runs_json $b $f $status $error]]
    set csv [file join $outdir board_per_batches.csv]
    if {![file exists $csv]} { ::psc::append_line $csv [join $CSV_HEADER ,] }
    ::psc::append_line $csv [::psc::csv_line [::camp::batch_row $b $f $status [dict get $v nrec]]]
    ::psc::log [format "batch %-16s point=%-12s PKTS=%d FCS_OK=%d SAMPLES=%d DROPS=%d UFLOW=%d RECS=%d S2MM_LEN=%d ms=%d %s %s" \
        $cid [dict get $b point] [dict get $f pkts] [dict get $f fcs_ok] [dict get $f samples] [dict get $f drops] \
        [dict get $f underflow] [dict get $f records] [dict get $f s2mm_len] [dict get $f elapsed_ms] $status $error]
    return $status
}

proc ::camp::write_aborted {outdir b reason {facts ""}} {
    set kv [list time [::psjson::jstr [::psc::iso]] case_id [::psjson::jstr [dict get $b case_id]] reason [::psjson::jstr $reason]]
    if {$facts ne ""} {
        foreach k {pkts fcs_ok underflow drops samples records s2mm_len id} {
            if {[dict exists $facts $k]} { lappend kv $k [dict get $facts $k] }
        }
    }
    ::psc::append_line [file join $outdir aborted_batches.jsonl] [::psjson::write [::psjson::jobj {*}$kv]]
}

# resume support: keep only fcs rows of batches that have a CSV row (an aborted batch leaves none anyway)
proc ::camp::clean_resume {outdir finished_pb} {
    variable FCS_HEADER
    set path [file join $outdir fcs_flags.csv]
    if {![file exists $path]} { return }
    set keep [list [join $FCS_HEADER ,]]
    set dropped 0
    foreach r [::psc::csv_read $path] {
        set pb "[dict get $r point]/[dict get $r batch]"
        if {[dict exists $finished_pb $pb]} {
            lappend keep [::psc::csv_line [list [dict get $r point] [dict get $r snr_db] [dict get $r batch] \
                [dict get $r packet_ordinal] [dict get $r sample_index] [dict get $r fcs_ok]]]
        } else {
            incr dropped
        }
    }
    if {$dropped} {
        file copy -force $path "$path.before_resume_[clock seconds]"
        ::psc::write_text $path "[join $keep \n]\n"
        ::psc::log "resume: removed $dropped orphan fcs rows"
    }
}

proc ::camp::run_job {jobpath outdir} {
    upvar #0 ::psc::C C
    ::pssafe::check_abort
    set job [::camp::load_job $jobpath]
    set errs [::camp::validate_job $job]
    if {[llength $errs]} { error "job rejected: [join [lrange $errs 0 19] {; }] ([llength $errs] problems)" }
    set sha [string tolower [dict get $job bitstream_sha256]]
    set outdir [file normalize $outdir]
    set meta [file join $outdir run_meta.json]
    set resume 0
    if {[file isdirectory $outdir] && [llength [glob -nocomplain -directory $outdir *]]} {
        if {![file exists $meta]} { error "run directory exists and is not a run of this harness: $outdir" }
        set m [::psjson::parse [::psc::read_text $meta]]
        if {[dict get $m job_sha256] ne [dict get $job _sha256]} { error "run directory belongs to another job (sha differs): $outdir" }
        if {[dict get $m dry] != $::pssafe::DRY || [::camp::jget $m mock 0] != $::camp::ALLOW_TEST_JOBS} {
            error "run directory belongs to a different execution mode: $outdir"
        }
        if {!$::pssafe::DRY && !$::camp::ALLOW_TEST_JOBS && ![dict exists $m mock]} {
            error "run directory predates the execution-mode check: use a fresh directory ($outdir)"
        }
        set resume 1
    }
    ::psboard::ensure_ready $sha
    file mkdir [file join $outdir records]
    file mkdir [file join $outdir tmp]
    if {!$resume} {
        set files {}
        foreach f [lsort [glob -nocomplain -directory $::psc::HERE *.tcl]] { lappend files [file tail $f] [::psjson::jstr [::psc::sha256 $f]] }
        set doc [::psjson::jobj schema tcas1_psboard.run_meta/1 job [::psjson::jstr [dict get $job _path]] \
            job_sha256 [::psjson::jstr [dict get $job _sha256]] bitstream_sha256 [::psjson::jstr $sha] \
            kind [::psjson::jstr [dict get $job kind]] weights [::psjson::jstr [dict get $job weights]] \
            dry $::pssafe::DRY mock $::camp::ALLOW_TEST_JOBS started [::psjson::jstr [::psc::iso]] \
            programmed [::psjson::jstr $::psboard::PROG] release [::psjson::jstr $::psboard::RELEASE] \
            harness_sha256 [::psjson::jobj {*}$files]]
        ::psc::write_text $meta "[::psjson::write $doc]\n" lf
    } else {
        ::psc::append_line [file join $outdir resume.log] "[::psc::iso] resumed; programmed $::psboard::PROG" lf
    }
    set prevtrace $::pssafe::TRACECH
    set ::pssafe::TRACECH ""
    ::pssafe::open_trace [file join $outdir hw_trace.log]
    set csv [file join $outdir board_per_batches.csv]
    set finished [dict create]
    set finished_pb [dict create]
    foreach r [::psc::csv_read $csv] {
        dict set finished [dict get $r case_id] [dict get $r status]
        dict set finished_pb "[dict get $r point]/[dict get $r batch]" 1
    }
    if {$resume} { ::camp::clean_resume $outdir $finished_pb }
    set batches [dict get $job batches]
    set total [llength $batches]
    set skipped 0
    set t0 [clock milliseconds]
    ::psc::log "run [dict get $job name] -> $outdir ($total batches, [dict size $finished] already finished, dry=$::pssafe::DRY)"
    set idx 0
    foreach b $batches {
        incr idx
        set cid [dict get $b case_id]
        if {[dict exists $finished $cid]} { incr skipped; continue }
        if {$::pssafe::ABORTED} { break }
        set power [expr {[info exists ::pspow::SAMPLING] && $::pspow::SAMPLING}]
        set facts ""
        set code [catch {
            if {$power} { ::pspow::mark batch_start $cid }
            set facts [::camp::run_batch $job $b $outdir]
            set v [::camp::evaluate $job $b $facts]
            if {[llength [dict get $v fatal]]} {
                ::psc::write_bin [file join $outdir records "${cid}_records.txt.aborted"] [dict get $v text]
                ::pssafe::fail "batch $cid: [join [dict get $v fatal] {; }]"
            }
            set st [::camp::write_outputs $job $b $facts $v $outdir]
            dict set finished $cid $st
            if {$power} { ::pspow::mark batch_end $cid }
        } msg opts]
        if {$code} {
            if {!$::pssafe::ABORTED} { ::pssafe::abort "harness error in batch $cid: $msg" }
            ::psc::log "errorInfo: [dict get $opts -errorinfo]"
            ::camp::write_aborted $outdir $b $msg $facts
            break
        }
        if {$idx % 20 == 0} { ::psc::log "progress: $idx / $total" }
    }
    # summary of this run directory
    set done 0
    set npass 0
    set nfail 0
    set pk 0
    set ok 0
    foreach r [::psc::csv_read $csv] {
        incr done
        if {[dict get $r status] eq "PASS"} { incr npass } else { incr nfail }
        incr pk [dict get $r packets]
        incr ok [dict get $r fcs_ok]
    }
    set only_pkts 1
    if {$nfail} {
        set fh [file join $outdir batches_extra.jsonl]
        if {[file exists $fh]} {
            foreach line [split [::psc::read_text $fh] \n] {
                if {[string trim $line] eq ""} { continue }
                foreach why [dict get [::psjson::parse $line] recorded] {
                    if {![string match "pkts_lt_expected*" $why]} { set only_pkts 0 }
                }
            }
        }
    }
    if {$::pssafe::ABORTED} {
        set status ABORTED
    } elseif {$done < $total} {
        set status INCOMPLETE
    } elseif {$nfail} {
        set status FAIL
    } else {
        set status PASS
    }
    set acceptable [expr {$status eq "PASS" || ($status eq "FAIL" && [dict get $job pkts_policy] eq "record" && $only_pkts)}]
    set wall [expr {[clock milliseconds] - $t0}]
    set doc [::psjson::jobj schema tcas1_psboard.run_status/1 status $status acceptable $acceptable \
        name [::psjson::jstr [dict get $job name]] kind [dict get $job kind] weights [dict get $job weights] \
        bitstream_sha256 [::psjson::jstr $sha] job [::psjson::jstr [dict get $job _path]] \
        job_sha256 [::psjson::jstr [dict get $job _sha256]] batches_total $total batches_done $done batches_pass $npass \
        batches_fail $nfail only_pkts_lt_expected_failures [expr {$nfail ? $only_pkts : 0}] skipped_on_resume $skipped \
        packets $pk fcs_ok $ok wall_ms $wall aborted $::pssafe::ABORTED abort_reason [::psjson::jstr $::pssafe::ABORT_REASON] \
        dry $::pssafe::DRY finished [::psjson::jstr [::psc::iso]]]
    ::psc::write_text [file join $outdir status.json] "[::psjson::write $doc]\n" lf
    ::pssafe::write_audit [file join $outdir address_audit.csv]
    ::pssafe::close_trace
    set ::pssafe::TRACECH $prevtrace
    ::psc::log "run [dict get $job name]: $status (done $done/$total, pass $npass, fail $nfail, packets $pk, fcs_ok $ok, $wall ms)"
    return [dict create status $status acceptable $acceptable done $done total $total pass $npass fail $nfail packets $pk fcs_ok $ok outdir $outdir wall_ms $wall]
}

# ---------------------------------------------------------------- composites (each assumes program + LED done)
proc ::camp::ensure_released {} {
    if {!$::psboard::ID_OK || $::pssafe::GATE ne "open"} { ::psboard::release_check }
}

proc ::camp::stop_unless {result what} {
    if {![dict get $result acceptable]} { error "$what: [dict get $result status] ([dict get $result outdir]) - stop here" }
    return $result
}

# phase 6: CE smoke case m7_snr22_b000, then the five-batch sanity set
proc ::camp::phase6_smoke {smoke_job sanity_job outroot} {
    ::camp::ensure_released
    set a [::camp::stop_unless [::camp::run_job $smoke_job [file join $outroot smoke_csi]] "smoke"]
    set b [::camp::stop_unless [::camp::run_job $sanity_job [file join $outroot sanity]] "sanity"]
    set s [expr {([dict get $a wall_ms] + [dict get $b wall_ms]) / 1000.0 / ([dict get $a total] + [dict get $b total])}]
    ::psc::log [format "phase 6 passed; %.2f s per batch (rescale PS_TEST_PLAN section 8)" $s]
    return [dict create status PASS seconds_per_batch $s]
}

# phase 8: six CSI cases, closing sanity set (detects an expired evaluation window)
proc ::camp::phase8_csi {csi_job sanity_job outroot} {
    ::camp::ensure_released
    set a [::camp::run_job $csi_job [file join $outroot csi]]
    if {[dict get $a status] eq "ABORTED"} { error "phase 8 aborted" }
    set b [::camp::stop_unless [::camp::run_job $sanity_job [file join $outroot sanity_close]] "closing CSI sanity"]
    return [dict create csi [dict get $a status] sanity_close [dict get $b status]]
}

# phase 9: sanity (pre), screening or main stage, sanity (post); program g3 or the mixture build first
proc ::camp::phase9_run {sanity_job stage_job outroot} {
    ::camp::ensure_released
    ::camp::stop_unless [::camp::run_job $sanity_job [file join $outroot sanity_pre]] "pre-stage sanity"
    set s [::camp::stop_unless [::camp::run_job $stage_job [file join $outroot campaign]] "stage"]
    ::camp::stop_unless [::camp::run_job $sanity_job [file join $outroot sanity_post]] "post-stage sanity (evaluation window)"
    return $s
}

proc ::camp::mixed_csi {csi_job sanity_job outroot} {
    ::camp::ensure_released
    set a [::camp::run_job $csi_job [file join $outroot csi_mixed]]
    if {[dict get $a status] eq "ABORTED"} { error "mixed CSI aborted" }
    set b [::camp::stop_unless [::camp::run_job $sanity_job [file join $outroot sanity_close]] "closing mixture CSI sanity"]
    return [dict create csi [dict get $a status] sanity_close [dict get $b status]]
}

# phase 7 part 1: start the power logger, then re-program g3 (fresh evaluation window); stop for the LED gate
proc ::camp::phase7_start {outroot {previous_ok ""}} {
    variable CFG
    variable PHASE7_DIR
    variable PHASE7_STARTED
    set outroot [file normalize $outroot]
    if {[file exists $outroot] && (![file isdirectory $outroot] || [llength [glob -nocomplain -directory $outroot *]])} {
        error "phase 7 requires a fresh output directory: $outroot"
    }
    ::psboard::ensure_ready $::psc::C(G3_BIT_SHA)
    ::psboard::check_idle_51
    ::pspow::start [file join $outroot power] [dict get $CFG app_bin]
    ::pspow::mark before_program
    ::psboard::program [dict get $CFG g3_bit] $::psc::C(G3_BIT_SHA) $previous_ok
    ::pspow::mark after_program
    set PHASE7_DIR $outroot
    set PHASE7_STARTED 0
    return "LED GATE: ::psboard::led_bscan [file join $outroot bscan] (or ::psboard::led_confirm \"<who saw led_8bits\[0\] blink, how>\"), then ::camp::phase7_run <per160 job> $outroot"
}

# phase 7 part 2: release, idle >= 20 s before any bridge soft reset, 160 batches, idle >= 20 s, dump
proc ::camp::phase7_run {per_job outroot {idle_s 20} {post_s 20}} {
    variable PHASE7_DIR
    variable PHASE7_STARTED
    set outroot [file normalize $outroot]
    if {!$::pspow::ACTIVE} { error "phase 7: power logger not started (::camp::phase7_start)" }
    if {![info exists PHASE7_DIR] || $PHASE7_DIR ne $outroot || $PHASE7_STARTED || [file exists [file join $outroot per]]} {
        error "phase 7: measurement must start once in the fresh output directory prepared by phase7_start"
    }
    if {$idle_s < 20 || $post_s < 20} { error "phase 7: idle windows must be at least 20 s" }
    set job [::camp::load_job $per_job]
    if {[dict get $job kind] ne "per160" || [llength [dict get $job batches]] != 160} {
        error "phase 7 requires the 160-batch PER job"
    }
    set ::pspow::SAMPLING 1
    ::psboard::release_check
    set PHASE7_STARTED 1
    ::pspow::mark after_program_released
    ::pspow::idle $idle_s idle
    ::pspow::mark idle_end
    ::pspow::mark run_start
    set r [::camp::run_job $per_job [file join $outroot per]]
    if {$::pssafe::ABORTED} {
        error "phase 7 aborted during PER ($::pssafe::ABORT_REASON); after diagnosis ::pssafe::clear_abort then ::pspow::dump"
    }
    ::pspow::mark run_end
    ::pspow::idle $post_s post_idle
    ::pspow::mark post_idle_end
    ::pspow::dump [file join $outroot power power_log.bin]
    ::pspow::stop_sampling          ;# the logger keeps running; core 0 stays untouched
    return $r
}

proc ::camp::program_g3 {{previous_ok ""}} {
    variable CFG
    return [::psboard::program [dict get $CFG g3_bit] $::psc::C(G3_BIT_SHA) $previous_ok]
}

proc ::camp::status {} {
    set p [expr {[dict size $::psboard::PROG] ? [dict get $::psboard::PROG sha] : "none"}]
    set l [expr {[dict size $::psboard::LED] ? [dict get $::psboard::LED epoch] : "none"}]
    set pw [expr {[info exists ::pspow::ACTIVE] ? $::pspow::ACTIVE : 0}]
    set s "programmed=$p led_epoch=$l id_ok=$::psboard::ID_OK gate=$::pssafe::GATE aborted=$::pssafe::ABORTED reason={$::pssafe::ABORT_REASON} power=$pw dry=$::pssafe::DRY blockers=[llength [::pssafe::blockers]]"
    ::psc::log "status: $s"
    foreach b [::pssafe::blockers] { ::psc::log "WARNING $b" }
    return $s
}
