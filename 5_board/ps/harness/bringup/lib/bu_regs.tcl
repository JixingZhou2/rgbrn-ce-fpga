# bu_regs.tcl -- every address, bit and expected value used by the bring-up scripts, with its source.
# Nothing here is measured on the board. Paths used in the source tags:
#   PSU   = openwifi-hw-cf2r2/channel_first/g3/zcu102_channel_first.gen/sources_1/bd/system/ip/
#           system_zynq_ultra_ps_e_0_0/psu_init.tcl                       (SHA-256 B8E6CBB0...)
#   VIP   = Vivado 2025.2 data/ip/xilinx/zynq_ultra_ps_e_vip_v1_0/hdl/zynq_ultra_ps_e_vip_v1_0_22_reg_params.sv
#   FPDH  = Vivado 2025.2 data/embeddedsw/lib/bsp/standalone_v9_2/src/arm/ARMv8/includes_ps/platform/ZynqMP/xfpd_slcr.h
#   PMUFW = Vivado 2025.2 data/embeddedsw/lib/sw_apps/zynqmp_pmufw/src/
#   FSBL  = Vivado 2025.2 data/embeddedsw/lib/sw_apps/zynqmp_fsbl/src/
#   DMAH  = Vivado 2025.2 data/embeddedsw/XilinxProcessorIPLib/drivers/axidma_v9_20/src/xaxidma_hw.h
#   BSDL  = Vivado 2025.2 data/parts/xilinx/zynquplus/public/bsdl/xczu9eg_ffvb1156.bsd
#   BR    = g3/vendor_sources/openwifi-hw-cf2r2/ip/openofdm_rx/board_zcu102/ofdm_rx_dma_bridge.v
#   TB    = same folder, sim/tb_system.sv          XDC = same folder, zcu102_bnn.xdc

namespace eval ::bu::reg {
    variable ps {}
}

# access: r = read only here, w = may be written (read-modify-write with read-back), w1c = write 1 to clear
proc ::bu::reg::def {name addr access src} {
    variable ps
    set a [expr {$addr}]
    dict set ps $a [list $name $access $src]
    variable $name
    set $name $a
}

