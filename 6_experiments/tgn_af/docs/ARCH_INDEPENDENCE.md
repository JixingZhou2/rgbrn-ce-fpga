# Architecture independence of RG-BRN profile adaptation

Campaign: `tgn_generalization_20261123` (TGn-B to mixed TGn A-F generalisation study)
Scope: architecture-independent model adaptation evidence (export + RTL weight-path audit)
Run: `20261123_paper_model_vs_mixed_af_v3` (published TGn-B V3 vs mixed TGn A-F) - evidence root: `eval/arch_independence/` - frozen upstream: `rgbrn_tcas2_github_20261119` (read-only)

## Paper-usable claim

> The RG-BRN channel estimator and its channel-first (`cf2r2`) hardware data path are independent of
> which profile-trained checkpoint supplies the weights. The published TGn-B checkpoint and the mixed
> TGn A-F checkpoint have an identical model configuration, an identical 249-tensor state-dict
> schema (181,479 elements: 179,544 trainable parameters and batch-normalisation buffers), an identical instantiated forward graph, and export through the
> upstream checkpoint-to-C++-to-six-MEM path to the *same* 44-symbol / 13,158-scalar header layout and
> the *same* six `$readmemh` parameter memories (7,576 words; widths 64/16/48/36/16/60 bit). Only numeric
> values change: 15,227 of 172,032 binary +/-1 weights flip sign (8.851 %) and all 28 floating-point
> parameter arrays differ. No RTL source, architecture parameter, port, FSM, pipeline, BRAM/IP or
> constraint changes. Because the weights are elaboration-time ROM constants, a new weight set requires
> a synthesis **rebuild** with new MEM contents - not an RTL redesign - and there is no runtime
> weight-load path, so weights cannot be swapped on an already-programmed bitstream.

Scope of the claim: **architecture/export/layout independence and the weight-difference measurement are
proven for the final campaign pair**; resource and timing equality for the new weight set is **not**
proven here - a two-weight-set OOC synthesis is being produced separately (section 9).

## 1. Campaign pair

| label | checkpoint | SHA-256 | role |
|---|---|---|---|
| `paper_model` | `rgbrn_tcas2_github_20261119/2_training/checkpoints/paper_model/model.pt` (published TGn-B V3) | `3d531722c673fdcee005939ca73ead7fc7253a497bf6a6f0500e2db1ad52a83d` | baseline / published hardware weights |
| `mixed_af` | `runs/mixed_af/best.pt` (mixed TGn A-F) | `127248e1db405153bf32ee5fbc33af6286f8822d70d6a8423181cdf758463480` | profile-adapted model |

`paper_model` is the portable RG-BRN v1 release checkpoint (`model_config` + `sd`, 249 tensors,
181,479 elements: 179,544 trainable parameters and 1,935 batch-normalisation buffer values) whose weights are shipped in the hardware parameter snapshot
`hardware/openwifi-hw-cf2r2/channel_first/model/params_v3` (section 4). `mixed_af` is a training
snapshot of the same architecture: initialised from `warm_start` and trained for 40 epochs (seed 11) on
the mixed TGn A-F dataset (`data/mixed/{train,val}/dataset.npz`; all settings recorded in its
`run_config`). It carries the usual extra training metadata at top level (`epoch`,
`epoch_numbering`, `validation`, `validation_comparison`, `baseline_validation`, `run_config`);
architecture is defined only by `sd` + `model_config`, which both checkpoints contain.

Control: the `b_only_control` arm (`runs/b_only_control/best.pt`, sha `fe9398ab...0692e1`)
reproduces the published TGn-B checkpoint **tensor-for-tensor** (249/249 tensors identical, max abs
difference 0.0, identical validation-NMSE trajectory; `eval/repro_train/training_reproduction.json`,
`"passed": true`). The campaign pair therefore isolates the effect of the training distribution, and the
comparison below measures exactly that weight change.

*Historical runs retained (superseded, not used for the claim):*
`runs/20261123_standin_paper_model_vs_warm_start` (TGn-B/TGn-B stand-in pair: 17,256/172,032 flips =
10.031 %) and `runs/20261123_paper_model_vs_mixed_af_v2` (same final pair before the two verifier
fixes; the v3 run is canonical). Their reports remain unchanged in their run directories.

## 2. Structural identity (checkpoint level)

