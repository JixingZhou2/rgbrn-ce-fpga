# Launch N integer-model workers over the full 13,824-pair test set (contiguous N-way split; the paper run used 5).
# Run from anywhere:
#   .\6_experiments\fixedpoint\launch_integer_workers.ps1 [-Out work\fixedpoint] [-Workers 5] [-Wait]
# A relative -Out is taken from the repository root.
# Without -Wait the script returns as soon as the workers are started.  With -Wait (passed by tools\repro.py) it returns
# when every worker has ended and exits 1 unless all of them ended with exit code 0.  Exit code 1 also when a worker
# cannot be started.  Python: $env:RGBRN_PYTHON, $env:CF_PYTHON, $env:HWAXI_PYTHON, else python on PATH.
# Needs the release asset data_tgnb_v3 extracted (tools\fetch_assets.py --extract --only data_tgnb_v3).
# About 750 s wall on 5 workers (about 0.27 s per pair and worker under concurrency); every worker is one CPU core, < 0.6 GB RAM.
param(
  [string]$Out = 'work\fixedpoint',
  [ValidateRange(1, 256)][int]$Workers = 5,
  [switch]$Wait
)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).Path
. (Join-Path $root 'tools\resolve_tools.ps1')
$py = Resolve-RgbrnPython
if (-not $py) { throw (Get-RgbrnNoPythonMessage) }
$out  = if ([System.IO.Path]::IsPathRooted($Out)) { $Out } else { Join-Path $root $Out }
$script = Join-Path $root '6_experiments\fixedpoint\run_integer.py'
if (-not (Test-Path -LiteralPath $script -PathType Leaf)) { throw "worker script not found: $script" }
New-Item -ItemType Directory -Force $out | Out-Null
$procs = @()
$notStarted = 0
foreach ($i in 0..($Workers - 1)) {
  try {
    $p = Start-Process -FilePath $py -WorkingDirectory $root -WindowStyle Hidden -PassThru `
      -ArgumentList @('-B', "`"$script`"", '--part', "$i", '--nparts', "$Workers", '--out', "`"$(Join-Path $out "integer_part$i.npz")`"") `
      -RedirectStandardOutput (Join-Path $out "integer_part$i.log") -RedirectStandardError (Join-Path $out "integer_part$i.err")
    $null = $p.Handle      # Windows PowerShell 5.1 keeps ExitCode only when the handle was read
    $procs += $p
  }
  catch {
    Write-Host "worker $i could not be started: $($_.Exception.Message)"
    $notStarted++
  }
}
if (-not $Wait) {
  if ($notStarted) {
    Write-Host "ERROR: started $($procs.Count) of $Workers workers"
    exit 1
  }
  "started $Workers workers; logs in $out; when all have ended: run_float_cpp.py --out $Out, then analyze.py --run-dir $Out"
  return
}
"started $($procs.Count) of $Workers workers; logs in $out; waiting for all of them to end"
$ok = 0
foreach ($p in $procs) {
  $p.WaitForExit()
  if ($p.ExitCode -eq 0) { $ok++ }
}
if ($ok -ne $Workers) {
  "ERROR: $ok of $Workers workers ended with exit code 0; see integer_part*.err in $out"
  exit 1
}
"all $Workers workers ended with exit code 0; next: run_float_cpp.py --out $Out, then analyze.py --run-dir $Out"
