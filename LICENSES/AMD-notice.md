# AMD / Xilinx notice

This repository uses, but does not redistribute, tools and IP of Advanced Micro Devices, Inc. (AMD, formerly Xilinx, Inc.):

* **Vivado / XSim 2025.2 and Vitis 2025.2** are the user's own installations; nothing of them is copied here.
* **IP customisation inputs** (`.xci`, `.coe`) of the free `blk_mem_gen`, `xfft`, `div_gen`, `complex_multiplier` IP and of the
  Viterbi decoder are shipped as configuration inputs so that users regenerate the IP products with their own licensed Vivado. The
  JTAG-to-AXI master (`jtag_axi`) and the other block-design IP of the board platform are created by the Tcl scripts on the user's
  installation. The AMD-generated products (simulation models, netlists, synthesised checkpoints, bitstreams, `.xsa`, `psu_init`
  sources) are **not** shipped and remain under the applicable AMD terms.
* **Viterbi decoder IP** needs an AMD licence for any flow that synthesises or simulates the full receiver (full-receiver RTL PER,
  C++ PER campaigns, board bitstream builds). The standalone channel-estimator core and its co-simulation need none.
* **Embedded software driver sources** (the I2C driver files in `6_experiments/power/ps_app/src/iicps/`; `main.c`, `startup.S`, the linker scripts and the hal stubs are the authors' own) keep their original AMD / Xilinx copyright
  headers and `SPDX-License-Identifier: MIT` lines; the licence text is [`MIT-AMD-iicps.txt`](MIT-AMD-iicps.txt).
* `hardware/openwifi-hw-cf2r2/ip/openofdm_rx/ip_repo/div_gen_new/src/div_gen.v` (and its copy in `3_simulation/system_per_cpp/cesim_min/`) is a Vivado-generated wrapper taken unchanged from the upstream receiver tree and keeps its AMD header. It is the one Vivado-generated netlist file that is shipped.
* Captured Vivado `help` text is not shipped; the scripts that print it are in `5_board/harness/api_help/`.
* The **bitstreams** of the board experiments are products of Vivado 2025.2 that embed AMD IP (the JTAG-to-AXI master and others; the
  full designs also the Viterbi decoder). They are **not distributed**, neither in git nor as release assets (`NOTICE.md`, section 4);
  `release/assets.json` only records their hashes.

Trademarks (AMD, Xilinx, Vivado, Zynq, ZCU102, MATLAB, WLAN Toolbox) belong to their owners.
