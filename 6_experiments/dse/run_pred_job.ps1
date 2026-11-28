# OOC synthesis of the block-per-array predecessor (BPA) of the channel-first engine, same flow family as the CF2 sweep:
#   7 blocks x 32 folded PEs = 224 PE datapaths, single lane, 33-column window, 64/4 banks
#   (variant all32_pe8_q16_snr1_backend1_frontend2_mode2; isolated latency 3,044 cycles in its own RTL simulation)
# using the predecessor tree's OWN, UNMODIFIED scripts\build.tcl (the direct ancestor of the CF2 build.tcl):
#   same part, same OOC mode, same synth_design command, same 5.000 ns constraint block (2 % setup-only uncertainty,
#   10 % input/output delays, HD.CLK_SRC BUFGCE_X0Y48), same report set, same V3 parameter MEMs as the CF2 sweep.
#
# The predecessor RTL tree is NOT part of this repository.  Point $env:RGBRN_BPA_TREE at its channel_first directory
# (the folder that holds scripts\build.tcl); without it the script stops.  The archived predecessor row is in
# 6_experiments/dse/results/ (results.csv, reports\pred_all32_b64\).
#
# Called by the queue runners as a "ps1" job (one Vivado job at a time).  -DryRun only prints the command line.
# Vivado: $env:VIVADO, $env:CF_VIVADO or $env:HWAXI_VIVADO (install directory or vivado.bat), else vivado on PATH.
# Exit code 0 only when Vivado ends with exit code 0 and prints CF-BUILD-COMPLETED.
#   .\6_experiments\dse\run_pred_job.ps1 -DryRun
param([string]$RunName = 'pred_all32_b64', [int]$Threads = 2, [string]$Period = '5', [switch]$DryRun)
$ErrorActionPreference = 'Continue'
$repo   = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
. (Join-Path $repo 'tools\resolve_tools.ps1')
$vivado = Resolve-RgbrnVivado
if (-not $vivado) {
  if (-not $DryRun) { throw 'Set $env:VIVADO (Vivado 2025.2 install directory)' }
  $vivado = '<VIVADO>\bin\vivado.bat'
}
$pred   = $env:RGBRN_BPA_TREE
if (-not $pred -and -not $DryRun) { throw 'Set $env:RGBRN_BPA_TREE to the channel_first directory of the predecessor RTL tree (not shipped in this repository)' }
if (-not $pred) { $pred = '<RGBRN_BPA_TREE>' }
else { $pred = Get-RgbrnFullPath $pred }
if (-not $DryRun -and -not (Test-Path -LiteralPath "$pred\scripts\build.tcl" -PathType Leaf)) { throw "RGBRN_BPA_TREE holds no scripts\build.tcl: $pred" }
$params = Join-Path $repo 'hardware\openwifi-hw-cf2r2\channel_first\model\params_v3'   # the six V3 MEMs (the deployed TGn-B weights)
$root   = Join-Path $repo '4_fpga\build\dse_synth'
$work   = Join-Path $repo 'work\dse'                      # job logs (git-ignored)
$banks  = '64,4,64,4,64,4,64,4,64,4,64,4,64,4,64'
$log    = "$work\jobs.log"
$dir    = Join-Path $root $RunName
# paths and comma lists are quoted: the command line passes through cmd.exe
$vargs = @('-mode','batch','-notrace','-log',"`"$dir\vivado.log`"",'-journal',"`"$dir\vivado.jou`"",'-source',"`"$pred\scripts\build.tcl`"",'-tclargs',
  '-interface','stream','-period',$Period,'-profile',('"' + $banks + '"'),'-stage','synth','-threads',"$Threads",
  '-params',"`"$params`"",'-out',"`"$dir\build`"")
$cmdline = '"' + $vivado + '" ' + ($vargs -join ' ') + ' > "' + "$dir\vivado.console.log" + '" 2>&1'
if ($DryRun) { "DRYRUN cwd=$dir"; $cmdline; exit 0 }
$python = Resolve-RgbrnPython
if (-not $python) { throw (Get-RgbrnNoPythonMessage) }
New-Item -ItemType Directory -Force -Path $root, $work | Out-Null
if (-not (Test-Path "$work\jobs.csv")) { 'tag,start,end,exit,wall_s' | Set-Content -Path "$work\jobs.csv" -Encoding ASCII }   # collect.py skips the header line
function Write-PLog([string]$m) { ('[{0}] pred-job {1}' -f (Get-Date -Format s), $m) | Add-Content $log }
if (Test-Path $dir) { Write-PLog "ABORT: run directory exists: $dir"; exit 2 }
New-Item -ItemType Directory -Path $dir | Out-Null
Push-Location -LiteralPath $dir      # Vivado working directory = run directory
$previousCfPython = $env:CF_PYTHON
$env:CF_PYTHON = $python
$freeAtLaunch = (Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory / 1MB
$t0 = Get-Date
Write-PLog ('START {0}: predecessor build.tcl stage=synth period={1} threads={2} banks={3} params={4} free_ram_GB={5:N1}' -f $RunName, $Period, $Threads, $banks, $params, $freeAtLaunch)
$global:LASTEXITCODE = $null
cmd.exe /c $cmdline
$code = $LASTEXITCODE
$t1 = Get-Date
$env:CF_PYTHON = $previousCfPython
Pop-Location
$done = Select-String -Path "$dir\vivado.console.log" -Pattern '^(== )?CF-BUILD-COMPLETED:' -CaseSensitive -ErrorAction SilentlyContinue | Select-Object -Last 1
$result = $code
if ($result -eq 0 -and -not $done) { $result = 1 }
Write-PLog ('END   {0} exit={1} wall_s={2:0} vivado_exit={3}' -f $RunName, $result, ($t1 - $t0).TotalSeconds, $code)
if ($done) { Write-PLog ('RESULT {0}: {1}' -f $RunName, $done.Line.Trim()) } else { Write-PLog "RESULT $RunName : no CF-BUILD-COMPLETED line (failed?)" }
$info = [ordered]@{ run = $RunName; flow = 'predecessor tree scripts\build.tcl (unmodified)'; build_tcl = "$pred\scripts\build.tcl"; stage = 'synth';
  period_ns = $Period; banks = $banks; synthesis_threads = $Threads; params = $params; free_ram_gb_at_launch = [math]::Round($freeAtLaunch, 1);
  start = $t0.ToString('s'); end = $t1.ToString('s'); wall_s = [int]($t1 - $t0).TotalSeconds; exit_code = $result }
($info | ConvertTo-Json) | Set-Content -Path "$dir\run_info.json" -Encoding ASCII
('{0},{1},{2},{3},{4:0}' -f $RunName, $t0.ToString('s'), $t1.ToString('s'), $result, ($t1 - $t0).TotalSeconds) | Add-Content "$work\jobs.csv"
if ($result -ne 0) { Write-Host "FAILED $RunName (Vivado exit code $code); see $dir\vivado.console.log" }
exit $result