Evidence: [checkpoint_compare.json](../eval/arch_independence/checkpoint_compare.json) /
[checkpoint_compare.csv](../eval/arch_independence/checkpoint_compare.csv) (one CSV row per tensor).

| check | result |
|---|---|
| checkpoint top-level keys | `sd` and `model_config` present in both; extra top-level keys are known training metadata only (release: `release_provenance`, `run_config`; training snapshot: `epoch`, `epoch_numbering`, `validation`, `validation_comparison`, `baseline_validation`) - not an architecture difference |
| raw and validated `model_config` | identical (`binary`, `pc`, 64 ch, 7 blocks, `mixed` dilations, `circular`, 8 groups) |
| state-dict key list (ordered) | identical, 249 tensors |
| per-tensor shapes and dtypes | identical (float32 parameters/buffers + int64 counters) |
| state-dict element count | identical, 181,479 (179,544 trainable parameters + 1,935 batch-normalisation buffer values) |
| instantiated module tree | identical (`BinaryResidualEstimator`; 112 `ConvBranch`, 14 `MixedDilConv`, 14 `RSign`, 14 `RPReLU`, 7 `ResidualBlock`, 15 `BatchNorm1d`, 2 `Conv1d`) |
| deterministic forward pass | builds and runs for both, finite [3,2,64] output, different output hash |
| exported tensor count | 234 of 249 tensors feed the exporter (the 15 `num_batches_tracked` counters are training metadata and are not exported) |

So the only differences are numeric tensor **values**: all 249 tensors differ, 0 are exactly equal.

## 3. Weight difference quantification

| quantity | value |
|---|---|
| binary convolution weights (+/-1 after STE binarisation) | 172,032 (14 layers x 8 branches x 8 outputs x 64 inputs x 3 taps) |
| sign flips between the two models | **15,227 (8.851 %)** |
| per-layer sign-flip fraction | 7.58 % (L=0) to 9.55 % (L=10) - see table below |
| binary latent-weight delta | total L1 2,724.7 (latent L2 33.11); per-layer latent L1 167.2-219.2, latent L2 2.04-2.69 |
| per-output-channel scale `alpha = mean(abs(w))` | differs in all layers; max per-channel delta 0.00049-0.00618 |
| floating-point tensors | 122 tensors / 9,432 scalars; **all differ** |
| float aggregate delta | L1 6,049.32; L2 408.16 (relative 15.82 %) |
| int `num_batches_tracked` counters | 15 of 15 differ (training-step metadata, not exported) |

Per-layer binary sign disagreement:

| layer | block/conv | flipped / 12,288 | fraction |
|---|---|---|---|
| L=0 | b0 conv1 | 931 | 7.576 % |
| L=1 | b0 conv2 | 1,089 | 8.862 % |
| L=2 | b1 conv1 | 1,157 | 9.416 % |
| L=3 | b1 conv2 | 1,037 | 8.439 % |
| L=4 | b2 conv1 | 1,137 | 9.253 % |
| L=5 | b2 conv2 | 1,072 | 8.724 % |
| L=6 | b3 conv1 | 1,160 | 9.440 % |
| L=7 | b3 conv2 | 1,111 | 9.041 % |
| L=8 | b4 conv1 | 1,160 | 9.440 % |
| L=9 | b4 conv2 | 1,095 | 8.911 % |
| L=10 | b5 conv1 | 1,173 | 9.546 % |
| L=11 | b5 conv2 | 1,061 | 8.634 % |
| L=12 | b6 conv1 | 1,060 | 8.626 % |
| L=13 | b6 conv2 | 984 | 8.008 % |

This is the honest meaning of "same architecture, different model": about one in eleven binary weights
differs (8.85 %), plus every real-valued parameter (BN statistics, RPReLU gamma/zeta/slope, RSign beta,
stem/head, gate `mu`/`s_raw`). The RTL can only consume those numbers as ROM contents.

## 4. Export identity (the hardware parameter path)

Export path (the exact one used by the RTL co-simulation flow, invoked end-to-end for both models):

```
2_training/.../model.pt
  -> 3_simulation/rtl_cosim/scripts/rtl_checkpoint_export.py::export_checkpoint
      -> normalized_checkpoint.pt (float32/int64 tensors copied exactly)
      -> paper_experiments/export_cpp.py      -> ce_core_weights_s16mr_pc.h  (floating C++ header)
      -> tools/rtl_export/export_rtl_params.py + export_snr_params.py
                                             -> six fixed-point MEM files (RTL $readmemh format)
      -> tools/rtl_export/mem2hdr.py          -> ce_core_params_fx.h (same-MEM fixed-point C++ header)
```

