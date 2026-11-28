# =============================================================================
# hwaxi_lib.tcl -- reusable Tcl harness for the PS-free ZCU102 JTAG-to-AXI
#                  design (Vivado 2025.2 hardware manager, JTAG only, no PS).
#
# Verified Vivado 2025.2 Tcl API (captured with "help ..." in batch mode, see
# README.md and hwaxi_help2.txt):
#   create_hw_axi_txn [-address <arg>] [-data <arg>] [-size <arg>] -type <arg>
#                     [-len <arg>] [-burst <arg>] [-cache <arg>] [-id <arg>]
#                     [-force] [-quiet] [-verbose] <name> <hw_axi>
#       -len   = number of DATA WORDS (not bytes), default 1
#       -data  = hex words for WRITE, e.g. {11112222 33334444}
#       -size  = deprecated, "Data word size in bits ... automatically set
#                based on the IP core properties" -> DO NOT PASS IT
#   run_hw_axi [-queue] [-quiet] [-verbose] <hw_axi_txns>...
#   get_hw_axis ...                    (there is NO get_hw_axes command)
#   reset_hw_axi ...                   (there is NO reset_hw_axis command)
#   get_hw_axi_txns [-of_objects <args>] [-regexp] [-nocase] [-filter <arg>]
#                   [-quiet] [-verbose] [<patterns>]
#   report_hw_axi_txn [-w <arg>] [-t <arg>] [-quiet] [-verbose] <hw_axi_txns>...
#   open_hw_manager / connect_hw_server -url localhost:3121 / open_hw_target
#   get_hw_targets / current_hw_target / get_hw_devices / current_hw_device
#   program_hw_devices [-mpsoc_reset ...] ... <hw_device>
#   refresh_hw_device [-update_hw_probes <arg>] ... [<hw_device>]
#   hw_device writable properties: PROGRAM.FILE, PROBES.FILE
#
# The file also contains a small JSON reader/writer (::hwjson) and a result
# JSON emitter: every run prints exactly one line
#     RESULT_JSON: { ... }
# and writes the same line to <outdir>/<name>_result.json.
#
# All hardware access goes through ::hwaxi::* procs.  In "-dry 1" mode no
# hardware command is executed at all (used to validate Tcl syntax in batch
# Vivado without touching the shared board).
# =============================================================================

namespace eval ::hwaxi {
    variable state
    array set state {
        DRY           0
        LOGCH         ""
        LOGFILE       ""
        OUTDIR        ""
        NAME          ""
        SCRIPT        ""
        RESULTFILE    ""
        RES           {}
        CHECKS        {}
        AXI           ""
        TXN_RD        hwaxi_rd
        TXN_WR        hwaxi_wr
        BURSTS        0
        MAX_BEATS     256
        URL           localhost:3121
        CABLE         ""
        DEVICE        {xczu9*}
        TARGET        ""
        TARGET_OBJ    ""
        DEV_OBJ       ""
        STATUS_LOGGED 0
        PROPS_DUMPED  0
        DATA_LOGGED   0
        VERBOSE_HW    0
    }
}

# -----------------------------------------------------------------------------
# minimal JSON reader/writer (Tcl 8.6, no packages)
# -----------------------------------------------------------------------------
namespace eval ::hwjson {
    variable _t ""
    variable _n 0
    variable _i 0
}

proc ::hwjson::_peek {} {
    variable _t
    variable _n
    variable _i
    if {$_i >= $_n} { return "" }
    return [string index $_t $_i]
}

proc ::hwjson::_skipws {} {
    variable _t
    variable _n
    variable _i
    while {$_i < $_n} {
        set c [string index $_t $_i]
        if {$c eq " " || $c eq "\t" || $c eq "\n" || $c eq "\r"} {
            incr _i
        } else {
            break
        }
    }
}

proc ::hwjson::_err {msg} {
    variable _t
    variable _i
    set near [string range $_t $_i [expr {$_i + 60}]]
    error "JSON parse error: $msg at offset $_i near ($near)"
}

proc ::hwjson::parse {text} {
    variable _t
    variable _n
    variable _i
    set _t $text
    set _n [string length $text]
    set _i 0
    ::hwjson::_skipws
    set v [::hwjson::_value]
    ::hwjson::_skipws
    if {$_i < $_n} { ::hwjson::_err "trailing characters" }
    return $v
}

proc ::hwjson::_value {} {
    variable _i
    set c [::hwjson::_peek]
    switch -- $c {
        "\{"  { return [::hwjson::_object] }
        "\["  { return [::hwjson::_array] }
        "\""  { return [::hwjson::_string] }
        "t"   { ::hwjson::_literal "true";  return 1 }
        "f"   { ::hwjson::_literal "false"; return 0 }
        "n"   { ::hwjson::_literal "null";  return "" }
        ""    { ::hwjson::_err "unexpected end of input" }
        default {
            if {$c eq "-" || [string is digit -strict $c]} {
                return [::hwjson::_number]
            }
            ::hwjson::_err "unexpected character '$c'"
        }
    }
}

proc ::hwjson::_literal {word} {
    variable _t
    variable _i
    set got [string range $_t $_i [expr {$_i + [string length $word] - 1}]]
    if {$got ne $word} { ::hwjson::_err "expected literal '$word' got '$got'" }
    incr _i [string length $word]
}

proc ::hwjson::_number {} {
    variable _t
    variable _i
    set rest [string range $_t $_i end]
    if {![regexp {^-?(0|[1-9][0-9]*)(\.[0-9]+)?([eE][-+]?[0-9]+)?} $rest m]} {
        ::hwjson::_err "invalid number"
    }
    incr _i [string length $m]
    return $m
}

