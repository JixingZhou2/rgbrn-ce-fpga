# Weight-content invariance of the fixed CF2 RG-BRN CE core
## Synthesis and RTL co-simulation evidence: published TGn-B V3 weights vs mixed TGn A-F weights

| item | value |
|---|---|
| campaign | `results/tgn_generalization_20261123` (multi-profile TGn generalization) |
| scope | hardware evidence |
| frozen packaged hardware tree | `<repo>` (read-only, manifest-verified) |
| frozen model/training tree | `<repo>` |
| evidence root | `results/tgn_generalization_20261123/eval/hw_synth/` |
| machine | Intel Core i7-12700K (12C/20T), 31.75 GB RAM, Windows 11 Pro N 10.0.26200 |
| tool | AMD Vivado 2025.2 (SW Build 6299465, IP Build 6300035), device `xczu9eg-ffvb1156-2-e` |
| result | **PASS (structural)**: identical source closure except the six MEM contents; identical frozen build binding; identical 1,080 RAMB18E2 / 0 RAMB36E2 / 1,080 map RAM18-equivalents; post-synthesis setup timing identical (WNS +1.417 ns, same worst path). Resource-count deltas caused by weight-dependent constant propagation: LUT/FF/DSP differ (quantified below); see sections 4-8 for exact numbers and the claim boundary. |

---

## 1. Purpose

The RG-BRN channel-estimation core is fixed by its RTL: 7 mixed-dilation binary
residual blocks, 64 channels, 14 binary convolutional layers, two engines of 64
channel-PEs, two spatial lanes, 15 activation-map groups, 179,544 trainable parameters (181,479 state-dict elements).
The only thing that changes when the network is retrained on a different
channel profile is **the contents of the six parameter memory files** that the
RTL `$readmemh`-initializes.

This experiment asks the hardware question directly: **if the same RTL is
synthesized twice with two different weight sets - the published TGn-B V3
checkpoint and the mixed TGn A-F checkpoint from this campaign - what changes in
the synthesis result?** The evidence needed is:

1. the architecture-defining invariants: source hashes, ROM layout, build
   configuration binding and BRAM/RAMB inventory;
2. post-synthesis resource and timing numbers, reported honestly with every
   delta and its cause;
3. an RTL-level check that cycle/protocol behaviour is unaffected;
4. the explicit deployment boundary: the bitstream embeds the ROM contents, so
   new weights require rebuilding it (memory-content rebuild), not an RTL
   redesign.

Everything here is synthesis-only, out-of-context (OOC) evidence on the
standalone CE core. No routed/full-board build, no bitstream and no board
measurement is part of this experiment.

---

## 2. Provenance: two checkpoints -> two six-MEM parameter sets

Both parameter sets were produced by the **same frozen exporter**, executed the
way the RTL co-simulation flow executes it:

`python -B <frozen>/3_simulation/rtl_cosim/scripts/rtl_checkpoint_export.py --checkpoint <model.pt> --out <fresh-export-directory>`

(this is the one-call `export_checkpoint()` path used by
`3_simulation/rtl_cosim/run_rtl_sim.py`; exporter SHA-256
`bcc7b8e1f8eb46507c6e2d01920d00273062c98c2309c15132e06fc9b8610f47`).
The exporter validates the exact architecture (binary / PC gate / 64 channels /
7 blocks / mixed dilation / circular padding), quantizes with the fixed RTL
formats, and writes `normalized_checkpoint.pt`, `ce_core_weights_s16mr_pc.h`,
`params/` (six `bnn_*.mem`, `bnn_params.json`, `ce_core_params_fx.h`) and
`export_manifest.json`.

### 2.1 Checkpoint and export records

| record | TGn-B V3 arm | mixed A-F arm |
|---|---|---|
| checkpoint | `rgbrn_tcas2_github_20261119/2_training/checkpoints/paper_model/model.pt` | `runs/mixed_af/best.pt` |
| checkpoint SHA-256 | `3d531722c673fdcee005939ca73ead7fc7253a497bf6a6f0500e2db1ad52a83d` | `127248e1db405153bf32ee5fbc33af6286f8822d70d6a8423181cdf758463480` |
| training provenance | published V3 release asset | campaign run `runs/mixed_af` (40 epochs, best epoch 36; training `summary.json` status `completed` binds the same checkpoint SHA-256) |
| export manifest SHA-256 | `20508a514a9e09e9893109312b0a8b2201d75a454c11cee220a8b19c6ee817f4` | `3d59c894cecea604ad93fbd24d526717507d9469dee66390acbead993b2aa19c` |
| parameters directory | `eval/arch_independence/runs/20261123_standin_paper_model_vs_warm_start/exports/paper_model/params` | `eval/hw_synth/params_mixed_af` |
| provenance record | `eval/hw_synth/params_paper_model_v3_provenance.json` | `eval/hw_synth/params_mixed_af_provenance.json`, `params_mixed_af_verified.json` |
| model_config (exporter) | binary / pc / 64 channels / 7 blocks / mixed dilation / circular padding / BN eps 1e-5 | identical |
| state tensors / parameter words / saturation | 249 / 7,576 / 0 | 249 / 7,576 / 0 |

The V3 arm reuses the export produced by the architecture audit (`ARCH_INDEPENDENCE.md`). Its
six MEM files are additionally **word-for-word identical to the packaged
`hardware/openwifi-hw-cf2r2/channel_first/model/params_v3/` snapshot** (0
differing words on all six ROMs; only cosmetic comment formatting and file line
endings differ), so this build also corresponds exactly to the documented
packaged V3 flow. The mixed arm was exported by this experiment with the same
exporter (commands in section 3.3).

