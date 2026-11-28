# ps_common.tcl -- constants (every address/value with its source), logging, small utilities.
# Pure Tcl.  No hardware commands in this file.
#
# Source abbreviations used in the ::psc::def calls below:
#   BD    openwifi-hw-cf2r2/channel_first/g3/zcu102_channel_first.srcs/sources_1/bd/system/system.bd
#   TB    openwifi-hw-cf2r2/channel_first/g3/vendor_sources/openwifi-hw-cf2r2/ip/openofdm_rx/board_zcu102/sim/tb_system.sv
#   BRG   .../g3/vendor_sources/openwifi-hw-cf2r2/ip/openofdm_rx/board_zcu102/ofdm_rx_dma_bridge.v
#   DMAH  AXI DMA driver xaxidma_hw.h (Vivado 2025.2)
#   PSU   .../g3/zcu102_channel_first.gen/sources_1/bd/system/ip/system_zynq_ultra_ps_e_0_0/psu_init.tcl
#         (SHA-256 B8E6CBB05F14B360700B5FCB295D9288FB37C45007063D14350C236018944EDB)
#   PSUH  ZCU102 generated BSP psu_init.h
#   FSBLH Zynq UltraScale+ FSBL xfsbl_hw.h
#   PMUFW Zynq UltraScale+ PMU firmware
#   XFPDH ZynqMP standalone BSP xfpd_slcr.h
#   PLAN  Recorded PS test protocol (see the PS board README)
#   LOGSW verification/sc_power_20261124/ps_app/src (main.c, linker_ocm.ld)
#   BOOT2 verification/sc_power_20261124/sc_ocm_boot2.xsdb (the logger start that worked on 2026-11-25)

namespace eval ::psc {
    variable C
    variable SRC
    variable ORDER {}
    array set C {}
    array set SRC {}
    variable HERE [file dirname [file normalize [info script]]]
    variable CAMPAIGN [file dirname $HERE]
    variable WS [file normalize [file join $HERE .. .. .. .. ..]]
    variable LOGCH ""
    variable LOGFILE ""
    variable ECHO 1
}

proc ::psc::def {name value src} {
    variable C
    variable SRC
    variable ORDER
    if {![info exists C($name)]} { lappend ORDER $name }
    set C($name) $value
    set SRC($name) $src
}

# ---------------------------------------------------------------- PL address map (g3)
::psc::def RX_BASE   0xA0000000 "BD addressing SEG_openofdm_rx_0_reg0 offset 0x00A0000000 range 64K (lines 2986-2990); TB line 48"
::psc::def BR_BASE   0xA0010000 "BD SEG_ofdm_rx_dma_bridge_0_reg0 offset 0x00A0010000 (lines 2981-2985); TB line 49"
::psc::def DMA_BASE  0xA0020000 "BD SEG_axi_dma_0_Reg offset 0x00A0020000 (lines 2976-2980); TB line 50"
::psc::def PL_LO     0xA0000000 "lowest PL address of the three slaves (BD)"
::psc::def PL_HI     0xA002FFFF "highest PL address of the three 64 KB slaves (BD)"

# openofdm_rx s00_axi registers used (PLAN section 1 table)
::psc::def RX_CTRL   0x00 "TB lines 369-370 (write 1 then 0)"
::psc::def RX_REG1   0x04 "TB line 363"
::psc::def RX_REG2   0x08 "TB line 364"
::psc::def RX_SENS   0x0C "TB line 365"
::psc::def RX_FC     0x10 "TB line 366"
::psc::def RX_TRIG   0x14 "TB line 367"
::psc::def RX_SYM    0x48 "TB line 368"
::psc::def RX_REV    0x7C "TB line 357 (git rev register, read only)"
::psc::def RXV_REG1  0x00000001 "TB line 363"
::psc::def RXV_REG2  0x00400000 "TB line 364"
::psc::def RXV_SENS  100        "TB line 365"
::psc::def RXV_FC    0x06A4E001 "TB line 366"
::psc::def RXV_TRIG  0x00000304 "TB line 367"
::psc::def RXV_SYM   22         "TB line 368"