proc ::hwjson::_string {} {
    variable _t
    variable _n
    variable _i
    if {[::hwjson::_peek] ne "\""} { ::hwjson::_err "expected string" }
    incr _i
    set out ""
    while {1} {
        if {$_i >= $_n} { ::hwjson::_err "unterminated string" }
        set c [string index $_t $_i]
        incr _i
        if {$c eq "\""} { return $out }
        if {$c eq "\\"} {
            if {$_i >= $_n} { ::hwjson::_err "unterminated escape" }
            set e [string index $_t $_i]
            incr _i
            switch -- $e {
                "\"" { append out "\"" }
                "\\" { append out "\\" }
                "/"  { append out "/" }
                "b"  { append out "\b" }
                "f"  { append out "\f" }
                "n"  { append out "\n" }
                "r"  { append out "\r" }
                "t"  { append out "\t" }
                "u"  {
                    set h [string range $_t $_i [expr {$_i + 3}]]
                    incr _i 4
                    if {[string length $h] != 4 || ![string is xdigit -strict $h]} {
                        ::hwjson::_err "bad unicode escape"
                    }
                    append out [format %c [expr "0x$h"]]
                }
                default { ::hwjson::_err "bad escape sequence" }
            }
        } else {
            append out $c
        }
    }
}

proc ::hwjson::_object {} {
    variable _i
    set d [dict create]
    incr _i
    ::hwjson::_skipws
    if {[::hwjson::_peek] eq "\}"} { incr _i; return $d }
    while {1} {
        ::hwjson::_skipws
        set k [::hwjson::_string]
        ::hwjson::_skipws
        if {[::hwjson::_peek] ne ":"} { ::hwjson::_err "expected ':' after object key '$k'" }
        incr _i
        ::hwjson::_skipws
        set v [::hwjson::_value]
        dict set d $k $v
        ::hwjson::_skipws
        set c [::hwjson::_peek]
        if {$c eq ","} { incr _i; continue }
        if {$c eq "\}"} { incr _i; break }
        ::hwjson::_err "expected comma or close-brace in object"
    }
    return $d
}

proc ::hwjson::_array {} {
    variable _i
    set a {}
    incr _i
    ::hwjson::_skipws
    if {[::hwjson::_peek] eq "\]"} { incr _i; return $a }
    while {1} {
        ::hwjson::_skipws
        lappend a [::hwjson::_value]
        ::hwjson::_skipws
        set c [::hwjson::_peek]
        if {$c eq ","} { incr _i; continue }
        if {$c eq "\]"} { incr _i; break }
        ::hwjson::_err "expected ',' or ']' in array"
    }
    return $a
}

# --- writer: tagged values (jobj / jarr / jstr) -------------------------------
proc ::hwjson::jobj {args} {
    if {[llength $args] % 2} { error "hwjson::jobj requires key/value pairs" }
    return [list ::HWJSON_OBJ {*}$args]
}

proc ::hwjson::jarr {args} {
    return [list ::HWJSON_ARR {*}$args]
}

proc ::hwjson::jstr {s} {
    return [list ::HWJSON_STR $s]
}

proc ::hwjson::_tag {v} {
    if {[catch {llength $v} n]} { return "" }
    if {$n < 1} { return "" }
    set first [lindex $v 0]
    if {$first eq "::HWJSON_OBJ" || $first eq "::HWJSON_ARR" || $first eq "::HWJSON_STR"} {
        return $first
    }
    return ""
}

proc ::hwjson::escape {s} {
    return [string map [list "\\" "\\\\" "\"" "\\\"" "\n" "\\n" "\r" "\\r" "\t" "\\t" "\b" "\\b" "\f" "\\f"] $s]
}

proc ::hwjson::write {v} {
    set tag [::hwjson::_tag $v]
    if {$tag eq "::HWJSON_OBJ"} {
        set parts {}
        set rest [lrange $v 1 end]
        foreach {k val} $rest {
            lappend parts "\"[::hwjson::escape $k]\":[::hwjson::write $val]"
        }
        return "\{[join $parts ,]\}"
    }
    if {$tag eq "::HWJSON_ARR"} {
        set parts {}
        foreach val [lrange $v 1 end] {
            lappend parts [::hwjson::write $val]
        }
        return "\[[join $parts ,]\]"
    }
    if {$tag eq "::HWJSON_STR"} {
        return "\"[::hwjson::escape [lindex $v 1]]\""
    }
    if {[regexp {^-?(?:0|[1-9][0-9]*)$} $v]} { return $v }
    if {[regexp {^-?(?:0|[1-9][0-9]*)\.[0-9]+(?:[eE][-+]?[0-9]+)?$} $v]} { return $v }
    return "\"[::hwjson::escape $v]\""
}

# =============================================================================
# general helpers
# =============================================================================
proc ::hwaxi::log {msg} {
    variable state
    set ts [clock format [clock seconds] -format {%Y-%m-%dT%H:%M:%S}]
    set line "$ts $msg"
    catch {puts $line}
    if {[info exists state(LOGCH)] && $state(LOGCH) ne ""} {
        catch {puts $state(LOGCH) $line}
        catch {flush $state(LOGCH)}
    }
}

proc ::hwaxi::iso_now {} {
    return [clock format [clock seconds] -format {%Y-%m-%dT%H:%M:%S}]
}

