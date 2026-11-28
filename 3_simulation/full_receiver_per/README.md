# Full-receiver channel-first RTL PER (TGn-B)

This part closes a specific gap in the other simulation flows: the paper's
MCS3/MCS7 PER curves are **C++ double-precision behavioural** full-PHY results,
not RTL results.  Here the **actual receiver datapath** is simulated in Vivado
XSim and PER/BER are measured from its records:

* 100 MHz openofdm receiver chain (20 MS/s playback) from
  `hardware/openwifi-hw-cf2r2/ip/openofdm_rx`, with the six legacy CE modules
  replaced by
* the 200 MHz channel-first cf2r2 CE accelerator and its CF adapter
  (`hardware/openwifi-hw-cf2r2/channel_first/rtl` plus
  `.../ip/openofdm_rx/verilog/ce_core_cf_adapter.sv`),
* the six fixed-point MEM images exported from a trained checkpoint
  (default: the bundled V3 TGn-B checkpoint), and
* the C++ DPI model compiled only as a CE numerical reference.

The flow builds a private Vivado project from the shipped RTL and IP
customizations (only `.xci` files are shipped; the simulation products are
regenerated in the run directory), elaborates the testbench, runs one XSim
process per retained packet batch, and computes PER/BER with the retained paper
metric code (`system_error_metrics.py`).

## Data policy: code and one batch in Git, the cohort as a release asset

The packet-level TGn-B IQ/truth cohort of the paper (160 batches of 10 packets) is too large for Git and is the
release asset `iq_cohort_8x200` (extract to `5_board/per_campaign/iq_cohort`).  One retained 10-packet batch is
included under `smoke/` so that the flow can be executed end to end immediately (it is the MCS7 20 dB stage-01
batch 0 of the retained paper campaign assets; stimulus SHA-256 `d09555b3...`).  The 16 batches of the paper's RTL
campaign (batches b000 and b001 of each of the 8 SNR points) are listed in `cases/cases_cohort16.json`; its relative
paths address the extracted asset.  The campaign entry point accepts any cases JSON in the documented format, so a newly
generated set works as well.  Raw simulation outputs (`work/full_receiver_per/...`) are git-ignored.

## 1. Requirements

| requirement | details |
|---|---|
| OS | Windows (the generated Vivado/XSim batch launchers use `cmd.exe`); not tested on Linux |
| Vivado / XSim | AMD Vivado **2025.2** including the bundled MinGW `xsc` DPI compiler |
| Python | 3.11+ with `numpy` and `torch`; packaging used 3.12.14 / NumPy 2.5.2 / PyTorch 2.14.0 |
| AMD Viterbi IP licence | the openofdm receiver contains `viterbi_v7_0`; the flow regenerates its functional simulation model locally with `write_verilog -mode funcsim`.  No AMD-generated model is redistributed in this repository.  This is the same IP-licence requirement as the full ZCU102 board flow in `4_fpga/` |
| Disk | the measured single-worker smoke run used about 440 MB (private project, DPI library, simulator snapshot and one worker); plan about 1 GB and add one snapshot copy per extra worker |
| Path | keep the checkout and `--out` paths short (Vivado/Windows limits); no `)` (the flow refuses it, the Vivado 2025.2 launchers fail there); the preparation steps were run in a path with spaces (2026-11-26), the case simulation was not |

Vivado is taken from `--vivado`, else `VIVADO` / `CF_VIVADO` / `HWAXI_VIVADO`
(for example `$env:CF_VIVADO = '<Vivado>'`) or `vivado` on `PATH`.
`--checkpoint` defaults to
`2_training/checkpoints/paper_model/model.pt` (the bundled V3 copy).

## 2. Smoke run (included data, about 22 min measured)

From the repository root:

```powershell
$env:CF_VIVADO = 'C:\Xilinx\Vivado\2025.2\Vivado'
python -B 3_simulation/full_receiver_per/run_rtl_per.py --out work/full_receiver_per/smoke --workers 1
```

```bash
export CF_VIVADO=/path/to/Vivado/2025.2/Vivado
python -B 3_simulation/full_receiver_per/run_rtl_per.py --out work/full_receiver_per/smoke --workers 1
```

The default `--cases` is `smoke/cases_smoke.json` (one retained MCS7
20 dB batch of 10 packets).  Expected sequence and markers:

1. checkpoint export into six `bnn_*.mem` files;
2. Viterbi functional simulation model generation (about 2-5 min; skipped when
   `--viterbi-funcsim` is supplied);
3. Vivado batch project creation and generated XSim scripts
   (`RECV-SIM-SCRIPTS-PASS` in `work/.../vivado_sim_project.log`);
4. C++ DPI compile, `xvlog`/`xvhdl`/`xelab` (about 2-4 min);
5. case simulation (measured 929 s for the 10-packet smoke batch) and
   `RRP-PASS` at the end.  The full measured end-to-end smoke run is 22.2 min;
   see `VALIDATION.md`.

If a licensed Viterbi model was already generated once, pass it to skip step 2:

```powershell
python -B 3_simulation/full_receiver_per/run_rtl_per.py --out work/full_receiver_per/smoke --workers 1 --viterbi-funcsim <viterbi_v7_0_funcsim.v>
```

## 3. Campaign over the paper's SNR points

`run_rtl_per.py` takes any cases JSON: one case = one retained 10-packet
batch (`stimulus.txt` + `packet_manifest.json`), and each batch is one XSim
process.  For a multi-SNR campaign, generate a cases file that lists each
batch you want; the paper campaign used MCS3 at 9/10/11/13 dB and MCS7 at
18/20/22/25 dB, 2-20 batches per point.  A case entry is:

