# PS-based ZCU102 board reproduction

This directory contains the PS-based measurements used in the manuscript. The receiver reads baseband IQ from PS DDR through AXI DMA at 20 Msps. The host reads the event records back from PS DDR through XSDB. The optional older PS-free test platform is documented in [the parent directory](../README.md).

## Audit the released measurements

From the repository root, run these commands with Python 3.11 or newer. The evidence check uses NumPy for the channel-cluster bootstrap. Harness tests use Tcl through Python's `tkinter` and return 77 if Tcl/Tk is unavailable.

```powershell
python -B 5_board/ps/verify_evidence.py
python -B 5_board/ps/test_harness.py
```

These checks use the data in this directory. The IQ release asset and hardware are needed for a fresh replay.

| Measurement | Released evidence |
|---|---|
| TGn-B CSI, 7,680 words and six complete streams identical to RTL | `evidence/tgn_b_csi/` |
| TGn-B PER, 619 errors in 1,600 packets, 8 of 8 points inside C++ Wilson intervals, and 160 of 160 paired flags matching RTL | `evidence/tgn_b_per/` |
| Five PL rail sums, 2.96 W configured idle, 2.67 W during the replay and 2.62 W after replay | `evidence/power/` |
| A–F paired main test, 24 points, 2,207 to 1,909 errors over 4,800 packets per weight set | `evidence/af/` |
| Mixture CSI, 3,840 words and three complete streams identical to RTL | `evidence/mixed_csi/` |
| Mixture routing, matching PS configuration and clocks, and verified parameter binding | `evidence/build/` |

For FCS-only runs, `fcs_records.bin` concatenates the original binary dumps. `fcs_records_index.csv` gives each case's offset, byte length and SHA-256. CSI has individual binary and hexadecimal record files. The `rtl_reference/` folders contain the corresponding RTL samples and event streams. The power data include the binary DDR log and the host-time phase marks. `SOURCES.csv` binds each public evidence file and recipe to its original workspace-relative source or records how it was assembled. Original hashes in a recorded result describe the original bytes. The `published_sha256` column checks the shipped bytes after path scrubbing.

## Prepare local replay

Download the `ps_board_iq` release asset and extract it under `work/ps_iq`. Its 928 payloads are divided into `tgnb`, `afS` and `afM`. Each little-endian word is one IQ sample with signed I in the upper 16 bits and signed Q in the lower 16 bits. The archive includes `SHA256SUMS`. The preparation command independently checks the SHA-256 and sample count in every job against the extracted payload.

Rebuild the two PS designs with `4_fpga/rebuild_board.ps1` or its shell equivalent. Follow the PS AXI path-test build instructions in `4_fpga` for the separate minimal responder. Vivado 2025.2 and the relevant AMD IP license are required for the full receiver. The rebuilds produce the local `system_wrapper.bit`, `psu_init.tcl`, and timing/weight binding evidence. Use the verified local SHA-256 values below. The hashes reported under `evidence/build/` identify the measured bitstreams.

Set these variables in the shell that will launch the scripts.

| Variable | Value |
|---|---|
| `VIVADO` | Vivado 2025.2 installation directory containing `bin/xsdb` or `bin/xsdb.bat`. You may pass `--xsdb` with the local launcher path. |
| `RGBRN_JTAG_SERIAL` | The cable serial for the intended board. Required for live use. |
| `RGBRN_PS_V3_BIT` and `RGBRN_PS_V3_SHA` | V3 TGn-B `artifacts/system_wrapper.bit` and its accepted SHA-256. |
| `RGBRN_PS_MIXED_BIT` and `RGBRN_PS_MIXED_SHA` | Mixture `artifacts/system_wrapper.bit` and its accepted SHA-256. |
| `RGBRN_PS_INIT` and `RGBRN_PS_INIT_SHA` | Generated V3 `artifacts/psu_init.tcl` and SHA-256. The mixture build must use the same PS initialization. |
| `RGBRN_PS_AXI_BIT` and `RGBRN_PS_AXI_SHA` | Local AXI BRAM responder `system_wrapper.bit` and SHA-256. |
| `RGBRN_PS_APP` | Optional override for the bare-metal power logger at `work/power/ps_app/build_ocm/app_ocm.bin`. Build it with `python -B 6_experiments/power/ps_app/build_ocm.py`. |

