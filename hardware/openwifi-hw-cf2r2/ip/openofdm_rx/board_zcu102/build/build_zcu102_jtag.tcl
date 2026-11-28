# =============================================================================
# build_zcu102_jtag.tcl -- PS-free (JTAG-to-AXI) ZCU102 test architecture
#                          Vivado 2025.2, xczu9eg-ffvb1156-2-e, zcu102 3.4
#
#  There is no Zynq UltraScale+ PS in this block design and no pl_resetn0:
#    jtag_axi_0 (Vivado JTAG-to-AXI master; BSCANE2 USER1 -> hw_axi over the PL
#                 JTAG TAP, works while the ARM DAP is wedged and with no PS image)
#      -> SmartConnect -> AXI BRAM  IQ buffer  256 KB @ 0x0000_0000
#                      -> AXI BRAM  record out 256 KB @ 0x0004_0000
#                      [full] bridge regs 0x0008_0000, AXI DMA regs 0x0009_0000,
#                             openofdm_rx regs 0x000A_0000, status 0x000B_0000
#                      [smoke] status regs 0x0008_0000
#
#  full variant (the real test architecture):
#    jtag_axi + axi_dma M_AXI_MM2S/M_AXI_S2MM + one SmartConnect:
#      M_AXI_MM2S reads the IQ BRAM -> bridge s_axis -> openofdm_rx sample playback
#      bridge m_axis (64-bit event records) -> S_AXIS_S2MM -> record BRAM
#    openofdm_rx (module reference: full openofdm receiver + channel-first CE core)
#    and ofdm_rx_dma_bridge are the same sources as the PS design; the six BNN
#    parameter MEM images are the V3 TGn-B images.
#
#  smoke variant: clk_wiz + jtag_axi + SmartConnect + both AXI BRAMs + reset and
#    status blocks only.  Proves the JTAG AXI path, the MMCM-locked self-reset and
#    the 32<->64 bit SmartConnect path before spending hours on the full build.
#
#  clock (both): USER_SI570 300 MHz differential -> clk_wiz_0 MMCM ->
#    clk_out1 100 MHz (AXI / JTAG-AXI / openofdm_rx 100 MHz side),
#    clk_out2 CE_MHZ (200 MHz channel-first CE core).
#  reset (both): psfree_reset (MMCM locked + HOLD_CYCLES counter self-reset)
#    instead of proc_sys_reset / pl_resetn0; psfree_status exposes lock / reset /
#    free-running counters so hw_axi can verify bring-up without the PS.
#
#  stages: bd | prepare | synth | route (route = synth + impl + bitstream + .ltx)
#  outputs: OUT/zcu102_jtag_<variant>.bit/.ltx, system_bd.tcl, reports,
#           build_log.txt (address map), weight_images.txt
#
#  Portable release notes (the only differences to the frozen build script that
#  produced the paper bitstream; the block design and every parameter are unchanged):
#    * the interpreter comes from the environment variable CF_PYTHON (Python 3.11+,
#      same convention as build_zcu102.tcl); the workstation default was removed;
#    * "-weights v3" reads the six MEM images from
#      channel_first/model/params_v3 of this repository (the frozen script read the
#      V3 images from a validation run directory that is not part of the release; the
#      line-normalised digests of the two sets are equal, see params_v3/README.md);
#    * the project directory and the output directory must stay inside this hardware
#      tree (checked below); use  4_fpga/rebuild_board_psfree.ps1  (or .sh) to run it;
#    * for "-weights v6" the "source" line of weight_images.txt names the directory that
#      was actually used (the frozen script always printed the V3 directory there);
#    * the CF2 source binding (cf_config/cf2_source_binding.json) records the MEM images that the
#      build injects (cf2_board_sources.py --parameters; before, those of verilog/bnn_params for any
#      -weights);
#    * single paths are handed to list-taking Vivado commands inside [list ...], so that a checkout
#      path with spaces works (bd and prepare tried; synth and route not tried with spaces).
#  usage:  vivado -mode batch -source build_zcu102_jtag.tcl -tclargs -stage route \
#                 -variant full -weights v3 -ce-mhz 200 -jobs 4 -project <dir> -out <dir>
# =============================================================================
set ROOT  [file normalize [file join [file dirname [info script]] .. .. .. ..]]
set RX    $ROOT/ip/openofdm_rx
set BZ    $RX/board_zcu102
set JA    $BZ/jtag_axi
set CF    $ROOT/channel_first
set V3DIR [file normalize [file join $CF model params_v3]]

