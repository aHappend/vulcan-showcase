// regfile32：RV32 整数寄存器堆，32 x 32 位，两个组合读口、一个同步写口（spec/architecture.md）。
//  - x0 不占触发器，读 x0 恒 0；x1..x31 共 992 个触发器。
//  - rst_n 同步低有效复位：上升沿采到 rst_n=0 时 x1..x31 清 0，复位优先于写。
//  - 组合读 + 写优先旁路（spec 第 3 节公式逐字实现）：
//      byp    = we && rst_n && (waddr != 0) && (waddr == raddr)
//      rdata  = (raddr == 0) ? 0 : byp ? wdata : R[raddr]
//  - 读多路器写成数组索引（Yosys/abc 映射成 mux 树），旁路选择和 x0 屏蔽放在多路器之后。
module regfile32 (
    input  logic        clk,
    input  logic        rst_n,
    input  logic [4:0]  raddr1,
    input  logic [4:0]  raddr2,
    output logic [31:0] rdata1,
    output logic [31:0] rdata2,
    input  logic        we,
    input  logic [4:0]  waddr,
    input  logic [31:0] wdata
);
    logic [31:0] regs [1:31];   // x1..x31
    logic [31:0] rf   [0:31];   // 读视图：rf[0] 恒 0

    for (genvar i = 1; i < 32; i++) begin : g_reg
        always_ff @(posedge clk) begin
            if (!rst_n)                       regs[i] <= 32'h0;   // 同步复位，优先于写
            else if (we && waddr == 5'(i))    regs[i] <= wdata;   // 写 x0 不命中任何寄存器
        end
        assign rf[i] = regs[i];
    end
    assign rf[0] = 32'h0;

    logic byp1, byp2;
    assign byp1 = we && rst_n && (waddr != 5'd0) && (waddr == raddr1);
    assign byp2 = we && rst_n && (waddr != 5'd0) && (waddr == raddr2);

    assign rdata1 = (raddr1 == 5'd0) ? 32'h0 : byp1 ? wdata : rf[raddr1];
    assign rdata2 = (raddr2 == 5'd0) ? 32'h0 : byp2 ? wdata : rf[raddr2];
endmodule
