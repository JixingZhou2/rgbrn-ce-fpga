# ps_json.tcl -- minimal JSON reader/writer for Tcl 8.6 (no packages).
#
# Copied from the project's own PS-free harness
#   verification/jtag_axi_20261121/harness/hwaxi_lib.tcl, namespace ::hwjson (lines 66-291),
# with the namespace renamed to ::psjson.  Parsing logic unchanged except two speed fixes:
# ::psjson::_number scans a 64-character window (not the whole remainder) and ::psjson::parse
# frees the input text afterwards.  Pure Tcl: no hardware commands.
#
#   ::psjson::parse <text>        -> Tcl value (object -> dict, array -> list)
#   ::psjson::jobj k v ...        tagged object for writing
#   ::psjson::jarr v ...          tagged array
#   ::psjson::jstr s              force a JSON string
#   ::psjson::write <tagged>      -> JSON text

namespace eval ::psjson {
    variable _t ""
    variable _n 0
    variable _i 0
}

proc ::psjson::_peek {} {
    variable _t
    variable _n
    variable _i
    if {$_i >= $_n} { return "" }
    return [string index $_t $_i]
}

proc ::psjson::_skipws {} {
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

proc ::psjson::_err {msg} {
    variable _t
    variable _i
    set near [string range $_t $_i [expr {$_i + 60}]]
    error "JSON parse error: $msg at offset $_i near ($near)"
}

proc ::psjson::parse {text} {
    variable _t
    variable _n
    variable _i
    set _t $text
    set _n [string length $text]
    set _i 0
    ::psjson::_skipws
    set v [::psjson::_value]
    ::psjson::_skipws
    if {$_i < $_n} { ::psjson::_err "trailing characters" }
    set _t ""
    return $v
}

proc ::psjson::_value {} {
    variable _i
    set c [::psjson::_peek]
    switch -- $c {
        "\{"  { return [::psjson::_object] }
        "\["  { return [::psjson::_array] }
        "\""  { return [::psjson::_string] }
        "t"   { ::psjson::_literal "true";  return 1 }
        "f"   { ::psjson::_literal "false"; return 0 }
        "n"   { ::psjson::_literal "null";  return "" }
        ""    { ::psjson::_err "unexpected end of input" }
        default {
            if {$c eq "-" || [string is digit -strict $c]} {
                return [::psjson::_number]
            }
            ::psjson::_err "unexpected character '$c'"
        }
    }
}

proc ::psjson::_literal {word} {
    variable _t
    variable _i
    set got [string range $_t $_i [expr {$_i + [string length $word] - 1}]]
    if {$got ne $word} { ::psjson::_err "expected literal '$word' got '$got'" }
    incr _i [string length $word]
}

proc ::psjson::_number {} {
    variable _t
    variable _i
    set rest [string range $_t $_i [expr {$_i + 63}]]
    if {![regexp {^-?(0|[1-9][0-9]*)(\.[0-9]+)?([eE][-+]?[0-9]+)?} $rest m]} {
        ::psjson::_err "invalid number"
    }
    incr _i [string length $m]
    return $m
}

proc ::psjson::_string {} {
    variable _t
    variable _n
    variable _i
    if {[::psjson::_peek] ne "\""} { ::psjson::_err "expected string" }
    incr _i
    set out ""
    while {1} {
        if {$_i >= $_n} { ::psjson::_err "unterminated string" }
        set c [string index $_t $_i]
        incr _i
        if {$c eq "\""} { return $out }
        if {$c eq "\\"} {
            if {$_i >= $_n} { ::psjson::_err "unterminated escape" }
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
                        ::psjson::_err "bad unicode escape"
                    }
                    append out [format %c [expr "0x$h"]]
                }
                default { ::psjson::_err "bad escape sequence" }
            }
        } else {
            append out $c
        }
    }
}

proc ::psjson::_object {} {
    variable _i
    set d [dict create]
    incr _i
    ::psjson::_skipws
    if {[::psjson::_peek] eq "\}"} { incr _i; return $d }
    while {1} {
        ::psjson::_skipws
        set k [::psjson::_string]
        ::psjson::_skipws
        if {[::psjson::_peek] ne ":"} { ::psjson::_err "expected ':' after object key '$k'" }
        incr _i
        ::psjson::_skipws
        set v [::psjson::_value]
        dict set d $k $v
        ::psjson::_skipws
        set c [::psjson::_peek]
        if {$c eq ","} { incr _i; continue }
        if {$c eq "\}"} { incr _i; break }
        ::psjson::_err "expected comma or close-brace in object"
    }
    return $d
}

proc ::psjson::_array {} {
    variable _i
    set a {}
    incr _i
    ::psjson::_skipws
    if {[::psjson::_peek] eq "\]"} { incr _i; return $a }
    while {1} {
        ::psjson::_skipws
        lappend a [::psjson::_value]
        ::psjson::_skipws
        set c [::psjson::_peek]
        if {$c eq ","} { incr _i; continue }
        if {$c eq "\]"} { incr _i; break }
        ::psjson::_err "expected ',' or ']' in array"
    }
    return $a
}

# --- writer: tagged values (jobj / jarr / jstr) -------------------------------
proc ::psjson::jobj {args} {
    if {[llength $args] % 2} { error "psjson::jobj requires key/value pairs" }
    return [list ::PSJSON_OBJ {*}$args]
}

proc ::psjson::jarr {args} {
    return [list ::PSJSON_ARR {*}$args]
}

proc ::psjson::jstr {s} {
    return [list ::PSJSON_STR $s]
}

proc ::psjson::_tag {v} {
    if {[catch {llength $v} n]} { return "" }
    if {$n < 1} { return "" }
    set first [lindex $v 0]
    if {$first eq "::PSJSON_OBJ" || $first eq "::PSJSON_ARR" || $first eq "::PSJSON_STR"} {
        return $first
    }
    return ""
}

proc ::psjson::escape {s} {
    return [string map [list "\\" "\\\\" "\"" "\\\"" "\n" "\\n" "\r" "\\r" "\t" "\\t" "\b" "\\b" "\f" "\\f"] $s]
}

proc ::psjson::write {v} {
    set tag [::psjson::_tag $v]
    if {$tag eq "::PSJSON_OBJ"} {
        set parts {}
        set rest [lrange $v 1 end]
        foreach {k val} $rest {
            lappend parts "\"[::psjson::escape $k]\":[::psjson::write $val]"
        }
        return "\{[join $parts ,]\}"
    }
    if {$tag eq "::PSJSON_ARR"} {
        set parts {}
        foreach val [lrange $v 1 end] {
            lappend parts [::psjson::write $val]
        }
        return "\[[join $parts ,]\]"
    }
    if {$tag eq "::PSJSON_STR"} {
        return "\"[::psjson::escape [lindex $v 1]]\""
    }
    if {[regexp {^-?(?:0|[1-9][0-9]*)$} $v]} { return $v }
    if {[regexp {^-?(?:0|[1-9][0-9]*)\.[0-9]+(?:[eE][-+]?[0-9]+)?$} $v]} { return $v }
    return "\"[::psjson::escape $v]\""
}
