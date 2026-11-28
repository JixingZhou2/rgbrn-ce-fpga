# Validation record - full_receiver_per/

Commands executed while packaging this flow, with timings, key outputs and the
items that were not verified.  Run directories and large outputs live under the
git-ignored `work/` tree and are not shipped.

The included smoke input is the retained MCS7 20 dB stage-01 batch 0 of the
paper campaign assets (original stimulus SHA-256
`d09555b32a3be28e388a00b39fa132a05708f92b8e3803df462c22480434cc21`; the
shipped packet manifest has only the two host-path metadata fields replaced by
portable names, packet data unchanged).

Environment: Windows 11 / PowerShell 7; Python 3.12.14; NumPy 2.5.2;
PyTorch 2.14.0+cu130; AMD Vivado/XSim 2025.2 (SW build 6299465), part
xczu9eg-ffvb1156-2-e; checkpoint `2_training/checkpoints/paper_model/model.pt`
(portable V3 copy, SHA-256
`3d531722c673fdcee005939ca73ead7fc7253a497bf6a6f0500e2db1ad52a83d`).

## 1. Entry points and imports

| Command | Exit | Output |
|---|---|---|
| `python -B 3_simulation/full_receiver_per/run_rtl_per.py --help` | 0 | usage text |
| `python -B 3_simulation/full_receiver_per/compare_to_cpp.py --help` | 0 | usage text |
| `python -B 3_simulation/full_receiver_per/plot_per.py --help` | 0 | usage text |
| `import run_rtl_per, rtl_per_metrics, compare_to_cpp, plot_per` from the part directory | 0 | imports OK |

## 2. Viterbi functional simulation model generation

The openofdm receiver needs a `viterbi_v7_0` simulation model.  The flow
regenerates an AMD functional simulation model locally from the shipped
`hardware/openwifi-hw-cf2r2/ip/openofdm_rx/ip_repo/viterbi/viterbi_v7_0.xci`
(Vivado batch: `read_ip`, `synth_ip`, `open_checkpoint`, then
`write_verilog -mode funcsim`).  No AMD-generated model is shipped.

Executed on the packaging host (AMD Viterbi evaluation licence): exit 0 after
about 4 min; generated `viterbi_v7_0_funcsim.v`, 4,186,331 bytes, containing
`module viterbi_v7_0`.  The smoke run below reused this file via
`--viterbi-funcsim`.  The source tree was not modified (the generated
DCP/netlists stay in the private run directory).

## 3. Full smoke campaign (shipped batch, end to end)

```powershell
$env:CF_VIVADO = '<Vivado>'
python -B 3_simulation/full_receiver_per/run_rtl_per.py --viterbi-funcsim <generated model> --out work/full_receiver_per/smoke3 --workers 1
```

Exit code **0**, total wall clock **22.2 min** (started 03:57:26, finished
04:19:37 local).  Stages from the run's `commands.json` and console log:

| Stage | Result |
|---|---|
| checkpoint export | PASS (six MEM images; `parameter_word_sha256` equal to the development-workspace V3 RTL run, e.g. `bnn_weights 746b8e56...`, `bnn_affine 709018c4...`) |
| private RTL snapshot + patches | PASS (receiver and channel-first sources copied, probe injected, `CE_PARAM_DIR` and `SAMPLE_FILE` rebound) |
| Vivado batch project + IP simulation targets | PASS, 145.4 s |
| C++ DPI compile/link (`xsc`) | PASS, 3.1 s / 3.0 s |
| `xvlog` / `xvhdl` | PASS, 4.8 s / 2.8 s |
| `xelab` | PASS, 239.2 s (`Built simulation snapshot dot11_tb_behav`) |
| XSim case `m7_snr20_b000` | PASS, 929.2 s |

Case evidence (`summary.json` `status = PASS`, `failed_cases = 0`):

```text
simulate.log : TB-FULL-DONE reason=EOF input_samples=16200 flush_samples=300 iq_count=16500 received_fcs=10
cf_rx_xcheck : CF-RX-PARAM-PASS words=7576 ; 10 CF-RX-PASS rows, done_cycle=1775
rtl_per_by_snr.csv : tgn_b, mcs 7, 20 dB, batches 1, trials 10, errors 3,
                     PER 30.0 % (Wilson 95 %: 10.8-60.3 %),
                     payload BER 7.17 %, coverage 100 %
```

The measured 3/10 packet errors and the identical signal/CE record stream match
the development-workspace V3 campaign for the same retained batch, which is the
expected determinism of the same RTL and the same input.

Paired comparison against the bundled C++ rows for these 10 transmissions
(output of `compare_to_cpp.py`):

```text
mcs 7, SNR 20 dB, N=10, RTL PER 30.0 %, C++ PER 20.0 %, delta +10.0 pp,
packet agreement 90.0 %, RTL-only error 1, C++-only error 0, McNemar p = 1.000
```

`plot_per.py` drew the PER figure from the same tables (exit 0).  The run
directory used 440 MB on disk (private project + DPI + snapshot + one worker).

## 4. Not verified during packaging

1. The full paper campaign over all SNR points / batches: the packet-level
   TGn-B IQ/truth cohort is not shipped (only one retained 10-packet batch is
   included), so only this single smoke batch was simulated here.
2. Any board measurement, bitstream or V3 re-synthesis; the flow is behavioural
   XSim simulation of the same RTL.
3. The generation of the Viterbi functional simulation model under a fresh or
   different AMD licence state; it succeeded on the packaging host's evaluation
   licence, but it is licence-dependent.
4. A Linux host (the generated launchers use `cmd.exe`) and Vivado versions
   other than 2025.2.
5. Multi-worker parallel campaigns (the run above used `--workers 1`); the
   parallel scheduling path is exercised by the same worker code but was not
   measured here.
6. Full campaign runtimes: the development-workspace reference (8 SNR points,
   160 packets, 6 workers) took 1.47 h wall / 7.75 core-hours; that campaign is
   not part of the packaged smoke validation; its cohort is the release asset
   `iq_cohort_8x200` (cases: `cases/cases_cohort16.json`) and was not re-run here.

## 5. Re-running the smoke check

```powershell
$env:CF_VIVADO = '<Vivado>'
python -B 3_simulation/full_receiver_per/run_rtl_per.py --out work/full_receiver_per/smoke --workers 1
python -B 3_simulation/full_receiver_per/compare_to_cpp.py --rtl-out work/full_receiver_per/smoke --cpp-csv 3_simulation/full_receiver_per/smoke/cpp_per_packet_smoke.csv
```

Expected markers: `VITERBI-FUNCSIM-PASS` (first run only),
`RECV-SIM-SCRIPTS-PASS`, `RRP-PASS`, `status = PASS`, and PER 30 % (3/10)
on the bundled batch with 90 % packet agreement against the C++ smoke rows.
