# NOTICE - licences, third-party components, data provenance and the bitstreams

Authors: Jixing Zhou and Xinming Huang (Worcester Polytechnic Institute).

> The authors' own code is released under **Apache-2.0** (`LICENSE`), the authors' data, recorded results
> and trained checkpoints under **CC-BY-4.0**; the openwifi-derived hardware tree stays under **AGPL-3.0**
> and the OpenOFDM-derived files under **Apache-2.0**.
> Copyright holder and year (institutional intellectual-property policy of the authors' university, funding
> conditions) are not decided by this file. No bitstream, netlist or checkpoint that contains AMD IP is shipped
> (section 4). Nothing here is legal advice.

## 1. Licence map of this repository

| Part | Where | Licence | Notes |
|---|---|---|---|
| Authors' own source code: model, training, dataset generators, evaluation, C++ reference, export, simulation drivers, FPGA scripts, board harness, power application (except the AMD driver files), analysis and paper-result scripts, channel-first CE RTL | `1_dataset_generation/`, `2_training/`, `3_simulation/` (except `cesim_min` third-party files), `4_fpga/`, `5_board/`, `6_experiments/`, `7_paper_results/` scripts, `tools/`, `hardware/openwifi-hw-cf2r2/channel_first/`, authors' files of `ip/openofdm_rx/` (marked by `SPDX-License-Identifier: Apache-2.0` or by a directory `NOTICE`) | **Apache-2.0** (`LICENSE`) | the full text is in `LICENSE` and `LICENSES/openofdm-Apache-2.0.txt` |
| Authors' data and results: channel banks, datasets, recorded result tables / JSON / CSV, board record streams, golden streams, trained checkpoints (including `6_experiments/lsdnn_baseline/recorded/checkpoints/`), weight (`.mem`) images and the C headers that hold weights (`ce_core_weights_s16mr_pc.h`, `receiver_checkpoint_weights.h`, `ce_core_params_fx.h`), also where these lie inside code folders of the row above, TikZ figure sources | `7_paper_results/data/`, `7_paper_results/diagrams/`, `2_training/checkpoints/`, `hardware/.../model/params_*`, `hardware/.../verilog/bnn_params/`, `3_simulation/rtl_cosim/openwifi-hw-cf2r2/channel_first/model/`, `5_board/*/` recorded data, `6_experiments/*/` recorded data, data release assets | **CC-BY-4.0** | attribution: cite the paper (`CITATION.cff`); the licence text is <https://creativecommons.org/licenses/by/4.0/legalcode> (not copied into the repository) |
| openwifi-hw receiver sources (AGPL-3.0) | `hardware/openwifi-hw-cf2r2/ip/openofdm_rx/verilog/` files that carry an openwifi header; the same files inside `3_simulation/system_per_cpp/cesim_min/ip/openofdm_rx/` | **AGPL-3.0** (`LICENSES/openwifi-AGPL-3.0.txt`) | per-file classification: `hardware/openwifi-hw-cf2r2/ip/openofdm_rx/NOTICE` |
| OpenOFDM-derived receiver sources | `hardware/openwifi-hw-cf2r2/ip/openofdm_rx/` files without an openwifi header, `LICENSE.txt` | **Apache-2.0** (`ip/openofdm_rx/LICENSE.txt`, `LICENSES/openofdm-Apache-2.0.txt`) | |
| Combined hardware work and any bitstream built from it | `hardware/`; bitstreams are not shipped (section 4) | **AGPL-3.0** when conveyed (section 3) | the authors' Apache-2.0 files are combined into the AGPL work |
| Third-party snippets inside the receiver tree | see section 2 | their own notices | the notices must stay with the files |
| AMD / Xilinx IP customisation inputs (`.xci`, `.coe`, `.mif` of the memory images) | `hardware/.../channel_first/ip/`, `ip/openofdm_rx/ip_repo/`, `cesim_min/ip/` | AMD terms for the IP; the customisation files are configuration inputs | section 4 |
| AMD embedded driver sources of the power application | `6_experiments/power/ps_app/src/iicps/` (I2C driver files; the rest of `ps_app` is the authors' own) | MIT (SPDX line and AMD / Xilinx copyright headers kept in the files; text: `LICENSES/MIT-AMD-iicps.txt`) | |

Files that carry their own licence header keep it; the header of a file always wins over this table.

## 2. Third-party components

| Component | Where | Licence / notice | Obligation |
|---|---|---|---|
| openwifi-hw (open-sdr/openwifi-hw), receiver and DMA sources | `hardware/.../ip/openofdm_rx/verilog/`, `cesim_min` copies | GNU AGPL-3.0; header lines name the upstream authors (`xianjun.jiao@imec.be`, `putaoshu@msn.com`) | keep headers; state changes (the modified files `openofdm_rx.v`, `dot11.v`, `dot11_tb.v`, `equalizer.v` carry a notice in line 1, see `ip/openofdm_rx/NOTICE`); offer the source of the combined work (section 3) |
| OpenOFDM (open-sdr/openofdm) | `ip/openofdm_rx/` | Apache-2.0 | keep `LICENSE.txt` and the change/origin notices, including the adapted noise-estimation instance in `chan_est.v` (`ip/openofdm_rx/NOTICE`) |
| `dpram.v` (sv-dpram, Kenneth Wilke 2023) | `ip/openofdm_rx/verilog/dpram.v` | ISC-style notice in the header (`kenneth.wilke@gmail.com`) | keep the notice |
| `crc32.v` (OutputLogic.com generator) | `ip/openofdm_rx/verilog/crc32.v` | notice in the header | the copyright statement must remain |
| `div_gen.v` (Vivado block-design wrapper) | `ip/openofdm_rx/ip_repo/div_gen_new/src/div_gen.v` | header "Copyright 1986-2018 Xilinx" | keep; regenerate from the `.xci` if preferred |
| AGPL-3.0 licence text | `LICENSES/openwifi-AGPL-3.0.txt` | contains the address `j@w1.fi` in the upstream text | unchanged |
| AMD Vivado / XSim 2025.2, Vitis 2025.2 | build and simulation tool, not distributed | AMD licence | the user's own installation |
| AMD IP: Viterbi decoder, FFT, complex multiplier, divider generator, block memory generator | `.xci` / `.coe` customisation inputs only | AMD licence; the Viterbi decoder needs a licence for any flow that synthesises or simulates the full receiver | see section 4 |
| AMD IP of the board test platform: JTAG-to-AXI master (`jtag_axi`), AXI DMA, SmartConnect, BRAM controllers, clocking wizard and others, instantiated by the block-design scripts | created by Tcl on the user's installation; no product shipped | AMD licence | see section 4 |
| MATLAB R2026a, WLAN Toolbox 26.1 (The MathWorks) | `.m` generators only; the products (waveforms, banks, datasets) are released as assets; no toolbox code is redistributed | commercial | the user's own licence for regeneration |
| TGn channel models | realised through `wlanTGnChannel`; no code copied | IEEE 802.11 task group n channel model definitions | cite |
| Published literature values (Table V of the paper) | `7_paper_results/data/literature_comparison.csv` | facts transcribed from the cited publications | cite the publications |
| PyTorch, NumPy, SciPy, Matplotlib, h5py, pandas, psutil; optional PyMuPDF | `requirements.txt` (installed by the user, not distributed) | each project's own licence (PyMuPDF: AGPL-3.0 or commercial, as its package metadata states) | none for this repository |
| Tectonic / LaTeX | optional, to compile TikZ diagrams | their own licences | not distributed |

Upstream e-mail addresses that appear in licence headers and licence texts (and are therefore allowed by
`tools/check_repo.py` and `tools/scrub_paths.py`): `xianjun.jiao@imec.be`, `putaoshu@msn.com`,
`kenneth.wilke@gmail.com`, `j@w1.fi`. They are the upstream authors' copyright notices, not contact data of
this repository.

## 3. Bitstreams and the AGPL-3.0 source

Bitstreams built from `hardware/openwifi-hw-cf2r2/` are object code of FPGA designs that contain the
openwifi-derived receiver (full designs) and AMD IP. **This repository and its releases do not distribute them**
(section 4). Whoever conveys such a bitstream, for example one rebuilt from this tree, must satisfy AGPL-3.0:
the corresponding source is this repository at the version used for the build - the RTL under `hardware/`, the
block-design and build scripts under `hardware/.../board_zcu102/build/`, the wrapper scripts under `4_fpga/` and the
six `.mem` weight images of the build (`channel_first/model/params_v3`, `params_mixed_af`) - and a user who interacts
with a modified version over a network must be offered its source (AGPL-3.0 section 13; the board harness runs no
network service). Conveying also requires that AMD's terms for the embedded IP permit it.

A rebuild produces a functionally equivalent but not byte-identical bitstream; the SHA-256 values in
`5_board/bitstreams/ASSETS.md` and `release/assets.json` identify the historical PS-free bitstreams. The PS-containing measurements identify their builds in
[the board evidence](5_board/ps/README.md).

## 4. AMD IP: what is not shipped

* The repository contains no AMD-generated libraries, implementation netlists, checkpoints, `.xsa`, functional-simulation
  models, bitstreams or generated IP simulation products. The `.xci` / `.coe` files are customisation inputs; users
  regenerate the products with their own licensed Vivado.
* One exception: the block-design wrapper `div_gen.v` (`ip/openofdm_rx/ip_repo/div_gen_new/src/`, in the hardware tree
  and in `cesim_min`), taken unchanged from the upstream receiver tree with its AMD copyright header; the build scripts
  reference it.
* No complete Vivado report or tool log is shipped; short report excerpts (test fixtures, timing records) and the
  experiments' own text records (some data release assets hold generation logs) are included. Captured Vivado `help`
  text is not shipped (`5_board/harness/api_help/` keeps the scripts that print it).
* The PS-containing V3 and mixed build hashes are tracked in the [routed evidence](4_fpga/evidence/ps_routed.json).
  Earlier PS-free bitstream hashes are in [the historical bitstream catalogue](5_board/bitstreams/ASSETS.md).
  Three historical archives have tier `withheld` in `release/assets.json`. These bitstreams include AMD IP
  such as the Viterbi decoder or JTAG-to-AXI master and are excluded from the release assets.
* The Viterbi functional-simulation model and `psu_init` sources (board configuration extracted from the ZCU102 hardware
  platform) are not shipped; the flows regenerate them on the user's installation.
* Generate the PS-containing replay bitstream and PS initialization locally: `.\run.ps1 build-board -Weights v3 -Run` (or
  `mixed`; Vivado 2025.2 and a Viterbi IP licence).

## 5. Authors' original files in the receiver tree

The authors' files under `ip/openofdm_rx/` (channel-first estimator adapter `ce_core_cf_adapter.sv`,
the `ce_*` files, `cosim_defs.v`, the board harness `ofdm_rx_dma_bridge.v`, the JTAG AXI helpers,
testbenches) carry `SPDX-License-Identifier: Apache-2.0` lines that were added for the release (comment lines only; the
integration checks ignore comments). They are instantiated inside AGPL-3.0 files and are conveyed with them as part of
the combined work.

