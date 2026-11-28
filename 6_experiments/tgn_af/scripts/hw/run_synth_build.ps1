<#
.SYNOPSIS
    Synthesis-only OOC build of the packaged CF2 CE core with an alternative
    six-MEM parameter set; the finished build directory is relocated into an
    evidence tree below work/.

.DESCRIPTION
    Runs the packaged, unmodified Vivado flow
        hardware/openwifi-hw-cf2r2/channel_first/scripts/build.tcl
    with the frozen paper core options (-interface stream -period 5 -profile 64
    -stage synth) and an explicit -params directory.

    build.tcl enforces an output-path policy: the -out directory must resolve
    (Tcl "file normalize", which resolves NTFS junctions/symlinks) inside
    {openwifi-hw-cf2r2/channel_first, <repo>/4_fpga, <workspace>/verification}.
    The evidence tree is outside all three, and a transient directory junction
    was measured to be resolved by Tcl (see
    eval/hw_synth/build_records/path_policy_probe.txt), so an external -out is
    impossible without modifying packaged sources.  This driver therefore:

      1. builds into the packaged, git-ignored <repo>/4_fpga/build/<leaf>_staging
         (the documented generated-output location; no packaged source is
         written; Vivado runs in 4_fpga/build, so its logs stay there);
      2. on success, renames the finished build directory into
         <OutRoot>/<leaf> (single-volume move);
      3. writes <final>/relocation.json and
         <OutRoot>/build_records/<leaf>.json recording the staging -> final
         mapping and the SHA-256 of the relocated evidence.

    The full Vivado console output is kept in <OutRoot>/logs/<leaf>.log.
    <OutRoot> is <repo>/work/tgn_af/hw_synth (git-ignored) unless -OutRoot names
    another folder below <repo>/work.  The recorded campaign builds under
    eval/hw_synth are never written.

    The interpreter is taken from $env:RGBRN_PYTHON, $env:CF_PYTHON or
    $env:HWAXI_PYTHON, else python on PATH (Python 3.11+, handed to build.tcl
    as CF_PYTHON).  The script ends with an error (exit code 1 with powershell
    -File) when the build fails.

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File .\run_synth_build.ps1 -Params <exported-params-dir> -OutLeaf synth_v3_tgnb
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Params,
    [Parameter(Mandatory = $true)][string]$OutLeaf,
    [string]$Period = '5.0',
    [string]$Profile = '64',
    [string]$Vivado = '',     # vivado.bat, install directory or bin folder; default: $env:VIVADO, $env:CF_VIVADO, $env:HWAXI_VIVADO, then PATH
    [string]$OutRoot = ''     # default <repo>\work\tgn_af\hw_synth
)

$ErrorActionPreference = 'Stop'

$campaign = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path          # <repo>\6_experiments\tgn_af
$pkg      = (Resolve-Path (Join-Path $campaign '..\..')).Path              # repository root
. (Join-Path $pkg 'tools\resolve_tools.ps1')
$workDir  = Join-Path $pkg 'work'
if (-not $OutRoot) { $OutRoot = Join-Path $workDir 'tgn_af\hw_synth' }
$outRoot  = Get-RgbrnFullPath $OutRoot
if (-not (Test-RgbrnInside -Path $outRoot -Tree $workDir)) {
    throw "-OutRoot must be a folder below $workDir (the finished build is moved there; recorded evidence is not written): $outRoot"
}
if ($OutLeaf -notmatch '^[A-Za-z0-9_][A-Za-z0-9_.-]*$') { throw "-OutLeaf must be a plain folder name: $OutLeaf" }
$Vivado = Resolve-RgbrnVivado -Explicit $Vivado
if ($Vivado -eq '') { throw 'Vivado not found: pass -Vivado <vivado.bat or install directory> or set $env:VIVADO' }
$python = Resolve-RgbrnPython
if ($python -eq '') { throw (Get-RgbrnNoPythonMessage) }
Assert-RgbrnPythonVersion $python
$tcl      = Join-Path $pkg 'hardware\openwifi-hw-cf2r2\channel_first\scripts\build.tcl'
$finalOut = Join-Path $outRoot $OutLeaf
$logsDir  = Join-Path $outRoot 'logs'
$recDir   = Join-Path $outRoot 'build_records'
$log      = Join-Path $logsDir ($OutLeaf + '.log')
$record   = Join-Path $recDir  ($OutLeaf + '.json')
$buildRoot = Join-Path $pkg '4_fpga\build'
# Fixed-length staging name: capture_build_sources.py rewrites CE_PARAM_DIR in the
# private RTL header to the absolute snapshot path, so equal-length staging paths
# keep that one adapted header byte-identical between the two runs as well.
$stageName = $OutLeaf + '_staging'
if ($stageName.Length -lt 32) { $stageName = $stageName.PadRight(32, '_') }
$stageOut  = Join-Path $buildRoot $stageName