proc ::hwaxi::sleep_ms {ms} {
    set ms [expr {int($ms)}]
    if {$ms <= 0} { return }
    set t0 [clock milliseconds]
    while {([clock milliseconds] - $t0) < $ms} {
        # busy wait: independent of the Tcl event loop, always available in
        # Vivado batch mode (no vwait/after event-loop requirement)
    }
}

proc ::hwaxi::to_int {s} {
    set s [string trim $s]
    if {[regexp {^0[xX]([0-9a-fA-F]+)$} $s -> hex]} {
        return [expr "0x$hex"]
    }
    if {[regexp {^-?[0-9]+$} $s]} {
        return [expr {$s + 0}]
    }
    error "cannot parse integer from '$s'"
}

proc ::hwaxi::to_bool {s {default 0}} {
    set s [string trim $s]
    if {$s eq ""} { return $default }
    if {[string is integer -strict $s]} { return [expr {$s != 0}] }
    set ls [string tolower $s]
    if {$ls in {true yes on}} { return 1 }
    if {$ls in {false no off}} { return 0 }
    return $default
}

proc ::hwaxi::hex32 {v} {
    return [format %08x [expr {$v & 0xFFFFFFFF}]]
}

proc ::hwaxi::prop {name obj} {
    # read a hardware object property without console noise; "" when absent
    if {[catch {get_property -quiet $name $obj} v]} { return "" }
    return $v
}

proc ::hwaxi::assert_true {cond {msg "assertion failed"}} {
    if {![expr {$cond}]} { error $msg }
    return 1
}

# 16 hex digits for a 64-bit value.  NOTE: Tcl 8.6 "format %x" truncates to
# 32 bits, so the halves are formatted separately (used for sys_records.txt).
proc ::hwaxi::hex64 {v} {
    set hi [expr {($v >> 32) & 0xFFFFFFFF}]
    set lo [expr {$v & 0xFFFFFFFF}]
    return [format %08x%08x $hi $lo]
}

# -----------------------------------------------------------------------------
# option parsing: script options come as "-key value" pairs (from -tclargs)
# -----------------------------------------------------------------------------
proc ::hwaxi::parse_argv {argv} {
    set opts [dict create]
    set n [llength $argv]
    set i 0
    while {$i < $n} {
        set a [lindex $argv $i]
        if {![string match "-*" $a]} {
            error "unexpected positional argument '$a' (options are -key value pairs)"
        }
        if {[incr i] >= $n} { error "option $a requires a value" }
        set key [string range $a 1 end]
        dict set opts $key [lindex $argv $i]
        incr i
    }
    return $opts
}

proc ::hwaxi::opt {opts key {default ""}} {
    if {[dict exists $opts $key]} { return [dict get $opts $key] }
    return $default
}

proc ::hwaxi::opt_flag {opts key} {
    if {![dict exists $opts $key]} { return 0 }
    return [::hwaxi::to_bool [dict get $opts $key] 0]
}

proc ::hwaxi::require_opt {opts key} {
    if {![dict exists $opts $key] || [dict get $opts $key] eq ""} {
        error "missing required option -$key"
    }
    return [dict get $opts $key]
}

# =============================================================================
# result JSON
# =============================================================================
proc ::hwaxi::result_init {name} {
    variable state
    set state(RES) {}
    set state(CHECKS) {}
    set state(RES_NAME) $name
    set state(T0) [clock microseconds]
}

proc ::hwaxi::result_set {key value} {
    variable state
    set res $state(RES)
    set found -1
    set i 0
    foreach {k v} $res {
        if {$k eq $key} { set found $i; break }
        incr i 2
    }
    if {$found >= 0} {
        set res [lreplace $res $found [expr {$found + 1}] $key $value]
    } else {
        lappend res $key $value
    }
    set state(RES) $res
}

proc ::hwaxi::result_get {key {default ""}} {
    variable state
    foreach {k v} $state(RES) {
        if {$k eq $key} { return $v }
    }
    return $default
}

proc ::hwaxi::result_check {id status detail {value ""}} {
    variable state
    if {$value eq ""} {
        set obj [::hwjson::jobj id $id status $status detail $detail]
    } else {
        set obj [::hwjson::jobj id $id status $status detail $detail value $value]
    }
    lappend state(CHECKS) $obj
}

proc ::hwaxi::result_emit {} {
    variable state
    set pairs {}
    set pairs [concat $pairs $state(RES)]
    set elapsed [expr {([clock microseconds] - $state(T0)) / 1000000.0}]
    lappend pairs elapsed_s [format %.3f $elapsed]
    lappend pairs checks [::hwjson::jarr {*}$state(CHECKS)]
    set txt [::hwjson::write [::hwjson::jobj {*}$pairs]]
    catch {puts "RESULT_JSON: $txt"}
    if {[info exists state(RESULTFILE)] && $state(RESULTFILE) ne ""} {
        if {[catch {
            set fh [open $state(RESULTFILE) w]
            puts $fh $txt
            close $fh
        } e]} {
            ::hwaxi::log "WARNING: cannot write result file $state(RESULTFILE): $e"
        }
    }
    return $txt
}

