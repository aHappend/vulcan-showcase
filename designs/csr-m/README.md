# Machine-mode CSRs and traps

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261225-2944f0`, ended 2026-12-25.** Every number below comes from the order's report; nothing is estimated.

RISC-V M-mode CSR file and trap entry/return, by simulation and formal proof.

## Result

| Item | Value |
|---|---|
| Board | not in scope (this order stops at simulation) |
| Mutation | 158 mutants, 154 caught; 4 not caught at delivery. All four move the ID register's read address to a neighbour, which is equivalent while the ID parameters are zero (the default). Judged from the diff; no run. |
| RTL | 1 file, 179 lines |
| Time | 5 h 7 min effective (6 h 54 min wall) |

## Not met

- Every contract requirement was proven.
- Mutation testing: 4 mutants not caught at delivery. All four move the ID register's read address to a neighbour, which is equivalent while the ID parameters are zero (the default). Judged from the diff; no run.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| CSR_MAP | yes | proven by its own test | proven |
| CSR_OPS | yes | proven by its own test | proven |
| CSR_ILLEGAL | yes | proven by its own test | proven |
| TRAP_ENTRY | yes | proven by its own test | proven |
| IRQ_ACCEPT | yes | proven by its own test | proven |
| MTVEC_VECTOR | yes | proven by its own test | proven |
| MRET | yes | proven by its own test | proven |
| COUNTERS | yes | proven by its own test | proven |
| EN_HOLD | yes | proven by its own test | proven |
| FV_TRAP_MIE | yes | formal.task:FV_TRAP_MIE == 'pass' | proven |
| FV_MRET_MIE | yes | formal.task:FV_MRET_MIE == 'pass' | proven |
| FV_MEPC_ALIGN | yes | formal.task:FV_MEPC_ALIGN == 'pass' | proven |
| FV_IRQ | yes | formal.task:FV_IRQ == 'pass' | proven |
| FV_NO_WRITE | yes | formal.task:FV_NO_WRITE == 'pass' | proven |
| LINT | yes | lint.errors == 0 | proven |
| LINT_WARN |  | lint.warnings == 0 | proven |

## Files

- `rtl/`: 1 file written for this order.
- `tests/`: 3 test and reference-model files.
- `bench/`: 1 file.
- Left out: 7 generated data files or files over 256 KB (such as board vectors).
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
