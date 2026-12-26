// prbs_poly: 64 steps of the two-tap recurrence s[n] = s[n-M] xor s[n-N] (x^N + x^M + 1), combinational.
// st: the N most recent (not inverted) bits, bit k = s[n0 + k - N] (bit 0 the oldest).
// w : the next 64 bits, w[j] = s[n0 + j] (bit 0 the earliest), not inverted.
// nx: the state after those 64 bits, = w[63:64-N].
module prbs_poly #(
    parameter int N = 7,
    parameter int M = 6
) (
    input  logic [N-1:0] st,
    output logic [63:0]  w,
    output logic [N-1:0] nx
);
    // x[j + N] = s[n0 + j]; x[k] = st[k] for k < N
    function automatic logic [N+63:0] run(input logic [N-1:0] s);
        logic [N+63:0] x;
        x = '0;
        x[N-1:0] = s;
        for (int n = 0; n < 64; n++) x[n+N] = x[n+N-M] ^ x[n];
        return x;
    endfunction

    logic [N+63:0] x;
    assign x  = run(st);
    assign w  = x[N+63:N];
    assign nx = x[N+63:64];
endmodule
