# probe_txn_format.tcl -- diagnostic: dump the exact DATA property / report format
# of hw_axi read transactions for different burst lengths.  Does NOT program
# the device (-no-program 1) and only touches IQ BRAM word 0..8.
#
# Usage: vivado -mode batch -source probe_txn_format.tcl -tclargs ^
#          -no-program 1 -outdir <dir> -name probe_fmt [-cable ...] [-url ...]
set ::PROBE_HERE [file dirname [file normalize [info script]]]
source [file join $::PROBE_HERE hwaxi_lib.tcl]

set opts [::hwaxi::parse_argv $argv]
set status ERROR
set err ""
if {[catch {
    ::hwaxi::begin $opts probe_txn_format
    ::hwaxi::open_board $opts
    set axi $::hwaxi::state(AXI)
    set pattern {0x11111111 0x22222222 0x33333333 0x44444444 0x55555555 0x66666666 0x77777777 0x88888888}
    ::hwaxi::write_words 0x00000000 $pattern
    ::hwaxi::log "PROBE wrote pattern {$pattern} at 0x00000000"
    foreach len {1 2 4 8} {
        set txn [create_hw_axi_txn -force -type read -address 00000000 -len $len probe_rd $axi]
        run_hw_axi $txn
        set d [::hwaxi::prop DATA $txn]
        set rep ""
        catch {set rep [report_hw_axi_txn -t x4 -w 128 $txn]}
        ::hwaxi::log "PROBE len=$len CMD.ADDR=[::hwaxi::prop CMD.ADDR $txn] CMD.LEN=[::hwaxi::prop CMD.LEN $txn] CMD.SIZE=[::hwaxi::prop CMD.SIZE $txn] CMD.BURST=[::hwaxi::prop CMD.BURST $txn] CMD.CACHE=[::hwaxi::prop CMD.CACHE $txn] CMD.ID=[::hwaxi::prop CMD.ID $txn] TYPE=[::hwaxi::prop TYPE $txn]"
        ::hwaxi::log "PROBE len=$len DATA={$d} chars=[string length $d] chunks_of_8=[expr {[string length $d] / 8}]"
        ::hwaxi::log "PROBE len=$len REPORT={[string map [list "\n" " | "] $rep]}"
        catch {delete_hw_axi_txn $txn}
    }
    set status PASS
} e]} {
    set err $e
    catch {::hwaxi::log "PROBE ERROR: $e"}
    catch {::hwaxi::log "errorInfo: $::errorInfo"}
}
catch {::hwaxi::end_board}
set code [::hwaxi::finish $status $err]
exit $code
