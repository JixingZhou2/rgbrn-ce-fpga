<#
.SYNOPSIS
  Run one stage (S = screening, M = main) of the board campaign: per bitstream a sanity session, a gate on its result, then the stage campaign.

.DESCRIPTION
  Order: V3 (TGn-B weights) first, mixture second.  For each bitstream
    1. a sanity session replays five earlier TGn-B batches (m3 11 dB b000-b002, m7 22 dB b000-b001; IQ cohort asset iq_cohort_8x200) and
       sanity_check.py compares the per-batch FCS_OK counts (and, for V3, the per-packet flags) with the recorded outcomes;
    2. the stage stops (exit 2) when that gate fails - the session did not end with status PASS and all five batches, or its outcomes differ
       from the records; no data of a failing session is used;
    3. the stage campaign runs the case list <Root>\plans\stage<Stage>_cases.json (made by gen_cohorts_af2.py).  The stage ends with exit 1
       when a campaign session times out, ends with an error, records fewer batches than planned, or has status FAIL for any batch failure
       other than a packet count ('PKTS=9 (want 10)', a packet that was not detected).  A session of status FAIL whose failed batches all
       report only a packet count (as in the recorded stage S) is reported and the stage continues.
  One JTAG client at a time.  The scripts write PL BRAM and AXI registers only; nothing here power-cycles or resets the board, and
  hw_server is started only when it is not running (and then stopped again by the driver).  Every output directory must be new; all of
  them are checked before the first session.  With -SkipSanityV3 the V3 sanity directory of an earlier run is reused and gated again.
  Needs: Vivado 2025.2 ($env:VIVADO), the ZCU102 on JTAG ($env:RGBRN_JTAG_SERIAL selects one of several cables), the two bitstreams
  (not distributed: rebuild them from the RTL with your own AMD Viterbi IP licence; recorded hashes: catalogue entries bitstream_v3_full_200, bitstream_mixed_af_200),
  the IQ cohort asset iq_cohort_8x200 for the sanity replays and the stage stimuli of gen_cohorts_af2.py.  Python: -PythonExe, else
  $env:RGBRN_PYTHON, $env:CF_PYTHON, $env:HWAXI_PYTHON, else python on PATH.

.EXAMPLE
  powershell -File 6_experiments\board_af2\scripts\run_stage.ps1 -Stage S
  powershell -File 6_experiments\board_af2\scripts\run_stage.ps1 -Stage M -PythonExe python

.NOTES
  Recorded run: stage S about 11 minutes and stage M about 14 minutes for the two bitstreams (see the README of this folder).
#>
param(
    [Parameter(Mandatory = $true)][ValidateSet('S', 'M')][string]$Stage,
    [string]$Root = '',
    [string]$V3Bit = '', [string]$V3Ltx = '', [string]$MixedBit = '', [string]$MixedLtx = '',
    [string]$PythonExe = '',
    [switch]$SkipSanityV3
)
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent (Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)))
. (Join-Path $repo 'tools\resolve_tools.ps1')
# relative paths given by the caller are taken from the caller's directory
if ($Root) { $Root = Get-RgbrnFullPath $Root } else { $Root = Join-Path $repo 'work\board_af2' }
$PythonExe = Resolve-RgbrnPython -Explicit $PythonExe -Option '-PythonExe'
if (-not $PythonExe) { throw (Get-RgbrnNoPythonMessage) }
$bitDir = if ($env:RGBRN_BITSTREAM_DIR) { Get-RgbrnFullPath $env:RGBRN_BITSTREAM_DIR } else { Join-Path $repo '5_board\bitstreams' }
if ($V3Bit) { $V3Bit = Get-RgbrnFullPath $V3Bit } else { $V3Bit = Join-Path $bitDir 'zcu102_jtag_full.bit' }
if ($V3Ltx) { $V3Ltx = Get-RgbrnFullPath $V3Ltx } else { $V3Ltx = Join-Path $bitDir 'zcu102_jtag_full.ltx' }
if ($MixedBit) { $MixedBit = Get-RgbrnFullPath $MixedBit } else { $MixedBit = Join-Path $bitDir 'zcu102_jtag_mixed.bit' }
if ($MixedLtx) { $MixedLtx = Get-RgbrnFullPath $MixedLtx } else { $MixedLtx = Join-Path $bitDir 'zcu102_jtag_mixed.ltx' }
$scripts = Join-Path $repo '6_experiments\board_af2\scripts'
$sanityCases = Join-Path $repo '5_board\per_campaign\cases_p0_2_per_200_resolved.json'
$stageCases = Join-Path $Root ("plans\stage{0}_cases.json" -f $Stage)
if (-not (Test-Path -LiteralPath $stageCases)) { throw "case list not found: $stageCases (run gen_cohorts_af2.py $Stage first)" }
$ids = 'm3_snr11_b000,m3_snr11_b001,m3_snr11_b002,m7_snr22_b000,m7_snr22_b001'
$sanityBatches = @($ids -split ',').Count
# The recorded campaign used the bitstreams with SHA-256 b355228f... (V3) and 7bd2762d... (mixture); the SHA-256 of the file of every session is
# written to its summary.json.  A rebuild is functionally equivalent but not byte-identical and must be measured again.

