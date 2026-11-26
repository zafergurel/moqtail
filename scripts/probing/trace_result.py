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

"""Scores the cells of a trace run, where the client switches along a ladder.

  trace_result.py <cell> --cc .. --trace .. ...   writes <cell>.json for one cell
  trace_result.py --summarize <results dir>       prints the run's table

A cell reads <cell>.csv (every object), <cell>.csv.switches.jsonl,
<cell>.csv.probes.jsonl and <cell>.link.csv (each link step, by this host's
clock). A rung fits while its bitrate plus OVERHEAD is at most the link rate,
which counts frame bytes. A switch counts from the moment the client asks for it.

Live latency is relative: receive minus send time crosses two clocks, so it is
read as the rise over the lowest latency of the session.
"""

import argparse
import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

# A session that received less live media than this failed.
MIN_LIVE_US = 5_000_000
# Headers on top of the media bitrate: a 4 Mbps setting of tc carried 3.86 Mbps of UDP
# payload.
OVERHEAD = 1.04


def percentile(values, p):
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(p / 100 * len(ordered)))]


def jsonl(path):
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.startswith("{")]


def steps(times, values, end):
    """(start, end, value) spans of a step function that holds each value until the next."""
    bounds = times[1:] + [end]
    return [(t, u, v) for t, u, v in zip(times, bounds, values) if u > t]


def value_at(times, values, at):
    current = values[0]
    for t, v in zip(times, values):
        if t > at:
            break
        current = v
    return current


def score(rows, switches, probes, link, ladder):
    live = [r for r in rows if r["subscription"].startswith("req=") and r["sent_us"]]
    start, end = int(live[0]["received_us"]), int(live[-1]["received_us"])

    rung_times = [start] + [s["at_us"] for s in switches]
    rung_values = [ladder[0]] + [s["to"] for s in switches]
    link_times = [t for t, _ in link]
    link_values = [r for _, r in link]

    def fit_at(at):
        rate = value_at(link_times, link_values, at)
        return max([b for b in ladder if b * OVERHEAD <= rate], default=ladder[0])

    # Cut the timeline at every rung and link change, so each span has one of each.
    cuts = sorted({start, end, *(t for t in rung_times + link_times if start < t < end)})
    below = above = bits = best = 0.0
    for t, u, _ in steps(cuts, cuts, end):
        rung, fit = value_at(rung_times, rung_values, t), fit_at(t)
        seconds = (u - t) / 1e6
        bits += rung * seconds
        best += fit * seconds
        below += seconds if rung < fit else 0
        above += seconds if rung > fit else 0
    span = (end - start) / 1e6

    latencies = [int(r["received_us"]) - int(r["sent_us"]) for r in live]
    lowest = min(latencies)
    probe_bytes = sum(int(r["bytes"]) for r in rows if r["subscription"].startswith("probe="))
    live_bytes = sum(int(r["bytes"]) for r in live)
    ups = [s for s in switches if s["to"] > s["from"]]

    return {
        "seconds": span,
        "mean_bps": bits / span,
        "best_bps": best / span,
        "below_s": below,
        "above_s": above,
        "switches": len(switches),
        "up_switches": len(ups),
        "wrong_up_switches": sum(1 for s in ups if s["to"] > fit_at(s["at_us"])),
        "live_p95_rise_ms": (percentile(latencies, 95) - lowest) / 1000,
        "live_max_rise_ms": (max(latencies) - lowest) / 1000,
        "probes": len(probes),
        "probes_refused": sum(1 for p in probes if "refused" in p),
        "probe_share": probe_bytes / live_bytes if live_bytes else None,
    }


