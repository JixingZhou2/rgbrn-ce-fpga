// Register the signed exponent difference before its low-60-bit product.
`timescale 1ns/1ns
`include "ce_core_rtl_defs.vh"
//=============================================================================
// ce_snr_pc -- pc SNR estimator + gate of ce_core_rtl (the C++ noise_feat_db, CE_NOISE_MODE 2, and the gate)
//
// C++ (ce_core_model.cpp, double, on x = H / rms):
//   P = sum |x1|^2 + |x2|^2, C = sum x1 conj(x2), D = max(P - 2|C|, 1e-9), r = clip(2|C| / D, 1e-3, 1e6)
//   snr = 10 log10(r), g = 1 / (1 + exp(-(snr - mu) / gate_s)), noise_est = D rms^2
//   outputs: snr_hat_q4 = nearbyint(16 snr), g_q15 = nearbyint(32768 g), noise_est = nearbyint(ne) (uint32 sat)
// here: the same quantities from the integer sums of H (r and D rms^2 do not depend on rms), sums over the lit
//   bins (h = 0 on the others; |h| <= 32768):
//   P  = sum h1r^2 + h1i^2 + h2r^2 + h2i^2   (< 2^38)     Cr = sum h1r h2r + h1i h2i,  Ci = sum h1i h2r - h1r h2i
//   Q  = Cr^2 + Ci^2 = |C|^2 (< 2^74, exact),  X = P + 2 Cr = sum |H1+H2|^2 = 208 rms^2
//   normalisation k = 55 - msb(P) (P_n = P 2^k in [2^55, 2^56));  S_n = isqrt(Q 4^k) = floor(|C| 2^k)  (exact)
//   D_n = P_n - 2 S_n;  noise_est = sat32(max(P - round(2|C|), round(1e-9 X / 208)))   (exact; round(2|C|) from
//         floor(4|C|) = the root after sqrt iteration 56-k; the second term is the C++ clamp D >= 1e-9)
//   snr = 10 log10(2 S_n / D_n): both logarithms by shift-and-add (normalise to [1,2), multiply by 1 + 2^-i while
//         < 2, i = 1..40) with dB tables, clipped to [-30, 60] dB (S_n = 0: -30, D_n = 0: 60)
//   gate: y = mu - snr (dB), |t| = |y| / (gate_s ln2) = n + f, w = 2^-|t| = 2^-(n+1) 2^(1-f) (exp2 by shift-and-add,
//         tables gate_s ln(1+2^-i), i = 1..42), h = 1/(1+w) (restoring division, 17 bits), g = h (y <= 0) or 1-h;
//         |t| >= 16: w = 0 (g_q15 = 32768 or 0 exactly as in C++)
//   constants: bnn_snr.mem (export_snr_params.py, from the same header as the C++ core, Q11.48 dB)
// error of the values before rounding (vs exact arithmetic, measured on 39k vectors): snr < 2e-10 dB
//   (16 snr: 3e-9 LSB), 32768 g < 7e-9 LSB, noise_est exact; the C++ double model itself is off by up to 4e-8 /
//   1e-8 / 1e-4 LSB. Model: claude_work/rtlce/snr/snrmodel.py (bit-accurate, same integers).
// timing: go (with or after the last acc_en) -> done 207 cycles later; 8 multipliers
//   17x17 (accumulation), otherwise adders, shifters and a 128 x 60 bit ROM.
//=============================================================================
module ce_snr_pc (
    input  wire               clk,
    input  wire               rst,
    input  wire               clr,          // clear the sums (start of a run)
    input  wire               acc_en,       // add the bin on h1r..h2i (h = 0 on unlit bins)
    input  wire signed [16:0] h1r,
    input  wire signed [16:0] h1i,
    input  wire signed [16:0] h2r,
    input  wire signed [16:0] h2i,
    input  wire               go,           // all bins given (with or after the last acc_en): compute
    output wire               busy,
    output reg                done,         // 1 cycle; the outputs below stay valid until the next go
    output reg  [31:0]        noise_est,
    output reg  [15:0]        snr_q4,       // signed, 1/16 dB
    output reg  [15:0]        g_q15,        // 0..32768
    output reg  signed [59:0] snr_fx,       // snr (dB), 48 fraction bits, clipped                         (trace)
    output reg  [55:0]        ne_fx,        // P - 2|C| (y^2 scale, unclamped) = ne_fx / 2^ne_frac (< 1 LSB)  (trace)
    output reg  [5:0]         ne_frac,
    output reg  [16:0]        g_fx,         // 65536 g (floor(65536 h) or 65536 - that)                    (trace)
    output reg  [39:0]        xsum          // X = sum |H1+H2|^2 = 208 rms^2 (valid from 3 cycles after go)
);

