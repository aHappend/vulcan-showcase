// rr4: 4 路轮询仲裁器（spec/architecture.md 第 4 节）
// - grant 是组合输出：rst=1 的拍为 0；否则从指针 p 开始按 p, p+1, p+2, p+3 (mod 4)
//   找第一个 req[k]=1，输出 onehot(k)；没有请求时为 0。
// - p 是 2 位寄存器，同步复位到 0；本拍有授权时 p <= k+1 (mod 4)，否则保持。
// 没有 initial 块，所有状态都由同步复位给定。
module rr4 (
    input  wire       clk,
    input  wire       rst,     // 高有效，同步于 clk
    input  wire [3:0] req,
    output wire [3:0] grant    // 组合输出
);

    logic [1:0] p;        // 本拍优先级最高的请求者
    logic [1:0] k;        // 本拍被选中的请求者编号
    logic       found;    // 本拍 req 不为 0
    logic [1:0] idx;

    // 从 p 开始循环查找第一个请求者
    always_comb begin
        k     = p;
        found = 1'b0;
        idx   = p;
        for (int j = 0; j < 4; j++) begin
            idx = p + 2'(j);
            if (!found && req[idx]) begin
                found = 1'b1;
                k     = idx;
            end
        end
    end

    assign grant = (!rst && found) ? (4'b0001 << k) : 4'b0000;

    always_ff @(posedge clk) begin
        if (rst) begin
            p <= 2'd0;
        end else if (found) begin
            p <= k + 2'd1;     // mod 4：2 位自然回绕
        end
    end

endmodule