# --- PS widths and AFI resets: exactly the registers of psu_afi_config
::bu::reg::def CRF_RST_FPD_TOP  0xFD1A0100 w   "PSU:17539-17562; PMUFW/crf_apb.h:808-828 AFI_FM0..5 = bits 7..12"
::bu::reg::def CRL_RST_LPD_TOP  0xFF5E023C w   "PSU:17563-17570"
::bu::reg::def FPD_AFI_FS       0xFD615000 w   "PSU:17571-17582; FPDH:206-220 DW_SS0_SEL bits 9:8 = HPM0 width, 0 = 32 bit"
::bu::reg::def AFIFM2_RDCTRL    0xFD380000 w   "PSU:17583-17591 bits 1:0, 1 = 64 bit (S_AXI_HP0)"
::bu::reg::def AFIFM2_WRCTRL    0xFD380014 w   "PSU:17592-17600"
# --- boot mode, DDR health (read only)
::bu::reg::def BOOT_MODE_USER   0xFF5E0200 r   "VIP:9007"
::bu::reg::def CRF_RST_DDR_SS   0xFD1A0108 r   "VIP:8801; PMUFW/crf_apb.h:902 DDR_RESET = bit 3"
::bu::reg::def DDRC_STAT        0xFD070004 r   "PSU:18057; PMUFW/pm_ddr.c:101-104 operating mode bits 2:0, 1 = normal"
::bu::reg::def DDRPHY_PGSR0     0xFD080030 r   "PSU:18028-18075; PMUFW/pm_ddr.c:187-214 IDONE bit 0, error bits 18..30, APLOCK bit 31"
# --- PL power, isolation, fabric reset
::bu::reg::def PWR_STATE        0xFFD80100 r   "PMUFW/pmu_global.h:326-330 PL = bit 23; FSBL/xfsbl_hw.h:405"
::bu::reg::def REQ_PWRUP_STATUS 0xFFD80110 r   "PSU:17530-17535 PL = bit 23"
::bu::reg::def REQ_PWRUP_INT_EN 0xFFD80118 r   "PSU:17512-17520"
::bu::reg::def GPIO_DATA_5      0xFF0A0054 w   "PSU:17630-17657 bit 31 = pl_resetn0 (EMIO); s3 pulses it as psu_init does"
::bu::reg::def GPIO_DIRM_5      0xFF0A0344 r   "PSU:17614-17621"
::bu::reg::def GPIO_OEN_5       0xFF0A0348 r   "PSU:17622-17629"
::bu::reg::def CRL_RST_LPD_IOU2 0xFF5E0238 r   "VIP:9023; PMUFW/crl_apb.h:2152-2154 GPIO_RESET = bit 18"
::bu::reg::def CSU_PCAP_STATUS  0xFFCA3010 r   "FSBL/xfsbl_hw.h:95-101 PL_DONE = bit 3"
# --- PS-PL isolation restore before reprogramming (PL non-PCAP isolation = bit 2), as AMD's PL loaders do:
#     FSBL XFsbl_PcapInit -> XFsbl_IsolationRestore (xfsbl_bs.c:94, xfsbl_misc.c:582-605) and
#     xilfpga XFpga_PreConfigPcap -> XFpga_IsolationRestore (xilfpga_v6_9 xilfpga_pcap.c:481-511, 2018-2042);
#     afterwards the PL power-up request (psu_ps_pl_isolation_removal) removes it (xilfpga_pcap.c:597-608).
#     access w1 = plain write of the request mask (enable / trigger registers, not read back)
::bu::reg::def REQ_ISO_STATUS   0xFFD80310 r   "FSBL/xfsbl_hw.h:445-453; xilfpga_pcap.h:162-165; VIP:18729"
::bu::reg::def REQ_ISO_INT_EN   0xFFD80318 w1  "FSBL/xfsbl_hw.h:445-447; VIP:18731"
::bu::reg::def REQ_ISO_TRIG     0xFFD80320 w1  "FSBL/xfsbl_hw.h:449-450; VIP:18735"
# --- PL clock 0 (psaxi is clocked by pl_clk0)
::bu::reg::def CRL_PL0_REF_CTRL 0xFF5E00C0 w   "PSU:864-882; PMUFW/crl_apb.h:805-819"
::bu::reg::def CRL_IOPLL_CTRL   0xFF5E0020 r   "PSU:150-217; PMUFW/crl_apb.h:87-113"
::bu::reg::def CRL_IOPLL_FRAC   0xFF5E0028 r   "VIP:8819; PMUFW/crl_apb.h:145-163"
::bu::reg::def CRL_RPLL_CTRL    0xFF5E0030 r   "PSU:31-98; PMUFW/crl_apb.h:170-196"
::bu::reg::def CRL_RPLL_FRAC    0xFF5E0038 r   "VIP:8825"
::bu::reg::def CRL_PLL_STATUS   0xFF5E0040 r   "PSU:81-86; PMUFW/crl_apb.h:253-267 IOPLL_LOCK bit 0, RPLL_LOCK bit 1"
::bu::reg::def CRF_DPLL_CTRL    0xFD1A002C r   "VIP:8733; PMUFW/crf_apb.h:170-196"
::bu::reg::def CRF_DPLL_FRAC    0xFD1A0034 r   "VIP:8737; PMUFW/crf_apb.h:228-246"
::bu::reg::def CRF_PLL_STATUS   0xFD1A0044 r   "VIP:8745; PMUFW/crf_apb.h:352-354 DPLL_LOCK bit 1"
::bu::reg::def CRF_DPLL_TO_LPD  0xFD1A004C r   "VIP:8749; PMUFW/crf_apb.h:374-376 DIVISOR0 bits 13:8"
# --- AXI isolation block of the FPD-to-HPM0 path (PMUFW enables it around PL power down)
::bu::reg::def AIB_ERR_ISR      0xFF413000 r   "VIP:17849; PMUFW/lpd_slcr.h:253"
::bu::reg::def AIB_REQ          0xFF413030 r   "VIP:17865; PMUFW/lpd_slcr.h:533-589 AFIFS0 = bit 0; xpfw_aib.c; pm_power.c:482-507"
::bu::reg::def AIB_ACK          0xFF413040 r   "VIP:17869; PMUFW/lpd_slcr.h:655; xpfw_aib.c:52-60"
# --- FPD AXI timeout block (ATB). AFIFS0 = bit 1 (AFI_FS0 = M_AXI_HPM0_FPD, same naming as the AIB above)
::bu::reg::def ATB_ERR_ISR      0xFD616000 w1c "FPDH:222-241; VIP:13683"
::bu::reg::def ATB_CMD_STORE_EN 0xFD616010 w   "FPDH:306-325 reset 7; VIP:13691"
::bu::reg::def ATB_RESP_EN      0xFD616014 w   "FPDH:327-346 reset 0; VIP:13693"
::bu::reg::def ATB_RESP_TYPE    0xFD616018 w   "FPDH:348-367 reset 7; VIP:13695"
::bu::reg::def ATB_PRESCALE     0xFD616020 w   "FPDH:369-383 EN bit 16, VAL bits 15:0, reset 0x0000FFFF; VIP:13697"
# --- SMMU global control (s9 report only)
::bu::reg::def SMMU_SCR0        0xFD800000 r   "VIP:24893"
::bu::reg::def SMMU_NSCR0       0xFD800400 r   "VIP:24947; PMUFW/pm_master.c:825-865 (CLIENTPD = SMMU bypass)"

