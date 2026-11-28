# Routed core-level OOC run of the baseline (engine PE 64+64, bank profile b64) from the frozen p0_1 synthesized
# checkpoint, with a tighter clock constraint for an fmax estimate, followed by a static re-timing of the routed
# checkpoint at the deployed 5.000 ns clock. Called by the queue runner (one Vivado job at a time).
# Vivado: $env:VIVADO, $env:CF_VIVADO or $env:HWAXI_VIVADO (install directory or vivado.bat), else vivado on PATH.
# Exit code 0 only when both Vivado runs end with exit code 0 and print their completion markers.
param([string]$Period = '4.0', [int]$Threads = 4, [string]$RunName = 'pe64x64_b64_route_4p0ns', [string]$RetimePeriod = '5.0')
$ErrorActionPreference = 'Continue'
$repo   = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
. (Join-Path $repo 'tools\resolve_tools.ps1')
$vivado = Resolve-RgbrnVivado
if (-not $vivado) { throw 'Set $env:VIVADO (Vivado 2025.2 install directory)' }
$python = Resolve-RgbrnPython
if (-not $python) { throw (Get-RgbrnNoPythonMessage) }
$root   = Join-Path $repo '4_fpga\build\dse_synth'
$work   = Join-Path $repo 'work\dse'
New-Item -ItemType Directory -Force -Path $root, $work | Out-Null
if (-not (Test-Path "$work\jobs.csv")) { 'tag,start,end,exit,wall_s' | Set-Content -Path "$work\jobs.csv" -Encoding ASCII }
# input: the synthesized checkpoint of the baseline OOC core (engine PE 64+64, profile b64) produced by
# run_synth_lane.ps1 / 4_fpga\rebuild_core_synth.ps1 -Params params_v3 (about 96 MB, never tracked)
$dcp    = $(if ($env:RGBRN_BASELINE_SYNTH_DCP) { $env:RGBRN_BASELINE_SYNTH_DCP } else { Join-Path $root 'pe64x64_b64\build\synthesized.dcp' })
$log    = "$work\jobs.log"
function Write-RLog([string]$m) { ('[{0}] route-job {1}' -f (Get-Date -Format s), $m) | Add-Content $log }
if (-not (Test-Path -LiteralPath $dcp -PathType Leaf)) { Write-RLog "ABORT: input checkpoint not found: $dcp"; Write-Host "input checkpoint not found: $dcp"; exit 2 }
$dcp = (Resolve-Path -LiteralPath $dcp).ProviderPath
$dir = Join-Path $root $RunName
if (Test-Path $dir) { Write-RLog "ABORT: run directory exists: $dir"; Write-Host "run directory exists: $dir"; exit 2 }
New-Item -ItemType Directory -Path $dir | Out-Null
Push-Location -LiteralPath $dir
$previousCfPython = $env:CF_PYTHON
$env:CF_PYTHON = $python
$env:CF_MAXTHREADS = "$Threads"
$t0 = Get-Date
Write-RLog ('START {0}: route_from_synth.tcl period={1} ns threads={2} input={3}' -f $RunName, $Period, $Threads, $dcp)
$cmd = '"' + $vivado + '" -mode batch -notrace -log "' + "$dir\vivado_route.log" + '" -journal "' + "$dir\vivado_route.jou" + '" -source "' + "$PSScriptRoot\route_wrapper.tcl" +
       '" -tclargs -input "' + $dcp + '" -period ' + $Period + ' -out "' + "$dir\route" + '" > "' + "$dir\vivado_route.console.log" + '" 2>&1'
$global:LASTEXITCODE = $null
cmd.exe /c $cmd
$code1 = $LASTEXITCODE
$t1 = Get-Date
Write-RLog ('END   route exit={0} wall_s={1:0}' -f $code1, ($t1 - $t0).TotalSeconds)
$done = Select-String -Path "$dir\vivado_route.console.log" -Pattern '^(== )?CF-ROUTE-COMPLETED:' -CaseSensitive -ErrorAction SilentlyContinue | Select-Object -Last 1
if ($done) { Write-RLog ('RESULT {0}' -f $done.Line.Trim()) } else { Write-RLog 'RESULT route: no CF-ROUTE-COMPLETED line (failed?)' }
$result = $code1
if ($result -eq 0 -and (-not $done -or -not (Test-Path "$dir\route\routed.dcp"))) { $result = 1 }
$code2 = $null
if (Test-Path "$dir\route\routed.dcp") {
  $t2 = Get-Date
  $tagp = ($RetimePeriod -replace '\.', 'p')
  Write-RLog ('START re-time of routed.dcp at {0} ns (static analysis, no re-route)' -f $RetimePeriod)
  $cmd2 = '"' + $vivado + '" -mode batch -notrace -log "' + "$dir\vivado_retime.log" + '" -journal "' + "$dir\vivado_retime.jou" + '" -source "' + "$PSScriptRoot\retime.tcl" +
          '" -tclargs "' + "$dir\route\routed.dcp" + '" ' + $RetimePeriod + ' "' + "$dir\retime_${tagp}ns" + '" > "' + "$dir\vivado_retime.console.log" + '" 2>&1'
  $global:LASTEXITCODE = $null
  cmd.exe /c $cmd2
  $code2 = $LASTEXITCODE
  $t3 = Get-Date
  Write-RLog ('END   re-time exit={0} wall_s={1:0}' -f $code2, ($t3 - $t2).TotalSeconds)
  $d2 = Select-String -Path "$dir\vivado_retime.console.log" -Pattern '^(== )?CF-RETIME-COMPLETED:' -CaseSensitive -ErrorAction SilentlyContinue | Select-Object -Last 1
  if ($d2) { Write-RLog ('RESULT {0}' -f $d2.Line.Trim()) } else { Write-RLog 'RESULT re-time: no CF-RETIME-COMPLETED line (failed?)' }
  if ($result -eq 0) { $result = if ($code2 -ne 0) { $code2 } elseif (-not $d2) { 1 } else { 0 } }
}
$env:CF_PYTHON = $previousCfPython
Pop-Location
$tEnd = Get-Date
$info = [ordered]@{ run = $RunName; flow = 'route_from_synth.tcl (unchanged) via route_wrapper.tcl'; input_checkpoint = $dcp; period_ns = $Period;
  vivado_max_threads = $Threads; retime_period_ns = $RetimePeriod; start = $t0.ToString('s'); end = $tEnd.ToString('s');
  wall_s = [int]($tEnd - $t0).TotalSeconds; route_exit = $code1; retime_exit = $code2 }
($info | ConvertTo-Json) | Set-Content -Path "$dir\run_info.json" -Encoding ASCII
('{0},{1},{2},{3},{4:0}' -f $RunName, $t0.ToString('s'), $tEnd.ToString('s'), $result, ($tEnd - $t0).TotalSeconds) | Add-Content "$work\jobs.csv"
if ($result -ne 0) { Write-Host "FAILED $RunName (route exit $code1, re-time exit $code2); see the logs in $dir" }
exit $result

