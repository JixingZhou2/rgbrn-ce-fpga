# =============================================================================
# build_zcu102.tcl -- ZCU102 block design for the independent channel-first openofdm_rx receiver (Vivado 2025.2)
#
#   PS8 (zcu102 board preset)  M_AXI_HPM0_FPD -> sc_ctrl -> openofdm_rx_0/s00_axi        0xA000_0000 (64K)
#                                                       -> ofdm_rx_dma_bridge_0/s_axi   0xA001_0000 (64K)
#                                                       -> axi_dma_0/S_AXI_LITE         0xA002_0000 (64K)
#                              S_AXI_HP0_FPD  <- sc_mem <- axi_dma_0 M_AXI_MM2S / M_AXI_S2MM (DDR, 40-bit addresses)
#                              pl_ps_irq0     <- {s2mm_introut, mm2s_introut}
#   axi_dma_0 M_AXIS_MM2S (32 bit IQ {I16,Q16}) -> bridge s_axis -> sample_in / sample_in_strobe (1 sample / 5 clocks)
#   bridge m_axis (64 bit event records)        -> axi_dma_0 S_AXIS_S2MM
#   openofdm_rx_0 and ofdm_rx_dma_bridge_0 are RTL module references (the receiver sources of
#   ip/openofdm_rx/verilog, its copied sub-IP, and the pure-SystemVerilog channel-first core)
#   clock: USER_SI570 300 MHz differential -> clk_wiz_0 -> RX/AXI 100 MHz and CE 200/225/250 MHz
#   reset: proc_sys_reset (pl_resetn0, MMCM locked)          LEDs: led_8bits <- bridge
#
#   DCP mode: channel_first/board_impl_<MHz>/zcu102_channel_first.xpr;
#             synth/link/route through channel_first/scripts/implement_board.tcl.
#   RTL mode: ip/openofdm_rx/zcu102_channel_first[_<MHz>].
#   Each project has its own parameter header, six MEM files, and clock profile.
# =============================================================================
set ROOT  [file normalize [file join [file dirname [info script]] .. .. .. ..]]
set RX    $ROOT/ip/openofdm_rx
set BZ    $RX/board_zcu102
set CF    $ROOT/channel_first
set PRJ   zcu102_channel_first
set PDIR  $RX/$PRJ
set OUT   $ROOT/results/zcu102_channel_first
set STAGE prepare
set CE_MODE rtl
set CE_MHZ 200
set PARAMS [file join $RX verilog bnn_params]
set PROJECT_EXPLICIT 0
set OUT_EXPLICIT 0
if {[version -short] ne "2025.2"} {error "Vivado 2025.2 is required for this build"}
if {[llength $argv] % 2} {error "Expected -stage prepare|synth|route and optional -project/-out directory pairs"}
foreach {key value} $argv {
    switch -- $key {
        -stage {set STAGE $value}
        -ce-mode {set CE_MODE $value}
        -ce-mhz {set CE_MHZ $value}
        -params {set PARAMS [file normalize $value]}
        -project {set PDIR [file normalize $value]; set PROJECT_EXPLICIT 1}
        -out {set OUT [file normalize $value]; set OUT_EXPLICIT 1}
        default {error "Unknown option: $key"}
    }
}
if {$STAGE ni {prepare synth route}} {error "Invalid stage: $STAGE"}
if {$CE_MODE ni {rtl dcp}} {error "CE mode must be rtl or dcp"}
if {$CE_MHZ ni {200 225 250}} {error "CE frequency must be 200, 225, or 250 MHz"}
if {$CE_MODE eq "dcp" && $STAGE ne "prepare"} {error "DCP mode prepares the wrapper; use implement_board.tcl to link the checked CE netlist and implement"}
if {!$PROJECT_EXPLICIT} {
    if {$CE_MODE eq "dcp"} {set PDIR [file join $CF board_impl_$CE_MHZ]} elseif {$CE_MHZ != 200} {set PDIR $RX/${PRJ}_$CE_MHZ}
}
if {!$OUT_EXPLICIT && ($CE_MODE eq "dcp" || $CE_MHZ != 200)} {set OUT $ROOT/results/${PRJ}_${CE_MHZ}_${CE_MODE}}
foreach dir [list $PDIR $OUT] {
    if {[file exists $dir]} {error "Refusing to overwrite existing output: $dir"}
}
set BD    system
set NJOBS 4
set PART  xczu9eg-ffvb1156-2-e
set BOARD xilinx.com:zcu102:part0:3.4

