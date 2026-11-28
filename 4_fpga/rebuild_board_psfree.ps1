<#
.SYNOPSIS
    Rebuild the optional PS-free (JTAG-to-AXI) ZCU102 lab design with AMD Vivado 2025.2.

.DESCRIPTION
    Runs  hardware/openwifi-hw-cf2r2/ip/openofdm_rx/board_zcu102/build/build_zcu102_jtag.tcl
    (or, with -Mixed, build_zcu102_jtag_mixed_20261124.tcl) in batch Vivado.  The design has no
    Zynq PS: a JTAG-to-AXI master, an AXI DMA, an IQ and a record BRAM, the playback/capture
    bridge, the openofdm receiver with the channel-first CE core and an MMCM-locked self-reset.
    Architecture and address map: docs/BOARD_TEST.md.

    The command line is the one documented in docs/BOARD_TEST.md, section 3, with -notrace added
    (so that Vivado does not echo the sourced script into the log):

        vivado -mode batch -notrace -source <build_zcu102_jtag.tcl> -tclargs -stage route
               -variant full -weights v3 -ce-mhz 200 -jobs 4 -project <new dir> -out <new dir>

    Stages (marker printed by the Tcl script on success):
        bd       block design validated, no synthesis        JTAG-BD-VALID
        prepare  project + IP + block design + wrapper       JTAG-BOARD-PREPARED
        synth    synthesis only                              JTAG-BOARD-SYNTHESIZED
        route    synth + impl + bitstream + .ltx + reports   JTAG-BOARD-DONE
    A marker (and BUILD-FAIL) counts only where the script prints it, at the start of a line.

    Requirements: Vivado 2025.2, ZCU102 board files xilinx.com:zcu102:part0:3.4, Python 3.11+
    ($env:RGBRN_PYTHON, $env:CF_PYTHON or $env:HWAXI_PYTHON, else python on PATH; handed to the
    Tcl script as CF_PYTHON), and for the stages synth/route the AMD Viterbi IP licence
    (viterbi_v7_0) of the receiver.  Stages bd and prepare run without it.  The scripts refuse to
    overwrite an existing project or output directory and accept directories inside
    hardware/openwifi-hw-cf2r2 only.  Vivado runs in 4_fpga/build (git-ignored), so vivado.log,
    vivado.jou and the other files it writes into its working directory stay there.

    After a successful route stage the bitstream SHA-256 is printed and
    extract_impl_numbers.py writes impl_numbers.csv / impl_summary.csv (numbers only, no host or
    path lines) next to the reports.  The generated bitstream has its own SHA-256. The script ends with an error (exit
    code 1 with powershell -File) when the build fails, its marker is missing, or after route the
    bitstream or the extracted numbers are missing.

.PARAMETER Stage
    bd | prepare | synth | route (default route).

.PARAMETER Variant
    full (the test architecture, default) or smoke (infrastructure only, no receiver).

.PARAMETER Weights
    v3 (default, paper TGn-B weights from channel_first/model/params_v3) or v6
    (hardware/.../ip/openofdm_rx/verilog/bnn_params).  Ignored with -Mixed.

.PARAMETER CeMhz
    CE clock in MHz: 200 (default, the paper), 225 or 250.  The receiver/AXI clock is 100 MHz.

.PARAMETER Jobs
    Vivado job count (default 4, as in BOARD_TEST.md).

.PARAMETER Project
    Fresh Vivado project directory inside hardware/openwifi-hw-cf2r2 (keep the path short).
    Default: hardware/openwifi-hw-cf2r2/channel_first/jt_<variant>_<stamp>.

.PARAMETER Out
    Fresh output directory inside hardware/openwifi-hw-cf2r2.
    Default: hardware/openwifi-hw-cf2r2/results/jtag_<variant>_<CeMhz>_<stamp>.

.PARAMETER Vivado
    vivado.bat, the Vivado install directory or its bin folder.  Default: $env:VIVADO,
    $env:CF_VIVADO, $env:HWAXI_VIVADO, then vivado on PATH.

.PARAMETER Stamp
    Timestamp suffix of the default directories (default: current time).

.PARAMETER Mixed
    Use build_zcu102_jtag_mixed_20261124.tcl with -weights mixed (mixed A-F weights from
    channel_first/model/params_mixed_af).  Recorded builds: the run of this flow of 2026-11-24 was
    verified on the board with setup timing at 200 MHz not met (WNS -0.172 ns); a second
    implementation of its opt_design checkpoint (2026-11-26, 6_experiments/timing_closure) meets all
    timing constraints (WNS 0.000 ns, WHS +0.006 ns).  Use rebuild_board_psfree_mixed.ps1 as the
    entry point.

.PARAMETER DryRun
    Print the resolved command and directories and exit; nothing is started or created.

.EXAMPLE
    .\rebuild_board_psfree.ps1 -Stage bd -DryRun