# ofdm_rx_dma_bridge registers
::psc::def BR_CTRL       0x00 "BRG line 28 (\[0\] run, \[1\] soft reset)"
::psc::def BR_STATUS     0x04 "BRG lines 29-31, 479"
::psc::def BR_DIV        0x08 "BRG line 32 (read only in this harness: STROBE_DIV must stay 5)"
::psc::def BR_REC_MASK   0x18 "BRG line 36 (bit t enables record type t)"
::psc::def BR_DRAIN      0x1C "BRG line 37"
::psc::def BR_SAMPLES    0x24 "BRG line 39"
::psc::def BR_UNDERFLOW  0x28 "BRG line 40"
::psc::def BR_RECORDS    0x2C "BRG line 41"
::psc::def BR_DROPS      0x30 "BRG line 42"
::psc::def BR_PKTS       0x34 "BRG line 43"
::psc::def BR_FCS_OK     0x38 "BRG line 44"
::psc::def BR_ID         0x3C "BRG line 45"
::psc::def BR_ID_VALUE   0x0FD12409 "BRG line 51 (ID_VALUE)"
::psc::def CTRL_RUN      0x1 "BRG line 28; TB line 393"
::psc::def CTRL_SOFTRST  0x2 "BRG line 28; TB line 373"
::psc::def STAT_END      0x10 "BRG line 30 (STATUS bit 4: END record written); TB line 399"
::psc::def STAT_STATE    0x7  "BRG line 29 (state 0 idle ... 5 done)"
::psc::def ST_IDLE       0 "BRG line 29"
::psc::def ST_DONE       5 "BRG line 29"

# AXI DMA (simple mode) registers; S2MM = MM2S offset + 0x30
::psc::def MM2S_DMACR  0x00 "DMAH lines 88,95 (TX channel CR)"
::psc::def MM2S_DMASR  0x04 "DMAH line 96"
::psc::def MM2S_SA     0x18 "DMAH line 101"
::psc::def MM2S_SA_MSB 0x1C "DMAH line 103"
::psc::def MM2S_LENGTH 0x28 "DMAH line 107"
::psc::def S2MM_DMACR  0x30 "DMAH lines 89,95 (RX channel offset 0x30)"
::psc::def S2MM_DMASR  0x34 "DMAH lines 89,96"
::psc::def S2MM_DA     0x48 "DMAH lines 89,105"
::psc::def S2MM_DA_MSB 0x4C "DMAH lines 89,106"
::psc::def S2MM_LENGTH 0x58 "DMAH lines 89,107"
::psc::def DMACR_RUN_IOC 0x00001001 "TB lines 378,382 (RS bit 0 DMAH 121, IOC_IrqEn bit 12 DMAH 156)"
::psc::def DMACR_RESET   0x00000004 "DMAH line 122 (XAXIDMA_CR_RESET_MASK); PLAN H5"
::psc::def DMASR_HALTED  0x00000001 "DMAH line 139"
::psc::def DMASR_IDLE    0x00000002 "DMAH line 140"
::psc::def DMASR_DONE    0x00001002 "DMAH lines 140,156 (Idle + IOC_Irq); TB line 420"
::psc::def DMASR_ERR     0x00004770 "DMAH lines 149,158 (all errors 0x770 + Err_Irq 0x4000); TB line 419"
::psc::def DMASR_IRQ_W1C 0x00007000 "DMAH line 159 (XAXIDMA_IRQ_ALL_MASK, write 1 to clear); PLAN H5 status clear"
::psc::def DMA_MAX_BYTES 67108863 "TB line 43 (C_SG_LENGTH_WIDTH = 26)"
::psc::def MAX_SAMPLES   16777215 "TB line 44 (24-bit record sample index)"

# run constants
::psc::def DRAIN_DEFAULT   20000 "TB lines 37,375; BRG line 210"
::psc::def DRAIN_CLOCKCHK  500000000 "PLAN step 5.8"
::psc::def CLOCKCHK_SAMPLES 1000 "PLAN step 5.8"
::psc::def CLOCKCHK_MS     5000 "PLAN step 5.8 (5.0 s)"
::psc::def CLOCKCHK_TOL_MS 100  "PLAN step 5.8 (within 0.1 s)"
::psc::def SETTLE_MS       5    "PLAN H5 (5 ms settle); TB waits for the input FIFO >= 2 ms (PLAN section 1)"
::psc::def END_TIMEOUT_MS  20000 "PS-free campaign job (p0_2 harness/run_per_campaign.py lines 244-246)"
::psc::def DMA_TIMEOUT_MS  20000 "same"
::psc::def POLL_MS         2     "same"