Evidence: [export_compare.json](../eval/arch_independence/export_compare.json) /
[export_compare.csv](../eval/arch_independence/export_compare.csv) and the generated exports under
runs/20261123_paper_model_vs_mixed_af_v3/exports/ (`eval/arch_independence/runs/20261123_paper_model_vs_mixed_af_v3/exports`, not tracked).
The comparison parses the generated C headers and MEM files; it does not trust file hashes.

| structural property | model A | model B | identical |
|---|---|---|---|
| export manifest status / saturation | PASS / 0 | PASS / 0 | yes |
| exported state tensors | 249 | 249 | yes |
| parameter words | 7,576 | 7,576 | yes |
| floating header symbols | 44 (12 `#define` + 32 arrays) | 44 | yes |
| header declaration order | - | - | yes |
| header C types and shapes | - | - | yes |
| header scalar count | 13,158 | 13,158 | yes |
| header bytes | 282,661 | 282,575 | (text formatting only) |
| MEM depths (words) | 2,688 / 896 / 896 / 960 / 2,008 / 128 | same | yes |
| MEM widths (bits) | 64 / 16 / 48 / 36 / 16 / 60 | same | yes |
| MEM address maps / field layouts | - | - | yes |
| quantization configuration and formats | round-half-even, Q6.10 / Q5.11 / Q4.16 / Q4.12 / Q11.48 | same | yes |
| raw MEM text bytes (all six files) | 203,553 | 203,551 | no - not an invariant (bnn_snr.mem 5,761 vs 5,759; see note) |
| differing floating-header arrays | 28 of 32 | - | only values |
| differing `#define`s | 3 of 12: `CE_TAG`, `CE_MU`, `CE_S_RAW` | - | only values |
| architecture constants | `CE_DILS_C1/C2`, `CE_TONE_MASK`, `CE_LTS_SIGN`, `CE_NBLOCK/CH/NFFT/K/KIO/...` | same | yes |

Per-MEM value differences (parsed word by word; comments ignored):

| MEM file | words x width | differing words | differing bits | field-level detail |
|---|---|---|---|---|
| `bnn_weights.mem` | 2,688 x 64 | 2,671 | 15,227 | 15,227 sign bits = the 8.851 % flip count; 17 words identical |
| `bnn_rsign.mem` | 896 x 16 | 876 | 3,183 | RSign beta Q6.10: 876/896 channels differ, max abs delta 122 LSB |
| `bnn_rprelu.mem` | 896 x 48 | 895 | 9,908 | gamma 881, zeta 813, slope 881 of 896 differ |
| `bnn_affine.mem` | 960 x 36 | 960 | 10,315 | scale 958/960, bias 959/960 differ (alpha*BN folded) |
| `bnn_fp_layers.mem` | 2,008 x 16 | 1,973 | 8,244 | stem_w 1,268/1,280, head_w 643/660, stem_b 58/64, head_b 2/2, mu 1/1, gate_s 1/1 |
| `bnn_snr.mem` | 128 x 60 | 45 | 707 | constants KDB/TDB/FMT identical (42 words); MU, TLN2, GS + all 42 TE entries differ |

Two independent consistency checks pass (see [verification.json](../eval/arch_independence/verification.json)):

1. the exported `bnn_weights.mem` sign-bit flips (15,227) equal the checkpoint-level sign-flip
   count (15,227), per layer as well;
2. the floating header mask arrays `CE_C1_W`/`CE_C2_W` have exactly the same total
   bit-flip count.

**Export-path fidelity check.** The `paper_model` export reproduces the shipped hardware
parameter snapshot `hardware/openwifi-hw-cf2r2/channel_first/model/params_v3` **word for
word**: all six files, 0 mismatched words of 7,576. `mixed_af` matches none of the three
shipped snapshots (`params_v3`, `params_v6`, `3_simulation/.../model/params`).
This shows (a) the export path is deterministic and reproduces an actual deployed parameter set, and (b)
the mixed model is a genuinely new weight set, not an accidental duplicate.

