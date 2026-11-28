`timescale 1ns/1ps
// Eight-stage binary PE. Numeric widths, rounding and saturation
// remain unchanged. Weight and residual accompany issue; scale is consumed
// two edges later, bias three, gamma five, slope six, zeta seven. cf_block
// aligns each coefficient to its consuming stage, including folded groups.
module cf_binary_pe #(
    parameter integer AW = 24,
    parameter integer FA = 10
) (
    input  wire clk, rst,
    input  wire v_i,
    input  wire [5:0] bin_i,
    input  wire residual_i,
    input  wire signed [AW-1:0] res_i,
    input  wire [63:0] a_m, a_0, a_p,
    input  wire [191:0] weight_i,
    input  wire [19:0] scale_i,
    input  wire [15:0] bias_i, gamma_i, slope_i, zeta_i,
    output wire v_o,
    output wire [5:0] bin_o,
    output logic signed [AW-1:0] a_o
);
    localparam signed [AW:0] AMAX = (1 <<< (AW-1)) - 1;
    localparam signed [AW:0] AMIN = -(1 <<< (AW-1));
    function automatic signed [AW-1:0] sat_a(input signed [AW+8:0] x);
        sat_a = (x > AMAX) ? AMAX[AW-1:0] :
                (x < AMIN) ? AMIN[AW-1:0] : x[AW-1:0];
    endfunction
    function automatic [6:0] pop64(input [63:0] x);
        integer k;
        begin
            pop64 = 0;
            for (k=0; k<64; k=k+1) pop64 = pop64 + {6'd0,x[k]};
        end
    endfunction

    wire [6:0] mism_m = pop64(weight_i[63:0] ^ a_m);
    wire [6:0] mism_0 = pop64(weight_i[127:64] ^ a_0);
    wire [6:0] mism_p = pop64(weight_i[191:128] ^ a_p);
    logic [6:0] pop_m_r, pop_0_r, pop_p_r;
    wire [7:0] mism = {1'b0,pop_m_r}+{1'b0,pop_0_r}+{1'b0,pop_p_r};
    logic signed [9:0] p1;
    logic signed [44:0] product2;
    logic signed [AW-1:0] z3, u4;
    logic signed [AW-1:0] residual_delay [0:3];
    logic [3:0] residual_valid;
    logic signed [AW:0] shifted5, shifted6;
    logic signed [44:0] slope_product6;
    wire signed [44:0] affine_sum = product2 + $signed(bias_i)*64 +
                                    (45'sd1 <<< (15-FA));
    wire signed [44:0] affine_shift = affine_sum >>> (16-FA);
    wire signed [AW+8:0] residual_sum = residual_delay[3] + z3;
    wire signed [AW:0] gamma_scaled = $signed(gamma_i)*(1 <<< (FA-10));
    wire signed [44:0] negative_value = (slope_product6+45'sd1024) >>> 11;
    wire signed [AW+8:0] activated_value = (shifted6>0) ? shifted6 :
                                           $signed(negative_value[AW+8:0]);
    wire signed [AW+8:0] activated_sum = activated_value +
                                       $signed(zeta_i)*(1 <<< (FA-10));
    logic [7:0] valid_pipe;
    logic [5:0] bin_pipe [0:7];
    assign v_o = valid_pipe[7];
    assign bin_o = bin_pipe[7];
    // Only validity is reset. Arithmetic/bin/residual storage may contain stale
    // values while v_o is zero; every accepted token overwrites its full data
    // path before it can become valid. Reset flushes every outstanding token.
    integer i;
    always_ff @(posedge clk) begin
        if (rst) begin
            valid_pipe <= '0;
            residual_valid <= '0;
        end else begin
            valid_pipe <= {valid_pipe[6:0],v_i};
            residual_valid <= {residual_valid[2:0],residual_i};
        end
    end
    always_ff @(posedge clk) begin
        bin_pipe[0] <= bin_i;
        for (i=1; i<8; i=i+1) bin_pipe[i] <= bin_pipe[i-1];
        residual_delay[0] <= res_i;
        residual_delay[1] <= residual_delay[0];
        residual_delay[2] <= residual_delay[1];
        residual_delay[3] <= residual_delay[2];
        pop_m_r <= mism_m; pop_0_r <= mism_0; pop_p_r <= mism_p;
        p1 <= 10'sd192-$signed({1'b0,mism,1'b0});
        product2 <= $signed(scale_i)*p1;
        // Deliberately truncate here, matching the original BN operator.
        z3 <= affine_shift[AW-1:0];
        u4 <= residual_valid[3] ? sat_a(residual_sum) : z3;
        shifted5 <= u4-gamma_scaled;
        shifted6 <= shifted5;
        slope_product6 <= shifted5*$signed(slope_i);
        a_o <= sat_a(activated_sum);
    end
    initial if (AW!=24 || FA!=10)
        $fatal(1,"cf_binary_pe: this implementation requires the existing Q14.10 activation format");
endmodule