foreach ($required in @($tcl)) {
    if (-not (Test-Path -LiteralPath $required -PathType Leaf)) { throw "Required file missing: $required" }
}
if (-not (Test-Path -LiteralPath $Params -PathType Container)) { throw "Params directory missing: $Params" }
$paramsDir = (Resolve-Path -LiteralPath $Params).ProviderPath
if (Test-Path -LiteralPath $finalOut) { throw "Refusing to overwrite existing build directory: $finalOut" }
if (Test-Path -LiteralPath $stageOut) { throw "Staging directory already exists (inspect/remove first): $stageOut" }

New-Item -ItemType Directory -Force -Path $logsDir, $recDir, $buildRoot | Out-Null

$paramsSha = @{}
foreach ($name in @('bnn_affine.mem','bnn_fp_layers.mem','bnn_rprelu.mem','bnn_rsign.mem','bnn_snr.mem','bnn_weights.mem')) {
    $p = Join-Path $paramsDir $name
    if (-not (Test-Path -LiteralPath $p -PathType Leaf)) { throw "Missing parameter MEM: $p" }
    $paramsSha[$name] = (Get-FileHash -LiteralPath $p -Algorithm SHA256).Hash.ToLowerInvariant()
}

$argv = @(
    '-mode','batch','-notrace',
    '-source',$tcl,
    '-tclargs',
    '-interface','stream',
    '-period',$Period,
    '-profile',$Profile,
    '-stage','synth',
    '-out',$stageOut,
    '-params',$paramsDir
)
$argv = @($argv | ForEach-Object { ConvertTo-RgbrnBatchArg $_ })   # a comma list must stay one argument

$started = (Get-Date).ToUniversalTime()
$clock = [System.Diagnostics.Stopwatch]::StartNew()
Write-Host "== CF2 CE-core synth-only OOC build =="
Write-Host "   vivado : $Vivado"
Write-Host "   python : $python"
Write-Host "   tcl    : $tcl"
Write-Host "   params : $paramsDir"
Write-Host "   stage  : $stageOut"
Write-Host "   final  : $finalOut"
Write-Host "   log    : $log"
Write-Host ''

$exitCode = $null
$failure = $null
$previousCfPython = $env:CF_PYTHON
Push-Location -LiteralPath $buildRoot       # vivado.log, vivado.jou, .Xil and the like stay in the build folder
try {
    $env:CF_PYTHON = $python
    # a stderr line must not end the build: Windows PowerShell 5.1 turns it into a terminating error under 'Stop'
    $ErrorActionPreference = 'Continue'
    $global:LASTEXITCODE = $null
    & $Vivado @argv 2>&1 | ForEach-Object { ConvertTo-RgbrnLine $_ } | Out-File -LiteralPath $log -Encoding utf8 -Width 8192
    $exitCode = $LASTEXITCODE
    if ($null -eq $exitCode) { $failure = "Vivado could not be started: $Vivado" }
} catch {
    $failure = $_.Exception.Message
} finally {
    $ErrorActionPreference = 'Stop'
    $env:CF_PYTHON = $previousCfPython
    Pop-Location
}
$clock.Stop()
$finished = (Get-Date).ToUniversalTime()

$marker = $false
$tail = ''
if (Test-Path -LiteralPath $log) {
    $logText = Get-Content -LiteralPath $log -Raw
    $marker = Test-RgbrnMarker $logText 'CF-BUILD-COMPLETED'
    $tail = (Get-Content -LiteralPath $log -Tail 25) -join [Environment]::NewLine
}
$stageResult = Join-Path $stageOut 'build_result.json'
$buildOk = ($exitCode -eq 0) -and $marker -and (Test-Path -LiteralPath $stageResult)