//---------------------------------------------------------------- constants (bnn_snr.mem, Q11.48)
reg [59:0] rom [0:`CE_ROM_SNR-1];
initial begin
    $readmemh({`CE_PARAM_DIR, "bnn_snr.mem"}, rom);
`ifndef SYNTHESIS
    if (rom[`CE_SNR_FMT] !== ((`CE_PF_SNR << 16) | (`CE_SNR_NL << 8) | `CE_SNR_NE))
        $display("ce_snr_pc: bnn_snr.mem format word %h does not match CE_PF_SNR / CE_SNR_NL / CE_SNR_NE", rom[`CE_SNR_FMT]);
`endif
end
wire signed [59:0] c_kdb  = rom[`CE_SNR_KDB];     // 10 log10(2)
wire signed [59:0] c_mu   = rom[`CE_SNR_MU];      // mu
wire        [59:0] c_tln2 = rom[`CE_SNR_TLN2];    // gate_s ln2 (> 0)
localparam signed [59:0] SNR_HI = 60'sh03c000000000000;   //  60 dB
localparam signed [59:0] SNR_LO = 60'shfe2000000000000;   // -30 dB

//---------------------------------------------------------------- sums (2-stage pipeline: products, accumulate)
reg signed [33:0] m_aa, m_bb, m_cc, m_dd, m_ac, m_bd, m_bc, m_ad;
reg               acc_en_d;
reg        [39:0] sp;                               // P  (< 2^38)
reg signed [39:0] scr, sci;                         // Cr, Ci (|.| < 2^37)
always @(posedge clk) begin
    m_aa <= h1r * h1r;  m_bb <= h1i * h1i;  m_cc <= h2r * h2r;  m_dd <= h2i * h2i;
    m_ac <= h1r * h2r;  m_bd <= h1i * h2i;  m_bc <= h1i * h2r;  m_ad <= h1r * h2i;
    acc_en_d <= acc_en && !clr;
    if (rst || clr) begin
        sp <= 40'd0; scr <= 40'sd0; sci <= 40'sd0;
    end else if (acc_en_d) begin
        sp  <= sp  + $unsigned(m_aa + m_bb + m_cc + m_dd);
        scr <= scr + (m_ac + m_bd);
        sci <= sci + (m_bc - m_ad);
    end
end

//---------------------------------------------------------------- sequencer
localparam [4:0] E_IDLE = 5'd0,  E_WAIT = 5'd1,  E_PREP = 5'd2,  E_SQR  = 5'd3,   // Q = Cr^2 + Ci^2
                 E_RT0  = 5'd4,  E_ROOT = 5'd5,                                     // S_n = isqrt(Q 4^k)
                 E_LG0  = 5'd6,  E_LG1  = 5'd7,  E_LOG  = 5'd8,  E_LGF  = 5'd9,     // 10 log10(2 S_n / D_n)
                 E_GT0  = 5'd10, E_GT1  = 5'd11, E_TINT = 5'd12,                    // y = mu - snr, |t| = n + f
                 E_EX0  = 5'd13, E_EXP  = 5'd14,                                    // 2^(1-f)
                 E_DV0  = 5'd15, E_DIV  = 5'd16, E_FIN  = 5'd17;                    // h = 1/(1+w), g
localparam [4:0] E_DMUL=5'd18, E_DLOAD=5'd19;
reg signed [6:0] de_r;
wire signed [66:0] de_pipe_product=de_r*c_kdb;
reg  [4:0]  es;
reg  [6:0]  it;
assign busy = (es != E_IDLE);
wire [6:0]  rom_a = (es == E_EXP) ? (`CE_SNR_TE + it) : (`CE_SNR_TDB + it);   // the one table read port:
wire [59:0] rom_q = rom[rom_a];                                               //   E_EXP TE[it], E_LOG TDB[it]

function [5:0] msb56;                               // index of the most significant 1 (0 for v = 0)
    input [55:0] v;
    integer j;
    begin
        msb56 = 6'd0;
        for (j = 0; j < 56; j = j + 1) if (v[j]) msb56 = j[5:0];
    end
endfunction

