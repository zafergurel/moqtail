---
'client': minor
---

A load test (`--sessions`, `--report`) reports each viewer as well as the totals: its objects, the objects missing from the groups it received, its latency percentiles and how its probes ended. `--probe` now runs in a load test, with `--controls <n>` for the first sessions that never probe and `--probe-schedule staggered|aligned` for when each session's first probe starts. `--measure-from <s>` leaves out a warm-up. A load test's sessions play until `--duration`, probing or not, and probe objects no longer count as media.
