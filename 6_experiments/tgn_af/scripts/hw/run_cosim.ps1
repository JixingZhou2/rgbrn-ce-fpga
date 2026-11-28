<#
.SYNOPSIS
    Optional secondary evidence (task-3): RTL co-simulation of the fixed CF2 CE
    core with a checkpoint's six exported parameter MEMs, kept entirely inside
    an evidence tree below work/.

.DESCRIPTION
    The frozen co-simulation launcher (3_simulation/rtl_cosim/run_rtl_sim.py)
    only accepts output directories below rtl_cosim/verification inside the
    frozen repository.  To keep the frozen tree read-only and all evidence under
    <OutRoot>, this driver builds a byte-identical private copy of the
    three self-contained pieces the flow needs:

        cosim_env/rtl_cosim/          (RTL, testbenches, XCI, DPI, launcher)
        cosim_env/paper_experiments/  (PyTorch model + exporter package)
        cosim_env/tools/rtl_export/   (fixed-point MEM helpers)

    Every copied file is SHA-256 verified against the frozen source before the
    first run and recorded in cosim_env/env_manifest.json (earlier run products,
    verification/ and __pycache__/, are not copied).  Later runs reuse the copy;
    one whose launcher differs from the repository's is refused (remove cosim_env
    or pass another -OutRoot).  The launcher writes its
    verification directory inside the copy; the driver records the summary,
    per-frame cycle metrics and SHA-256s in <OutRoot>/build_records/ and the
    console output in <OutRoot>/logs/.

    <OutRoot> is <repo>/work/tgn_af/hw_synth (git-ignored) unless -OutRoot names
    another folder below <repo>/work.  The recorded campaign files under
    eval/hw_synth are never written.

    The script ends with an error (exit code 1 with powershell -File) unless the
    co-simulation passes.

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File .\run_cosim.ps1 -Checkpoint <model.pt> -Label cosim_v3_tgnb -Frames 12
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Checkpoint,
    [Parameter(Mandatory = $true)][string]$Label,
    [int]$Frames = 12,
    [ValidateSet('saturated', 'isolated')][string]$Traffic = 'saturated',
    [string]$Vivado = '',     # install directory, vivado.bat or bin folder; default $env:VIVADO, $env:CF_VIVADO, $env:HWAXI_VIVADO, PATH
    [string]$Python = '',     # default $env:RGBRN_PYTHON / $env:CF_PYTHON / $env:HWAXI_PYTHON / python on PATH
    [string]$OutRoot = ''     # default <repo>\work\tgn_af\hw_synth
)

$ErrorActionPreference = 'Stop'

$campaign = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path          # <repo>\6_experiments\tgn_af
$repo     = (Resolve-Path (Join-Path $campaign '..\..')).Path
. (Join-Path $repo 'tools\resolve_tools.ps1')
$frozen   = Join-Path $repo '3_simulation'
$workDir  = Join-Path $repo 'work'
if (-not $OutRoot) { $OutRoot = Join-Path $workDir 'tgn_af\hw_synth' }
$OutRoot  = Get-RgbrnFullPath $OutRoot
if (-not (Test-RgbrnInside -Path $OutRoot -Tree $workDir)) {
    throw "-OutRoot must be a folder below $workDir (recorded evidence is not written): $OutRoot"
}
if ($Label -notmatch '^[A-Za-z0-9_][A-Za-z0-9_.-]*$') { throw "-Label must be a plain folder name: $Label" }
$vivadoBat = Resolve-RgbrnVivado -Explicit $Vivado
if ($vivadoBat -eq '') { throw 'Vivado not found: pass -Vivado <install directory> or set $env:VIVADO' }
$Vivado   = Get-RgbrnVivadoRoot $vivadoBat                                   # the launcher takes the install directory
$Python   = Resolve-RgbrnPython -Explicit $Python
if ($Python -eq '') { throw (Get-RgbrnNoPythonMessage) }
$envRoot  = Join-Path $OutRoot 'cosim_env'
$logsDir  = Join-Path $OutRoot 'logs'
$recDir   = Join-Path $OutRoot 'build_records'
$outDir   = Join-Path $envRoot 'rtl_cosim\verification' | ForEach-Object { Join-Path $_ $Label }
$log      = Join-Path $logsDir ('cosim_' + $Label + '.log')
$record   = Join-Path $recDir  ('cosim_' + $Label + '.json')
$manifest = Join-Path $envRoot 'env_manifest.json'

if (-not (Test-Path -LiteralPath $Checkpoint -PathType Leaf)) { throw "Required file missing: $Checkpoint" }
if (-not (Test-Path -LiteralPath (Join-Path $Vivado 'settings64.bat') -PathType Leaf)) {
    throw "Vivado settings64.bat not found under: $Vivado"
}
$checkpoint = (Resolve-Path -LiteralPath $Checkpoint).ProviderPath
New-Item -ItemType Directory -Force -Path $logsDir, $recDir | Out-Null
if (Test-Path -LiteralPath $outDir) { throw "Refusing to overwrite existing co-simulation output: $outDir" }

