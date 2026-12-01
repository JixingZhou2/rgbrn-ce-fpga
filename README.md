# FPGA-Based Wi-Fi Channel Estimation with a Reliability-Gated Binary Residual Network

RG-BRN is a reliability-gated binary residual network for IEEE 802.11 channel estimation. This repository integrates it into an openwifi receiver on the ZCU102, using a channel-first FPGA engine and baseband replay from the processing system's DDR memory.

**Paper** · [arXiv:2611.38734](https://arxiv.org/abs/2611.38734)

[![Figure 1. RG-BRN and its integration into the openwifi receiver on the ZCU102](docs/assets/fig01_overview.png)](7_paper_results/figures/fig01_overview.pdf)

## Quick verification

From the repository root, use Python 3.11 or newer. These commands verify the source tree, regenerate tables and data plots, and check the recorded board data on a CPU.

```sh
python -B verify_manifest.py --strict
python -m pip install -r 7_paper_results/requirements.txt
python -B 7_paper_results/reproduce_all.py --isolated --strict
python -B 5_board/ps/verify_evidence.py
```

Install Tectonic and add `--diagrams` to `reproduce_all.py` to regenerate the architecture diagrams as well. [Figure and table guide](7_paper_results/README.md)

## Reproduction workflow

For training or evaluation, install the [full Python dependencies](requirements.txt). Use the release datasets and included checkpoints to start at evaluation. Follow the stage guides to regenerate the inputs, train weights, or rebuild and test the receiver.

| Stage | What to do | Guide |
|---|---|---|
| Datasets | Extract the receiver-domain datasets from the release or generate them using MATLAB and WLAN Toolbox. | [Dataset generation](1_dataset_generation/README.md) · [Release assets](release/ASSETS.md) |
| Training | Fine-tune RG-BRN on the generated or extracted datasets using PyTorch and a CUDA GPU. | [Training](2_training/README.md) |
| Evaluation and simulation | Evaluate a checkpoint, export FPGA parameters for custom weights, and run the C++ or RTL checks. | [Simulation and parameter export](3_simulation/README.md) |
| FPGA | Generate and build the ZCU102 receiver project with Vivado 2025.2 and a Viterbi IP licence. | [FPGA build](4_fpga/README.md) |
| Board | Replay baseband IQ on a ZCU102 over JTAG using the locally built receiver. | [Board replay](5_board/ps/README.md) |
| Experiments and figures | Run the experiment checks and regenerate tables and figures from the recorded data. | [Experiment index](6_experiments/README.md) · [Figures and tables](7_paper_results/README.md) |

For checkpoint evaluation from a GitHub clone, download and extract the TGn-B dataset. In the offline release bundle, run the extraction command with `--local ../release_assets`.

```sh
python -B tools/fetch_assets.py --download --only data_tgnb_v3
python -B tools/fetch_assets.py --extract --only data_tgnb_v3
```

The stage guides list dependencies and output paths. [Command-line tools and environment variables](tools/README.md)