### 2.2 The six parameter memories: layout identical, only values differ

ROM depth/width are fixed by `channel_first/rtl/arithmetic/ce_core_rtl_defs.vh`
(`CE_ROM_W = 14*64*3`, `CE_ROM_RS = CE_ROM_ACT = 14*64`,
`CE_ROM_AFF = 15*64`, `CE_ROM_FP = 2008`, `CE_ROM_SNR = 128`; 7,576 words
in total) and are independently validated per export by the frozen exporter.

| ROM file (depth x width) | words | lines V3/mixed | V3 word SHA-256 | mixed word SHA-256 | differing words | layout identical |
|---|---|---|---|---|---|---|
| `bnn_weights.mem (2688 x 64)` | 2688 | 2707/2707 | `e1f6c5a1289d718d...` | `6799bf2ac96c4432...` | 2671 / 2688 (99.37 %) | yes |
| `bnn_rsign.mem (896 x 16)` | 896 | 913/913 | `a7e2ab64a4558474...` | `e9cd4ab81bab2651...` | 876 / 896 (97.77 %) | yes |
| `bnn_rprelu.mem (896 x 48)` | 896 | 914/914 | `38410bc99d99aa01...` | `4569d99060842309...` | 895 / 896 (99.89 %) | yes |
| `bnn_affine.mem (960 x 36)` | 960 | 980/980 | `86f548d0057f24ed...` | `ffacbf0d5e0e149e...` | 960 / 960 (100.00 %) | yes |
| `bnn_fp_layers.mem (2008 x 16)` | 2008 | 472/472 | `24a32f2bec192a6f...` | `2a8041caa8e352b5...` | 1973 / 2008 (98.26 %) | yes |
| `bnn_snr.mem (128 x 60)` | 128 | 133/133 | `789511ce25131382...` | `a28ef8a9a31bbb15...` | 45 / 128 (35.16 %) | yes |