set PRJ     zcu102_jtag
set STAGE   route
set VARIANT full
set CE_MHZ  200
set WEIGHTS v3
set JOBS    6
set PDIR    ""
set OUT     ""
if {[llength $argv] % 2} {error "Expected -stage/-variant/-ce-mhz/-weights/-project/-out/-jobs value pairs"}
foreach {key value} $argv {
    switch -- $key {
        -stage    {set STAGE $value}
        -variant  {set VARIANT $value}
        -ce-mhz   {set CE_MHZ $value}
        -weights  {set WEIGHTS $value}
        -project  {set PDIR [file normalize $value]}
        -out      {set OUT [file normalize $value]}
        -jobs     {set JOBS $value}
        default   {error "Unknown option: $key"}
    }
}
if {$STAGE ni {bd prepare synth route}} {error "Invalid stage: $STAGE"}
if {$VARIANT ni {smoke full}}             {error "Variant must be smoke or full"}
if {$WEIGHTS ni {v3 v6}}                  {error "Weights must be v3 or v6"}
if {$CE_MHZ ni {200 225 250}}             {error "CE frequency must be 200, 225, or 250 MHz"}
if {$PDIR eq ""} {set PDIR [file join $CF [format "jt_%s" $VARIANT]]}
if {$OUT  eq ""} {set OUT  [file join $ROOT results [format "jtag_%s_%s" $VARIANT $CE_MHZ]]}
foreach dir [list $PDIR $OUT] {
    if {[string first [string tolower $ROOT/] [string tolower $dir/]] != 0} {error "Output must remain inside the cf2r2 project: $dir"}
    if {[file exists $dir]} {error "Refusing to overwrite existing output: $dir"}
}
set BD    system
set PART  xczu9eg-ffvb1156-2-e
set BOARD xilinx.com:zcu102:part0:3.4
set TOP   [format "%s_wrapper" $BD]
set FULL  [expr {$VARIANT eq "full"}]

# buffers: 32-bit IQ 256 KB @ 0x00000000, 64-bit record 256 KB @ 0x00040000
set IQ_BYTES  262144
set REC_BYTES 262144
set IQ_WORDS  [expr {$IQ_BYTES / 4}]
set REC_WORDS [expr {$REC_BYTES / 8}]
if {$FULL} {
    set OFF_BRIDGE 0x00080000
    set OFF_DMA    0x00090000
    set OFF_RX     0x000A0000
    set OFF_STATUS 0x000B0000
} else {
    set OFF_STATUS 0x00080000
}
set BT [format %c 96]