Note on byte lengths: raw MEM text byte length is **not** an invariant. It varies with the decimal digit
width of the comment text: `bnn_snr.mem` is 5,761 (A) vs 5,759 (B) bytes here despite an identical
128 x 60-bit layout, and the shipped V3 `bnn_weights.mem` is 47,481 bytes while the reproduced
identical-word file is 47,477 bytes. The invariant is the parsed word sequence; the verifier checks
parsed depths, widths and word counts, not raw file bytes.

## 5. RTL weight-path audit

Evidence: [rtl_weight_path_audit.json](../eval/arch_independence/rtl_weight_path_audit.json) /
[rtl_weight_path_audit.csv](../eval/arch_independence/rtl_weight_path_audit.csv).
Root audited: `3_simulation/rtl_cosim/openwifi-hw-cf2r2/channel_first`; the
`hardware/openwifi-hw-cf2r2/channel_first` and development-workspace
`openwifi-hw-cf2r2/channel_first` copies are **byte-identical** (all 15 RTL files and all 18
XCI files), so this is one canonical RTL source set.

### 5.1 How weights enter the hardware

* Six MEM files are loaded by eight `$readmemh` calls in `initial` blocks of the
  grouped core: `cf_block_shared.sv` (weights/rsign/rprelu/affine, 4 sites),
  `cf_backend.sv` (fp_layers/affine, 2 sites), `cf_frontend.sv` (fp_layers, 1 site)
  and `ce_snr_pc.sv` (snr table, 1 site). Four further sites in `cf_block.sv` belong
  to the unused paired-baseline alternative (excluded from the grouped-core closure by
  `cf2_shared_config.py`).
* ROM declarations (`ce_core_rtl_defs.vh`): `CE_ROM_W`=14*64*3=2688,
  `CE_ROM_RS`=896, `CE_ROM_ACT`=896, `CE_ROM_AFF`=15*64=960,
  `CE_ROM_FP`=2008, `CE_ROM_SNR`=128; declared element widths 64/16/48/36/16/60.
  **All depths and widths match the exporter layout exactly.**
* Every ROM read address is an elaboration-time constant (`w_rom[(L*64+C)*3+t]` with
  `L`, `C`, `t` localparams inside generate blocks). There is **no** address
  register, AXI slave, DMA or register file that writes a parameter: the only write-like interface in
  the core is the activation-map BMG write port in `cf_bram.sv` (`.wea(we)`), which
  stores feature maps. Top-level ports of `ce_cf_stream` (17) and
  `ce_cf_accelerator` (14) contain **no** weight/config signals; the receiver adapter
  `ce_core_cf_adapter.sv` (18 ports) has only LS data in / H data out plus a fixed
  `MODE=2` guard.
  => **runtime weight-load path: none.** Weights cannot be changed after configuration.
* Binary-weight consumption is sign-only: `cf_binary_pe.sv` computes
  `mism = popcount(weight_i ^ activation_bitmap)` on all three taps,
  `p1 = 192 - 2*mism`, then a per-output-channel affine
  (`scale*p1 + bias` from `bnn_affine.mem`). Weight magnitude never reaches the
  datapath; the real-valued `alpha = mean(abs(w))` is folded once per output channel into the affine
  scale. A changed weight therefore changes a sign bit or one per-channel constant - never an operator or
  a wire.

### 5.2 Control / cycle-count independence

The audit extracts every procedural `if`/`case` condition in the active RTL (195
conditions after stripping comments and simulation-only blocks) and tests it against an explicit
per-module set of arithmetic data signals:

* **0 of 195 conditions depend on an activation, weight or product value.**
* Fixed iteration counts everywhere: 48 input column reads + 16 warm-up pairs, 32 output pair writes, 68
  backend read bins, 64 stem columns, 64+1 normalization steps, 8-stage PE pipeline, 6-stage backend
  reduction tree, 15 maps / 2 spatial lanes / 2 engines per frame.
* The only numeric comparisons in the datapath are value selections, not sequencing: RPReLU
  `(shifted6 > 0) ? ...`, saturating-add clamps (`v > AMAX`,
  `v < AMIN`), radix-4 digit selection in `ce_bnn_rms`. They choose *which* value is
  registered; token validity is driven exclusively by the `valid_pipe`, handshakes and fixed
  counters.
* Dilation-dependent shifts are `localparam` constants (`TD1`/`TD2` in
  `cf_block_shared.sv`), i.e. architecture constants, not weight-dependent.

