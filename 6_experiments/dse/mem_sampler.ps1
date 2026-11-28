# Samples free RAM and the memory of the Vivado job tree(s) of the design-space syntheses once a minute (read-only observation).
# Stops when the queue runner (pid given by -RunnerPid) has ended.
# Output: work\dse\mem_samples.csv (time,free_gb,job,tree_mb,procs); tree_mb = sum of the working sets of the Vivado main process,
# its helper processes and shells.  The recorded samples of the paper sweep are 6_experiments/dse/results/mem_samples.csv.
#   .\6_experiments\dse\mem_sampler.ps1 -RunnerPid <pid of the queue runner>
param([Parameter(Mandatory = $true)][int]$RunnerPid, [int]$IntervalS = 60)
$repo = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$work = Join-Path $repo 'work\dse'
New-Item -ItemType Directory -Force -Path $work | Out-Null
$out = Join-Path $work 'mem_samples.csv'
if (-not (Test-Path $out)) { 'time,free_gb,job,tree_mb,procs' | Set-Content $out -Encoding ASCII }
while ($true) {
  if (-not (Get-Process -Id $RunnerPid -ErrorAction SilentlyContinue)) { break }
  $free = [math]::Round((Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory / 1MB, 1)
  $all = Get-CimInstance Win32_Process
  $mains = @($all | Where-Object { $_.Name -eq 'vivado.exe' -and $_.CommandLine -match 'dse_synth' -and $_.CommandLine -match '-log' })
  if ($mains.Count -eq 0) {
    ('{0},{1},,0,0' -f (Get-Date -Format s), $free) | Add-Content $out
  }
  foreach ($m in $mains) {
    $g = [regex]::Match($m.CommandLine, '-log\s+(?:"([^"]+)"|(\S+))').Groups   # the path may be quoted
    $log = $g[1].Value + $g[2].Value
    $job = Split-Path (Split-Path $log -Parent) -Leaf
    $ids = @(); $stack = @($m.ParentProcessId)
    while ($stack.Count) { $c = $stack[0]; $stack = @($stack | Select-Object -Skip 1); $ids += $c; $stack += @($all | Where-Object { $_.ParentProcessId -eq $c } | ForEach-Object { $_.ProcessId }) }
    $ps = @(Get-Process -Id $ids -ErrorAction SilentlyContinue)
    $mb = [int](($ps | Measure-Object WorkingSet64 -Sum).Sum / 1MB)
    ('{0},{1},{2},{3},{4}' -f (Get-Date -Format s), $free, $job, $mb, $ps.Count) | Add-Content $out
  }
  Start-Sleep $IntervalS
}
