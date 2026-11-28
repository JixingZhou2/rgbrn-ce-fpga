# Reproduces the build.tcl output-path policy check on a transient junction.
# Measured with the packaged Vivado 2025.2 batch Tcl engine:
#   [file normalize] resolves an NTFS junction to its target path, so an -out
#   directory reached through a junction is seen outside the packaged tree and
#   build.tcl rejects it ("Build output must be in the new project, the
#   repository 4_fpga directory, or workspace verification").
#
# Usage: vivado -mode batch -source path_policy_probe.tcl -tclargs <junction-directory>
# (create the junction first, e.g. with: New-Item -ItemType Junction -Path <junction> -Target <dir>)
set j [expr {[llength $argv] > 0 ? [lindex $argv 0] : "synth_probe"}]
puts "PROBE_IN:     $j"
puts "PROBE_NORMALIZE: [file normalize $j]"
puts "PROBE_EXISTS: [file exists $j]"
exit
