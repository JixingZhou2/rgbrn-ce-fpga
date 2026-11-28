<#
.SYNOPSIS
    Rebuild the channel-first (CF2) channel-estimation core out of context (OOC)
    with AMD Vivado 2025.2.

.DESCRIPTION
    One command that runs
        hardware/openwifi-hw-cf2r2/channel_first/scripts/build.tcl
    with the frozen default configuration of the paper core:
        -interface stream -period 5 -profile 64
    and the requested stage.  The default stage is "route" (synthesis followed by
    opt/place/phys_opt/route on the standalone OOC core).  Use
    rebuild_core_synth.ps1 for a synthesis-only check.

    The build is fully out of context: it does not need the ZCU102 board part or
    any board file.  It only needs the free blk_mem_gen IP (all cf_bram* XCIs are
    shipped in channel_first/ip).

    Vivado runs in 4_fpga/build (git-ignored), so vivado.log, vivado.jou and the
    other files it writes into its working directory stay there.  The console log
    of the run is 4_fpga/build/<name of the output directory>.log.

    The interpreter is taken from $env:RGBRN_PYTHON, $env:CF_PYTHON or
    $env:HWAXI_PYTHON, else python on PATH (not the Microsoft Store alias); it is
    handed to build.tcl as CF_PYTHON and must be Python 3.11 or newer.

    The script ends with an error (exit code 1 with powershell -File) when Vivado
    fails or the completion marker is missing.

.PARAMETER Stage
    route (default), synth or prepare.

.PARAMETER Out
    Fresh output directory.  Must not exist yet.  Defaults to
    4_fpga/build/core_<stage>_<YYYYmmdd_HHMMSS>.  The script extends the build
    output policy so this default location is accepted.

.PARAMETER Params
    Directory with the six model parameter MEM files.  Omit to use the default
    v6 parameter set shipped in
    hardware/openwifi-hw-cf2r2/ip/openofdm_rx/verilog/bnn_params.
    Pass -Params ...\channel_first\model\params_v3 to build the V3 checkpoint.

.PARAMETER Period
    Core clock period in ns.  Default 5.0 (200 MHz).

.PARAMETER Profile
    One full-map bank count (power of two, 1..64) or 15 comma-separated
    full/mid counts, given as one quoted string.  Default 64.

.PARAMETER Vivado
    vivado.bat, the Vivado install directory (...\2025.2\Vivado) or its bin
    folder.  Default: $env:VIVADO, $env:CF_VIVADO, $env:HWAXI_VIVADO, then
    vivado on PATH.

.EXAMPLE
    $env:CF_PYTHON = 'C:\Python312\python.exe'
    .\rebuild_core.ps1 -Vivado 'C:\Xilinx\Vivado\2025.2'

.EXAMPLE
    .\rebuild_core.ps1 -Stage synth -Params ..\hardware\openwifi-hw-cf2r2\channel_first\model\params_v3
#>
[CmdletBinding()]
param(
    [ValidateSet('prepare', 'synth', 'route')]
    [string]$Stage = 'route',
    [string]$Out = '',
    [string]$Params = '',
    [double]$Period = 5.0,
    [string]$Profile = '64',
    [string]$Vivado = ''
)

$ErrorActionPreference = 'Stop'

$RepoRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
. (Join-Path $RepoRoot 'tools\resolve_tools.ps1')
$Tcl = Join-Path $RepoRoot 'hardware/openwifi-hw-cf2r2/channel_first/scripts/build.tcl'
if (-not (Test-Path -LiteralPath $Tcl -PathType Leaf)) {
    throw "Expected build.tcl at $Tcl"
}

$python = Resolve-RgbrnPython
if ($python -eq '') { throw (Get-RgbrnNoPythonMessage) }
Assert-RgbrnPythonVersion $python

if ($Out -eq '') {
    $stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
    $Out = Join-Path $RepoRoot "4_fpga/build/core_${Stage}_$stamp"
}
$Out = Get-RgbrnFullPath $Out
if (Test-Path -LiteralPath $Out) {
    throw "Output directory already exists, choose a fresh -Out: $Out"
}
$paramsDir = ''
if ($Params -ne '') {
    $paramsDir = (Resolve-Path -LiteralPath $Params).ProviderPath
}

$vivadoBat = Resolve-RgbrnVivado -Explicit $Vivado
if ($vivadoBat -eq '') {
    throw ('Vivado 2025.2 was not found. Pass -Vivado <vivado.bat or install directory>, set $env:VIVADO, ' +
           'or add <Vivado>\bin to PATH.')
}

$buildRoot = Join-Path $RepoRoot '4_fpga\build'
Assert-RgbrnVivadoFolder $buildRoot
New-Item -ItemType Directory -Force -Path $buildRoot | Out-Null
$log = Join-Path $buildRoot ((Split-Path -Leaf $Out) + '.log')

$arguments = @(
    '-mode', 'batch', '-notrace',
    '-source', $Tcl,
    '-tclargs',
    '-interface', 'stream',
    '-period', $Period.ToString([System.Globalization.CultureInfo]::InvariantCulture),
    '-profile', $Profile,
    '-stage', $Stage,
    '-out', $Out
)
if ($paramsDir -ne '') {
    $arguments += @('-params', $paramsDir)
}
$arguments = @($arguments | ForEach-Object { ConvertTo-RgbrnBatchArg $_ })   # a comma list must stay one argument

Write-Host "== CE core OOC build =="
Write-Host "   vivado : $vivadoBat"
Write-Host "   python : $python"
Write-Host "   stage  : $Stage"
Write-Host "   out    : $Out"
Write-Host "   log    : $log"
Write-Host ''

$previousCfPython = $env:CF_PYTHON
$exitCode = $null
Push-Location -LiteralPath $buildRoot       # vivado.log, vivado.jou, .Xil and the like stay in the build folder
try {
    $env:CF_PYTHON = $python
    # Windows PowerShell 5.1 turns native stderr lines into terminating errors under 'Stop'.
    $ErrorActionPreference = 'Continue'
    $global:LASTEXITCODE = $null
    & $vivadoBat @arguments 2>&1 | ForEach-Object { ConvertTo-RgbrnLine $_ } | Tee-Object -FilePath $log
    $exitCode = $LASTEXITCODE
}
finally {
    $ErrorActionPreference = 'Stop'
    $env:CF_PYTHON = $previousCfPython
    Pop-Location
}

if ($null -eq $exitCode) {
    throw "Vivado could not be started: $vivadoBat"
}
if ($exitCode -ne 0) {
    throw "Vivado failed with exit code $exitCode. See $log"
}

if ($Stage -eq 'prepare') {
    $marker = 'CF-BUILD-PREPARED'
} else {
    $marker = 'CF-BUILD-COMPLETED'
}
$logText = Get-Content -LiteralPath $log -Raw
if (-not (Test-RgbrnMarker $logText $marker)) {
    throw "Vivado exited successfully but '$marker' is missing from $log"
}

$reports = Join-Path $Out 'reports'
$result = Join-Path $Out 'build_result.json'
Write-Host ''
Write-Host "== build finished: $Out =="
if (Test-Path -LiteralPath $result) {
    Get-Content -LiteralPath $result -Raw | Write-Host
}
if ($Stage -ne 'prepare') {      # the prepare stage writes no report
    Write-Host "reports: $reports"
    Write-Host "  utilization_synth*.rpt / utilization_route*.rpt / timing_*.rpt"
}
