# Resource scope: which LUT / DSP number belongs to which scope (E6 system share, E13 scope table)

> This folder records the earlier PS-free test platform. See the [PS board evidence](../../5_board/ps/README.md) for the final manuscript.

Paper claim supported: every resource figure of the paper is stated with its **scope** and **metric**, and the channel-first CE engine is quantified
inside the routed system. Two small analyses over recorded implementation numbers:

**E6 - CE share of the routed system** (`e6_ce_share.json` / `.csv`, produced from the hierarchical utilisation report of the routed PS-free V3 build `jtf3`):

| subtree | share of system LUT | share of FF | share of DSP |
|---|---|---|---|
| receiver `dot11_i` | 92.59 % | 92.32 % | 100.00 % |
| CE core (`u_core`) | 83.64 % | 81.61 % | 93.70 % |
| CE stream (`u_stream`) | 83.38 % | 81.41 % | 93.70 % |

The system is 217,928 CLB LUT (CE core: 182,280) (`e6_ce_share.json`, `shares_pct_of_system`).

**E13 - one scope per row** (`e13_scope.csv` / `.md` / `.json`): CLB LUTs, CLB registers and DSP48E2 for every build, with the metric named. The DSP span 1,622 / 1,731 / 1,940 is explained by scope:
1,622 = CE core alone (out-of-context synthesis), 1,731 = whole system with V3 weights (`g3`, `jtf3`), 1,940 = legacy build `r1` (different weights and flow). "LUT primitives" (235,767) are
not comparable with "CLB LUTs" (185,093) and are never mixed in a column.

| stage | CLB LUT | CLB FF | DSP48E2 | RAMB18 / RAMB36 | WNS / WHS (ns) |
|---|---|---|---|---|---|
| OOC core, V3 weights (synth) | 185,093 | 176,072 (FF primitives) | 1,622 | 1,080 / 0 | setup +1.417 / hold -0.047 |
| OOC core, mixed A-F weights (synth) | 184,912 | 176,195 | 1,639 | 1,080 / 0 | n/a |
| system routed `r1` (legacy weights, PS) | 201,688 | 203,101 | 1,940 | 1,087 / 12 | +0.015 / +0.010 |
| system routed `g3` (V3, PS) | 208,402 | 210,068 | 1,731 | 1,087 / 12 | +0.029 / +0.006 |
| system routed `jtf3` (V3, PS-free board platform) | 217,928 | 218,881 | 1,731 | 1,087 / 146 | +0.096 / +0.010 |

(all values from `e13_scope.csv`).

## Where the manuscript uses these rows (Table III, Sec. VI-D)

| Manuscript figure | From | Value |
|---|---|---|
| estimator share of the XCZU9EG (CE core with its clock-crossing adapter, `u_core`) | 182,280 of 274,080 LUTs; 1,622 of 2,520 DSP48E2 (device capacity: `7_paper_results/data/rtl_facts.json`, `device_xczu9eg`) | 66.5 % of the LUTs, 64.4 % of the DSP slices |
| platform share of the device | 217,928 LUTs, 1,731 DSP48E2 | 79.5 %, 68.7 % |
| the two engines inside the accelerator (`e6_ce_share.csv`, rows `g_engine[0/1].u_engine`, `u_accelerator`) | 74,183 + 71,907 = 146,090 of 178,995 LUTs; 256 + 256 DSP48E2 | 81.6 % of the accelerator LUTs, 512 DSP slices |
| frontend and backend (rows `u_front`, `u_back`) | 343 + 767 DSP48E2 | 1,110 DSP slices |

The statement on the RAMB18 share of the eight 24-bit boundary maps (94.8 %) is recomputed by `7_paper_results/` (`paper_numbers.json`, `hw.maps_ramb18_pct`).

| File | Purpose |
|---|---|
| `e6_hier_util.tcl` | Vivado batch script: hierarchical utilisation of a routed checkpoint (`-tclargs <system_wrapper_routed.dcp> <out dir>`); the checkpoint is produced by `4_fpga/rebuild_board_psfree.ps1` and not distributed |
| `parse_e6_share.py` | parses that report (`--report`) or recomputes the shares from the tracked rows (`--from-csv`) |
| `make_e13_scope.py` | builds the scope table from `../tgn_af/eval/hw_synth/comparison.json` and `inputs/` |
| `inputs/` | `fpga_implementation.csv` (routed numbers of `r1`/`g3`/`jtf3`), `p0_1_v3_synth_build_result.json` (OOC V3 synthesis record) |

Reproduce (no Vivado; outputs go to `work/resource_scope/`, the recomputed files equal the tracked ones - checked in the packaging session):

```powershell
python -B 6_experiments/resource_scope/make_e13_scope.py       # e13_scope.csv / .md identical to the tracked ones
python -B 6_experiments/resource_scope/parse_e6_share.py --from-csv
```