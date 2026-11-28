# Export the frozen, already synthesized core for assembly under a board clock.
# No RTL is re-synthesized and no constraint from the OOC model is reused.
set root [file dirname [file dirname [file normalize [info script]]]]
if {[file tail $root] ne "channel_first" || [file tail [file dirname $root]] ne "openwifi-hw-cf2r2"} {error "CF2 export requires the independent openwifi-hw-cf2r2 tree"}
set opts [dict create -input {} -out {} -whole-only 0 -internal-timing 1]
if {[llength $argv] % 2} {error "Expected -input synthesized.dcp -out fresh_directory"}
foreach {key value} $argv {
    if {![dict exists $opts $key]} {error "Unknown option: $key"}
    dict set opts $key $value
}
set input [file normalize [dict get $opts -input]]
set whole_only [dict get $opts -whole-only]
if {$whole_only ni {0 1}} {error "-whole-only must be 0 or 1"}
set internal_timing [dict get $opts -internal-timing]
if {$internal_timing ni {0 1}} {error "-internal-timing must be 0 or 1"}
if {![file isfile $input]} {error "Input checkpoint is missing"}
if {[dict get $opts -out] eq {}} {error "An explicit fresh output directory is required"}
set out [file normalize [dict get $opts -out]]
if {[file exists $out]} {error "Refusing to overwrite export output: $out"}
set workspace [file dirname [file dirname $root]]
if {[string first [string tolower ${root}/] [string tolower ${out}/]] != 0 &&
    [string first [string tolower [file join $workspace verification]/] [string tolower ${out}/]] != 0} {
    error "Export output must be in the new project or workspace verification"
}
# Portable release: CF_PYTHON (Python 3.11+) is required; the original
# workspace default was a machine-specific Anaconda path.
if {![info exists ::env(CF_PYTHON)] || $::env(CF_PYTHON) eq {}} {error "Set CF_PYTHON to a Python 3.11+ executable"}
set python $::env(CF_PYTHON)
if {![file isfile $python]} {error "CF_PYTHON is not a file: $python"}
set hashcode {import hashlib,sys; print(hashlib.file_digest(open(sys.argv[1],'rb'),'sha256').hexdigest())}
set input_hash [exec $python -E -B -c $hashcode $input]
# Reject baseline DCP/config captures before opening any checkpoint.
set cf2_config_check {
import json,sys
from pathlib import Path
root,source=map(Path,sys.argv[1:])
sys.path.insert(0,str(root/'scripts'))
from cf2_architecture import require_architecture,require_core_paths,require_tree
require_tree(root)
config=require_architecture(json.loads((source/'build_config.json').read_text()),'build_config')
manifest=require_architecture(json.loads((source/'source_manifest.json').read_text()),'source_manifest')
assert config['interface']=='stream' and config['synthesis_top']=='cf_profile_top'
paths=[Path(row['source']) for row in manifest['files'] if Path(row['source']).is_relative_to(root/'rtl')]
require_core_paths(paths,root)
print('CF2-EXPORT-ARCHITECTURE-PASS')
}
puts [exec $python -E -B -c $cf2_config_check $root [file dirname $input]]
file mkdir $out
file mkdir [file join $out reports]
set frozen [file join $out input_synthesized.dcp]
file copy $input $frozen
if {[exec $python -E -B -c $hashcode $frozen] ne $input_hash ||
    [exec $python -E -B -c $hashcode $input] ne $input_hash} {error "Input checkpoint changed during capture"}