// ---- Q = Cr^2 + Ci^2, MSB-first shift-and-add over the 37 bits of |Cr|, |Ci|
reg  [36:0] ar, ai, mr, mi;                         // |Cr|, |Ci| (multiplicand), multiplier bits (shifted left)
reg  [74:0] q;
reg  [5:0]  k;                                      // normalisation shift, 18..55
reg  [55:0] pn;                                     // P 2^k
reg  [38:0] ps;                                     // P
reg  [40:0] xs;                                     // X = P + 2 Cr (>= 0)
// ---- square root (restoring, 2 radicand bits per iteration, 55 result bits)
reg  [73:0] rad;                                    // Q 4^k, 74-bit window (the lowest 36 bits are 0)
reg  [55:0] rem;
reg  [54:0] root;
reg  [38:0] f4s;                                    // floor(4 |C|)
wire [57:0] rt_rem2  = {rem, rad[73:72]};
wire [57:0] rt_trial = {1'b0, root, 2'b01};
wire        rt_ge    = (rt_rem2 >= rt_trial);
wire [57:0] rt_sub   = rt_rem2 - rt_trial;
// ---- logarithms
wire [55:0] lg_va = {root, 1'b0};                   // 2 S_n
wire [55:0] lg_vb = pn - {root, 1'b0};              // D_n
reg  [55:0] va, vb;
reg         s0, d0;                                 // S_n = 0, D_n = 0
reg  [5:0]  ea, eb;
reg  [49:0] xa, xb;                                 // mantissas, Q2.48, in [1, 2)
wire [55:0] nrm_a = va << (6'd55 - ea);
wire [55:0] nrm_b = vb << (6'd55 - eb);
wire signed [6:0]  de   = $signed({1'b0, ea}) - $signed({1'b0, eb});
wire signed [66:0] de_k = de * c_kdb;
wire [49:0] xa_t = xa + (xa >> it);
wire [49:0] xb_t = xb + (xb >> it);
wire        da = ~xa_t[49];                         // x (1 + 2^-it) < 2
wire        db = ~xb_t[49];
reg  signed [59:0] acc;                             // 10 log10(2 S_n) - 10 log10(D_n)
reg         upd;                                    // pending table step of the previous E_LOG cycle
reg  [1:0]  upd_d;                                  // {da, db} of that step
reg  [59:0] upd_t;                                  // TDB[i] of that step
// ---- noise_est
wire [38:0] ne_raw = ps - ((f4s + 39'd1) >> 1);     // P - round(2|C|)
wire [1:0]  ne_cl  = ((xs > 41'd104000000000) ? 2'd1 : 2'd0) + ((xs >= 41'd312000000000) ? 2'd1 : 2'd0);
// ---- gate
wire signed [59:0] snr_c = s0 ? SNR_LO : d0 ? SNR_HI : (acc > SNR_HI) ? SNR_HI : (acc < SNR_LO) ? SNR_LO : acc;
wire signed [59:0] snr_r = snr_c + 60'sd8796093022208;          // + 2^43: round half up to 1/16 dB
reg  signed [59:0] yv;                              // mu - snr
reg  [58:0] am;                                     // |y|, then f / c1 (dB) after E_TINT
reg         sgn, sat;                               // y <= 0 (g = h), |t| >= 16
reg  [3:0]  n;
wire [58:0] ti_j = {c_tln2[58:0]} << it[1:0];       // 2^j gate_s ln2
reg  signed [59:0] y1;                              // (1 - f) / c1, dB
wire [59:0] te_i = rom_q;                           // gate_s ln(1 + 2^-it)  (E_EXP)
reg  [49:0] xe;                                     // 2^(1-f), Q2.48
wire [49:0] xe_t = xe + (xe >> it);
reg  [49:0] den;                                    // 2^48 (1 + w)
reg  [50:0] rr;
reg  [16:0] qq;                                     // floor(65536 / (1 + w))
wire [50:0] dv_r2 = {rr[49:0], 1'b0};
wire        dv_ge = (dv_r2 >= {1'b0, den});
wire [16:0] g_r   = (qq + 17'd1) >> 1;              // round(32768 h)

always @(posedge clk) begin
    if (rst) begin
        es <= E_IDLE; it <= 7'd0; done <= 1'b0; upd <= 1'b0; de_r <= 0;
    end else begin
        done <= 1'b0;
        upd  <= 1'b0;
        case (es)
        E_IDLE: if (go) es <= E_WAIT;               // the last product is in the sums after 2 cycles
        E_WAIT: es <= E_PREP;
        E_PREP: begin
            ar <= scr[39] ? -scr[36:0] : scr[36:0];  ai <= sci[39] ? -sci[36:0] : sci[36:0];
            mr <= scr[39] ? -scr[36:0] : scr[36:0];  mi <= sci[39] ? -sci[36:0] : sci[36:0];
            q  <= 75'd0;
            k  <= 6'd55 - msb56({16'd0, sp});
            ps <= sp[38:0];
            xs <= {1'b0, sp} + {scr[39], scr} + {scr[39], scr};
            xsum <= sp + scr + scr;
            it <= 7'd0; es <= E_SQR;
        end
        E_SQR: begin                                // 37 iterations
            q  <= {q[73:0], 1'b0} + (mr[36] ? {38'd0, ar} : 75'd0) + (mi[36] ? {38'd0, ai} : 75'd0);
            mr <= {mr[35:0], 1'b0};  mi <= {mi[35:0], 1'b0};
            it <= it + 7'd1;
            if (it == 7'd36) es <= E_RT0;
        end
        E_RT0: begin
            rad  <= q[73:0] << ({k, 1'b0} - 7'd36);
            pn   <= {17'd0, ps} << k;
            rem  <= 56'd0; root <= 55'd0; f4s <= 39'd0;
            it   <= 7'd0; es <= E_ROOT;
        end
        E_ROOT: begin                               // 55 iterations: root = S_n >> (54 - it) afterwards
            rem  <= rt_ge ? rt_sub[55:0] : rt_rem2[55:0];
            root <= {root[53:0], rt_ge};
            rad  <= {rad[71:0], 2'b00};
            if (it == 7'd56 - {1'b0, k}) f4s <= {root[37:0], rt_ge};
            it   <= it + 7'd1;
            if (it == 7'd54) es <= E_LG0;
        end
        E_LG0: begin
            va <= lg_va; vb <= lg_vb;
            s0 <= (root == 55'd0); d0 <= (lg_vb == 56'd0);
            ea <= msb56(lg_va); eb <= msb56(lg_vb);
            ne_fx <= lg_vb >> 1; ne_frac <= k - 6'd1;
            es <= E_LG1;
        end
        E_LG1: begin
            xa  <= {1'b0, nrm_a[55:7]};  xb <= {1'b0, nrm_b[55:7]};
            de_r <= de;
            noise_est <= (ne_raw > {37'd0, ne_cl}) ? ((ne_raw[38:32] != 7'd0) ? 32'hffffffff : ne_raw[31:0]) : {30'd0, ne_cl};
            it  <= 7'd1; es <= E_DMUL;
        end
        E_DMUL: begin acc <= de_pipe_product[59:0]; es <= E_LOG; end
        E_LOG: begin                                // 40 iterations; the table step is applied one cycle later
            if (da) xa <= xa_t;
            if (db) xb <= xb_t;
            upd <= 1'b1; upd_d <= {da, db}; upd_t <= rom_q;              // TDB[it]
            it  <= it + 7'd1;
            if (it == `CE_SNR_NL) es <= E_LGF;
        end
        E_LGF: es <= E_GT0;                         // last table step
        E_GT0: begin
            snr_fx <= snr_c;
            snr_q4 <= snr_r[59:44];
            yv     <= c_mu - snr_c;
            es     <= E_GT1;
        end
        E_GT1: begin
            am  <= yv[59] ? -yv[58:0] : yv[58:0];
            sgn <= yv[59] || (yv == 60'sd0);
            sat <= ((yv[59] ? -yv[58:0] : yv[58:0]) >= {c_tln2[54:0], 4'd0});
            n   <= 4'd0;
            it  <= 7'd3; es <= E_TINT;
        end
        E_TINT: begin                               // 4 iterations j = 3..0: n = floor(|y| / (gate_s ln2))
            if (am >= ti_j) begin am <= am - ti_j; n[it[1:0]] <= 1'b1; end
            it <= it - 7'd1;
            if (it == 7'd0) es <= E_EX0;
        end
        E_EX0: begin
            y1 <= $signed({1'b0, c_tln2[58:0]}) - $signed({1'b0, am});
            xe <= 50'd1 << 48;
            it <= 7'd1; es <= E_EXP;
        end
        E_EXP: begin                                // 42 iterations
            if (y1 >= $signed(te_i)) begin y1 <= y1 - $signed(te_i); xe <= xe_t; end
            it <= it + 7'd1;
            if (it == `CE_SNR_NE) es <= E_DV0;
        end
        E_DV0: begin
            den <= (50'd1 << 48) + (sat ? 50'd0 : (xe >> ({3'd0, n} + 7'd1)));
            rr  <= 51'd1 << 47; qq <= 17'd0;
            it  <= 7'd0; es <= E_DIV;
        end
        E_DIV: begin                                // 17 iterations
            rr <= dv_ge ? (dv_r2 - {1'b0, den}) : dv_r2;
            qq <= {qq[15:0], dv_ge};
            it <= it + 7'd1;
            if (it == 7'd16) es <= E_FIN;
        end
        E_FIN: begin
            g_q15 <= sgn ? g_r[15:0] : 16'd32768 - g_r[15:0];      // g_r <= 32768
            g_fx  <= sgn ? qq : 17'd65536 - qq;
            done  <= 1'b1;
            es    <= E_IDLE;
        end
        default: es <= E_IDLE;
        endcase
        if (upd) begin                              // acc -= (da - db) TDB[i]
            if (upd_d == 2'b10) acc <= acc - $signed(upd_t);
            if (upd_d == 2'b01) acc <= acc + $signed(upd_t);
        end
    end
end

endmodule