# DDR buffers (inside the DMA's HP0_DDR_LOW segment 0x0-0x7FFFFFFF, BD lines 3004-3008 and 3044-3048)
::psc::def IQ_BASE   0x60000000 "PLAN H5 (IQ buffer); PLAN section 2 / board_20261120 board_case.py --base"
::psc::def IQ_SIZE   0x01000000 "harness limit: 16 MiB IQ window (all campaign stimuli are < 90 KB)"
::psc::def REC_BASE  0x61000000 "PLAN H5 (record buffer)"
::psc::def REC_SIZE  0x00100000 "harness limit: 1 MiB (board_20261120 board_case.py REC_BYTES)"
::psc::def DDR_TOP   0x80000000 "PLAN H2: DDR below 0x80000000 (BD HP0_DDR_LOW range 2G)"

# PS registers read by this harness (never written unless noted)
::psc::def PS_BOOT_MODE_USER  0xFF5E0200 "FSBLH lines 270-273 (CRL_APB_BOOT_MODE_USER, mode in \[3:0\])"
::psc::def PS_REQ_PWRUP_STAT  0xFFD80110 "PSU line 17535 (PL power-up status, bit 23); PLAN 5.4"
::psc::def PS_PWRUP_PL_BIT    0x00800000 "PSU lines 17519-17535"
::psc::def PS_GPIO5_DATA      0xFF0A0054 "PSU lines 17637-17657 (pl_resetn0 = bank 5 EMIO bit 31); PLAN 5.4"
::psc::def PS_GPIO5_DIRM      0xFF0A0344 "PSU line 17621"
::psc::def PS_GPIO5_OEN       0xFF0A0348 "PSU line 17629"
::psc::def PS_GPIO5_BIT       0x80000000 "PSU lines 17621-17657; PLAN section 1 (bit 31)"
::psc::def PS_AFI_FS          0xFD615000 "PSU lines 17572-17582 (HPM0 FPD width \[9:8\] = 0 for 32 bit); PLAN 3.3"
::psc::def PS_AFI_FS_MASK     0x00000300 "PSU line 17582"
::psc::def PS_AFIFM2_RDCTRL   0xFD380000 "PSU lines 17583-17591 (HP0 read width \[1:0\] = 1 for 64 bit); PLAN 3.3"
::psc::def PS_AFIFM2_WRCTRL   0xFD380014 "PSU lines 17592-17600 (HP0 write width \[1:0\] = 1)"
::psc::def PS_RST_FPD_TOP     0xFD1A0100 "PSU lines 17540-17562 (AFI FM resets, released by psu_afi_config)"
::psc::def PS_AFI_FM2_RST     0x00000200 "PSUH lines 38418-38419 (CRF_APB_RST_FPD_TOP_AFI_FM2_RESET_MASK, HP0)"
::psc::def PS_RST_LPD_TOP     0xFF5E023C "PSU lines 17563-17570 (read only, informational)"
::psc::def PS_RST_DDR_SS      0xFD1A0108 "PSU lines 1228-1235 (bit 3 DDR block reset; orchestrator phase3a check)"
::psc::def PS_RST_DDR_BIT     0x00000008 "PSU line 1235"
::psc::def PS_DDRC_STAT       0xFD070004 "PSU line 18057 (poll mask 0xF == 0x1: normal operating mode)"
::psc::def PS_DDRPHY_PGSR0    0xFD080030 "PSU lines 18028-18104 (PHY status)"
::psc::def PGSR0_OK_MASK      0x80000001 "PMU firmware pm_ddr.c lines 187, 201 (APLOCK, IDONE)"
::psc::def PGSR0_ERR_MASK     0x7FFC0000 "pm_ddr.c lines 188-214 (training error bits 18..30)"

