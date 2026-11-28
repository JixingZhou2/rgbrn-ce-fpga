# SPDX-License-Identifier: Apache-2.0
# Build the PS-based ZCU102 receiver used for the paper's board experiments.
[CmdletBinding()]
param(
    [ValidateSet('v3','mixed')][string]$Weights = 'v3',
    [ValidateSet('prepare','synth','route')][string]$Stage = 'route',
    [string]$Out = '',
    [string]$Vivado = '',
    [switch]$ReusePrepared,
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '../tools/resolve_tools.ps1')
$launcher = Resolve-RgbrnVivado -Explicit $Vivado
$python = Resolve-RgbrnPython
if (!$python) { throw (Get-RgbrnNoPythonMessage) }
Assert-RgbrnPythonVersion $python
if (!$DryRun -and !$launcher) { throw 'Vivado 2025.2 was not found. Pass -Vivado or set VIVADO.' }

$driverArgs = @('--weights', $Weights, '--stage', $Stage)
if ($Out) { $driverArgs += @('--out', $Out) }
if ($launcher) { $driverArgs += @('--vivado', $launcher) }
if ($ReusePrepared) { $driverArgs += '--reuse-prepared' }
if ($DryRun) { $driverArgs += '--dry-run' }
& $python -B (Join-Path $PSScriptRoot 'rebuild_board.py') @driverArgs
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
