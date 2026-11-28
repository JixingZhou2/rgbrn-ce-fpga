# Serial queue runner v3 for the DSE OOC syntheses: exactly ONE Vivado job at a time.
# Version 3 of run_synth_queue.ps1: it never rewrites queue.txt (a read-only queue file does not stop it); the jobs it has launched are
# recorded in queue.state.txt (append-only) and the next job is the first effective line of queue.txt that has not been launched yet
# (by exact text, counting duplicates).  The pe32x32_b64 synthesis of the recorded sweep was run by this script.
# - -AdoptPid/-AdoptName/-AdoptStart: adopt a Vivado job that a previous runner started; wait for it, then write its
#   END/RESULT/jobs.csv/run_info records (exit code inferred from the CF-BUILD-COMPLETED line of its console log)
# - before EVERY launch: free physical RAM >= MinFreeGB and no other Vivado job of this experiment running
# - queue.hold (file exists) pauses launching;  when no job is left the runner ends (nothing else is started)
# Job lines (State files live in <repo>\work\dse: queue.txt, queue.state.txt, queue.hold, jobs.log, jobs.csv):
#   synth <tag> [stage=synth] [period=5] [dir=<run dir name>]   same flow as the baseline OOC synthesis (CF2 build.tcl)
#   ps1 <script.ps1> [args...]                                     run another PowerShell script (blocking), e.g. run_pred_job.ps1;
#                                                                  quote a path or argument with spaces
# Example queue.txt of the recorded sweep after the baseline run:
#   synth pe64x64_b32
#   synth pe64x64_b16
#   synth pe32x32_b64
#   ps1 <repo>\6_experiments\dse\run_pred_job.ps1
# Vivado: $env:VIVADO, $env:CF_VIVADO or $env:HWAXI_VIVADO (install directory or vivado.bat), else vivado on PATH.
# A synth job whose run directory holds a finished build (build\build_result.json) is skipped.  Jobs that failed in this
# run of the runner are listed at the end and the exit code is 1.
param([double]$MinFreeGB = 12.0, [int]$Threads = 2, [int]$AdoptPid = 0, [string]$AdoptName = '', [string]$AdoptStart = '')
$ErrorActionPreference = 'Continue'
$repo   = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
. (Join-Path $repo 'tools\resolve_tools.ps1')
$vivado = Resolve-RgbrnVivado
if (-not $vivado) { throw 'Set $env:VIVADO (Vivado 2025.2 install directory)' }
$python = Resolve-RgbrnPython
if (-not $python) { throw (Get-RgbrnNoPythonMessage) }
$cf     = Join-Path $repo 'hardware\openwifi-hw-cf2r2\channel_first'
$params = Join-Path $cf 'model\params_v3'                 # six V3 MEMs (the deployed TGn-B weights)
# build.tcl only accepts -out below the repository's 4_fpga directory (git-ignored build area)
$root   = Join-Path $repo '4_fpga\build\dse_synth'
$work   = Join-Path $repo 'work\dse'                      # queue, job logs (git-ignored)
New-Item -ItemType Directory -Force -Path $root, $work | Out-Null
$queue  = "$work\queue.txt"; $state = "$work\queue.state.txt"; $hold = "$work\queue.hold"; $log = "$work\jobs.log"; $csv = "$work\jobs.csv"
if ($AdoptPid -le 0 -and -not (Test-Path -LiteralPath $queue)) { throw "queue file not found: $queue (create it first, one job per line)" }
if (-not (Test-Path $csv)) { 'tag,start,end,exit,wall_s' | Set-Content -Path $csv -Encoding ASCII }   # collect.py skips the header line
$script:failed = @()
$banks = @{
  'b64' = '64,4,64,4,64,4,64,4,64,4,64,4,64,4,64'
  'b32' = '32,2,32,2,32,2,32,2,32,2,32,2,32,2,32'
  'b16' = '16,1,16,1,16,1,16,1,16,1,16,1,16,1,16'
  'b8'  = '8,1,8,1,8,1,8,1,8,1,8,1,8,1,8'
}
$previousCfPython = $env:CF_PYTHON
$env:CF_PYTHON = $python