# further PS-side preconditions of the bring-up scripts (harness/bringup/lib/bu_checks.tcl), read only
::psc::def PS_PWR_STATE       0xFFD80100 "PMUFW pmu_global.h line 326 (base 0xFFD80000 line 16); PL = bit 23 line 330"
::psc::def PS_AIB_REQ         0xFF413030 "PMUFW lpd_slcr.h line 533 (ISO_AIBAXI_REQ, base 0xFF410000 line 17)"
::psc::def PS_AIB_ACK         0xFF413040 "PMUFW lpd_slcr.h line 655 (ISO_AIBAXI_ACK)"
::psc::def PS_AIB_AFIFS0      0x00000001 "PMUFW lpd_slcr.h lines 589, 711 (AFIFS0 = FPD master port 0, HPM0 path)"
::psc::def PS_RST_LPD_IOU2    0xFF5E0238 "PMUFW crl_apb.h line 2142 (base 0xFF5E0000 line 17)"
::psc::def PS_GPIO_RESET_BIT  0x00040000 "PMUFW crl_apb.h line 2154 (GPIO_RESET)"

# PS-PL isolation restore before programming, as AMD's PL loaders do (bring-up ::bu::iso_restore)
::psc::def PS_REQ_ISO_STAT    0xFFD80310 "FSBLH line 453 (PMU_GLOBAL_BASEADDR 0xFFD80000 line 377)"
::psc::def PS_REQ_ISO_INT_EN  0xFFD80318 "FSBLH line 446"
::psc::def PS_REQ_ISO_TRIG    0xFFD80320 "FSBLH line 450"
::psc::def PS_ISO_PL_NONPCAP  0x00000004 "FSBLH line 447; zynqmp_fsbl xfsbl_misc.c lines 582-605; xilfpga_v6_9 xilfpga_pcap.c lines 2018-2042"
::psc::def ISO_TIMEOUT_MS     1000       "harness/bringup/lib/bu_hw.tcl ::bu::iso_restore"

# FPD AXI timeout block (ATB), HPM0 port: best-effort backstop (bring-up ::bu::atb_arm)
::psc::def PS_ATB_ERR_ISR     0xFD616000 "XFPDH line 225 (base 0xFD610000 line 22), write 1 to clear"
::psc::def PS_ATB_CMD_STORE   0xFD616010 "XFPDH line 309"
::psc::def PS_ATB_RESP_EN     0xFD616014 "XFPDH line 330"
::psc::def PS_ATB_RESP_TYPE   0xFD616018 "XFPDH line 351"
::psc::def PS_ATB_PRESCALE    0xFD616020 "XFPDH line 372; EN bit 16, VAL bits 15:0 (lines 375-383)"
::psc::def PS_ATB_AFIFS0      0x00000002 "XFPDH lines 235, 319, 340, 361 (AFIFS0 bit 1)"
::psc::def PS_ATB_PRE_EN      0x00010000 "XFPDH line 377 (default ::psboard::ATB_PRESCALE keep sets only this bit: value stays at its reset 0xFFFF, as bring-up -atb-prescale keep)"

# PS registers written only by the power-logger start (copy of BOOT2 lines 8-10 as masked writes with psu_init values)
::psc::def PS_MIO14     0xFF180038 "PSU lines 10379-10380 (MIO_PIN_14 -> I2C0), BOOT2 line 8"
::psc::def PS_MIO15     0xFF18003C "PSU lines 10407-10408 (MIO_PIN_15 -> I2C0), BOOT2 line 9"
::psc::def PS_MIO_MASK  0x000000FE "PSU lines 10380,10408"
::psc::def PS_MIO_VAL   0x00000040 "PSU lines 10380,10408; BOOT2 lines 8-9"
::psc::def PS_I2C0_REF      0xFF5E0120 "PSU lines 710-711 (I2C0_REF_CTRL), BOOT2 line 10"
::psc::def PS_I2C0_REF_MASK 0x013F3F07 "PSU line 711"
::psc::def PS_I2C0_REF_VAL  0x01010F00 "PSU line 711; BOOT2 line 10"

