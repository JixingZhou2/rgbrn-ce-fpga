<#
.SYNOPSIS
    Fast synthesis-only check of the channel-first (CF2) CE core (Vivado 2025.2).

.DESCRIPTION
    Convenience wrapper around rebuild_core.ps1 -Stage synth.  It runs
    build.tcl -stage synth, which synthesizes the standalone OOC core and writes
    synthesized.dcp, build_result.json and utilization/timing reports.  Use it
    to confirm that the RTL + shipped XCIs + parameter MEMs are intact; it takes
    roughly 20-30 minutes on a typical host.  -Stage prepare stops after the source
    capture and the IP reads (about a minute).

    For the routed OOC result use rebuild_core.ps1 (stage route, 1-2 hours).
    The full ZCU102 flow is rebuild_board.ps1.

.EXAMPLE
    $env:CF_PYTHON = 'C:\Python312\python.exe'
    .\rebuild_core_synth.ps1 -Vivado 'C:\Xilinx\Vivado\2025.2\bin\vivado.bat'
#>
[CmdletBinding()]
param(
    [string]$Out = '',
    [string]$Params = '',
    [double]$Period = 5.0,
    [string]$Profile = '64',
    [string]$Vivado = '',
    [ValidateSet('prepare', 'synth')]
    [string]$Stage = 'synth'        # last, so that the positions of the other parameters stay as they were
)

$ErrorActionPreference = 'Stop'

$forward = @{
    Stage  = $Stage
    Period = $Period
    Profile = $Profile
}
if ($Out -ne '') { $forward['Out'] = $Out }
if ($Params -ne '') { $forward['Params'] = $Params }
if ($Vivado -ne '') { $forward['Vivado'] = $Vivado }

& (Join-Path $PSScriptRoot 'rebuild_core.ps1') @forward
if ($LASTEXITCODE -ne $null -and $LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
