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

"""Summarizes a probing run: python3 scripts/probing/summarize.py <results_dir>

Prints Markdown: one row per congestion controller, link and probe, with what the
probes measured and cost, then how often each verdict rule was right.

A cell is scored against the link it ran on. The switch from --live to --next
fits when the link rate is at least --next; an unshaped link (rate 0) always fits.
The rules, with the published values they start from:

  SLoPS       does not fit when PCT > 0.55 or PDT > 0.4 (pathload)
  WebRTC      a paced probe fits when its receive rate is at least 0.9 of its send
              rate, which WebRTC reads as a link that was not saturated; a greedy
              probe fits when its estimate covers the gap between --live and --next
  Completion  fits when 80 % of the probe's bytes arrived within its duration
              plus 250 ms (the share WebRTC needs of a probe cluster)
  Capacity    greedy probes only: fits when 0.9 of the receive rate covers --next
              (dash.js bandwidthSafetyFactor). A short greedy probe fills the
              link, so it measures the whole link rate, not the headroom beside
              the live track, and the new rendition replaces the live one

The live p95 rise is the p95 of live latency during the probe minus the median of
the two seconds before it, recomputed here from each cell's stored latencies so
that cells written by any version of cell_result.py agree.

For greedy probes it also prints the ramp: how long after the request the probe's
own receive rate, in 200 ms bins, first reached each of RAMP_STEPS.
"""

import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path

PCT, PDT, COMPLETE, UNSATURATED, SAFETY = 0.55, 0.4, 0.8, 0.9, 0.9
RAMP_STEPS = (2e6, 4e6, 8e6, 16e6)
BIN_MS = 200


def mean(values, digits=2):
    values = [v for v in values if v is not None]
    return round(statistics.mean(values), digits) if values else None


def mbps(value):
    return None if value is None else round(value / 1e6, 2)


def webrtc(cell):
    summary = cell["probe_summary"]
    send, receive, estimate = summary.get("send_rate"), summary.get("receive_rate"), summary.get("estimate")
    if summary.get("target_rate"):
        return None if not send or receive is None else receive >= UNSATURATED * send
    return None if estimate is None else estimate >= cell["next_bps"] - cell["live_bps"]


def capacity(cell):
    summary = cell["probe_summary"]
    receive = summary.get("receive_rate")
    if summary.get("target_rate") or receive is None:
        return None
    return receive * SAFETY >= cell["next_bps"]


def verdicts(cell):
    """What each rule says about a probe that ran; None where a rule cannot say."""
    summary = cell["probe_summary"]
    if "refused" in summary:
        return {}
    pct, pdt = summary.get("pct"), summary.get("pdt")
    return {
        "SLoPS": None if pct is None else not (pct > PCT or pdt > PDT),
        "WebRTC": webrtc(cell),
        "Completion": None if cell.get("completion") is None else cell["completion"] >= COMPLETE,
        "Capacity": capacity(cell),
    }


def live_rise(cell):
    before, during = cell.get("live_latency_before"), cell.get("live_latency_during")
    if not before or not during:
        return None
    return during["p95_ms"] - before["p50_ms"]


def fits(cell):
    return cell["rate"] == 0 or cell["rate"] >= cell["next_bps"]


def fmt(value):
    return "-" if value is None else str(value)


def table(header, rows):
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join(fmt(v) for v in row) + " |" for row in rows]
    return "\n".join(lines)