# fixed-point-only source policy (same check as the PS design)
proc cf_require_fixed_mode {filename bt} {
    set fh [open $filename r]
    set text [read $fh]
    close $fh
    set pat1 [format {^[ \t]*%sdefine[ \t]+CE_MODE_VAL(?:[ \t].*)?$} $bt]
    set pat2 [format {^[ \t]*%sdefine[ \t]+CE_MODE_VAL[ \t]+2[ \t]*(?://[^\r\n]*)?\r?$} $bt]
    set definitions [regexp -all -inline -line $pat1 $text]
    if {[llength $definitions] != 1 || ![regexp $pat2 [lindex $definitions 0]]} {
        error "CF MODE configuration rejected: $filename must contain exactly one literal CE_MODE_VAL 2 definition"
    }
    return 2
}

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
proc vlnv {vln} {
    set d [lsort -dictionary [get_ipdefs -filter "VLNV =~ *$vln:*"]]
    if {[llength $d] == 0} { error "no IP definition $vln" }
    return [lindex $d end]
}
proc bd_axi_if {cell} {
    set found ""
    foreach p [get_bd_intf_pins -of_objects [get_bd_cells $cell]] {
        set short [string range $p [expr {[string last / $p] + 1}] end]
        if {$short in {s_axi S_AXI s00_axi}} { set found $p; break }
    }
    if {$found eq ""} { error "no AXI interface pin on $cell: [get_bd_intf_pins -of_objects [get_bd_cells $cell]]" }
    return $found
}
proc seg_in_space {intf space} {
    set segs [get_bd_addr_segs -of_objects [get_bd_intf_pins $intf]]
    set spath [get_property PATH $space]
    foreach s $segs {
        if {[string match "$spath/*" [get_property PATH $s]]} { return $s }
    }
    if {[llength $segs] == 0} { error "no address segment on $intf" }
    return [lindex $segs 0]
}
proc make_axi_bram {name dw depth} {
    set cn [format "%s_ctrl" $name]
    set mn [format "%s_mem" $name]
    set ctrl [create_bd_cell -type ip -vlnv [vlnv xilinx.com:ip:axi_bram_ctrl] $cn]
    set_property -dict [list \
        CONFIG.DATA_WIDTH $dw \
        CONFIG.SINGLE_PORT_BRAM {1} \
        CONFIG.ECC_TYPE {0} \
        CONFIG.PROTOCOL {AXI4} \
        CONFIG.SUPPORTS_NARROW_BURST {1} \
    ] $ctrl
    set mem [create_bd_cell -type ip -vlnv [vlnv xilinx.com:ip:blk_mem_gen] $mn]
    set_property -dict [list \
        CONFIG.Memory_Type {Single_Port_RAM} \
        CONFIG.Use_Byte_Write_Enable {true} \
        CONFIG.Byte_Size {8} \
        CONFIG.Write_Width_A $dw \
        CONFIG.Write_Depth_A [expr {$depth}] \
        CONFIG.Read_Width_A $dw \
        CONFIG.Operating_Mode_A {READ_FIRST} \
        CONFIG.Enable_A {Always_Enabled} \
        CONFIG.Register_PortA_Output_of_Memory_Primitives {false} \
        CONFIG.Use_RSTA_Pin {false} \
        CONFIG.Load_Init_File {false} \
    ] $mem
    connect_bd_intf_net [get_bd_intf_pins $cn/BRAM_PORTA] [get_bd_intf_pins $mn/BRAM_PORTA]
    return $ctrl
}

L "build_zcu102_jtag.tcl  vivado [version -short]  variant=$VARIANT ce=$CE_MHZ weights=$WEIGHTS stage=$STAGE"
L "ROOT=$ROOT"
L "PDIR=$PDIR"
L "OUT=$OUT"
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

# ---------------------------------------------------------------------------------------------------------------------
# sources
# ---------------------------------------------------------------------------------------------------------------------
S sources {
    if {$FULL} {
        # Portable release: CF_PYTHON (Python 3.11+) is required; the original
        # workspace default was a machine-specific Anaconda path.
        if {![info exists ::env(CF_PYTHON)] || $::env(CF_PYTHON) eq {}} {error "Set CF_PYTHON to a Python 3.11+ executable"}
        set cf_python $::env(CF_PYTHON)
        if {![file isfile $cf_python]} {error "CF_PYTHON is not a file: $cf_python"}
        cf_require_fixed_mode [file join $RX verilog cosim_defs.v] $BT
        # the source binding records the MEM images that this build injects (-weights)
        set cf_params [expr {$WEIGHTS eq "v3" ? $V3DIR : [file join $RX verilog bnn_params]}]
        eval [exec $cf_python -E -B [file join $CF scripts cf2_board_sources.py] \
            --root $CF --project [file join $PDIR $PRJ.xpr] --parameters $cf_params --format tcl]

        set RTL {
            bits_to_bytes.v ce_core_cf_adapter.sv chan_est.v
            complex_mult.v complex_to_mag.v complex_to_mag_sq.v crc32.v deinterleave.v delayT.v demodulate.v descramble.v
            divider.v dot11.v dot11_setting_agent.v dpram.v equalizer.v fifo_sample_delay.v ht_sig_crc.v mv_avg.v
            mv_avg_dual_ch.v ofdm_decoder.v openofdm_rx_s_axi.v phase.v phy_len_calculation.v rot_after_fft.v rotate.v
            running_sum_dual_ch.v signal_watchdog.v stage_mult.v sync_long.v sync_short.v openofdm_rx.v
        }
        set HDRS {ce_core_rtl_defs.vh common_defs.v common_params.v cosim_defs.v
                  openofdm_rx_pre_def.v openofdm_rx_git_rev.v}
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
        set flist {}
        foreach f [concat $RTL $HDRS] { lappend flist $RX/verilog/$f }
        lappend flist $RX/ip_repo/div_gen_new/src/div_gen.v $BZ/div_gen_xlslice_0_0.v $BZ/ofdm_rx_dma_bridge.v
        lappend flist $JA/psfree_reset.v $JA/psfree_status.v
        add_files -norecurse $flist
        foreach f $CF_CORE_SOURCES {add_files -norecurse [list $f]}
        add_files -norecurse [list $CF_CORE_HEADER]
        set_property file_type {Verilog Header} [get_files [list $CF_CORE_HEADER]]
        set cfgdir [file join $PDIR cf_config]
        file mkdir $cfgdir
        L [exec $cf_python -E -B [file join $CF scripts cf2_board_sources.py] \
            --root $CF --project [file join $PDIR $PRJ.xpr] --parameters $cf_params --write-binding \
            --expected-fingerprint $CF_SOURCE_FINGERPRINT]
        file mkdir [file join $cfgdir params]
        if {$WEIGHTS eq "v3"} {
            if {![file isdirectory $V3DIR]} { error "V3 parameter directory missing: $V3DIR" }
            foreach mem [glob [file join $V3DIR *.mem]] {
                file copy $mem [file join $cfgdir params [file tail $mem]]
            }
        } else {
            foreach mem [glob [file join $RX verilog bnn_params *.mem]] {
                file copy $mem [file join $cfgdir params [file tail $mem]]
            }
        }
        set wl [open $OUT/weight_images.txt w]
        puts $wl "weights $WEIGHTS"
        if {$WEIGHTS eq "v3"} {
            puts $wl "source [string map {\\ /} $V3DIR]"
        } else {
            puts $wl "source [string map {\\ /} [file join $RX verilog bnn_params]]"
        }
        foreach mem [lsort [glob [file join $cfgdir params *.mem]]] {
            puts $wl [format "%s %d" [file tail $mem] [file size $mem]]
            L "  weight [file tail $mem] [file size $mem] B"
        }
        close $wl
        set config [file join $cfgdir cf_board_config.vh]
        set ch [open $config w]
        puts $ch [format "%sdefine CE_PARAM_DIR \"%s/\"" $BT [file join $cfgdir params]]
        close $ch
        add_files -norecurse [list $config]
        set_property file_type {Verilog Header} [get_files [list $config]]
        set_property is_global_include true [get_files [list $config]]
        foreach f $HDRS { set_property file_type {Verilog Header} [get_files [list $RX/verilog/$f]] }
        set_property include_dirs [list $cfgdir $CF/rtl/arithmetic $CF/rtl $RX/verilog] [get_filesets sources_1]
        foreach xci [glob [file join $CF ip cf_bram* *.xci]] {import_ip -files [list $xci]}
        foreach ip $IPS {
            set name [file tail $ip]
            set sdir $RX/ip_repo/[file dirname $ip]
            set ddir $PDIR/ipsrc/$name
            file mkdir $ddir
            file copy -force $sdir/$name.xci $ddir/$name.xci
            foreach c [glob -nocomplain -directory $sdir *.coe] {
                file copy -force $c $ddir/
                add_files -norecurse [list $ddir/[file tail $c]]
            }
            add_files -norecurse [list $ddir/$name.xci]
        }
        add_files -fileset constrs_1 -norecurse [list $BZ/zcu102_bnn.xdc]
        update_compile_order -fileset sources_1
        L "sources: [llength [get_files -of_objects [get_filesets sources_1]]] files"
    } else {
        add_files -norecurse [list $JA/psfree_reset.v $JA/psfree_status.v]
        add_files -fileset constrs_1 -norecurse [list $JA/zcu102_jtag_smoke.xdc]
        update_compile_order -fileset sources_1
        L "sources: smoke harness RTL + clock-only constraints"
    }
}

# ---------------------------------------------------------------------------------------------------------------------
# IP generation (same policy as the PS board script)
# ---------------------------------------------------------------------------------------------------------------------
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
            L "  Coe_File now [get_property CONFIG.Coe_File [get_ips $name]]"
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
set IPRUNS [get_runs -filter {IS_SYNTHESIS && NAME != synth_1}]
S ip_runs_launch {
    L "sub-IP runs: $IPRUNS"
    if {$STAGE ni {bd prepare} && [llength $IPRUNS]} {launch_runs $IPRUNS -jobs $JOBS}
}

# ---------------------------------------------------------------------------------------------------------------------
# block design
# ---------------------------------------------------------------------------------------------------------------------
S bd_cells {
    create_bd_design $BD
    current_bd_design $BD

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

    set jt [create_bd_cell -type ip -vlnv [vlnv xilinx.com:ip:jtag_axi] jtag_axi_0]
    set_property -dict [list \
        CONFIG.PROTOCOL {0} \
        CONFIG.M_AXI_ADDR_WIDTH {32} \
        CONFIG.M_AXI_DATA_WIDTH {32} \
        CONFIG.M_AXI_ID_WIDTH {1} \
        CONFIG.RD_TXN_QUEUE_LENGTH {16} \
        CONFIG.WR_TXN_QUEUE_LENGTH {16} \
    ] $jt

    set sc [create_bd_cell -type ip -vlnv [vlnv xilinx.com:ip:smartconnect] sc_jtag]
    if {$FULL} {
        set_property -dict [list CONFIG.NUM_SI {3} CONFIG.NUM_MI {6}] $sc
    } else {
        set_property -dict [list CONFIG.NUM_SI {1} CONFIG.NUM_MI {3}] $sc
    }

    make_axi_bram iq  32 $IQ_WORDS
    make_axi_bram rec 64 $REC_WORDS

    create_bd_cell -type module -reference psfree_status psfree_status_0
    create_bd_cell -type module -reference psfree_reset  psfree_reset_100
    create_bd_cell -type module -reference psfree_reset  psfree_reset_200

    if {$FULL} {
        set dma [create_bd_cell -type ip -vlnv [vlnv xilinx.com:ip:axi_dma] axi_dma_0]
        set_property -dict [list \
            CONFIG.c_include_sg {0} \
            CONFIG.c_sg_length_width {26} \
            CONFIG.c_addr_width {32} \
            CONFIG.c_include_mm2s {1} \
            CONFIG.c_include_s2mm {1} \
            CONFIG.c_m_axi_mm2s_data_width {32} \
            CONFIG.c_m_axis_mm2s_tdata_width {32} \
            CONFIG.c_mm2s_burst_size {16} \
            CONFIG.c_m_axi_s2mm_data_width {64} \
            CONFIG.c_s_axis_s2mm_tdata_width {64} \
            CONFIG.c_s2mm_burst_size {16} \
        ] $dma
        create_bd_cell -type module -reference openofdm_rx openofdm_rx_0
        create_bd_cell -type module -reference ofdm_rx_dma_bridge ofdm_rx_dma_bridge_0
        foreach {pin busif} {openofdm_rx_0/s00_axi_aclk s00_axi  ofdm_rx_dma_bridge_0/aclk s_axi:s_axis:m_axis} {
            if {[catch {set_property CONFIG.ASSOCIATED_BUSIF $busif [get_bd_pins $pin]} e]} { L "  ASSOCIATED_BUSIF $pin: $e" }
            L "  $pin ASSOCIATED_BUSIF = [get_property -quiet CONFIG.ASSOCIATED_BUSIF [get_bd_pins $pin]]"
        }
    }

    foreach c [lsort [get_bd_cells]] { L "  cell $c  [get_property VLNV $c]" }
    if {$FULL} {
        foreach c {openofdm_rx_0 ofdm_rx_dma_bridge_0} {
            L "  $c interfaces: [lsort [get_bd_intf_pins -of_objects [get_bd_cells $c]]]"
        }
    }
    L "  psfree_status_0 interfaces: [lsort [get_bd_intf_pins -of_objects [get_bd_cells psfree_status_0]]]"
}

S bd_connect {
    set sysclk [create_bd_intf_port -mode Slave -vlnv xilinx.com:interface:diff_clock_rtl:1.0 user_si570_sysclk]
    set_property CONFIG.FREQ_HZ 300000000 $sysclk
    connect_bd_intf_net $sysclk [get_bd_intf_pins clk_wiz_0/CLK_IN1_D]

    # MMCM-locked self-reset (no PS, no pl_resetn0)
    connect_bd_net [get_bd_pins clk_wiz_0/clk_out1] [get_bd_pins psfree_reset_100/clk] [get_bd_pins psfree_status_0/s_axi_aclk]
    connect_bd_net [get_bd_pins clk_wiz_0/clk_out2] [get_bd_pins psfree_reset_200/clk] [get_bd_pins psfree_status_0/ce_clk]
    connect_bd_net [get_bd_pins clk_wiz_0/locked] [get_bd_pins psfree_reset_100/mmcm_locked] \
        [get_bd_pins psfree_reset_200/mmcm_locked] [get_bd_pins psfree_status_0/mmcm_locked]
    connect_bd_net [get_bd_pins psfree_reset_100/aresetn] [get_bd_pins sc_jtag/aresetn] \
        [get_bd_pins jtag_axi_0/aresetn] [get_bd_pins iq_ctrl/s_axi_aresetn] [get_bd_pins rec_ctrl/s_axi_aresetn] \
        [get_bd_pins psfree_status_0/s_axi_aresetn]
    connect_bd_net [get_bd_pins psfree_reset_200/reset] [get_bd_pins psfree_status_0/ce_reset]

    # AXI clocking
    connect_bd_net [get_bd_pins clk_wiz_0/clk_out1] [get_bd_pins sc_jtag/aclk] [get_bd_pins jtag_axi_0/aclk] \
        [get_bd_pins iq_ctrl/s_axi_aclk] [get_bd_pins rec_ctrl/s_axi_aclk]

    # AXI interconnect: jtag_axi (+ DMA) masters -> IQ BRAM / record BRAM / registers
    connect_bd_intf_net [get_bd_intf_pins jtag_axi_0/M_AXI] [get_bd_intf_pins sc_jtag/S00_AXI]
    connect_bd_intf_net [get_bd_intf_pins sc_jtag/M00_AXI] [get_bd_intf_pins iq_ctrl/S_AXI]
    connect_bd_intf_net [get_bd_intf_pins sc_jtag/M01_AXI] [get_bd_intf_pins rec_ctrl/S_AXI]
    if {$FULL} {
        connect_bd_intf_net [get_bd_intf_pins axi_dma_0/M_AXI_MM2S] [get_bd_intf_pins sc_jtag/S01_AXI]
        connect_bd_intf_net [get_bd_intf_pins axi_dma_0/M_AXI_S2MM] [get_bd_intf_pins sc_jtag/S02_AXI]
        connect_bd_intf_net [get_bd_intf_pins sc_jtag/M02_AXI] [get_bd_intf_pins openofdm_rx_0/s00_axi]
        connect_bd_intf_net [get_bd_intf_pins sc_jtag/M03_AXI] [get_bd_intf_pins ofdm_rx_dma_bridge_0/s_axi]
        connect_bd_intf_net [get_bd_intf_pins sc_jtag/M04_AXI] [get_bd_intf_pins axi_dma_0/S_AXI_LITE]
        connect_bd_intf_net [get_bd_intf_pins sc_jtag/M05_AXI] [get_bd_intf_pins [bd_axi_if psfree_status_0]]
        connect_bd_intf_net [get_bd_intf_pins axi_dma_0/M_AXIS_MM2S] [get_bd_intf_pins ofdm_rx_dma_bridge_0/s_axis]
        connect_bd_intf_net [get_bd_intf_pins ofdm_rx_dma_bridge_0/m_axis] [get_bd_intf_pins axi_dma_0/S_AXIS_S2MM]
    } else {
        connect_bd_intf_net [get_bd_intf_pins sc_jtag/M02_AXI] [get_bd_intf_pins [bd_axi_if psfree_status_0]]
    }

    if {$FULL} {
        connect_bd_net [get_bd_pins clk_wiz_0/clk_out1] \
            [get_bd_pins axi_dma_0/s_axi_lite_aclk] [get_bd_pins axi_dma_0/m_axi_mm2s_aclk] [get_bd_pins axi_dma_0/m_axi_s2mm_aclk] \
            [get_bd_pins openofdm_rx_0/s00_axi_aclk] [get_bd_pins ofdm_rx_dma_bridge_0/aclk]
        connect_bd_net [get_bd_pins clk_wiz_0/clk_out2] [get_bd_pins openofdm_rx_0/ce_clk]
        connect_bd_net [get_bd_pins psfree_reset_100/aresetn] [get_bd_pins axi_dma_0/axi_resetn] \
            [get_bd_pins openofdm_rx_0/s00_axi_aresetn] [get_bd_pins ofdm_rx_dma_bridge_0/aresetn]
        connect_bd_net [get_bd_pins psfree_reset_200/reset] [get_bd_pins openofdm_rx_0/ce_reset]

        # receiver <-> bridge (same harness ports as the PS design)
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

        create_bd_port -dir O -from 7 -to 0 led_8bits
        connect_bd_net [get_bd_pins ofdm_rx_dma_bridge_0/led] [get_bd_ports led_8bits]
    }
}

S bd_address {
    set assignments [list \
        [list iq_ctrl/S_AXI   0x00000000 $IQ_BYTES] \
        [list rec_ctrl/S_AXI  0x00040000 $REC_BYTES] \
    ]
    if {$FULL} {
        lappend assignments \
            [list openofdm_rx_0/s00_axi $OFF_RX 65536] \
            [list ofdm_rx_dma_bridge_0/s_axi $OFF_BRIDGE 65536] \
            [list axi_dma_0/S_AXI_LITE $OFF_DMA 65536]
    }
    lappend assignments [list [bd_axi_if psfree_status_0] $OFF_STATUS 65536]
    set jspace [get_bd_addr_spaces jtag_axi_0/Data]
    foreach a $assignments {
        lassign $a intf off range
        set seg [seg_in_space $intf $jspace]
        if {[catch {assign_bd_address -offset $off -range $range -target_address_space $jspace $seg -force} e]} {
            L "  range $range refused for $intf ($seg): [string range $e 0 200]; using its own range"
            assign_bd_address -offset $off -target_address_space $jspace $seg -force
        }
    }
    if {$FULL} {
        set mspace [get_bd_addr_spaces axi_dma_0/Data_MM2S]
        set sspace [get_bd_addr_spaces axi_dma_0/Data_S2MM]
        assign_bd_address -offset 0x00000000 -range $IQ_BYTES \
            -target_address_space $mspace [seg_in_space iq_ctrl/S_AXI $mspace] -force
        assign_bd_address -offset 0x00040000 -range $REC_BYTES \
            -target_address_space $sspace [seg_in_space rec_ctrl/S_AXI $sspace] -force
    }
    foreach s [lsort [get_bd_addr_segs -of_objects [get_bd_addr_spaces]]] {
        L "  addr $s  offset [get_property OFFSET $s]  range [get_property RANGE $s]"
    }
}

S bd_validate {
    validate_bd_design
    save_bd_design
    # the AXI BRAM controller memory depth is computed from the assigned range at
    # validation time; make sure it matches the Block Memory Generator depth
    foreach {ctrl depth} [list iq_ctrl $IQ_WORDS rec_ctrl $REC_WORDS] {
        L "  $ctrl MEM_DEPTH=[get_property CONFIG.MEM_DEPTH [get_bd_cells $ctrl]] (expect $depth)  BMG depth=[get_property CONFIG.Write_Depth_A [get_bd_cells [format "%s_mem" [string range $ctrl 0 end-5]]]]"
    }
    catch {write_bd_tcl -force $OUT/system_bd.tcl}
}

if {$STAGE eq "bd"} {
    L "JTAG-BD-VALID: $PDIR/$PRJ.xpr (block design validated, no synthesis claim)"
    close $LOGF
    close_project
    exit 0
}

S bd_generate {
    set bdf [get_files $BD.bd]
    generate_target all $bdf
    make_wrapper -files $bdf -top -import
    set_property top $TOP [get_filesets sources_1]
    update_compile_order -fileset sources_1
    create_ip_run $bdf
    L "top [get_property top [get_filesets sources_1]]"
}

if {$STAGE eq "prepare"} {
    L "JTAG-BOARD-PREPARED: $PDIR/$PRJ.xpr (variant $VARIANT, weights $WEIGHTS, CE $CE_MHZ MHz; no synthesis claim)"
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
    launch_runs synth_1 -jobs $JOBS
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

# $readmem of the BNN parameters (V3/V6 MEM images; a missing file would leave zero weights)
set nreadmem 0
foreach r [get_runs -filter {IS_SYNTHESIS}] {
    set f [get_property DIRECTORY $r]/runme.log
    if {![file exists $f]} { continue }
    set fp [open $f r]; set lines [split [read $fp] "\n"]; close $fp
    set rm [lsearch -all -inline -nocase $lines "*readmem*"]
    if {[llength $rm] == 0} { continue }
    incr nreadmem [llength $rm]
    set nf 0
    foreach ln $rm { if {[string match -nocase "*could not*" $ln] || [string match -nocase "*cannot*" $ln] || [string match -nocase "*fail*" $ln]} { incr nf } }
    L "readmem in $r: [llength $rm] messages, $nf failures"
    foreach ln [lrange $rm 0 5] { L "    $ln" }
    set bb [lsearch -all -inline -nocase $lines "*black box*"]
    L "black-box messages in $r: [llength $bb]"
    foreach ln [lrange $bb 0 15] { L "    $ln" }
    if {$nf > 0} { FAIL "readmem failures in $r" }
}
if {$FULL && $nreadmem == 0} { FAIL "no readmem message in any synthesis log (BNN parameters not loaded?)" }
L "readmem messages total: $nreadmem"

if {$STAGE eq "synth"} {
    L "JTAG-BOARD-SYNTHESIZED: $PDIR/$PRJ.xpr (routing and timing checks remain)"
    close $LOGF
    close_project
    exit 0
}

# ---------------------------------------------------------------------------------------------------------------------
# implementation, bitstream, debug probes, reports
# ---------------------------------------------------------------------------------------------------------------------
S impl {
    launch_runs impl_1 -to_step write_bitstream -jobs $JOBS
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
    foreach c [lsort [get_clocks]] { L "  clock $c period [get_property PERIOD $c]" }
    set bitname [format "zcu102_jtag_%s.bit" $VARIANT]
    set bit [lindex [glob -nocomplain [get_property DIRECTORY $ir]/*.bit] 0]
    if {$bit eq ""} { error "no bitstream in [get_property DIRECTORY $ir]" }
    file copy -force $bit [file join $OUT $bitname]
    L "bitstream $bit -> [file join $OUT $bitname] ([file size [file join $OUT $bitname]] B)"
    set ltxname [format "zcu102_jtag_%s.ltx" $VARIANT]
    write_debug_probes -force [file join $OUT $ltxname]
    L "debug probes [file join $OUT $ltxname] ([file size [file join $OUT $ltxname]] B)"
}

L "JTAG-BOARD-DONE: [file join $OUT [format "zcu102_jtag_%s.bit" $VARIANT]]"
close $LOGF
close_project
exit 0