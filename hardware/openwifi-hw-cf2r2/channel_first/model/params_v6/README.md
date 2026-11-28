# v6 model parameters (earlier checkpoint; default of the in-tree flows)

Six `$readmemh` MEM files exported from the v6 RG-BRN checkpoint that was used for the earlier
channel-first build (`r1`) of the project:

```
bnn_weights.mem     2688 words x 64 bit
bnn_rsign.mem        896 words x 16 bit
bnn_rprelu.mem       896 words x 48 bit
bnn_affine.mem       960 words x 36 bit
bnn_fp_layers.mem   2008 words x 16 bit
bnn_snr.mem          128 words x 60 bit
```

**The paper configuration is V3** (`../params_v3/`): the paper's TGn-B NMSE/PER results and the
PS-free board bitstream with all board tests use the V3 images. v6 is kept because it is the
default parameter set of the in-tree build scripts and of the recorded validation runs
(`4_fpga/VALIDATION.md`).

Provenance: copied from the channel-first project's validated parameter snapshot
(channel-first `validation/s1/model/params`, six MEMs, 203,555 bytes total). The byte-identical
default copies live in `../../ip/openofdm_rx/verilog/bnn_params/`, which is where the PS-based
and standalone-core build flows read them from unless `-params` is given.

Keep all six files together: the ROM address map (`ce_core_rtl_defs.vh`) and the gate tables in
`bnn_snr.mem` are part of the format; a partial or mixed set is not a valid model. See
`../README.md` and `../../channel_first/README.md` for the V3 alternative and how to switch.

Licence: CC-BY-4.0, like all weight images and checkpoints of the repository (`NOTICE.md` at the
repository root); these are the authors' model parameters, not third-party data.