# =============================================================================
# lifecycle
# =============================================================================
proc ::hwaxi::begin {opts script_name} {
    variable state
    set state(SCRIPT) $script_name
    set state(DRY) [::hwaxi::opt_flag $opts dry]
    set state(VERBOSE_HW) [::hwaxi::opt_flag $opts verbose-hw]
    set state(T0) [clock microseconds]
    set outdir [::hwaxi::opt $opts outdir ""]
    if {$outdir eq ""} {
        set outdir [file join [pwd] "hwaxi_out"]
    }
    file mkdir $outdir
    set state(OUTDIR) [file normalize $outdir]
    set name [::hwaxi::opt $opts name ""]
    if {$name eq ""} {
        set name [format "%s_%s" $script_name [clock format [clock seconds] -format %Y%m%d_%H%M%S]]
    }
    set state(NAME) $name
    set state(LOGFILE) [file join $state(OUTDIR) [format "%s_hwaxi.log" $name]]
    set state(LOGCH) [open $state(LOGFILE) w]
    set state(RESULTFILE) [file join $state(OUTDIR) [format "%s_result.json" $name]]
    set state(MAX_BEATS) [::hwaxi::to_int [::hwaxi::opt $opts max-beats 256]]
    if {$state(MAX_BEATS) < 1 || $state(MAX_BEATS) > 256} {
        error "-max-beats must be in 1..256 (AXI4 burst limit), got $state(MAX_BEATS)"
    }
    set state(URL) [::hwaxi::opt $opts url "localhost:3121"]
    # JTAG cable serial: -cable option, else $env(RGBRN_JTAG_SERIAL), else "" (first/only cable)
    set state(CABLE) [::hwaxi::opt $opts cable \
        [expr {[info exists ::env(RGBRN_JTAG_SERIAL)] ? $::env(RGBRN_JTAG_SERIAL) : ""}]]
    set state(DEVICE) [::hwaxi::opt $opts device "xczu9*"]
    set state(TARGET) [::hwaxi::opt $opts target ""]
    ::hwaxi::result_init $name
    ::hwaxi::result_set schema "hwaxi.result/1"
    ::hwaxi::result_set script $script_name
    ::hwaxi::result_set name $name
    ::hwaxi::result_set vivado [::hwjson::jstr [version -short]]
    ::hwaxi::result_set tcl [::hwjson::jstr [info patchlevel]]
    ::hwaxi::result_set started [::hwaxi::iso_now]
    ::hwaxi::result_set dry [expr {$state(DRY) ? 1 : 0}]
    ::hwaxi::result_set url $state(URL)
    ::hwaxi::result_set max_burst_beats $state(MAX_BEATS)
    ::hwaxi::log "==================================================================="
    ::hwaxi::log "$script_name begin: Vivado [version -short], Tcl [info patchlevel], dry=$state(DRY)"
    ::hwaxi::log "cwd=[pwd] outdir=$state(OUTDIR) name=$name max_beats=$state(MAX_BEATS)"
    catch {::hwaxi::log "argv: $::argv"}
}

proc ::hwaxi::finish {status {error_text ""}} {
    variable state
    ::hwaxi::result_set status $status
    ::hwaxi::result_set error $error_text
    if {[catch {::hwaxi::result_emit} e]} {
        catch {puts "RESULT_JSON: {\"schema\":\"hwaxi.result/1\",\"status\":\"ERROR\",\"error\":\"result emit failed\"}"}
        ::hwaxi::log "result emit failed: $e"
    }
    set code 0
    if {$status ni {PASS DRY_RUN}} { set code 1 }
    ::hwaxi::log "==== $state(SCRIPT) finished: $status (exit code $code) ===="
    if {[info exists state(LOGCH)] && $state(LOGCH) ne ""} {
        catch {close $state(LOGCH)}
        set state(LOGCH) ""
    }
    catch {puts "RESULT: $status"}
    return $code
}

# =============================================================================
# hardware manager bring-up (all commands verified against Vivado 2025.2 help)
# =============================================================================
proc ::hwaxi::require_command {cmd} {
    if {[llength [info commands $cmd]] == 0} {
        error "required Vivado Tcl command not available: $cmd"
    }
}

proc ::hwaxi::check_commands {} {
    variable state
    if {$state(DRY)} { return }
    set missing {}
    foreach c {
        open_hw_manager connect_hw_server disconnect_hw_server current_hw_server
        open_hw_target close_hw_target get_hw_targets current_hw_target get_hw_devices
        current_hw_device program_hw_devices refresh_hw_device get_hw_axis
        reset_hw_axi create_hw_axi_txn delete_hw_axi_txn run_hw_axi
        get_hw_axi_txns report_hw_axi_txn get_property set_property list_property
    } {
        if {[llength [info commands $c]] == 0} { lappend missing $c }
    }
    if {[llength $missing]} {
        error "hardware-manager commands missing after open_hw_manager: $missing"
    }
    ::hwaxi::log "required hardware-manager Tcl commands present"
}

proc ::hwaxi::hw_open_manager {} {
    variable state
    if {$state(DRY)} { ::hwaxi::log "DRY open_hw_manager"; return }
    # NOTE (verified in Vivado 2025.2 batch mode): the hardware-manager Tcl
    # commands are NOT registered until the first hardware command is invoked;
    # Vivado's 'unknown' handler lazy-loads the hardware feature then.  So do
    # not test [info commands open_hw_manager] before calling it - just call it
    # (batch mode documented: "this step can be skipped ... in batch or Tcl
    # mode"), then verify the complete command set.
    if {[catch {open_hw_manager} msg]} {
        ::hwaxi::log "open_hw_manager returned: $msg (continuing, batch may auto-load on first use)"
    } else {
        ::hwaxi::log "open_hw_manager"
    }
    ::hwaxi::check_commands
}

