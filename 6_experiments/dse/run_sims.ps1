# Design-space sweep (RTL simulation): latency / frame interval of the channel-first engine
# for every (engine PE count, bank profile) pair, using the deployed V3 checkpoint
# (2_training/checkpoints/paper_model/model.pt).
#
# Each run is a fresh directory <repo>\3_simulation\rtl_cosim\verification\dse\<tag> (the only place the
# RTL verification launcher accepts; git-ignored).  Needs Vivado 2025.2 (XSim) via $env:VIVADO,
# $env:CF_VIVADO, $env:HWAXI_VIVADO or vivado on PATH, and a Python 3.11+ with torch/numpy
# ($env:RGBRN_PYTHON, $env:CF_PYTHON, $env:HWAXI_PYTHON or `python`).
# Existing run directories with a PASS summary.json are skipped, so the sweep can be resumed; an existing
# directory without one counts as failed (remove it to repeat).  -Plan prints the commands only.
# Exit code 1 when any configuration failed.  -Pes / -Profiles also take one comma separated string.
#
#   .\6_experiments\dse\run_sims.ps1                       # 8 configurations, isolated traffic, 12 frames
#   .\6_experiments\dse\run_sims.ps1 -Pes '64,64' -Profiles b64 -Plan
param(
  [ValidateSet('isolated', 'saturated')][string]$Traffic = 'isolated',
  [int]$Frames = 12,
  [string[]]$Pes = @('64,64','32,32'),
  [string[]]$Profiles = @('b64','b32','b16','b8'),
  [switch]$Plan
)
$ErrorActionPreference = 'Continue'
$repo = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
. (Join-Path $repo 'tools\resolve_tools.ps1')
$banks = @{
  'b64' = '64,4,64,4,64,4,64,4,64,4,64,4,64,4,64'
  'b32' = '32,2,32,2,32,2,32,2,32,2,32,2,32,2,32'
  'b16' = '16,1,16,1,16,1,16,1,16,1,16,1,16,1,16'
  'b8'  = '8,1,8,1,8,1,8,1,8,1,8,1,8,1,8'
}
# powershell -File passes a comma list as one string: split it, then check every value
$Profiles = @(($Profiles -join ',') -split '[,\s]+' | Where-Object { $_ } | ForEach-Object { $_.ToLower() })
$unknown = @($Profiles | Where-Object { -not $banks.ContainsKey($_) })
if (-not $Profiles.Count -or $unknown.Count) { throw "unknown bank profile '$($unknown -join ',')' (known: b64, b32, b16, b8)" }
$counts = @(($Pes -join ',') -split '[,x;\s]+' | Where-Object { $_ })
if (-not $counts.Count -or $counts.Count % 2 -or @($counts | Where-Object { $_ -notin '32', '64' }).Count) {
  throw "-Pes takes pairs of 32 or 64, e.g. '64,64','32,32' (got: $($Pes -join ' '))"
}
$Pes = @(for ($i = 0; $i -lt $counts.Count; $i += 2) { '{0},{1}' -f $counts[$i], $counts[$i + 1] })

$py = Resolve-RgbrnPython
$vivadoRoot = '<VIVADO>'
if (-not $Plan) {
  if (-not $py) { throw (Get-RgbrnNoPythonMessage) }
  $vivadoBat = Resolve-RgbrnVivado
  if (-not $vivadoBat) { throw 'Set $env:VIVADO (Vivado 2025.2 install directory)' }
  $vivadoRoot = Get-RgbrnVivadoRoot $vivadoBat
}
if (-not $py) { $py = 'python' }
$cf   = Join-Path $repo '3_simulation\rtl_cosim\openwifi-hw-cf2r2\channel_first'
$ckpt = Join-Path $repo '2_training\checkpoints\paper_model\model.pt'
$root = Join-Path $repo '3_simulation\rtl_cosim\verification\dse'
if (-not $Plan) { New-Item -ItemType Directory -Force -Path $root | Out-Null }

function Get-SimStatus([string]$Directory) {
  $file = Join-Path $Directory 'summary.json'
  if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { return 'no summary.json' }
  try { return (Get-Content -LiteralPath $file -Raw | ConvertFrom-Json).status } catch { return 'unreadable summary.json' }
}

function Format-Shown([string]$Value) { if ($Value -match '\s') { '"' + $Value + '"' } else { $Value } }

$failed = @()
foreach ($pe in $Pes) {
  foreach ($p in $Profiles) {
    $tag = ('{0}_pe{1}_{2}' -f $Traffic.Substring(0,3), ($pe -replace ',','x'), $p)
    $out = Join-Path $root $tag
    if ($Plan) { Write-Host "$(Format-Shown $py) -B $(Format-Shown "$cf\scripts\verify.py") --checkpoint $(Format-Shown $ckpt) --spatial-lanes 2 --engine-pe $pe --banks $($banks[$p]) --frames $Frames --traffic $Traffic --out $(Format-Shown $out) --vivado $(Format-Shown $vivadoRoot)"; continue }
    if (Test-Path -LiteralPath $out) {
      $status = Get-SimStatus $out
      if ($status -eq 'PASS') { Write-Host "skip existing $tag (PASS)" }
      else { Write-Host "FAILED earlier: $tag ($status in $out; remove the directory to repeat it)"; $failed += $tag }
      continue
    }
    Write-Host ("[{0}] START {1}" -f (Get-Date -Format s), $tag)
    $global:LASTEXITCODE = $null
    & $py -B "$cf\scripts\verify.py" --checkpoint $ckpt --spatial-lanes 2 --engine-pe $pe --banks $banks[$p] `
        --frames $Frames --traffic $Traffic --out $out --vivado $vivadoRoot *> "$root\$tag.console.log"
    $code = $LASTEXITCODE
    $status = Get-SimStatus $out
    Write-Host ("[{0}] END   {1} exit={2} status={3}" -f (Get-Date -Format s), $tag, $code, $status)
    if ($code -ne 0 -or $status -ne 'PASS') { $failed += $tag }
  }
}
if ($failed.Count) {
  Write-Host "FAILED $($failed.Count) of $($Pes.Count * $Profiles.Count) configurations: $($failed -join ', ') (console logs in $root)"
  exit 1
}
Write-Host "ALL DONE"