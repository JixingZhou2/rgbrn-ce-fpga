# cesim_min - the minimal simulator tree of the C++-in-RTL PER backend

The paper's C++ full-PHY packet-error-rate (PER) campaigns run the *complete* openwifi/OpenOFDM 802.11 receiver
RTL in Vivado XSim and replace its channel estimator by the C++ model of the RG-BRN network through a DPI-C
call (`ce_core_dpi.sv` -> `ce_core_model.cpp`).  The research workspace did this inside a 327 MiB copy of the
openwifi hardware repository ("openwifi-hw-cesim", 6,250 files, 343,034,425 bytes).  The backend
(`../scripts/system_error_rate_backend.py`) opens only a small part of it.  **This directory is exactly that
part** (66 files, 1,119,954 bytes) plus the Vivado-regeneration recipe for the files that must not be
redistributed.

```
cesim_min/
  ce_dpi/                       ce_core.h, ce_core_model.cpp (C++ double CE model), ce_core_dpi.cpp (DPI glue),
                                ce_core_weights_s16mr_pc.h (default weights of `prepare`; the paper runs pass their own header)
  ip/openofdm_rx/
    LICENSE.txt                 OpenOFDM licence (Apache-2.0)
    verilog/                    40 receiver sources: 39 RTL/include files + the testbench dot11_tb.v
    ip_repo/<ip>/               9 IP definitions (.xci), 3 .coe tables, the divider wrapper div_gen.v, and
                                div_gen_xlslice_0_0_standin.v (RTL equivalent of one IP instance, see below)
  sim_template/                 compile lists (dot11_tb_vlog.prj, dot11_tb_vhdl.prj), compile.bat, elaborate.bat (authored for
                                this repository from the Vivado-generated scripts), 3 .mif memory images (plain data)
  tools/                        check_tree.py, prepare_cesim_min.py, trim_tools.py
  trim_manifest.json            every shipped file: sha256, bytes, role, origin in the full tree, identical-or-edited
  NOTICE.md                     licences of the shipped sources
```

## What the backend opens (and how this was established)

`system_error_rate_backend.prepare_backend()` does exactly four things with the simulator tree:

1. copies **every top-level file** of `ip/openofdm_rx/verilog/` into the private run snapshot and rewrites
   `cosim_defs.v`, `openofdm_rx_pre_def.v`, `ce_core_dpi.sv`, `dot11_tb.v`;
2. copies `ce_dpi/{ce_core.h, ce_core_model.cpp, ce_core_dpi.cpp}` and the weights header;
3. reads `sim_template/{dot11_tb_vlog.prj, dot11_tb_vhdl.prj, compile.bat, elaborate.bat}` and rewrites every
   quoted path of the two compile lists to the run snapshot (so each file in a compile list must exist);
4. copies `sim_template/*.mif` and the Vivado stock `xsim.ini`.

Nothing else of the 6,250-file tree is read (no board IP, no `adi-hdl`, no `testing_inputs`, no earlier result
directories, no Vivado project, no generated logs).  The list of compiled files is the one of the original
Vivado project (same files, same order).  Two tests make the statement checkable without Vivado:

```powershell
python -B 3_simulation/system_per_cpp/cesim_min/tools/check_tree.py            # static: every file named by the compile lists / includes / backend exists or is declared generated
python -B -m unittest discover -s 3_simulation/system_per_cpp/tests -v         # 22 tests incl. the complete `prepare_backend` run on a copy of this tree with a fake Vivado directory
```

`check_tree.py` classifies every file mention of the compile lists, includes and backend-named files: 86 present,
8 generated (Vivado simulation wrappers), 4 stock Vivado files (`glbl.v`, `busdef`, counted per mention),
1 external (Viterbi netlist), 0 missing.  The unit test
`test_prepare_cpp_estimator` / `test_prepare_original_openwifi_estimator` executes the whole preparation step
(file copies, testbench instrumentation, compile-list rewriting) for both estimators and checks that every
path of the rewritten compile lists exists and lies inside the run directory or the Vivado directory.  XSim
itself is *not* started by any of these tests.

## What is not shipped, and how you obtain it

| Not in Git | Why | How |
|---|---|---|
| 8 simulation wrappers `ip_repo/<ip>/sim/<ip>.v` or `.vhd` | AMD-generated HDL with AMD terms | `python -B tools/prepare_cesim_min.py` (Vivado `generate_target simulation` on the shipped `.xci`) |
| `viterbi_v7_0_funcsim.v` (Viterbi decoder functional-simulation netlist, about 4 MB) | AMD IP, licence required | `prepare_cesim_min.py` generates it with your licensed Vivado, or pass `--viterbi-funcsim FILE`, or set `RGBRN_VITERBI_FUNCSIM` to an existing netlist (checked, used as it is, never overwritten, so `--viterbi-funcsim` with a different netlist is then refused; if it names no file, the netlist is generated there) |
| `xsim.ini`, `glbl.v`, `data/rsb/busdef` | stock files of the Vivado install | taken from `$VIVADO` at prepare time (the workspace copies were the stock files: `glbl.v` byte-identical, `xsim.ini` identical apart from line endings) |
| the rest of the research tree (board IP, `adi-hdl`, `testing_inputs`, earlier BER sweeps, result dumps, logs) | not opened by this backend; 327 MiB | not needed; see "Upstream" |