=> Per-frame cycle count and protocol timing are structurally independent of the weight values. A direct
empirical confirmation would be the two-parameter-set XSim co-simulation listed in section 9.

### 5.3 What changes when weights change

| changes | does **not** change |
|---|---|
| Contents of the six `bnn_*.mem` files | 14 active RTL `.sv`/`.vh` files (byte-identical copies) |
| Derived software artifacts: floating header, `ce_core_params_fx.h`, `bnn_params.json` | 18 Block Memory Generator `.xci` configurations (activation maps) |
| Build products that embed the MEM constants: `source_manifest.json` hashes, `synthesized.dcp`, `routed.dcp`, bitstream | Parameter word counts, widths, address maps, fixed-point formats |
| (build-time `CE_PARAM_DIR` points at the captured params dir) | Module ports, FSM, pipeline depth, PE count (2x64), engine ownership (4/3 blocks), bank profile, BRAM count |
| | `build.tcl` / `capture_build_sources.py` / board-binding scripts, generated `timing.xdc` (period and clock site are CLI options), board XDC pin constraints |
| | Clocking (200 MHz CE / 100 MHz RX), device `xczu9eg-ffvb1156-2-e` |

The build flow supports this without editing the tree: `capture_build_sources.py` captures the
14 RTL files, 18 XCI and the **six selected MEMs** into a SHA-frozen snapshot and rewrites only
`CE_PARAM_DIR` to point at it; `build.tcl` accepts `-params <dir>`; the board
flow validates per-MEM canonical word hashes (`cf2_board_sources.py`). The frozen repository's
own V3 snapshot README states the same conclusion: "the word format and ROM address map are the same as
v6, so the RTL does not change between the two checkpoints; only the ROM contents differ."

## 6. Bitstream, resources and timing - what is and is not proven

**Bitstream: a rebuild is required, but no RTL redesign is required.** The MEM contents are resolved by
Vivado during elaboration/synthesis and baked into the netlist and hence the bitstream. There is no
runtime load path (section 5.1), so adapting to new weights = re-run synthesis/implementation with the
new MEM contents. Tellingly, the release ships two weight sets (V3 and v6) as two separate MEM
directories for the same RTL - the upstream workflow for exactly this situation.

**Provable structural invariants (weight-independent by construction):**

* same six parameter memories: same number, depths and widths (checked by the exporter and the RTL
  defines);
* same ROM address map and fixed-point formats (checked on every export);
* same 1,080 RAMB18-equivalent activation-map BRAM count: `build.tcl` itself asserts the
  default bank profile is 64/4 per map and exactly 1,080 RAM18 equivalents - the count is a function of
  the bank profile, not of the weights;
* same operator widths, pipeline stages and FSM (no data-dependent control, section 5.2);
* same DSP inference conditions (fixed-width multipliers; operand values do not change inference).

**Not proven (honest boundary):**

* bit-identical LUT/FF counts - synthesis constant propagation of ROM contents can change LUT packing and
  carry-chain optimisation;
* bit-identical post-route timing - placement/routing of constant-driven logic can move WNS/WHS;
* bit-identical bitstream (it cannot be, since the ROM init bits differ);
* any claim for the second weight set from an actual build.

The frozen release states the same caveat: "Hardware cost is checkpoint-invariant only up to synthesis
constant propagation ... no cycle-accurate or post-synthesis equivalence is claimed for the other
checkpoint."

**Existing measured builds (evidence that the flow works, one weight set each):**

| evidence | weight set | result |
|---|---|---|
| OOC core synthesis, 5 ns OOC clock, B64/M4, `4_fpga/VALIDATION.md` (also workspace `project/c1/build_result.json`) | v6 canonical words | elapsed 61 min; WNS +1.417 ns, WHS -0.047 ns (synthesis estimate, hold not closed at this stage); RAMB18 1080, RAMB36 0, DSP 1831, LUT 228,377, FF 169,286, 0 blackboxes |
| Routed ZCU102 board build `project/r1/board_result.json` (200 MHz CE), status `COMPLETED_NEEDS_REVIEW` | v6 canonical words (`project/c1/source/params` canonical = `params_v6`) | WNS +0.015 ns, WHS +0.010 ns, RAMB18 1087, RAMB36 12, DSP 1940, 0 blackboxes |
| V3-parameter directories in the development workspace (`g3`, `jtf1-3`) | V3 canonical words | **no independent build**: their route reports are the same imported r1 build (identical SHA-256 across `g2`/`g3`/`g4`), merely re-bound to a different parameter directory |

