@echo off
REM Elaboration command of the C++-in-RTL receiver simulation (Vivado XSim 2025.2).
REM Authored for this repository; the command line is that of the Vivado-generated script of the
REM research workspace.  scripts/system_error_rate_backend.py parses the "call" line below, replaces
REM --debug typical by --debug off, sets --snapshot and -sv_root for the private backend and runs it.
call xelab  --incr --debug typical --relax --mt 2 -L xil_defaultlib -L blk_mem_gen_v8_4_12 -L xbip_utils_v3_0_15 -L axi_utils_v2_0_11 -L xbip_pipe_v3_0_11 -L xbip_dsp48_wrapper_v3_0_7 -L mult_gen_v12_0_24 -L floating_point_v7_0_26 -L div_gen_v5_1_25 -L floating_point_v7_1_21 -L cmpy_v6_0_27 -L xlslice_v1_0_5 -L c_reg_fd_v12_0_11 -L c_addsub_v12_0_21 -L c_shift_ram_v12_0_20 -L xfft_v9_1_15 -L uvm -L unisims_ver -L unimacro_ver -L secureip -L xpm --snapshot dot11_tb_behav xil_defaultlib.dot11_tb xil_defaultlib.glbl -log elaborate.log -sv_lib dpi -sv_root ce_dpi
