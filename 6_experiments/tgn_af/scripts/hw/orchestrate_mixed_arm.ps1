<#
.SYNOPSIS
    Orchestrate the mixed-A-F arm of the task-3 weight-invariance synthesis run.

.DESCRIPTION
    Runs unattended (as a background job) and performs, in order:

      1. if a mixed-A-F training run exists below work/ (work/tgn_af/runs/mixed_af),
         wait for it to finish (summary.json appears; timeout 90 min) and use its
         best.pt; otherwise use the shipped checkpoint
         2_training/checkpoints/tgn_af/mixed_af (no wait; -Checkpoint names
         another file),
      2. export the checkpoint to the six RTL MEMs with the frozen upstream
         exporter (scripts/hw/export_params.py) into <OutRoot>/params_mixed_af,
      3. run the optional RTL co-simulation arm for the mixed checkpoint
         (scripts/hw/run_cosim.ps1, kept under <OutRoot>/cosim_env),
      4. wait for the V3 TGn-B synthesis build so the two syntheses never
         contend for memory, if one is recorded or running (record
         <OutRoot>/build_records/synth_v3_tgnb.json with status PASS); without
         a record or a running V3 build it does not wait,
      5. run the synthesis-only OOC build with the mixed MEMs
         (scripts/hw/run_synth_build.ps1 -OutLeaf synth_mixed_af),
      6. write <OutRoot>/build_records/orchestrator_status.json.

    <OutRoot> is <repo>/work/tgn_af/hw_synth (git-ignored) unless -OutRoot names
    another folder below <repo>/work; the recorded files under eval/hw_synth are
    never written.  Every child writes its own log/record; this script only
    sequences them and records the outcome so the caller does not have to poll.

    A rerun is checked before the first step: an existing synth_mixed_af or
    4_fpga/build/synth_mixed_af_staging* folder stops it, so do exported MEMs in
    <OutRoot>/params_mixed_af without params_mixed_af_provenance.json (an
    interrupted export), and so does an earlier co-simulation output
    (<OutRoot>/cosim_env/rtl_cosim/verification/cosim_mixed_af) without a PASS
    record of the same checkpoint in build_records/cosim_cosim_mixed_af.json.
    With such a record the co-simulation is not repeated.  While that output does
    not exist, what run_cosim.ps1 would refuse in step 3 stops the run too: a
    Vivado without settings64.bat, and a left-over <OutRoot>/cosim_env (with
    env_manifest.json) whose manifest records mismatches or whose
    rtl_cosim/run_rtl_sim.py is missing or differs from
    3_simulation/rtl_cosim/run_rtl_sim.py.  Exported parameters of the same
    checkpoint are reused; those of another checkpoint stop the run in step 2.

    Exit code 0 only when the synthesis build and the co-simulation both passed
    (a failed co-simulation is reported and the synthesis still runs); any other
    outcome ends with a non-zero exit code and state "failed" or "timeout".
#>
[CmdletBinding()]
param(
    [int]$TrainingTimeoutMinutes = 90,
    [int]$V3TimeoutMinutes = 90,
    [int]$FreeMemoryThresholdGB = 8,
    [string]$Checkpoint = '',
    [string]$Vivado = '',     # vivado.bat, install directory or bin folder; default $env:VIVADO, $env:CF_VIVADO, $env:HWAXI_VIVADO, PATH
    [string]$OutRoot = ''     # default <repo>\work\tgn_af\hw_synth
)

$ErrorActionPreference = 'Stop'