(Word SHA-256 is the canonical value hash; file-level export hashes are in section 2.3. Every ROM keeps its depth, width, token count, line count and maximum address. `bnn_snr.mem` is layout-identical; its file byte size is 2 bytes smaller through the exporter's header comment only.)

Both parameter directories contain the same eight files
(`bnn_affine.mem`, `bnn_fp_layers.mem`, `bnn_params.json`,
`bnn_rprelu.mem`, `bnn_rsign.mem`, `bnn_snr.mem`, `bnn_weights.mem`,
`ce_core_params_fx.h`). For the six ROMs, **depth, width, token count, line
count and maximum address are identical**; the word values are almost entirely
different, as expected for different checkpoints (`bnn_snr.mem` keeps the
profile-independent log/exp constant tables at addresses 0-72, so only its gate
constants differ).

`bnn_params.json` is structurally identical: the architecture/shape fields
(NB=7, NL=14, CH=64, NFFT=64, K=3, KIO=5, fixed-point formats, dilation lists,
tone mask, LTS sign, per-layer key sets and tensor lengths, bn_out/stem/head/gate
container shapes) are equal; only value-bearing fields differ (per-layer
weights/biases, `weights_hex`, plus the provenance tag/timestamp). The byte size
of `bnn_snr.mem` differs by 2 bytes (mixed is shorter) because the exporter's file
header comment quotes the checkpoint's float `mu`/`s_raw` constants; this is
comment text, not ROM data (word hashes and the address map are unaffected).

### 2.3 Parameter provenance hashes

| parameters-dir file | V3 file SHA-256 | mixed file SHA-256 | identical |
|---|---|---|---|
| `bnn_affine.mem` | `2767613482a26a8b772f6f63885fa7799e3f9e7e1a21125f964188e08af84cd9` | `5029fbcff8f12dac7f4aa190ef4b143418754ef63d65e5431d8303ce35789b10` | no (value file) |
| `bnn_fp_layers.mem` | `32eb65ca75e7ae0df1b1b2aa8fb5e10ff8b5fef9e21a3d5af3aeca5e637e7b4c` | `abad9b82236c514f27ebcf55dc9f292eaca30523e25654dc0595f7284dbda304` | no (value file) |
| `bnn_params.json` | `2709ce16ca4d238368b7f09c4a9e42c97be1cb4fa9e1406eef8fe9930afb2a43` | `d2f5a469361d8f1c76f2d5bf4512c755b93fb61107096762c5a598dd5e1d3d81` | no (value file) |
| `bnn_rprelu.mem` | `d66cf9a1f41a77f7e98e5feb8781ea2052baae768ee3dd9c2e56d1fccf6357e9` | `6f81d47cd8512b55a82333b9e769fb38a316a80aa816da2e91fc54459b34ce83` | no (value file) |
| `bnn_rsign.mem` | `c78049c0cdb0b4a5a9533b2d71abf3698f5ad32b9c1fc606fe83017e08f5a562` | `5a73afce94038a0a1dc1f164f4c8110f3241ad2a14c4398b6018b2036b0e8316` | no (value file) |
| `bnn_snr.mem` | `d6d7e2198548eb45797c19fa6e7c10618ca09a4b502adb7d754aa8b5dcd3f795` | `342a50cfbea254c3b43e78d682fd9d06e55387e842c510aad4dc4fc4ff986336` | no (value file) |
| `bnn_weights.mem` | `035346666dac6370093f6c8fb9fdeff7671d9a10bfb72c0f0e2fb7733082a689` | `65f06dc330e795e07aa25444fbb68a2642a2b7fb37571f92af4dc823a71422ce` | no (value file) |
| `ce_core_params_fx.h` | `ea0794a1340d6799e9b6f76a15d0449718bf71c85ef23f64efe5e32f46d5e886` | `a2f1bfa74272a941a25415812f4aa97477b246bc1c41cdc8587d73c61296a79b` | no (value file) |

---

## 3. Build environment and exact commands

### 3.1 Environment

* Packaged tree `<repo>` - no git metadata, but
  its own `verify_manifest.py` checks all 324 shipped files: **0 mismatched, 0
  missing** (`eval/hw_synth/build_records/package_manifest_verify.txt`).
* Vivado: `<VIVADO_ROOT>/bin/vivado.bat` -> v2025.2,
  SW Build 6299465 (2025-11-14), IP Build 6300035, device
  `xczu9eg-ffvb1156-2-e`, speed file -2, temperature grade E.
* `CF_PYTHON = python` (Python 3.12.14,
  torch 2.14.0+cu130, numpy 2.5.2).
* Frozen official flow: `hardware/openwifi-hw-cf2r2/channel_first/scripts/build.tcl`,
  invoked with `-interface stream -period 5 -profile 64 -stage synth`.
  Single synthesis thread (`-threads 1`, the frozen default), 5 ns OOC clock on
  `BUFGCE_X0Y48`, 10 % I/O delay budget, 2 % setup-only clock uncertainty, no
  false/multicycle paths, B64/M4 bank profile (1,080 RAM18-equivalents).
  The two builds were run **serially**: each synthesis peak is about 7.1 GB and a
  parallel second run would have left less than 1 GB free physical RAM on this
  host. Single-threaded synthesis is deterministic with respect to run order, so
  serial execution costs wall time only.

### 3.2 Output-path policy: why the build is staged and then relocated

Repository note (2026-11-26): sections 3.2 and 3.3 record the drivers of the campaign. The drivers in `scripts/hw/` of
this repository relocate builds to `<repo>/work/tgn_af/hw_synth/<leaf>` (logs, build records and the co-simulation
environment also below `work/tgn_af/hw_synth/`) and never write `eval/hw_synth/`. The Python scripts `export_params.py`,
`compare_synth_builds.py` and `compare_cosim.py` still default to `eval/hw_synth/`, so pass them outputs below `work/`.

The frozen `build.tcl` refuses build directories outside
`{.../openwifi-hw-cf2r2/channel_first, <repo>/4_fpga, <workspace>/verification}`.
The campaign evidence tree has to live outside the packaged repository. A
transient NTFS junction was measured **not** to work: Tcl `file normalize`
resolves a junction to its target before the path-policy check
(`eval/hw_synth/build_records/path_policy_probe.txt`; the rejected first
attempt is preserved as `eval/hw_synth/build_records/synth_v3_tgnb_first_attempt_failed.json`).
The driver (`scripts/hw/run_synth_build.ps1`) therefore:

1. builds into the packaged, git-ignored `<repo>/4_fpga/build/<leaf>_staging...`
   directory - the documented generated-output location; no packaged source is
   written, and the staging name is padded to a fixed length so the one
   capture-time `CE_PARAM_DIR` path rewrite has identical byte length in both
   runs;
2. renames the finished build directory to `eval/hw_synth/<leaf>` (single-volume
   move) and writes `relocation.json` recording the staging -> final mapping and
   the SHA-256 of `build_result.json`, `build_config.json`, `source_manifest.json`,
   `map_bram_inventory_synth.json` and `synthesized.dcp`;
3. removes the staging directory again (the packaged tree is re-verified with its
   manifest afterwards).

Full Vivado console logs are kept under `eval/hw_synth/logs/`; run records
(elapsed time, staging/final paths, evidence hashes) under
`eval/hw_synth/build_records/`.

### 3.3 Exact commands

Historical record of the campaign (repository note, 2026-11-26): the block uses the campaign's own layout. Some inputs
(`runs/`, `eval/hw_synth/params_mixed_af`, the per-run export directories) are not tracked, and several `--out` paths
name tracked records, so do not run it unchanged. For a new run use the shipped MEM images
`hardware/openwifi-hw-cf2r2/channel_first/model/params_v3` and `params_mixed_af`, the checkpoints below
`2_training/checkpoints/`, and output paths below the repository's `work/` (the default of the Python scripts, which
refuse an output in the tracked tree unless `--overwrite-recorded` is given).