def main():
    results = Path(sys.argv[1])
    cells = [json.loads(p.read_text()) for p in sorted(results.glob("*.json")) if p.name != "experiment-metadata.json"]
    failed = [c for c in cells if "failed" in c]
    cells = [c for c in cells if "failed" not in c]

    print(f"# Probing run {results.name}\n")
    print(f"{len(cells)} cells measured, {len(failed)} failed.\n")
    if not cells:
        return

    groups = defaultdict(list)
    for cell in cells:
        key = (cell["cc"], cell["rate"], cell["delay_ms"], cell["queue_ms"], cell["loss_pct"], cell["probe"])
        groups[key].append(cell)

    rows = []
    for key in sorted(groups):
        cc, rate, delay, queue, loss, probe = key
        group = groups[key]
        ran = [c for c in group if "refused" not in c["probe_summary"]]
        s = [c["probe_summary"] for c in ran]
        rows.append([
            cc, mbps(rate) if rate else "unshaped", delay, queue, loss, probe, len(group), len(group) - len(ran),
            mbps(mean([x.get("receive_rate") for x in s], 0)),
            mbps(mean([x.get("estimate") for x in s], 0)),
            mean([x.get("pct") for x in s]), mean([x.get("pdt") for x in s]),
            mean([x.get("delay_rise_ms") for x in s], 1),
            mean([c.get("completion") for c in ran]),
            mean([live_rise(c) for c in ran], 1),
            sum(c.get("live_gaps", 0) for c in ran),
        ])
    print("## Measurements\n")
    print(table(
        ["cc", "link Mbps", "RTT ms", "queue ms", "loss %", "probe", "n", "refused",
         "receive Mbps", "estimate Mbps", "PCT", "PDT", "delay rise ms", "completion",
         "live p95 rise ms", "live gaps"],
        rows,
    ))

    print("\n## Verdicts\n")
    print("Share of probes each rule judged right. False fit: the rule said the switch fits")
    print("on a link where it does not.\n")
    by_probe = defaultdict(list)
    for cell in cells:
        by_probe[(cell["cc"], cell["probe"])].append(cell)
    rows = []
    for (cc, probe), group in sorted(by_probe.items()):
        for rule in ("SLoPS", "WebRTC", "Completion", "Capacity"):
            scored = [(verdicts(c).get(rule), fits(c)) for c in group]
            scored = [(said, truth) for said, truth in scored if said is not None]
            if not scored:
                continue
            right = sum(said == truth for said, truth in scored)
            false_fit = sum(said and not truth for said, truth in scored)
            false_no = sum(truth and not said for said, truth in scored)
            rows.append([cc, probe, rule, len(scored), round(right / len(scored), 2), false_fit, false_no])
    print(table(["cc", "probe", "rule", "n", "right", "false fit", "false no-fit"], rows))

    ramp(cells, groups)
    sanity(cells)

    if failed:
        print("\n## Failed cells\n")
        for cell in failed:
            print(f"- {cell['cell']}: {cell['failed']}")


def reached(bins, step):
    """Milliseconds from the request to the end of the first bin at or above step."""
    for index, rate in enumerate(bins):
        if rate >= step:
            return (index + 1) * BIN_MS
    return None


def ramp_cell(times):
    never = sum(t is None for t in times)
    if never == len(times):
        return "never"
    return f"{mean(times, 0)} ({never} never)" if never else mean(times, 0)


def ramp(cells, groups):
    rows = []
    for key in sorted(groups):
        greedy = [c for c in groups[key] if "probe_rate_200ms" in c and not c["probe_summary"].get("target_rate")]
        if not greedy:
            continue
        cc, rate, delay, queue, loss, probe = key
        warmups = sorted({c["warmup_s"] for c in greedy})
        bins = [c["probe_rate_200ms"] for c in greedy]
        times = [[reached(b, step) for b in bins] for step in RAMP_STEPS]
        rows.append([
            cc, mbps(rate) if rate else "unshaped", delay, ",".join(map(str, warmups)), probe, len(greedy),
            *[ramp_cell(t) for t in times],
            mbps(mean([max(b, default=0) for b in bins], 0)),
        ])
    if not rows:
        return
    print("\n## Ramp of greedy probes\n")
    print("Mean milliseconds from the request until the probe's own rate, in 200 ms bins,")
    print("first reached each rate; \"never\" counts probes that did not reach it.\n")
    print(table(
        ["cc", "link Mbps", "RTT ms", "warmup s", "probe", "n",
         *[f"to {int(step / 1e6)} Mbps" for step in RAMP_STEPS], "peak Mbps"],
        rows,
    ))


def sanity(cells):
    """Compares what the relay wrote with what the client received."""
    compared = [c for c in cells if c.get("relay") and "refused" not in c["probe_summary"]]
    off = [c for c in compared if c["relay"]["bytes"] != c["probe_summary"]["bytes"]]
    print(f"\nBytes the relay wrote match bytes the client received in {len(compared) - len(off)} of {len(compared)} probes.")
    for cell in off[:10]:
        print(f"- {cell['cell']}: relay {cell['relay']['bytes']}, client {cell['probe_summary']['bytes']}")


if __name__ == "__main__":
    main()