function Write-QLog([string]$m) { ('[{0}] queue {1}' -f (Get-Date -Format s), $m) | Add-Content $log }
function Add-Failure([string]$m) { Write-QLog "FAILED $m"; Write-Host "FAILED $m"; $script:failed += $m }
function Get-FreeGB { (Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory / 1MB }
function Get-QueueLines {
  if (Test-Path $queue) { @(Get-Content $queue | ForEach-Object { $_.Trim() } | Where-Object { $_ -and -not $_.StartsWith('#') }) } else { @() }
}
function Get-NextJob {
  $used = @{}
  if (Test-Path $state) { foreach ($s in Get-Content $state) { $s = $s.Trim(); if ($s) { $used[$s] = 1 + [int]$used[$s] } } }
  foreach ($l in (Get-QueueLines)) {
    if ($used.ContainsKey($l) -and $used[$l] -gt 0) { $used[$l] = $used[$l] - 1; continue }
    return $l
  }
  return $null
}
function Test-OtherJobRunning {
  $n = @(Get-CimInstance Win32_Process -Filter "Name='vivado.exe'" | Where-Object { $_.CommandLine -match 'dse_synth' }).Count
  return ($n -gt 0)
}
function Read-Job([string]$line) {
  $p = @($line -split '\s+')
  $o = @{ kind = $p[0]; stage = 'synth'; period = '5'; dir = ''; tag = ''; script = ''; args = @() }
  if ($o.kind -eq 'synth') {
    $o.tag = $p[1]
    if ($p.Count -gt 2) { foreach ($kv in $p[2..($p.Count - 1)]) { if ($kv -match '^(\w+)=(.*)$') { $o[$Matches[1]] = $Matches[2] } } }
  } elseif ($o.kind -eq 'ps1') {
    # the script path may be quoted or contain spaces (everything up to '.ps1'); arguments may be quoted
    if ($line -match '^ps1\s+(?:"(?<script>[^"]+)"|''(?<script>[^'']+)''|(?<script>.+?\.ps1))(?=\s|$)\s*(?<rest>.*)$') {
      $o.script = $Matches['script']
      $o.args = @([regex]::Matches($Matches['rest'], '"([^"]*)"|''([^'']*)''|(\S+)') | ForEach-Object {
          if ($_.Groups[1].Success) { $_.Groups[1].Value } elseif ($_.Groups[2].Success) { $_.Groups[2].Value } else { $_.Groups[3].Value } })
    }
  }
  return $o
}
function Add-JobRow([string]$name, [datetime]$t0, [datetime]$t1, $code) {
  ('{0},{1},{2},{3},{4:0}' -f $name, $t0.ToString('s'), $t1.ToString('s'), $code, ($t1 - $t0).TotalSeconds) | Add-Content $csv
}
function Invoke-SynthJob($o) {
  $tag = $o.tag
  if ($tag -notmatch '^pe(\d+)x(\d+)_(b\d+)$' -or -not $banks.ContainsKey($Matches[3])) { Add-Failure "bad tag '$tag'"; return }
  if ($o.stage -notin 'prepare', 'synth', 'route') { Add-Failure "bad stage '$($o.stage)' of $tag"; return }
  $pe = "$($Matches[1]),$($Matches[2])"; $prof = $Matches[3]
  $dirname = if ($o.dir) { $o.dir } else { $tag }
  $dir = Join-Path $root $dirname
  if (Test-Path $dir) {
    if (@(Get-ChildItem $dir -Force).Count -eq 0) { Remove-Item $dir -Force }
    elseif (Test-RgbrnCfBuild (Join-Path $dir 'build') $o.stage) { Write-QLog "SKIP $dirname (finished build exists)"; return }
    else { Add-Failure "$dirname (run directory exists without a finished $($o.stage) build; remove it to repeat the job)"; return }
  }
  New-Item -ItemType Directory -Path $dir | Out-Null
  Set-Location $dir      # Vivado working directory = run directory (journals, dfx_runtime.txt stay here)
  $t0 = Get-Date
  $freeAtLaunch = Get-FreeGB
  Write-QLog ('START {0} stage={1} period={2} engine_pe={3} banks={4} threads={5} free_ram_GB={6:N1}' -f $dirname, $o.stage, $o.period, $pe, $banks[$prof], $Threads, $freeAtLaunch)
  # paths and comma lists are quoted: the command line passes through cmd.exe
  $vargs = @('-mode','batch','-notrace','-log',"`"$dir\vivado.log`"",'-journal',"`"$dir\vivado.jou`"",'-source',"`"$cf\scripts\build.tcl`"",'-tclargs',
    '-interface','stream','-period',$o.period,'-profile',('"' + $banks[$prof] + '"'),'-stage',$o.stage,'-threads',"$Threads",
    '-engine-pe',('"' + $pe + '"'),'-params',"`"$params`"",'-out',"`"$dir\build`"")
  $cmdline = '"' + $vivado + '" ' + ($vargs -join ' ') + ' > "' + "$dir\vivado.console.log" + '" 2>&1'
  $global:LASTEXITCODE = $null
  cmd.exe /c $cmdline
  $code = $LASTEXITCODE
  $t1 = Get-Date
  Set-Location $work
  $marker = if ($o.stage -eq 'prepare') { 'CF-BUILD-PREPARED' } else { 'CF-BUILD-COMPLETED' }
  $done = Select-String -Path "$dir\vivado.console.log" -Pattern "^(== )?${marker}:" -CaseSensitive -ErrorAction SilentlyContinue | Select-Object -Last 1
  $result = $code
  if ($result -eq 0 -and -not $done) { $result = 1 }
  Write-QLog ('END   {0} exit={1} wall_s={2:0} vivado_exit={3}' -f $dirname, $result, ($t1 - $t0).TotalSeconds, $code)
  Add-JobRow $dirname $t0 $t1 $result
  $info = [ordered]@{ run = $dirname; tag = $tag; stage = $o.stage; period_ns = $o.period; engine_pe = $pe; banks = $banks[$prof];
    synthesis_threads = $Threads; min_free_ram_gb_guard = $MinFreeGB; free_ram_gb_at_launch = [math]::Round($freeAtLaunch, 1);
    start = $t0.ToString('s'); end = $t1.ToString('s'); wall_s = [int]($t1 - $t0).TotalSeconds; exit_code = $code; runner = 'run_synth_queue_v3.ps1' }
  ($info | ConvertTo-Json) | Set-Content -Path "$dir\run_info.json" -Encoding ASCII
  if ($done) { Write-QLog ('RESULT {0}: {1}' -f $dirname, $done.Line.Trim()) } else { Write-QLog "RESULT $dirname : no $marker line (failed?)" }
  if ($result -ne 0) { Add-Failure "$dirname (exit $result; see $dir\vivado.console.log)" }
}
function Invoke-Ps1Job($o) {
  if (-not $o.script -or -not (Test-Path -LiteralPath $o.script -PathType Leaf)) { Add-Failure "ps1 job: script not found '$($o.script)'"; return }
  $t0 = Get-Date
  Write-QLog ('START ps1 {0} {1} free_ram_GB={2:N1}' -f $o.script, ($o.args -join ' '), (Get-FreeGB))
  $global:LASTEXITCODE = $null
  & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $o.script @($o.args)
  $code = $LASTEXITCODE
  $t1 = Get-Date
  Write-QLog ('END   ps1 {0} exit={1} wall_s={2:0}' -f $o.script, $code, ($t1 - $t0).TotalSeconds)
  Add-JobRow ('ps1:' + (Split-Path $o.script -Leaf)) $t0 $t1 $code
  if ($code -ne 0) { Add-Failure "ps1 job $($o.script) (exit $code)" }
}

Write-QLog "runner v3 started pid=$PID minFreeGB=$MinFreeGB threads=$Threads adoptPid=$AdoptPid adoptName=$AdoptName (progress kept in queue.state.txt, queue.txt is never written)"
if ($AdoptPid -gt 0) {
  $t0 = if ($AdoptStart) { [datetime]::Parse($AdoptStart) } else { Get-Date }
  try { Wait-Process -Id $AdoptPid -ErrorAction Stop } catch { }
  $t1 = Get-Date
  $dir = Join-Path $root $AdoptName
  $done = Select-String -Path "$dir\vivado.console.log" -Pattern '^(== )?CF-BUILD-COMPLETED:' -CaseSensitive -ErrorAction SilentlyContinue | Select-Object -Last 1
  $code = if ($done) { 0 } else { 1 }
  Write-QLog ('END   {0} exit={1} (inferred from the console log; job adopted from the previous runner) wall_s={2:0}' -f $AdoptName, $code, ($t1 - $t0).TotalSeconds)
  Add-JobRow $AdoptName $t0 $t1 $code
  $tp = [regex]::Match($AdoptName, '^pe(\d+)x(\d+)_(b\d+)$')
  $info = [ordered]@{ run = $AdoptName; tag = $AdoptName; stage = 'synth'; period_ns = '5'; engine_pe = ($tp.Groups[1].Value + ',' + $tp.Groups[2].Value);
    banks = $banks[$tp.Groups[3].Value]; synthesis_threads = $Threads; min_free_ram_gb_guard = 12; start = $t0.ToString('s'); end = $t1.ToString('s');
    wall_s = [int]($t1 - $t0).TotalSeconds; exit_code_inferred = $code; runner = 'run_synth_queue.ps1 (v2) started the job; run_synth_queue_v3.ps1 recorded its end' }
  ($info | ConvertTo-Json) | Set-Content -Path "$dir\run_info.json" -Encoding ASCII
  if ($done) { Write-QLog ('RESULT {0}: {1}' -f $AdoptName, $done.Line.Trim()) } else { Add-Failure "$AdoptName (adopted job: no CF-BUILD-COMPLETED line)" }
  Start-Sleep 20
}
$lastWaitLog = [datetime]::MinValue
while ($true) {
  $line = Get-NextJob
  if (-not $line) { break }
  if (Test-Path $hold) { Start-Sleep 30; continue }
  $free = Get-FreeGB
  if (($free -lt $MinFreeGB) -or (Test-OtherJobRunning)) {
    if (((Get-Date) - $lastWaitLog).TotalMinutes -ge 10) {
      Write-QLog ('waiting (free RAM {0:N1} GB, need >= {1}; other job running: {2}) before: {3}' -f $free, $MinFreeGB, (Test-OtherJobRunning), $line)
      $lastWaitLog = Get-Date
    }
    Start-Sleep 30; continue
  }
  Add-Content -Path $state -Value $line     # record as launched BEFORE running (a restart of the runner never repeats a job)
  $o = Read-Job $line
  switch ($o.kind) {
    'synth' { Invoke-SynthJob $o }
    'ps1'   { Invoke-Ps1Job $o }
    default { Add-Failure "unknown job '$line'" }
  }
  $lastWaitLog = [datetime]::MinValue
  Start-Sleep 20     # let the OS release the finished job's memory before the next free-RAM check
}
$env:CF_PYTHON = $previousCfPython
Write-QLog 'no job left in queue.txt: runner v3 finished (nothing else is started)'
if ($script:failed.Count) {
  Write-QLog "$($script:failed.Count) job(s) failed"
  Write-Host "$($script:failed.Count) job(s) failed:"; $script:failed | ForEach-Object { Write-Host "  $_" }
  exit 1
}