.EXAMPLE
    $env:CF_PYTHON = 'C:\Python312\python.exe'
    .\rebuild_board_psfree.ps1 -Vivado 'C:\Xilinx\Vivado\2025.2\bin\vivado.bat' -Jobs 4
#>
[CmdletBinding()]
param(
    [ValidateSet('bd', 'prepare', 'synth', 'route')]
    [string]$Stage = 'route',
    [ValidateSet('smoke', 'full')]
    [string]$Variant = 'full',
    [ValidateSet('v3', 'v6')]
    [string]$Weights = 'v3',
    [ValidateSet(200, 225, 250)]
    [int]$CeMhz = 200,
    [ValidateRange(1, 64)]
    [int]$Jobs = 4,
    [string]$Project = '',
    [string]$Out = '',
    [string]$Vivado = '',
    [string]$Stamp = '',
    [switch]$Mixed,
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'

$RepoRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
. (Join-Path $RepoRoot 'tools\resolve_tools.ps1')
$Hw = Join-Path $RepoRoot 'hardware/openwifi-hw-cf2r2'
$Cf = Join-Path $Hw 'channel_first'
$BuildDir = Join-Path $Hw 'ip/openofdm_rx/board_zcu102/build'
$TclName = 'build_zcu102_jtag.tcl'
$WeightsArg = $Weights
$Tag = $Variant
if ($Mixed) {
    $TclName = 'build_zcu102_jtag_mixed_20261124.tcl'
    $WeightsArg = 'mixed'
    $Tag = "${Variant}_mixed"
}
$Tcl = Join-Path $BuildDir $TclName
if (-not (Test-Path -LiteralPath $Tcl -PathType Leaf)) { throw "Missing Tcl script: $Tcl" }

if ($Stamp -eq '') { $Stamp = Get-Date -Format 'yyyyMMdd_HHmm' }
if ($Project -eq '') { $Project = Join-Path $Cf "jt_${Tag}_$Stamp" }
if ($Out -eq '') { $Out = Join-Path $Hw "results/jtag_${Tag}_${CeMhz}_$Stamp" }
$Project = Get-RgbrnFullPath $Project
$Out = Get-RgbrnFullPath $Out

foreach ($d in @($Project, $Out)) {
    if (-not (Test-RgbrnInside -Path $d -Tree $Hw)) {
        throw "Directory must be inside $Hw (the Tcl script refuses anything else): $d"
    }
    if (Test-Path -LiteralPath $d) { throw "Refusing to overwrite an existing directory: $d" }
}
if ($Project.Length -gt 80) {
    Write-Warning ("Project path is $($Project.Length) characters long; Vivado warns above about 80. " +
                   "Use a shorter checkout path or pass -Project.")
}

$vivadoBat = Resolve-RgbrnVivado -Explicit $Vivado
$python = Resolve-RgbrnPython
if (-not $DryRun) {
    if ($vivadoBat -eq '') { throw 'Vivado 2025.2 was not found. Pass -Vivado <vivado.bat or install dir>, set $env:VIVADO, or add <Vivado>/bin to PATH.' }
    if ($python -eq '') { throw (Get-RgbrnNoPythonMessage) }
    Assert-RgbrnPythonVersion $python
}

$tclArgs = @('-stage', $Stage, '-variant', $Variant, '-weights', $WeightsArg,
             '-ce-mhz', "$CeMhz", '-jobs', "$Jobs", '-project', $Project, '-out', $Out)
$vivadoShown = $vivadoBat
if ($vivadoShown -eq '') { $vivadoShown = '<vivado.bat: not found - pass -Vivado>' }
$pythonShown = $python
if ($pythonShown -eq '') { $pythonShown = '<not found - set RGBRN_PYTHON or CF_PYTHON>' }

$markers = @{ bd = 'JTAG-BD-VALID'; prepare = 'JTAG-BOARD-PREPARED'; synth = 'JTAG-BOARD-SYNTHESIZED'; route = 'JTAG-BOARD-DONE' }
$marker = $markers[$Stage]
$logDir = Join-Path $RepoRoot '4_fpga/build'
$log = Join-Path $logDir "psfree_${Tag}_${Stage}_$Stamp.log"

Write-Host ''
if ($DryRun) { Write-Host '== PS-free ZCU102 board build: DRY RUN (nothing is started or created) ==' }
else { Write-Host '== PS-free ZCU102 board build ==' }
Write-Host "  script    : $TclName"
Write-Host "  stage     : $Stage   variant: $Variant   weights: $WeightsArg   CE: $CeMhz MHz   jobs: $Jobs"
Write-Host "  project   : $Project"
Write-Host "  output    : $Out"
Write-Host "  log       : $log"
Write-Host "  CF_PYTHON : $pythonShown"
Write-Host "  marker    : $marker"
Write-Host "  work dir  : $logDir   (vivado.log, vivado.jou)"
Write-Host '  command   :'
$tclArgsShown = ($tclArgs | ForEach-Object { if ($_ -match '\s') { "'$_'" } else { $_ } }) -join ' '   # copy-paste safe when the checkout path has spaces
Write-Host ("    & '{0}' -mode batch -notrace -source '{1}' -tclargs {2}" -f $vivadoShown, $Tcl, $tclArgsShown)
if ($Stage -in @('synth', 'route')) {
    Write-Host '  note      : synthesis of the receiver needs the AMD Viterbi IP licence (viterbi_v7_0).'
}
if ($Mixed -and $Stage -in @('synth', 'route')) {
    Write-Host '  note      : recorded run of this mixed-weight flow: PASS on the board, setup timing at 200 MHz not met (WNS -0.172 ns).'
    Write-Host '  note      : a second implementation of its opt_design checkpoint meets timing (WNS 0.000 ns, 6_experiments/timing_closure); check your reports.'
}
if ($DryRun) {
    if ($vivadoBat -eq '') { Write-Warning 'Vivado was not found; a real run needs -Vivado or $env:VIVADO.' }
    if ($python -eq '') { Write-Warning 'No Python found; a real run needs $env:RGBRN_PYTHON or $env:CF_PYTHON.' }
    exit 0
}

Assert-RgbrnVivadoFolder $logDir
New-Item -ItemType Directory -Force -Path $logDir | Out-Null

$arguments = @('-mode', 'batch', '-notrace', '-source', $Tcl, '-tclargs') + $tclArgs
$arguments = @($arguments | ForEach-Object { ConvertTo-RgbrnBatchArg $_ })
$previousCfPython = $env:CF_PYTHON
$code = $null
Push-Location -LiteralPath $logDir          # vivado.log, vivado.jou, .Xil and the like stay in the build folder
try {
    $env:CF_PYTHON = $python
    # Windows PowerShell 5.1 turns native stderr lines into terminating errors under 'Stop'.
    $ErrorActionPreference = 'Continue'
    $global:LASTEXITCODE = $null
    & $vivadoBat @arguments 2>&1 | ForEach-Object { ConvertTo-RgbrnLine $_ } | Tee-Object -FilePath $log
    $code = $LASTEXITCODE
}
finally {
    $ErrorActionPreference = 'Stop'
    $env:CF_PYTHON = $previousCfPython
    Pop-Location
}
if ($null -eq $code) { throw "Vivado could not be started: $vivadoBat" }
$text = Get-Content -LiteralPath $log -Raw
if (Test-RgbrnMarker $text 'BUILD-FAIL') { throw "Build failed (BUILD-FAIL in the log). See $log and $Out\build_log.txt" }
$markerFound = Test-RgbrnMarker $text $marker
if (-not $markerFound) { throw "Stage '$Stage' did not reach marker '$marker' (Vivado exit code $code). See $log" }
if ($code -ne 0) {
    # Vivado counts handled ERROR messages (IP generation retries) in its batch exit code;
    # the completion marker is authoritative, as in rebuild_board.ps1.
    Write-Warning "Vivado returned exit code $code after '$marker' (handled messages inside the flow); continuing"
}
Write-Host "Stage '$Stage' OK ($marker)"

$problems = @()
if ($Stage -eq 'route') {
    $bit = Join-Path $Out "zcu102_jtag_$Variant.bit"
    if (Test-Path -LiteralPath $bit -PathType Leaf) {
        $h = Get-FileHash -LiteralPath $bit -Algorithm SHA256
        Write-Host "  bitstream : $bit"
        Write-Host ("  size      : {0} B   SHA-256 {1}" -f (Get-Item -LiteralPath $bit).Length, $h.Hash.ToLower())
    } else {
        $problems += "bitstream not found: $bit"
    }
    $extract = Join-Path $PSScriptRoot 'extract_impl_numbers.py'
    $extractCode = $null
    try {
        $ErrorActionPreference = 'Continue'
        $global:LASTEXITCODE = $null
        & $python -B $extract $Out --out (Join-Path $Out 'impl_numbers.csv') `
            --summary (Join-Path $Out 'impl_summary.csv') --label "jtag_${Tag}_$CeMhz"
        $extractCode = $LASTEXITCODE
    } catch {
        Write-Warning "extract_impl_numbers.py failed: $($_.Exception.Message)"
    }
    $ErrorActionPreference = 'Stop'
    if ($extractCode -ne 0) { $problems += "extract_impl_numbers.py failed (exit code $extractCode): no impl_numbers.csv / impl_summary.csv" }
}

Write-Host ''
Write-Host '== PS-free board build finished (no sign-off; check timing in the reports) =='
Write-Host "  output : $Out"
Write-Host '  program the board with the board harness in 5_board/ (JTAG cable serial: $env:RGBRN_JTAG_SERIAL).'
if ($problems.Count) {
    foreach ($p in $problems) { Write-Warning $p }
    throw "The Vivado run reached $marker, but: $($problems -join '; '). See $log"
}