function Get-SourceFiles {
    # files of a folder without run products (verification/, __pycache__/)
    param([string]$Root)
    Get-ChildItem -LiteralPath $Root -Recurse -File | Where-Object {
        $_.FullName.Substring($Root.Length) -notmatch '\\(verification|__pycache__)\\'
    }
}

function Write-ShaManifest {
    param([string]$Root)
    $rows = @()
    Get-SourceFiles -Root $Root | ForEach-Object {
        $relative = $_.FullName.Substring($Root.Length).TrimStart('\').Replace('\', '/')
        $rows += [ordered]@{
            path = $relative
            bytes = $_.Length
            sha256 = (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
        }
    }
    return ,($rows | Sort-Object path)
}

if (-not (Test-Path -LiteralPath $manifest -PathType Leaf)) {
    Write-Host "== building private co-simulation environment (byte-verified copy) =="
    if (Test-Path -LiteralPath $envRoot) { Remove-Item -LiteralPath $envRoot -Recurse -Force }
    New-Item -ItemType Directory -Force -Path $envRoot | Out-Null
    $copies = [ordered]@{
        'rtl_cosim'         = Join-Path $frozen 'rtl_cosim'
        'paper_experiments' = Join-Path $frozen 'paper_experiments'
        'tools\rtl_export'  = Join-Path $frozen 'tools\rtl_export'
    }
    $verification = [ordered]@{}
    foreach ($relative in $copies.Keys) {
        $source = $copies[$relative]
        $target = Join-Path $envRoot $relative
        foreach ($file in @(Get-SourceFiles -Root $source)) {
            $destination = Join-Path $target $file.FullName.Substring($source.Length).TrimStart('\')
            New-Item -ItemType Directory -Force -Path (Split-Path -Parent $destination) | Out-Null
            Copy-Item -LiteralPath $file.FullName -Destination $destination -Force
        }
        $sourceRows = Write-ShaManifest -Root $source
        $copyRows = Write-ShaManifest -Root $target
        $sourceMap = @{}; foreach ($row in $sourceRows) { $sourceMap[$row.path] = $row }
        $copyMap = @{}; foreach ($row in $copyRows) { $copyMap[$row.path] = $row }
        $mismatches = @()
        foreach ($key in $sourceMap.Keys) {
            if (-not $copyMap.ContainsKey($key)) { $mismatches += "missing:$key"; continue }
            if ($copyMap[$key].sha256 -ne $sourceMap[$key].sha256 -or $copyMap[$key].bytes -ne $sourceMap[$key].bytes) { $mismatches += "sha256:$key" }
        }
        foreach ($key in $copyMap.Keys) { if (-not $sourceMap.ContainsKey($key)) { $mismatches += "extra:$key" } }
        $verification[$relative] = [ordered]@{
            source = $source
            target = $target
            file_count = $sourceRows.Count
            copy_file_count = $copyRows.Count
            mismatches = $mismatches
            source_manifest = $sourceRows
        }
        if ($mismatches.Count -ne 0) { throw "Copy verification failed for $relative : $($mismatches -join ', ')" }
        Write-Host ("   {0}: {1} files byte-identical" -f $relative, $sourceRows.Count)
    }
    $envDoc = [ordered]@{
        purpose = 'private byte-identical copy of the frozen co-simulation dependencies; frozen tree stays read-only'
        created_utc = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
        frozen_simulation_root = $frozen
        environment_root = $envRoot
        copies = $verification
    }
    $envDoc | ConvertTo-Json -Depth 12 | Set-Content -LiteralPath $manifest -Encoding UTF8
}
else {
    $envDoc = Get-Content -LiteralPath $manifest -Raw | ConvertFrom-Json
    foreach ($relative in @($envDoc.copies.PSObject.Properties.Name)) {
        if ($envDoc.copies.$relative.mismatches.Count -ne 0) { throw "Stored co-sim environment manifest records mismatches: $relative" }
    }
    # a copy of an older launcher would be run as it is; it is not replaced here, because the folder also holds earlier outputs
    $copied = Join-Path $envRoot 'rtl_cosim\run_rtl_sim.py'
    $current = Join-Path $frozen 'rtl_cosim\run_rtl_sim.py'
    if (-not (Test-Path -LiteralPath $copied -PathType Leaf) -or
        (Get-FileHash -LiteralPath $copied -Algorithm SHA256).Hash -ne (Get-FileHash -LiteralPath $current -Algorithm SHA256).Hash) {
        throw ("The private co-simulation environment was copied from another version of the sources (rtl_cosim\run_rtl_sim.py differs): " +
               "remove $envRoot (it also holds the outputs of earlier co-simulations) or pass another -OutRoot")
    }
    Write-Host "== reusing verified private co-simulation environment: $envRoot =="
}

$checkpointSha = (Get-FileHash -LiteralPath $checkpoint -Algorithm SHA256).Hash.ToLowerInvariant()
$launcher = Join-Path $envRoot 'rtl_cosim\run_rtl_sim.py'
$command = @($Python, '-B', $launcher, '--checkpoint', $checkpoint, '--frames', "$Frames",
             '--traffic', $Traffic, '--out', $outDir, '--vivado', $Vivado)
$started = (Get-Date).ToUniversalTime()
$clock = [System.Diagnostics.Stopwatch]::StartNew()
Write-Host "== CF2 RTL co-simulation =="
Write-Host "   checkpoint: $checkpoint (sha256 $checkpointSha)"
Write-Host "   frames    : $Frames traffic=$Traffic"
Write-Host "   launcher  : $launcher"
Write-Host "   out       : $outDir"
Write-Host "   log       : $log"
Write-Host ''
$exitCode = $null
$failure = $null
$previousVivado = $env:VIVADO
$previousCfVivado = $env:CF_VIVADO
Push-Location -LiteralPath $OutRoot
try {
    $env:VIVADO = $Vivado
    $env:CF_VIVADO = $Vivado
    # a stderr line (e.g. a Python warning) must not end the run: Windows PowerShell 5.1 turns it into a terminating error
    $ErrorActionPreference = 'Continue'
    $global:LASTEXITCODE = $null
    & $Python @($command[1..($command.Count - 1)]) 2>&1 | ForEach-Object { ConvertTo-RgbrnLine $_ } |
        Out-File -LiteralPath $log -Encoding utf8 -Width 8192
    $exitCode = $LASTEXITCODE
    if ($null -eq $exitCode) { $failure = "Python could not be started: $Python" }
} catch {
    $failure = $_.Exception.Message
} finally {
    $ErrorActionPreference = 'Stop'
    $env:VIVADO = $previousVivado
    $env:CF_VIVADO = $previousCfVivado
    Pop-Location
}
$clock.Stop()
$finished = (Get-Date).ToUniversalTime()

$outer = Join-Path $outDir 'summary.json'
$inner = Join-Path $outDir 'simulation\summary.json'
$outerDoc = $null; $innerDoc = $null
if (Test-Path -LiteralPath $outer) { $outerDoc = Get-Content -LiteralPath $outer -Raw | ConvertFrom-Json }
if (Test-Path -LiteralPath $inner) { $innerDoc = Get-Content -LiteralPath $inner -Raw | ConvertFrom-Json }
$timingCycles = $null
$frontendToOutput = $null
$simulationCycles = $null
if ($null -ne $innerDoc) {
    $timingCycles = $innerDoc.timing_cycles
    $frontendToOutput = $innerDoc.frontend_to_output_cycles
}
$streamSummary = Join-Path $outDir 'simulation\stream\summary.json'
if (Test-Path -LiteralPath $streamSummary) {
    $streamDoc = Get-Content -LiteralPath $streamSummary -Raw | ConvertFrom-Json
    if ($streamDoc.PSObject.Properties.Name -contains 'simulation_cycles') { $simulationCycles = $streamDoc.simulation_cycles }
}
$status = $(if ($exitCode -eq 0 -and $null -ne $outerDoc -and $outerDoc.status -eq 'PASS_SIMULATION') { 'PASS' } else { 'FAIL' })
$recordDoc = [ordered]@{
    label = $Label
    analysis = 'rtl_cosimulation_parameter_set_comparison_arm'
    status = $status
    started_utc = $started.ToString('yyyy-MM-ddTHH:mm:ssZ')
    finished_utc = $finished.ToString('yyyy-MM-ddTHH:mm:ssZ')
    elapsed_seconds = [math]::Round($clock.Elapsed.TotalSeconds, 1)
    exit_code = $exitCode
    failure = $failure
    checkpoint = $checkpoint
    checkpoint_sha256 = $checkpointSha
    frames = $Frames
    traffic = $Traffic
    vivado = $Vivado
    python = $Python
    command = $command
    output_directory = $outDir
    log = $log
    outer_summary = $(if ($outerDoc) { $outerDoc } else { $null })
    inner_summary_status = $(if ($innerDoc) { $innerDoc.status } else { $null })
    timing_cycles = $timingCycles
    frontend_to_output_cycles = $frontendToOutput
    simulation_cycles = $simulationCycles
    parameter_sha256 = $(if ($outerDoc) { $outerDoc.parameter_sha256 } else { $null })
    environment_manifest = $manifest
}
$recordDoc | ConvertTo-Json -Depth 20 | Set-Content -LiteralPath $record -Encoding UTF8
Write-Host ''
Write-Host "cosim exit=$exitCode status=$status elapsed=$([math]::Round($clock.Elapsed.TotalMinutes,1)) min"
Write-Host "record: $record"
if ($tail = (Get-Content -LiteralPath $log -Tail 20 -ErrorAction SilentlyContinue)) { Write-Host '--- log tail ---'; Write-Host ($tail -join [Environment]::NewLine) }
if ($status -ne 'PASS') { throw "RTL co-simulation did not PASS (exit=$exitCode $failure); see $log" }
Write-Host "COSIM_OK: $outDir"