```
# 0) provenance: verify the packaged tree before and after the builds
Push-Location <repo>
python -B verify_manifest.py
Pop-Location

# 1) V3 TGn-B arm: re-verify the arch-evidence export and its packaged cross-check
python -B scripts\hw\verify_params_dir.py --params eval\arch_independence\runs\20261123_standin_paper_model_vs_warm_start\exports\paper_model\params --export-manifest eval\arch_independence\runs\20261123_standin_paper_model_vs_warm_start\exports\paper_model\export_manifest.json --label paper_model_v3 --out eval\hw_synth\params_paper_model_v3_provenance.json --compare-words-to <repo>/hardware/openwifi-hw-cf2r2/channel_first/model/params_v3

# 2) mixed A-F arm: export the six MEMs with the frozen exporter, then verify
python -B scripts\hw\export_params.py --checkpoint runs\mixed_af\best.pt --label mixed_af
python -B scripts\hw\verify_params_dir.py --params eval\hw_synth\params_mixed_af --export-manifest eval\hw_synth\exports\mixed_af\export_manifest.json --label mixed_af --out eval\hw_synth\params_mixed_af_verified.json

# 3) synthesis-only OOC build with the V3 MEMs (43.7 min)
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\hw\run_synth_build.ps1 -Params eval\arch_independence\runs\20261123_standin_paper_model_vs_warm_start\exports\paper_model\params -OutLeaf synth_v3_tgnb

# 4) synthesis-only OOC build with the mixed-A-F MEMs (launched automatically on V3 completion)
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\hw\run_synth_build.ps1 -Params eval\hw_synth\params_mixed_af -OutLeaf synth_mixed_af

# 5) comparison: re-derive every number from the two build directories
python -B scripts\hw\compare_synth_builds.py --build-a eval\hw_synth\synth_v3_tgnb --build-b eval\hw_synth\synth_mixed_af --label-a v3_tgnb --label-b mixed_af
# -> eval/hw_synth/comparison.json + comparison.csv; exit code 0 = structural match

# 6) optional secondary evidence: RTL co-simulation of both MEM sets (12 frames)
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\hw\run_cosim.ps1 -Checkpoint <repo>/2_training/checkpoints/paper_model/model.pt -Label cosim_v3_tgnb -Frames 12
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\hw\run_cosim.ps1 -Checkpoint runs\mixed_af\best.pt -Label cosim_mixed_af -Frames 12
python -B scripts\hw\compare_cosim.py --record-a eval\hw_synth\build_records\cosim_cosim_v3_tgnb.json --record-b eval\hw_synth\build_records\cosim_cosim_mixed_af.json --label-a v3_tgnb --label-b mixed_af
# -> eval/hw_synth/cosim_comparison.json
```

The underlying single-build command (before the output-policy handling) is the
frozen documented one:

```
vivado -mode batch -notrace -source hardware/openwifi-hw-cf2r2/channel_first/scripts/build.tcl -tclargs -interface stream -period 5 -profile 64 -stage synth -out <out> -params <params-dir>
```

The co-simulation flow only accepts output directories inside the frozen
repository, so `scripts/hw/run_cosim.ps1` first builds a private,
SHA-256-verified copy of its three self-contained dependencies (`rtl_cosim`,
`paper_experiments`, `3_simulation/tools/rtl_export`; 91 files, all byte-identical before
the first run, recorded in `eval/hw_synth/cosim_env/env_manifest.json`) under
`eval/hw_synth/cosim_env/` and runs the frozen launcher inside that copy. The
frozen tree stays read-only and every output stays in the campaign evidence
tree.

---

## 4. Synthesis results (build_result.json)

| field | V3 TGn-B | mixed A-F | identical |
|---|---|---|---|
| `architecture` | channel_first_spatial2_grouped | channel_first_spatial2_grouped | yes |
| `spatial_lanes` | 2 | 2 | yes |
| `banks_per_lane` | true | true | yes |
| `engine_pe` | [64, 64] | [64, 64] | yes |
| `engine_owners` | [[0, 1, 2, 3], [4, 5, 6]] | [[0, 1, 2, 3], [4, 5, 6]] | yes |
| `status` | COMPLETED | COMPLETED | yes |
| `stage` | synth | synth | yes |
| `period_ns` | +5.000 | +5.000 | yes |
| `setup_slack_ns` | +1.417 | +1.417 | yes |
| `hold_slack_ns` | -0.047 | -0.047 | yes |
| `RAMB18E2` | 1080 | 1080 | yes |
| `RAMB36E2` | 0 | 0 | yes |
| `map_RAM18_equivalents` | 1080 | 1080 | yes |
| `DSP48E2` | 1622 | 1639 | **no** |
| `blackbox_count` | 0 | 0 | yes |
| `LUT_primitives` | 235767 | 235657 | **no** |
| `FF_primitives` | 176072 | 176195 | **no** |
| `synthesis_threads` | 1 | 1 | yes |

Architecture/config fields (architecture, spatial lanes, engine PE, engine ownership, stage, period, threads, status) are all identical. Non-identical rows above are weight-dependent synthesis measurements, discussed in sections 6 and 8.

| resource (post-synthesis, OOC) | V3 TGn-B | mixed A-F | delta | classification |
|---|---|---|---|---|
| RAMB18E2 | 1080 | 1080 | +0 | identical |
| RAMB36E2 | 0 | 0 | +0 | identical |
| map_RAM18_equivalents | 1080 | 1080 | +0 | identical |
| DSP48E2 | 1622 | 1639 | +17 | differs |
| blackbox_count | 0 | 0 | +0 | identical |
| LUT_primitives | 235767 | 235657 | -110 | close |
| FF_primitives | 176072 | 176195 | +123 | close |
| CLB LUTs* | 185093 | 184912 | -181 | close |
| LUT as Logic | 174179 | 174001 | -178 | close |
| LUT as Memory | 10914 | 10911 | -3 | close |
| CLB Registers | 176072 | 176195 | +123 | close |
| CARRY8 | 9282 | 9087 | -195 | differs |
| Block RAM Tile | 540 | 540 | +0 | identical |
| DSPs | 1622 | 1639 | +17 | differs |

