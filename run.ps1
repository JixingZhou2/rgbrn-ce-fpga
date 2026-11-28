<#
.SYNOPSIS
  PowerShell dispatcher of the RG-BRN reproduction repository: .\run.ps1 <target> [options]

.DESCRIPTION
  Thin wrapper around tools\repro.py (Python 3.9+, standard library only; the research targets need Python 3.11+).
  Every target is documented by `.\run.ps1 list`; the commands it runs are the documented commands of the component READMEs.
  Steps that need Vivado, a board or a long campaign are printed and executed only with -Run (the data and train
  targets are not held back: they start MATLAB or the training at once);
  -Print prints every command and executes nothing; -Dry selects the plan / prepare-only mode of the tools.

  Python is taken from $env:RGBRN_PYTHON, then $env:CF_PYTHON, then $env:HWAXI_PYTHON (a set variable must name python.exe),
  then `python` / `python3` on PATH (the Microsoft Store alias is skipped), then `py -3`.
  Vivado from -Vivado, $env:VIVADO, $env:CF_VIVADO, $env:HWAXI_VIVADO or PATH, MATLAB from -Matlab, $env:MATLAB or PATH, the JTAG
  cable from $env:RGBRN_JTAG_SERIAL (see tools\README.md).

  Options for the tool behind a target follow `--` and are appended to its last command, e.g.
  `.\run.ps1 exp-board-tc -Run -- --bit <.bit> --ltx <.ltx>`.  This needs the interactive form (.\run.ps1 in a PowerShell
  prompt); `powershell -File .\run.ps1` cannot pass them on, use `python -B tools\repro.py <target> --run -- ...` there.
  The dispatcher runs repro.py in the repository root.  Relative -Vivado, -Matlab, -Bitstream, -Local and -Compiler paths
  that exist are taken from the calling directory, as with a direct repro.py call; -Out is relative to the repository root.
  The exit code is that of tools\repro.py; 1 when it cannot be started.

.EXAMPLE
  .\run.ps1 setup                                  # pip install -r requirements.txt
  .\run.ps1 check                                  # static and board-free checks, seconds
  .\run.ps1 figures                                # every paper figure, table and number from 7_paper_results\data
  .\run.ps1 train -Smoke                           # CPU plumbing test
  .\run.ps1 data -Scale smoke                      # miniature TGn-B dataset (needs MATLAB)
  .\run.ps1 board-ps                               # final PS board evidence, offline
  .\run.ps1 board -Test per -Dry                   # historical PS-free PER, plan only
  .\run.ps1 build-board -Weights v3 -Print         # print the Vivado command of the paper bitstream
  .\run.ps1 assets -Mode extract -Only data_tgnb_v3,iq_cohort_8x200
  .\run.ps1 exp-check                              # recorded results of every experiment folder (seconds)
  .\run.ps1 exp-ablation -Print                    # every command of one experiment, nothing executed (exp-<folder name>)