=> **No measured resource/timing comparison between two weight sets existed** in either tree when this
analysis was made, so none is claimed here. One is now being produced separately (section 9).

## 7. Boundary and caveats

1. **Final campaign pair.** `paper_model` is the published TGn-B checkpoint; `mixed_af` is the mixed
   TGn A-F model initialised from `warm_start`. The B-only control reproduces the published checkpoint
   tensor-for-tensor (`eval/repro_train/training_reproduction.json`), so the comparison isolates the
   effect of the training distribution. Earlier stand-in runs are retained (section 1).
2. **No accuracy claim.** Nothing here says the mixed model is better; it only says the hardware/RTL path
   does not need to change to use it. Accuracy is measured by the campaign's NMSE/PER evaluation.
3. **The mixed model is a training snapshot**, not a portable release checkpoint: it carries extra
   top-level training metadata (`epoch`, `validation`, ...). The exporter and comparison accept it because
   architecture is defined only by `sd` + `model_config`. Any future checkpoint whose `model_config`
   differs from binary / pc / 64-channel / 7-block / mixed-dilation / circular is rejected by design -
   that *would* be a real architecture change.
4. **Resource/timing equality is not established** (section 6). The 61 min OOC synthesis result is for one
   weight set only, and the released tree contains no routed DCP/bitstream for a second weight set.
5. **Control-dependency scan is textual**, not a formal cone-of-influence proof. It is supported by the
   RTL structure and could be strengthened by RTL simulation of both MEM sets.
6. **No board measurement / RF data** is involved; the routed r1 build is a development artifact whose
   status is `COMPLETED_NEEDS_REVIEW`.
7. **`num_batches_tracked` counters differ** between the checkpoints - training-step metadata
   that the exporter does not consume; it is not part of the deployed parameter set.
8. The frozen repository was verified untouched after all runs: `python verify_manifest.py` ->
   "checked 312 files: 0 mismatched, 0 missing". All helper scripts run with bytecode writing disabled.

## 8. Exact commands

Repository note (2026-11-26): the commands below use paths of this repository; re-runs write below `work/` and leave the
tracked record `eval/arch_independence/` unchanged. Without `--out-dir`, the stages write to `work/arch_independence/`; a
folder in the tracked tree is refused unless `--overwrite-recorded` is given (`verify_outputs.py --report <file below
work/>` checks the record without writing into it). The names `rgbrn_tcas2_github_20261119/...` and `runs/mixed_af/...`
elsewhere on this page are those of the recorded campaign (shipped checkpoints: `2_training/checkpoints/`).

Environment used: Windows, Windows PowerShell 5.1, Python 3.12.14
(`python`), torch 2.14.0+cu130, numpy 2.x, CPU only; no
network.

Canonical run used for this report (from the campaign root
`6_experiments/tgn_af`) - one line:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\arch\run_all.ps1 -OutRoot ..\..\work\arch_independence -RunId 20261123_paper_model_vs_mixed_af_v3 -CheckpointB ..\..\2_training\checkpoints\tgn_af\mixed_af\best.pt -LabelB mixed_af -Python python
```

`-CheckpointA` defaults to the published `paper_model`; a re-run needs a new `-RunId` because an
existing run directory is never overwritten.

Individual stages (each accepts `--out-dir`; all but `verify_outputs.py` accept `--repo-root`):

```powershell
python -B scripts\arch\compare_checkpoints.py --checkpoint-a <A.pt> --checkpoint-b <B.pt> --label-a paper_model --label-b mixed_af --out-dir <dir>
python -B scripts\arch\export_compare.py     --checkpoint-a <A.pt> --checkpoint-b <B.pt> --label-a paper_model --label-b mixed_af --out-dir <fresh-dir-with-no-exports>
python -B scripts\arch\audit_rtl_weight_path.py --out-dir <dir>
python -B scripts\arch\verify_outputs.py --out-dir <dir>
```

To adapt the RTL weights for a new checkpoint (does not modify the frozen tree; produces a new MEM
directory ready for `build.tcl -params`):

```powershell
python -B ..\..\3_simulation\rtl_cosim\scripts\rtl_checkpoint_export.py --checkpoint <new-model.pt> --out <fresh-directory>
```

### Re-run after retraining (new weights in the same checkpoint path)

Retraining `mixed_af` in place, or comparing another checkpoint, only needs a new `-RunId` and the new
checkpoint path (paths resolve relative to the campaign root):

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\arch\run_all.ps1 -OutRoot ..\..\work\arch_independence -RunId <new-utc> -CheckpointB ..\..\2_training\checkpoints\tgn_af\mixed_af\best.pt -LabelB mixed_af -Python python
```