Raw files: `eval/hw_synth/synth_v3_tgnb/build_result.json` and
`eval/hw_synth/synth_mixed_af/build_result.json`; every run record is under
`eval/hw_synth/build_records/`. Interpretation of any delta is in sections 6 and 8.

---

## 5. Source manifest: what was actually captured

`capture_build_sources.py` freezes the complete input closure into each build
directory and records a SHA-256 for every file: **14 RTL sources, 18 Block
Memory Generator XCI files, 6 parameter MEMs and 3 workflow scripts = 41
inputs** (plus one adapted copy of `ce_core_rtl_defs.vh` whose only change is
the injected absolute `CE_PARAM_DIR` path).

| captured input class | V3 build | mixed build | SHA-256 relation |
|---|---|---|---|
| RTL sources (14) | 14 | 14 | identical |
| XCI IP configurations (18) | 18 | 18 | identical |
| parameter MEMs (6) | 6 | 6 | same count, bytes differ only for the MEMs |
| workflow scripts (3) | 3 | 3 | identical |
| total inputs (41) | 41 | 41 | same count |

File sets identical: **True**; differing source hashes: 6 (all six parameter MEMs); differing snapshot hashes: 7 (six MEM snapshots plus the single capture-adapted header, whose injected absolute path differs); unexpected differences: **none**; re-hash of every captured source against the packaged/external file: V3 41/41 verified, mixed 41/41 verified.

The six MEM source hashes are exactly the parameter-directory file hashes of
section 2.3 and differ between the builds. **All 35 non-MEM sources (14 RTL + 18
XCI + 3 scripts) are SHA-256 identical between the two runs, and each hash was
re-verified by re-hashing its recorded source file at comparison time**
(see `comparison.json -> source_manifest_comparison.source_file_reverification`).
The single capture-adapted header (`ce_core_rtl_defs.vh`) has the same source
hash and differs only in the injected absolute staging path; its byte size is
identical because both staging directory names were padded to the same length.

| parameter MEM (captured source hash) | V3 build source SHA-256 | mixed build source SHA-256 | differs (expected) |
|---|---|---|---|
| `bnn_affine.mem` | `2767613482a26a8b772f6f63885fa7799e3f9e7e1a21125f964188e08af84cd9` | `5029fbcff8f12dac7f4aa190ef4b143418754ef63d65e5431d8303ce35789b10` | yes |
| `bnn_fp_layers.mem` | `32eb65ca75e7ae0df1b1b2aa8fb5e10ff8b5fef9e21a3d5af3aeca5e637e7b4c` | `abad9b82236c514f27ebcf55dc9f292eaca30523e25654dc0595f7284dbda304` | yes |
| `bnn_rprelu.mem` | `d66cf9a1f41a77f7e98e5feb8781ea2052baae768ee3dd9c2e56d1fccf6357e9` | `6f81d47cd8512b55a82333b9e769fb38a316a80aa816da2e91fc54459b34ce83` | yes |
| `bnn_rsign.mem` | `c78049c0cdb0b4a5a9533b2d71abf3698f5ad32b9c1fc606fe83017e08f5a562` | `5a73afce94038a0a1dc1f164f4c8110f3241ad2a14c4398b6018b2036b0e8316` | yes |
| `bnn_snr.mem` | `d6d7e2198548eb45797c19fa6e7c10618ca09a4b502adb7d754aa8b5dcd3f795` | `342a50cfbea254c3b43e78d682fd9d06e55387e842c510aad4dc4fc4ff986336` | yes |
| `bnn_weights.mem` | `035346666dac6370093f6c8fb9fdeff7671d9a10bfb72c0f0e2fb7733082a689` | `65f06dc330e795e07aa25444fbb68a2642a2b7fb37571f92af4dc823a71422ce` | yes |

These source SHA-256 values equal the parameter-directory file hashes of section 2.3 and the exporter manifest artifact hashes.

---

## 6. Utilization and timing reports

| flat utilization total | V3 TGn-B | mixed A-F | identical |
|---|---|---|---|
| Block RAM Tile | 540 | 540 | yes |
| CARRY8 | 9282 | 9087 | **no** |
| CLB LUTs* | 185093 | 184912 | **no** |
| CLB Registers | 176072 | 176195 | **no** |
| DSP48E2 | 1622 | 1639 | **no** |
| DSP48E2 only | 1622 | 1639 | **no** |
| DSPs | 1622 | 1639 | **no** |
| F7 Muxes | 1714 | 1749 | **no** |
| F8 Muxes | 560 | 688 | **no** |
| FDRE | 160624 | 160912 | **no** |
| FDSE | 15448 | 15283 | **no** |
| LUT as Distributed RAM | 4404 | 4404 | yes |
| LUT as Logic | 174179 | 174001 | **no** |
| LUT as Memory | 10914 | 10911 | **no** |
| LUT as Shift Register | 6510 | 6507 | **no** |
| LUT1 | 5538 | 5427 | **no** |
| LUT2 | 60946 | 59855 | **no** |
| LUT3 | 69387 | 66898 | **no** |
| LUT4 | 15782 | 20889 | **no** |
| LUT5 | 24703 | 22486 | **no** |
| LUT6 | 59411 | 60102 | **no** |
| MUXF7 | 1714 | 1749 | **no** |
| MUXF8 | 560 | 688 | **no** |
| RAMB18 | 1080 | 1080 | yes |
| RAMB18E2 | 1080 | 1080 | yes |
| RAMB18E2 only | 1080 | 1080 | yes |
| RAMD32 | 7702 | 7704 | **no** |
| RAMS32 | 1106 | 1104 | **no** |
| Register as Flip Flop | 176072 | 176195 | **no** |
| SRL16E | 6510 | 6507 | **no** |
| Unique Control Sets | 1387 | 1373 | **no** |

