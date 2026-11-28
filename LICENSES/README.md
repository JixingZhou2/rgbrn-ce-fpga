# Source notices and reuse scope

This directory preserves the upstream license texts for the receiver sources
under `hardware/openwifi-hw-cf2r2/ip/openofdm_rx/`:

- `openwifi-AGPL-3.0.txt`: open-sdr/openwifi-hw project license.
  Source origin: <https://github.com/open-sdr/openwifi-hw>.
- `openofdm-Apache-2.0.txt`: OpenOFDM receiver license retained in the source
  tree. Source origin: <https://github.com/open-sdr/openofdm>.

`MIT-AMD-iicps.txt` holds the MIT licence text of the AMD / Xilinx I2C driver
files in `6_experiments/power/ps_app/src/iicps/`. The same two upstream receiver
licences also apply to the trimmed copy of the tree in
`3_simulation/system_per_cpp/cesim_min/` (per-file list in its `NOTICE.md`).

Keep the file-level copyright and permission notices when redistributing
individual sources. These include the ISC-style notice in `verilog/dpram.v`.

AMD IP customization inputs (`.xci`/`.coe`) are included so users can regenerate
the required products with their own licensed Vivado installation.
AMD-generated implementation/simulation libraries, functional netlists,
checkpoints and bitstreams are not distributed (neither in git nor as release
assets) and are subject to the applicable AMD terms; see [`AMD-notice.md`](AMD-notice.md).

MATLAB WLAN Toolbox is a separate commercial dependency; the `.m` generators
are included, the toolbox is not.

These two texts are the inherited upstream licences. The authors' own code is
covered by the repository-level `LICENSE` (Apache-2.0), their data and
checkpoints by CC-BY-4.0, and the per-directory assignment, the third-party
notices, the AGPL source offer for the bitstreams and the AMD IP notes are in
`NOTICE.md` at the repository root.