This creates a new `work/arch_independence/runs/<new-utc>/` (repository root), re-runs all four stages, and writes
`work/arch_independence/LATEST_RUN.json`; previous runs are preserved. Expected outputs: the export has
the same 44 symbols / 7,576 words / 6 MEMs with identical layout and only values differing; the sign-flip
fraction is the new weight distance; `verify_outputs.py` fails loudly if the architecture or export
layout differs.

## 9. Optional next steps (not run by this task; would strengthen section 6)

| step | command | estimated cost | what it would prove |
|---|---|---|---|
| OOC synthesis with the new MEM set (two weight sets) | automated flow under `eval/hw_synth/` | done: [SYNTH_WEIGHT_INVARIANCE.md](SYNTH_WEIGHT_INVARIANCE.md) | LUT/FF/DSP/BRAM and post-synthesis slack equality or near-equality |
| XSim co-simulation with both MEM sets | `3_simulation/rtl_cosim/run_rtl_sim.py --checkpoint <ckpt> --frames 12` | about 5 min per set (278.6 s measured) | identical per-frame cycle counts / protocol behaviour with different weight values |
| routed board build with the new MEM set | put the six `bnn_*.mem` files into `hardware/openwifi-hw-cf2r2/ip/openofdm_rx/verilog/bnn_params/` (in a copy of the repository), then `4_fpga/rebuild_board.ps1`, which has no `-Params` option | hours; needs ZCU102 board files + Viterbi IP licence | post-route WNS/WHS equality at 200 MHz |

This audit itself ran no Vivado synthesis, implementation or RTL simulation; the two-weight-set OOC synthesis and co-simulation evidence is documented in [SYNTH_WEIGHT_INVARIANCE.md](SYNTH_WEIGHT_INVARIANCE.md) (files under `eval/hw_synth/`).

## 10. Artifacts

Canonical reports (mirrored from the run directory; hashes in
[LATEST_RUN.json](../eval/arch_independence/LATEST_RUN.json)):

* [checkpoint_compare.json](../eval/arch_independence/checkpoint_compare.json) /
  [checkpoint_compare.csv](../eval/arch_independence/checkpoint_compare.csv)
* [export_compare.json](../eval/arch_independence/export_compare.json) /
  [export_compare.csv](../eval/arch_independence/export_compare.csv)
* [rtl_weight_path_audit.json](../eval/arch_independence/rtl_weight_path_audit.json) /
  [rtl_weight_path_audit.csv](../eval/arch_independence/rtl_weight_path_audit.csv)
* [verification.json](../eval/arch_independence/verification.json) - 56/56 self-consistency checks pass (parsed MEM depths/widths/word counts, not raw file bytes)

Run directory (immutable evidence, includes the two actual exports):
eval/arch_independence/runs/20261123_paper_model_vs_mixed_af_v3/ (`eval/arch_independence/runs/20261123_paper_model_vs_mixed_af_v3`, not tracked)
- `exports/paper_model/`, `exports/mixed_af/` (floating header + manifest +
`params/` six MEMs + `ce_core_params_fx.h` + `bnn_params.json`), plus
`run_manifest.json`.

Earlier runs are retained unchanged for provenance:
`runs/20261123_standin_paper_model_vs_warm_start` (TGn-B/TGn-B stand-in, 10.031 % flips) and
`runs/20261123_paper_model_vs_mixed_af_v2` (same pair before the verifier fixes; superseded by v3).

Scripts ([scripts/arch/](../scripts/arch)): `common.py`, `compare_checkpoints.py`,
`export_compare.py`, `audit_rtl_weight_path.py`, `verify_outputs.py`,
`run_all.ps1`. All are deterministic, offline, CPU-only, write only under the chosen
`--out-dir`, and never write to the frozen repository (bytecode caching disabled).