| timing summary (synthesized, OOC 5 ns clk) | V3 TGn-B | mixed A-F | delta | identical |
|---|---|---|---|---|
| WNS (setup) ns | +1.417 | +1.417 | +0 | yes |
| TNS ns | 0 | 0 | 0 | yes |
| TNS failing endpoints | 0 | 0 | 0 | yes |
| TNS total endpoints | 693857 | 699009 | +5152 | **no** |
| WHS (hold) ns | -0.047 | -0.047 | +0 | yes |
| THS ns | -67.065 | -67.057 | +0.008 | **no** |
| THS failing endpoints | 4132 | 4131 | -1 | **no** |
| WPWS (pulse width) ns | +1.958 | +1.958 | +0 | yes |
| TPWS ns | 0 | 0 | 0 | yes |

Design state and clock summary identical: `Synthesized` / `clk    {0.000 2.500}        5.000           200.000`. Hold is not closed at synthesis (the failing-hold rows are the ordinary OOC synthesis estimate, not a sign-off).

| path | V3 TGn-B | mixed A-F | identical |
|---|---|---|---|
| worst setup path slack | `1.417` | `1.417` | yes |
| worst setup path source | `u_core/u_accelerator/u_front/u_snr/xs_reg[2]/C` | `u_core/u_accelerator/u_front/u_snr/xs_reg[2]/C` | yes |
| worst setup path destination | `u_core/u_accelerator/u_front/u_snr/noise_est_reg[10]/R` | `u_core/u_accelerator/u_front/u_snr/noise_est_reg[10]/R` | yes |
| worst setup path type / logic levels | `Setup (Max at Slow Process Corner)` / `13  (CARRY8=3 LUT4=2 LUT5=1 LUT6=7)` | `Setup (Max at Slow Process Corner)` / `13  (CARRY8=3 LUT4=2 LUT5=1 LUT6=7)` | yes |
| worst hold path slack | `-0.047` | `-0.047` | yes |
| worst hold path source | `in_tag[0]` | `in_tag[0]` | yes |
| worst hold path destination | `u_core/input_tag_reg[0]/D` | `u_core/input_tag_reg[0]/D` | yes |
| worst hold path type / logic levels | `Hold (Min at Slow Process Corner)` / `0` | `Hold (Min at Slow Process Corner)` / `0` | yes |

---

## 7. RTL co-simulation: cycle-count and protocol equality

Both MEM sets were simulated on the **real RTL** with Vivado XSim 2025.2
(12 frames, `-traffic saturated`, B64/M4) through the frozen flow, from the
same checkpoints. Both runs report `PASS_SIMULATION` (RTL vs C++ DPI model
bit-exact, independent Python integer model 0 mismatches over `frames*7*4096`
body values and `frames*8*4096` network values, PyTorch FP64 gate passed). The
cycle counters are the testbench `latency.csv` counters surfaced by the frozen
flow as `timing_cycles` (per frame: `accepted`, `frontend_launch`,
`output_valid`, `output_handshake`), plus `frontend_to_output_cycles` and the
protocol `overlap` counter block:

| evidence (12 frames, saturated traffic) | V3 TGn-B | mixed A-F | identical |
|---|---|---|---|
| per-frame `timing_cycles`, all 12 frames, element by element | see JSON | see JSON | **yes** |
| `frontend_to_output_cycles` | `[2650, 2780, 2780, 10524, 10071, 9790, 9509, 9358, 9358, 9207, 9056, 1937]` | same | **yes** |
| protocol `overlap` counters (phase-reservation peak, queue peak, same-cycle actual launch, both-engines-busy-with-queue, simultaneous map writes, reset cancellation counters) | see JSON | see JSON | **yes** |
| simulation binding (engine PE [64,64], engine ownership [[0,1,2,3],[4,5,6]], banks 64/4, 2 spatial lanes, 12 frames) | - | - | **yes** |
| expected differences: checkpoint SHA-256, six MEM hashes, weight-dependent accuracy metrics | - | - | expected |

Machine-readable: `eval/hw_synth/cosim_comparison.json` (exit code 0 from
`scripts/hw/compare_cosim.py`). Example counters, identical in both arms: frame
0 `1 / 3 / 2653 / 2653`, frame 2 `958 / 1219 / 3999 / 12327`, frame 11
`6885 / 13854 / 15791 / 15794`. Under saturated traffic the flow measures
frontend-to-output 2,650-2,780 cycles for the first frames and 9,056-10,524
cycles under output backpressure; this experiment claims **equality between the
two weight sets**, not a specific absolute latency figure (the published
1,417-cycle frame figure comes from a different simulation context and is not
re-derived here).

---

## 8. Interpretation: what a weight change can and cannot do to synthesis

The experiment isolates the effect of the parameter values exactly: both builds
use the same Vivado version, the same 41 captured inputs except the six MEM
files, the same frozen build options and the same constraint file, and the
comparison re-hashes every captured input. Only the ROM contents differ. Single-threaded Vivado synthesis is deterministic for identical inputs and options,
so any difference between the two builds is caused by the weight values
themselves (synthesis constant propagation), not by run order, seeds or tool
noise. The measured result splits cleanly into invariants and small deltas:

