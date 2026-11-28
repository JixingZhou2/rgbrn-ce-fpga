# Lane runner: sequentially run OOC synthesis (same flow as p0_1_v3_synth_20261120) for a list of tags.
# usage: powershell -File 6_experiments\dse\run_synth_lane.ps1 -Lane A -Tags pe64x64_b32,pe64x64_b8
# One OOC synthesis per tag into <repo>\4_fpga\build\dse_synth\<tag>; job log in <repo>\work\dse\jobs.log/jobs.csv.
# Vivado: $env:VIVADO, $env:CF_VIVADO or $env:HWAXI_VIVADO (install directory or vivado.bat), else vivado on PATH.
# Python: $env:RGBRN_PYTHON, $env:CF_PYTHON or $env:HWAXI_PYTHON, else python on PATH.
# A tag whose run directory holds a finished build (build\build_result.json) is skipped; any other existing run
# directory counts as failed (remove it to repeat the tag).  Exit code 1 when a tag failed.
param([string]$Lane,[string[]]$Tags,[string]$Stage='synth',[string]$Period='5')
$repo   = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
. (Join-Path $repo 'tools\resolve_tools.ps1')
$Tags = @(($Tags -join ',') -split ',' | ForEach-Object { $_.Trim() } | Where-Object { $_ })
if (-not $Tags.Count) { throw 'no tags: pass -Tags, e.g. -Tags pe64x64_b32,pe64x64_b8' }
if ($Stage -notin 'prepare', 'synth', 'route') { throw "-Stage must be prepare, synth or route (got $Stage)" }
$vivado = Resolve-RgbrnVivado
if (-not $vivado) { throw 'Set $env:VIVADO (Vivado 2025.2 install directory)' }
$python = Resolve-RgbrnPython
if (-not $python) { throw (Get-RgbrnNoPythonMessage) }
$cf     = Join-Path $repo 'hardware\openwifi-hw-cf2r2\channel_first'
$params = Join-Path $cf 'model\params_v3'                 # six V3 MEMs (the deployed TGn-B weights)
# build.tcl only accepts -out below the repository's 4_fpga directory (git-ignored build area)
$root   = Join-Path $repo '4_fpga\build\dse_synth'
$work   = Join-Path $repo 'work\dse'                      # job logs (git-ignored)
New-Item -ItemType Directory -Force -Path $root, $work | Out-Null
if (-not (Test-Path "$work\jobs.csv")) { 'tag,start,end,exit,wall_s' | Set-Content -Path "$work\jobs.csv" -Encoding ASCII }   # collect.py skips the header line
$banks = @{
  'b64' = '64,4,64,4,64,4,64,4,64,4,64,4,64,4,64'
  'b32' = '32,2,32,2,32,2,32,2,32,2,32,2,32,2,32'
  'b16' = '16,1,16,1,16,1,16,1,16,1,16,1,16,1,16'
  'b8'  = '8,1,8,1,8,1,8,1,8,1,8,1,8,1,8'
}
$marker = if ($Stage -eq 'prepare') { 'CF-BUILD-PREPARED' } else { 'CF-BUILD-COMPLETED' }
$failed = @()
$previousCfPython = $env:CF_PYTHON
$env:CF_PYTHON = $python
foreach ($tag in $Tags) {
  if ($tag -notmatch '^pe(\d+)x(\d+)_(b\d+)$' -or -not $banks.ContainsKey($Matches[3])) { "bad tag $tag" | Add-Content "$work\jobs.log"; Write-Host "FAILED bad tag $tag (expected e.g. pe64x64_b32; profiles b64, b32, b16, b8)"; $failed += $tag; continue }
  $pe = "$($Matches[1]),$($Matches[2])"; $prof = $Matches[3]
  $dir = Join-Path $root $tag
  if (Test-Path -LiteralPath $dir) {
    if (Test-RgbrnCfBuild (Join-Path $dir 'build') $Stage) {
      "[{0}] lane {1} SKIP existing {2}" -f (Get-Date -Format s),$Lane,$tag | Add-Content "$work\jobs.log"; Write-Host "skip existing $tag (finished)"
    } else {
      "[{0}] lane {1} FAILED existing run directory without a finished {2} build: {3}" -f (Get-Date -Format s),$Lane,$Stage,$tag | Add-Content "$work\jobs.log"
      Write-Host "FAILED earlier: $tag ($dir holds no finished $Stage build; remove it to repeat the tag)"; $failed += $tag
    }
    continue
  }
  while ($true) { $free = (Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory/1MB; if ($free -gt 13.0) { break }; "[{0}] lane {1} waiting for memory (free {2:N1} GB) before {3}" -f (Get-Date -Format s),$Lane,$free,$tag | Add-Content "$work\jobs.log"; Start-Sleep 120 }  New-Item -ItemType Directory -Path $dir | Out-Null
  Push-Location -LiteralPath $dir      # Vivado working directory = run directory (dfx_runtime.txt stays here)
  $t0 = Get-Date
  "[{0}] lane {1} START {2} pe={3} banks={4}" -f $t0.ToString('s'),$Lane,$tag,$pe,$banks[$prof] | Add-Content "$work\jobs.log"
  # paths and comma lists are quoted: the command line passes through cmd.exe
  $vargs = @('-mode','batch','-notrace','-log',"`"$dir\vivado.log`"",'-journal',"`"$dir\vivado.jou`"",'-source',"`"$cf\scripts\build.tcl`"",'-tclargs',
    '-interface','stream','-period',$Period,'-profile',('"'+$banks[$prof]+'"'),'-stage',$Stage,'-threads','4','-engine-pe',('"'+$pe+'"'),'-params',"`"$params`"",'-out',"`"$dir\build`"")
  $cmdline = '"' + $vivado + '" ' + ($vargs -join ' ') + ' > "' + "$dir\vivado.console.log" + '" 2>&1'
  $global:LASTEXITCODE = $null
  cmd.exe /c $cmdline
  $code = $LASTEXITCODE
  $t1 = Get-Date
  Pop-Location
  $found = Test-RgbrnMarker (Get-Content -LiteralPath "$dir\vivado.console.log" -Raw -ErrorAction SilentlyContinue) $marker
  $result = $code
  if ($result -eq 0 -and -not $found) { $result = 1 }
  "[{0}] lane {1} END   {2} exit={3} wall_s={4:N0} vivado_exit={5} {6}={7}" -f $t1.ToString('s'),$Lane,$tag,$result,($t1-$t0).TotalSeconds,$code,$marker,$found | Add-Content "$work\jobs.log"
  "{0},{1},{2},{3},{4:N0}" -f $tag,$t0.ToString('s'),$t1.ToString('s'),$result,($t1-$t0).TotalSeconds | Add-Content "$work\jobs.csv"
  if ($result -ne 0) {
    Write-Host "FAILED $tag (Vivado exit code $code, marker $marker found: $found); see $dir\vivado.console.log"; $failed += $tag
  } else { Write-Host "finished $tag" }
}
$env:CF_PYTHON = $previousCfPython
"[{0}] lane {1} DONE" -f (Get-Date -Format s),$Lane | Add-Content "$work\jobs.log"
if ($failed.Count) {
  "[{0}] lane {1} FAILED {2}" -f (Get-Date -Format s),$Lane,($failed -join ' ') | Add-Content "$work\jobs.log"
  Write-Host "lane $Lane : $($failed.Count) of $($Tags.Count) tags failed: $($failed -join ', ') (job log $work\jobs.log)"
  exit 1
}