# power logger (unchanged binary)
::psc::def OCM_APP_BASE   0xFFFC0000 "LOGSW linker_ocm.ld line 3 (OCM origin, entry); BOOT2 lines 12-22"
::psc::def OCM_APP_SIZE   0x00001600 "size of sc_power_20261124/ps_app/build_ocm/app_ocm.bin (5632 bytes = BOOT2's 11 x 128-word writes)"
::psc::def PWR_LOG_BASE   0x01000000 "LOGSW main.c line 32"
::psc::def PWR_LOG_MAX    120000     "LOGSW main.c line 33"
::psc::def PWR_HDR_BYTES  32         "LOGSW main.c line 137 (samples start at LOG_BASE + 32)"
::psc::def PWR_SMP_BYTES  36         "LOGSW main.c lines 47-51"
::psc::def PWR_LOG_LIMIT  [format 0x%08X [expr {0x01000000 + 32 + 120000 * 36}]] "end (exclusive) of the log buffer: PWR_LOG_BASE + PWR_HDR_BYTES + PWR_LOG_MAX * PWR_SMP_BYTES"
::psc::def PWR_MAGIC      0x504F5752 "LOGSW main.c line 112"
::psc::def PWR_VERSION    1          "LOGSW main.c line 113"
::psc::def PWR_NRAILS     8          "LOGSW main.c lines 34-36"
::psc::def PWR_ST_ALIVE   1          "LOGSW main.c line 117"
::psc::def PWR_ST_CONF    2          "LOGSW main.c line 154"
::psc::def PWR_ST_FULL    3          "LOGSW main.c line 178"

# identities
::psc::def G3_BIT_SHA     2a391aa714f60d0362e14f2b771c4e3747e0f8e1808ce1ba338fefc0c66095e2 "g3 system_wrapper.bit (PLAN section 1); re-hashed 2026-11-26"
::psc::def G3_PSU_SHA     b8e6cbb05f14b360700b5fcb295d9288fb37c45007063d14350c236018944edb "g3 psu_init.tcl"
::psc::def APP_BIN_SHA    c49bce441a4d54fa3fe78a4347d0b8c73c30b49e574dc32c6f6430e02b74217b "app_ocm.bin (objcopy of app_ocm.elf SHA-256 322E3E36..., PLAN Phase 7)"
::psc::def CABLE_SERIAL {} "Select an explicit cable through RGBRN_JTAG_SERIAL"

proc ::psc::configured {name fallback} {
    if {[info exists ::env($name)] && $::env($name) ne ""} { return $::env($name) }
    return $fallback
}
foreach {name env_name} {G3_BIT_SHA RGBRN_PS_V3_SHA G3_PSU_SHA RGBRN_PS_INIT_SHA CABLE_SERIAL RGBRN_JTAG_SERIAL} {
    set ::psc::C($name) [::psc::configured $env_name $::psc::C($name)]
}
set ::psc::C(G3_BIT_SHA) [string tolower $::psc::C(G3_BIT_SHA)]
set ::psc::C(G3_PSU_SHA) [string tolower $::psc::C(G3_PSU_SHA)]

# PS-free bitstreams that must never be used here (no PS AXI path: any PS access would hang)
variable ::psc::DENY_BITS
set ::psc::DENY_BITS [dict create \
    b355228fce9f7c441d0b2adfa0916a6a5a4a85b7004b35d5e5bbfcc042aea8c1 "PS-free V3 jtag_full_200" \
    7bd2762d0aa2fc540fb31db0fd65acdbbfae4084a8d859043eaf5d41ab845e44 "PS-free mixture jtag_mixed_200" \
    8a27d850d17e4b309f205b759e4672ae90dad3624cfd4b9c9ab62dabb067fa93 "PS-free mixture jtag_mixed_200_r2" \
    0e9b53739b0c6224fb5c3d7b3d94c6600e8853e2ab7bfd8cbef0f0e9a507109e "PS-free jtag_smoke_200"]

# ---------------------------------------------------------------- logging
proc ::psc::iso {{ms ""}} {
    if {$ms eq ""} { set ms [clock milliseconds] }
    set s [expr {$ms / 1000}]
    return [format "%s.%03d" [clock format $s -format {%Y-%m-%dT%H:%M:%S}] [expr {$ms % 1000}]]
}

proc ::psc::open_log {path} {
    variable LOGCH
    variable LOGFILE
    ::psc::close_log
    file mkdir [file dirname $path]
    set LOGCH [open $path a]
    set LOGFILE [file normalize $path]
}