proc ::hwaxi::hw_connect {} {
    variable state
    if {$state(DRY)} { ::hwaxi::log "DRY connect_hw_server -url $state(URL)"; return "" }
    set t0 [clock milliseconds]
    ::hwaxi::log "connect_hw_server -url $state(URL)"
    connect_hw_server -url $state(URL)
    ::hwaxi::log "connected to [current_hw_server] in [expr {[clock milliseconds] - $t0}] ms"
    set all [get_hw_targets]
    if {![llength $all]} { error "no hw_targets found on [current_hw_server]" }
    ::hwaxi::log "hw_targets: [join $all {, }]"
    set cands {}
    foreach t $all {
        set nm [get_property NAME $t]
        set op [get_property -quiet IS_OPENED $t]
        set dc [get_property -quiet DEVICE_COUNT $t]
        ::hwaxi::log "  target $nm opened=$op device_count=$dc"
        if {$state(TARGET) ne ""} {
            if {[string match $state(TARGET) $nm]} { lappend cands $t }
        } elseif {$state(CABLE) ne ""} {
            if {[string match "*$state(CABLE)*" $nm]} { lappend cands $t }
        } else {
            lappend cands $t
        }
    }
    if {![llength $cands]} {
        error "no matching hw_target (target filter '$state(TARGET)', cable '$state(CABLE)'); available: $all"
    }
    if {[llength $cands] > 1} {
        ::hwaxi::log "WARNING: [llength $cands] targets match, using the first one"
    }
    set target [lindex $cands 0]
    current_hw_target $target
    set state(TARGET_OBJ) $target
    if {[get_property -quiet IS_OPENED $target]} {
        ::hwaxi::log "target already open: [get_property NAME $target]"
    } else {
        ::hwaxi::log "open_hw_target [get_property NAME $target]"
        open_hw_target $target
    }
    ::hwaxi::result_set target [get_property NAME $target]
    return $target
}

proc ::hwaxi::hw_select_device {} {
    variable state
    if {$state(DRY)} { ::hwaxi::log "DRY select xczu9 PL device"; return "" }
    set devs [get_hw_devices]
    if {![llength $devs]} { error "no hw_devices on the open target" }
    ::hwaxi::log "hw_devices: [join $devs {, }]"
    foreach d $devs {
        ::hwaxi::log [format "  device %s part=%s idcode=%s" \
            [get_property NAME $d] \
            [get_property -quiet PART $d] \
            [get_property -quiet IDCODE_HEX $d]]
    }
    set chosen ""
    set filter $state(DEVICE)
    if {$filter ne ""} {
        set cand [get_hw_devices $filter]
        if {[llength $cand]} { set chosen [lindex $cand 0] }
    }
    if {$chosen eq ""} {
        foreach d $devs {
            set part [get_property -quiet PART $d]
            set name [get_property -quiet NAME $d]
            if {[string match -nocase "xczu9*" $part] && ![string match -nocase "arm_dap*" $name]} {
                set chosen $d
                break
            }
        }
    }
    if {$chosen eq ""} {
        error "no xczu9eg PL device found on target (see hw_devices above); refusing to use an ARM DAP device"
    }
    set cname [get_property NAME $chosen]
    if {[string match -nocase "arm_dap*" $cname]} {
        error "selected device '$cname' is the ARM DAP; refusing (expected xczu9_0)"
    }
    current_hw_device $chosen
    set state(DEV_OBJ) $chosen
    ::hwaxi::log "current_hw_device: $cname  part=[get_property -quiet PART $chosen]  idcode=[get_property -quiet IDCODE_HEX $chosen]"
    ::hwaxi::result_set device $cname
    ::hwaxi::result_set device_part [get_property -quiet PART $chosen]
    ::hwaxi::result_set device_idcode [get_property -quiet IDCODE_HEX $chosen]
    return $chosen
}

proc ::hwaxi::hw_program {bitfile ltxfile} {
    variable state
    if {$state(DRY)} {
        ::hwaxi::log "DRY program_hw_devices bit=$bitfile ltx=$ltxfile"
        return
    }
    set dev [current_hw_device]
    if {$dev eq ""} { error "no current hw_device" }
    if {![file exists $bitfile]} { error "bitstream file not found: $bitfile" }
    set bitfile [file normalize $bitfile]
    ::hwaxi::log "set_property PROGRAM.FILE {$bitfile} [get_property NAME $dev]"
    set_property PROGRAM.FILE $bitfile $dev
    if {$ltxfile ne ""} {
        if {[file exists $ltxfile]} {
            set ltxfile [file normalize $ltxfile]
            ::hwaxi::log "set_property PROBES.FILE {$ltxfile}"
            set_property PROBES.FILE $ltxfile $dev
        } else {
            ::hwaxi::log "WARNING: probes file not found: $ltxfile (continuing without)"
        }
    }
    ::hwaxi::log "program_hw_devices (bitstream [file size $bitfile] bytes)"
    set t0 [clock milliseconds]
    program_hw_devices $dev
    ::hwaxi::log "program_hw_devices returned after [expr {[clock milliseconds] - $t0}] ms"
    ::hwaxi::log "refresh_hw_device -update_hw_probes false"
    refresh_hw_device -update_hw_probes false $dev
}

