# plots/ - the data plots of the paper

One script per plot, one shared style module. Run them through `../make_figures.py` (it checks the inputs, sets the output folder, compares the page size with the
manuscript's PDF and prints PASS / FAIL); a script can also be run on its own.

| script | paper | id (PDF name) | data files read (`../data/`) |
|---|---|---|---|
| `plot_fig04_schedule.py` | Fig. 5, two-phase schedule from RTL traces and isolated latency at 32+32 and 64+64 PEs (64/4 banks) | `fig04_schedule` | `fig04_iso_pipeline_overlap.csv`, `fig04_iso_latency.csv`, `fig04_sat_pipeline_overlap.csv`, `fig04_sat_latency.csv`, `fig04_latency_breakdown.csv`, `dse_results.csv` |
| `plot_fig06_nmse.py` | Fig. 6, NMSE against SNR, RG-BRN advantage, common-phase stress | `fig06_nmse` | `nmse_by_snr.csv`, `nmse_by_snr_practical_baselines.csv`, `ablation_phase_stress.csv` |
| `plot_fig07_per.py` | Fig. 7, PER on TGn-B, MCS3 and MCS7 (broken SNR axis) | `fig07_per` | `per_cpp_methods.csv`, `per_tgnb_mcs3_200_system.csv`, `per_tgnb_mcs7_200_system.csv`, `per_board.csv` |
| `plot_fig09_af.py` | Fig. 8, macro NMSE on TGn A-F and board packet errors per profile (file name keeps the number 09) | `fig09_af` | `af_macro_by_profile.csv`, `board_af2_pooled_overall.csv`, `board_af2_pooled_by_profile_mcs.csv` |
| `plot_supp_dse.py` | **not in the paper**: design space, latency against map memory | `supp_dse` | `dse_latency.csv`, `dse_results.csv`, `latency_constants.json` |
| `figstyle.py` | shared style (palette = `../diagrams/figcommon.tex`, sizes, series, `save`) | - | - |

Figures 1, 2, 3 and 4 are TikZ diagrams in `../diagrams/`. The data files are described in `../data/DATA_INDEX.md`, their origin in `../data/PROVENANCE.md`.

```powershell
python -B 7_paper_results/make_figures.py --only fig06                         # one figure; default output 7_paper_results/figures_out/ (git-ignored)
python -B 7_paper_results/plots/plot_fig06_nmse.py                             # the script alone; RGBRN_FIG_DIR=<dir> chooses the output folder
python -B 7_paper_results/make_figures.py --supplementary --out work/figs      # also the plot that is not in the paper
```

Needs `numpy`, `pandas` and `matplotlib` (`../requirements.txt`). Every plot is a vector PDF at print size (3.5 in column or 7.16 in text width) plus a 220-dpi preview PNG in `preview/`.
Fonts: Times New Roman when installed, else STIX (bundled with matplotlib), else DejaVu Serif. Reference rendering: Windows 11, Python 3.12.14, numpy 2.5.2, pandas 3.0.5, matplotlib 3.11.1.

## Contract of a plot script

1. `from figstyle import *` and nothing else for layout: the figure size comes from `new_fig(...)` or an explicit `figsize`, no `bbox_inches="tight"`, so the page size is fixed by the script.
2. Input data only from `DATA_DIR` of `figstyle.py` (= `../data`, located relative to the file): never from the figure folder, never an absolute path, never a file outside the repository.
3. Output only through `save(fig, "<id>")`, which writes `<FIG_DIR>/<id>.pdf` and `<FIG_DIR>/preview/<id>.png`; `FIG_DIR` is `$RGBRN_FIG_DIR` or `../figures_out`.
4. The script asserts the numbers it prints (and the consistency of its inputs) against the data, so a changed data file stops the figure instead of redrawing it silently, and it exits with code 0 otherwise.
5. New data files go to `../data/` with a row in `DATA_INDEX.md` and `PROVENANCE.md` and a line in `SHA256SUMS.txt` (`python -B 7_paper_results/tools/check_numbers.py --write-sums`); the id and its input list go to `FIGURES` in `../make_figures.py`.
