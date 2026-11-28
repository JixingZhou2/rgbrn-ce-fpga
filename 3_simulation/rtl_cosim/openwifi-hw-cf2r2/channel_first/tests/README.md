# Development unit tests (not part of this co-simulation package)

The development workspace also contained Python unit tests for the grouped-engine
binding policy, the board/GUI integration and the `run.py` source-policy checks.
Those tests load files from the larger receiver/board trees (for example
`scripts/build.tcl`, `prepare_editable_board.py`, `validate_editable_gui_ref.py`
and the `openwifi-hw-cf2` project) that are **not** shipped in this self-contained
co-simulation package, so they are omitted here instead of shipping tests that
cannot run.

The numeric and protocol verification of the RTL in this package is performed by
`../sim/tb_cf_pipeline.sv` under `../scripts/verify.py`; see
`3_simulation/rtl_cosim/README.md` for the checks, artifacts and the command.