namespace eval ::bu::reg {
    # expected psu_init.tcl operations (op address mask value); the script stops if the sourced file differs
    variable afi_ops {
        {mask_write 0xFD1A0100 0x00001F80 0x00000000}
        {mask_write 0xFF5E023C 0x00080000 0x00000000}
        {mask_write 0xFD615000 0x00000300 0x00000000}
        {mask_write 0xFD380000 0x00000003 0x00000001}
        {mask_write 0xFD380014 0x00000003 0x00000001}
    }
    # PSU:17510-17536
    variable iso_ops {
        {mask_write 0xFFD80118 0x00800000 0x00800000}
        {mask_write 0xFFD80120 0x00800000 0x00800000}
        {mask_poll  0xFFD80110 0x00800000 0x00000000}
    }
    # PSU:17603-17658
    variable rst_ops {
        {mask_write 0xFF0A002C 0xFFFF0000 0x80000000}
        {mask_write 0xFF0A0344 0xFFFFFFFF 0x80000000}
        {mask_write 0xFF0A0348 0xFFFFFFFF 0x80000000}
        {mask_write 0xFF0A0054 0xFFFFFFFF 0x80000000}
        {mask_delay 0x00000000 1}
        {mask_write 0xFF0A0054 0xFFFFFFFF 0x00000000}
        {mask_delay 0x00000000 1}
        {mask_write 0xFF0A0054 0xFFFFFFFF 0x80000000}
    }

    # DDR windows the bring-up may touch (inside DDR_LOW, reachable by the PL DMA)
    variable ddr_windows {
        0x01000000 0x01FFFFFF
        0x60000000 0x60FFFFFF
        0x61000000 0x610FFFFF
    }
    variable iq_base   0x60000000
    variable rec_base  0x61000000
    variable rec_bytes 0x00100000