foreach name {source_manifest.json build_config.json pipeline_source_comparison.json} {
    set source [file join [file dirname $input] $name]
    if {[file isfile $source]} {file copy $source [file join $out $name]}
}
file copy [info script] [file join $out export_workflow.tcl]
open_checkpoint $frozen
if {[llength [get_cells -quiet -hier -filter {IS_BLACKBOX == 1}]]} {error "Input checkpoint contains unresolved black boxes"}
if {[llength [get_clocks -quiet clk]] != 1} {error "Expected one input OOC clock named clk"}
set child [get_cells -quiet u_core]
if {[llength $child] != 1 || ![string match ce_cf_stream* [get_property REF_NAME $child]]} {
    error "Expected the stream core at cf_profile_top/u_core"
}
report_property $child -file [file join $out reports child_properties.rpt]
report_utilization -file [file join $out reports utilization_synth_flat.rpt]
set regs [all_registers -clock clk -cells]
if {[llength $regs] == 0} {error "No clocked registers found in synthesized core"}
set setup null
set hold null
set timing_status NOT_REQUESTED
# Export does not sign off timing. A caller that already has bound synthesis
# reports may omit these expensive, repeated register-to-register queries.
# Missing measurements remain JSON null, never fabricated zero/positive slack.
if {$internal_timing} {
    report_timing -from $regs -to $regs -delay_type max -path_type full_clock_expanded -max_paths 20 -file [file join $out reports internal_setup_synth.rpt]
    report_timing -from $regs -to $regs -delay_type min -path_type full_clock_expanded -max_paths 20 -file [file join $out reports internal_hold_synth.rpt]
    set setup [get_property SLACK [get_timing_paths -from $regs -to $regs -delay_type max -max_paths 1]]
    set hold [get_property SLACK [get_timing_paths -from $regs -to $regs -delay_type min -max_paths 1]]
    set timing_status GENERATED_POST_SYNTHESIS_ONLY
}
set register_count [llength $regs]
set ram18 [llength [get_cells -quiet -hier -filter {REF_NAME == RAMB18E2}]]
set ram36 [llength [get_cells -quiet -hier -filter {REF_NAME == RAMB36E2}]]
set dsp [llength [get_cells -quiet -hier -filter {REF_NAME == DSP48E2}]]
set ff [llength [get_cells -quiet -hier -filter {REF_NAME =~ FD*}]]
set lut [llength [get_cells -quiet -hier -filter {REF_NAME =~ LUT*}]]
set cf2_default_profile [exec $python -E -B -c {import json,sys; print(int(json.load(open(sys.argv[1]))['banks']==[64,4]*7+[64]))} [file join $out build_config.json]]
if {$cf2_default_profile && $ram18+2*$ram36 != 1080} {
    error "The actual CF2 B64/M4 checkpoint does not contain 1080 RAM18 equivalents"
}
reset_timing -invalid -clock_reservation
foreach port [get_ports] {
    if {[get_property HD.CLK_SRC $port] ne {}} {reset_property HD.CLK_SRC $port}
}
if {[llength [get_clocks -quiet]] != 0} {error "Clock constraints were not cleared"}
set whole [file join $out cf_profile_top_netlist.dcp]
set sub {}
set sub_hash {}
write_checkpoint -noxdef $whole
write_verilog -mode synth_stub [file join $out cf_profile_top_stub.v]
# -noxdef deliberately excludes placement/routing data. Vivado's general
# non-reconfigurable-cell warning is retained in the log for review.
if {!$whole_only} {
    set sub [file join $out ce_cf_stream_netlist.dcp]
    write_checkpoint -noxdef -cell u_core $sub
}
close_design
if {$whole_only} {open_checkpoint $whole} else {open_checkpoint $sub}
if {[llength [get_clocks -quiet]] != 0} {error "Exported checkpoint retained OOC clocks"}
if {[llength [get_cells -quiet -hier -filter {IS_BLACKBOX == 1}]]} {error "Exported checkpoint has unresolved black boxes"}
if {!$whole_only} {write_verilog -mode synth_stub [file join $out ce_cf_stream_stub.v]}
report_property [current_design] -file [file join $out reports exported_design_properties.rpt]
set ph [open [file join $out ports.tsv] w]
puts $ph "name\tdirection"
foreach p [lsort [get_ports]] {puts $ph "$p\t[get_property DIRECTION [get_ports $p]]"}
close $ph
close_design
set whole_hash [exec $python -E -B -c $hashcode $whole]
if {!$whole_only} {set sub_hash [exec $python -E -B -c $hashcode $sub]}
if {[exec $python -E -B -c $hashcode $input] ne $input_hash} {error "Original synthesized checkpoint changed"}
set h [open [file join $out export_result.json] w]
puts $h [format {{"architecture":"channel_first_spatial2_grouped","spatial_lanes":2,"banks_per_lane":true,"engine_pe":[64,64],"engine_owners":[[0,1,2,3],[4,5,6]],"status":"PASS","input_checkpoint":"%s","input_sha256":"%s","whole_checkpoint":"%s","whole_sha256":"%s","stream_checkpoint":"%s","stream_sha256":"%s","timing_constraints_cleared":true,"physical_data_excluded":true,"blackbox_count":0,"clocked_register_count":%d,"RAMB18E2":%d,"RAMB36E2":%d,"DSP48E2":%d,"FF_primitives":%d,"LUT_primitives":%d,"internal_post_synthesis_setup_slack_ns":%s,"internal_post_synthesis_hold_slack_ns":%s,"internal_timing_report_status":"%s","board_timing_not_yet_validated":true}} $input $input_hash $whole $whole_hash $sub $sub_hash $register_count $ram18 $ram36 $dsp $ff $lut $setup $hold $timing_status]
close $h
puts "CF-BOARD-EXPORT-PASS: $out"