function Invoke-Python {
    # runs a script and returns its exit code; the script's output stays on the console
    param([string[]]$Arguments)
    $ErrorActionPreference = 'Continue'      # a stderr line of the driver must not end this script when output is redirected
    $global:LASTEXITCODE = $null
    & $PythonExe -B @Arguments | Out-Host
    if ($null -eq $LASTEXITCODE) { return -1 }
    return $LASTEXITCODE
}

function Read-Summary([string]$Directory) {
    $file = Join-Path $Directory 'summary.json'
    if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { return $null }
    return (Get-Content -LiteralPath $file -Raw | ConvertFrom-Json)
}

function Test-AllBatches($Summary) {
    return ($null -ne $Summary -and $null -ne $Summary.batches_planned -and [int]$Summary.batches_planned -gt 0 -and
            [int]$Summary.csv_rows -ge [int]$Summary.batches_planned)
}

function Test-PacketCountFailuresOnly($Summary) {
    # board_per_batch.tcl records a row also for a batch that ended in an exception (DMA, JTAG, END record): such a session has
    # every row but measured nothing there.  True only when every failed batch is listed with a packet-count assertion alone.
    $result = $Summary.tcl_result
    if ($null -eq $result -or $null -eq $result.failures -or $null -eq $result.batches_failed) { return $false }
    $failures = @($result.failures)
    if ($failures.Count -eq 0 -or $failures.Count -ne [int]$result.batches_failed) { return $false }
    return (@($failures | Where-Object { "$($_.error)" -cnotmatch '^PKTS=\d+ \(want \d+\)$' }).Count -eq 0)
}

$runs = @(@('v3', $V3Bit, $V3Ltx), @('mixed', $MixedBit, $MixedLtx))
# every output directory must be new: check all of them before the first session
foreach ($w in $runs) {
    $name = $w[0]
    $new = @(Join-Path $Root ("raw\{0}_campaign_{1}" -f $Stage, $name))
    if (-not ($SkipSanityV3 -and $name -eq 'v3')) { $new += Join-Path $Root ("raw\{0}_sanity_{1}" -f $Stage, $name) }
    foreach ($d in $new) {
        if (Test-Path -LiteralPath $d) { throw "output directory exists (run products are never overwritten; remove it or choose a new -Root): $d" }
    }
}

