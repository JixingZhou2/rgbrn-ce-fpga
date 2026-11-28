# Reproducibility notes

This note records the identities, environments and claim boundaries behind the repository. Commands are in the root
[`README.md`](../README.md) and in each part's README; executed-command logs are in `VALIDATION.md` inside the parts;
the map from every table, figure and number of the paper to its data and command is [`PAPER_MAP.md`](PAPER_MAP.md).

## Checkpoint and weight identities

| Item | File | SHA-256 | Role |
|---|---|---|---|
| V3 scientific checkpoint (TGn-B) | source: `results/receiver_tgnb_v3_20261008/model/best.pt` of the research workspace (not shipped) | `b329c62f521a059c60065477a66b6192636bebc4d69c220471132438f74876ca` | original model of the paper's NMSE, PER and board results |
| V3 portable copy | `2_training/checkpoints/paper_model/model.pt` | `3d531722c673fdcee005939ca73ead7fc7253a497bf6a6f0500e2db1ad52a83d` | exact-tensor copy (249 tensors unchanged); used by `3_simulation/` and the RTL parameter export |
| Warm start | `2_training/checkpoints/warm_start/model.pt` | `6c91310c5af6acf434a83524fdea26310331134b43e45275a1b16c15bb6ed763` | initialisation of the 40-epoch fine-tune |
| TGn A-F control arm | `2_training/checkpoints/tgn_af/b_only_control/best.pt` | `d41039f53481bd0e43cf8198d373eab1b5cf882df6ccce52299f4f982ac3793b` | same recipe on TGn-B data; tensors identical to the paper model |
| TGn A-F mixed arm | `2_training/checkpoints/tgn_af/mixed_af/best.pt` | `11c5b841163fe8793057a991a4578dea3d90e178fe7edc35fbb00f5c89f9b627` (original serialisation `127248e1db40...`) | mixed A-F weights |
| V3 RTL parameters | `hardware/openwifi-hw-cf2r2/channel_first/model/params_v3/` | six files, hashes in its `README.md` | V3 weights for the final PS-containing build |
| Mixed-weight RTL parameters | `.../model/params_mixed_af/` | six files, hashes in its `README.md` | mixed weights for the final PS-containing build |
| v6 RTL parameters | `.../ip/openofdm_rx/verilog/bnn_params/` and `.../model/params_v6/` | see the READMEs there | default of the in-tree flows and of the earlier recorded `r1` board build |

Portable file hashes differ from the original serialisations because workstation paths and unrelated metadata were removed; `provenance.json` records both
hashes and states that the stored tensors are unchanged.

The final TGn-B, board CSI, paired PER and power results use V3. The other side of the paired
A-F board experiment uses the mixed weights. v6 is retained for the older standalone-core and r1 flows.
The selected weights are compile-time constants, so each weight set has its own synthesis and route.

## Environments recorded

| Item | Value |
|---|---|
| Host | Windows 11, Intel i7-12700K (12 cores / 20 threads), 31.7 GB RAM, NVIDIA Quadro RTX 8000 (48 GB) |
| Python | 3.12.14 (conda-forge); NumPy 2.5.2, SciPy 1.18.1, PyTorch 2.14.0+cu130 (CUDA runtime 13.0), Matplotlib 3.11.1, h5py 3.16.0, pandas 3.0.5 (`requirements-tested.txt`) |
| MATLAB | R2026a Update 5 (`26.1.0.3346908`), WLAN Toolbox 26.1 |
| C++ | Vivado-bundled MinGW GCC 6.2.0 |
| Vivado / XSim | 2025.2 (SW build 6299465), part `xczu9eg-ffvb1156-2-e` (ZCU102), board files `xilinx.com:zcu102:part0:3.4` |
| Shell | Windows PowerShell 5.1 (the wrappers avoid `&&`, `?:` and other PowerShell 7 syntax; earlier packaging runs used PowerShell 7) |
| AMD IP licence | Viterbi IP under a `Hardware_Evaluation` key on the packaging host; enough for the functional-simulation model of the full-receiver flows. Under which licence the recorded bitstreams were built is not recorded (see `NOTICE.md`, section 4) |

Other versions are not claimed to be equivalent. The recorded paper training used CUDA; CPU training is supported but is not bit-identical. Regenerated datasets and banks are
compared through array digests (`1_dataset_generation/dataset_tools.py`, `reference_hashes.json`), not file hashes, because the metadata of a generated file carries the paths of the machine that produced it.

## Final PS-containing board verification

The routed V3 design closed at +0.029 ns setup and +0.006 ns hold slack. The routed mixed design
closed at +0.022 ns setup and +0.010 ns hold slack. Both use a 200 MHz estimator clock and a 100 MHz
receiver clock. Timing and utilization records are in the [FPGA build guide](../4_fpga/README.md).

The [PS board guide](../5_board/ps/README.md) describes the replays and links the recorded data.
The offline verifier compares the complete board and RTL CSI streams, checks paired outcomes and Wilson
intervals, reaggregates the power logger samples, and reproduces the A-F paired channel-bootstrap interval.
The 2.6686 W average is from five monitored PL rails over the replay window (0.2532% packet-streaming duty).
The DDR/DMA replay uses synthetic waveforms and the stored records establish the digital receiver and estimator
results for the published cohort.

A rebuild requires Vivado 2025.2, ZCU102 board files and the Viterbi IP licence. It regenerates the bitstream
and PS setup script locally. The routed slack may vary. Inspect the new timing report before a live replay.
Earlier PS-free records remain available in the [historical board notes](BOARD_TEST.md).

## Paper figures and tables

The [paper map](PAPER_MAP.md) links each printed item to its source and regeneration command.
The [result bundle](../7_paper_results/README.md) includes its own table, figure and numerical checks.
The dataset releases and the board-IQ asset are indexed in the [release catalogue](../release/ASSETS.md).

## Scope of other experiments

The trained checkpoint and six MEM files identify each evaluated weight set. CPU, GPU, numerical-library and
compiler changes may change the last digits of regenerated values. The Table II trained controls vary the
last training stage. The frozen-weight gate diagnostics and constant phase rotations test separate effects.
See the [experiment index](../6_experiments/README.md) for experiment-specific protocols.

The DSE differentiates RTL cycle counts from synthesis results and reports each available scope explicitly.
Implementation figures refer to the specified routed design or to an out-of-context synthesis, as identified
in the table. Live replay requires the actual ZCU102 hardware. The distributed offline checks run without it.