```json
{
  "name": "m7_snr20_b000",
  "packet_manifest": "stage01_tgn_b_mcs7_snr20_b000/packet_manifest.json",
  "stimulus": "stage01_tgn_b_mcs7_snr20_b000/stimulus.txt",
  "stimulus_sha256": "d095...",
  "manifest_sha256": "e32f...",
  "snr_db": 20.0,
  "tb": {"verbose_dumps": 0}
}
```

Relative paths resolve against the cases JSON directory.  `snr_db` must agree
with the manifest, and the stimulus/manifest SHA256 fields are optional but
recommended (the loader verifies them).  Batches are independent processes, so
`--workers N` shortens wall-clock time at the cost of RAM and one private
snapshot copy per worker.  Run each output directory once; interrupted
campaigns can be restarted with a new `--out` and a cases file listing the
remaining batches.

Measured reference (development workspace, 6 parallel workers, 8 points x 20
packets): 16 batches, 160 packets, **1.47 h wall / 7.75 core-hours**.  The
campaign log and tables reported 8 SNR points with PER values from 0 % to
100 % and 94.4 % packet-level agreement with the C++ behavioural campaign on
the identical transmissions.  The cohort stimuli are the release asset `iq_cohort_8x200`; the recorded RTL
outcomes are in `5_board/per_campaign/rtl_reference/`.

## 4. Measuring PER/BER

Every case writes a 64-bit testbench record stream (`model_records.txt`);
`rtl_per_metrics.py` converts it to the four logs expected by the retained
paper metric code and evaluates the packet slots of the manifest:

* a packet is a success only with a uniquely matched header, the exact PSDU and
  a passing FCS; missed detections count as packet errors;
* the PER denominator is every transmitted slot, not only received packets;
* payload BER is conditional on payload bits that can be uniquely indexed from
  the received PSDU (missing bits are never imputed as zero errors);
* per-SNR results carry two-sided Wilson 95 % intervals.

Output files inside `--out`:

| path | content |
|---|---|
| `summary.json` | status, checkpoint/parameter hashes, cases, worker count, tables |
| `rtl_per_by_snr.csv` / `.json` | counts, PER, Wilson interval, BER/coverage per MCS/SNR |
| `rtl_per_by_case.csv` | per-batch counts and simulation seconds |
| `rtl_packet_outcomes.csv` | per-packet outcomes used for C++ pairing |
| `cases/<name>/` | private stimulus/manifest, record stream, logs, `ber_per.json` |
| `source/`, `model/`, `dpi/`, `p/` | private RTL/parameters/DPI/Vivado project snapshot |

## 5. Comparison with the C++ behavioural campaign (optional)

If the corresponding C++ per-packet CSV is available (the paper campaign wrote
`reports/cumulative200/per_packet.csv` with a `method` column), pair the
same transmissions:

```powershell
python -B 3_simulation/full_receiver_per/compare_to_cpp.py --rtl-out work/full_receiver_per/smoke --cpp-csv 3_simulation/full_receiver_per/smoke/cpp_per_packet_smoke.csv
```

Outputs `rtl_vs_cpp_by_snr.csv` and `rtl_vs_cpp_paired.json` (RTL/C++
PER, paired delta, packet agreement, discordant counts, exact McNemar p).
`--method` selects the C++ method (default `binary_cpp` = TGn-B V3
behavioural).  A figure can be drawn with:

```powershell
python -B 3_simulation/full_receiver_per/plot_per.py --campaign work/full_receiver_per/smoke --cpp-csv 3_simulation/full_receiver_per/smoke/cpp_per_packet_smoke.csv --out work/full_receiver_per/smoke/per.png
```

## 6. Why the flow is set up this way

* **Same RTL as the implemented design.** The cf2r2 RTL and the receiver
  integration are the sources shipped under `hardware/`; the flow does not
  re-implement the receiver or the accelerator.
* **Only IP customizations are shipped.** The flow reads the `.xci` files and
  regenerates the vendor simulation products inside the private run directory
  (same approach as `rtl_cosim`).
* **No AMD-generated model is redistributed.** The Viterbi functional
  simulation model is generated by the user's licensed Vivado.
* **Testbench record path.** A small observational probe is injected into the
  private `dot11_tb.v` snapshot only; the shipped testbench is not modified.
  It records the same events as the design's DMA record path, so no receiver
  signal is driven.
* **Metrics are the retained paper code.** `system_error_metrics.py` is the
  same module used for the C++ campaigns; it never estimates missing bits.

## 7. Scope and limitations

* **Behavioural XSim simulation, not a board measurement.** There is no RF
  chain, no bitstream and no on-board BER/PER (the board PER is in `5_board/`).  The paper's board bitstream is
  built with the V3 weights; this flow simulates the same receiver integration with the V3 checkpoint and does not
  re-synthesise anything.
* The receiver is played **continuously**, without a forced per-packet reset.
  The C++ paper campaign used isolated packet trials; the paired comparison
  quantifies the residual effect on identical transmissions.
* Trial count is the number of batches you supply.  More batches narrow the
  Wilson intervals but take proportionally longer.
* `--viterbi-funcsim`/generation needs the AMD Viterbi IP licence.  Without
  it, project generation stops at the Viterbi IP.
* The flow is validated with Vivado 2025.2 on Windows; other versions are not
  claimed.
* A completed campaign is a simulation result, not a hardware acceptance:
  timing/area/power claims stay with `4_fpga/` and the hardware tree.

See `VALIDATION.md` for the commands actually executed while packaging this
part and their measured outputs.
