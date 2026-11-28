# help3_hwaxi.tcl -- probe hw_axi_txn property help (no hw_server connection)
set out [lindex $argv 0]
if {$out eq ""} { set out "hwaxi_help3.txt" }
set fh [open $out w]
puts $fh "Vivado version: [version -short]"
catch {open_hw_manager}
proc dump {fh label body} {
    puts $fh "========== $label =========="
    if {[catch {uplevel 1 $body} msg]} { puts $fh "ERROR: $msg" } else { puts $fh $msg }
    puts $fh ""
}
dump $fh "help -class hw_axi_txn"            {help -class hw_axi_txn}
dump $fh "help -class hw_axi_txn -prop *"    {help -class hw_axi_txn -prop *}
dump $fh "help -class hw_axi -prop *"        {help -class hw_axi -prop *}
dump $fh "help -prop DATA -class hw_axi_txn" {help -prop DATA -class hw_axi_txn}
dump $fh "help -prop STATUS -class hw_axi_txn" {help -prop STATUS -class hw_axi_txn}
dump $fh "help -prop SIZE -class hw_axi_txn" {help -prop SIZE -class hw_axi_txn}
dump $fh "help -prop LEN -class hw_axi_txn"  {help -prop LEN -class hw_axi_txn}
dump $fh "help -prop ADDRESS -class hw_axi_txn" {help -prop ADDRESS -class hw_axi_txn}
dump $fh "help -prop PROGRAM.FILE -class hw_device" {help -prop PROGRAM.FILE -class hw_device}
dump $fh "help -prop PROBES.FILE -class hw_device" {help -prop PROBES.FILE -class hw_device}
dump $fh "help -category Hardware" {help -category Hardware}
dump $fh "info commands get_hw_axes" {info commands get_hw_axes}
dump $fh "info commands reset_hw_axis" {info commands reset_hw_axis}
dump $fh "info commands get_hw_axi" {info commands get_hw_axi}
dump $fh "info commands current_hw_target" {info commands current_hw_target}
dump $fh "info commands load_features" {info commands load_features}
close $fh
catch {close_hw_manager}
puts "HELP3_DONE $out"
