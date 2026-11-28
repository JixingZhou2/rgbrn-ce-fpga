<#
.SYNOPSIS
    Rebuild the PS-free ZCU102 board design with the TGn A-F mixture weights (Sec. VI-G) -
    thin entry point of rebuild_board_psfree.ps1 -Mixed.

.DESCRIPTION
    Runs build_zcu102_jtag_mixed_20261124.tcl with -weights mixed: the same block design,
    receiver and CE core as rebuild_board_psfree.ps1; only the six BNN parameter MEM images differ
    (hardware/openwifi-hw-cf2r2/channel_first/model/params_mixed_af).

    Recorded builds of the mixed weights:
      * this flow, 2026-11-24: verified on the board (CE read-back and PER), setup timing at
        200 MHz not met (WNS -0.172 ns, 2,541 failing endpoints in the CE clock domain; hold met);
        the A-F board outcomes were first produced with this bitstream;
      * 2026-11-26: a second implementation of its opt_design checkpoint
        (6_experiments/timing_closure) meets all timing constraints (WNS 0.000 ns, WHS +0.006 ns,
        WPWS +0.500 ns) and reproduced the A-F main-stage outcomes (4,800 packets) and the CSI
        read-back of three cases on the board (6_experiments/board_tc).
    This wrapper runs the first flow only and prints a note: read the timing report of your own
    build, and do not present a bitstream that misses timing as timing-clean.

    All parameters are those of rebuild_board_psfree.ps1 (see Get-Help .\rebuild_board_psfree.ps1
    -Full), without -Weights.

.EXAMPLE
    .\rebuild_board_psfree_mixed.ps1 -Stage bd -DryRun

.EXAMPLE
    .\rebuild_board_psfree_mixed.ps1 -Vivado 'C:\Xilinx\Vivado\2025.2\bin\vivado.bat' -Jobs 4
#>
[CmdletBinding()]
param(
    [ValidateSet('bd', 'prepare', 'synth', 'route')]
    [string]$Stage = 'route',
    [ValidateSet('smoke', 'full')]
    [string]$Variant = 'full',
    [ValidateSet(200, 225, 250)]
    [int]$CeMhz = 200,
    [ValidateRange(1, 64)]
    [int]$Jobs = 4,
    [string]$Project = '',
    [string]$Out = '',
    [string]$Vivado = '',
    [string]$Stamp = '',
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'
& (Join-Path $PSScriptRoot 'rebuild_board_psfree.ps1') @PSBoundParameters -Mixed
