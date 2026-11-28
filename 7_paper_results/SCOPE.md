# Scope of the paper-results checks

State of 2026-11-27. `reproduce_all.py` passes; nothing below blocks it.

## After a change of the manuscript

The entries, figures and tables follow the revised manuscript of 2026-11-27. After a later change: replace `plots/`, `diagrams/` and
`tables/expected/` when the manuscript's own copies change, add or edit entries of `paper_numbers.json`, run
`check_numbers.py --write-sums` after a change under `data/`, then `reproduce_all.py`.

## Numbers the manuscript prints that no tracked file backs

Listed in `paper_numbers.json` (`not_backed`) and printed by `check_numbers.py`:

* the values that Sec. II takes from other publications (52 channel coefficients, about 3 dB of mean-square error at 5 dB, a 2-bit equalizer):
  no transcription is tracked;
* the procedure parameters (95 % level, the PER interval (0.1, 0.9), 50 % PER, the 99th percentile, 10^6 resamples): parameters of the
  statistics, not results.

## Values backed by a transcription, a document or source text

* `data/rtl_facts.json` records the 412 / 261-cycle phases and the device capacities. The Fig. 5 script checks both phases against the cycle traces. The `tracked_backing` fields identify the sources.
* `data/latency_constants.json`: the receiver-slot cycles 849 / 1,775 (also recorded per packet of the RTL system simulation in
  `data/rtl_equalizer_reads.csv`) are recorded constants with their source line.
* `data/literature_comparison.csv`: the literature rows of Table V and the bit widths of prior hardware.
* The 80 epochs of the first training stage are read from `2_training/README.md`, because that parent run is not shipped.
* Structure facts of Secs. III-V (network, engine and replay parameters) are read from the model and RTL sources by pattern; they follow the
  sources, not a build report.

## Wording against data

`wording_notes` of `paper_numbers.json` records how wordings were turned into comparisons. Among them: the bounds "by at least 9 dB at 40 dB"
and "by at least 5.5 dB" zero-shot on A-F of the two dense networks are checked as lower bounds for both of them (recorded gaps 9.03 / 9.20 dB
and 5.54 / 5.59 dB); "bit-exact" for the saturated 12- and 16-frame runs of Sec. V-C is checked as zero mismatches of the independent integer
model plus the recorded C++ flag, for runs that used the deployed weights.

## Not covered

* Linux, macOS, Python 3.9-3.11 at run time, other matplotlib versions and TeX engines other than Tectonic 0.17.0 were not run.
* A first Tectonic run that downloads its support files was not exercised here (`--only-cached` was used).
* The raw chains behind the data files (Vivado, MATLAB, GPU training, board) are the business of the other folders and are not re-run by this one.
