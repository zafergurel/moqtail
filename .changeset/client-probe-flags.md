---
'client': minor
---

`--probe <name>` runs probe tracks beside a subscription, with `--probe-after`, `--probe-every` and `--probe-count` to time them; the session ends once they have, with `--duration` as the longest it waits. `--probe-log <file>` writes every object received to a CSV file and one summary per probe, with rates and the delay trend, to `<file>.probes.jsonl`. The subscriber now reads each incoming stream in its own task, so objects on concurrent streams are timed when they arrive.