```powershell
python -B 5_board/ps/run_board.py prepare
```

`prepare` reads the local builds and IQ assets and writes jobs to the new `work/ps_board/replay` directory. Use the same `--out <fresh-run-directory>` before each subcommand if you want a different path. The repository omits licensed generated PS initialization files and FPGA bitstreams. Build them locally. The power logger binary is also built locally.

## Fresh board replay

The measured setup uses the SD-boot route. Start with the board's DDR trained, a valid board clock, and all four A53 cores paused. Use the board's boot and debug setup to pause them before any Linux workload can access the replay addresses. Keep the Linux cores halted through the run. Have a single `hw_server` listening on loopback port 3121 and one XSDB client on the cable. The scripts refuse work when a PL operation is outstanding, a PL fault is latched, or the PS or PL readiness gates fail.

The `bringup` subcommand runs Tcl simulation unless you include `--live`. In the dry model the prior design is PS-free. In a live run, let the script detect the prior design or supply `--prior none`, `--prior psfree`, `--prior psaxi` or `--prior g3` only when you have verified that state. Run the stages in order and inspect each verdict before continuing.

```powershell
python -B 5_board/ps/run_board.py bringup s1 --live
python -B 5_board/ps/run_board.py bringup s2 --live
python -B 5_board/ps/run_board.py bringup s3 --live
python -B 5_board/ps/run_board.py bringup s4 --live
```

The stages configure PS AXI widths and verify DDR, test the minimal AXI responder, program and gate the receiver, then check a replay against the complete known RTL stream. The bring-up checks cover PS-PL isolation, reset release, a boundary-scan heartbeat, the bridge ID and the receiver clock. Resolve a stop from its stage log before proceeding. Live runs share `work/ps_board/state`. Leave any `PL_LOCKOUT.txt` or `PL_INFLIGHT.txt` in place until the board is cleared by the operator.

Start the persistent XSDB session in a separate local terminal after the bring-up client exits.

```powershell
python -B 5_board/ps/run_board.py serve --live
```

Submit the phases in this order. Check `work/ps_board/replay/queue/outbox/` for each completed JSON result, with `code` and `aborted` both zero, before submitting the next phase. Omitting `--live` prints the Tcl plan and leaves the queue untouched.

```powershell
python -B 5_board/ps/run_board.py enqueue smoke --live
python -B 5_board/ps/run_board.py enqueue per-power --live
python -B 5_board/ps/run_board.py enqueue csi --live
python -B 5_board/ps/run_board.py enqueue screen-v3 --live
python -B 5_board/ps/run_board.py enqueue screen-mixed --live
python -B 5_board/ps/run_board.py enqueue main-v3 --live
python -B 5_board/ps/run_board.py enqueue main-mixed --live
python -B 5_board/ps/run_board.py enqueue mixed-csi --live
```

The bare-metal logger runs only on A53 #0. The launcher checks continued logger progress, bypasses XSDB cache synchronization only on the scratch IQ and record DDR binary writes during the capture, then stops the known logger core after the accepted capture completes. The screening phases compare the locally selected points with the archived cohort before admitting the main phases. If the selected points differ, retain the new screening records and stop the main replay of the archived cohort. When the queue is idle, create its `stop` file to end the XSDB session. Preserve all new output folders when diagnosing a failure.

Files under `evidence/` are the reference measurements. Fresh phases write local `board_per_batches.csv`, `fcs_flags.csv`, record dumps, and phase status under the run directory. The power parser can reduce a fresh PER and power campaign using `power_log.py --log <run>/per-power/power/power_log.bin --marks <run>/per-power/power/power_marks.csv --run-dir <run>/per-power/per --out <run>/per-power/power_report.json`. It marks stalled, incomplete or invalid captures for review.
