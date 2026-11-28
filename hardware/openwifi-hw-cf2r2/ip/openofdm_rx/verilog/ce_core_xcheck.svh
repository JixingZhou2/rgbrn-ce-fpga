// SPDX-License-Identifier: Apache-2.0
//=============================================================================
// ce_core_xcheck.svh -- online cross-checker of the RTL core against the C++ model.
// Included by ce_core_dpi.sv inside its IMPL != 0 generate block (not a stand-alone file); uses the wrapper's
// clk / rst / rs_start / r_* (RTL core outputs) / y1_rdata / y2_rdata, the C++ core's arrays and u_rtl (trace).
//
// Per run of the RTL core (start .. done), at the falling edge after done:
//   H        the 64 written bins vs the C++ reference of the same input: exact for the integer reference
//            modes (0 LS, 2 fixed, 3 LS+3-tap), NMSE rule (NMSE_DB) for the float network (mode 1)
//   scalars  noise_est / snr_hat_q4 / g_q15 of the core vs the reference ("exact" = all three identical)
//   latency  start -> H complete in chan_est (every bin written once) vs LAT_BUDGET, start -> done
//   protocol every bin written, done one cycle after the last write, no X, no events outside a run,
//            IMPL 2: every lit bin read by the core
//   trace    every tensor the core traced (ce_core_trace.vh):
//              "C++"  vs the C++ reference model of the same input (mode XREF: float 1 -> NMSE / max diff; fixed 2
//                     -> "exact" when identical; RSign: flipped bits and the largest |x - beta| margin among them)
//              "iso"  recomputed from the core's OWN traced inputs of that stage with the quantised parameters
//                     of bnn_params/*.mem. Reference = the fixed-point model (XREF 2): the integer semantics of
//                     ce_core_rtl.v / C++ CE_MODE_FIXED, every stage exact (raw integers and formats); otherwise
//                     exact for YIN, HSGN, RSign and the binary convolutions and ISO_TOL LSB of the traced format
//                     for the arithmetic stages. The first stage whose iso check fails is reported as the first
//                     divergence (the bug is in that stage, not upstream).
//   params   at time 0: the parameters compiled into the C++ model (ce_core_params_fx.h) vs the bnn_params files
//            loaded here (= what the RTL core reads), and the fixed-point formats of both
// Output: one line per run on the console, stage tables in CE_XCHK_LOG, summary at the end of the simulation.
//=============================================================================

localparam integer XREF     = (REF_MODE < 0) ? MODE : REF_MODE;             // C++ reference mode
localparam integer XH_EXACT = (H_TOL >= 0) ? 1 : ((XREF == 1) ? 0 : 1);     // exact H comparison
localparam integer XH_TOL   = (H_TOL >= 0) ? H_TOL : 0;
localparam integer XREUSE   = ((IMPL == 1) && (XREF == MODE)) ? 1 : 0;      // IMPL 1: the C++ core's call is the reference
localparam integer XN       = 128 * 64 * 64;
localparam [63:0]  XMASK    = `CE_TONE_MASK;
localparam [63:0]  XNEG     = `CE_LTS_NEG;
// scalar outputs noise_est / snr_hat_q4 / g_q15: CE_XCHK_SCAL_EXACT 1 (default) = must equal the C++ outputs
// (ce_core_rtl.v's estimator is exact), any difference = WARN; 0 = WARN only outside these tolerances
// (approximate estimators such as ce_core_bhv.sv)
`ifndef CE_XCHK_SCAL_EXACT
  `define CE_XCHK_SCAL_EXACT 1
`endif
localparam integer XS_EXACT   = `CE_XCHK_SCAL_EXACT;
localparam integer XFX  = (XREF == 2) ? 1 : 0;                              // exact isolated checks (fixed-point model)
localparam integer XFA  = `CE_FX_ACT, XAW = `CE_FW_ACT, XXW = `CE_FW_X, XFW = `CE_FW_BNO, XDW = `CE_FW_HEAD;
localparam integer XS_SNR_TOL = 8;                                           // snr_hat_q4, 1/16 dB  (0.5 dB)
localparam integer XS_G_TOL   = 164;                                         // g_q15               (0.005)
localparam real    XS_NE_RTOL = 0.05;                                        // noise_est, relative (+-2 absolute)

//---------------------------------------------------------------------------
// quantised network parameters (the same files the RTL core loads)
//---------------------------------------------------------------------------
logic [63:0]                          xw   [0:`CE_ROM_W-1];
logic [`CE_PW_ACT-1:0]                xrs  [0:`CE_ROM_RS-1];
logic [2*`CE_PW_ACT+`CE_PW_SLOPE-1:0] xact [0:`CE_ROM_ACT-1];
logic [`CE_PW_SCALE+`CE_PW_ACT-1:0]   xaff [0:`CE_ROM_AFF-1];
logic [`CE_PW_FP-1:0]                 xfp  [0:`CE_ROM_FP-1];
logic [`CE_PW_SNR-1:0]                xsn  [0:`CE_ROM_SNR-1];      // estimator / gate constants (bnn_snr.mem)
real xs_mu, xs_gs;                                                 // exact gate constants (= C++ double values)
real xb_beta [0:`CE_ROM_RS-1];
real xb_gam  [0:`CE_ROM_ACT-1];
real xb_zet  [0:`CE_ROM_ACT-1];
real xb_slp  [0:`CE_ROM_ACT-1];
real xb_scl  [0:`CE_ROM_AFF-1];
real xb_bia  [0:`CE_ROM_AFF-1];
real xb_fp   [0:`CE_ROM_FP-1];

//---------------------------------------------------------------------------
// state
//---------------------------------------------------------------------------
int      xfd;
longint  xcyc;
// C++ reference of the current run
int      gd_y1i[64], gd_y1q[64], gd_y2i[64], gd_y2q[64];     // its input (= what the RTL core read)
int      gd_hi[64], gd_hq[64];
int      gd_ne, gd_snr, gd_g, gd_rc, gd_seq;
bit      gd_valid;
real     gd_t [0:XN-1];                                        // golden trace [id][ch][bin]
int      gd_nch [0:127];
// run of the RTL core
bit      rn_act;
int      rn_req, rn_ack, rn_idx;
longint  rn_t0, rn_tdone, rn_tlast, rn_tfull;
int      rn_hi[64], rn_hq[64], rn_wc[64];
int      rn_nwe, rn_nstb, rn_ne, rn_snr, rn_g, rn_perr, rn_pwarn, rn_late;
bit      rn_xerr;
string   rn_pmsg;
// IMPL 2: data the RTL core read (address of the previous cycle, data now)
bit      sn_on;
int      sn_a;
bit      sn_seen[64];
int      sn_y1i[64], sn_y1q[64], sn_y2i[64], sn_y2q[64];
// RTL trace copy
real          rt_t   [0:XN-1];
longint       rt_raw [0:XN-1];
bit           rt_ok  [0:XN-1];
byte unsigned rt_fr  [0:XN-1];
logic [63:0]  rt_b   [0:128*64-1];
bit           rt_bok [0:128*64-1];
bit           rt_has [0:127];
int           rt_cnt [0:127];
// statistics
int      xs_runs, xs_pass, xs_warn, xs_fail, xs_abort, xs_hexact, xs_stray, xs_perr, xs_scal, xs_late, xs_hmaxd;
int      xs_sexact, xs_sd_snr, xs_sd_g;                                  // scalars: runs identical to C++, max |diff|
real     xs_sd_ne;
int      xs_iso_fail [0:127];
int      xs_first    [0:127];
real     xs_nmse [0:65535];
int      xs_nn;
longint  xs_lat_min, xs_lat_max, xs_full_min, xs_full_max;
int      xo_id [0:79];                                         // tensors in pipeline order
int      xo_n;
int      xp_mis [0:5];                                         // C++ parameter words different from the files
bit      xp_fmt_ok;
// waveform-friendly status
int      xchk_nrun, xchk_nfail, xchk_nwarn;
bit      xchk_last_ok;

//---------------------------------------------------------------------------
// helpers
//---------------------------------------------------------------------------
function automatic real xabs(real v); return (v < 0.0) ? -v : v; endfunction
function automatic real xsx(logic [63:0] raw, int w, int f);         // sign-extend w bits, / 2^f
    longint v;
    v = longint'(raw & ((64'd1 << w) - 64'd1));
    if (raw[w-1]) v = v - longint'(64'd1 << w);
    return real'(v) / (2.0 ** f);
endfunction
function automatic int  xi(int id, int c, int n); return (id * 64 + c) * 64 + n; endfunction
function automatic bit  rh(int id, int c, int n); return rt_has[id] && rt_ok[xi(id, c, n)]; endfunction
function automatic real rv(int id, int c, int n); return rt_t[xi(id, c, n)]; endfunction
function automatic real gv(int id, int c, int n); return gd_t[xi(id, c, n)]; endfunction
function automatic int  xy(int c, int n);                             // the input the RTL core read
    if (c == 0) return gd_y1i[n]; if (c == 1) return gd_y1q[n]; if (c == 2) return gd_y2i[n]; return gd_y2q[n];
endfunction
function automatic int  xsgn(int n); return !XMASK[n] ? 0 : (XNEG[n] ? -1 : 1); endfunction
function automatic int  xdil(int L, int o);
    int d1[8], d2[8];
    d1 = '{1, 2, 3, 4, 6, 8, 11, 16}; d2 = '{2, 3, 4, 6, 8, 10, 14, 16};
    return (L % 2 == 0) ? d1[o / 8] : d2[o / 8];
endfunction
function automatic real xrprelu(int L, int c, real z);
    real v;
    v = z - xb_gam[L * 64 + c];
    return ((v > 0.0) ? v : xb_slp[L * 64 + c] * v) + xb_zet[L * 64 + c];
endfunction
function automatic int  xblk_in(int b); return (b == 0) ? `TR_STEM : `TR_ACT(2 * b - 1); endfunction   // input of block b
function automatic int  xrs_in(int L);  return (L == 0) ? `TR_STEM : `TR_ACT(L - 1); endfunction       // input of RSign L
function automatic bit  xt_isbits(int id); return (id >= `TR_RS(0)) && (id <= `TR_RS(13)); endfunction
function automatic int  xt_nch(int id);
    if (id == `TR_YIN || id == `TR_HSGN || id == `TR_X) return 4;
    if (id == `TR_SCAL) return 6;
    if (id == `TR_BASE || id == `TR_DELTA || id == `TR_OUT || id == `TR_HOUT) return 2;
    return 64;
endfunction
function automatic int  xt_nbin(int id); return (id == `TR_SCAL) ? 1 : 64; endfunction
function automatic string xname(int id);
    if (id == `TR_YIN)   return "YIN";   if (id == `TR_HSGN)  return "HSGN";  if (id == `TR_SCAL) return "SCAL";
    if (id == `TR_X)     return "X";     if (id == `TR_BASE)  return "BASE";  if (id == `TR_STEM) return "STEM";
    if (id == `TR_BNOUT) return "BNOUT"; if (id == `TR_DELTA) return "DELTA"; if (id == `TR_OUT)  return "OUT";
    if (id == `TR_HOUT)  return "HOUT";
    if (id >= `TR_RS(0)  && id <= `TR_RS(13))  return $sformatf("RS%0d",  id - `TR_RS(0));
    if (id >= `TR_POP(0) && id <= `TR_POP(13)) return $sformatf("POP%0d", id - `TR_POP(0));
    if (id >= `TR_AFF(0) && id <= `TR_AFF(13)) return $sformatf("AFF%0d", id - `TR_AFF(0));
    if (id >= `TR_ACT(0) && id <= `TR_ACT(13)) return $sformatf("ACT%0d", id - `TR_ACT(0));
    if (id >= `TR_RES(0) && id <= `TR_RES(6))  return $sformatf("RES%0d", id - `TR_RES(0));
    return $sformatf("id%0d", id);
endfunction
function automatic string xsc_name(int c);
    if (c == `TR_SC_RMS) return "rms"; if (c == `TR_SC_SNR) return "snr"; if (c == `TR_SC_G) return "g";
    if (c == `TR_SC_D) return "D"; if (c == `TR_SC_NE) return "ne"; return "z";
