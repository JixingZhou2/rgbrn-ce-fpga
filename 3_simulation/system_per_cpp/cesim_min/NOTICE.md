# NOTICE - licences of the files in cesim_min

**Licence assignment.**  The assignment below follows
`LICENSES/README.md` and the repository-level `NOTICE.md`; where this file and those disagree, the
repository-level documents win.

| Files | Origin | Licence |
|---|---|---|
| `ip/openofdm_rx/verilog/`: `chan_est_orig.v`, `divider.v`, `dot11_setting_agent.v`, `fifo_sample_delay.v`, `mv_avg.v`, `mv_avg_dual_ch.v`, `openofdm_rx.v`, `openofdm_rx_s_axi.v`, `phy_len_calculation.v`, `running_sum_dual_ch.v`, `signal_watchdog.v` | openwifi-hw; the headers name the upstream authors (`xianjun.jiao@imec.be`, `putaoshu@msn.com`) | GNU AGPL-3.0 (`LICENSES/openwifi-AGPL-3.0.txt`) |
| `ip/openofdm_rx/verilog/`: `bits_to_bytes.v`, `calc_mean.v`, `common_defs.v`, `common_params.v`, `complex_mult.v`, `complex_to_mag.v`, `complex_to_mag_sq.v`, `deinterleave.v`, `delayT.v`, `demodulate.v`, `descramble.v`, `dot11.v`, `dot11_tb.v`, `equalizer.v`, `ht_sig_crc.v`, `ofdm_decoder.v`, `openofdm_rx_git_rev.v`, `openofdm_rx_pre_def.v`, `phase.v`, `rot_after_fft.v`, `rotate.v`, `stage_mult.v`, `sync_long.v`, `sync_short.v` | OpenOFDM receiver tree (no licence header in the files) | Apache-2.0 (`ip/openofdm_rx/LICENSE.txt`) |
| modification notices | `openofdm_rx.v`, `dot11.v`, `dot11_tb.v`, `equalizer.v` were changed by the authors for the channel-estimator integration and carry a notice in line 1 | licence of the file as above |
| `ip/openofdm_rx/verilog/dpram.v` | `sv-dpram` by Kenneth Wilke (ISC-style notice in the file header, kept) | ISC |
| `ip/openofdm_rx/verilog/crc32.v` | OutputLogic.com generator; the copyright statement in the header must remain | as stated in the file header |
| `ce_dpi/ce_core_dpi.cpp`, `ce_core.h`, `ce_core_model.cpp`, `verilog/ce_core_dpi.sv`, `verilog/chan_est_nn.v`, `verilog/cosim_defs.v` | this project (C++ channel-estimator model and its DPI-C co-simulation wrapper) | Apache-2.0; `chan_est_nn.v`, `ce_core_dpi.sv`, `cosim_defs.v` are instantiated inside the AGPL receiver and are conveyed with it |
| `ce_dpi/ce_core_weights_s16mr_pc.h` | this project (trained weights of the C++ model, as a C header) | CC-BY-4.0, like all weights and checkpoints (repository-level `NOTICE.md`) |
| `ip/openofdm_rx/ip_repo/**/*.xci`, `*.coe` | AMD IP customisation files (IP definitions and coefficient tables) | redistributed as configuration inputs only; the IP itself and every generated product remain under the AMD licence terms of the Vivado installation that generates them |
| `ip/openofdm_rx/ip_repo/div_gen_new/src/div_gen.v` | Vivado block-design wrapper (AMD notice in the header, kept) | AMD notice in the file |
| `ip_repo/div_gen_new/src/div_gen_xlslice_0_0_standin.v`, `sim_template/*.prj, *.bat` | authored in this repository | Apache-2.0 |
| `sim_template/*.mif` | memory images generated from the `.coe` tables | data derived from the AMD-IP table inputs; plain bit patterns |

Not redistributed (AMD terms): IP simulation wrappers, the Viterbi functional-simulation netlist, `glbl.v`,
`xsim.ini`.  `prepare_cesim_min.py` creates or copies them from the user's own Vivado installation; the Viterbi
decoder needs an AMD licence.  A simulation snapshot or bitstream built from these AGPL sources is subject to the
AGPL conveyance rules (source offer).
