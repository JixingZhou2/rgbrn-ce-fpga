# Gate-level cost and SAIF activity power (optional, OFF by default, NOT a basis of the paper)

This study is **not** part of the reproduction of any paper figure, table or claim and is not run by any repository entry point. It is kept as a record of what a post-route
gate-level simulation and an activity-based power estimate of the 200k-LUT receiver cost, so that nobody repeats it blindly. The paper's power figure is the measurement in
[`../power/`](../power/README.md); the vectorless Vivado estimates are given there as comparison.

What the records say (`records/*.json`, scrubbed copies of the workspace files):

* Gate-level (post-route + SDF) simulation of the receiver subtree: extraction and compilation were measured (about 7.6 min Vivado session, a 1.44 GB SDF file, a 203 MB functional netlist); elaboration
  did not complete under the memory available at the time; the full-scale 8 x 20 packet gate-level PER run is judged **NO-GO** (`summary.json`, `gatelevel_cost.json`, `behavioural_case_cost.json`).
* SAIF activity power with a native XSim SAIF of one packet applied to the routed `g3` (V3, PS) design: with Vivado's default hierarchy stripping 0 % of the nets match and the estimate is the vectorless 8.035 W;
  with `-no_strip` 3 % (18,655 of 653,406) of the nets match and the estimate is 10.678 W. Because of this coverage the 10.678 W is **not** a power figure of the design (`saif_power.json`).

The scripts (27 Tcl / Python / PowerShell helpers) and the generated artefacts (netlists up to 1.4 GB, SAIF files of about 100-120 MB, Vivado logs) are not distributed; the results above are
all the repository keeps. A reader who wants to repeat the flow needs the routed checkpoint of the `g3` build (`4_fpga/rebuild_board.ps1`), Vivado 2025.2 and a dedicated window of 10-16 GB of free memory (the recorded elaboration attempt ran out of memory at 6.57 GB working set while another Vivado held 10.9 GB).