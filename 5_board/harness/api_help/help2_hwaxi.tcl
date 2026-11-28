# help2_hwaxi.tcl -- open the in-process hardware manager (no hw_server connection, no cable access)
# and capture the hw_axi command help + object property lists.
set out [lindex $argv 0]
if {$out eq ""} { set out "hwaxi_help2.txt" }
set fh [open $out w]
puts $fh "Vivado version: [version -short]"
set rc [catch {open_hw_manager} msg]
puts $fh "open_hw_manager rc=$rc msg=$msg"
puts $fh "current_hw_server: [catch {current_hw_server} srv] -> $srv"
proc dump_cmd {fh cmd} {
    puts $fh "========== help $cmd =========="
    set rc [catch {help $cmd} msg]
    if {$rc} { puts $fh "HELP-ERROR: $msg" } else { puts $fh $msg }
    puts $fh ""
}
foreach cmd {
    create_hw_axi_txn run_hw_axi get_hw_axi_txns report_hw_axi_txn
    get_hw_axis get_hw_axes reset_hw_axi reset_hw_axis delete_hw_axi_txn
    open_hw_manager close_hw_manager connect_hw_server disconnect_hw_server
    open_hw_target close_hw_target get_hw_targets get_hw_devices
    current_hw_device program_hw_devices refresh_hw_device
    set_hw_axi_protocol wait_on_hw_axi
} {
    dump_cmd $fh $cmd
}
if {[catch {help -help} msg]} { puts $fh "help -help ERROR: $msg" } else { puts $fh "===== help -help =====\n$msg" }
foreach cls {hw_axi_txn hw_axi hw_device hw_target hw_server} {
    puts $fh "========== list_property -class $cls =========="
    if {[catch {list_property -class $cls} msg]} { puts $fh "ERROR: $msg" } else { puts $fh $msg }
    puts $fh ""
    puts $fh "========== report_property -class $cls =========="
    if {[catch {report_property -class $cls} msg]} { puts $fh "ERROR: $msg" } else { puts $fh $msg }
    puts $fh ""
}
puts $fh "========== info commands hw_* =========="
puts $fh [lsort [lsearch -all -inline -glob [info commands] {*hw_axi*}]]
close $fh
catch {close_hw_manager}
puts "HELP2_DONE $out"