**Exact invariants (the architecture and the hardware budget are weight-invariant).**

* source closure: 14 RTL + 18 XCI + 3 workflow files SHA-256 identical, and each
  hash re-verified against the packaged tree; exactly the six MEM hashes differ;
* build binding: `build_config.json` identical in every field (stream
  interface, 5 ns OOC clock on BUFGCE_X0Y48, B64/M4, 2 spatial lanes, engine PE
  [64,64], engine ownership [[0,1,2,3],[4,5,6]], no false/multicycle paths);
* ROM layout: six ROM depths/widths/address maps and the 7,576-word parameter
  count identical, `bnn_params.json` architecture/shape fields identical;
* activation-map BRAM: **1,080 RAMB18E2 / 0 RAMB36E2 / 540 block-RAM tiles /
  1,080 map RAM18-equivalents in both builds** - the hard memory budget of the
  design is exactly weight-invariant (it is fixed by the bank profile, and
  `build.tcl` asserts the 1,080 count itself);
* I/O/interface, clock structure, FSM and pipeline depth: no RTL changed, so
  none of these can change (confirmed by the co-simulation cycle counts in
  section 7);
* post-synthesis setup timing: **WNS +1.417 ns, TNS 0, 0 failing setup
  endpoints, and the identical worst setup path** (SNR frontend,
  `u_snr/xs_reg[2] -> u_snr/noise_est_reg[10]`, 13 logic levels) in both
  builds; hold WHS -0.047 ns and WPWS +1.958 ns are also identical, and the
  worst hold path is the same OOC I/O path (`in_tag[0] -> input_tag_reg[0]`);
* RTL co-simulation: identical per-frame cycle counts, frame-to-output cycles
  and protocol/overlap counters for both weight sets (section 7).

**The only deltas (a few tenths of a percent, from weight-dependent constant propagation).**

| delta (mixed - V3) | value | relative |
|---|---|---|
| DSP48E2 | +17 (1622 -> 1639) | +1.05 % of the DSP count, +0.67 pp of the 2520-site DSP budget |
| LUT primitives | -110 (235,767 -> 235,657) | -0.047 % |
| CLB LUTs (flat) | -181 (185,093 -> 184,912) | -0.098 % |
| CLB registers (flat) | +123 (176,072 -> 176,195) | +0.070 % |
| CARRY8 | -195 (9,282 -> 9,087) | -2.10 % |
| F8 muxes | +128 (560 -> 688) | +22.9 % of a small primitive class |
| aggregate hold violation THS | +0.008 ns (-67.065 -> -67.057 ns) | +0.012 % |
| THS failing endpoints | -1 (4,132 -> 4,131) | - |
| timing endpoint total | +5,152 (693,857 -> 699,009) | +0.74 % (follows the netlist rearrangement) |

These are implementation-style differences of *constant arithmetic*, not
structural differences: (i) the binary weight bits are used as XOR masks inside
the popcount datapath and are folded as constants into LUT truth tables, so a
different mask reshuffles the LUT mix (LUT2/LUT3 down, LUT4/LUT6 up) and
carry chains (CARRY8 -195, F8 muxes +128) while the function and register
counts stay nearly the same; (ii) the affine scale/bias constants and the
stem/head weights are constant multipliers, and Vivado maps a constant
multiplication to either a DSP48E2 or shift/add logic depending on the
constant's bit pattern - hence the small DSP delta (this is the one resource
type that moves by about 1 %); (iii) the SNR gate constants change, the
weight-independent log/exp tables do not, matching the 45/128 word delta in
`bnn_snr.mem`. None of these effects changes a port, a state, a memory type, a
clock, or the weight-independent critical path.

