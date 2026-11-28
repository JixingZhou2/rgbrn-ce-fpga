# Default model parameters (v6)

The six `bnn_*.mem` files in this directory are the **default** parameter set of the standalone
core flow (`channel_first/scripts/build.tcl`) and of the PS-based board flow
(`board_zcu102/build/build_zcu102.tcl`). They are the earlier **v6** checkpoint (the checkpoint of
the earlier `r1` channel-first build); byte-identical copies are kept in
`../../../channel_first/model/params_v6/`.

**The paper configuration is V3, not this default.** The TGn-B results of the paper and the
PS-free board bitstream use `../../../channel_first/model/params_v3/` (the PS-free build script
`board_zcu102/build/build_zcu102_jtag.tcl -weights v3` reads that directory, not this one). The
TGn A-F mixture weights (Sec. VI-G) are in
`../../../channel_first/model/params_mixed_af/`.

Do not mix parameter sets: the six files must come from the same checkpoint
(`bnn_weights.mem`, `bnn_rsign.mem`, `bnn_rprelu.mem`, `bnn_affine.mem`,
`bnn_fp_layers.mem`, `bnn_snr.mem`; 7,576 words total). To build with the V3 TGn-B checkpoint
instead, either pass `-params .../channel_first/model/params_v3` to `build.tcl` (standalone core)
or replace these six files with the V3 ones for a PS-based board build. See
`../../../channel_first/README.md` for details.
