# TGn A-F mixture weights (Sec. VI-G): model parameters

Six `$readmemh` MEM files exported from the RG-BRN checkpoint trained on the mixed TGn A-F data
(`mixed_af`, `6_experiments/tgn_af`), same word formats and ROM address map as the other
parameter sets:

```
bnn_weights.mem     2688 words x 64 bit
bnn_rsign.mem        896 words x 16 bit
bnn_rprelu.mem       896 words x 48 bit
bnn_affine.mem       960 words x 36 bit
bnn_fp_layers.mem   2008 words x 16 bit
bnn_snr.mem          128 words x 60 bit
```

Provenance (export manifest of the run `rtl_checkpoint_export_v1`, status PASS): checkpoint
`mixed_af/best.pt`, SHA-256 `127248e1db405153bf32ee5fbc33af6286f8822d70d6a8423181cdf758463480`;
the export recorded 7,576 parameter words, 0 saturations and `matches_canonical_parameters:
false` (the mixed set differs from the canonical set). SHA-256 of the six files as exported and
as stored here (byte-identical):

| file | SHA-256 |
|---|---|
| `bnn_weights.mem` | `65f06dc330e795e07aa25444fbb68a2642a2b7fb37571f92af4dc823a71422ce` |
| `bnn_rsign.mem` | `5a73afce94038a0a1dc1f164f4c8110f3241ad2a14c4398b6018b2036b0e8316` |
| `bnn_rprelu.mem` | `6f81d47cd8512b55a82333b9e769fb38a316a80aa816da2e91fc54459b34ce83` |
| `bnn_affine.mem` | `5029fbcff8f12dac7f4aa190ef4b143418754ef63d65e5431d8303ce35789b10` |
| `bnn_fp_layers.mem` | `abad9b82236c514f27ebcf55dc9f292eaca30523e25654dc0595f7284dbda304` |
| `bnn_snr.mem` | `342a50cfbea254c3b43e78d682fd9d06e55387e842c510aad4dc4fc4ff986336` |

Binding to the rebuilt board design (`jtm1`): after dropping blank lines and `//` comment lines
and stripping whitespace, the six files equal the images of the mixed-weight PS-free build
(`cf_config/params`); SHA-256 of the normalised text, first 12 hex digits in the order weights /
rsign / rprelu / affine / fp_layers / snr: `293fa68f439e`, `3a1158ff0de9`, `84d6def4d036`,
`9b16d137eab9`, `ead2d6926eca`, `0892f02c9e3e` (comparison made while packaging this repository).

## How to use

PS-free board build with these weights (needs the Viterbi IP licence):

```powershell
.\4_fpga\rebuild_board_psfree_mixed.ps1
```

Recorded builds with these weights:

* the run of this flow of 2026-11-24 (`jtm1`): verified on the board; setup timing at 200 MHz
  not met (WNS -0.172 ns, 2,541 failing endpoints, all in the CE clock domain; routed
  218,012 LUT / 219,186 FF / 1,748 DSP / 1,087 RAMB18;
  `6_experiments/mixed_weights/mixed_build_provenance.json`, endpoints in
  `5_board/bitstreams/ASSETS.md`).
  The A-F board outcomes were first produced with this bitstream. It is not timing-clean.
* a second implementation of its `opt_design` checkpoint (2026-11-26,
  `6_experiments/timing_closure`): all timing constraints met at 200 / 100 MHz (WNS 0.000 ns,
  WHS +0.006 ns, WPWS +0.500 ns); on the board it reproduced the A-F main-stage outcomes
  (4,800 packets) and the CSI read-back of three cases (`6_experiments/board_tc`).

The wrapper runs the first flow only; read the timing report of your own build.

Out-of-context core build with these weights:

```powershell
.\4_fpga\rebuild_core.ps1 -Stage synth `
  -Params .\hardware\openwifi-hw-cf2r2\channel_first\model\params_mixed_af
```

Keep all six files together; never mix parameter sets.