proc ::psc::close_log {} {
    variable LOGCH
    if {$LOGCH ne ""} { catch {close $LOGCH} }
    set LOGCH ""
}

proc ::psc::log {msg} {
    variable LOGCH
    variable ECHO
    set line "[::psc::iso] $msg"
    if {$ECHO} { catch {puts $line} }
    if {$LOGCH ne ""} { catch {puts $LOGCH $line; flush $LOGCH} }
}

# ---------------------------------------------------------------- numbers, files, hashes
proc ::psc::to_int {s} {
    set s [string trim $s]
    if {[regexp {^0[xX][0-9a-fA-F]+$} $s]} { return [expr {$s + 0}] }
    if {[regexp {^-?[0-9]+$} $s]} {
        scan $s %lld v
        return $v
    }
    error "cannot parse integer from '$s'"
}

proc ::psc::hex32 {v} { return [format %08x [expr {$v & 0xFFFFFFFF}]] }
proc ::psc::xaddr {v} { return [format 0x%08X [expr {$v & 0xFFFFFFFF}]] }

proc ::psc::read_bin {path} {
    set f [open $path rb]
    fconfigure $f -translation binary
    set d [read $f]
    close $f
    return $d
}

proc ::psc::write_bin {path data} {
    file mkdir [file dirname $path]
    set f [open $path wb]
    fconfigure $f -translation binary
    puts -nonewline $f $data
    close $f
}

proc ::psc::read_text {path} {
    set f [open $path r]
    fconfigure $f -encoding utf-8
    set d [read $f]
    close $f
    return $d
}

proc ::psc::write_text {path text {translation crlf}} {
    file mkdir [file dirname $path]
    set f [open $path w]
    fconfigure $f -encoding utf-8 -translation $translation
    puts -nonewline $f $text
    close $f
}

proc ::psc::append_line {path line {translation crlf}} {
    file mkdir [file dirname $path]
    set f [open $path a]
    fconfigure $f -encoding utf-8 -translation $translation
    puts $f $line
    close $f
}

# SHA-256 through the Windows certutil tool (present on the target PC; no Tcl package needed)
proc ::psc::sha256 {path} {
    if {![file isfile $path]} { error "sha256: no such file: $path" }
    if {$::tcl_platform(platform) ne "windows"} { return [string tolower [lindex [exec sha256sum -- $path] 0]] }
    set native [file nativename [file normalize $path]]
    if {[catch {exec certutil -hashfile $native SHA256} out]} {
        error "sha256: certutil failed for $path: $out"
    }
    foreach line [split $out \n] {
        set h [string tolower [string map [list " " "" "\r" "" "\t" ""] $line]]
        if {[regexp {^[0-9a-f]{64}$} $h]} { return $h }
    }
    error "sha256: cannot parse certutil output for $path"
}

proc ::psc::csv_field {s} {
    set s [string map [list "\r" " " "\n" " "] $s]
    if {[string first "," $s] >= 0 || [string first "\"" $s] >= 0} {
        return "\"[string map [list "\"" "\"\""] $s]\""
    }
    return $s
}

proc ::psc::csv_line {fields} {
    set out {}
    foreach f $fields { lappend out [::psc::csv_field $f] }
    return [join $out ","]
}

# read a simple CSV (no embedded newlines) -> list of dicts keyed by the header
proc ::psc::csv_read {path} {
    if {![file isfile $path]} { return {} }
    set lines {}
    foreach l [split [::psc::read_text $path] \n] {
        set l [string trimright $l \r]
        if {$l ne ""} { lappend lines $l }
    }
    if {![llength $lines]} { return {} }
    set hdr [split [lindex $lines 0] ,]
    set rows {}
    foreach l [lrange $lines 1 end] {
        set vals [split $l ,]
        set d [dict create]
        foreach h $hdr v $vals { dict set d $h $v }
        lappend rows $d
    }
    return $rows
}

# constants table for review / documentation
proc ::psc::dump_constants {path} {
    variable C
    variable SRC
    variable ORDER
    set out [list "name,value,source"]
    foreach n $ORDER { lappend out [::psc::csv_line [list $n $C($n) $SRC($n)]] }
    ::psc::write_text $path "[join $out \n]\n"
    return [llength $ORDER]
}
