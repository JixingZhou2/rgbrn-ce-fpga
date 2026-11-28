# Design-space exploration of the channel-first engine

The sweep measures how PE count and feature-map banking affect isolated latency
and synthesis resources. [Experiment procedures and source records](../6_experiments/dse/README.md)

The six rows of Table IV (Sec. V-F) and its 8/1-bank note come from the eight current
configurations in `6_experiments/dse/results/results.csv`. Rebuild Table IV with
`python -B 7_paper_results/make_tables.py --only tab_dse`. The schedule plot
uses the corresponding records in `7_paper_results/data/`.

## The grid

Two physical engines (engine PE count `64+64`, deployed, or `32+32`) times four bank profiles (`b64` deployed, `b32`, `b16`, `b8`; the
profile sets the number of banks of the 15 feature maps, written `full/binary`: 64/4, 32/2, 16/1, 8/1). Eight configurations, tag
`pe<A>x<B>_b<N>`. Weights: the deployed V3 TGn-B checkpoint (`2_training/checkpoints/paper_model/model.pt`; MEMs `params_v3`).
Datapaths equal the PE count per engine times two lanes and two engines (256 for the deployed configuration and 128 for the 32+32 variants).

## Recorded latency (RTL simulation)

12 frames per run, isolated traffic, XSim, every run **bit-exact** against the C++ and the Python integer model (0 integer mismatches over 393,216 map
values, 1,536 H components and 36 scalars; worst frame NMSE against FP64 -36.36 dB; `dse_latency.csv`). Latency of a frame = `output_valid - frontend_launch`
of `latency.csv`, in cycles of the nominal 200 MHz CE clock (1 cycle = 5 ns); all frames of a run have the same latency.

| Configuration | Banks | Latency (cycles) | Latency (us at 200 MHz nominal) |
|---|---|---:|---:|
| `pe64x64_b64` (deployed) | 64/4 | 1,417 | 7.085 |
| `pe64x64_b32` | 32/2 | 2,105 | 10.525 |
| `pe64x64_b16` | 16/1 | 3,547 | 17.735 |
| `pe64x64_b8` | 8/1 | 6,403 | 32.015 |
| `pe32x32_b64` | 64/4 | 1,865 | 9.325 |
| `pe32x32_b32` | 32/2 | 2,119 | 10.595 |
| `pe32x32_b16` | 16/1 | 3,561 | 17.805 |
| `pe32x32_b8` | 8/1 | 6,417 | 32.085 |

At 64/4 banks, using 32 PEs per engine reduces LUTs from 185,093 to 144,106 and
DSP slices from 1,622 to 1,366. Isolated latency rises from 1,417 to 1,865 cycles.
The 32/2 profile halves map memory to 540 RAMB18. Its isolated latency is 2,105
cycles with 64 PEs per engine and 2,119 with 32 PEs per engine.

## Recorded implementation (out-of-context synthesis, 5 ns target, post-synthesis)

Source: `6_experiments/dse/results/results.csv`.

| Configuration | Status | CLB LUT | CLB FF | DSP48E2 | RAMB18 | WNS / WHS (ns) |
|---|---|---:|---:|---:|---:|---|
| `pe64x64_b64` (deployed) | COMPLETED (earlier V3 synthesis reused as baseline, 4 threads) | 185,093 | 176,072 | 1,622 | 1,080 | +1.417 / -0.047 |
| `pe64x64_b32` | COMPLETED (4 threads, 2,314 s job) | 191,203 | 189,413 | 1,622 | 540 | +1.417 / -0.047 |
| `pe64x64_b16` | COMPLETED (2 threads, 4,989 s job) | 193,017 | 194,645 | 1,622 | 270 | +1.417 / -0.047 |
| `pe32x32_b64` | COMPLETED (2 threads, 4,642 s job) | 144,106 | 159,624 | 1,366 | 1,080 | +1.417 / -0.047 |
| `pe64x64_b8`, `pe32x32_b32`, `pe32x32_b16`, `pe32x32_b8` | `LATENCY_ONLY` (simulated, not synthesised) | - | - | - | - | - |

The sweep reports resource counts and unrouted timing at the 5-ns constraint.
Table IV marks simulation-only configurations as RTL latency only. The complete
receiver's routed timing and board evidence are documented separately in the
[FPGA build guide](../4_fpga/README.md).

## Reproduce

```powershell
.\run.ps1 exp-dse                   # offline check of the recorded numbers (34 checks)
.\run.ps1 dse-sim -Print            # print the eight verify.py commands (RTL latency sweep)
.\run.ps1 dse-sim -Run              # run them (Vivado/XSim 2025.2; resumable)
.\run.ps1 dse-synth -Tags "pe64x64_b16,pe32x32_b64" -Run     # one OOC synthesis lane (recorded jobs: 2,314–4,989 s each), then collect.py
python -B 6_experiments/dse/collect.py                       # writes work/dse/results (git-ignored); the tracked results/ folder is refused
```

`collect.py` reads the run directories (`RGBRN_DSE_SIM`, `RGBRN_DSE_SYNTH`, `RGBRN_DSE_BASELINE`, `RGBRN_DSE_JOBS` override the defaults) and extracts numbers only; Vivado
reports and logs embed host and path strings and are never tracked. A new sweep is compared with the record through
`python -B 6_experiments/dse/claim_numbers.py --results work/dse/results`; the refresh of the paper data bundle is described in `7_paper_results/README.md`.
The recorded archive also preserves the predecessor run. The current sweep and its checker use the eight rows listed above.

## Boundaries

* Latency is isolated (12 frames, no overlap); saturated-traffic runs of the configurations were not made, so no steady-state interval is claimed for them.
* The latency is calculated from RTL cycles at the nominal clock. The deployed receiver has separate [PS replay records](../5_board/ps/README.md).
* The weights are fixed at synthesis: each configuration is a separate synthesis, and timing of a configuration other than the deployed one is not claimed beyond the post-synthesis slack above.