    # PL map (g3 system.bd; B20 STATUS.md; TB:48-50)
    variable RX  0xA0000000
    variable BRG 0xA0010000
    variable DMA 0xA0020000
    variable psaxi_pl {0xA0010000}
    # g3: only the registers of PS_TEST_PLAN.md section 1
    variable g3_pl {
        0xA0000000 0xA0000004 0xA0000008 0xA000000C 0xA0000010 0xA0000014 0xA0000048 0xA000007C
        0xA0010000 0xA0010004 0xA0010008 0xA0010018 0xA001001C 0xA0010024 0xA0010028 0xA001002C
        0xA0010030 0xA0010034 0xA0010038 0xA001003C
        0xA0020000 0xA0020004 0xA0020018 0xA002001C 0xA0020028
        0xA0020030 0xA0020034 0xA0020048 0xA002004C 0xA0020058
    }
    # bridge: BR:27-45, 479 (STATUS word), 50-51 (ID)
    variable BRG_ID       0x0FD12409
    # RX revision register: g3 verilog/openofdm_rx_git_rev.v:1 and openofdm_rx.v:149
    variable RX_REV       0xCAFE0001
    # DMA bits: DMAH:121-158
    variable DMA_RUNSTOP  0x00000001
    variable DMA_RESET    0x00000004
    variable DMA_HALTED   0x00000001
    variable DMA_IDLE     0x00000002
    variable DMA_IOC      0x00001000
    variable DMA_ERRS     0x00004770

    # JTAG: BSDL:1761 IR length, 1764 IDCODE, 1767 BYPASS, 1769 SAMPLE, 1848-1853 IDCODE value, 1876 length
    variable JTAG_IDCODE_DEV "24738093"
    variable IR_LEN       12
    variable IR_IDCODE    0x249
    variable IR_SAMPLE    0xFC1
    variable IR_BYPASS    0xFFF
    variable IDCODE_LOW28 0x4738093
    variable BSR_LEN      1972
    # led_8bits[0..7] (XDC:13-20: AG14 AF13 AE13 AJ14 AJ15 AH13 AH14 AL12); BSDL:1919-1941 cell numbers
    variable LED_OUT  {60 57 54 51 48 45 42 39}
    variable LED_IN   {61 58 55 52 49 46 43 40}
    variable LED_CTRL {59 56 53 50 47 44 41 38}
    # heartbeat = bit 26 of a counter on the 100.010-MHz bridge clock (BR:518-535; plan section 1)
    variable HB_HALF_S    0.671021
    variable PS_REF_HZ    33330000.0   ;# g3 system.bd PSU__PSS_REF_CLK__FREQMHZ 33.330
}

# expected artifacts (hashes of the files on disk, re-checked before use)
namespace eval ::bu::art {
    variable g3_bit   work/ps_build/v3/artifacts/system_wrapper.bit
    variable g3_sha   2A391AA714F60D0362E14F2B771C4E3747E0F8E1808CE1BA338FEFC0C66095E2
    variable psu      work/ps_build/v3/artifacts/psu_init.tcl
    variable psu_sha  B8E6CBB05F14B360700B5FCB295D9288FB37C45007063D14350C236018944EDB
    variable psaxi_bit work/ps_build/psaxi/system_wrapper.bit
    variable psaxi_sha 22520F12E3267EE0B3EFDAA1A487D62D0A0EB7D1118BF91DA8D4A246F3A2C2DE
    # smoke case m7_snr22_b000 (p0_2_ce_bitexact_20261121; PS_TEST_PLAN.md phase 6)
    variable iq_rel   data/m7_snr22_b000_iq.bin
    variable iq_sha   F29F612C47EE2FDF967BBDAEC187419D5F925BC25F5FCCF8492DBB61E986A8E0
    variable rec_ref  5_board/ps/evidence/tgn_b_csi/rtl_reference/m7_snr22_b000/model_records.txt
    variable rec_sha  61FC5EF8EDDAB748CDA4F5180CBF794FB9B08AD93340DFEAF868F3B2902028D1
    variable smoke {samples 16200 pkts 10 fcs_ok 8 drops 0 underflow 0 records 2701 s2mm_bytes 21608 csi_words 1280}
}

# Rebuilt artifacts are selected per session from the validated local manifest.
foreach {name key} {g3_bit RGBRN_PS_V3_BIT g3_sha RGBRN_PS_V3_SHA
                    psu RGBRN_PS_INIT psu_sha RGBRN_PS_INIT_SHA
                    psaxi_bit RGBRN_PS_AXI_BIT psaxi_sha RGBRN_PS_AXI_SHA} {
    if {[info exists ::env($key)] && $::env($key) ne ""} { set ::bu::art::$name $::env($key) }
}
