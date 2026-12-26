# 4-way arbiter, formally proved

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261225-927bfc`, ended 2026-12-25.** Every number below comes from the order's report; nothing is estimated.

Mutual exclusion, no idle grant and a stated fairness bound, proved formally.

## Result

| Item | Value |
|---|---|
| Board | not in scope (this order stops at simulation) |
| Mutation | 22 mutants, 21 caught; 1 not caught at delivery. Mutant 13 widens 2'(j) to 3'(j), and the result is truncated back to 2 bits; judged equivalent from the diff. |
| RTL | 1 file, 31 lines |
| Time | 23 min effective (27 min wall) |

## Not met

- Every contract requirement was proven.
- Mutation testing: 1 mutants not caught at delivery. Mutant 13 widens 2'(j) to 3'(j), and the result is truncated back to 2 bits; judged equivalent from the diff.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| MUTEX | yes | formal.task:MUTEX == 'pass' | proven |
| GRANT_REQ | yes | formal.task:GRANT_REQ == 'pass' | proven |
| NO_IDLE | yes | formal.task:NO_IDLE == 'pass' | proven |
| FAIR | yes | formal.task:FAIR == 'pass' | proven |
| RESET_START | yes | formal.task:RESET_START == 'pass' | proven |
| SIM_MODEL | yes | proven by its own test | proven |
| LINT |  | lint.errors == 0 | proven |

## Files

- `rtl/`: 1 file written for this order.
- `tests/`: 2 test and reference-model files.
- `bench/`: 1 file.
- Left out: 1 generated data files or files over 256 KB (such as board vectors).
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