## 6. No warranty, safety

All software and scripts are provided as is, without warranty (Apache-2.0 section 7-8, AGPL-3.0 sections 15-16).
Use a dedicated ZCU102 for live tests. The PS replay scripts initialise PS clocks and DDR, load IQ
buffers into DDR, and program the PL over JTAG. The power test also loads a bare-metal monitor on a
Cortex-A53 core. Save any running workload before operating the board. See the
[PS board guide](5_board/ps/README.md) for the live replay procedure.

## 7. Data provenance

* **Channels and waveforms** are synthetic: generated with the MATLAB generators of `1_dataset_generation/` (WLAN Toolbox
  `wlanTGnChannel` and 802.11n waveform functions) with recorded seeds; no measured over-the-air data and no third-party
  dataset is used.
* **Receiver-domain datasets** are computed from them in Python (channel filtering, noise, INT16 conversion, a NumPy replay
  of the receiver front end); `1_dataset_generation/reference_hashes.json` holds the digests of the paper datasets.
* **Trained checkpoints and weight images** result from the training code of this repository on those datasets (the warm
  start of the paper model comes from the authors' earlier training stages; `2_training/README.md`).
* **Simulation, implementation and board records** are outputs of the authors' own runs; where workstation paths, host
  names or cable serials appeared they were replaced by placeholders (`tools/scrub_paths.py`), numeric content unchanged.
  Per-number provenance: `docs/PAPER_MAP.md`, `7_paper_results/data/PROVENANCE.md`, `5_board/SOURCES.md` and the
  experiment READMEs.

## 8. Acknowledgement

The manuscript states: "This work was supported by The MathWorks, Inc." (`CITATION.cff` lists the authors).