#>
[CmdletBinding()]
param(
    [Parameter(Position = 0)] [string]$Target = 'list',
    [ValidateSet('', 'tgn-b', 'tgn-af', 'system-iq')] [string]$Profile = '',
    [ValidateSet('smoke', 'full')] [string]$Scale = 'full',
    [switch]$Smoke,
    [switch]$Full,
    [string]$Device = 'cuda',
    [string]$Out = '',
    [string]$Matlab = '',
    [string]$Vivado = '',
    [string]$Compiler = '',
    [ValidateSet('smoke', 'cohort')] [string]$Cases = 'smoke',
    [ValidateSet('', 'v3', 'v6', 'mixed')] [string]$Weights = '',
    [ValidateSet('', 'bd', 'prepare', 'synth', 'route')] [string]$Stage = '',
    [ValidateSet('smoke', 'reference', 'ce', 'ce-mcs3', 'per', 'paired')] [string]$Test = 'smoke',
    [string]$Bitstream = '',
    [string[]]$Tags = @(),       # comma lists such as -Tags a,b arrive as arrays in PowerShell
    [switch]$Board,
    [string[]]$Only = @(),
    [ValidateSet('list', 'verify', 'download', 'extract')] [string]$Mode = 'list',
    [string]$Local = '',
    [switch]$Isolated,
    [switch]$Strict,
    [switch]$Write,
    [switch]$Run,
    [switch]$Print,
    [switch]$Dry,
    [Parameter(ValueFromRemainingArguments = $true)] [string[]]$Rest
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
. (Join-Path $Root 'tools\resolve_tools.ps1')

# every option of run.ps1 starts with '-': a stray word would otherwise be passed on and silently ignored
if ($Rest -and $Rest.Count -gt 0 -and -not "$($Rest[0])".StartsWith('-')) {
    throw "unexpected argument '$($Rest[0])': options of run.ps1 start with '-' (e.g. -Profile tgn-af); options for the tool behind a target follow --"
}
# powershell -File binds '--name' to the run.ps1 parameter with that prefix (--bit would become -Bitstream)
if (-not $MyInvocation.Line) {
    $commandLine = [Environment]::GetCommandLineArgs()
    for ($i = 1; $i -lt $commandLine.Length - 2; $i++) {
        if ($commandLine[$i] -notmatch '^[-/]f(i|il|ile)?$' -or (Split-Path -Leaf $commandLine[$i + 1]) -ne 'run.ps1') { continue }
        foreach ($word in $commandLine[($i + 2)..($commandLine.Length - 1)]) {
            if ($word -match '^--([^=:\s]+)' -and $Matches[1] -notin $MyInvocation.MyCommand.Parameters.Keys) {
                throw ("$word cannot be passed through powershell -File: use .\run.ps1 in a PowerShell prompt (<target> ... -- $word ...) " +
                       "or python -B tools\repro.py <target> ... -- $word ...")
            }
        }
        break
    }
}

function Find-Python {
    $p = Resolve-RgbrnPython       # throws for a variable that names no file
    if ($p) { return @($p) }
    $launcher = Get-Command py -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($launcher) { return @($launcher.Source, '-3') }
    throw 'No Python found. Set $env:RGBRN_PYTHON to python.exe (3.11 or newer for the research targets; the dispatcher alone is written for 3.9) and retry.'
}

$python = @(Find-Python)   # @() keeps a single path an array (PowerShell unrolls one-element returns)
$script = Join-Path $Root 'tools\repro.py'

# repro.py runs in the repository root: a relative path option that exists from here is made absolute first
function ConvertTo-CallerPath([string]$Value, [string]$Type = 'Any') {
    $v = "$Value".Trim().Trim('"')
    if ($v -and (Test-Path -LiteralPath $v -PathType $Type -ErrorAction SilentlyContinue)) { return Get-RgbrnFullPath $v }
    return $Value
}
if ($Vivado)    { $Vivado = ConvertTo-CallerPath $Vivado }
if ($Matlab)    { $Matlab = ConvertTo-CallerPath $Matlab }
if ($Bitstream) { $Bitstream = ConvertTo-CallerPath $Bitstream }
if ($Local)     { $Local = ConvertTo-CallerPath $Local }
if ($Compiler)  { $Compiler = ConvertTo-CallerPath $Compiler 'Leaf' }      # a command name such as g++ stays as typed
$pyArgs = @()
if ($python.Count -gt 1) { $pyArgs += $python[1..($python.Count - 1)] }
$pyArgs += @('-B', $script, $Target)

if ($Profile)   { $pyArgs += @('--profile', $Profile) }
if ($Scale -ne 'full') { $pyArgs += @('--scale', $Scale) }
if ($Smoke)     { $pyArgs += '--smoke' }
if ($Full)      { $pyArgs += '--full' }
if ($Device -ne 'cuda') { $pyArgs += @('--device', $Device) }
if ($Out)       { $pyArgs += @('--out', $Out) }
if ($Matlab)    { $pyArgs += @('--matlab', $Matlab) }
if ($Vivado)    { $pyArgs += @('--vivado', $Vivado) }
if ($Compiler)  { $pyArgs += @('--compiler', $Compiler) }
if ($Cases -ne 'smoke') { $pyArgs += @('--cases', $Cases) }
if ($Weights)   { $pyArgs += @('--weights', $Weights) }
if ($Stage)     { $pyArgs += @('--stage', $Stage) }
if ($Test -ne 'smoke') { $pyArgs += @('--test', $Test) }
elseif ($Target -eq 'board') { $pyArgs += @('--test', 'smoke') }
if ($Bitstream) { $pyArgs += @('--bitstream', $Bitstream) }
if ($Tags)      { $pyArgs += @('--tags', ($Tags -join ',')) }
if ($Board)     { $pyArgs += '--board' }
if ($Only)      { $pyArgs += @('--only', ($Only -join ',')) }
if ($Mode -ne 'list') { $pyArgs += @('--mode', $Mode) }
if ($Local)     { $pyArgs += @('--local', $Local) }
if ($Isolated)  { $pyArgs += '--isolated' }
if ($Strict)    { $pyArgs += '--strict' }
if ($Write)     { $pyArgs += '--write' }
if ($Run)       { $pyArgs += '--run' }
if ($Print)     { $pyArgs += '--print' }
if ($Dry)       { $pyArgs += '--dry' }
if ($Rest -and $Rest.Count -gt 0) { $pyArgs += '--'; $pyArgs += $Rest }
# Windows PowerShell 5.1 quotes an argument with spaces but does not double a trailing backslash, which would then escape
# the closing quote and swallow the following arguments
$pyArgs = @($pyArgs | ForEach-Object { if ($_ -match '\s' -and $_.EndsWith('\')) { $_ -replace '(\\+)$', '$1$1' } else { $_ } })

# UTF-8 console output for the Python tools (they print ASCII, but child tools may not)
$env:PYTHONIOENCODING = 'utf-8'
# Many tools (unittest, Vivado wrappers) write progress to stderr; with redirection Windows PowerShell 5.1 would turn
# every such line into a terminating error under 'Stop'. The exit code of repro.py is what counts.
$ErrorActionPreference = 'Continue'
Push-Location -LiteralPath $Root
try {
    $global:LASTEXITCODE = $null
    & $python[0] @pyArgs
}
catch {
    Write-Host "run.ps1: $($python[0]) could not be started: $($_.Exception.Message)"
}
finally {
    Pop-Location
}
if ($null -eq $LASTEXITCODE) { exit 1 }      # the interpreter did not run
exit $LASTEXITCODE