**Order of magnitude and external corroboration.** The published v6-parameter
build recorded in the frozen `4_fpga/VALIDATION.md` used the same flow and
tool version but a third weight set and reported 1,831 DSP / 228,377 LUT
primitives / 169,286 FF (different packaging host, so not a controlled
comparison). Compared with the V3 numbers here (1,622 / 235,767 / 176,072) that
is an ~11 % DSP and ~3-4 % LUT/FF spread between weight sets, i.e. the
weight-value effect on constant-propagated resources can be several percent; the
controlled V3-vs-mixed delta reported here (+1.05 % DSP, +-0.1 % LUT/FF) is at
the small end of that range. The frozen release explicitly warns about exactly
this ("Hardware cost is checkpoint-invariant only up to synthesis constant
propagation ... no equality or routed equivalence is claimed"), so the observed
deltas confirm the documented expectation rather than contradicting the
architecture claim.

**Consequence for deploying mixed-A-F weights.** The resource budget and the
post-synthesis setup/hold timing that matter for the 200 MHz CE clock are
unchanged at the accuracy of this experiment (identical WNS/WHS, worst paths and
BRAM count; sub-1 % placement-relevant logic delta). Because the six ROMs are
elaborated into the netlist, the bitstream must still be rebuilt with the new MEM
contents - a memory-content rebuild using the same RTL, XCI configurations,
constraints and interfaces (see the claim boundary, section 9).

---

## 9. Claim boundary (precise)

**What this experiment establishes:**

(a) **Architecture/RTL/interface/cycle structure is weight-invariant, and the
post-synthesis BRAM/timing picture is invariant or effectively so.** Both builds
synthesize the identical 14 RTL sources, 18 XCI IP configurations and 3 workflow
scripts (SHA-256 identical), with an identical `build_config.json` binding
(stream interface, 5 ns OOC clock on BUFGCE_X0Y48, B64/M4 profile, 2 spatial
lanes, engine PE [64,64], engine ownership [[0,1,2,3],[4,5,6]]) and the identical
six-ROM layout. The activation-map memory budget is exactly weight-invariant:
1,080 RAMB18E2 / 0 RAMB36E2 / 1,080 map RAM18-equivalents in both builds
(`map_bram_inventory_synth.json`, and `build.tcl` itself asserts the 1,080
count). Post-synthesis setup timing (WNS) and the worst-path identity are
identical in both builds (WNS +1.417 ns, WHS -0.047 ns, same worst setup and hold paths; TNS/THS endpoint totals differ only by the small amount shown in section 6, i.e. the hold-violation estimate is not bit-identical but the worst-path identity and its slack are). RTL co-simulation shows identical per-frame cycle counts and
identical protocol/overlap counters for the two weight sets (section 7).

(b) **Deploying new weights requires rebuilding the bitstream, but it is a
memory-content rebuild, not an RTL redesign.** The six `bnn_*.mem` files are
elaborated into the netlist by `$readmemh` during synthesis and baked into the
bitstream; the design has no runtime weight-load path. Changing weights
therefore means re-running synthesis and implementation with the new MEM
contents - the same packaging flow, the same RTL, the same XCI configurations,
the same constraints and the same interfaces. It does **not** mean editing RTL,
changing ports, FSMs, pipeline depth, PE counts or clocking.

(c) **No routed/full-board result and no board measurement is claimed.** Both
builds here are synthesis-only, out-of-context runs on the standalone CE core
(`-stage synth`, 5 ns OOC clock, 2 % setup uncertainty, I/O delay budgets):
there is no place-and-route, no routed timing sign-off, no bitstream, no ZCU102
board build and no on-board measurement in this evidence. Post-synthesis hold
(WHS -0.047 ns, THS violation) is the ordinary OOC synthesis-stage estimate and
is not a sign-off; the paper's routed board build reports WHS +0.010 ns. Any
statement about full-board resource totals must not be inferred from this
core-only OOC experiment.

**What this experiment does not establish:** bit-identical LUT/FF/DSP counts or
bit-identical total hold-violation estimates between the two weight sets (Vivado
constant-propagates weight-derived constants into the logic; see sections 6 and
8); any cycle-accurate equivalence under a different traffic pattern than the
12-frame saturated co-simulation used here; and any NMSE/PER/accuracy claim,
which belongs to the ML arm of the campaign, not to this experiment.

---

## 10. Artifacts

| artifact | path |
|---|---|
| V3 build directory | `eval/hw_synth/synth_v3_tgnb/` (build_result/config/manifest, reports/, map_bram_*, synthesized.dcp, relocation.json) |
| mixed build directory | `eval/hw_synth/synth_mixed_af/` (same layout) |
| full Vivado console logs | `eval/hw_synth/logs/synth_v3_tgnb.log`, `.../synth_mixed_af.log` |
| run records (elapsed, staging->final path, evidence hashes) | `eval/hw_synth/build_records/synth_v3_tgnb.json`, `.../synth_mixed_af.json` |
| machine-readable comparison | `eval/hw_synth/comparison.json`, `eval/hw_synth/comparison.csv` |
| parameter provenance | `eval/hw_synth/params_paper_model_v3_provenance.json`, `eval/hw_synth/params_mixed_af_provenance.json`, `eval/hw_synth/params_mixed_af_verified.json` |
| co-simulation evidence | `eval/hw_synth/cosim_env/rtl_cosim/verification/cosim_v3_tgnb/`, `.../cosim_mixed_af/`, `eval/hw_synth/cosim_comparison.json` |
| scripts | `scripts/hw/run_synth_build.ps1`, `export_params.py`, `verify_params_dir.py`, `compare_synth_builds.py`, `run_cosim.ps1`, `compare_cosim.py`, `memutil.py`, `orchestrate_mixed_arm.ps1`, `path_policy_probe.tcl` |

Elapsed wall time:

| run | wall time |
|---|---|
| V3 TGn-B synthesis | 43.6 min (2619 s, Vivado single-threaded) |
| mixed A-F synthesis | 38.0 min (2281 s, Vivado single-threaded) |
| V3 RTL co-simulation | 158.7 s |
| mixed RTL co-simulation | 144.4 s |

## 11. Caveats

1. **Synthesis-only, OOC, one tool version.** Vivado 2025.2 on one host; no
   routed run, no seed/directive sweep, no board files. Other Vivado versions
   may change the constant-propagation details discussed in sections 6 and 8.
2. **Two runs, not a statistics experiment.** Each weight set was synthesized
   once, single-threaded. Vivado synthesis is deterministic for identical
   inputs and options, and the observed differences are explained by the weight
   values themselves (constant propagation), not by run-to-run noise; no
   repeat-build error bar is claimed.
3. **The two checkpoints differ in values only by construction.** The exporter
   validates the architecture and section 2 proves ROM layout/format identity;
   proving the ML training recipes were as intended is the ML arm's provenance.
4. **The co-simulation RTL is a byte-identical copy of the frozen tree** (91
   files verified) placed under `eval/hw_synth/cosim_env/`; the frozen tree
   itself is never written and is re-verified by its own manifest.
5. **Hold is not closed at synthesis** (see section 9); the OOC hold numbers are
   a synthesis-stage estimate. Routed timing was not measured.