proc ::hwaxi::hw_find_axi {} {
    variable state
    if {$state(DRY)} { ::hwaxi::log "DRY get_hw_axis"; return "" }
    set axes {}
    for {set attempt 1} {$attempt <= 6} {incr attempt} {
        set axes [get_hw_axis]
        if {[llength $axes]} { break }
        ::hwaxi::log "no hw_axi objects yet (attempt $attempt/6); refresh_hw_device + retry"
        catch {refresh_hw_device -update_hw_probes false [current_hw_device]}
        ::hwaxi::sleep_ms 500
    }
    if {![llength $axes]} {
        error "JTAG-to-AXI master (hw_axi) not found after programming; check that the .bit contains jtag_axi and the JTAG chain device is xczu9_0"
    }
    foreach a $axes {
        ::hwaxi::log "  hw_axi [get_property NAME $a] protocol=[get_property -quiet PROTOCOL $a]"
    }
    set axi [lindex $axes 0]
    set state(AXI) $axi
    ::hwaxi::result_set hw_axi [get_property NAME $axi]
    ::hwaxi::result_set hw_axi_protocol [get_property -quiet PROTOCOL $axi]
    if {[catch {report_property -all $axi} rp]} {
        ::hwaxi::log "hw_axi property report unavailable: $rp"
    } else {
        ::hwaxi::log "hw_axi properties: [string map [list "\n" " | "] $rp]"
    }
    return $axi
}

proc ::hwaxi::hw_reset_axi {} {
    variable state
    if {$state(DRY)} { ::hwaxi::log "DRY reset_hw_axi"; return }
    if {$state(AXI) eq ""} { error "no hw_axi object selected" }
    ::hwaxi::log "reset_hw_axi [get_property NAME $state(AXI)]"
    reset_hw_axi $state(AXI)
}

# full bring-up used by both scripts
proc ::hwaxi::open_board {opts} {
    variable state
    set bit [::hwaxi::opt $opts bit ""]
    set ltx [::hwaxi::opt $opts ltx ""]
    if {$bit ne ""} { ::hwaxi::result_set bit $bit }
    if {$ltx ne ""} { ::hwaxi::result_set ltx $ltx }
    ::hwaxi::hw_open_manager
    ::hwaxi::hw_connect
    ::hwaxi::hw_select_device
    if {$state(DRY)} {
        ::hwaxi::hw_program $bit $ltx
        ::hwaxi::hw_find_axi
        ::hwaxi::hw_reset_axi
        return
    }
    if {[::hwaxi::opt_flag $opts no-program]} {
        ::hwaxi::log "no-program: keeping the PL configuration, refreshing the device instead"
        catch {refresh_hw_device -update_hw_probes false [current_hw_device]}
    } else {
        if {$bit eq ""} { error "-bit is required unless -no-program 1 is given" }
        ::hwaxi::hw_program $bit $ltx
    }
    ::hwaxi::hw_find_axi
    ::hwaxi::hw_reset_axi
}

proc ::hwaxi::end_board {} {
    variable state
    if {$state(DRY)} { return }
    catch {close_hw_target}
    catch {disconnect_hw_server}
}

# =============================================================================
# AXI transactions
# =============================================================================
proc ::hwaxi::_txn_status_check {txn direction} {
    variable state
    set props {}
    foreach p {STATUS.RRESP STATUS.BRESP STATUS.AXI_READ_BUSY STATUS.AXI_READ_DONE STATUS.AXI_WRITE_BUSY STATUS.AXI_WRITE_DONE} {
        set v [::hwaxi::prop $p $txn]
        if {$v eq ""} { continue }
        lappend props "$p=$v"
        set lv [string toupper $v]
        if {[string match "*SLVERR*" $lv] || [string match "*DECERR*" $lv] || \
            [string match "*TIMEOUT*" $lv] || [string match "*ERROR*" $lv] || \
            [string match "*FAIL*" $lv]} {
            error "AXI $direction transaction failed: $p=$v"
        }
    }
    if {[llength $props] && !$state(STATUS_LOGGED)} {
        set state(STATUS_LOGGED) 1
        ::hwaxi::log "transaction status properties (first txn): [join $props {, }]"
    }
}

# Read one AXI burst of <len> 32-bit data words.  Returns a list of unsigned
# 32-bit integers in bus order.  Raises an error on any transaction failure.
proc ::hwaxi::_read_burst {addr len} {
    variable state
    if {$state(DRY)} { error "DRY mode: hardware read burst attempted at [::hwaxi::hex32 $addr]" }
    if {$len < 1 || $len > 256} { error "invalid AXI burst length $len (1..256)" }
    if {$state(AXI) eq ""} { error "no hw_axi object selected" }
    set ahex [::hwaxi::hex32 $addr]
    set txn [create_hw_axi_txn -force -type read -address $ahex -len $len $state(TXN_RD) $state(AXI)]
    incr state(BURSTS)
    if {$state(VERBOSE_HW) || $state(BURSTS) <= 3 || ([expr {$state(BURSTS) % 16}]) == 0} {
        ::hwaxi::log "    read_burst addr=$ahex len=$len (#$state(BURSTS))"
    }
    run_hw_axi $txn
    if {!$state(PROPS_DUMPED)} {
        set state(PROPS_DUMPED) 1
        if {[catch {list_property $txn} lp]} {
            ::hwaxi::log "list_property of hw_axi_txn failed: $lp"
        } else {
            ::hwaxi::log "hw_axi_txn properties: $lp"
        }
        catch {::hwaxi::log "first txn report: [string map [list "\n" " | "] [report_hw_axi_txn -t x4 -w 1024 $txn]]"}
    }
    ::hwaxi::_txn_status_check $txn read
    return [::hwaxi::_txn_data $txn $len]
}

