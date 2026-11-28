# Wrapper for the UNCHANGED route_from_synth.tcl of the channel-first flow.
# It only caps the Vivado thread count (shared machine, memory) and then sources the original script.
# usage: vivado -mode batch -source route_wrapper.tcl -tclargs -input <synthesized.dcp> -period <ns> -out <fresh dir>
# thread count comes from the environment variable CF_MAXTHREADS (default 4)
# route_from_synth.tcl is looked up in hardware/openwifi-hw-cf2r2/channel_first/scripts (repository root = 2 levels
# above this script's directory).
set n 4
if {[info exists ::env(CF_MAXTHREADS)]} {set n $::env(CF_MAXTHREADS)}
set_param general.maxThreads $n
puts "CF-ROUTE-WRAPPER: general.maxThreads=$n"
set here [file dirname [file normalize [info script]]]
source -notrace [file join $here .. .. hardware openwifi-hw-cf2r2 channel_first scripts route_from_synth.tcl]