$moved = $false
if ($buildOk) {
    try {
        Move-Item -LiteralPath $stageOut -Destination $finalOut
        $moved = $true
    } catch {
        $failure = "The build finished, but its directory could not be moved to $finalOut : $($_.Exception.Message)"
    }
}

$result = $null
$config = $null
$manifestParams = $null
$sha = @{}
if ($moved) {
    $result = Get-Content -LiteralPath (Join-Path $finalOut 'build_result.json') -Raw | ConvertFrom-Json
    $config = Get-Content -LiteralPath (Join-Path $finalOut 'build_config.json') -Raw | ConvertFrom-Json
    $manifest = Get-Content -LiteralPath (Join-Path $finalOut 'source_manifest.json') -Raw | ConvertFrom-Json
    $manifestParams = $manifest.parameters_directory
    $sha['build_result.json'] = (Get-FileHash -LiteralPath (Join-Path $finalOut 'build_result.json') -Algorithm SHA256).Hash.ToLowerInvariant()
    $sha['build_config.json'] = (Get-FileHash -LiteralPath (Join-Path $finalOut 'build_config.json') -Algorithm SHA256).Hash.ToLowerInvariant()
    $sha['source_manifest.json'] = (Get-FileHash -LiteralPath (Join-Path $finalOut 'source_manifest.json') -Algorithm SHA256).Hash.ToLowerInvariant()
    $sha['map_bram_inventory_synth.json'] = (Get-FileHash -LiteralPath (Join-Path $finalOut 'map_bram_inventory_synth.json') -Algorithm SHA256).Hash.ToLowerInvariant()
    $sha['synthesized.dcp'] = (Get-FileHash -LiteralPath (Join-Path $finalOut 'synthesized.dcp') -Algorithm SHA256).Hash.ToLowerInvariant()
    $relocation = [ordered]@{
        label = $OutLeaf
        relocated_utc = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
        staging_out_directory = $stageOut
        final_out_directory = $finalOut
        reason = 'build.tcl output-path policy (Tcl file normalize resolves junctions; external -out rejected)'
        evidence_sha256 = $sha
    }
    $relocation | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath (Join-Path $finalOut 'relocation.json') -Encoding UTF8
    $sha['relocation.json'] = (Get-FileHash -LiteralPath (Join-Path $finalOut 'relocation.json') -Algorithm SHA256).Hash.ToLowerInvariant()
}

$status = $(if ($buildOk -and $moved) { 'PASS' } else { 'FAIL' })
$recordDoc = [ordered]@{
    label = $OutLeaf
    status = $status
    started_utc = $started.ToString('yyyy-MM-ddTHH:mm:ssZ')
    finished_utc = $finished.ToString('yyyy-MM-ddTHH:mm:ssZ')
    elapsed_seconds = [math]::Round($clock.Elapsed.TotalSeconds, 1)
    vivado_exit_code = $exitCode
    completion_marker_present = $marker
    marker = 'CF-BUILD-COMPLETED'
    failure = $failure
    vivado = $Vivado
    cf_python = $python
    tcl_source = $tcl
    params_directory = $paramsDir
    staging_directory_name = $stageName
    staging_out_directory = $stageOut
    final_out_directory = $finalOut
    output_relocated_after_build = $moved
    log = $log
    params_mem_sha256 = $paramsSha
    source_manifest_parameters_directory = $manifestParams
    evidence_sha256 = $sha
    build_result = $result
    build_config = $config
}
$recordDoc | ConvertTo-Json -Depth 12 | Set-Content -LiteralPath $record -Encoding UTF8

Write-Host ''
Write-Host "exit=$exitCode marker=$marker moved=$moved elapsed=$([math]::Round($clock.Elapsed.TotalMinutes,1)) min"
Write-Host "record: $record"
if ($null -ne $result) { $result | ConvertTo-Json | Write-Host }
if ($tail) { Write-Host '--- vivado log tail ---'; Write-Host $tail }

if (-not ($buildOk -and $moved)) {
    if ($failure) { throw "Vivado invocation failed: $failure" }
    throw "Build did not complete successfully (exit=$exitCode marker=$marker); staging=$stageOut; see $log"
}
Write-Host "BUILD_OK: $finalOut"