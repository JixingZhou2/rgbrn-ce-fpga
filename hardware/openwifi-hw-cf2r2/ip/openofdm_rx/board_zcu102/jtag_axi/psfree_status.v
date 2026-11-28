// SPDX-License-Identifier: Apache-2.0
`timescale 1ns / 1ps
//=============================================================================
// psfree_status.v -- AXI4-Lite status/scratch block for the PS-free JTAG test
//                    architecture (ZCU102, no Zynq PS / no pl_resetn0)
//
// Read-only diagnostics of the clock/reset network that replaces the Zynq PS:
//   0x00 RO  [0] mmcm_locked  [1] aresetn (sys AXI reset released)
//            [2] ce_reset (active high CE-domain reset)
//            [15:8] ce_sync[7:0] (CE-domain counter bits, 2-FF synchronised)
//   0x04 RO  sys_cnt[31:0] free counter in the AXI clock domain (1 count/clock)
//   0x08 RO  [15:0] ce_sync[15:0]  [31] ce_toggle_sync
//   0x0C RW  scratch (write/read-back)
//   0x10 RO  write-transaction counter (increments on every accepted write)
//   0x14 RO  reserved (0)
//   0x3C RO  ID = 32'h5053_4652 ("PSFR")
//
// The CE-domain fields are debug hints only: bits are independently
// synchronised, so a single read is not an atomic counter sample.  Two reads
// taken apart in time prove that the 200 MHz CE clock is running.
//=============================================================================
module psfree_status #(
    parameter integer C_S_AXI_ADDR_WIDTH = 6,
    parameter [31:0]  ID_VALUE           = 32'h5053_4652
) (
    (* X_INTERFACE_INFO = "xilinx.com:signal:clock:1.0 s_axi_aclk CLK" *)
    (* X_INTERFACE_PARAMETER = "ASSOCIATED_BUSIF s_axi, ASSOCIATED_RESET s_axi_aresetn, FREQ_HZ 100000000" *)
    input  wire        s_axi_aclk,
    (* X_INTERFACE_INFO = "xilinx.com:signal:reset:1.0 s_axi_aresetn RST" *)
    (* X_INTERFACE_PARAMETER = "POLARITY ACTIVE_LOW" *)
    input  wire        s_axi_aresetn,

    input  wire        mmcm_locked,
    (* X_INTERFACE_INFO = "xilinx.com:signal:clock:1.0 ce_clk CLK" *)
    (* X_INTERFACE_PARAMETER = "ASSOCIATED_RESET ce_reset, FREQ_HZ 200000000" *)
    input  wire        ce_clk,
    (* X_INTERFACE_INFO = "xilinx.com:signal:reset:1.0 ce_reset RST" *)
    (* X_INTERFACE_PARAMETER = "POLARITY ACTIVE_HIGH" *)
    input  wire        ce_reset,

    input  wire [C_S_AXI_ADDR_WIDTH-1:0] s_axi_awaddr,
    input  wire [2:0]  s_axi_awprot,
    input  wire        s_axi_awvalid,
    output reg         s_axi_awready,
    input  wire [31:0] s_axi_wdata,
    input  wire [3:0]  s_axi_wstrb,
    input  wire        s_axi_wvalid,
    output reg         s_axi_wready,
    output wire [1:0]  s_axi_bresp,
    output reg         s_axi_bvalid,
    input  wire        s_axi_bready,
    input  wire [C_S_AXI_ADDR_WIDTH-1:0] s_axi_araddr,
    input  wire [2:0]  s_axi_arprot,
    input  wire        s_axi_arvalid,
    output reg         s_axi_arready,
    output reg  [31:0] s_axi_rdata,
    output wire [1:0]  s_axi_rresp,
    output reg         s_axi_rvalid,
    input  wire        s_axi_rready
);

//-----------------------------------------------------------------------------
// AXI4-Lite slave (AW and W accepted together, one outstanding transaction)
//-----------------------------------------------------------------------------
localparam integer ADDR_LSB = 2;
localparam integer IDX_W    = C_S_AXI_ADDR_WIDTH - ADDR_LSB;

reg                           aw_en;
reg  [C_S_AXI_ADDR_WIDTH-1:0] aw_addr;
reg  [C_S_AXI_ADDR_WIDTH-1:0] ar_addr;
wire                          wr_en = s_axi_awready & s_axi_awvalid & s_axi_wready & s_axi_wvalid;

assign s_axi_bresp = 2'b00;
assign s_axi_rresp = 2'b00;

always @(posedge s_axi_aclk) begin
    if (!s_axi_aresetn) begin
        s_axi_awready <= 1'b0;
        s_axi_wready  <= 1'b0;
        aw_en         <= 1'b1;
        aw_addr       <= {C_S_AXI_ADDR_WIDTH{1'b0}};
    end else begin
        if (!s_axi_awready && s_axi_awvalid && s_axi_wvalid && aw_en) begin
            s_axi_awready <= 1'b1;
            s_axi_wready  <= 1'b1;
            aw_en         <= 1'b0;
            aw_addr       <= s_axi_awaddr;
        end else begin
            if (s_axi_bready && s_axi_bvalid) aw_en <= 1'b1;
            s_axi_awready <= 1'b0;
            s_axi_wready  <= 1'b0;
        end
    end
end

always @(posedge s_axi_aclk) begin
    if (!s_axi_aresetn)                      s_axi_bvalid <= 1'b0;
    else if (wr_en && !s_axi_bvalid)         s_axi_bvalid <= 1'b1;
    else if (s_axi_bvalid && s_axi_bready)   s_axi_bvalid <= 1'b0;
end

always @(posedge s_axi_aclk) begin
    if (!s_axi_aresetn) begin
        s_axi_arready <= 1'b0;
        ar_addr       <= {C_S_AXI_ADDR_WIDTH{1'b0}};
    end else if (!s_axi_arready && s_axi_arvalid && !s_axi_rvalid) begin
        s_axi_arready <= 1'b1;
        ar_addr       <= s_axi_araddr;
    end else begin
        s_axi_arready <= 1'b0;
    end
end

//-----------------------------------------------------------------------------
// counters, CE-domain counter CDC, write registers
//-----------------------------------------------------------------------------
reg  [31:0] sys_cnt;
reg  [31:0] wr_cnt;
reg  [31:0] scratch;
reg  [31:0] ce_cnt;
reg         ce_toggle;
(* ASYNC_REG = "TRUE" *) reg [15:0] ce_meta;
(* ASYNC_REG = "TRUE" *) reg [15:0] ce_sync;
(* ASYNC_REG = "TRUE" *) reg        tog_meta;
(* ASYNC_REG = "TRUE" *) reg        tog_sync;

wire [IDX_W-1:0] wr_idx = aw_addr[C_S_AXI_ADDR_WIDTH-1:ADDR_LSB];

always @(posedge s_axi_aclk) begin
    if (!s_axi_aresetn) begin
        sys_cnt <= 32'd0;
        wr_cnt  <= 32'd0;
        scratch <= 32'd0;
    end else begin
        sys_cnt <= sys_cnt + 1'b1;
        if (wr_en) wr_cnt <= wr_cnt + 1'b1;
        if (wr_en && wr_idx == 4'd3) scratch <= s_axi_wdata;
    end
end

// CE-domain (200 MHz) free counter; reset by the CE-domain self-reset
always @(posedge ce_clk) begin
    if (ce_reset) begin
        ce_cnt    <= 32'd0;
        ce_toggle <= 1'b0;
    end else begin
        ce_cnt    <= ce_cnt + 1'b1;
        ce_toggle <= ~ce_toggle;
    end
end

// two-FF synchronisers into the AXI clock domain (debug hints only)
always @(posedge s_axi_aclk) begin
    ce_meta  <= ce_cnt[15:0];
    ce_sync  <= ce_meta;
    tog_meta <= ce_toggle;
    tog_sync <= tog_meta;
end

//-----------------------------------------------------------------------------
// read mux
//-----------------------------------------------------------------------------
wire [IDX_W-1:0] rd_idx = ar_addr[C_S_AXI_ADDR_WIDTH-1:ADDR_LSB];

reg [31:0] rdata_mux;
always @(*) begin
    case (rd_idx)
        4'd0:    rdata_mux = {16'd0, ce_sync[7:0], 5'd0, ce_reset, s_axi_aresetn, mmcm_locked};
        4'd1:    rdata_mux = sys_cnt;
        4'd2:    rdata_mux = {tog_sync, 15'd0, ce_sync[15:0]};
        4'd3:    rdata_mux = scratch;
        4'd4:    rdata_mux = wr_cnt;
        4'd5:    rdata_mux = 32'd0;
        4'd15:   rdata_mux = ID_VALUE;
        default: rdata_mux = 32'd0;
    endcase
end

always @(posedge s_axi_aclk) begin
    if (!s_axi_aresetn) begin
        s_axi_rdata  <= 32'd0;
        s_axi_rvalid <= 1'b0;
    end else if (s_axi_arready && s_axi_arvalid && !s_axi_rvalid) begin
        s_axi_rdata  <= rdata_mux;
        s_axi_rvalid <= 1'b1;
    end else if (s_axi_rvalid && s_axi_rready) begin
        s_axi_rvalid <= 1'b0;
    end
end

endmodule