```powershell
$env:VIVADO = '<directory that contains bin\vivado.bat, Vivado 2025.2>'
python -B 3_simulation/system_per_cpp/cesim_min/tools/prepare_cesim_min.py            # wrappers + Viterbi netlist (needs a Viterbi licence)
python -B 3_simulation/system_per_cpp/cesim_min/tools/prepare_cesim_min.py --status   # what exists / is missing
python -B 3_simulation/system_per_cpp/cesim_min/tools/check_tree.py --require-generated
```

The Vivado step was **not executed** while this directory was packaged (no Vivado job was allowed on the
packaging host); its Tcl mirrors `3_simulation/full_receiver_per/run_rtl_per.py`, whose Vivado steps were
executed.  `prepare_cesim_min.py --dry-run` prints both Tcl scripts.  Vivado works on a copy of `ip/` in the
scratch folder (`--work`, else a temporary folder), because it rewrites `.xci` files and writes AMD products next to
the IP definitions; only the eight wrappers, the netlist and `ip_sim_generated.json` (all git-ignored) are written
into `cesim_min/`.

## Deliberate differences from the research tree

1. `sim_template/*.prj, *.bat` are authored (same file list, same compile order, same command lines; relative
   paths of this tree; `@VIVADO@` and `@VITERBI_FUNCSIM@` tokens substituted by the backend).  The originals
   were generated by Vivado inside the project directory `openofdm_rx.sim/sim_2/behav/xsim` (the name `*.sim/`
   is git-ignored in this repository).
2. The wrapper of the IP instance `div_gen_xlslice_0_0` (a bit slice, `Dout = Din[55:24]`) is replaced by the
   RTL equivalent `div_gen_xlslice_0_0_standin.v` (copy of the file used by the board flow in
   `hardware/openwifi-hw-cf2r2/ip/openofdm_rx/board_zcu102/`).  A combinational slice cannot change a result;
   the check of equal packet outcomes against the as-run IP wrapper has **not** been made.
3. `cosim_defs.v`: the macro `CE_DATA_DIR` held a workstation path; it is `"./"` here.  No compiled file uses
   the macro and the backend rewrites the whole file for every run.
4. The Viterbi netlist of the research run was generated with Vivado 2024.2 (core `viterbi_v9_1_18`, header of
   the file).  `prepare_cesim_min.py` generates it with the Vivado that you use (2025.2 is the version this
   repository targets), so the Viterbi core revision can differ.  Equality of the packet outcomes with the
   recorded campaign has not been checked.
5. `ce_dpi/ce_core_weights_s16mr_pc.h` is the early v6 export that the backend uses when `--weights-header` is
   omitted (byte-identical to `ce_core_weights_s16mr_pc_v6.h` of the full tree).  Every paper campaign passes its
   own header (`--method-specs` -> `weights`).

`python -B tools/trim_tools.py diff --upstream <full tree>` compares every shipped file with a copy of the full
tree: 60 of the 66 files are byte-identical to their upstream counterpart, `cosim_defs.v` is edited (item 3), and
the five authored files (items 1-2) are marked `authored` in `trim_manifest.json`.

## Comments kept as recorded

The header comments of `ip/openofdm_rx/verilog/ce_core_dpi.sv` and `chan_est_nn.v` name an interface note of the research workspace
that is not shipped (the interface itself is the port list of `ce_core_dpi.sv`), and the comment at the `enb` port in `dot11.v` is a
working note on a simulator fix.  The files are not edited, because `trim_manifest.json` binds their SHA-256.

## Upstream

The research tree is a copy of the openwifi hardware repository (`open-sdr/openwifi-hw`, AGPL-3.0), in which
`ip/openofdm_rx` - an empty submodule shell upstream (`open-sdr/openofdm`) - was filled with the complete OpenOFDM
`verilog/` sources, and in which the channel estimator was wrapped for the C++ model (workspace note
`README_openwifi_cesim.md`): `chan_est.v` keeps its code but is renamed `chan_est_orig`; the wrapper
`chan_est_nn.v` takes the name `chan_est`; `ce_core_dpi.sv` is the DPI-C implementation of the `ce_core`
interface; `cosim_defs.v` carries the switches (`CE_EN`, `CE_HT_KEEP`, ...); `dot11_tb.v` gained two `include`
lines and a probe that writes `ce_probe.txt` / `ce_shadow_h.txt`; `common_defs.v` got an include guard.  That note
states that `equalizer.v`, `dot11.v` and the Vivado Tcl were left unchanged.  The copy carries no Git metadata and the
note names no upstream commit, so **no upstream commit pin can be given**; the shipped files are themselves the
reference.  Every file the backend needs is in this directory, so nothing has to be fetched from upstream to
run the backend; fetch the upstream repositories only if you want the unrelated parts (board IP, drivers).
