# help_hwaxi.tcl -- capture Vivado 2025.2 hardware-manager help text for hw_axi commands (no hardware access)
set out [lindex $argv 0]
if {$out eq ""} { set out "hwaxi_help.txt" }
set fh [open $out w]
puts $fh "Vivado version: [version -short]"
puts $fh "Tcl version: [info patchlevel]"
puts $fh ""
proc dump_cmd {fh cmd} {
    puts $fh "========== help $cmd =========="
    set rc [catch {help $cmd} msg]
    if {$rc} { puts $fh "HELP-ERROR: $msg" } else { puts $fh $msg }
    puts $fh ""
}
foreach cmd {
    create_hw_axi_txn run_hw_axi get_hw_axi_txns report_hw_axi_txn
    get_hw_axis get_hw_axes reset_hw_axi reset_hw_axis delete_hw_axi_txn
    open_hw_manager connect_hw_server open_hw_target get_hw_targets
    get_hw_devices current_hw_device program_hw_devices refresh_hw_device
    write_debug_probes get_hw_axis
} {
    dump_cmd $fh $cmd
}
# extra syntax variants
foreach variant {{help -commands} {help -category}} {
    puts $fh "========== $variant =========="
    if {[catch {eval $variant} msg]} { puts $fh "HELP-ERROR: $msg" } else { puts $fh $msg }
    puts $fh ""
}
# hardware object property help that may exist
foreach cmd2 {get_property set_property list_property report_property refresh_hw_axi} {
    dump_cmd $fh $cmd2
}
close $fh
puts "HELP_DONE $out"
