# mk_sys_sim.tcl -- simulation set of the ZCU102 block-design project for tb_system.sv (batch Vivado 2025.2):
#   sim_1 = tb_system.sv (top) + viterbi funcsim netlist (the viterbi xci stays out of simulation, as in the
#   openofdm_rx project: the same netlist all reference dumps were produced with) + include dir of the receiver
#   headers; xelab gets the DPI library of the tree (C++ fixed-point reference of the checker); the block design's
#   simulation targets are generated and the xsim scripts written (launch_simulation -scripts_only).
# log: <out>/mk_sys_sim_log.txt
#
# usage (batch Vivado 2025.2):
#   vivado -mode batch -source mk_sys_sim.tcl -tclargs -project <board project .xpr> \
#          -viterbi <viterbi funcsim netlist .v> -out <log/script directory> [-dpi <ce_dpi directory>]
#   -project  ZCU102 block-design project created by build_zcu102.tcl (PS design, see 4_fpga/rebuild_board.ps1)
#   -viterbi  functional-simulation netlist of the AMD Viterbi IP that the user generated with
#             their own licensed Vivado (it is not distributed with this repository)
#   -dpi      directory with the compiled DPI library "dpi" of the C++ fixed-point reference
#             (default: 3_simulation/rtl_cosim/openwifi-hw-cf2r2/ce_dpi of this repository; build it first)
# Portable release: the workstation-specific project, netlist and output paths of the original
# script became these arguments.
set root [file normalize [file join [file dirname [info script]] .. .. .. ..]]
set rx   $root/ip/openofdm_rx
set prj  ""
set vfs  ""
set out  ""
set dpi  [file normalize [file join $root .. .. 3_simulation rtl_cosim openwifi-hw-cf2r2 ce_dpi]]
if {[llength $argv] % 2} {error "Expected -project/-viterbi/-out/-dpi value pairs"}
foreach {key value} $argv {
    switch -- $key {
        -project {set prj [file normalize $value]}
        -viterbi {set vfs [file normalize $value]}
        -out     {set out [file normalize $value]}
        -dpi     {set dpi [file normalize $value]}
        default  {error "Unknown option: $key"}
    }
}
if {$prj eq "" || $vfs eq "" || $out eq ""} {error "usage: -tclargs -project <xpr> -viterbi <funcsim .v> -out <dir> \[-dpi <dir>\]"}
if {![file isfile $prj]} {error "board project not found: $prj"}
if {![file isfile $vfs]} {error "Viterbi functional netlist not found: $vfs"}
file mkdir $out
set LOGF [open $out/mk_sys_sim_log.txt w]
proc L {m} { global LOGF; puts $LOGF "[clock format [clock seconds] -format {%H:%M:%S}] $m"; flush $LOGF; puts "== $m" }
if {[info exists ::env(NoDefaultCurrentDirectoryInExePath)]} { unset ::env(NoDefaultCurrentDirectoryInExePath) }

L "open $prj"
open_project $prj
L "project [current_project] part [get_property PART [current_project]]"

# ---- viterbi: funcsim netlist in simulation, xci out of simulation ----
set vx [get_files -quiet -all *viterbi_v7_0.xci]
foreach x $vx { catch {set_property USED_IN_SIMULATION 0 $x}; L "viterbi xci $x USED_IN_SIMULATION=[get_property USED_IN_SIMULATION $x]" }

# ---- sim_1 ----
set simf [get_filesets sim_1]
foreach f [list $rx/board_zcu102/sim/tb_system.sv $vfs] {
    if {[llength [get_files -quiet -of_objects $simf [file tail $f]]] == 0} { add_files -fileset sim_1 -norecurse [list $f]; L "added $f" }
}
set_property file_type SystemVerilog [get_files -of_objects $simf tb_system.sv]
set_property top tb_system $simf
set_property top_lib xil_defaultlib $simf
set_property include_dirs [list $rx/verilog] $simf
set_property -name {xsim.elaborate.xelab.more_options} -value "-sv_lib dpi -sv_root \"$dpi\"" -objects $simf
set_property -name {xsim.simulate.runtime} -value {-all} -objects $simf
set_property -name {xsim.simulate.log_all_signals} -value {false} -objects $simf
set_property -name {xsim.elaborate.debug_level} -value {typical} -objects $simf
L "sim top [get_property top $simf], include_dirs [get_property include_dirs $simf]"
L "xelab more_options = [get_property xsim.elaborate.xelab.more_options $simf]"

# ---- block design simulation targets ----
set bdf [get_files system.bd]
if {[catch {generate_target simulation $bdf} e]} { L "generate_target simulation: [string range $e 0 1500]" } else { L "generate_target simulation ok" }
catch {export_ip_user_files -of_objects $bdf -no_script -sync -force -quiet}
catch {export_ip_user_files -of_objects [get_ips] -no_script -sync -force -quiet}
catch {update_compile_order -fileset sources_1}
catch {update_compile_order -fileset sim_1}
set order {}
foreach f [get_files -quiet -compile_order sources -used_in simulation -of_objects $simf] {
    set t [file tail $f]
    if {[string match *ce_core* $t] || [string match *viterbi* $t] || $t eq "chan_est.v" || $t eq "tb_system.sv" || [string match system* $t] || [string match *bridge* $t] || $t eq "openofdm_rx.v"} { lappend order $t }
}
L "compile order (selected): $order"

# ---- xsim scripts ----
catch {close_sim -force}
if {[catch {launch_simulation -scripts_only -simset sim_1} r]} { L "SCRIPTS-FAIL: [string range $r 0 3000]" } else { L "SCRIPTS-OK" }
set xdir [file rootname $prj].sim/sim_1/behav/xsim
foreach f {compile.bat elaborate.bat simulate.bat tb_system_vlog.prj tb_system_vhdl.prj xsim.ini} { L "  $f: [file exists $xdir/$f]" }
if {[file exists $xdir/elaborate.bat]} {
    set fp [open $xdir/elaborate.bat r]; set c [read $fp]; close $fp
    foreach ln [split $c "\n"] { if {[string match "call xelab*" $ln]} { L "xelab line: [string range $ln 0 1500]" } }
}
if {[file exists $xdir/tb_system_vlog.prj]} {
    set fp [open $xdir/tb_system_vlog.prj r]; set c [read $fp]; close $fp
    set n 0
    foreach ln [split $c "\n"] { if {[string match *viterbi* $ln] || [string match *tb_system* $ln] || [string match *ce_core* $ln] || [string match *ps_e* $ln] || [string match *axi_dma* $ln]} { L "  prj: [string trim $ln]" }; incr n }
    L "vlog prj lines: $n"
}
close_project
L "MKSIM-DONE"
close $LOGF
exit 0
