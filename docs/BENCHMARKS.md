# Benchmarks

**Method:** `python benchmarks/run.py`. Each row is the median of five scenarios (seeds 1 to 5). The busiest segment closes at 02:00 for 45 minutes. "Delay" is the total over all trains, compared with the original timetable.

**Machine:** cloud virtual machine, 2 cores (Intel Xeon, 2.3 GHz), Python 3.13, 28 December 2026.

| Trains | Stations | Timetable | Wait, delay | Reroute, delay | Optimize, delay | Reroute time | Optimize time | Unsafe plans |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 50 | 14 | 0.01 s | 239 min | 42 min | 42 min | 0.2 s | 0.1 s | 0 |
| 100 | 14 | 0.01 s | 869 min | 72 min | 68 min | 0.5 s | 0.6 s | 0 |
| 200 | 14 | 0.06 s | 3,950 min | 379 min | 334 min | 1.5 s | 8.2 s | 0 |
| 300 | 18 | 0.16 s | 6,687 min | 2,956 min | 2,616 min | 4.5 s | 20.6 s | 0 |

Without a plan, trains deadlocked in 16 of 20 scenarios.

**Reading the table**

- "Unsafe plans" counts plans that failed the checker or the tick-by-tick replay.
- With 300 trains, much more delay remains. The network is close to full, so there is little spare capacity to use.
- Optimizing takes longer than rerouting and improves total delay by up to 12%. It minimizes delay weighted by priority, so the gain in this column can look small.
- The scenarios are synthetic. They show how the methods compare with each other, not what would happen on a real railway.
