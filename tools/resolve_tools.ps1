# resolve_tools.ps1 - tool lookup and native-call helpers shared by the PowerShell scripts of this repository.
# Dot-source it:  . (Join-Path <repository root> 'tools\resolve_tools.ps1')
#
#   Vivado  the explicit option (-Vivado) first, then $env:VIVADO, $env:CF_VIVADO, $env:HWAXI_VIVADO, then vivado on PATH.
#           A value may be vivado.bat (or vivado), the install directory (...\2025.2\Vivado) or its bin folder.  An option
#           value that does not resolve is an error; a variable that is set but does not resolve is reported and skipped.
#           (tools\repo_root.py follows the same order.)
#   Python  $env:RGBRN_PYTHON, $env:CF_PYTHON, $env:HWAXI_PYTHON (a set variable must name a file), then python / python3
#           on PATH.  The Microsoft Store alias below WindowsApps is skipped.
# Nothing in this file starts a tool, except Assert-RgbrnPythonVersion, which asks the interpreter for its version.

function Get-RgbrnFullPath([string]$Path) {
    # relative paths are taken from the PowerShell location ([IO.Path]::GetFullPath would use the process directory)
    return $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Path)
}

function Test-RgbrnInside([string]$Path, [string]$Tree) {
    $full = [IO.Path]::GetFullPath($Path).TrimEnd('\', '/')
    $root = [IO.Path]::GetFullPath($Tree).TrimEnd('\', '/')
    return $full.StartsWith($root + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)
}

function Find-RgbrnVivadoLauncher([string]$Value) {
    # '' when the value names neither a launcher file nor a folder that holds one (also for a missing drive)
    $v = "$Value".Trim().Trim('"')
    if (-not $v) { return '' }
    try {
        if (-not [IO.Path]::IsPathRooted($v)) { $v = Get-RgbrnFullPath $v }
        if (Test-Path -LiteralPath $v -PathType Leaf) {
            if ((Split-Path -Leaf $v) -notin 'vivado.bat', 'vivado', 'vivado.exe') { return '' }
            # a Windows install holds vivado.bat next to the shell script bin\vivado (and vivado.exe below bin\unwrapped)
            $bat = Join-Path (Split-Path -Parent (Resolve-Path -LiteralPath $v).ProviderPath) 'vivado.bat'
            if (Test-Path -LiteralPath $bat -PathType Leaf) { return $bat }
            return (Resolve-Path -LiteralPath $v).ProviderPath
        }
        $folders = @([IO.Path]::Combine($v, 'bin'))
        if ((Split-Path -Leaf $v.TrimEnd('\', '/')) -eq 'bin') { $folders += $v }
        foreach ($folder in $folders) {
            foreach ($name in 'vivado.bat', 'vivado') {
                $p = [IO.Path]::Combine($folder, $name)
                if (Test-Path -LiteralPath $p -PathType Leaf) { return (Resolve-Path -LiteralPath $p).ProviderPath }
            }
        }
    }
    catch { return '' }
    return ''
}

function Resolve-RgbrnVivado([string]$Explicit = '', [string]$Option = '-Vivado') {
    # the vivado launcher to start, or '' when nothing is configured and none is on PATH
    if ($Explicit) {
        $p = Find-RgbrnVivadoLauncher $Explicit
        if (-not $p) {
            throw "Vivado executable not found: $Explicit ($Option takes vivado.bat, the install directory ...\2025.2\Vivado or its bin folder)"
        }
        return $p
    }
    foreach ($name in 'VIVADO', 'CF_VIVADO', 'HWAXI_VIVADO') {
        $v = [Environment]::GetEnvironmentVariable($name)
        if (-not $v) { continue }
        $p = Find-RgbrnVivadoLauncher $v
        if ($p) { return $p }
        Write-Warning "$name is set to '$v', which is neither a Vivado launcher nor an install directory; it is ignored"
    }
    foreach ($name in 'vivado.bat', 'vivado') {
        $c = Get-Command $name -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($c) { return $c.Source }
    }
    return ''
}

function Get-RgbrnVivadoRoot([string]$Launcher) {
    # install directory (the folder above bin\vivado.bat), for tools that take the directory instead of the launcher
    $bin = Split-Path -Parent $Launcher
    if ((Split-Path -Leaf $bin) -ne 'bin') {
        throw "The Vivado install directory cannot be derived from $Launcher (expected <install directory>\bin\vivado.bat)"
    }
    return (Split-Path -Parent $bin)
}

function Find-RgbrnOnPath([string]$Name) {
    # first application of this name on PATH that is not a Microsoft Store alias
    $found = @(Get-Command $Name -CommandType Application -All -ErrorAction SilentlyContinue |
               Where-Object { $_.Source -notmatch '\\WindowsApps\\' })
    if ($found.Count) { return $found[0].Source }
    return ''
}

function Resolve-RgbrnPython([string]$Explicit = '', [string]$Option = '-Python') {
    # the interpreter, or '' when no variable is set and PATH holds none
    if ($Explicit) {
        $v = $Explicit.Trim().Trim('"')
        if (Test-Path -LiteralPath $v -PathType Leaf) { return (Resolve-Path -LiteralPath $v).ProviderPath }
        $p = Find-RgbrnOnPath $v
        if ($p) { return $p }
        throw "$Option does not name a Python interpreter: $Explicit"
    }
    foreach ($name in 'RGBRN_PYTHON', 'CF_PYTHON', 'HWAXI_PYTHON') {
        $v = [Environment]::GetEnvironmentVariable($name)
        if ($v) { $v = $v.Trim().Trim('"') }
        if (-not $v) { continue }
        if (-not (Test-Path -LiteralPath $v -PathType Leaf)) { throw "$name does not point at a file: $v" }
        return (Resolve-Path -LiteralPath $v).ProviderPath
    }
    foreach ($name in 'python', 'python3') {
        $p = Find-RgbrnOnPath $name
        if ($p) { return $p }
    }
    return ''
}

function Get-RgbrnNoPythonMessage {
    return ('No Python found. Set $env:RGBRN_PYTHON (or $env:CF_PYTHON) to python.exe of a Python 3.11+ installation, ' +
            'e.g. $env:RGBRN_PYTHON = ''C:\Python312\python.exe''; the Microsoft Store alias below WindowsApps is skipped.')
}

function Assert-RgbrnPythonVersion([string]$Python, [int]$Minimum = 311) {
    $ErrorActionPreference = 'Continue'      # a warning on stderr must not abort the check
    $global:LASTEXITCODE = $null
    $answer = $null
    try { $answer = & $Python -c "import sys; print(sys.version_info[0] * 100 + sys.version_info[1])" }
    catch { $answer = $null }
    $number = "$($answer | Select-Object -Last 1)".Trim()
    if ($LASTEXITCODE -ne 0 -or $number -notmatch '^\d{3,4}$') { throw "Python could not be run: $Python" }
    if ([int]$number -lt $Minimum) {
        throw ('Python {0}.{1} or newer is required, found {2}.{3}: {4}' -f
               [math]::Floor($Minimum / 100), ($Minimum % 100), [math]::Floor([int]$number / 100), ([int]$number % 100), $Python)
    }
}

function ConvertTo-RgbrnBatchArg([string]$Value) {
    # vivado.bat re-reads its command line with cmd.exe rules: an unquoted comma, semicolon or '=' splits an argument.
    # Windows PowerShell quotes an argument only when it holds white space.
    if ($Value -match '\s') { return ($Value -replace '(\\+)$', '$1$1') }
    if ($Value -match '[,;=&^()<>|]') { return '"' + ($Value -replace '(\\+)$', '$1$1') + '"' }
    return $Value
}

function ConvertTo-RgbrnLine($Item) {
    # one line of '2>&1' output as plain text (stderr lines arrive as error records)
    if ($Item -is [System.Management.Automation.ErrorRecord]) { return $Item.Exception.Message }
    return "$Item"
}

function Test-RgbrnMarker([string]$Text, [string]$Marker) {
    # a marker counts only at the start of a line, in this spelling, as the Tcl scripts print it ('MARKER: ...' or
    # '== MARKER: ...').  Echoed Tcl source ('#   puts "MARKER: ..."') and messages that merely quote it do not count.
    return [bool]($Text -cmatch ('(?m)^(?:== )?' + [regex]::Escape($Marker) + ':'))
}

function Assert-RgbrnVivadoFolder([string]$Folder) {
    # setupEnv.bat of Vivado 2025.2 expands %cd% inside an 'if (...)' block: a ')' in the working folder ends the block
    # and every Vivado launcher stops with '... was unexpected at this time'
    if ($Folder.Contains(')')) {
        throw "Vivado 2025.2 cannot run below a folder whose name contains ')': move the repository to a path without parentheses ($Folder)"
    }
}

function Test-RgbrnCfBuild([string]$BuildDir, [string]$Stage) {
    # true when a channel_first build.tcl run in $BuildDir reached at least the stage $Stage (prepare, synth, route)
    if ($Stage -eq 'prepare') { return (Test-Path -LiteralPath (Join-Path $BuildDir 'build_config.json') -PathType Leaf) }
    $file = Join-Path $BuildDir 'build_result.json'
    if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { return $false }
    try { $result = Get-Content -LiteralPath $file -Raw | ConvertFrom-Json } catch { return $false }
    return ($result.status -eq 'COMPLETED' -and ($result.stage -eq $Stage -or ($Stage -eq 'synth' -and $result.stage -eq 'route')))
}
