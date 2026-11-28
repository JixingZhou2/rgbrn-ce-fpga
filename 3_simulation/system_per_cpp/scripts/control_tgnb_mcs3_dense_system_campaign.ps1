<# Only controls the independent staged TGn-B receiver campaign. #>
[CmdletBinding()]
param(
  [Parameter(Mandatory=$true)][ValidateSet('Start','Pause','Resume','Cancel','Status')][string]$Action,
  [Parameter(Mandatory=$true)][string]$RunDir
)
$ErrorActionPreference = 'Stop'
if ($PSVersionTable.PSEdition -ne 'Core' -or $PSVersionTable.PSVersion.Major -lt 7) {
  throw 'Use the PowerShell 7 pwsh host for this controller; Windows PowerShell 5.1 is unsupported.'
}
$repoRoot = Split-Path -Parent $PSScriptRoot
$campaignRoot = (Resolve-Path -LiteralPath $RunDir).ProviderPath.TrimEnd('\','/')
$configuration = Get-Content -LiteralPath (Join-Path $campaignRoot 'config.json') -Raw -Encoding UTF8 | ConvertFrom-Json
if ($configuration.pipeline -ne 'tgnb_mcs3_dense_system_campaign_v1' -or
    [IO.Path]::GetFullPath($configuration.run_dir).TrimEnd('\','/') -ne $campaignRoot) {
  throw 'This controller requires a TGn-B recipe bound to this exact directory.'
}
$runner = Join-Path $repoRoot 'scripts/run_tgnb_mcs3_dense_system_campaign.py'
$progressPath = Join-Path $campaignRoot 'campaign_progress.json'
$pausePath = Join-Path $campaignRoot 'PAUSE_REQUESTED'
$cancelPath = Join-Path $campaignRoot 'CANCEL_REQUESTED'
$cancelledRecordPath = Join-Path $campaignRoot 'CANCELLED_BY_USER.json'
$launchPath = Join-Path $campaignRoot 'launch.json'
$identityPath = Join-Path $campaignRoot 'runner_identity.json'
$controlPath = Join-Path $campaignRoot 'control.lock'
$campaignLock = Join-Path $campaignRoot 'campaign.lock'
function Assert-PlainLocalFile([string]$Path) {
  if ([IO.Path]::GetDirectoryName([IO.Path]::GetFullPath($Path)) -ne $campaignRoot) { throw 'Control path escapes this run.' }
  if ((Test-Path -LiteralPath $Path) -and (Get-Item -LiteralPath $Path -Force).LinkType) { throw 'Linked control files are not supported.' }
}
foreach ($p in @($progressPath,$pausePath,$cancelPath,$cancelledRecordPath,$launchPath,$identityPath,$controlPath,$campaignLock)) { Assert-PlainLocalFile $p }
function Read-Optional([string]$Path) {
  if (Test-Path -LiteralPath $Path) { return Get-Content -LiteralPath $Path -Raw -Encoding UTF8 | ConvertFrom-Json }
  return $null
}
function Test-OwnedRunner([object]$Record) {
  if (-not $Record -or -not $Record.pid -or -not $Record.process_started_utc) { return $false }
  $live = Get-Process -Id ([int]$Record.pid) -ErrorAction SilentlyContinue
  if ($null -eq $live) { return $false }
  $info = Get-CimInstance Win32_Process -Filter "ProcessId=$([int]$Record.pid)" -ErrorAction SilentlyContinue
  if ($null -eq $info -or -not $info.CommandLine -or -not $info.ExecutablePath) { return $false }
  # PowerShell 7 may deserialize ISO strings to DateTime. Casting that value back
  # to string loses fractional seconds, which would reject the actual process.
  if ($Record.process_started_utc -is [DateTime]) {
    $expectedTime = $Record.process_started_utc.ToUniversalTime()
  } elseif ($Record.process_started_utc -is [DateTimeOffset]) {
    $expectedTime = $Record.process_started_utc.UtcDateTime
  } else {
    $expectedTime = [DateTimeOffset]::Parse([string]$Record.process_started_utc).UtcDateTime
  }
  if ([Math]::Abs(($live.StartTime.ToUniversalTime() - $expectedTime).TotalMilliseconds) -gt 10) { return $false }
  $command = $info.CommandLine.Replace('/','\')
  return [IO.Path]::GetFullPath($info.ExecutablePath) -eq [IO.Path]::GetFullPath($configuration.python) -and
    $command.IndexOf($runner.Replace('/','\'),[StringComparison]::OrdinalIgnoreCase) -ge 0 -and
    $command.IndexOf($campaignRoot.Replace('/','\'),[StringComparison]::OrdinalIgnoreCase) -ge 0
}
function Publish-Marker([string]$Path) {
  [IO.File]::WriteAllText($Path,([DateTime]::UtcNow.ToString('o')+' '+[Guid]::NewGuid().ToString('N')),[Text.UTF8Encoding]::new($false))
}
function Quote-Argument([string]$Value) {
  if ($Value.Contains('"') -or $Value.Contains("`r") -or $Value.Contains("`n")) { throw 'Unsupported process argument.' }
  return '"'+$Value+'"'
}

# Pause, Cancel and Resume share the same held OS lock, including marker removal.
$controlStream = $null
$deadline = [DateTime]::UtcNow.AddSeconds(30)
while ($null -eq $controlStream) {
  try { $controlStream = [IO.File]::Open($controlPath,[IO.FileMode]::OpenOrCreate,[IO.FileAccess]::ReadWrite,[IO.FileShare]::None) }
  catch [IO.IOException] {
    if ([DateTime]::UtcNow -ge $deadline) { throw 'Another control action is active.' }
    Start-Sleep -Milliseconds 100
  }
}
try {
  $progress = Read-Optional $progressPath
  $launch = Read-Optional $launchPath
  $identity = Read-Optional $identityPath
  $live = (Test-OwnedRunner $identity) -or (Test-OwnedRunner $launch) -or (Test-OwnedRunner $progress)
  if ($Action -eq 'Status') {
    [pscustomobject]@{ Run=$campaignRoot; Status=$progress.status; Stage=$progress.stage;
      RunnerAlive=$live; PauseRequested=(Test-Path -LiteralPath $pausePath);
      CancelRequested=((Test-Path -LiteralPath $cancelPath) -or (Test-Path -LiteralPath $cancelledRecordPath));
      CohortsCompleted=$progress.completed_stages; CurrentCohort=$progress.current_stage;
      Jobs="$($progress.completed_jobs)/$($progress.total_jobs)";
      PacketTrials="$($progress.completed_packet_trials)/$($progress.total_packet_trials)";
      CurrentCohortRemainingSeconds=$progress.estimated_remaining_seconds;
      Active=($progress.active | ConvertTo-Json -Compress) } | Format-List
    return
  }
  if ($progress.status -in @('completed')) {
    Write-Output 'This run is complete; no work restarted.'; return
  }
  if ($Action -eq 'Cancel') {
    Publish-Marker $cancelPath
    Publish-Marker $pausePath
    Write-Output 'Cancellation requested. The current ten-packet batch will be saved; this run will not resume.'
    return
  }
  if ($Action -eq 'Pause') {
    Publish-Marker $pausePath
    Write-Output 'Pause requested. The current ten-packet batch will be committed before stopping.'
    return
  }
  if ((Test-Path -LiteralPath $cancelPath) -or (Test-Path -LiteralPath $cancelledRecordPath) -or $progress.status -eq 'cancelled') { throw 'This run was cancelled; Resume will not clear cancellation.' }
  foreach ($dependency in @($configuration.dependency_control_dirs)) {
    foreach ($marker in @('PAUSE_REQUESTED','CANCEL_REQUESTED','CANCELLED_BY_USER.json')) {
      if (Test-Path -LiteralPath (Join-Path $dependency $marker)) { throw 'A dependency pause/cancel request blocks launch.' }
    }
    foreach ($name in @('campaign_progress.json','queue_progress.json')) {
      $dependencyProgress = Read-Optional (Join-Path $dependency $name)
      if ($dependencyProgress -and $dependencyProgress.status -in @('paused','cancelled')) { throw 'A dependency remains paused/cancelled.' }
    }
  }
  if ($live) { throw 'The recorded runner identity is still active; refusing duplicate work.' }
  $allProcesses = @(Get-CimInstance Win32_Process)
  $sameRun = @($allProcesses | Where-Object {
    $_.ProcessId -ne $PID -and $_.CommandLine -and
    $_.CommandLine.Replace('/','\').IndexOf($campaignRoot.Replace('/','\'),[StringComparison]::OrdinalIgnoreCase) -ge 0 -and
    ($_.CommandLine.Replace('/','\').IndexOf($runner.Replace('/','\'),[StringComparison]::OrdinalIgnoreCase) -ge 0 -or
     $_.Name -match '^(python|pythonw|g\+\+|cc1plus|ce_reference|xsim|xsimk)\.exe$')
  })
  if ($sameRun.Count) { throw 'An active runner or computation still refers to this run.' }
  # An orphan cmd/Vivado child may have a relative command line. Preserve all
  # evidence and refuse recovery while any such unfinished command is alive.
  $backendLocks = @()
  $unfinishedCommands = @()
  foreach ($method in @($configuration.methods.PSObject.Properties.Name)) {
    $worker = Join-Path $campaignRoot ('backends/'+$method)
    $workerLock = Join-Path $worker 'backend.lock'
    if (Test-Path -LiteralPath $workerLock) { $backendLocks += $workerLock }
    if (Test-Path -LiteralPath $worker) {
      foreach ($recordFile in @(Get-ChildItem -LiteralPath $worker -Recurse -File -Filter '*.command.json')) {
        $commandRecord = Read-Optional $recordFile.FullName
        if ($commandRecord.pid -and -not $commandRecord.finished_at) {
          $unfinishedCommands += $recordFile.FullName
          $frontier = @([int]$commandRecord.pid); $seen = @{}
          while ($frontier.Count) {
            $next = @()
            foreach ($owner in $frontier) {
              if ($seen.ContainsKey($owner)) { continue }; $seen[$owner]=$true
              $owned = @($allProcesses | Where-Object { $_.ProcessId -eq $owner -and $_.CommandLine -and
                $_.CommandLine.Replace('/','\').IndexOf($campaignRoot.Replace('/','\'),[StringComparison]::OrdinalIgnoreCase) -ge 0 })
              if ($owned.Count) { throw 'A recorded receiver command is still active.' }
              $next += @($allProcesses | Where-Object { $_.ParentProcessId -eq $owner } | ForEach-Object { [int]$_.ProcessId })
            }
            $frontier=$next
          }
        }
      }
    }
  }
  if ($backendLocks.Count -or $unfinishedCommands.Count) {
    $ambiguous = @($allProcesses | Where-Object { $_.Name -match '^(xsim|xelab|xvlog|xvhdl|xsc)(k)?\.exe$' })
    if ($ambiguous.Count) { throw 'Simulator processes remain; orphan-command recovery requires all old simulator children to have exited.' }
  }
  if ($Action -eq 'Start' -and ($progress.status -ne 'awaiting_preflight' -or (Test-Path -LiteralPath $pausePath))) {
    throw 'Start requires an unpaused prepared run. Use explicit Resume for unfinished work.'
  }
  # The runner retains an open campaign.lock handle for its entire lifetime.
  # A leftover file after exit is harmless and is not deleted or trusted as a PID.
  try { $probe = [IO.File]::Open($campaignLock,[IO.FileMode]::OpenOrCreate,[IO.FileAccess]::ReadWrite,[IO.FileShare]::None) }
  catch [IO.IOException] { throw 'A process still holds the campaign OS lock.' }
  $probe.Dispose()
  $acceptance = Read-Optional (Join-Path $campaignRoot 'launch_acceptance.json')
  if (-not $acceptance -or -not $acceptance.passed -or
      $acceptance.config_sha256 -ne (Get-FileHash -LiteralPath (Join-Path $campaignRoot 'config.json') -Algorithm SHA256).Hash.ToLowerInvariant()) {
    throw 'Fresh receiver preflight acceptance is missing or bound to another recipe.'
  }
  $python = (Resolve-Path -LiteralPath $configuration.python).ProviderPath
  if ((Get-FileHash -LiteralPath $python -Algorithm SHA256).Hash.ToLowerInvariant() -ne $configuration.python_sha256) { throw 'The frozen Python executable changed.' }
  if ($Action -eq 'Resume' -and (Test-Path -LiteralPath $pausePath)) {
    # Shared control lock prevents a newly issued Pause from being consumed here.
    Remove-Item -LiteralPath $pausePath
  }
  $logs = Join-Path $campaignRoot 'logs'
  New-Item -ItemType Directory -Path $logs -Force | Out-Null
  $stamp = [DateTime]::UtcNow.ToString('yyyyMMddTHHmmss')+'_'+[Guid]::NewGuid().ToString('N').Substring(0,8)
  if ($backendLocks.Count -and $Action -ne 'Resume') { throw 'Stale backend locks require explicit Resume.' }
  foreach ($stale in $backendLocks) {
    $resolved=[IO.Path]::GetFullPath($stale)
    if (-not $resolved.StartsWith($campaignRoot+'\',[StringComparison]::OrdinalIgnoreCase) -or (Get-Item -LiteralPath $stale -Force).LinkType) {
      throw 'Unsafe backend lock recovery path.'
    }
    $method=Split-Path -Leaf (Split-Path -Parent $stale)
    Move-Item -LiteralPath $stale -Destination (Join-Path $logs ($stamp+'_retained_'+$method+'_backend.lock'))
  }
  $stdout = Join-Path $logs ($stamp+'_stdout.log')
  $stderr = Join-Path $logs ($stamp+'_stderr.log')
  $arguments = @('-X','utf8','-B','-u',$runner,'run','--run-dir',$campaignRoot)
  if ($Action -eq 'Resume') { $arguments += '--resume' }
  $argumentLine = ($arguments | ForEach-Object { Quote-Argument $_ }) -join ' '
  $process = Start-Process -FilePath $python -ArgumentList $argumentLine -WorkingDirectory $repoRoot `
    -WindowStyle Hidden -RedirectStandardOutput $stdout -RedirectStandardError $stderr -PassThru
  $record = [ordered]@{ pid=$process.Id; process_started_utc=$process.StartTime.ToUniversalTime().ToString('o');
    created_utc=[DateTime]::UtcNow.ToString('o'); action=$Action; executable=$python;
    runner=$runner; run_dir=$campaignRoot; command_line=$argumentLine; stdout=$stdout; stderr=$stderr }
  $temporaryLaunch = Join-Path $campaignRoot ('launch.'+[Guid]::NewGuid().ToString('N')+'.tmp')
  $record | ConvertTo-Json | Set-Content -LiteralPath $temporaryLaunch -Encoding UTF8
  Move-Item -LiteralPath $temporaryLaunch -Destination $launchPath -Force
  $record | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $logs ($stamp+'_launch.json')) -Encoding UTF8
  Write-Output "TGn-B staged system campaign launched (PID $($process.Id)); retained experiments remain untouched."
  Write-Output "Progress: $progressPath"
} finally {
  if ($null -ne $controlStream) { $controlStream.Dispose() }
}
