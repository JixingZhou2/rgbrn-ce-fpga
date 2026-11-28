// SPDX-License-Identifier: Apache-2.0
//=============================================================================
// ce_core_rtl_defs.vh -- shared definitions of the RTL channel-estimation core (ce_core_rtl.v),
// its simulation trace (ce_core_trace.vh), the behavioural model (ce_core_bhv.sv) and the
// cross-checker in ce_core_dpi.sv (ce_core_xcheck.svh).
//=============================================================================
`ifndef CE_CORE_RTL_DEFS_VH
`define CE_CORE_RTL_DEFS_VH

//---------------------------------------------------------------------------
// network parameter files (claude_work/rtlce/params/export_rtl_params.py)
//   directory with a trailing '/'. The default is relative to the run directory of the tool:
//   simulation: the xsim run directory <project>/openofdm_rx.sim/sim_N/behav/xsim
//   synthesis (SYNTHESIS defined): the project run directory <project>/openofdm_rx.runs/<run>, e.g. synth_1
//   both -> ip/openofdm_rx/verilog/bnn_params/
//   (override: define CE_PARAM_DIR before this file is read, e.g. xvlog -d / Vivado "Verilog options" /
//    synth_design -verilog_define, as the non-project synthesis scripts do with an absolute path)
//---------------------------------------------------------------------------
`ifndef CE_PARAM_DIR
  `ifdef SYNTHESIS
    `define CE_PARAM_DIR "../../../verilog/bnn_params/"
  `else
    `define CE_PARAM_DIR "../../../../../verilog/bnn_params/"
  `endif
`endif

// word widths / fraction bits of the parameter files (= export_rtl_params.py defaults;
// regenerate the files and change these together)
`define CE_PW_ACT     16   // beta, gamma, zeta, conv bias, stem/head bias, mu, gate_s : Q6.10
`define CE_PF_ACT     10
`define CE_PW_SLOPE   16   // RPReLU slope                                           : Q5.11
`define CE_PF_SLOPE   11
`define CE_PW_SCALE   20   // conv scale (alpha*BN) and bn_out scale                 : Q4.16
`define CE_PF_SCALE   16
`define CE_PW_W       16   // stem / head weights                                    : Q4.12
`define CE_PF_W       12
`define CE_PW_FP      16   // word width of bnn_fp_layers.mem (= max(CE_PW_W, CE_PW_ACT))

// ROM depths (words)
`define CE_NL         14            // binary conv layers: L = 2b block b conv1, L = 2b+1 block b conv2
`define CE_ROM_W      (14*64*3)     // bnn_weights.mem   64 bit, addr (L*64 + o)*3 + t, bit c = input channel c (1 = +1)
`define CE_ROM_RS     (14*64)       // bnn_rsign.mem     beta,               addr L*64 + c
`define CE_ROM_ACT    (14*64)       // bnn_rprelu.mem    {gamma, zeta, slope}, addr L*64 + c
`define CE_ROM_AFF    (15*64)       // bnn_affine.mem    {scale, bias},      addr L*64 + c (L = 14: bn_out)
`define CE_ROM_FP     2008          // bnn_fp_layers.mem stem / head / gate
// bnn_fp_layers.mem address map
`define CE_FP_STEM_W  0             // (o*4 + c)*5 + t      o 0..63, c 0..3 (H1r H1i H2r H2i), t 0..4 -> tone n+t-2
`define CE_FP_STEM_B  1280          // 0x500 + o
`define CE_FP_HEAD_W  1344          // 0x540 + (o*66 + c)*5 + t   o 0..1, c 0..63 bn_out, 64/65 g*base (re, im)
`define CE_FP_HEAD_B  2004          // 0x7d4 + o
`define CE_FP_MU      2006          // 0x7d6  gate: g = sigmoid((snr_feat_dB - mu) / gate_s)   (Q6.10: network only;
`define CE_FP_GS      2007          // 0x7d7   the estimator / gate uses the exact values of bnn_snr.mem)

