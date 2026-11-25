#!/usr/bin/env python3
# Copyright 2026 The MOQtail Authors
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Turns what one cell left on disk into <cell>.json, which marks the cell done.

Reads <cell>.csv (every object received), <cell>.csv.probes.jsonl (the client's
summary of the probe), <cell>.relay.jsonl (the relay's record of it) and
<cell>.client.log. Exits 1 without writing anything when the probe left no
summary, so the experiment can try the cell again; with --last-try it records the
cell as failed instead.

Live latency is the receive time minus the publisher's send time. The two clocks
are on different machines, so only differences between latencies mean anything:
the rise during the probe over the median of the two seconds before it. The
median, because those seconds can include the start of the session, where a
congestion controller still in slow start delays some objects by a round trip.
"""

import argparse
import csv
import json
import re
import sys
from pathlib import Path

BASELINE_US = 2_000_000
# A probe's objects count as on time up to this long after its duration.
ALLOWANCE_US = 250_000
BIN_US = 200_000
# The relay ends a greedy probe that names no duration after its maximum.
DEFAULT_DURATION_MS = 5000


def percentile(values, p):
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(p / 100 * len(ordered)))]


def latency_stats(latencies):
    if not latencies:
        return None
    return {
        "n": len(latencies),
        "p50_ms": percentile(latencies, 50) / 1000,
        "p95_ms": percentile(latencies, 95) / 1000,
        "max_ms": max(latencies) / 1000,
    }


def probe_duration_ms(name):
    match = re.search(r"(?:^|-)d(\d+)(?:-|$)", name)
    return int(match.group(1)) if match else DEFAULT_DURATION_MS


def first_json_line(path):
    if not path.is_file():
        return None
    for line in path.read_text().splitlines():
        line = line.strip()
        if line.startswith("{"):
            return json.loads(line)
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cell")
    for name in ("cc", "probe"):
        ap.add_argument(f"--{name}", required=True)
    for name in ("rate", "delay", "queue", "rep", "live", "next", "warmup"):
        ap.add_argument(f"--{name}", type=int, required=True)
    ap.add_argument("--loss", type=float, required=True)
    ap.add_argument("--last-try", action="store_true")
    a = ap.parse_args()

    cell = Path(a.cell)
    params = {
        "cc": a.cc, "rate": a.rate, "delay_ms": a.delay, "queue_ms": a.queue,
        "loss_pct": a.loss, "probe": a.probe, "rep": a.rep,
        "live_bps": a.live, "next_bps": a.next, "warmup_s": a.warmup,
    }
    result = {"cell": cell.name, **params}

    summary = first_json_line(Path(f"{cell}.csv.probes.jsonl"))
    if summary is None or "error" in summary:
        if not a.last_try:
            print(f"{cell.name}: the probe left no summary", file=sys.stderr)
            return 1
        result["failed"] = summary.get("error") if summary else "the probe left no summary"
        Path(f"{cell}.json").write_text(json.dumps(result, indent=2) + "\n")
        return 0
    result["probe_summary"] = summary
    result["relay"] = first_json_line(Path(f"{cell}.relay.jsonl"))

    log = Path(f"{cell}.client.log")
    finished = re.findall(r"Subscriber finished: received=(\d+).*?gaps=(\d+)", log.read_text(errors="replace")) if log.is_file() else []
    if finished:
        result["live_received"], result["live_gaps"] = map(int, finished[-1])

    rows = []
    csv_path = Path(f"{cell}.csv")
    if csv_path.is_file():
        with csv_path.open() as f:
            rows = list(csv.DictReader(f))

    start = summary.get("subscribed_us")
    if start is not None and "refused" not in summary:
        request = str(summary["request_id"])
        probe_rows = [r for r in rows if r["request_id"] == request]
        live = [
            (int(r["received_us"]), int(r["received_us"]) - int(r["sent_us"]))
            for r in rows
            if r["request_id"] == "0" and r["sent_us"]
        ]

        end = max((int(r["received_us"]) for r in probe_rows), default=start)
        before = latency_stats([lat for at, lat in live if start - BASELINE_US <= at < start])
        during = latency_stats([lat for at, lat in live if start <= at <= end])
        result["live_latency_before"] = before
        result["live_latency_during"] = during
        if before and during:
            result["live_p95_rise_ms"] = during["p95_ms"] - before["p50_ms"]
            result["live_max_rise_ms"] = during["max_ms"] - before["p50_ms"]

        deadline = start + probe_duration_ms(a.probe) * 1000 + ALLOWANCE_US
        on_time = sum(int(r["bytes"]) for r in probe_rows if int(r["received_us"]) <= deadline)
        planned = summary.get("planned_bytes")
        result["on_time_bytes"] = on_time
        result["completion"] = on_time / planned if planned else None

        bins = {}
        for r in probe_rows:
            index = (int(r["received_us"]) - start) // BIN_US
            bins[index] = bins.get(index, 0) + int(r["bytes"])
        last = max(bins, default=-1)
        result["probe_rate_200ms"] = [bins.get(i, 0) * 8 * 1_000_000 // BIN_US for i in range(last + 1)]

    Path(f"{cell}.json").write_text(json.dumps(result, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
