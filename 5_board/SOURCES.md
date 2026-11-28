# Sources of the files in `5_board/`

The paper's PS board evidence and portable scripts are indexed separately in [`ps/SOURCES.csv`](ps/SOURCES.csv). The inventory below documents the optional earlier PS-free platform.

Every file below `5_board/` came from one of three places: the **research workspace** (original
experiment directories, read-only), the **sanitized base package** that this repository started from
(the harness files that had already been cleaned of machine-specific strings), or it was **written for
this repository** (READMEs, `.gitignore`, `tcl_check.py`, `bitstreams/ASSETS.md`, this file).

[`SOURCES.csv`](SOURCES.csv) lists, for each of 143 files of this directory (three of which are not shipped, first row below): the original
file (workspace-relative path; the workspace itself is not shipped), the SHA-256 of the original bytes,
the SHA-256 of the shipped bytes, and a status.

| Status | Files | Meaning |
|---|---:|---|
| not shipped (Vivado help text) | 3 | captured `help` output of Vivado (AMD documentation text), not distributed; the scripts that regenerate it are `harness/api_help/*.tcl` |
| identical | 70 | shipped bytes equal the original (data, record streams and record probes, stimuli, most CSV files) |
| modified (scrubbed and/or adapted) | 65 | shipped bytes differ: workstation paths, the user and host names and the JTAG cable serial were removed by `tools/scrub_paths.py`; stimulus, bitstream and case paths were rewritten to repository-relative paths; scripts were adapted to the repository layout (`<repo>/work` for run products, `$RGBRN_JTAG_SERIAL` instead of a fixed cable serial, release-asset lookups) |
| new | 5 | written for this repository |

Reading guide.

* The recorded JSON/JSONL/CSV files contain digests of the original bytes of the files they name (for
  example `cases_p0_2_per_200.json` inside `summary.json`). Where such a named file was modified, compare
  with `original_sha256` of that file in `SOURCES.csv`, not with the shipped hash. Digests of data files that are
  shipped unchanged (stimuli, record streams, `new_lts.txt`, `model_records.txt`, golden streams) match directly.
* The modified recorded files differ from their originals only in path strings: research-workspace paths
  became `<WS>/...` placeholders or repository-relative paths, absolute paths of the original workstation
  were replaced as described in `tools/README.md`. Numerical content is unchanged (the board-free
  re-computations of `compare_board_per.py`, `run_ce_checks.py` and `make_ce_all_cases.py` reproduce the
  recorded numbers).
* Files that are not tracked (bitstreams: not distributed; IQ cohort: release asset) are listed in
  `bitstreams/ASSETS.md` and `per_campaign/README.md`.