proc ::hwaxi::_write_burst {addr words} {
    variable state
    if {$state(DRY)} { error "DRY mode: hardware write burst attempted at [::hwaxi::hex32 $addr]" }
    set len [llength $words]
    if {$len < 1 || $len > 256} { error "invalid AXI burst length $len (1..256)" }
    if {$state(AXI) eq ""} { error "no hw_axi object selected" }
    set ahex [::hwaxi::hex32 $addr]
    set data {}
    foreach w $words { lappend data [::hwaxi::hex32 [expr {$w & 0xFFFFFFFF}]] }
    set txn [create_hw_axi_txn -force -type write -address $ahex -data $data -len $len $state(TXN_WR) $state(AXI)]
    incr state(BURSTS)
    if {$state(VERBOSE_HW) || $state(BURSTS) <= 3 || ([expr {$state(BURSTS) % 16}]) == 0} {
        ::hwaxi::log "    write_burst addr=$ahex len=$len (#$state(BURSTS))"
    }
    run_hw_axi $txn
    ::hwaxi::_txn_status_check $txn write
    return $len
}

# Extract the read data words of a transaction.  Primary path is the DATA
# property of the hw_axi_txn object; fallback is the formatted
# report_hw_axi_txn output (documented in the 2025.2 help text).  A read that
# does not return exactly <expected> words is an explicit error.
# Parse the DATA property of a read transaction.
# Verified on hardware (Vivado 2025.2, jtag_axi, 2026-11-21): for -len N the
# DATA property is ONE concatenated hex string with 8 hex digits per 32-bit
# beat, in DESCENDING beat order (last beat first).  Example, IQ BRAM words
# 0..3 = {11111111 22222222 33333333 44444444}, read -len 4 at 0x0:
#     get_property DATA  -> "44444444333333332222222211111111"
#     report_hw_axi_txn  -> "       0  11111111 22222222 33333333 44444444"
# A per-word Tcl-list format is also accepted in case a future tool version
# changes to that (then the words are already in bus order).
proc ::hwaxi::_prop_words {raw expected} {
    set cleaned [string map [list " " "" "\t" "" "\r" "" "\n" "" "," "" \
        "\{" "" "\}" "" "\[" "" "\]" "" "_" ""] $raw]
    if {[regexp {^0[xX]([0-9a-fA-F]+)$} $cleaned -> hexonly]} { set cleaned $hexonly }
    if {[regexp {^[0-9a-fA-F]+$} $cleaned] && [string length $cleaned] == (8 * $expected)} {
        set words {}
        for {set i [expr {$expected - 1}]} {$i >= 0} {incr i -1} {
            set off [expr {8 * $i}]
            lappend words [expr "0x[string range $cleaned $off [expr {$off + 7}]]"]
        }
        return $words
    }
    set toks [::hwaxi::_hex_words $raw]
    if {[llength $toks] == $expected} { return $toks }
    return {}
}

# Parse report_hw_axi_txn output: one line per data row, "<address> <word> <word> ..."
# words in ASCENDING bus order (the address token is dropped).
proc ::hwaxi::_report_words {rep expected} {
    set words {}
    foreach line [split $rep "\n"] {
        set toks {}
        foreach tok [split [string trim $line] " \t"] {
            set tok [string trim $tok]
            if {[regexp {^[0-9a-fA-F]{1,8}$} $tok]} { lappend toks $tok }
        }
        if {[llength $toks] < 2} { continue }
        foreach t [lrange $toks 1 end] { lappend words [expr "0x$t"] }
    }
    if {[llength $words] >= $expected} {
        return [lrange $words [expr {[llength $words] - $expected}] end]
    }
    return $words
}

# Extract the read data words of a transaction in bus order.
# Primary path: the DATA property of the hw_axi_txn object (with the multi-beat
# blob handling above).  Fallback: formatted report_hw_axi_txn output.  A read
# that does not return exactly <expected> words is an explicit error.
proc ::hwaxi::_txn_data {txn expected} {
    variable state
    set raw ""
    set prop_words {}
    foreach pname {DATA RDATA READ_DATA AXI_DATA} {
        set raw [::hwaxi::prop $pname $txn]
        if {$raw eq ""} { continue }
        set prop_words [::hwaxi::_prop_words $raw $expected]
        if {[llength $prop_words] == $expected} {
            if {$expected > 1 && !$state(DATA_LOGGED)} {
                set state(DATA_LOGGED) 1
                ::hwaxi::log "first multi-beat read: property $pname raw has [string length $raw] chars for $expected words -> parsed OK (concatenated 8-hex-digit beats, descending order)"
            }
            return $prop_words
        }
        ::hwaxi::log "property $pname returned [llength $prop_words] usable words, expected $expected (raw chars=[string length $raw])"
    }
    set rep ""
    if {![catch {report_hw_axi_txn -t x4 -w 1024 $txn} rep]} {
        ::hwaxi::log "report_hw_axi_txn fallback: [string map [list "\n" " | "] $rep]"
        set words [::hwaxi::_report_words $rep $expected]
        if {[llength $words] == $expected} { return $words }
        ::hwaxi::log "report_hw_axi_txn fallback returned [llength $words] words, expected $expected"
    } else {
        ::hwaxi::log "report_hw_axi_txn failed: $rep"
    }
    error "cannot retrieve read data from hw_axi transaction: expected $expected 32-bit words (DATA property gave [llength $prop_words]) -- see log for report output"
}

proc ::hwaxi::_hex_words {raw} {
    set out {}
    set cleaned [string map [list "," " " ";" " " "\[" " " "\]" " " "\{" " " "\}" " " "\r" " " "\n" " " "\t" " "] $raw]
    foreach tok $cleaned {
        set t [string trim $tok]
        if {$t eq ""} { continue }
        if {[regexp {^0[xX]([0-9a-fA-F]+)$} $t -> hex]} { set t $hex }
        if {![regexp {^[0-9a-fA-F]+$} $t]} { continue }
        if {[string length $t] > 8} {
            error "read word '$t' is wider than 32 bits; unexpected DATA format"
        }
        lappend out [expr "0x$t"]
    }
    return $out
}

