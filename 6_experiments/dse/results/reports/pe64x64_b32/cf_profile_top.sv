module cf_profile_top(
 input wire clk,rst,in_valid,out_ready,in_last,
 output wire in_ready,out_valid,out_last,input_protocol_error,
 input wire [31:0] in_y1,in_y2,in_tag,
 output wire [31:0] out_h,out_noise,out_tag,
 output wire [15:0] out_snr,out_g
);
 ce_cf_stream #(.SPATIAL_LANES(2),.ENGINE_PE('{64,64}),.BANKS('{32,2,32,2,32,2,32,2,32,2,32,2,32,2,32})) u_core(.*);
endmodule
