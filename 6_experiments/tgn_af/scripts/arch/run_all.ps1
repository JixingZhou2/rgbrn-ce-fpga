# run_all.ps1 -- architecture-independence evidence pipeline (checkpoint export + RTL weight-path audit).
#
# For two checkpoints (default: TGn-B paper model vs a different-weight model) it runs:
#   1. compare_checkpoints.py     -> checkpoint_compare.json/.csv
#   2. export_compare.py          -> export_compare.json/.csv + exports/
#   3. audit_rtl_weight_path.py   -> rtl_weight_path_audit.json/.csv
#   4. verify_outputs.py          -> verification.json (self-consistency)
# Then mirrors the canonical reports to -OutRoot and writes -OutRoot/LATEST_RUN.json.
# -OutRoot defaults to <repo>\work\arch_independence (git-ignored).  The recorded evidence below
# 6_experiments\tgn_af\eval is refused as -OutRoot.  Every invocation uses a NEW run directory.
#
# Examples:
#   .\run_all.ps1
#   .\run_all.ps1 -CheckpointB ..\..\2_training\checkpoints\tgn_af\mixed_af\best.pt -LabelB mixed_af
#   .\run_all.ps1 -CheckpointA $a -LabelA tgn_b -CheckpointB $b -LabelB mixed_af `
#                 -Python $env:RGBRN_PYTHON
# Run from anywhere; a relative checkpoint or -RepoRoot is taken from the current directory, else from
# 6_experiments\tgn_af; a relative -OutRoot from the current directory.  Python: -Python, else
# $env:RGBRN_PYTHON, $env:CF_PYTHON, $env:HWAXI_PYTHON, else python on PATH.
[CmdletBinding()]
param(
    [string]$CheckpointA = "",
    [string]$CheckpointB = "",
    [string]$LabelA = "paper_model",
    [string]$LabelB = "warm_start",
    [string]$OutRoot = "",
    [string]$RepoRoot = "",
    [string]$Python = "",
    [string]$RunId = ""
)

$ErrorActionPreference = "Stop"
$archDir = $PSScriptRoot
$campaign = Split-Path (Split-Path $archDir -Parent) -Parent      # <repo>\6_experiments\tgn_af
$repoDefault = Split-Path (Split-Path $campaign -Parent) -Parent  # <repo>
. (Join-Path $repoDefault "tools\resolve_tools.ps1")

function Resolve-InputPath([string]$path) {
    # a relative input path: from the current directory when it exists there, else from the campaign folder
    $here = Get-RgbrnFullPath $path
    if ([System.IO.Path]::IsPathRooted($path) -or (Test-Path -LiteralPath $here)) { return $here }
    return [System.IO.Path]::GetFullPath((Join-Path $campaign $path))
}