// fixed-point formats of the network datapath (ce_core_rtl.v) = C++ CE_MODE_FIXED (ce_core_model.cpp CE_FX_* /
// CE_FW_*); change both together (the checker compares them with the C++ build, ce_fx_format)
`define CE_FX_ACT     10            // fraction bits of the activations (stem, affine, RPReLU, residual stream)
`define CE_FW_ACT     24            // activation word width
`define CE_FW_X       18            // network input x = H / rms, Q.12
`define CE_FW_BNO     20            // bn_out output f, Q.12
`define CE_FW_HEAD    20            // head output delta, Q.12

// bnn_snr.mem: SNR estimator + gate constants of ce_snr_pc (export_snr_params.py), 128 words, two's complement
// Q11.48 (value = int / 2^48), dB unless noted
`define CE_PW_SNR     60            // word width
`define CE_PF_SNR     48            // fraction bits (also the snr trace format)
`define CE_ROM_SNR    128
`define CE_SNR_NL     40            // logarithm iterations (factors 1 + 2^-i, i = 1..NL)
`define CE_SNR_NE     42            // exp2 iterations
`define CE_SNR_KDB    0             // 10 log10(2)
`define CE_SNR_TDB    0             // + i (i = 1..NL): 10 log10(1 + 2^-i)
`define CE_SNR_MU     64            // 0x40 mu
`define CE_SNR_TLN2   65            // 0x41 gate_s ln2 (dB per unit of t = (mu - snr) log2(e) / gate_s)
`define CE_SNR_GS     66            // 0x42 gate_s (checker / behavioural model)
`define CE_SNR_FMT    67            // 0x43 CE_PF_SNR << 16 | CE_SNR_NL << 8 | CE_SNR_NE
`define CE_SNR_TE     72            // 0x48 + i (i = 1..NE): gate_s ln(1 + 2^-i)

//---------------------------------------------------------------------------
// tone geometry (bin = FFT natural order = RAM address: 0 DC, 1..26 = +1..+26, 38..63 = -26..-1)
//---------------------------------------------------------------------------
`define CE_TONE_MASK  64'b1111111111111111111111111100000000000111111111111111111111111110  // bit k: bin k lit
`define CE_LTS_NEG    64'b0000101001100000010100110000000000000000010101100111110101001100  // bit k: L-LTF ref of bin k = -1
// dilations of the 8 groups (output channel o -> group o/8): even layers (conv1) / odd layers (conv2)
//   conv1: 1 2 3 4 6 8 11 16      conv2: 2 3 4 6 8 10 14 16

//---------------------------------------------------------------------------
// trace tensor ids (element = (channel, bin); ce_core_trace.vh, C++ ce_core.h CE_TR_* use the same codes)
//---------------------------------------------------------------------------
`define TR_YIN        1             //  4 x 64  y1_i y1_q y2_i y2_q as read from the capture buffers
`define TR_HSGN       2             //  4 x 64  H1r H1i H2r H2i = LTS sign * y (0 on unlit bins)
`define TR_SCAL       3             //  6 x 1   (bin 0) channels TR_SC_*
`define TR_X          4             //  4 x 64  network input x = [H1r H1i H2r H2i] / rms
`define TR_BASE       5             //  2 x 64  base = ((x0+x2)/2, (x1+x3)/2)
`define TR_STEM       6             // 64 x 64  stem output = residual stream entering block 0
`define TR_RS(L)      (16 + (L))    // bitmap per bin: RSign in front of binary conv L (bit c = channel c, 1 = +1)
`define TR_POP(L)     (32 + (L))    // 64 x 64  integer sum of binary conv L: sum_t (64 - 2*popcount(W ^ A))
`define TR_AFF(L)     (48 + (L))    // 64 x 64  scale*P + bias (alpha and BN folded)
`define TR_ACT(L)     (64 + (L))    // 64 x 64  RPReLU output of layer L (odd L: after the residual add = block output)
`define TR_RES(B)     (80 + (B))    // 64 x 64  residual sum x + h of block B (input of act_out)
`define TR_BNOUT      96            // 64 x 64  bn_out output
`define TR_DELTA      98            //  2 x 64  head output
`define TR_OUT        99            //  2 x 64  base + (1-g)*delta
`define TR_HOUT       100           //  2 x 64  out * rms (y scale, before rounding; 0 on unlit bins)
// channels of TR_SCAL (bin 0)
`define TR_SC_RMS     0             // rms = sqrt(mean_52 |(H1+H2)/2|^2)   (y scale)
`define TR_SC_SNR     1             // snr_feat_dB (pc estimator on x)
`define TR_SC_G       2             // gate g
`define TR_SC_D       3             // D = P - 2|C| (normalised)
`define TR_SC_NE      4             // noise_est = D * rms^2 (y^2 scale)
`define TR_SC_Z       5             // gate argument (snr_feat_dB - mu) / gate_s

`endif