$campaign = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path          # <repo>\6_experiments\tgn_af
$repoRoot = (Resolve-Path (Join-Path $campaign '..\..')).Path
. (Join-Path $repoRoot 'tools\resolve_tools.ps1')
$workDir  = Join-Path $repoRoot 'work'
if (-not $OutRoot) { $OutRoot = Join-Path $workDir 'tgn_af\hw_synth' }
$OutRoot  = Get-RgbrnFullPath $OutRoot
if (-not (Test-RgbrnInside -Path $OutRoot -Tree $workDir)) {
    throw "-OutRoot must be a folder below $workDir (recorded evidence is not written): $OutRoot"
}
$python = Resolve-RgbrnPython
if ($python -eq '') { throw (Get-RgbrnNoPythonMessage) }
$vivadoBat = Resolve-RgbrnVivado -Explicit $Vivado
if ($vivadoBat -eq '') { throw 'Vivado not found: pass -Vivado <vivado.bat or install directory> or set $env:VIVADO' }
$scripts  = Join-Path $campaign 'scripts\hw'
$records  = Join-Path $OutRoot 'build_records'
$statusPath = Join-Path $records 'orchestrator_status.json'
$mixedRun = Join-Path $repoRoot 'work\tgn_af\runs\mixed_af'     # output of 2_training\tgn_af\run_training.py
$waitForTraining = $false
if ($Checkpoint) {
    if (-not (Test-Path -LiteralPath $Checkpoint -PathType Leaf)) { throw "Checkpoint not found: $Checkpoint" }
    $mixedCkpt = (Resolve-Path -LiteralPath $Checkpoint).ProviderPath
} elseif (Test-Path -LiteralPath $mixedRun) {
    $mixedCkpt = Join-Path $mixedRun 'best.pt'
    $waitForTraining = $true
} else {
    # portable checkpoint shipped with the repository
    $mixedCkpt = ''
    foreach ($leaf in @('model.pt', 'best.pt')) {
        $alt = Join-Path $repoRoot ('2_training\checkpoints\tgn_af\mixed_af\' + $leaf)
        if (Test-Path -LiteralPath $alt -PathType Leaf) { $mixedCkpt = $alt; break }
    }
    if (-not $mixedCkpt) { throw "No mixed-A-F checkpoint: neither a training run in $mixedRun nor 2_training\checkpoints\tgn_af\mixed_af" }
}
$mixedParams = Join-Path $OutRoot 'params_mixed_af'
$synthOut = Join-Path $OutRoot 'synth_mixed_af'
if (Test-Path -LiteralPath $synthOut) {
    throw "Refusing to overwrite the existing build directory $synthOut (remove it or pass another -OutRoot)"
}
# run_synth_build.ps1 refuses a staging folder only when it is reached, after the other steps: check it here
$staging = @(Get-ChildItem -LiteralPath (Join-Path $repoRoot '4_fpga\build') -Directory -Filter 'synth_mixed_af_staging*' -ErrorAction SilentlyContinue)
if ($staging.Count) {
    throw ("The staging folder of an earlier (failed or still running) mixed synthesis exists: " +
           "$(($staging | ForEach-Object FullName) -join ', ') (inspect and remove it)")
}
$cosimOut = Join-Path $OutRoot 'cosim_env\rtl_cosim\verification\cosim_mixed_af'
$cosimRecord = Join-Path $records 'cosim_cosim_mixed_af.json'
$provenance = Join-Path $OutRoot 'params_mixed_af_provenance.json'

function Assert-ParamsComplete {
    # export_params.py writes the provenance file after the MEM copies: MEMs without it are of an interrupted export
    if ((Test-Path -LiteralPath (Join-Path $mixedParams 'bnn_weights.mem')) -and -not (Test-Path -LiteralPath $provenance -PathType Leaf)) {
        throw ("The parameters in $mixedParams have no provenance file ($provenance): the export that wrote them did not " +
               "finish, so their checkpoint is unknown; remove $mixedParams or pass another -OutRoot")
    }
}
Assert-ParamsComplete

function Assert-CosimReusable {
    # an earlier co-simulation output is not repeated: it is accepted only with a PASS record (of $CheckpointFile, when given)
    param([string]$CheckpointFile = '')
    if (-not (Test-Path -LiteralPath $cosimOut)) { return }
    $record = $null
    if (Test-Path -LiteralPath $cosimRecord -PathType Leaf) {
        try { $record = Get-Content -LiteralPath $cosimRecord -Raw | ConvertFrom-Json } catch { $record = $null }
    }
    $why = ''
    if ($null -eq $record -or $record.status -ne 'PASS') {
        $why = "$cosimRecord is not a PASS record"
    } elseif ($CheckpointFile -and $record.checkpoint_sha256 -ne (Get-FileHash -LiteralPath $CheckpointFile -Algorithm SHA256).Hash) {
        $why = "$cosimRecord belongs to another checkpoint than $CheckpointFile"
    }
    if ($why) {
        throw "The co-simulation output of an earlier run cannot be reused ($why): remove $cosimOut or pass another -OutRoot"
    }
}
function Assert-RunFinished {
    # summary.json of a run below work/: only a completed run of the recorded 40 epochs stands for the arm
    $summary = Get-Content -LiteralPath (Join-Path $mixedRun 'summary.json') -Raw | ConvertFrom-Json
    if ($summary.status -ne 'completed' -or $summary.epochs -ne 40) {
        throw ("The run in $mixedRun did not finish 40 epochs (status '$($summary.status)', epochs $($summary.epochs)): " +
               "finish it, move it away or pass -Checkpoint <file>")
    }
}
# the checkpoint is compared now when it is final, else after the training wait
$final = (-not $waitForTraining) -or (Test-Path -LiteralPath (Join-Path $mixedRun 'summary.json'))
if ($waitForTraining -and $final) { Assert-RunFinished }
Assert-CosimReusable -CheckpointFile $(if ($final -and (Test-Path -LiteralPath $mixedCkpt -PathType Leaf)) { $mixedCkpt } else { '' })
# run_cosim.ps1 refuses these only when it is reached, after the export: check them here
$cosimEnv = Join-Path $OutRoot 'cosim_env'
if (-not (Test-Path -LiteralPath $cosimOut)) {
    $vivadoRoot = Get-RgbrnVivadoRoot $vivadoBat                      # run_cosim.ps1 needs the install directory
    if (-not (Test-Path -LiteralPath (Join-Path $vivadoRoot 'settings64.bat') -PathType Leaf)) {
        throw "Vivado settings64.bat not found under: $vivadoRoot (the co-simulation needs the install directory)"
    }
    $envManifest = Join-Path $cosimEnv 'env_manifest.json'
    if (Test-Path -LiteralPath $envManifest -PathType Leaf) {
        $envDoc = Get-Content -LiteralPath $envManifest -Raw | ConvertFrom-Json
        foreach ($relative in @($envDoc.copies.PSObject.Properties.Name)) {
            if ($envDoc.copies.$relative.mismatches.Count -ne 0) {
                throw "The cosim_env manifest of an earlier run records copy mismatches ($relative): remove $cosimEnv or pass another -OutRoot"
            }
        }
        $copied = Join-Path $cosimEnv 'rtl_cosim\run_rtl_sim.py'
        $current = Join-Path $repoRoot '3_simulation\rtl_cosim\run_rtl_sim.py'
        if (-not (Test-Path -LiteralPath $copied -PathType Leaf) -or
            (Get-FileHash -LiteralPath $copied -Algorithm SHA256).Hash -ne (Get-FileHash -LiteralPath $current -Algorithm SHA256).Hash) {
            throw ("The cosim_env of an earlier run was made from another version of the sources (rtl_cosim\run_rtl_sim.py is " +
                   "missing or differs): remove $cosimEnv (it also holds the outputs of earlier co-simulations) or pass another -OutRoot")
        }
    }
}

function Write-Status {
    param([string]$Stage, [string]$State, [string]$Detail = '')
    $doc = [ordered]@{
        updated_utc = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
        stage = $Stage
        state = $State
        detail = $Detail
        training_summary = (Test-Path -LiteralPath (Join-Path $mixedRun 'summary.json'))
        mixed_checkpoint = $(if (Test-Path -LiteralPath $mixedCkpt) { (Get-FileHash -LiteralPath $mixedCkpt -Algorithm SHA256).Hash.ToLowerInvariant() } else { $null })
        mixed_params_dir = $(if (Test-Path -LiteralPath $mixedParams) { $mixedParams } else { $null })
        v3_record = $(if (Test-Path -LiteralPath (Join-Path $records 'synth_v3_tgnb.json')) { 'present' } else { 'absent' })
        mixed_record = $(if (Test-Path -LiteralPath (Join-Path $records 'synth_mixed_af.json')) { 'present' } else { 'absent' })
    }
    New-Item -ItemType Directory -Force -Path $records | Out-Null
    $doc | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $statusPath -Encoding UTF8
}

function Invoke-Child {
    param([string]$Label, [scriptblock]$Body)
    Write-Host "== $Label =="
    $clock = [System.Diagnostics.Stopwatch]::StartNew()
    # Capture all child output (Write-Host) so it does not leak into the
    # function's return value; return only the native exit code.  A stderr line
    # of a child must not end this script ('Continue' in this function only).
    $ErrorActionPreference = 'Continue'
    $global:LASTEXITCODE = $null
    $null = & $Body 2>&1 | ForEach-Object { Write-Host (ConvertTo-RgbrnLine $_) }
    $code = $LASTEXITCODE
    if ($null -eq $code) { $code = 1 }       # the child did not start
    $clock.Stop()
    Write-Host ("== {0}: exit={1} elapsed={2:N1} min ==" -f $Label, $code, $clock.Elapsed.TotalMinutes)
    return $code
}

$stage = 'start'
try {
    Write-Status -Stage 'start' -State 'running' -Detail "checkpoint $mixedCkpt"
    Write-Host "== mixed-A-F arm orchestration start: $((Get-Date).ToUniversalTime().ToString('o')) =="
    Write-Host "   checkpoint : $mixedCkpt"
    Write-Host "   outputs    : $OutRoot"

    # 1) Wait for training completion (only for a training run below work/).
    $stage = 'wait_training'
    if ($waitForTraining) {
        $deadline = (Get-Date).AddMinutes($TrainingTimeoutMinutes)
        while (-not (Test-Path -LiteralPath (Join-Path $mixedRun 'summary.json'))) {
            if ((Get-Date) -gt $deadline) {
                Write-Status -Stage 'wait_training' -State 'timeout'
                throw "Timed out waiting for $mixedRun\summary.json (pass -Checkpoint <file> to use another checkpoint)"
            }
            Write-Status -Stage 'wait_training' -State 'waiting'
            Start-Sleep -Seconds 30
        }
        Assert-RunFinished
        Write-Status -Stage 'training_done' -State 'running'
        if (-not (Test-Path -LiteralPath $mixedCkpt -PathType Leaf)) { throw "Training finished but missing checkpoint: $mixedCkpt" }
        Assert-CosimReusable -CheckpointFile $mixedCkpt
    }

    # 2) Export the mixed checkpoint to the six MEMs (retry after removing a partial output).
    $stage = 'export'
    if (Test-Path -LiteralPath (Join-Path $mixedParams 'bnn_weights.mem')) {
        Assert-ParamsComplete
        $exported = (Get-Content -LiteralPath $provenance -Raw | ConvertFrom-Json).checkpoint_sha256
        $current = (Get-FileHash -LiteralPath $mixedCkpt -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($exported -ne $current) { throw "The parameters in $mixedParams were exported from another checkpoint; remove them or pass another -OutRoot" }
        Write-Host "== mixed parameter export already present, reusing: $mixedParams =="
    } else {
        $attempts = 0
        while ($true) {
            $attempts++
            $code = Invoke-Child -Label "export mixed params (attempt $attempts)" -Body {
                & $python -B (Join-Path $scripts 'export_params.py') --checkpoint $mixedCkpt --label mixed_af --out-root $OutRoot
            }
            if ($code -eq 0 -and (Test-Path -LiteralPath (Join-Path $mixedParams 'bnn_weights.mem'))) { break }
            if ($attempts -ge 3) { Write-Status -Stage 'export' -State 'failed'; throw "Mixed parameter export failed after $attempts attempts" }
            $exports = Join-Path $OutRoot 'exports\mixed_af'
            if (Test-Path -LiteralPath $exports) { Remove-Item -LiteralPath $exports -Recurse -Force }
            if (Test-Path -LiteralPath $mixedParams) { Remove-Item -LiteralPath $mixedParams -Recurse -Force }
            if (Test-Path -LiteralPath $provenance) { Remove-Item -LiteralPath $provenance -Force }
            Start-Sleep -Seconds 10
        }
    }
    Write-Status -Stage 'exported' -State 'running'

    # 3) Optional RTL co-simulation arm for the mixed checkpoint (secondary evidence).
    $stage = 'cosim'
    if (Test-Path -LiteralPath $cosimOut) {      # accepted above: a PASS record of this checkpoint
        Write-Host "== mixed co-simulation: reusing the PASS result of this checkpoint ($cosimRecord) =="
        $cosimCode = 0
        $cosimDetail = 'cosim_exit=0 (reused earlier PASS)'
    } else {
        $cosimCode = Invoke-Child -Label 'mixed co-simulation' -Body {
            & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $scripts 'run_cosim.ps1') -Checkpoint $mixedCkpt -Label cosim_mixed_af -Frames 12 -Vivado $vivadoBat -Python $python -OutRoot $OutRoot
        }
        if ($cosimCode -ne 0) {
            Write-Host "WARNING: mixed co-simulation did not PASS (exit=$cosimCode); continuing to the synthesis build"
        }
        $cosimDetail = "cosim_exit=$cosimCode"
    }
    Write-Status -Stage 'cosim' -State 'running' -Detail $cosimDetail

    # 4) Wait for the V3 synthesis build to finish before starting the mixed build.
    $stage = 'wait_v3'
    $v3Record = Join-Path $records 'synth_v3_tgnb.json'
    $v3Staging = Join-Path $repoRoot '4_fpga\build\synth_v3_tgnb_staging*'
    if ((Test-Path -LiteralPath $v3Record) -or (Test-Path -Path $v3Staging)) {
        $deadline = (Get-Date).AddMinutes($V3TimeoutMinutes)
        while ($true) {
            if (Test-Path -LiteralPath $v3Record) {
                $v3 = Get-Content -LiteralPath $v3Record -Raw | ConvertFrom-Json
                if ($v3.status -eq 'PASS') { break }
                Write-Status -Stage 'wait_v3' -State 'failed' -Detail 'V3 synthesis record is not PASS'
                throw "V3 synthesis record status is not PASS: $($v3.status) ($v3Record)"
            }
            if ((Get-Date) -gt $deadline) {
                Write-Status -Stage 'wait_v3' -State 'timeout'
                throw "Timed out waiting for $v3Record"
            }
            Write-Status -Stage 'wait_v3' -State 'waiting'
            Start-Sleep -Seconds 30
        }
    } else {
        Write-Host ("== no V3 synthesis record in {0} and no V3 build running: not waiting (the comparison needs one: " -f $records +
                    "run_synth_build.ps1 -Params <repo>\hardware\openwifi-hw-cf2r2\channel_first\model\params_v3 -OutLeaf synth_v3_tgnb) ==")
    }
    Write-Status -Stage 'v3_done' -State 'running'

    # 5) Memory guard, then the mixed synthesis build.
    $stage = 'synth'
    while ($true) {
        $freeGB = [math]::Round((Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory / 1MB, 2)
        $vivadoProcesses = @(Get-Process -Name vivado -ErrorAction SilentlyContinue)
        if ($freeGB -ge $FreeMemoryThresholdGB -and $vivadoProcesses.Count -eq 0) { break }
        Write-Host "waiting for resources: free=$freeGB GB, vivado processes=$($vivadoProcesses.Count)"
        Start-Sleep -Seconds 60
    }
    $synthCode = Invoke-Child -Label 'mixed synthesis build' -Body {
        & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $scripts 'run_synth_build.ps1') -Params $mixedParams -OutLeaf synth_mixed_af -Vivado $vivadoBat -OutRoot $OutRoot
    }
    if ($synthCode -ne 0) {
        Write-Status -Stage 'synth' -State 'failed' -Detail "synth_exit=$synthCode"
        throw "Mixed synthesis build failed (exit=$synthCode)"
    }
}
catch {
    $previous = $null
    if (Test-Path -LiteralPath $statusPath) { $previous = (Get-Content -LiteralPath $statusPath -Raw | ConvertFrom-Json).state }
    if ($previous -ne 'timeout') { Write-Status -Stage $stage -State 'failed' -Detail $_.Exception.Message }
    throw
}
if ($cosimCode -ne 0) {
    Write-Status -Stage 'complete' -State 'failed' -Detail "synthesis passed; co-simulation failed (cosim_exit=$cosimCode)"
    Write-Host "ORCHESTRATOR_FAILED: the synthesis build passed, the co-simulation did not (exit=$cosimCode)"
    exit 1
}
Write-Status -Stage 'complete' -State 'PASS'
Write-Host 'ORCHESTRATOR_OK: mixed arm complete'