// ce_core_dpi.sv —— ce_core 接口的 DPI-C 实现 (C++ 模型代替 RTL 核)
// -----------------------------------------------------------------------------
// 端口与 claude/chan-est-nn-interface.md 中冻结的 ce_core 接口一致; 后续 ce_core_rtl.v
// 接同一端口即可替换本模块, 外壳 chan_est_nn / testbench / 向量 / 判据均不变.
// 时序模型: start 后 64 拍按 y_raddr 读捕获缓冲 (1 拍同步读), 调用 DPI (零仿真时间),
// 在 start+LAT-64 起用 64 拍写影子 RAM, done 在 start+LAT.
// LAT 即 RTL 架构档位: 130(理想) / 1226(s16-A 全展开) / 2122(s16-D 共享引擎) / 2506(s16-B).
`timescale 1ns/1ns

module ce_core_dpi #(
    parameter integer LAT  = 130,     // start -> done 的总拍数 (>=130)
    parameter integer MODE = 1        // 0=直通 LS 平均, 1=浮点参考, 2=定点(未实现, C++ 返回 -1)
) (
    input  wire        clk,
    input  wire        rst,
    input  wire        start,          // 1 拍脉冲: 第二段 LTS 已全部写入捕获缓冲

    output reg  [5:0]  y_raddr,        // 捕获缓冲读地址 (1 拍同步读)
    input  wire [31:0] y1_rdata,       // {I16,Q16}
    input  wire [31:0] y2_rdata,

    output reg         h_we,           // 写影子 RAM
    output reg  [5:0]  h_waddr,
    output reg  [31:0] h_wdata,        // {I16,Q16}, 与 sample_in 同标度
    output reg         done,           // 最后一次 h_we 之后 1 拍脉冲

    output reg  [31:0] noise_est,      // D = P-2|C| (pc 口径)
    output reg         noise_est_stb,
    output reg  [15:0] snr_hat_q4,     // snr_feat, Q11.4 dB
    output reg  [15:0] g_q15,          // 门控 g, Q0.15
    output reg  [31:0] call_cnt        // 调用计数 (诊断)
);

    import "DPI-C" function int ce_core_run_dpi(
        input  int y1_i[64], input int y1_q[64],
        input  int y2_i[64], input int y2_q[64],
        output int h_i[64],  output int h_q[64],
        output int noise_est_o, output int snr_hat_q4_o, output int g_q15_o,
        input  int mode);

    int y1_i[64], y1_q[64], y2_i[64], y2_q[64];
    int h_i[64],  h_q[64];
    int ne_o, snr_o, g_o, rc;

    localparam integer RD_END   = 64;          // 读地址 0..63 在 cyc 0..63 给出, 数据在 cyc 1..64 回来
    localparam integer WR_START = LAT - 64;    // 写 64 拍
    reg [31:0] cyc;
    reg        busy;

    initial begin
        if (LAT < 130) $fatal(1, "ce_core_dpi: LAT=%0d too small (need >=130)", LAT);
    end

    always @(posedge clk) begin
        if (rst) begin
            busy <= 1'b0; cyc <= 0; y_raddr <= 6'd0;
            h_we <= 1'b0; h_waddr <= 6'd0; h_wdata <= 32'd0; done <= 1'b0;
            noise_est <= 32'd0; noise_est_stb <= 1'b0; snr_hat_q4 <= 16'd0; g_q15 <= 16'd0;
            call_cnt <= 32'd0;
        end else begin
            h_we          <= 1'b0;
            done          <= 1'b0;
            noise_est_stb <= 1'b0;

            if (!busy) begin
                if (start) begin busy <= 1'b1; cyc <= 0; y_raddr <= 6'd0; end
            end else begin
                cyc <= cyc + 1;

                // ---- 读捕获缓冲: cyc 处给出地址 cyc, 数据在 cyc+1 有效 ----
                if (cyc < RD_END - 1) y_raddr <= cyc[5:0] + 6'd1;
                if (cyc >= 1 && cyc <= RD_END) begin
                    y1_i[cyc-1] <= $signed(y1_rdata[31:16]);
                    y1_q[cyc-1] <= $signed(y1_rdata[15:0]);
                    y2_i[cyc-1] <= $signed(y2_rdata[31:16]);
                    y2_q[cyc-1] <= $signed(y2_rdata[15:0]);
                end

                // ---- 调用 C++ 核 (零仿真时间) ----
                if (cyc == RD_END + 1) begin
                    rc = ce_core_run_dpi(y1_i, y1_q, y2_i, y2_q, h_i, h_q, ne_o, snr_o, g_o, MODE);
                    if (rc != 0) $fatal(1, "ce_core_run_dpi returned %0d (mode=%0d)", rc, MODE);
                    noise_est     <= ne_o;
                    snr_hat_q4    <= snr_o[15:0];
                    g_q15         <= g_o[15:0];
                    noise_est_stb <= 1'b1;
                    call_cnt      <= call_cnt + 1;
                end

                // ---- 写影子 RAM ----
                if (cyc >= WR_START && cyc < WR_START + 64) begin
                    h_we    <= 1'b1;
                    h_waddr <= cyc - WR_START;
                    h_wdata <= {h_i[cyc-WR_START][15:0], h_q[cyc-WR_START][15:0]};
                end

                if (cyc == LAT) begin done <= 1'b1; busy <= 1'b0; end
            end
        end
    end
endmodule
