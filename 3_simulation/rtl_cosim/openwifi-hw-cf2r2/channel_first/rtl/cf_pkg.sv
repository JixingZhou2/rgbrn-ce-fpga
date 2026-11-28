package cf_pkg;
  // Every field travels with its frame across the layer-boundary ownership fence.
  typedef struct packed {
    logic [63:0][18:0] base_r;
    logic [63:0][18:0] base_i;
    logic [31:0] rms;
    logic [15:0] g;
    logic [15:0] snr;
    logic [31:0] noise;
    logic [31:0] tag;
  } cf_context_t;
endpackage