if (-not $OutRoot) { $OutRoot = Join-Path $repoDefault "work\arch_independence" }
$OutRoot = Get-RgbrnFullPath $OutRoot
$recorded = Join-Path $campaign "eval"
if ((Test-RgbrnInside -Path $OutRoot -Tree $recorded) -or ($OutRoot.TrimEnd('\') -eq $recorded)) {
    throw "Refusing -OutRoot inside the recorded evidence ($recorded); choose a folder below <repo>\work: $OutRoot"
}
if (-not $RepoRoot) {
    if ($env:RGBRN_REPO) { $RepoRoot = $env:RGBRN_REPO }
    elseif ($env:RGBRN_ROOT) { $RepoRoot = $env:RGBRN_ROOT }
    else { $RepoRoot = $repoDefault }
}
$RepoRoot = Resolve-InputPath $RepoRoot
if (-not (Test-Path (Join-Path $RepoRoot "2_training\paper_experiments\models.py"))) {
    throw "Repository root not found at: $RepoRoot (pass -RepoRoot or set RGBRN_ROOT)"
}
if (-not $CheckpointA) { $CheckpointA = Join-Path $RepoRoot "2_training\checkpoints\paper_model\model.pt" }
if (-not $CheckpointB) { $CheckpointB = Join-Path $RepoRoot "2_training\checkpoints\warm_start\model.pt" }
$CheckpointA = Resolve-InputPath $CheckpointA
$CheckpointB = Resolve-InputPath $CheckpointB
foreach ($path in @($CheckpointA, $CheckpointB)) {
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "Checkpoint not found: $path" }
}
if ($LabelA -eq $LabelB) { throw "Labels must differ (got '$LabelA')" }
$Python = Resolve-RgbrnPython -Explicit $Python
if (-not $Python) { throw (Get-RgbrnNoPythonMessage) }
if (-not $RunId) { $RunId = (Get-Date).ToUniversalTime().ToString("yyyyMMdd_HHmmssZ") }
$runDir = Join-Path (Join-Path $OutRoot "runs") $RunId
if (Test-Path $runDir) { throw "Run directory already exists; refusing to overwrite evidence: $runDir" }
New-Item -ItemType Directory -Force -Path $runDir | Out-Null

$steps = @(
    @{ Name = "compare_checkpoints"; Script = "compare_checkpoints.py"; Args = @(
        "--checkpoint-a", $CheckpointA, "--checkpoint-b", $CheckpointB,
        "--label-a", $LabelA, "--label-b", $LabelB,
        "--out-dir", $runDir, "--repo-root", $RepoRoot) },
    @{ Name = "export_compare"; Script = "export_compare.py"; Args = @(
        "--checkpoint-a", $CheckpointA, "--checkpoint-b", $CheckpointB,
        "--label-a", $LabelA, "--label-b", $LabelB,
        "--out-dir", $runDir, "--repo-root", $RepoRoot) },
    @{ Name = "audit_rtl_weight_path"; Script = "audit_rtl_weight_path.py"; Args = @(
        "--out-dir", $runDir, "--repo-root", $RepoRoot) },
    @{ Name = "verify_outputs"; Script = "verify_outputs.py"; Args = @(
        "--out-dir", $runDir) }
)

$env:PYTHONDONTWRITEBYTECODE = "1"
$stopwatch = [System.Diagnostics.Stopwatch]::StartNew()
foreach ($step in $steps) {
    $scriptPath = Join-Path $archDir $step.Script
    Write-Host ""
    Write-Host ("=== " + $step.Name + " ===") -ForegroundColor Cyan
    $ErrorActionPreference = "Continue"      # a stderr line must not end the pipeline when the output is redirected
    $global:LASTEXITCODE = $null
    & $Python -B $scriptPath @($step.Args)
    $code = $LASTEXITCODE
    $ErrorActionPreference = "Stop"
    if ($code -ne 0) {
        throw ("Step failed: " + $step.Name + " (exit " + $code + ")")
    }
}
$stopwatch.Stop()

function Get-Sha256([string]$path) { return (Get-FileHash -Path $path -Algorithm SHA256).Hash.ToLower() }
function Convert-PathToPosix([string]$path) { return ($path -replace '\\', '/') }

# Mirror the canonical reports to the evidence root; the run directory keeps the originals.
$canonicalNames = @("checkpoint_compare.json", "checkpoint_compare.csv",
                    "export_compare.json", "export_compare.csv",
                    "rtl_weight_path_audit.json", "rtl_weight_path_audit.csv",
                    "verification.json")
foreach ($name in $canonicalNames) {
    Copy-Item -Path (Join-Path $runDir $name) -Destination (Join-Path $OutRoot $name) -Force
}

$compare = Get-Content (Join-Path $runDir "checkpoint_compare.json") -Raw | ConvertFrom-Json
$export = Get-Content (Join-Path $runDir "export_compare.json") -Raw | ConvertFrom-Json
$audit = Get-Content (Join-Path $runDir "rtl_weight_path_audit.json") -Raw | ConvertFrom-Json
$verification = Get-Content (Join-Path $runDir "verification.json") -Raw | ConvertFrom-Json

$differing = [ordered]@{}
foreach ($file in $export.structural_comparison.rtl_parameter_memories.files) {
    $differing[$file.file] = $file.differing_words
}
$latest = [ordered]@{
    schema_version = 1
    generated_utc = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
    run_id = $RunId
    run_dir = (Convert-PathToPosix $runDir)
    elapsed_seconds = [math]::Round($stopwatch.Elapsed.TotalSeconds, 1)
    python = $Python
    repo_root = (Convert-PathToPosix $RepoRoot)
    checkpoints = [ordered]@{}
    headline = [ordered]@{
        state_tensors = $compare.structural_equality.tensor_count
        parameters = $compare.structural_equality.parameter_count
        binary_weights = $compare.weight_difference.summary.binary_weight_count
        binary_weights_flipped = $compare.weight_difference.summary.binary_weights_flipped
        binary_weight_flip_fraction = $compare.weight_difference.summary.binary_weight_flip_fraction
        exported_parameter_words = $export.exported_parameter_counts.parameter_word_count
        differing_mem_words = $differing
        shipped_snapshot_matches = $export.verdict.shipped_snapshot_matches
        readmemh_sites = $audit.parameter_rom_layout.active_grouped_core_readmemh_site_count
        runtime_weight_load_path = $audit.runtime_weight_path.runtime_weight_load_path_exists
        data_dependent_control_conditions = $audit.control_independence.data_dependent_control_condition_count
        rebuild_required = $audit.bitstream_consequences.rebuild_required
        rtl_redesign_required = $audit.bitstream_consequences.rtl_redesign_required
    }
    verification_passed = $verification.passed
    verification_checks = $verification.check_count
    canonical_reports = [ordered]@{}
}
$latest.checkpoints[$LabelA] = [ordered]@{ path = (Convert-PathToPosix $CheckpointA); sha256 = (Get-Sha256 $CheckpointA) }
$latest.checkpoints[$LabelB] = [ordered]@{ path = (Convert-PathToPosix $CheckpointB); sha256 = (Get-Sha256 $CheckpointB) }
foreach ($name in $canonicalNames) {
    $latest.canonical_reports[$name] = [ordered]@{
        path = (Convert-PathToPosix (Join-Path $OutRoot $name))
        sha256 = (Get-Sha256 (Join-Path $OutRoot $name))
    }
}
$text = $latest | ConvertTo-Json -Depth 12
# Write UTF-8 without BOM so the file is strict JSON for every parser.
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText((Join-Path $OutRoot "LATEST_RUN.json"), $text + [Environment]::NewLine, $utf8NoBom)
[System.IO.File]::WriteAllText((Join-Path $runDir "run_manifest.json"), $text + [Environment]::NewLine, $utf8NoBom)

Write-Host ""
Write-Host "================================================================" -ForegroundColor Green
Write-Host ("ARCH-INDEPENDENCE EVIDENCE COMPLETE: " + $RunId) -ForegroundColor Green
Write-Host ("  structural checks pass : " + $compare.structural_equality.all_structural_checks_pass)
Write-Host ("  export layout identical: " + $export.verdict.same_export_schema_and_layout + " ; only values differ: " + $export.verdict.only_values_differ)
Write-Host ("  binary weights flipped : " + $compare.weight_difference.summary.binary_weights_flipped + " / " + $compare.weight_difference.summary.binary_weight_count + " (" + [math]::Round(100.0 * $compare.weight_difference.summary.binary_weight_flip_fraction, 3) + " %)")
Write-Host ("  RTL runtime weight path: " + $audit.runtime_weight_path.runtime_weight_load_path_exists + " ; rebuild required: " + $audit.bitstream_consequences.rebuild_required + " ; RTL redesign: " + $audit.bitstream_consequences.rtl_redesign_required)
Write-Host ("  verification           : " + $verification.passed + " (" + $verification.check_count + " checks)")
Write-Host ("  run directory          : " + $runDir)
Write-Host ("  canonical reports      : " + $OutRoot)
Write-Host "================================================================" -ForegroundColor Green