Push-Location -LiteralPath $repo
try {
    foreach ($w in $runs) {
        $name = $w[0]; $bit = $w[1]; $ltx = $w[2]
        $sanDir = Join-Path $Root ("raw\{0}_sanity_{1}" -f $Stage, $name)
        $campDir = Join-Path $Root ("raw\{0}_campaign_{1}" -f $Stage, $name)
        if (-not ($SkipSanityV3 -and $name -eq 'v3')) {
            Write-Host ("{0} sanity {1}" -f (Get-Date -Format HH:mm:ss), $name)
            $code = Invoke-Python @((Join-Path $scripts 'run_board_campaign.py'), '--cases', $sanityCases, '--only-case-ids', $ids, '--bit', $bit,
                                    '--ltx', $ltx, '--name', ("{0}_sanity_{1}" -f $Stage, $name), '--outdir', $sanDir, '--timeout-s', '600')
            $s = Read-Summary $sanDir
            if ($code -ne 0 -or $null -eq $s -or $s.status -ne 'PASS' -or [int]$s.batches_planned -ne $sanityBatches -or -not (Test-AllBatches $s)) {
                Write-Host ("SANITY FAILED for {0}: driver exit code {1}, status {2}, batches {3}/{4} ({5} expected); see {6}" -f
                            $name, $code, $s.status, $s.csv_rows, $s.batches_planned, $sanityBatches, $sanDir)
                exit 2
            }
            $code = Invoke-Python @((Join-Path $scripts 'sanity_check.py'), $sanDir, $name)
            if ($code -ne 0) { Write-Host "SANITY FAILED for ${name}: sanity_check.py ended with exit code $code"; exit 2 }
        } else {
            $s = Read-Summary $sanDir
            if ($null -eq $s -or $s.status -ne 'PASS' -or [int]$s.batches_planned -ne $sanityBatches -or -not (Test-AllBatches $s)) {
                Write-Host "SANITY FAILED for ${name}: -SkipSanityV3 needs a complete sanity session of status PASS in $sanDir"
                exit 2
            }
        }
        $checkFile = Join-Path $sanDir 'sanity_check.json'
        if (-not (Test-Path -LiteralPath $checkFile -PathType Leaf)) { Write-Host "SANITY FAILED for ${name}: $checkFile not found"; exit 2 }
        $chk = Get-Content -LiteralPath $checkFile -Raw | ConvertFrom-Json
        if ($chk.all_match -ne $true) { Write-Host "SANITY FAILED for $name"; exit 2 }
        Write-Host ("{0} campaign {1} stage {2}" -f (Get-Date -Format HH:mm:ss), $name, $Stage)
        $code = Invoke-Python @((Join-Path $scripts 'run_board_campaign.py'), '--cases', $stageCases, '--bit', $bit, '--ltx', $ltx,
                                '--name', ("{0}_campaign_{1}" -f $Stage, $name), '--outdir', $campDir, '--timeout-s', '2400')
        $s = Read-Summary $campDir
        if ($null -eq $s -or $s.status -in @('TIMEOUT', 'ERROR') -or -not (Test-AllBatches $s) -or ($code -ne 0 -and $s.status -eq 'PASS')) {
            Write-Host ("CAMPAIGN FAILED for {0}: driver exit code {1}, status {2}, batches {3}/{4}; see {5}" -f
                        $name, $code, $s.status, $s.csv_rows, $s.batches_planned, $campDir)
            exit 1
        }
        if ($s.status -ne 'PASS') {
            if ($s.status -ne 'FAIL' -or -not (Test-PacketCountFailuresOnly $s)) {
                $count = "$($s.tcl_result.batches_failed)"
                if (-not $count) { $count = 'not reported' }
                $text = "CAMPAIGN FAILED for {0}: status {1}, failed batches {2}, not all of them a packet count only (see {3}\summary.json)"
                Write-Host ($text -f $name, $s.status, $count, $campDir)
                exit 1
            }
            $text = "campaign {0} ended with status FAIL: {1} batches report only a packet count (a packet not detected); all {2} batches " +
                    "are recorded (see {3})"
            Write-Warning ($text -f $name, $s.tcl_result.batches_failed, $s.csv_rows, $campDir)
        }
    }
}
finally {
    Pop-Location
}
Write-Host ("{0} stage {1} done" -f (Get-Date -Format HH:mm:ss), $Stage)