def cell_main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("cell")
    for name in ("cc", "trace", "method", "ladder"):
        ap.add_argument(f"--{name}", required=True)
    for name in ("delay", "queue", "rep"):
        ap.add_argument(f"--{name}", type=int, required=True)
    ap.add_argument("--loss", type=float, required=True)
    ap.add_argument("--last-try", action="store_true")
    a = ap.parse_args(argv)

    cell = Path(a.cell)
    ladder = [int(b) for b in a.ladder.split(",")]
    result = {
        "cell": cell.name, "cc": a.cc, "trace": a.trace, "delay_ms": a.delay,
        "queue_ms": a.queue, "loss_pct": a.loss, "method": a.method, "rep": a.rep,
    }

    rows = []
    if Path(f"{cell}.csv").is_file():
        with open(f"{cell}.csv") as f:
            rows = list(csv.DictReader(f))
    live = [int(r["received_us"]) for r in rows if r["subscription"].startswith("req=")]
    link = []
    if Path(f"{cell}.link.csv").is_file():
        for line in Path(f"{cell}.link.csv").read_text().splitlines():
            at, rate = line.split(",")
            link.append((int(at), int(rate)))

    problem = None
    if not live or live[-1] - live[0] < MIN_LIVE_US:
        problem = "too little live media arrived"
    elif not link:
        problem = "the trace left no link steps"
    if problem:
        if not a.last_try:
            print(f"{cell.name}: {problem}", file=sys.stderr)
            return 1
        result["failed"] = problem
    else:
        switches = jsonl(Path(f"{cell}.csv.switches.jsonl"))
        probes = jsonl(Path(f"{cell}.csv.probes.jsonl"))
        result.update(score(rows, switches, probes, link, ladder))

    Path(f"{cell}.json").write_text(json.dumps(result, indent=2) + "\n")
    return 0


def summarize(results):
    cells = [json.loads(p.read_text()) for p in sorted(results.glob("*_rep*.json"))]
    groups = defaultdict(list)
    for c in cells:
        key = (c["cc"], c["trace"], c["delay_ms"], c["queue_ms"], c["loss_pct"], c["method"])
        groups[key].append(c)

    failed = sum(1 for c in cells if "failed" in c)
    print(f"# Trace run {results.name}\n")
    print(f"{len(cells)} cells measured, {failed} failed.\n")
    print("Means over the repetitions. Best: the mean bitrate of always playing the highest")
    print("rung that fits. Below / above: seconds on a lower / higher rung than that.\n")
    columns = ["mean_bps", "best_bps", "below_s", "above_s", "switches", "wrong_up_switches",
               "live_p95_rise_ms", "live_max_rise_ms", "probes", "probes_refused", "probe_share"]
    print("| cc | trace | RTT ms | queue ms | loss % | method | n | mean Mbps | best Mbps | below s | above s "
          "| switches | wrong ups | live p95 rise ms | live max rise ms | probes | refused | probe bytes % |")
    print("|" + "---|" * 18)
    for key, group in sorted(groups.items()):
        ok = [c for c in group if "failed" not in c]
        means = {col: (sum(c[col] for c in ok if c[col] is not None) / len(ok) if ok else None) for col in columns}

        def show(col, scale=1.0, digits=1):
            value = means[col]
            return "-" if value is None else f"{value * scale:.{digits}f}"

        print(f"| {' | '.join(str(k) for k in key)} | {len(ok)} | {show('mean_bps', 1e-6, 2)} "
              f"| {show('best_bps', 1e-6, 2)} | {show('below_s')} | {show('above_s')} | {show('switches')} "
              f"| {show('wrong_up_switches')} | {show('live_p95_rise_ms', 1, 0)} | {show('live_max_rise_ms', 1, 0)} "
              f"| {show('probes')} | {show('probes_refused')} | {show('probe_share', 100)} |")


def self_test():
    ladder = [1, 2, 4]
    rows = [{"subscription": "req=0(r1)", "received_us": str(t), "sent_us": str(t - 1000), "bytes": "10"}
            for t in range(0, 10_000_001, 1_000_000)]
    rows.append({"subscription": "probe=d1000-r1", "received_us": "1", "sent_us": "1", "bytes": "11"})
    switches = [{"at_us": 2_000_000, "from": 1, "to": 2}, {"at_us": 6_000_000, "from": 2, "to": 4}]
    link = [(0, 2.1), (5_000_000, 3)]
    s = score(rows, switches, [{"refused": "x"}], link, ladder)
    assert s["mean_bps"] == (1 * 2 + 2 * 4 + 4 * 4) / 10, s
    assert s["below_s"] == 2 and s["above_s"] == 4, s
    assert s["wrong_up_switches"] == 1 and s["probes_refused"] == 1, s
    assert s["probe_share"] == 0.1, s


if __name__ == "__main__":
    self_test()
    if sys.argv[1:2] == ["--summarize"]:
        summarize(Path(sys.argv[2]))
        sys.exit(0)
    sys.exit(cell_main(sys.argv[1:]))
