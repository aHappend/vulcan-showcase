# Register-Mapped Shared-Buffer Queues with Reserves and Limits on an FPGA Board

[简体中文](README.zh-CN.md) · [Back to the showcase](../../README.md)

> **Vulcan 7 development builds (DEV data).** These are development results, not an evaluation.

Keeps **four FIFO queues** of 64-bit values in one 64-entry buffer. Each queue has a reserve and a limit, and entries beyond its reserve come from a shared pool. An enqueue is dropped at the queue's limit, or when the shared pool is exhausted. Dequeue, flush and per-queue statistics (length, high-water mark, enqueued, dropped, dequeued, empty dequeues) are available through 64-bit registers. Settings that would break the bounds, or that change while a queue holds data, are refused.

## Setup

| Item | Value |
|---|---|
| Function | Four FIFO queues sharing one 64-entry buffer with reserves and limits |
| Host interface | 64-bit memory-mapped registers |
| Board | Intel Arria 10 GX `10AX115N3F40E2SG` |
| Clock | 100 MHz |
| Built with | Vulcan 7 development builds (DEV data) |

## Timing and resources

Post-fit static timing of the full board image (the platform shell plus this design), at all four corners (950 mV):

| Corner | Setup slack | Hold slack | Recovery slack | Removal slack |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.183 ns | +0.037 ns | +0.454 ns | +0.250 ns |
| Slow, 0 °C | +0.105 ns | +0.015 ns | +0.606 ns | +0.245 ns |
| Fast, 100 °C | +0.204 ns | +0.012 ns | +1.023 ns | +0.154 ns |
| Fast, 0 °C | +0.203 ns | +0.009 ns | +1.242 ns | +0.137 ns |

- **4-corner timing closed:** every corner has positive setup, hold, recovery and removal slack.
- **Worst slack:** setup +0.105 ns and hold +0.009 ns over the whole image; setup +3.199 ns on the paths to and from this design.
- **Resources, whole image:** 47,174 ALMs · 164 M20K · 1 DSP.
- **Resources, this design alone:** 5,787 ALMs · 0 M20K · 0 DSP.

## Board verification

Results on the physical board:

- **Board runs:** 5,418 test vectors, each run 3 times: 16,254 board observations.
- **Checks:** 70,965 of 70,965 passed. A check is a register read or a counter change, compared with its expected value in all 3 runs. **0 mismatches**, and the 3 runs agree.
- **Test list:** one queue filling the whole buffer, each drop reason, reserves admitting values into a full pool, fully reserved buffers, interleaved queues, refused settings, a fixed-seed random sequence, and a negative control.

## Measured rate vs bound

This design has no throughput target; this page reports function and timing only.