# The independent receiver implements only the fixed-point network. This
# narrow source-policy check is not a Verilog preprocessor; the elaborated
# adapter parameter guard remains authoritative for synthesis and simulation.
proc cf_require_fixed_mode {filename} {
    set fh [open $filename r]
    set text [read $fh]
    close $fh
    set definitions [regexp -all -inline -line {^[ \t]*`define[ \t]+CE_MODE_VAL(?:[ \t].*)?$} $text]
    if {[llength $definitions] != 1 || ![regexp {^[ \t]*`define[ \t]+CE_MODE_VAL[ \t]+2[ \t]*(?://[^\r\n]*)?\r?$} [lindex $definitions 0]]} {
        error "CF MODE configuration rejected: $filename must contain exactly one literal CE_MODE_VAL 2 definition"
    }
    return 2
}
cf_require_fixed_mode [file join $RX verilog cosim_defs.v]

# Select the exact grouped-core closure through the same Python contract as
# receiver/system verification. A copied historical XPR is never upgraded in place.
# Portable release: CF_PYTHON (Python 3.11+) is required; the original
# workspace default was a machine-specific Anaconda path.
if {![info exists ::env(CF_PYTHON)] || $::env(CF_PYTHON) eq {}} {error "Set CF_PYTHON to a Python 3.11+ executable"}
set cf_python $::env(CF_PYTHON)
if {![file isfile $cf_python]} {error "CF_PYTHON is not a file: $cf_python"}
eval [exec $cf_python -E -B [file join $CF scripts cf2_board_sources.py] \
    --root $CF --project [file join $PDIR ${PRJ}.xpr] --parameters $PARAMS --format tcl]

file mkdir $OUT
set LOGF [open $OUT/build_log.txt w]
proc L {m} {
    global LOGF
    set t [clock format [clock seconds] -format {%Y-%m-%d %H:%M:%S}]
    puts $LOGF "$t $m"
    flush $LOGF
    puts "== $m"
}
proc FAIL {m} {
    global LOGF
    L "BUILD-FAIL: $m"
    close $LOGF
    exit 1
}
# run a step, log and stop on error
proc S {name body} {
    L "step $name"
    if {[catch {uplevel 1 $body} r]} {
        FAIL "$name: [string range $r 0 3000]"
    }
    return $r
}
proc tail_file {f n} {
    if {![file exists $f]} { return "(no $f)" }
    set fp [open $f r]; set lines [split [read $fp] "\n"]; close $fp
    return [join [lrange $lines [expr {max(0, [llength $lines] - $n)}] end] "\n"]
}
# current catalog VLNV of an IP (vendor:library:name)
proc vlnv {vln} {
    set d [lsort -dictionary [get_ipdefs -filter "VLNV =~ ${vln}:*"]]
    if {[llength $d] == 0} { error "no IP definition $vln" }
    return [lindex $d end]
}

L "build_zcu102.tcl  vivado [version -short]"
if {[info exists ::env(NoDefaultCurrentDirectoryInExePath)]} { unset ::env(NoDefaultCurrentDirectoryInExePath) }

# ---------------------------------------------------------------------------------------------------------------------
# project
# ---------------------------------------------------------------------------------------------------------------------
S project {
    create_project $PRJ $PDIR -part $PART
    set_property board_part $BOARD [current_project]
    set_property target_language Verilog [current_project]
    set_property default_lib xil_defaultlib [current_project]
    set_property XPM_LIBRARIES {XPM_CDC XPM_MEMORY XPM_FIFO} [current_project]
    L "project $PDIR  part [get_property PART [current_project]]  board [get_property BOARD_PART [current_project]]"
}

# receiver RTL = sources_1 of ip/openofdm_rx/openofdm_rx/openofdm_rx.xpr (calc_mean.v is auto-disabled there)
set RTL {
    bits_to_bytes.v ce_core_cf_adapter.sv chan_est.v
    complex_mult.v complex_to_mag.v complex_to_mag_sq.v crc32.v deinterleave.v delayT.v demodulate.v descramble.v
    divider.v dot11.v dot11_setting_agent.v dpram.v equalizer.v fifo_sample_delay.v ht_sig_crc.v mv_avg.v
    mv_avg_dual_ch.v ofdm_decoder.v openofdm_rx_s_axi.v phase.v phy_len_calculation.v rot_after_fft.v rotate.v
    running_sum_dual_ch.v signal_watchdog.v stage_mult.v sync_long.v sync_short.v openofdm_rx.v
}
# every file the receiver RTL `includes (the module-reference parser needs them in the project, as Verilog headers)
set HDRS {ce_core_rtl_defs.vh common_defs.v common_params.v cosim_defs.v
          openofdm_rx_pre_def.v openofdm_rx_git_rev.v}
# sub-IP of the receiver: copied (xci + coe) into the project, so the openofdm_rx project IPs stay untouched
set IPS {
    complex_multiplier/complex_multiplier
    atan_lut/atan_lut
    rot_lut/rot_lut
    deinter_lut/deinter_lut
    div_for_rotafft/div_for_rotafft
    div_gen_csi_over_nova/div_gen_csi_over_nova
    xfft/xfft_v9
    viterbi/viterbi_v7_0
    div_gen_new/src/div_gen_div_gen_0_0/div_gen_div_gen_0_0
}
# div_gen_xlslice_0_0 (xlslice, IP-integrator-only, global synthesis only) is replaced by its RTL equivalent
# board_zcu102/div_gen_xlslice_0_0.v (Dout = Din[55:24])

S sources {
    set flist {}
    foreach f [concat $RTL $HDRS] { lappend flist $RX/verilog/$f }
    lappend flist $RX/ip_repo/div_gen_new/src/div_gen.v $BZ/div_gen_xlslice_0_0.v $BZ/ofdm_rx_dma_bridge.v
    add_files -norecurse $flist
    # Single paths go to list-taking commands inside [list ...]: the checkout path may hold spaces.
    foreach f $CF_CORE_SOURCES {add_files -norecurse [list $f]}
    add_files -norecurse [list $CF_CORE_HEADER]
    set_property file_type {Verilog Header} [get_files [list $CF_CORE_HEADER]]
    # Explicit private parameter binding, valid in module-reference OOC runs too.
    set cfgdir [file join $PDIR cf_config]
    file mkdir $cfgdir
    L [exec $cf_python -E -B [file join $CF scripts cf2_board_sources.py] \
        --root $CF --project [file join $PDIR ${PRJ}.xpr] --write-binding \
        --parameters $PARAMS --expected-fingerprint $CF_SOURCE_FINGERPRINT]
    file mkdir [file join $cfgdir params]
    foreach mem [glob [file join $PARAMS *.mem]] {
        file copy $mem [file join $cfgdir params [file tail $mem]]
    }
    set config [file join $cfgdir cf_board_config.vh]
    set ch [open $config w]
    puts $ch [format {`define CE_PARAM_DIR "%s/"} [file join $cfgdir params]]
    if {$CE_MODE eq "dcp"} {puts $ch {`define CF_USE_SYNTH_DCP}}
    close $ch
    add_files -norecurse [list $config]
    set_property file_type {Verilog Header} [get_files [list $config]]
    set_property is_global_include true [get_files [list $config]]
    if {$CE_MODE eq "dcp"} {
        set stub [file join $cfgdir cf_profile_top_stub.sv]
        set sh [open $stub w]
        puts $sh {(* black_box = "true" *) module cf_profile_top(
 input wire clk,rst,in_valid,out_ready,in_last,
 output wire in_ready,out_valid,out_last,input_protocol_error,
 input wire [31:0] in_y1,in_y2,in_tag,
 output wire [31:0] out_h,out_noise,out_tag,
 output wire [15:0] out_snr,out_g
); endmodule}
        close $sh
        add_files -norecurse [list $stub]
        set_property used_in_simulation false [get_files [list $stub]]
    }
    foreach f $HDRS { set_property file_type {Verilog Header} [get_files [list $RX/verilog/$f]] }
    set_property include_dirs [list $cfgdir $CF/rtl/arithmetic $CF/rtl $RX/verilog] [get_filesets sources_1]
    foreach xci [glob [file join $CF ip cf_bram* *.xci]] {import_ip -files [list $xci]}
    foreach ip $IPS {
        set name [file tail $ip]
        set sdir $RX/ip_repo/[file dirname $ip]
        set ddir $PDIR/ipsrc/$name
        file mkdir $ddir
        file copy -force $sdir/$name.xci $ddir/$name.xci
        # block-memory init files next to the xci (Coe_File is relative) and in the project, as in openofdm_rx.tcl
        foreach c [glob -nocomplain -directory $sdir *.coe] {
            file copy -force $c $ddir/
            add_files -norecurse [list $ddir/[file tail $c]]
        }
        add_files -norecurse [list $ddir/$name.xci]
    }
    add_files -fileset constrs_1 -norecurse [list $BZ/zcu102_bnn.xdc]
    update_compile_order -fileset sources_1
    L "sources: [llength [get_files -of_objects [get_filesets sources_1]]] files, include_dirs [get_property include_dirs [get_filesets sources_1]]"
    foreach f [get_files -of_objects [get_filesets sources_1] -filter {FILE_TYPE == "Verilog Header"}] { L "  header [file tail $f]" }
}

S ip {
    set locked [get_ips -quiet -filter {IS_LOCKED == 1}]
    if {[llength $locked]} {
        L "upgrading locked IP: $locked"
        upgrade_ip $locked -log $OUT/ip_upgrade.log
    }
    foreach x [get_files -of_objects [get_filesets sources_1] *.xci] {
        set name [file rootname [file tail $x]]
        if {[catch {set_property generate_synth_checkpoint true $x} e]} {
            L "  $name: generate_synth_checkpoint stays [get_property generate_synth_checkpoint $x]: [string range $e 0 200]"
        }
        # generate from the IP directory (relative Coe_File); if the customization still fails, point Coe_File to the
        # absolute path of the copied .coe and generate again
        set here [pwd]
        cd [file dirname $x]
        set rc [catch {generate_target all $x} e]
        if {$rc} {
            set coe [file dirname $x]/$name.coe
            if {![file exists $coe]} { cd $here; error $e }
            L "generate_target $name failed: [string range $e 0 300]"
            L "retry with CONFIG.Coe_File = [file normalize $coe]"
            if {[catch {set_property CONFIG.Coe_File [file normalize $coe] [get_ips $name]; generate_target all $x} e2]} {
                cd $here
                error $e2
            }
            L "  Coe_File now [get_property CONFIG.Coe_File [get_ips $name]], C_INIT_FILE_NAME [get_property -quiet CONFIG.C_INIT_FILE_NAME [get_ips $name]]"
        }
        cd $here
        if {[get_property generate_synth_checkpoint $x]} { create_ip_run $x }
        L "  generated $name (out of context: [get_property generate_synth_checkpoint $x])"
    }
    catch {report_ip_status -file $OUT/ip_status.txt}
    foreach i [lsort [get_ips]] {
        L "  ip $i  [get_property IPDEF $i]  locked [get_property IS_LOCKED $i]"
    }
}

# out-of-context runs of the receiver sub-IP: started now (in the background while the block design is built), awaited
# before synth_1, so that their stubs / checkpoints exist when the openofdm_rx module reference is synthesized
set IPRUNS [get_runs -filter {IS_SYNTHESIS && NAME != synth_1}]
S ip_runs_launch {
    L "sub-IP runs: $IPRUNS"
    if {$STAGE ne "prepare" && [llength $IPRUNS]} {launch_runs $IPRUNS -jobs $NJOBS}
}

# ---------------------------------------------------------------------------------------------------------------------
# block design
# ---------------------------------------------------------------------------------------------------------------------
S bd_cells {
    create_bd_design $BD
    current_bd_design $BD

    set ps [create_bd_cell -type ip -vlnv [vlnv xilinx.com:ip:zynq_ultra_ps_e] zynq_ultra_ps_e_0]
    apply_bd_automation -rule xilinx.com:bd_rule:zynq_ultra_ps_e -config {apply_board_preset "1"} $ps
    set_property -dict [list \
        CONFIG.PSU__USE__M_AXI_GP0 {1} \
        CONFIG.PSU__USE__M_AXI_GP1 {0} \
        CONFIG.PSU__USE__M_AXI_GP2 {0} \
        CONFIG.PSU__MAXIGP0__DATA_WIDTH {32} \
        CONFIG.PSU__USE__S_AXI_GP2 {1} \
        CONFIG.PSU__SAXIGP2__DATA_WIDTH {64} \
        CONFIG.PSU__USE__IRQ0 {1} \
    ] $ps

    set cw [create_bd_cell -type ip -vlnv [vlnv xilinx.com:ip:clk_wiz] clk_wiz_0]
    set_property -dict [list \
        CONFIG.PRIM_SOURCE {Differential_clock_capable_pin} \
        CONFIG.PRIM_IN_FREQ {300.000} \
        CONFIG.CLKOUT1_REQUESTED_OUT_FREQ {100.000} \
        CONFIG.CLKOUT2_USED {true} \
        CONFIG.CLKOUT2_REQUESTED_OUT_FREQ [format %.3f $CE_MHZ] \
        CONFIG.NUM_OUT_CLKS {2} \
        CONFIG.USE_RESET {false} \
        CONFIG.USE_LOCKED {true} \
    ] $cw

    create_bd_cell -type ip -vlnv [vlnv xilinx.com:ip:proc_sys_reset] rst_100
    create_bd_cell -type ip -vlnv [vlnv xilinx.com:ip:proc_sys_reset] rst_200

    set dma [create_bd_cell -type ip -vlnv [vlnv xilinx.com:ip:axi_dma] axi_dma_0]
    set_property -dict [list \
        CONFIG.c_include_sg {0} \
        CONFIG.c_sg_length_width {26} \
        CONFIG.c_addr_width {40} \
        CONFIG.c_include_mm2s {1} \
        CONFIG.c_include_s2mm {1} \
        CONFIG.c_m_axi_mm2s_data_width {32} \
        CONFIG.c_m_axis_mm2s_tdata_width {32} \
        CONFIG.c_mm2s_burst_size {16} \
        CONFIG.c_m_axi_s2mm_data_width {64} \
        CONFIG.c_s_axis_s2mm_tdata_width {64} \
        CONFIG.c_s2mm_burst_size {16} \
    ] $dma

    set scc [create_bd_cell -type ip -vlnv [vlnv xilinx.com:ip:smartconnect] sc_ctrl]
    set_property -dict [list CONFIG.NUM_SI {1} CONFIG.NUM_MI {3}] $scc
    set scm [create_bd_cell -type ip -vlnv [vlnv xilinx.com:ip:smartconnect] sc_mem]
    set_property -dict [list CONFIG.NUM_SI {2} CONFIG.NUM_MI {1}] $scm

    set cc [create_bd_cell -type inline_hdl -vlnv [vlnv xilinx.com:inline_hdl:ilconcat] irq_concat]
    set_property CONFIG.NUM_PORTS {2} $cc

    create_bd_cell -type module -reference openofdm_rx openofdm_rx_0
    create_bd_cell -type module -reference ofdm_rx_dma_bridge ofdm_rx_dma_bridge_0
    foreach {pin busif} {openofdm_rx_0/s00_axi_aclk s00_axi  ofdm_rx_dma_bridge_0/aclk s_axi:s_axis:m_axis} {
        if {[catch {set_property CONFIG.ASSOCIATED_BUSIF $busif [get_bd_pins $pin]} e]} { L "  ASSOCIATED_BUSIF $pin: $e" }
        L "  $pin ASSOCIATED_BUSIF = [get_property -quiet CONFIG.ASSOCIATED_BUSIF [get_bd_pins $pin]]"
    }

    foreach c [lsort [get_bd_cells]] { L "  cell $c  [get_property VLNV $c]" }
    foreach c {openofdm_rx_0 ofdm_rx_dma_bridge_0} {
        L "  $c interfaces: [lsort [get_bd_intf_pins -of_objects [get_bd_cells $c]]]"
        L "  $c pins: [lsort [get_bd_pins -of_objects [get_bd_cells $c]]]"
    }
}

S bd_connect {
    # clock input
    set sysclk [create_bd_intf_port -mode Slave -vlnv xilinx.com:interface:diff_clock_rtl:1.0 user_si570_sysclk]
    set_property CONFIG.FREQ_HZ 300000000 $sysclk
    connect_bd_intf_net $sysclk [get_bd_intf_pins clk_wiz_0/CLK_IN1_D]

    # AXI
    connect_bd_intf_net [get_bd_intf_pins zynq_ultra_ps_e_0/M_AXI_HPM0_FPD] [get_bd_intf_pins sc_ctrl/S00_AXI]
    connect_bd_intf_net [get_bd_intf_pins sc_ctrl/M00_AXI] [get_bd_intf_pins openofdm_rx_0/s00_axi]
    connect_bd_intf_net [get_bd_intf_pins sc_ctrl/M01_AXI] [get_bd_intf_pins ofdm_rx_dma_bridge_0/s_axi]
    connect_bd_intf_net [get_bd_intf_pins sc_ctrl/M02_AXI] [get_bd_intf_pins axi_dma_0/S_AXI_LITE]
    connect_bd_intf_net [get_bd_intf_pins axi_dma_0/M_AXI_MM2S] [get_bd_intf_pins sc_mem/S00_AXI]
    connect_bd_intf_net [get_bd_intf_pins axi_dma_0/M_AXI_S2MM] [get_bd_intf_pins sc_mem/S01_AXI]
    connect_bd_intf_net [get_bd_intf_pins sc_mem/M00_AXI] [get_bd_intf_pins zynq_ultra_ps_e_0/S_AXI_HP0_FPD]
    connect_bd_intf_net [get_bd_intf_pins axi_dma_0/M_AXIS_MM2S] [get_bd_intf_pins ofdm_rx_dma_bridge_0/s_axis]
    connect_bd_intf_net [get_bd_intf_pins ofdm_rx_dma_bridge_0/m_axis] [get_bd_intf_pins axi_dma_0/S_AXIS_S2MM]

    # clock / reset
    set clk [get_bd_pins clk_wiz_0/clk_out1]
    connect_bd_net $clk [get_bd_pins rst_100/slowest_sync_clk]
    connect_bd_net [get_bd_pins zynq_ultra_ps_e_0/pl_resetn0] [get_bd_pins rst_100/ext_reset_in]
    connect_bd_net [get_bd_pins clk_wiz_0/locked] [get_bd_pins rst_100/dcm_locked]
    connect_bd_net [get_bd_pins clk_wiz_0/clk_out2] [get_bd_pins rst_200/slowest_sync_clk] [get_bd_pins openofdm_rx_0/ce_clk]
    connect_bd_net [get_bd_pins zynq_ultra_ps_e_0/pl_resetn0] [get_bd_pins rst_200/ext_reset_in]
    connect_bd_net [get_bd_pins clk_wiz_0/locked] [get_bd_pins rst_200/dcm_locked]
    connect_bd_net [get_bd_pins rst_200/peripheral_reset] [get_bd_pins openofdm_rx_0/ce_reset]
    foreach p {zynq_ultra_ps_e_0/maxihpm0_fpd_aclk zynq_ultra_ps_e_0/saxihp0_fpd_aclk sc_ctrl/aclk sc_mem/aclk
               axi_dma_0/s_axi_lite_aclk axi_dma_0/m_axi_mm2s_aclk axi_dma_0/m_axi_s2mm_aclk
               openofdm_rx_0/s00_axi_aclk ofdm_rx_dma_bridge_0/aclk} {
        connect_bd_net $clk [get_bd_pins $p]
    }
    connect_bd_net [get_bd_pins rst_100/interconnect_aresetn] [get_bd_pins sc_ctrl/aresetn] [get_bd_pins sc_mem/aresetn]
    connect_bd_net [get_bd_pins rst_100/peripheral_aresetn] [get_bd_pins axi_dma_0/axi_resetn] \
        [get_bd_pins openofdm_rx_0/s00_axi_aresetn] [get_bd_pins ofdm_rx_dma_bridge_0/aresetn]

    # receiver <-> bridge
    set pairs {
        sample_in sample_in  sample_in_strobe sample_in_strobe  rssi_half_db rssi_half_db  fc_in_mhz Fc_in_MHz
        trigger_mode_setting_en trigger_mode_setting_en  para_valid para_valid
        para_rx_sensitivity_th para_rx_sensitivity_th
        demod_is_ongoing demod_is_ongoing  short_preamble_detected short_preamble_detected
        long_preamble_detected long_preamble_detected  pkt_header_valid pkt_header_valid
        pkt_header_valid_strobe pkt_header_valid_strobe  ht_unsupport ht_unsupport  pkt_rate pkt_rate
        pkt_len pkt_len  ht_aggr ht_aggr  ht_aggr_last ht_aggr_last  ht_sgi ht_sgi
        byte_out_strobe byte_out_strobe  byte_out byte_out  byte_count byte_count
        fcs_out_strobe fcs_out_strobe  fcs_ok fcs_ok  csi csi  csi_valid csi_valid
        phase_offset_taken phase_offset_taken  equalizer equalizer  equalizer_valid equalizer_valid
        n_ofdm_sym n_ofdm_sym  n_bit_in_last_sym n_bit_in_last_sym  phy_len_valid phy_len_valid
    }
    foreach {b r} $pairs {
        set pb [get_bd_pins ofdm_rx_dma_bridge_0/$b]
        set pr [get_bd_pins openofdm_rx_0/$r]
        if {$pb eq "" || $pr eq ""} { error "missing pin: bridge $b = '$pb', receiver $r = '$pr'" }
        connect_bd_net $pb $pr
    }

    # interrupts, LEDs
    connect_bd_net [get_bd_pins axi_dma_0/mm2s_introut] [get_bd_pins irq_concat/In0]
    connect_bd_net [get_bd_pins axi_dma_0/s2mm_introut] [get_bd_pins irq_concat/In1]
    connect_bd_net [get_bd_pins irq_concat/dout] [get_bd_pins zynq_ultra_ps_e_0/pl_ps_irq0]
    create_bd_port -dir O -from 7 -to 0 led_8bits
    connect_bd_net [get_bd_pins ofdm_rx_dma_bridge_0/led] [get_bd_ports led_8bits]
}

S bd_address {
    set sp [get_bd_addr_spaces zynq_ultra_ps_e_0/Data]
    foreach {intf off} {openofdm_rx_0/s00_axi 0xA0000000  ofdm_rx_dma_bridge_0/s_axi 0xA0010000  axi_dma_0/S_AXI_LITE 0xA0020000} {
        set segs [get_bd_addr_segs -quiet -of_objects [get_bd_intf_pins $intf]]
        L "  $intf slave segments: $segs"
        if {[llength $segs] == 0} { error "no address segment on $intf" }
        set seg [lindex $segs 0]
        if {[catch {assign_bd_address -offset $off -range 64K -target_address_space $sp $seg} e]} {
            L "  64K range refused for $seg ([string range $e 0 200]); using its own range"
            assign_bd_address -offset $off -target_address_space $sp $seg
        }
    }
    assign_bd_address
    foreach s [lsort [get_bd_addr_segs -of_objects [get_bd_addr_spaces]]] {
        L "  addr $s  offset [get_property OFFSET $s]  range [get_property RANGE $s]"
    }
}

S bd_validate {
    validate_bd_design
    save_bd_design
    catch {write_bd_tcl -force $OUT/system_bd.tcl}
    if {[catch {write_bd_layout -force -format pdf -orientation landscape $OUT/system_bd.pdf} e]} { L "write_bd_layout pdf: $e" }
    if {[catch {write_bd_layout -force -format svg -orientation landscape $OUT/system_bd.svg} e]} { L "write_bd_layout svg: $e" }
}

S bd_generate {
    set bdf [get_files $BD.bd]
    generate_target all $bdf
    make_wrapper -files $bdf -top -import
    set_property top ${BD}_wrapper [get_filesets sources_1]
    update_compile_order -fileset sources_1
    create_ip_run $bdf
    L "top [get_property top [get_filesets sources_1]]"
}

S clock_profile {
    L [exec $cf_python -E -B [file join $CF scripts board_clock_profile.py] capture \
        --project [file join $PDIR $PRJ.xpr] --ce-mhz $CE_MHZ \
        --output [file join $PDIR cf_config board_clock_profile.json]]
}

S shared_source_recheck {
    L [exec $cf_python -E -B [file join $CF scripts cf2_board_sources.py] \
        --root $CF --project [file join $PDIR ${PRJ}.xpr] --check-binding \
        --parameters $PARAMS --expected-fingerprint $CF_SOURCE_FINGERPRINT]
}

if {$STAGE eq "prepare"} {
    L "CF-BOARD-PREPARED: $PDIR/$PRJ.xpr (100 MHz RX + $CE_MHZ MHz CE; no synthesis claim)"
    close $LOGF
    close_project
    exit 0
}

# ---------------------------------------------------------------------------------------------------------------------
# synthesis
# ---------------------------------------------------------------------------------------------------------------------
S ip_runs_wait {
    foreach r $IPRUNS { wait_on_run $r }
}
set bad 0
foreach r $IPRUNS {
    L "  run $r: [get_property STATUS $r]  [get_property PROGRESS $r]"
    if {[get_property PROGRESS $r] ne "100%"} {
        set bad 1
        L "---- tail of [get_property DIRECTORY $r]/runme.log\n[tail_file [get_property DIRECTORY $r]/runme.log 40]"
    }
}
if {$bad} { FAIL "sub-IP synthesis" }

S synth {
    launch_runs synth_1 -jobs $NJOBS
    wait_on_run synth_1
}
set bad 0
foreach r [lsort [get_runs -filter {IS_SYNTHESIS}]] {
    set st [get_property STATUS $r]
    L "  run $r: $st  [get_property PROGRESS $r]"
    if {[get_property PROGRESS $r] ne "100%"} {
        set bad 1
        L "---- tail of [get_property DIRECTORY $r]/runme.log\n[tail_file [get_property DIRECTORY $r]/runme.log 40]"
    }
}
if {$bad} { FAIL "synthesis" }

# $readmem of the BNN parameters (module-reference OOC run or synth_1; a missing file would leave zero weights)
set nreadmem 0
foreach r [get_runs -filter {IS_SYNTHESIS}] {
    set f [get_property DIRECTORY $r]/runme.log
    set fp [open $f r]; set lines [split [read $fp] "\n"]; close $fp
    set rm [lsearch -all -inline -nocase $lines "*readmem*"]
    if {[llength $rm] == 0} { continue }
    incr nreadmem [llength $rm]
    set nf 0
    foreach ln $rm { if {[string match -nocase "*could not*" $ln] || [string match -nocase "*cannot*" $ln] || [string match -nocase "*fail*" $ln]} { incr nf } }
    L "readmem in $r: [llength $rm] messages, [expr {$nf}] failures"
    foreach ln [lrange $rm 0 7] { L "    $ln" }
    set bb [lsearch -all -inline -nocase $lines "*black box*"]
    L "black-box messages in $r: [llength $bb]"
    foreach ln [lrange $bb 0 15] { L "    $ln" }
    if {$nf > 0} { FAIL "readmem failures in $r" }
}
if {$nreadmem == 0} { FAIL "no readmem message in any synthesis log (BNN parameters not loaded?)" }

if {$STAGE eq "synth"} {
    L "CF-BOARD-SYNTHESIZED: $PDIR/$PRJ.xpr (routing and timing checks remain)"
    close $LOGF
    close_project
    exit 0
}

# ---------------------------------------------------------------------------------------------------------------------
# implementation, bitstream, reports, .xsa
# ---------------------------------------------------------------------------------------------------------------------
S impl {
    launch_runs impl_1 -to_step write_bitstream -jobs $NJOBS
    wait_on_run impl_1
}
set ir [get_runs impl_1]
L "impl_1: [get_property STATUS $ir]  [get_property PROGRESS $ir]"
if {[get_property PROGRESS $ir] ne "100%"} {
    L "---- tail of impl_1/runme.log\n[tail_file [get_property DIRECTORY $ir]/runme.log 60]"
    FAIL "implementation"
}
foreach k {STATS.WNS STATS.TNS STATS.WHS STATS.THS STATS.TPWS STATS.FAILED_NETS} {
    L "impl_1 $k = [get_property -quiet $k $ir]"
}

S reports {
    open_run impl_1
    report_timing_summary -max_paths 20 -report_unconstrained -file $OUT/timing_summary_impl.rpt
    report_utilization -file $OUT/utilization_impl.rpt
    report_utilization -hierarchical -hierarchical_depth 4 -file $OUT/utilization_hier_impl.rpt
    report_clocks -file $OUT/clocks_impl.rpt
    report_drc -file $OUT/drc_impl.rpt
    report_io -file $OUT/io_impl.rpt
    catch {report_power -file $OUT/power_impl.rpt}
    L "clocks: [lsort [get_clocks]]"
    foreach c [lsort [get_clocks]] { L "  clock $c period [get_property PERIOD $c]" }
}

S export {
    set bit [lindex [glob -nocomplain [get_property DIRECTORY $ir]/*.bit] 0]
    if {$bit eq ""} { error "no bitstream in [get_property DIRECTORY $ir]" }
    file copy -force $bit $OUT/zcu102_bnn.bit
    write_hw_platform -fixed -include_bit -force -file $OUT/zcu102_bnn.xsa
    L "bitstream $bit -> $OUT/zcu102_bnn.bit ([file size $OUT/zcu102_bnn.bit] B)"
    L "xsa $OUT/zcu102_bnn.xsa ([file size $OUT/zcu102_bnn.xsa] B)"
}

L "BUILD-DONE"
close $LOGF
exit 0