endfunction
function automatic longint xrhe(real v);                              // round half to even
    real f; longint k;
    f = $floor(v); k = longint'(f);
    if (v - f > 0.5) k = k + 1; else if (v - f == 0.5 && (k % 2 != 0)) k = k + 1;
    return k;
endfunction
function automatic string xpr(string s, int w); string r; r = s; while (r.len() < w) r = {r, " "}; return r; endfunction  // pad right
function automatic string xpl(string s, int w); string r; r = s; while (r.len() < w) r = {" ", r}; return r; endfunction  // pad left
function automatic string xsel(bit c, string a, string b); return c ? a : b; endfunction          // ?: of two literals
function automatic string xdb(real v); return (v <= -998.0) ? "-inf" : $sformatf("%.2f", v); endfunction   // NMSE, -999 = identical
function automatic longint xsat16(longint v); return (v > 32767) ? 32767 : ((v < -32768) ? -32768 : v); endfunction
task automatic xlog(input string s);
    if (xfd != 0) $fwrite(xfd, "%s\n", s);
endtask
task automatic xsay(input string s);                                   // console + log
    $display("%s", s);
    xlog(s);
endtask

//---------------------------------------------------------------------------
// initialisation
//---------------------------------------------------------------------------
initial begin : x_init
    int i, L;
    xfd = $fopen(`CE_XCHK_LOG, "w");
    $readmemh({`CE_PARAM_DIR, "bnn_weights.mem"},   xw);
    $readmemh({`CE_PARAM_DIR, "bnn_rsign.mem"},     xrs);
    $readmemh({`CE_PARAM_DIR, "bnn_rprelu.mem"},    xact);
    $readmemh({`CE_PARAM_DIR, "bnn_affine.mem"},    xaff);
    $readmemh({`CE_PARAM_DIR, "bnn_fp_layers.mem"}, xfp);
    $readmemh({`CE_PARAM_DIR, "bnn_snr.mem"},       xsn);
    xs_mu = xsx(64'(xsn[`CE_SNR_MU]), `CE_PW_SNR, `CE_PF_SNR);
    xs_gs = xsx(64'(xsn[`CE_SNR_GS]), `CE_PW_SNR, `CE_PF_SNR);
    for (i = 0; i < `CE_ROM_RS; i++)  xb_beta[i] = xsx(64'(xrs[i]), `CE_PW_ACT, `CE_PF_ACT);
    for (i = 0; i < `CE_ROM_ACT; i++) begin
        xb_gam[i] = xsx(64'(xact[i]) >> (`CE_PW_ACT + `CE_PW_SLOPE), `CE_PW_ACT,   `CE_PF_ACT);
        xb_zet[i] = xsx(64'(xact[i]) >> `CE_PW_SLOPE,                `CE_PW_ACT,   `CE_PF_ACT);
        xb_slp[i] = xsx(64'(xact[i]),                                `CE_PW_SLOPE, `CE_PF_SLOPE);
    end
    for (i = 0; i < `CE_ROM_AFF; i++) begin
        xb_scl[i] = xsx(64'(xaff[i]) >> `CE_PW_ACT, `CE_PW_SCALE, `CE_PF_SCALE);
        xb_bia[i] = xsx(64'(xaff[i]),              `CE_PW_ACT,   `CE_PF_ACT);
    end
    for (i = 0; i < `CE_ROM_FP; i++) begin
        if ((i < `CE_FP_STEM_B) || (i >= `CE_FP_HEAD_W && i < `CE_FP_HEAD_B)) xb_fp[i] = xsx(64'(xfp[i]), `CE_PW_W,   `CE_PF_W);
        else                                                                  xb_fp[i] = xsx(64'(xfp[i]), `CE_PW_ACT, `CE_PF_ACT);
    end
    xo_n = 0;
    xo_id[xo_n] = `TR_YIN;  xo_n = xo_n + 1;  xo_id[xo_n] = `TR_HSGN; xo_n = xo_n + 1;
    xo_id[xo_n] = `TR_SCAL; xo_n = xo_n + 1;  xo_id[xo_n] = `TR_X;    xo_n = xo_n + 1;
    xo_id[xo_n] = `TR_BASE; xo_n = xo_n + 1;  xo_id[xo_n] = `TR_STEM; xo_n = xo_n + 1;
    for (L = 0; L < 14; L++) begin
        xo_id[xo_n] = `TR_RS(L);  xo_n = xo_n + 1;
        xo_id[xo_n] = `TR_POP(L); xo_n = xo_n + 1;
        xo_id[xo_n] = `TR_AFF(L); xo_n = xo_n + 1;
        if (L % 2 == 1) begin xo_id[xo_n] = `TR_RES(L / 2); xo_n = xo_n + 1; end
        xo_id[xo_n] = `TR_ACT(L); xo_n = xo_n + 1;
    end
    xo_id[xo_n] = `TR_BNOUT; xo_n = xo_n + 1;  xo_id[xo_n] = `TR_DELTA; xo_n = xo_n + 1;
    xo_id[xo_n] = `TR_OUT;   xo_n = xo_n + 1;  xo_id[xo_n] = `TR_HOUT;  xo_n = xo_n + 1;
    // parameters compiled into the C++ model vs the files (= the RTL's ROMs), fixed-point formats
    for (i = 0; i < 6; i++) xp_mis[i] = 0;
    for (i = 0; i < `CE_ROM_W; i++)   if (ce_param_word_dpi(0, i) != 64'(xw[i]))   xp_mis[0]++;
    for (i = 0; i < `CE_ROM_RS; i++)  if (ce_param_word_dpi(1, i) != 64'(xrs[i]))  xp_mis[1]++;
    for (i = 0; i < `CE_ROM_ACT; i++) if (ce_param_word_dpi(2, i) != 64'(xact[i])) xp_mis[2]++;
    for (i = 0; i < `CE_ROM_AFF; i++) if (ce_param_word_dpi(3, i) != 64'(xaff[i])) xp_mis[3]++;
    for (i = 0; i < `CE_ROM_FP; i++)  if (ce_param_word_dpi(4, i) != 64'(xfp[i]))  xp_mis[4]++;
    for (i = 0; i < `CE_ROM_SNR; i++) if (ce_param_word_dpi(5, i) != 64'(xsn[i]))  xp_mis[5]++;
    xp_fmt_ok = (ce_fx_format_dpi() == (64'(XFA) | (64'(XAW) << 8) | (64'(XXW) << 16) | (64'(XFW) << 24) | (64'(XDW) << 32)));
    xcyc = 0; rn_act = 0; rn_req = 0; rn_ack = 0; rn_idx = 0; gd_valid = 0; gd_rc = 0; sn_on = 0; sn_a = 0;
    xs_runs = 0; xs_pass = 0; xs_warn = 0; xs_fail = 0; xs_abort = 0; xs_hexact = 0; xs_stray = 0; xs_perr = 0;
    xs_scal = 0; xs_late = 0; xs_hmaxd = 0; xs_nn = 0; xs_sexact = 0; xs_sd_snr = 0; xs_sd_g = 0; xs_sd_ne = 0.0;
    xs_lat_min = 64'h7fffffffffffffff; xs_lat_max = 0; xs_full_min = 64'h7fffffffffffffff; xs_full_max = 0;
    for (i = 0; i < 128; i++) begin xs_iso_fail[i] = 0; xs_first[i] = 0; rt_has[i] = 0; rt_cnt[i] = 0; gd_nch[i] = 0; end
    xchk_nrun = 0; xchk_nfail = 0; xchk_nwarn = 0; xchk_last_ok = 1;
    xsay($sformatf("[xchk] ce_core cross-check: IMPL %0d (%s), RTL core %s MODE %0d, C++ reference mode %0d, H %s, iso tol %0d LSB, latency budget %0d, log %s",
         IMPL, xsel(IMPL == 1, "C++ drives chan_est, RTL shadow", "RTL drives chan_est"), `CE_RTL_NAME, MODE, XREF,
         XH_EXACT ? $sformatf("exact (tol %0d LSB)", XH_TOL) : $sformatf("NMSE <= %.1f dB", NMSE_DB), ISO_TOL, LAT_BUDGET, `CE_XCHK_LOG));
    if (xp_mis[0] + xp_mis[1] + xp_mis[2] + xp_mis[3] + xp_mis[4] + xp_mis[5] == 0 && xp_fmt_ok)
        xsay($sformatf("[xchk] C++ model parameters = bnn_params files (%0d words), fixed-point formats FA %0d AW %0d XW %0d FW %0d DW %0d identical; isolated checks %s",
             `CE_ROM_W + `CE_ROM_RS + `CE_ROM_ACT + `CE_ROM_AFF + `CE_ROM_FP + `CE_ROM_SNR, XFA, XAW, XXW, XFW, XDW,
             xsel(XFX != 0, "exact (fixed-point semantics)", "with tolerance")));
    else
        xsay($sformatf("[xchk] WARNING: C++ model (dpi) and bnn_params files differ: words W %0d RS %0d ACT %0d AFF %0d FP %0d SNR %0d, formats %s (C++ %h) -- rebuild dpi.a (mem2hdr.py)",
             xp_mis[0], xp_mis[1], xp_mis[2], xp_mis[3], xp_mis[4], xp_mis[5], xsel(xp_fmt_ok, "equal", "DIFFERENT"), ce_fx_format_dpi()));
end

//---------------------------------------------------------------------------
// C++ reference: call + golden trace
//---------------------------------------------------------------------------
task automatic xchk_fetch_golden();
    real v[64];
    int id, c, n, nch;
    for (id = 0; id < 128; id++) begin
        nch = ce_trace_get_dpi(id, 0, v);
        gd_nch[id] = (nch > 0) ? ((nch > 64) ? 64 : nch) : 0;
        for (c = 0; c < gd_nch[id]; c++) begin
            if (c > 0) void'(ce_trace_get_dpi(id, c, v));
            for (n = 0; n < 64; n++) gd_t[xi(id, c, n)] = v[n];
        end
    end
endtask

task automatic xchk_ref_call(input int reuse);     // reuse = 1: the C++ core's own call (IMPL 1, same mode)
    int k;
    for (k = 0; k < 64; k++) begin
        if (IMPL == 1) begin gd_y1i[k] = y1_i[k];   gd_y1q[k] = y1_q[k];   gd_y2i[k] = y2_i[k];   gd_y2q[k] = y2_q[k];   end
        else           begin gd_y1i[k] = sn_y1i[k]; gd_y1q[k] = sn_y1q[k]; gd_y2i[k] = sn_y2i[k]; gd_y2q[k] = sn_y2q[k]; end
    end
    if (reuse != 0) begin
        for (k = 0; k < 64; k++) begin gd_hi[k] = h_i[k]; gd_hq[k] = h_q[k]; end
        gd_ne = ne_o; gd_snr = snr_o; gd_g = g_o; gd_rc = 0;
    end else
        gd_rc = ce_core_run_dpi(gd_y1i, gd_y1q, gd_y2i, gd_y2q, gd_hi, gd_hq, gd_ne, gd_snr, gd_g, XREF);
    gd_seq = ce_trace_seq_dpi();
    xchk_fetch_golden();
    gd_valid = 1'b1;
endtask

//---------------------------------------------------------------------------
// run tracking (rising edge)
//---------------------------------------------------------------------------
always @(posedge clk) begin : x_collect
    int  k, j;
    bit  all;
    string s;
    xcyc = xcyc + 1;
    if (rst) begin
        if (rn_act) xs_abort = xs_abort + 1;
        rn_act = 0; sn_on = 0;
        if (IMPL == 2) gd_valid = 0;
    end else begin
        // (a) IMPL 1: the C++ core has just been called -> reference of the shadow run that starts now
        //     (not while a shadow run is still active: that run keeps its reference, the new start is ignored)
        if (IMPL == 1 && d_noise_est_stb === 1'b1 && !rn_act) xchk_ref_call(XREUSE);
        // (b) IMPL 2: record what the core reads (data now = address presented one cycle earlier);
        //     the reference is called with this input at done
        if (IMPL == 2 && rn_act && sn_on) begin
            sn_y1i[sn_a] = $signed(y1_rdata[31:16]); sn_y1q[sn_a] = $signed(y1_rdata[15:0]);
            sn_y2i[sn_a] = $signed(y2_rdata[31:16]); sn_y2q[sn_a] = $signed(y2_rdata[15:0]);
            sn_seen[sn_a] = 1'b1;
        end
        if (IMPL == 2) sn_a = (^r_y_raddr === 1'bx) ? 0 : int'(r_y_raddr);
        // (c) run start (the core ignores start while busy)
        if (rs_start === 1'b1) begin
            if (!rn_act) begin
                rn_act = 1; rn_idx = rn_idx + 1; rn_t0 = xcyc; rn_tdone = -1; rn_tlast = -1; rn_tfull = -1;
                for (k = 0; k < 64; k++) begin rn_wc[k] = 0; rn_hi[k] = 0; rn_hq[k] = 0; end
                rn_nwe = 0; rn_nstb = 0; rn_ne = 0; rn_snr = 0; rn_g = 0; rn_perr = 0; rn_pwarn = 0; rn_late = 0;
                rn_xerr = 0; rn_pmsg = "";
                if (IMPL == 2) begin
                    gd_valid = 0; sn_on = 1;
                    for (k = 0; k < 64; k++) begin sn_seen[k] = 0; sn_y1i[k] = 0; sn_y1q[k] = 0; sn_y2i[k] = 0; sn_y2q[k] = 0; end
                end
            end else begin
                rn_pwarn = rn_pwarn + 1; rn_pmsg = {rn_pmsg, " start-while-busy"};
            end
        end
        // (d) outputs of the core during the run
        if (rn_act) begin
            if (!rn_xerr && ($isunknown(r_h_we) || $isunknown(r_done) || $isunknown(r_noise_est_stb) ||
                             (IMPL == 2 && $isunknown(r_y_raddr)))) begin
                rn_xerr = 1; rn_perr = rn_perr + 1; rn_pmsg = {rn_pmsg, " X-on-control-outputs"};
            end
            if (r_h_we === 1'b1) begin
                if ($isunknown(r_h_waddr) || $isunknown(r_h_wdata)) begin
                    rn_perr = rn_perr + 1; rn_pmsg = {rn_pmsg, $sformatf(" X-in-h_write@+%0d", xcyc - rn_t0)};
                end else begin
                    k = r_h_waddr;
                    rn_hi[k] = $signed(r_h_wdata[31:16]); rn_hq[k] = $signed(r_h_wdata[15:0]);
                    rn_wc[k] = rn_wc[k] + 1; rn_nwe = rn_nwe + 1; rn_tlast = xcyc;
                    if (!XMASK[k] && (xcyc - rn_t0) > LAT_BUDGET) rn_late = rn_late + 1;
                    if (rn_tfull < 0) begin
                        all = 1'b1;
                        for (j = 0; j < 64; j++) if (rn_wc[j] == 0) all = 1'b0;
                        if (all) rn_tfull = xcyc;
                    end
                end
            end
            if (r_noise_est_stb === 1'b1) begin
                rn_nstb = rn_nstb + 1; rn_ne = r_noise_est; rn_snr = $signed(r_snr_hat_q4); rn_g = r_g_q15;
            end
            if (r_done === 1'b1) begin
                rn_tdone = xcyc; rn_act = 0; sn_on = 0;
                if (IMPL == 2) begin                       // reference = C++ on what the core read
                    s = "";
                    for (k = 0; k < 64; k++) if (XMASK[k] && !sn_seen[k]) s = {s, $sformatf(" %0d", k)};
                    if (s != "") begin rn_perr = rn_perr + 1; rn_pmsg = {rn_pmsg, " lit-bins-never-read:", s}; end
                    xchk_ref_call(0);
                end
                if (!gd_valid) begin                       // IMPL 1: no C++ call seen for this run
                    rn_perr = rn_perr + 1; rn_pmsg = {rn_pmsg, " no-C++-reference"};
                end
                rn_req = rn_req + 1;
            end
        end else begin
            if (r_h_we === 1'b1) xs_stray = xs_stray + 1;
            if (r_done === 1'b1) xs_stray = xs_stray + 1;
        end
    end
end

//---------------------------------------------------------------------------
// RTL trace import (hierarchical reference into the core, see ce_core_trace.vh)
//---------------------------------------------------------------------------
if (XCHK_TRACE != 0) begin : g_trc
    task automatic imp();
        int id, c, n, i, run;
        run = g_x.u_rtl.trc_run;
        for (id = 0; id < 128; id++) begin
            rt_has[id] = (g_x.u_rtl.trc_istp[id] === run);
            rt_cnt[id] = 0;
            if (!rt_has[id]) continue;
            for (c = 0; c < 64; c++) for (n = 0; n < 64; n++) begin
                i = xi(id, c, n);
                rt_ok[i] = (g_x.u_rtl.trc_stp[i] === run);
                if (rt_ok[i]) begin
                    rt_fr[i]  = g_x.u_rtl.trc_frc[i];
                    rt_raw[i] = g_x.u_rtl.trc_raw[i];
                    rt_t[i]   = real'(g_x.u_rtl.trc_raw[i]) / (2.0 ** rt_fr[i]);
                    rt_cnt[id] = rt_cnt[id] + 1;
                end
            end
            for (n = 0; n < 64; n++) begin
                i = id * 64 + n;
                rt_bok[i] = (g_x.u_rtl.trc_bstp[i] === run);
                if (rt_bok[i]) begin rt_b[i] = g_x.u_rtl.trc_bmp[i]; rt_cnt[id] = rt_cnt[id] + 1; end
            end
        end
    endtask
end else begin : g_trc                                   // trace off: the core need not include ce_core_trace.vh
    task automatic imp();
        int id;
        for (id = 0; id < 128; id++) rt_has[id] = 1'b0;
    endtask
end

//---------------------------------------------------------------------------
// isolated recomputation of one traced element from the core's own traced inputs
//   returns 0 if an input is not traced; exact = 1 for integer-exact stages
//---------------------------------------------------------------------------
function automatic real xrms_true();
    real ps, ar, ai;
    int k;
    ps = 0.0;
    for (k = 0; k < 64; k++) if (XMASK[k]) begin
        ar = 0.5 * xsgn(k) * (gd_y1i[k] + gd_y2i[k]); ai = 0.5 * xsgn(k) * (gd_y1q[k] + gd_y2q[k]);
        ps = ps + ar * ar + ai * ai;
    end
    ar = $sqrt(ps / 52.0);
    return (ar < 1e-6) ? 1e-6 : ar;
endfunction
function automatic real xrms_used(); return rh(`TR_SCAL, `TR_SC_RMS, 0) ? rv(`TR_SCAL, `TR_SC_RMS, 0) : xrms_true(); endfunction
function automatic real xg_used();   return rh(`TR_SCAL, `TR_SC_G, 0)   ? rv(`TR_SCAL, `TR_SC_G, 0)   : gv(`TR_SCAL, `TR_SC_G, 0); endfunction
function automatic real xsnr_used(); return rh(`TR_SCAL, `TR_SC_SNR, 0) ? rv(`TR_SCAL, `TR_SC_SNR, 0) : gv(`TR_SCAL, `TR_SC_SNR, 0); endfunction

// pc estimator on the core's x: returns 0 if x is incomplete on the lit bins
function automatic bit xpc(output real snr, output real D);
    real P, Cr, Ci, Ca, r, a, b, c, d;
    int k;
    P = 0.0; Cr = 0.0; Ci = 0.0;
    for (k = 0; k < 64; k++) if (XMASK[k]) begin
        if (!rh(`TR_X, 0, k) || !rh(`TR_X, 1, k) || !rh(`TR_X, 2, k) || !rh(`TR_X, 3, k)) return 0;
        a = rv(`TR_X, 0, k); b = rv(`TR_X, 1, k); c = rv(`TR_X, 2, k); d = rv(`TR_X, 3, k);
        P = P + a * a + b * b + c * c + d * d; Cr = Cr + a * c + b * d; Ci = Ci + b * c - a * d;
    end
    Ca = $sqrt(Cr * Cr + Ci * Ci);
    D = P - 2.0 * Ca; if (D < 1e-9) D = 1e-9;
    r = 2.0 * Ca / D; if (r < 1e-3) r = 1e-3; if (r > 1e6) r = 1e6;
    snr = 10.0 * $log10(r);
    return 1;
endfunction

function automatic real xr128(logic [127:0] v);                      // unsigned 128 bit -> real
    real s;
    int  i;
    s = 0.0;
    for (i = 3; i >= 0; i--) s = s * 4294967296.0 + real'(longint'({32'd0, v[32 * i +: 32]}));
    return s;
endfunction

// pc estimator on the core's traced H (HSGN): exact integer sums, D = P - 2|C| = (P^2 - 4|C|^2) / (P + 2|C|)
// without cancellation (= the C++ definition, which does not depend on rms); returns 0 if H is incomplete
function automatic bit xpc_h(output real snr, output real ne);
    longint a, b, c, d, P, Cr, Ci;
    logic signed [127:0] cr, ci, pp;
    logic [127:0] Q, N;
    real S, r;
    int k;
    P = 0; Cr = 0; Ci = 0;
    for (k = 0; k < 64; k++) if (XMASK[k]) begin
        if (!rh(`TR_HSGN, 0, k) || !rh(`TR_HSGN, 1, k) || !rh(`TR_HSGN, 2, k) || !rh(`TR_HSGN, 3, k)) return 0;
        a = longint'(rv(`TR_HSGN, 0, k)); b = longint'(rv(`TR_HSGN, 1, k));
        c = longint'(rv(`TR_HSGN, 2, k)); d = longint'(rv(`TR_HSGN, 3, k));
        P = P + a * a + b * b + c * c + d * d; Cr = Cr + a * c + b * d; Ci = Ci + b * c - a * d;
    end
    cr = Cr; ci = Ci; pp = P;
    Q = cr * cr + ci * ci;
    N = pp * pp - 4 * Q;
    S = $sqrt(xr128(Q));
    ne = (N == 0) ? 0.0 : xr128(N) / (real'(P) + 2.0 * S);
    if (Q == 0)      snr = -30.0;
    else if (N == 0) snr = 60.0;
    else begin
        r = 2.0 * S / ne; if (r < 1e-3) r = 1e-3; if (r > 1e6) r = 1e6;
        snr = 10.0 * $log10(r);
    end
    return 1;
endfunction

function automatic bit xiso(int id, int c, int n, output real e, output bit exact);
    real acc, g, s, snr, D, ne;
    int  L, b, t, d, cc, nn;
    e = 0.0; exact = 0;
    if (id == `TR_YIN)  begin e = xy(c, n); exact = 1; return 1; end
    if (id == `TR_HSGN) begin e = xsgn(n) * xy(c, n); exact = 1; return 1; end
    if (id == `TR_SCAL) begin                    // estimator: on the core's x if traced, else on its H (exact sums)
        if (c == `TR_SC_RMS) begin e = xrms_true(); return 1; end
        if (c == `TR_SC_SNR) begin            // a core that traces the normalised D computes on its x, else on H
            if (rh(`TR_SCAL, `TR_SC_D, 0)) begin if (!xpc(snr, D)) return 0; end
            else if (!xpc_h(snr, ne)) return 0;
            e = snr; return 1;
        end
        if (c == `TR_SC_D)   begin if (!xpc(snr, D)) return 0; e = D;   return 1; end
        if (c == `TR_SC_G)   begin e = 1.0 / (1.0 + $exp(-(xsnr_used() - xs_mu) / xs_gs)); return 1; end
        if (c == `TR_SC_Z)   begin e = (xsnr_used() - xs_mu) / xs_gs; return 1; end
        if (c == `TR_SC_NE)  begin
            if (rh(`TR_SCAL, `TR_SC_D, 0)) begin e = rv(`TR_SCAL, `TR_SC_D, 0) * xrms_used() * xrms_used(); return 1; end
            if (!xpc_h(snr, ne)) return 0;
            e = ne; return 1;
        end
        return 0;
    end
    if (id == `TR_X) begin e = xsgn(n) * xy(c, n) / xrms_used(); return 1; end
    if (id == `TR_BASE) begin
        if (!rh(`TR_X, c, n) || !rh(`TR_X, c + 2, n)) return 0;
        e = (rv(`TR_X, c, n) + rv(`TR_X, c + 2, n)) / 2.0; return 1;
    end
    if (id == `TR_STEM) begin
        acc = xb_fp[`CE_FP_STEM_B + c];
        for (cc = 0; cc < 4; cc++) for (t = 0; t < 5; t++) begin
            nn = (n + t + 62) % 64;
            if (!rh(`TR_X, cc, nn)) return 0;
            acc = acc + xb_fp[`CE_FP_STEM_W + (c * 4 + cc) * 5 + t] * rv(`TR_X, cc, nn);
        end
        e = acc; return 1;
    end
    if (id >= `TR_POP(0) && id <= `TR_POP(13)) begin
        L = id - `TR_POP(0); d = xdil(L, c); acc = 0.0;
        for (t = 0; t < 3; t++) begin
            nn = (n + (t - 1) * d + 64) % 64;
            if (!rt_has[`TR_RS(L)] || !rt_bok[`TR_RS(L) * 64 + nn]) return 0;
            acc = acc + (64 - 2 * $countones(xw[(L * 64 + c) * 3 + t] ^ rt_b[`TR_RS(L) * 64 + nn]));
        end
        e = acc; exact = 1; return 1;
    end
    if (id >= `TR_AFF(0) && id <= `TR_AFF(13)) begin
        L = id - `TR_AFF(0);
        if (!rh(`TR_POP(L), c, n)) return 0;
        e = xb_scl[L * 64 + c] * rv(`TR_POP(L), c, n) + xb_bia[L * 64 + c]; return 1;
    end
    if (id >= `TR_ACT(0) && id <= `TR_ACT(13)) begin
        L = id - `TR_ACT(0);
        if (L % 2 == 0) begin
            if (!rh(`TR_AFF(L), c, n)) return 0;
            e = xrprelu(L, c, rv(`TR_AFF(L), c, n)); return 1;
        end
        b = L / 2;
        if (rh(`TR_RES(b), c, n)) begin e = xrprelu(L, c, rv(`TR_RES(b), c, n)); return 1; end
        if (!rh(xblk_in(b), c, n) || !rh(`TR_AFF(L), c, n)) return 0;
        e = xrprelu(L, c, rv(xblk_in(b), c, n) + rv(`TR_AFF(L), c, n)); return 1;
    end
    if (id >= `TR_RES(0) && id <= `TR_RES(6)) begin
        b = id - `TR_RES(0);
        if (!rh(xblk_in(b), c, n) || !rh(`TR_AFF(2 * b + 1), c, n)) return 0;
        e = rv(xblk_in(b), c, n) + rv(`TR_AFF(2 * b + 1), c, n); return 1;
    end
    if (id == `TR_BNOUT) begin
        if (!rh(`TR_ACT(13), c, n)) return 0;
        e = xb_scl[14 * 64 + c] * rv(`TR_ACT(13), c, n) + xb_bia[14 * 64 + c]; return 1;
    end
    if (id == `TR_DELTA) begin
        g = (rn_nstb > 0) ? real'(rn_g) / 32768.0 : xg_used();   // the g the core's network uses (g_q15)
        acc = xb_fp[`CE_FP_HEAD_B + c];
        for (cc = 0; cc < 66; cc++) for (t = 0; t < 5; t++) begin
            nn = (n + t + 62) % 64;
            if (cc < 64) begin if (!rh(`TR_BNOUT, cc, nn)) return 0; s = rv(`TR_BNOUT, cc, nn); end
            else begin if (!rh(`TR_BASE, cc - 64, nn)) return 0; s = g * rv(`TR_BASE, cc - 64, nn); end
            acc = acc + xb_fp[`CE_FP_HEAD_W + (c * 66 + cc) * 5 + t] * s;
        end
        e = acc; return 1;
    end
    if (id == `TR_OUT) begin
        if (!rh(`TR_BASE, c, n) || !rh(`TR_DELTA, c, n)) return 0;
        e = rv(`TR_BASE, c, n) + (1.0 - ((rn_nstb > 0) ? real'(rn_g) / 32768.0 : xg_used())) * rv(`TR_DELTA, c, n); return 1;
    end
    if (id == `TR_HOUT) begin
        if (!XMASK[n]) begin e = 0.0; exact = 1; return 1; end
        if (MODE == 0) begin e = xsgn(n) * (xy(c, n) + xy(c + 2, n)) / 2.0; exact = 1; return 1; end
        if (!rh(`TR_OUT, c, n)) return 0;
        e = rv(`TR_OUT, c, n) * xrms_used(); return 1;
    end
    return 0;
endfunction

//---------------------------------------------------------------------------
// exact isolated recomputation with the fixed-point semantics (XREF == 2): the expected RAW integer and its
// format (fraction bits) of one traced element, from the core's own traced raw inputs (formats checked).
// Same arithmetic as ce_core_rtl.v and the C++ CE_MODE_FIXED model (rnd = round half up by floor, sat = clamp).
// Returns 0 when an input is not traced (or has another format) or the tensor has no exact rule here.
//---------------------------------------------------------------------------
function automatic longint xf_sx(logic [63:0] raw, int w);
    longint v;
    v = longint'(raw & ((64'd1 << w) - 64'd1));
    if (raw[w-1]) v = v - longint'(64'd1 << w);
    return v;
endfunction
function automatic longint xf_rnd(longint v, int s); return (s <= 0) ? v : ((v + (longint'(1) <<< (s - 1))) >>> s); endfunction
function automatic longint xf_sat(longint v, int w);
    longint hi, lo;
    hi = (longint'(1) <<< (w - 1)) - 1; lo = -(longint'(1) <<< (w - 1));
    return (v > hi) ? hi : ((v < lo) ? lo : v);
endfunction
function automatic longint xf_rhe(longint v, int s);                  // round half to even of v / 2^s
    longint q, r, h;
    q = v >>> s; r = v - q * (longint'(1) <<< s); h = longint'(1) <<< (s - 1);
    if (r > h || (r == h && q[0])) q = q + 1;
    return q;
endfunction
function automatic longint unsigned xf_isqrt(longint unsigned v);
    longint unsigned rem, root, trial;
    int it;
    rem = 0; root = 0;
    for (it = 31; it >= 0; it--) begin
        rem = (rem << 2) | ((v >> (2 * it)) & 64'd3);
        trial = (root << 2) | 64'd1;
        if (rem >= trial) begin rem = rem - trial; root = (root << 1) | 64'd1; end
        else root = root << 1;
    end
    return root;
endfunction
function automatic longint xf_beta(int L, int c);  return xf_sx(64'(xrs[L * 64 + c]), 16);          endfunction
function automatic longint xf_gam(int L, int c);   return xf_sx(64'(xact[L * 64 + c]) >> 32, 16);  endfunction
function automatic longint xf_zet(int L, int c);   return xf_sx(64'(xact[L * 64 + c]) >> 16, 16);  endfunction
function automatic longint xf_slp(int L, int c);   return xf_sx(64'(xact[L * 64 + c]), 16);        endfunction
function automatic longint xf_scl(int L, int c);   return xf_sx(64'(xaff[L * 64 + c]) >> 16, 20);  endfunction
function automatic longint xf_bia(int L, int c);   return xf_sx(64'(xaff[L * 64 + c]), 16);        endfunction
function automatic longint xf_fp(int a);           return xf_sx(64'(xfp[a]), 16);                   endfunction
function automatic bit xf_get(int id, int c, int n, int fr, output longint v);   // traced raw value in format fr
    int i;
    i = xi(id, c, n); v = 0;
    if (!rt_has[id] || !rt_ok[i] || int'(rt_fr[i]) != fr) return 0;
    v = rt_raw[i];
    return 1;
endfunction
function automatic bit xf_rmsq(output longint rq);                    // rms_q from the traced H
    longint X, a, b, cc, d, Qv;
    int k;
    X = 0; rq = 0;
    for (k = 0; k < 64; k++) begin
        if (!xf_get(`TR_HSGN, 0, k, 0, a) || !xf_get(`TR_HSGN, 1, k, 0, b) ||
            !xf_get(`TR_HSGN, 2, k, 0, cc) || !xf_get(`TR_HSGN, 3, k, 0, d)) return 0;
        X = X + (a + cc) * (a + cc) + (b + d) * (b + d);
    end
    Qv = (X / 13) * (longint'(1) <<< 28) + ((X % 13) * (longint'(1) <<< 28)) / 13;   // floor(X 2^28 / 13)
    rq = longint'(xf_isqrt(longint'(Qv)));
    return 1;
endfunction

function automatic bit xiso_fx(int id, int c, int n, output longint e, output int efr);
    longint rq, R, h, acc, x, v, y, u, z, p, gq, bs, f, gb, dl, oq;
    int  L, b, t, cc, j, m, blk;
    e = 0; efr = 0;
    if (id == `TR_SCAL) begin
        if (c != `TR_SC_RMS) return 0;
        if (!xf_rmsq(rq)) return 0;
        e = rq; efr = 16; return 1;
    end
    if (id == `TR_X) begin                                            // x = sat(rnd(H R, 28)), R = 2^56 / rms_q
        if (!xf_get(`TR_SCAL, `TR_SC_RMS, 0, 16, rq) || !xf_get(`TR_HSGN, c, n, 0, h)) return 0;
        R = (rq == 0) ? 0 : (longint'(1) <<< 56) / rq;
        e = xf_sat(xf_rnd(h * R, 28), XXW); efr = 12; return 1;
    end
    if (id == `TR_BASE) begin
        if (!xf_get(`TR_X, c, n, 12, x) || !xf_get(`TR_X, c + 2, n, 12, v)) return 0;
        e = x + v; efr = 13; return 1;
    end
    if (id == `TR_STEM) begin
        acc = xf_fp(`CE_FP_STEM_B + c) * 16384;
        for (cc = 0; cc < 4; cc++) for (t = 0; t < 5; t++) begin
            if (!xf_get(`TR_X, cc, (n + t + 62) % 64, 12, x)) return 0;
            acc = acc + xf_fp(`CE_FP_STEM_W + (c * 4 + cc) * 5 + t) * x;
        end
        e = xf_sat(xf_rnd(acc, 24 - XFA), XAW); efr = XFA; return 1;
    end
    if (id >= `TR_AFF(0) && id <= `TR_AFF(13)) begin
        L = id - `TR_AFF(0);
        if (!xf_get(`TR_POP(L), c, n, 0, p)) return 0;
        e = xf_rnd(xf_scl(L, c) * p + xf_bia(L, c) * 64, 16 - XFA); efr = XFA; return 1;
    end
    if (id >= `TR_RES(0) && id <= `TR_RES(6)) begin
        b = id - `TR_RES(0);
        if (!xf_get(xblk_in(b), c, n, XFA, x) || !xf_get(`TR_AFF(2 * b + 1), c, n, XFA, z)) return 0;
        e = xf_sat(x + z, XAW); efr = XFA; return 1;
    end
    if (id >= `TR_ACT(0) && id <= `TR_ACT(13)) begin
        L = id - `TR_ACT(0);
        if (L % 2 == 0) begin if (!xf_get(`TR_AFF(L), c, n, XFA, u)) return 0; end
        else if (!xf_get(`TR_RES(L / 2), c, n, XFA, u)) begin
            if (!xf_get(xblk_in(L / 2), c, n, XFA, x) || !xf_get(`TR_AFF(L), c, n, XFA, z)) return 0;
            u = xf_sat(x + z, XAW);
        end
        v = u - xf_gam(L, c) * (longint'(1) <<< (XFA - 10));
        y = (v > 0) ? v : xf_rnd(xf_slp(L, c) * v, 11);
        e = xf_sat(y + xf_zet(L, c) * (longint'(1) <<< (XFA - 10)), XAW); efr = XFA; return 1;
    end
    if (id == `TR_BNOUT) begin
        if (!xf_get(`TR_ACT(13), c, n, XFA, x)) return 0;
        e = xf_sat(xf_rnd(xf_scl(14, c) * x + xf_bia(14, c) * (longint'(1) <<< (6 + XFA)), 4 + XFA), XFW); efr = 12; return 1;
    end
    if (id == `TR_DELTA) begin                                        // g = the core's g_q15 output of this run
        if (rn_nstb == 0) return 0;
        gq  = rn_g;
        acc = xf_fp(`CE_FP_HEAD_B + c) * 16384;
        for (t = 0; t < 5; t++) begin
            m = (n + t + 62) % 64;
            for (cc = 0; cc < 64; cc++) begin
                if (!xf_get(`TR_BNOUT, cc, m, 12, f)) return 0;
                acc = acc + xf_fp(`CE_FP_HEAD_W + (c * 66 + cc) * 5 + t) * f;
            end
            for (j = 0; j < 2; j++) begin
                if (!xf_get(`TR_BASE, j, m, 13, bs)) return 0;
                gb  = xf_rnd(gq * bs, 16);
                acc = acc + xf_fp(`CE_FP_HEAD_W + (c * 66 + 64 + j) * 5 + t) * gb;
            end
        end
        e = xf_sat(xf_rnd(acc, 12), XDW); efr = 12; return 1;
    end
    if (id == `TR_OUT) begin
        if (rn_nstb == 0) return 0;
        if (!xf_get(`TR_BASE, c, n, 13, bs) || !xf_get(`TR_DELTA, c, n, 12, dl)) return 0;
        e = xf_rnd(bs * 16384 + (32768 - longint'(rn_g)) * dl, 11); efr = 16; return 1;
    end
    if (id == `TR_HOUT) begin
        if (MODE == 0) return 0;                                      // LS path: the float rule is exact
        if (!XMASK[n]) begin e = 0; efr = 32; return 1; end
        if (!xf_get(`TR_OUT, c, n, 16, oq) || !xf_get(`TR_SCAL, `TR_SC_RMS, 0, 16, rq)) return 0;
        e = oq * rq; efr = 32; return 1;
    end
    return 0;
endfunction

// DELTA tolerance of a core that rounds its g*base head inputs to 2^-12 (ce_core_rtl.v): 2^-13 sum |head_w[c][64..65][t]|
function automatic real xgb_tol(int c);
    real s;
    int  j, t;
    s = 0.0;
    for (j = 0; j < 2; j++) for (t = 0; t < 5; t++) s = s + xabs(xb_fp[`CE_FP_HEAD_W + (c * 66 + 64 + j) * 5 + t]);
    return s / 8192.0;
endfunction

// expected RSign bitmap of bin n from the core's traced input (avail: channels whose input is traced)
function automatic void xiso_bits(int L, int n, output logic [63:0] e, output logic [63:0] avail);
    int c, inid;
    inid = xrs_in(L);
    e = 64'd0; avail = 64'd0;
    for (c = 0; c < 64; c++) if (rh(inid, c, n)) begin
        avail[c] = 1'b1;
        e[c] = (rv(inid, c, n) - xb_beta[L * 64 + c] >= 0.0);
    end
endfunction

//---------------------------------------------------------------------------
// one stage: C++ comparison + isolated check; row = table line, det = element details
//---------------------------------------------------------------------------
task automatic xchk_stage(input int id, output int iso_bad, output int niso, output string row, output string det);
    int  c, n, nch, nbin, ntr, nna, nflip, ngold, i, L, ndet, fr, efr;
    real e, tol, d, e2, s2, maxd, flipm, v, gdv;
    longint er;
    bit  ex, ok;
    logic [63:0] eb, av, rb, bad;
    string sg, si;
    iso_bad = 0; niso = 0; ntr = 0; nna = 0; nflip = 0; ngold = 0; e2 = 0.0; s2 = 0.0; maxd = 0.0; flipm = 0.0;
    row = ""; det = ""; ndet = 0;
    if (!rt_has[id]) return;
    nch = xt_nch(id); nbin = xt_nbin(id);
    if (xt_isbits(id)) begin
        L = id - `TR_RS(0);
        for (n = 0; n < 64; n++) begin
            i = id * 64 + n;
            if (!rt_bok[i]) continue;
            ntr = ntr + 1; rb = rt_b[i];
            if (gd_nch[id] == 64) for (c = 0; c < 64; c++) begin
                gdv = gv(id, c, n); ngold = ngold + 1;
                if ((gdv >= 0.0) != rb[c]) begin nflip = nflip + 1; if (xabs(gdv) > flipm) flipm = xabs(gdv); end
            end
            xiso_bits(L, n, eb, av);
            niso = niso + $countones(av); nna = nna + 64 - $countones(av);
            bad = (eb ^ rb) & av;
            if (bad != 64'd0) begin
                iso_bad = iso_bad + $countones(bad);
                for (c = 0; c < 64 && ndet < 8; c++) if (bad[c]) begin
                    det = {det, $sformatf("\n    %s ch %0d bin %0d: rtl %0d, from its input %0d (in %.6f, beta %.6f)", xname(id), c, n,
                           rb[c], eb[c], rv(xrs_in(L), c, n), xb_beta[L * 64 + c])};
                    ndet = ndet + 1;
                end
            end
        end
        sg = (ngold == 0) ? "no C++ trace" : $sformatf("%0d/%0d bits flipped%s", nflip, ngold,
                                                       (nflip > 0) ? $sformatf(" (max |x-beta| %.2e)", flipm) : "");
        si = (niso == 0) ? "n/a (input not traced)" : ((iso_bad == 0) ? $sformatf("exact %0d bits", niso) :
                                                        $sformatf("FAIL %0d/%0d bits", iso_bad, niso));
        row = {"  ", xpr(xname(id), 6), " ", xpl($sformatf("%0d", ntr), 5), " bins    | C++ ", xpr(sg, 44), " | iso ", si};
        return;
    end
    for (c = 0; c < nch; c++) for (n = 0; n < nbin; n++) begin
        if (!rh(id, c, n)) continue;
        ntr = ntr + 1; v = rv(id, c, n);
        if (c < gd_nch[id]) begin
            gdv = gv(id, c, n); d = v - gdv; e2 = e2 + d * d; s2 = s2 + gdv * gdv; ngold = ngold + 1;
            if (xabs(d) > maxd) maxd = xabs(d);
        end
        if (XFX != 0 && xiso_fx(id, c, n, er, efr)) begin              // exact fixed-point rule
            niso = niso + 1; i = xi(id, c, n);
            if (int'(rt_fr[i]) != efr || rt_raw[i] != er) begin
                iso_bad = iso_bad + 1;
                if (ndet < 8) begin
                    det = {det, $sformatf("\n    %s ch %0d bin %0d: rtl raw %0d (frac %0d), from its inputs %0d (frac %0d), C++ %.9g",
                           xname(id), c, n, rt_raw[i], rt_fr[i], er, efr, (c < gd_nch[id]) ? gv(id, c, n) : 0.0)};
                    ndet = ndet + 1;
                end
            end
            continue;
        end
        ok = xiso(id, c, n, e, ex);
        if (!ok) begin nna = nna + 1; continue; end
        niso = niso + 1;
        fr  = rt_fr[xi(id, c, n)];
        tol = ex ? 0.0 : (real'(ISO_TOL) / (2.0 ** fr) + 1e-9 * (1.0 + xabs(e)));
        if (id == `TR_DELTA && !ex) tol = tol + xgb_tol(c);        // a core may round g*base to the delta format
        if (xabs(v - e) > tol) begin
            iso_bad = iso_bad + 1;
            if (ndet < 8) begin
                det = {det, $sformatf("\n    %s ch %0d bin %0d: rtl %.6f, from its inputs %.6f (diff %.3g, tol %.3g, C++ %.6f)",
                       xname(id), c, n, v, e, v - e, tol, (c < gd_nch[id]) ? gv(id, c, n) : 0.0)};
                ndet = ndet + 1;
            end
        end
    end
    if (id == `TR_SCAL) begin
        sg = "";
        for (c = 0; c < 6; c++) if (rh(id, c, 0))
            sg = {sg, $sformatf("%s %.4g/%.4g ", xsc_name(c), rv(id, c, 0), (c < gd_nch[id]) ? gv(id, c, 0) : 0.0)};
    end else if (ngold == 0)  sg = "no C++ trace";
    else if (e2 == 0.0)       sg = "exact";
    else if (s2 == 0.0)       sg = $sformatf("max diff %.3g (C++ all zero)", maxd);
    else                      sg = $sformatf("NMSE %7.2f dB, max diff %.3g", 10.0 * $log10(e2 / s2), maxd);
    si = (niso == 0) ? "n/a (inputs not traced)" : ((iso_bad == 0) ? $sformatf("%s %0d/%0d", xsel(XFX != 0 && id != `TR_SCAL, "exact", "ok"), niso, ntr) :
                                                     $sformatf("FAIL %0d/%0d", iso_bad, niso));
    if (nna > 0 && niso > 0) si = {si, $sformatf(" (%0d without traced inputs)", nna)};
    row = {"  ", xpr(xname(id), 6), " ", xpl($sformatf("%0d", ntr), 5), " values  | C++ ", xpr(sg, 44), " | iso ", si};
endtask

//---------------------------------------------------------------------------
// check of one run (falling edge after done)
//---------------------------------------------------------------------------
task automatic xchk_check();
    int     k, nb, maxd, nunw, di, dq, ad, id, j, bad, niso, ntrc, nfail, hw_bad, hw_n, w;
    real    e2, s2, nmse, ne_r, ne_g, ne_tol;
    longint lat, tfull, ex;
    bit     hfail, hwarn, pfail, pwarn, sfail, ifail;
    string  sh, ss, sp, st, sv, line, row, det, rows, dets, first, unw, mdl;
    int     first_id;

    g_x.g_trc.imp();
    // ---- H ----
    nb = 0; maxd = 0; nunw = 0; e2 = 0.0; s2 = 0.0; unw = "";
    for (k = 0; k < 64; k++) begin
        if (rn_wc[k] == 0) begin nunw = nunw + 1; unw = {unw, $sformatf(" %0d", k)}; continue; end
        di = rn_hi[k] - gd_hi[k]; dq = rn_hq[k] - gd_hq[k];
        ad = (di < 0) ? -di : di; if (((dq < 0) ? -dq : dq) > ad) ad = (dq < 0) ? -dq : dq;
        if (ad > XH_TOL) nb = nb + 1;
        if (ad > maxd) maxd = ad;
        if (XMASK[k]) begin e2 = e2 + real'(di * di + dq * dq); s2 = s2 + real'(gd_hi[k] * gd_hi[k] + gd_hq[k] * gd_hq[k]); end
    end
    nmse = (e2 == 0.0) ? -999.0 : ((s2 == 0.0) ? 999.0 : 10.0 * $log10(e2 / s2));
    hfail = 0; hwarn = 0;
    if (gd_rc != 0) begin
        sh = $sformatf("C++ reference mode %0d failed (rc %0d): H not checked", XREF, gd_rc); hfail = 1;
    end else if (XH_EXACT) begin
        if (nb == 0 && nunw == 0) sh = (XH_TOL == 0) ? "64/64 exact" : $sformatf("64/64 within %0d LSB", XH_TOL);
        else begin sh = $sformatf("%0d/64 bins differ (max %0d LSB)", nb, maxd); hfail = 1; end
    end else begin
        sh = (nb == 0) ? "64/64 exact" : $sformatf("NMSE %.2f dB, %0d bins differ, max %0d LSB", nmse, nb, maxd);
        if (nmse > NMSE_DB) hwarn = 1;
    end
    // ---- written H vs the core's own HOUT trace ----
    hw_bad = 0; hw_n = 0;
    if (XCHK_TRACE != 0 && rt_has[`TR_HOUT]) for (k = 0; k < 64; k++) if (rn_wc[k] > 0) for (j = 0; j < 2; j++)
        if (rh(`TR_HOUT, j, k)) begin
            if (XFX != 0 && MODE != 0) ex = xsat16(xf_rhe(rt_raw[xi(`TR_HOUT, j, k)], int'(rt_fr[xi(`TR_HOUT, j, k)])));
            else                       ex = xsat16(xrhe(rv(`TR_HOUT, j, k)));
            w = (j == 0) ? rn_hi[k] : rn_hq[k]; hw_n = hw_n + 1;
            if (((w - ex) < 0 ? (ex - w) : (w - ex)) > ((MODE == 0 || XFX != 0) ? 0 : 1)) hw_bad = hw_bad + 1;
        end
    if (hw_bad > 0) begin sh = {sh, $sformatf(", %0d/%0d written values != round(own HOUT)", hw_bad, hw_n)}; hfail = 1; end
    // ---- scalars (noise_est as unsigned 32 bit) ----
    sfail = 0;
    ne_r = real'({1'b0, 32'(rn_ne)}); ne_g = real'({1'b0, 32'(gd_ne)});
    ne_tol = XS_NE_RTOL * ne_g; if (ne_tol < 2.0) ne_tol = 2.0;
    if (rn_nstb == 0) begin ss = "no noise_est_stb"; sfail = 1; end
    else if (rn_snr == gd_snr && rn_g == gd_g && rn_ne == gd_ne) begin ss = "exact"; xs_sexact = xs_sexact + 1; end
    else begin
        ss = $sformatf("snr_q4 %0d/%0d g_q15 %0d/%0d ne %0.0f/%0.0f (rtl/C++)", rn_snr, gd_snr, rn_g, gd_g, ne_r, ne_g);
        if ((rn_snr - gd_snr > XS_SNR_TOL) || (gd_snr - rn_snr > XS_SNR_TOL) ||
            (rn_g - gd_g > XS_G_TOL) || (gd_g - rn_g > XS_G_TOL) || xabs(ne_r - ne_g) > ne_tol) begin
            sfail = 1;
            if (rn_snr == 0 && rn_g == 0 && rn_ne == 0) ss = {ss, " rtl all zero (estimator not implemented?)"};
        end else begin
            ss = {ss, " within tol"};
            if (XS_EXACT != 0) begin sfail = 1; ss = {ss, ", not identical"}; end
        end
    end
    if (rn_nstb > 0) begin
        if (((rn_snr > gd_snr) ? rn_snr - gd_snr : gd_snr - rn_snr) > xs_sd_snr) xs_sd_snr = (rn_snr > gd_snr) ? rn_snr - gd_snr : gd_snr - rn_snr;
        if (((rn_g > gd_g) ? rn_g - gd_g : gd_g - rn_g) > xs_sd_g) xs_sd_g = (rn_g > gd_g) ? rn_g - gd_g : gd_g - rn_g;
        if (xabs(ne_r - ne_g) > xs_sd_ne) xs_sd_ne = xabs(ne_r - ne_g);
    end
    if (rn_nstb > 1) ss = {ss, $sformatf(" (%0d strobes)", rn_nstb)};
    // ---- protocol / latency ----
    pfail = (rn_perr > 0); pwarn = (rn_pwarn > 0);
    sp = rn_pmsg;
    if (nunw > 0) begin pfail = 1; sp = {sp, " bins-never-written:", unw}; end
    if (rn_tlast >= 0 && rn_tdone - rn_tlast < 1) begin pfail = 1; sp = {sp, " done-not-after-last-write"}; end
    else if (rn_tlast >= 0 && rn_tdone - rn_tlast > 1) begin pwarn = 1; sp = {sp, $sformatf(" done-%0d-cycles-after-last-write", rn_tdone - rn_tlast)}; end
    if (rn_late > 0) begin pwarn = 1; sp = {sp, $sformatf(" %0d-late-writes-to-unlit-bins", rn_late)}; end
    lat = rn_tdone - rn_t0 - 2;                                       // = LAT of the C++ core
    tfull = (rn_tfull >= 0) ? (rn_tfull - rn_t0) : -1;                // cycle after start at which H is complete in chan_est
    if (tfull > LAT_BUDGET) begin pwarn = 1; sp = {sp, $sformatf(" H-complete-at-+%0d>budget", tfull)}; end
    if (sp == "") sp = " ok";
    // ---- stages ----
    ifail = 0; ntrc = 0; nfail = 0; first = ""; first_id = -1; rows = ""; dets = "";
    if (XCHK_TRACE != 0) begin
        for (j = 0; j < xo_n; j++) begin
            id = xo_id[j];
            if (!rt_has[id]) continue;
            ntrc = ntrc + 1;
            xchk_stage(id, bad, niso, row, det);
            rows = {rows, "\n", row};
            if (det != "") dets = {dets, det};
            if (bad > 0) begin
                nfail = nfail + 1; ifail = 1; xs_iso_fail[id] = xs_iso_fail[id] + 1;
                if (first_id < 0) begin first_id = id; first = xname(id); xs_first[id] = xs_first[id] + 1; end
            end
        end
        st = (ntrc == 0) ? "no trace" : (ifail ? $sformatf("%0d tensors, iso FAIL in %0d (first divergence %s)", ntrc, nfail, first)
                                               : $sformatf("%0d tensors, iso ok", ntrc));
    end else st = "off";
    // ---- verdict ----
    if (hfail || pfail || ifail) begin sv = "FAIL"; xs_fail = xs_fail + 1; end
    else if (hwarn || pwarn || sfail) begin sv = "WARN"; xs_warn = xs_warn + 1; end
    else begin sv = "PASS"; xs_pass = xs_pass + 1; end
    xs_runs = xs_runs + 1;
    if (nb == 0 && nunw == 0 && gd_rc == 0) xs_hexact = xs_hexact + 1;
    if (gd_rc == 0 && nunw == 0 && xs_nn < 65536) begin xs_nmse[xs_nn] = nmse; xs_nn = xs_nn + 1; end
    if (maxd > xs_hmaxd) xs_hmaxd = maxd;
    if (pfail) xs_perr = xs_perr + 1;
    if (sfail) xs_scal = xs_scal + 1;
    if (tfull > LAT_BUDGET) xs_late = xs_late + 1;
    if (lat < xs_lat_min) xs_lat_min = lat;   if (lat > xs_lat_max) xs_lat_max = lat;
    if (tfull >= 0 && tfull < xs_full_min) xs_full_min = tfull;   if (tfull > xs_full_max) xs_full_max = tfull;
    xchk_nrun = xs_runs; xchk_nfail = xs_fail; xchk_nwarn = xs_warn; xchk_last_ok = (sv == "PASS");
    line = $sformatf("[xchk] run %0d @%0d ns | lat %0d, H complete %s | H %s | scal %s | proto%s | trace %s | %s",
                     rn_idx, $time, lat, (tfull >= 0) ? $sformatf("+%0d", tfull) : "never", sh, ss, sp, st, sv);
    xsay(line);
    if (rows != "" && (XCHK_VERB >= 1 || sv != "PASS")) begin
        // header text through a variable: with only constant arguments xelab tries to fold xpr() at elaboration,
        // stops at its loop limit and reports ERROR [VRFC 10-1757] (the snapshot is still built, but
        // launch_simulation in the GUI treats the elaboration as failed)
        mdl = $sformatf("vs C++ %s model (same input)", (XREF == 1) ? "float" : (XREF == 2) ? "fixed-point" : $sformatf("mode %0d", XREF));
        xlog({"  stage  traced        | ", xpr(mdl, 48), " | isolated (from its own traced inputs)", rows});
    end
    if (dets != "" && (XCHK_VERB >= 2 || ifail)) xlog({"  first mismatching elements:", dets});
    if (ifail && XCHK_VERB < 1) $display("[xchk]   first divergence %s -- see %s", first, `CE_XCHK_LOG);
    if (xfd != 0) $fflush(xfd);
endtask

always @(negedge clk) begin : x_check
    if (rn_ack != rn_req) begin
        rn_ack = rn_req;
        xchk_check();
    end
end

//---------------------------------------------------------------------------
// summary at the end of the simulation
//---------------------------------------------------------------------------
final begin : x_final
    int i, j, id;
    real t, med;
    string s;
    for (i = 1; i < xs_nn; i++) begin                                  // insertion sort of the H NMSEs
        t = xs_nmse[i]; j = i - 1;
        while (j >= 0 && xs_nmse[j] > t) begin xs_nmse[j + 1] = xs_nmse[j]; j = j - 1; end
        xs_nmse[j + 1] = t;
    end
    med = (xs_nn > 0) ? xs_nmse[xs_nn / 2] : 0.0;
    xsay($sformatf("[xchk] ===== summary: IMPL %0d, RTL core %s MODE %0d, C++ reference mode %0d =====",
         IMPL, `CE_RTL_NAME, MODE, XREF));
    xsay($sformatf("[xchk] runs checked %0d: PASS %0d, WARN %0d, FAIL %0d; aborted by reset %0d; events outside a run %0d",
         xs_runs, xs_pass, xs_warn, xs_fail, xs_abort, xs_stray));
    if (xs_nn > 0)
        xsay($sformatf("[xchk] H: %0d/%0d runs identical to C++; NMSE (RTL vs C++) median %s dB, worst %s dB; max |diff| %0d LSB",
             xs_hexact, xs_runs, xdb(med), xdb(xs_nmse[xs_nn - 1]), xs_hmaxd));
    if (xs_runs > 0)
        xsay($sformatf("[xchk] latency (LAT convention) %0d..%0d cycles; H complete in chan_est at start %s (budget %0d, over: %0d runs)",
             xs_lat_min, xs_lat_max, (xs_full_max > 0) ? $sformatf("+%0d..+%0d", xs_full_min, xs_full_max) : "never",
             LAT_BUDGET, xs_late));
    if (rn_act) xsay($sformatf("[xchk] run %0d (started @cycle %0d) still active at the end of the simulation: not checked", rn_idx, rn_t0));
    if (xs_runs > 0)
        xsay($sformatf("[xchk] scalars (noise_est, snr_hat_q4, g_q15): %0d/%0d runs identical to C++; max |diff| snr_q4 %0d, g_q15 %0d, ne %0.0f (%s)",
             xs_sexact, xs_runs, xs_sd_snr, xs_sd_g, xs_sd_ne, (XS_EXACT != 0) ? "exact required" : "tolerance rule"));
    xsay($sformatf("[xchk] runs with protocol errors %0d, with scalar mismatches %0d", xs_perr, xs_scal));
    s = "";
    for (i = 0; i < xo_n; i++) begin id = xo_id[i]; if (xs_iso_fail[id] > 0) s = {s, $sformatf(" %s:%0d(first %0d)", xname(id), xs_iso_fail[id], xs_first[id])}; end
    xsay($sformatf("[xchk] isolated-check failures by tensor (runs):%s", (s == "") ? " none" : s));
    if (xs_runs == 0)     s = "NO RUNS CHECKED";
    else if (xs_fail > 0) s = "FAIL";
    else if (xs_warn > 0) s = "PASS with warnings";
    else                  s = "PASS";
    xsay({"[xchk] RESULT: ", s});
    if (xfd != 0) $fclose(xfd);
end