proc ::hwaxi::_hex_words_from_report {rep expected} {
    # Tolerant fallback parser for report_hw_axi_txn output.  Prefer the data
    # after a "DATA" marker; otherwise use the last <expected> 8-hex-digit
    # tokens of the report.
    set words {}
    foreach line [split $rep "\n"] {
        if {[regexp -nocase {data\s*[:=]?\s*(.*)$} $line -> tail]} {
            set cand [::hwaxi::_hex_words $tail]
            if {[llength $cand] >= $expected} {
                return [lrange $cand [expr {[llength $cand] - $expected}] end]
            }
            foreach w $cand { lappend words $w }
        }
    }
    if {[llength $words] == $expected} { return $words }
    set all {}
    foreach tok [regexp -all -inline {[0-9a-fA-F]{8}} $rep] {
        lappend all [expr "0x$tok"]
    }
    if {[llength $all] > $expected} {
        return [lrange $all [expr {[llength $all] - $expected}] end]
    }
    return $all
}

proc ::hwaxi::read_words {addr count {chunk 0}} {
    variable state
    set addr [::hwaxi::to_int $addr]
    set count [::hwaxi::to_int $count]
    if {$count < 0} { error "read_words: negative word count $count" }
    if {$chunk <= 0 || $chunk > $state(MAX_BEATS)} { set chunk $state(MAX_BEATS) }
    set words {}
    set offset 0
    while {$offset < $count} {
        set n [expr {min($chunk, $count - $offset)}]
        set a [expr {$addr + 4 * $offset}]
        set got [::hwaxi::_read_burst $a $n]
        if {[llength $got] != $n} {
            error "short read at address [::hwaxi::hex32 $a]: expected $n words, got [llength $got]"
        }
        foreach w $got { lappend words $w }
        incr offset $n
    }
    return $words
}

proc ::hwaxi::write_words {addr words {chunk 0}} {
    variable state
    set addr [::hwaxi::to_int $addr]
    set total [llength $words]
    if {$chunk <= 0 || $chunk > $state(MAX_BEATS)} { set chunk $state(MAX_BEATS) }
    set offset 0
    while {$offset < $total} {
        set n [expr {min($chunk, $total - $offset)}]
        set a [expr {$addr + 4 * $offset}]
        set slice [lrange $words $offset [expr {$offset + $n - 1}]]
        ::hwaxi::_write_burst $a $slice
        incr offset $n
    }
    return $total
}

proc ::hwaxi::read32 {addr} {
    set words [::hwaxi::read_words $addr 1 1]
    return [lindex $words 0]
}

proc ::hwaxi::write32 {addr value} {
    ::hwaxi::write_words $addr [list [expr {[::hwaxi::to_int $value] & 0xFFFFFFFF}]] 1
    return 1
}

# Read 64-bit records written by the DMA as 32-bit halves:
#   word at A = R[31:0], word at A+4 = R[63:32]
proc ::hwaxi::read_records {addr count} {
    set words [::hwaxi::read_words $addr [expr {2 * $count}]]
    return [::hwaxi::words_to_records $words]
}

proc ::hwaxi::words_to_records {words} {
    if {[llength $words] % 2} {
        error "record stream has odd 32-bit word count [llength $words]; cannot pair halves"
    }
    set recs {}
    foreach {lo hi} $words {
        lappend recs [expr {$lo + $hi * 0x100000000}]
    }
    return $recs
}

proc ::hwaxi::write_records_file {path recs} {
    set fh [open $path w]
    set n 0
    foreach r $recs {
        puts $fh [::hwaxi::hex64 $r]
        incr n
    }
    close $fh
    return $n
}

proc ::hwaxi::read_words_file {path} {
    set fh [open $path r]
    set words {}
    while {[gets $fh line] >= 0} {
        set t [string trim $line]
        if {$t eq "" || [string match "#*" $t]} { continue }
        if {![regexp {^(?:0[xX])?([0-9a-fA-F]{1,8})$} $t -> hex]} {
            close $fh
            error "invalid 32-bit hex word in $path: '$t'"
        }
        lappend words [expr "0x$hex"]
    }
    close $fh
    return $words
}

# Poll a register until (value & mask) == wanted.  Returns a Tcl dict:
#   ok 0/1, value <last read>, polls <n>, elapsed_ms <n>, addr <hex>
proc ::hwaxi::poll_reg {addr mask wanted timeout_ms {interval_ms 20}} {
    set addr_i [::hwaxi::to_int $addr]
    set mask_i [::hwaxi::to_int $mask]
    set wanted_i [::hwaxi::to_int $wanted]
    set t0 [clock milliseconds]
    set polls 0
    set last 0
    while {1} {
        set last [::hwaxi::read32 $addr_i]
        incr polls
        if {($last & $mask_i) == $wanted_i} {
            return [dict create ok 1 value $last polls $polls \
                elapsed_ms [expr {[clock milliseconds] - $t0}] addr [::hwaxi::hex32 $addr_i]]
        }
        set elapsed [expr {[clock milliseconds] - $t0}]
        if {$elapsed >= $timeout_ms} {
            return [dict create ok 0 value $last polls $polls elapsed_ms $elapsed \
                addr [::hwaxi::hex32 $addr_i]]
        }
        ::hwaxi::sleep_ms $interval_ms
    }
}

