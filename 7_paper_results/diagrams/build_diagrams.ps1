<#
.SYNOPSIS
  Compile the TikZ diagrams of the paper (Figs. 1, 2, 3 and 4) with Tectonic.

.DESCRIPTION
  Sources (this folder): fig01_overview.tex, fig02_network.tex, fig03_dataflow.tex, fig05_relpath.tex.  Each is a standalone-class
  LaTeX file that reads figcommon.tex (palette, type scale, node and edge styles).

  Engine: the Tectonic executable named by the environment variable TECTONIC (the file, or the folder that contains it), otherwise
  'tectonic' on PATH.  Without Tectonic the script prints how to get it and exits with code 2.

  Output: <Out>\<name>.pdf and <Out>\<name>.log.  The default <Out> is 7_paper_results\figures_out (git-ignored; the same folder
  make_figures.py uses).  Nothing is written next to the sources and the compiled PDFs are not tracked.

  The first Tectonic run downloads the TeX support files it needs into its own cache.  -OnlyCached forbids every download (the
  build then fails when the cache is incomplete).

.PARAMETER Only
  Base name or prefix of one diagram, e.g. fig01_overview or fig01.  Default: all four.

.PARAMETER Out
  Output directory (created when missing).  Relative paths are taken from the current directory.

.PARAMETER OnlyCached
  Pass --only-cached to Tectonic (no network access).

.PARAMETER Preview
  Also write <Out>\preview\<name>.png at 220 dpi with render_pdf.py (needs Python with PyMuPDF: $env:RGBRN_PYTHON, $env:CF_PYTHON,
  $env:HWAXI_PYTHON, else python on PATH).  A failed preview counts as a failed diagram.

.EXAMPLE
  .\7_paper_results\diagrams\build_diagrams.ps1
  .\7_paper_results\diagrams\build_diagrams.ps1 -Only fig01_overview -Out work\diagrams -OnlyCached

.NOTES
  Exit code: 0 = every selected diagram was built, 1..n = number of failed diagrams, 2 = no Tectonic or no matching source.
  make_figures.py --diagrams does the same from Python (same engine lookup, same output folder, a PASS / WARN / SKIP line per diagram).
#>
param(
    [string]$Only = '',
    [string]$Out = '',
    [switch]$OnlyCached,
    [switch]$Preview
)
$ErrorActionPreference = 'Continue'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$root = Split-Path -Parent $here                                  # 7_paper_results
. (Join-Path (Split-Path -Parent $root) 'tools\resolve_tools.ps1')
if (-not $Out) { $Out = Join-Path $root 'figures_out' }
else { $Out = Get-RgbrnFullPath $Out }

function Find-Tectonic {
    # a full path: Tectonic is started from this folder, so a relative TECTONIC is resolved here
    $t = $env:TECTONIC
    if ($t) {
        $t = $t.Trim().Trim('"')
        if (Test-Path -LiteralPath $t -PathType Container) {
            foreach ($n in 'tectonic.exe', 'tectonic') {
                $c = Join-Path $t $n
                if (Test-Path -LiteralPath $c -PathType Leaf) { return (Resolve-Path -LiteralPath $c).ProviderPath }
            }
        }
        elseif (Test-Path -LiteralPath $t -PathType Leaf) { return (Resolve-Path -LiteralPath $t).ProviderPath }
        Write-Host "TECTONIC is set to '$t' but no Tectonic executable was found there; looking on PATH."
    }
    $c = Get-Command tectonic -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($c) { return $c.Source }
    return $null
}

$engine = Find-Tectonic
if (-not $engine) {
    Write-Host @'
Tectonic was not found, so the diagrams were not built.
  1. Get Tectonic (one executable, https://tectonic-typesetting.github.io/) and either put it on PATH or point to it:
       PowerShell:  $env:TECTONIC = '<folder>\tectonic.exe'
       bash / zsh:  export TECTONIC=/path/to/tectonic
  2. Run this script again.  The first run lets Tectonic fetch its TeX support files into its cache; -OnlyCached forbids that.
The sources are plain standalone-class LaTeX files that read figcommon.tex with \input, so xelatex or pdflatex of a TeX Live
installation, run inside this folder, should compile them as well (only Tectonic 0.17.0 was tested).
'@
    exit 2
}

$files = Get-ChildItem -Path $here -Filter 'fig*.tex' | Where-Object { $_.Name -match '^fig\d\d_' } | Sort-Object Name
if ($Only) { $files = $files | Where-Object { $_.BaseName -like "$Only*" } }
if (-not $files) { Write-Host "no diagram source matches '$Only'"; exit 2 }
New-Item -ItemType Directory -Force -Path $Out | Out-Null

$extra = @()
if ($OnlyCached) { $extra += '--only-cached' }
$failed = 0
foreach ($f in $files) {
    Write-Host "== $($f.Name)  ($engine)"
    Push-Location $here
    try {
        $global:LASTEXITCODE = $null
        & $engine --keep-logs @extra --outdir $Out $f.Name
        $code = $LASTEXITCODE
    }
    finally { Pop-Location }
    $pdf = Join-Path $Out ($f.BaseName + '.pdf')
    if ($code -ne 0 -or -not (Test-Path -LiteralPath $pdf)) {
        Write-Host "FAIL  $($f.BaseName)  (Tectonic exit code $code; log: $(Join-Path $Out ($f.BaseName + '.log')))"
        $failed++
        continue
    }
    Write-Host "ok    $($f.BaseName)  $pdf"
    if ($Preview) {
        $png = Join-Path $Out ('preview\' + $f.BaseName + '.png')
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $png) | Out-Null
        $global:LASTEXITCODE = $null
        try {
            $py = Resolve-RgbrnPython
            if (-not $py) { throw (Get-RgbrnNoPythonMessage) }
            & $py -B -W ignore (Join-Path $here 'render_pdf.py') $pdf $png 220
        }
        catch { Write-Host $_.Exception.Message }
        if ($LASTEXITCODE -ne 0) {
            Write-Host "FAIL  $($f.BaseName)  preview not written (exit code $LASTEXITCODE): $png"
            $failed++
        }
    }
}
exit $failed
