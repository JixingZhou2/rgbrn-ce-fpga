# Figure guide: how the figures of the paper are drawn and built

Eight figures of the paper are generated here. Four are TikZ diagrams (this folder), four are data plots (`../plots/`, data in `../data/`).
Both kinds follow one style so that they look like one family. The mapping of every figure to its sources and data files is the table in
section "Figures" of [`../README.md`](../README.md); `python -B 7_paper_results/make_figures.py --list` prints the same
mapping together with the page size of every PDF.

## 1. Build

```powershell
python -B 7_paper_results/make_figures.py                  # the four data plots (Figs. 5, 6, 7, 8)  -> 7_paper_results/figures_out/
python -B 7_paper_results/make_figures.py --diagrams       # plus the four diagrams (Figs. 1, 2, 3, 4); needs Tectonic
.\7_paper_results\diagrams\build_diagrams.ps1              # only the diagrams; -Only fig01_overview, -Out DIR, -OnlyCached, -Preview
```

* Output goes to `7_paper_results/figures_out/` (git-ignored; `--out DIR` / `-Out DIR` change it). Compiled PDFs and previews are never tracked and
  nothing is written next to the sources.
* Diagrams are compiled with [Tectonic](https://tectonic-typesetting.github.io/) (`$env:TECTONIC` names the executable, or `tectonic` is on `PATH`).
  The first run lets Tectonic download its TeX support files into its cache; `-OnlyCached` / `--only-cached` forbids every download.
  Without Tectonic the script prints how to get it. Each source is a `standalone`-class file that reads `figcommon.tex` with `\input`.
* `make_figures.py` prints PASS / WARN / FAIL / SKIP per figure. A plot passes when its script exits 0 (the scripts assert the numbers they print) and the
  PDF has the page size of the PDF that the manuscript includes; a diagram passes when Tectonic succeeds. The page size of a TikZ diagram depends on the TeX
  engine and package versions, so a deviation of more than 1.5 pt is reported as WARN.
* Previews (`-Preview`, `render_pdf.py`) need PyMuPDF; the plots write `preview/<id>.png` themselves.

## 2. Venue constraints

* IEEE Transactions on Circuits and Systems I (Regular Paper), IEEEtran two-column format. Single column = **3.5 in (8.9 cm)**, double column =
  **7.16 in (18.2 cm)**; a figure is placed at 1:1 scale, so the drawn size is the printed size.
* Text >= 6 pt at final size (7 pt for ordinary labels), line widths >= 0.35 pt. Figures stay readable in grayscale: colour never carries meaning alone
  (labels, line style, hatching or marker shape say the same).
* No title inside the artwork (captions are written in the paper); panel labels "(a)", "(b)" are allowed.
* Vector PDF. Fonts are Times-like: TikZ `mathptmx`; matplotlib Times New Roman, falling back to STIX, embedded (`pdf.fonttype = 42`).
* No large text blocks and no text-only tables inside a figure. Block labels, short annotations and call-outs (also with numbers), legends (also with
  values), axis labels and formula labels next to the element they describe are fine; a text box of three or more lines, or a grid of text cells, belongs
  in the paper body or in a table.

## 3. Style system

Diagrams `\input{figcommon}` (file `figcommon.tex` in this folder) and keep figure-local styles inside their own file.

| purpose | colour | TikZ colour, tint, node style |
|---|---|---|
| text, outlines | `#1F2A37` | `cInk` |
| compute / proposed network / binary datapath | `#2457A6` | `cBlue`, `tBlue`, `blk`, `blkS` |
| memory / storage | `#15867B` | `cTeal`, `tTeal`, `mem` |
| control / scheduling | `#D98A1D` | `cAmber`, `tAmber`, `ctl` |
| deadline / emphasis / alert | `#1F2A37` | `cRed`, `tRed`, `alert` |
| real-valued layers / reference | `#6B4C9A` | `cPurple`, `tPurple`, `ref` |
| neutral blocks (receiver, host, baseline) | `#6F7782` | `cGrey`, `tGrey`, `neu` |

Type scale: `\fL` 7 pt (labels), `\fA` 6.2 pt (annotations), `\fT` 8 pt (titles), `\fS` 5.6 pt (tiny tags). Edge styles: `flow` (black), `flowB` / `flowT` /
`flowR` (blue / teal / ink), `dsh` (dashed), `thin`, `line`; zones: `zone` + `zonefill`; `tag` and `ttl` for small tags and titles.

Plots import `figstyle.py` (`from figstyle import *`; `SINGLE`, `DOUBLE`, `new_fig`, `style`, `panel_label`, `callout`, `save`, `DATA_DIR`, `FIG_DIR`). The palette is the
one above. Series: RG-BRN `#2457A6`, circle, solid (mixture weights: diamond, dashed); openwifi estimator `#D98A1D`, open square; LS `#6F7782`, open triangle;
covariance-fitted LMMSE `#6B4C9A`, open down-triangle; board measurement `#15867B`, diamond with error bars. Markers 3-4 pt, lines 1.0 pt, thin light grid, frameless
legend placed off the data.

## 4. Content rules

* Numbers in a figure come from the data bundle (`../data/`), from the trace files the plot reads, or from the paper; they are never rounded to look nicer.
  Units are always given (cycles, MHz, dB, KiB).
* Notation: estimate `H^`; observations `y1`, `y2` (the two L-LTF symbols, 64 bins, 52 active); LS observations `H1`, `H2`; base `(H1+H2)/2`; boundary maps
  `M0`-`M7`; residual blocks `B0`-`B6`; gate `g`; reliability proxy `q`; method **RG-BRN** (reliability-gated binary residual network); architecture **channel-first
  engine**; the receiver's own estimator is the **openwifi estimator** (its L-LTF smoothing stage in the NMSE figures).
* A figure makes its point without the caption: every block is labelled, widths and depths are given where they matter, clock domains are marked, and the one
  thing the reader should notice is marked (colour, hatching or a short call-out). Mechanism and evidence are drawn; nothing is drawn as an apology.
* Facts the diagrams must show correctly: the gate `g` acts only at the end (`g` times the base enters the head input, `1-g` scales the head output); the 14 binary
  convolutions never see the SNR; stem and head are real-valued (head input 66 channels = 64 + 2); one identity shortcut spans both binary convolutions of a block;
  "channel-first" means that one BRAM address returns all 64 channels of one bin (a column); the two spatial lanes are the even and the odd FFT bins.
