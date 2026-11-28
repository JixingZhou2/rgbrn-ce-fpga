@echo off
REM Compile commands of the C++-in-RTL receiver simulation (Vivado XSim 2025.2).
REM Authored for this repository; the command lines are those of the Vivado-generated scripts of the
REM research workspace.  scripts/system_error_rate_backend.py only parses the two "call" lines below
REM and runs them itself (it never executes this file).
call xvlog  --incr --relax -L uvm -prj dot11_tb_vlog.prj -log xvlog.log
call xvhdl  --incr --relax -prj dot11_tb_vhdl.prj -log xvhdl.log
