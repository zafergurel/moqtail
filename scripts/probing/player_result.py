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

"""Scores the cells of a player run, where the browser player switches along a ladder.

  player_result.py <cell> --cc .. --trace .. ...   writes <cell>.json for one cell
  player_result.py --summarize <results dir>       prints the run's table

A cell reads <cell>.player.jsonl (what play.html logged) and <cell>.link.csv. The
rendition playing is the one the player last reported, from the first `playing`
state on; a rung fits as in trace_result.py. A stall runs from a `stalled` state
to the next state.

With cross traffic, a rung fits within half the link, the fair share against one
greedy flow, and <cell>.flows.csv (received bytes of the relay's flow and the cross
flow, sampled on the subscriber) gives each flow's rate and Jain's fairness index,
over the session and over the half-second decisions taken while probing.
"""

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

from trace_result import OVERHEAD, jsonl, steps, value_at

# A session that played for less than this failed.
MIN_PLAYED_US = 5_000_000
# play.html logs an ABR decision every half second.
DECISION_US = 500_000
FIT_WINDOW_US = 4_000_000
SAMPLE_US = 100_000


def score(log, link, ladder, share=1.0):
    started = next((e["at_us"] for e in log if e["event"] == "state" and e["state"] == "playing"), None)
    end = log[-1]["at_us"]
    first = next(e["playing"] for e in log if e["event"] == "decision" and e["at_us"] >= started)

    renditions = [e for e in log if e["event"] == "rendition" and e["at_us"] > started]
    rung_times = [started] + [e["at_us"] for e in renditions]
    rung_values = [first] + [e["bitrate"] for e in renditions]
    link_times = [t for t, _ in link]
    link_values = [r for _, r in link]

    def rung_for(rate):
        return max([b for b in ladder if b * OVERHEAD <= rate * share], default=ladder[0])

    def fit_at(at):
        return rung_for(value_at(link_times, link_values, at))

    # A recorded trace moves every second, so a rung also "fits" against the link's mean
    # over the next FIT_WINDOW_US: what the rung has to sustain, not one second's rate.
    def fit_ahead_at(at):
        spans = steps(link_times, link_values, at + FIT_WINDOW_US)
        bits = sum(v * (min(u, at + FIT_WINDOW_US) - max(t, at)) for t, u, v in spans if u > at and t < at + FIT_WINDOW_US)
        return rung_for(bits / FIT_WINDOW_US)

    cuts = sorted({started, end, *(t for t in rung_times + link_times if started < t < end)})
    below = above = bits = best = 0.0
    for t, u, _ in steps(cuts, cuts, end):
        rung, fit = value_at(rung_times, rung_values, t), fit_at(t)
        seconds = (u - t) / 1e6
        bits += rung * seconds
        best += fit * seconds
        below += seconds if rung < fit else 0
        above += seconds if rung > fit else 0
    span = (end - started) / 1e6
    grid = range(started, end, SAMPLE_US)
    below_ahead = sum(SAMPLE_US for t in grid if value_at(rung_times, rung_values, t) < fit_ahead_at(t)) / 1e6
    above_ahead = sum(SAMPLE_US for t in grid if value_at(rung_times, rung_values, t) > fit_ahead_at(t)) / 1e6

    states = [e for e in log if e["event"] == "state" and e["at_us"] >= started]
    stalls = [(e["at_us"], n["at_us"] if n else end) for e, n in zip(states, states[1:] + [None]) if e["state"] == "stalled"]
    stalled = sum(u - t for t, u in stalls) / 1e6
    decisions = [e for e in log if e["event"] == "decision" and e["at_us"] >= started]
    # Each up is judged when it lands (b), not when the rung before it did
    ups = [(b["at_us"], b["bitrate"]) for a, b in zip([{"at_us": started, "bitrate": first}] + renditions, renditions)
           if b["bitrate"] > a["bitrate"]]

    return {
        "seconds": span,
        "mean_bps": bits / span,
        "best_bps": best / span,
        "below_s": below,
        "above_s": above,
        "switches": len(renditions),
        "up_switches": len(ups),
        "wrong_up_switches": sum(1 for at, bitrate in ups if bitrate > fit_at(at)),
        "below_ahead_s": below_ahead,
        "above_ahead_s": above_ahead,
        "wrong_up_switches_ahead": sum(1 for at, bitrate in ups if bitrate > fit_ahead_at(at)),
        "stalls": len(stalls),
        "stalled_s": stalled,
        "rebuffer_ratio": stalled / span,
        "probes": sum(1 for e in decisions if e["action"] == "Probe"),
        "mean_buffer_s": sum(e["forward_buffer"] for e in decisions) / len(decisions) if decisions else None,
    }


def jain(rates):
    """Jain's fairness index: 1 when every flow gets the same, 1/n when one gets all."""
    if not any(rates):
        return None
    return sum(rates) ** 2 / (len(rates) * sum(r * r for r in rates))


def flows(log, samples):
    """Each flow's rate and Jain's index, over the session and while probing."""
    started = next(e["at_us"] for e in log if e["event"] == "state" and e["state"] == "playing")
    end = log[-1]["at_us"]
    probing = [(e["at_us"], e["at_us"] + DECISION_US) for e in log
               if e["event"] == "decision" and e.get("probing") and e["at_us"] >= started]

    session = [0.0, 0.0]
    probe = [0.0, 0.0]
    session_us = probe_us = 0
    for (t, *a), (u, *b) in zip(samples, samples[1:]):
        if not started <= t < end:
            continue
        delta = [y - x for x, y in zip(a, b)]
        session = [s + d for s, d in zip(session, delta)]
        session_us += u - t
        if any(p <= t < q for p, q in probing):
            probe = [s + d for s, d in zip(probe, delta)]
            probe_us += u - t

    def mbps(total, us):
        return [8 * x / us for x in total] if us else [None, None]

    relay, cross = mbps(session, session_us)
    relay_probe, cross_probe = mbps(probe, probe_us)
    return {
        "relay_mbps": relay, "cross_mbps": cross, "jain": jain(session),
        "relay_probe_mbps": relay_probe, "cross_probe_mbps": cross_probe,
        "jain_probe": jain(probe) if probe_us else None,
    }


def live_delay(log):
    """Live delay percentiles in ms (send stamp to arrival), over the session, while probing and not."""
    started = next(e["at_us"] for e in log if e["event"] == "state" and e["state"] == "playing")
    probing = [(e["at_us"], e["at_us"] + DECISION_US) for e in log
               if e["event"] == "decision" and e.get("probing") and e["at_us"] >= started]
    samples = [e for e in log if e["event"] == "live" and e["at_us"] >= started]
    during = [e["delay_ms"] for e in samples if any(p <= e["at_us"] < q for p, q in probing)]
    outside = [e["delay_ms"] for e in samples if not any(p <= e["at_us"] < q for p, q in probing)]
    every = during + outside
    return {
        "live_delay_p50_ms": percentile(every, 50),
        "live_delay_p95_ms": percentile(every, 95),
        "live_delay_p95_probe_ms": percentile(during, 95),
        "live_delay_p95_idle_ms": percentile(outside, 95),
    }


def percentile(values, p):
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * p / 100))]


def read_flows(path):
    samples = []
    for line in path.read_text().splitlines():
        parts = line.split(",")
        if len(parts) == 3 and all(x.isdigit() for x in parts):
            samples.append(tuple(int(x) for x in parts))
    return samples


def cell_main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("cell")
    for name in ("cc", "trace", "method", "ladder"):
        ap.add_argument(f"--{name}", required=True)
    for name in ("delay", "queue", "rep"):
        ap.add_argument(f"--{name}", type=int, required=True)
    ap.add_argument("--loss", type=float, required=True)
    ap.add_argument("--cross", default="none")
    ap.add_argument("--last-try", action="store_true")
    a = ap.parse_args(argv)

    cell = Path(a.cell)
    ladder = [int(b) for b in a.ladder.split(",")]
    result = {
        "cell": cell.name, "cc": a.cc, "trace": a.trace, "delay_ms": a.delay,
        "queue_ms": a.queue, "loss_pct": a.loss, "method": a.method, "rep": a.rep, "cross": a.cross,
    }

    log = sorted(jsonl(Path(f"{cell}.player.jsonl")), key=lambda e: e["at_us"])
    link = []
    if Path(f"{cell}.link.csv").is_file():
        for line in Path(f"{cell}.link.csv").read_text().splitlines():
            at, rate = line.split(",")
            link.append((int(at), int(rate)))

    started = next((e["at_us"] for e in log if e["event"] == "state" and e["state"] == "playing"), None)
    problem = None
    if started is None or log[-1]["at_us"] - started < MIN_PLAYED_US:
        problem = "the player did not play"
    elif not any(e["event"] == "decision" and e["at_us"] >= started for e in log):
        problem = "ABR made no decision"
    elif not link:
        problem = "the trace left no link steps"
    elif a.cross != "none" and len(read_flows(Path(f"{cell}.flows.csv"))) < 2:
        problem = "no flow samples"
    if problem:
        if not a.last_try:
            print(f"{cell.name}: {problem}", file=sys.stderr)
            return 1
        result["failed"] = problem
    else:
        result.update(score(log, link, ladder, share=0.5 if a.cross != "none" else 1.0))
        if a.cross != "none":
            result.update(flows(log, read_flows(Path(f"{cell}.flows.csv"))))
        if any(e["event"] == "live" for e in log):
            result.update(live_delay(log))

    Path(f"{cell}.json").write_text(json.dumps(result, indent=2) + "\n")
    return 0


def summarize(results):
    cells = [json.loads(p.read_text()) for p in sorted(results.glob("*_rep*.json"))]
    groups = defaultdict(list)
    for c in cells:
        key = (c["cc"], c.get("cross", "none"), c["trace"], c["delay_ms"], c["queue_ms"], c["loss_pct"], c["method"])
        groups[key].append(c)

    failed = sum(1 for c in cells if "failed" in c)
    print(f"# Player run {results.name}\n")
    print(f"{len(cells)} cells measured, {failed} failed.\n")
    print("Means over the repetitions. Best: the mean bitrate of always playing the highest")
    print("rung that fits. Below / above: seconds on a lower / higher rung than that.")
    print("With cross traffic a rung fits within half the link; Jain: fairness of the relay's")
    print("flow and the cross flow, over the session and while probing.\n")
    columns = ["mean_bps", "best_bps", "below_s", "above_s", "switches", "wrong_up_switches",
               "stalls", "stalled_s", "rebuffer_ratio", "probes", "mean_buffer_s",
               "relay_mbps", "cross_mbps", "jain", "cross_probe_mbps", "jain_probe"]
    print("| cc | cross | trace | RTT ms | queue ms | loss % | method | n | mean Mbps | best Mbps | below s "
          "| above s | switches | wrong ups | stalls | stalled s | rebuffer % | probes | buffer s "
          "| relay Mbps | cross Mbps | Jain | cross Mbps probing | Jain probing |")
    print("|" + "---|" * 24)
    for key, group in sorted(groups.items()):
        ok = [c for c in group if "failed" not in c]
        def mean(col):
            values = [c[col] for c in ok if c.get(col) is not None]
            return sum(values) / len(values) if values else None

        means = {col: mean(col) for col in columns}

        def show(col, scale=1.0, digits=1):
            value = means[col]
            return "-" if value is None else f"{value * scale:.{digits}f}"

        print(f"| {' | '.join(str(k) for k in key)} | {len(ok)} | {show('mean_bps', 1e-6, 2)} "
              f"| {show('best_bps', 1e-6, 2)} | {show('below_s')} | {show('above_s')} | {show('switches')} "
              f"| {show('wrong_up_switches')} | {show('stalls')} | {show('stalled_s')} "
              f"| {show('rebuffer_ratio', 100)} | {show('probes')} | {show('mean_buffer_s', 1, 2)} "
              f"| {show('relay_mbps', 1, 2)} | {show('cross_mbps', 1, 2)} | {show('jain', 1, 2)} "
              f"| {show('cross_probe_mbps', 1, 2)} | {show('jain_probe', 1, 2)} |")


def self_test():
    ladder = [1, 2, 4]
    log = [
        {"at_us": 0, "event": "state", "state": "connecting"},
        {"at_us": 1_000_000, "event": "state", "state": "playing"},
        {"at_us": 1_500_000, "event": "decision", "action": "Probe", "playing": 1, "forward_buffer": 1.0},
        {"at_us": 3_000_000, "event": "rendition", "bitrate": 2},
        {"at_us": 7_000_000, "event": "rendition", "bitrate": 4},
        {"at_us": 8_000_000, "event": "state", "state": "stalled"},
        {"at_us": 9_000_000, "event": "state", "state": "playing"},
        {"at_us": 11_000_000, "event": "decision", "action": "Stay", "playing": 4, "forward_buffer": 0.0},
    ]
    link = [(0, 2.1), (6_000_000, 3)]
    s = score(log, link, ladder)
    assert s["mean_bps"] == (1 * 2 + 2 * 4 + 4 * 4) / 10, s
    assert s["below_s"] == 2 and s["above_s"] == 4, s
    assert s["up_switches"] == 2 and s["wrong_up_switches"] == 1, s
    assert s["stalls"] == 1 and s["stalled_s"] == 1 and s["rebuffer_ratio"] == 0.1, s
    assert s["probes"] == 1 and s["mean_buffer_s"] == 0.5, s
    assert score(log, [(0, 4.2), (6_000_000, 6)], ladder, share=0.5)["below_s"] == 2
    # The up to 4 lands at 7 s, after the link rose to 5 at 6 s: right, though the link was 2.1 at 3 s
    assert score(log, [(0, 2.1), (6_000_000, 5)], ladder)["wrong_up_switches"] == 0
    # A one-second spike to 5 at 7 s: the up to 4 fits that second, not the next four
    spike = score(log, [(0, 2.1), (7_000_000, 5), (8_000_000, 2.1)], ladder)
    assert spike["wrong_up_switches"] == 0 and spike["wrong_up_switches_ahead"] == 1, spike
    # Steps after the window don't count: a later drop to 1 leaves the next 4 s at 5
    late = score(log, [(0, 2.1), (7_000_000, 5), (12_000_000, 1)], ladder)
    assert late["wrong_up_switches_ahead"] == 0, late

    assert jain([2, 2]) == 1 and jain([4, 0]) == 0.5 and jain([0, 0]) is None
    probe_log = log[:2] + [
        {"at_us": 2_000_000, "event": "decision", "probing": True},
        {"at_us": 3_000_000, "event": "decision", "probing": False},
        {"at_us": 4_000_000, "event": "state", "state": "playing"},
    ]
    # One sample a second: 1 MB/s relay and 1 MB/s cross, but all cross while probing.
    samples = [(t * 1_000_000, t * 125_000, t * 125_000) for t in range(5)]
    samples[3] = (3_000_000, 250_000, 500_000)
    f = flows(probe_log, samples)
    assert f["relay_mbps"] == 1 and f["cross_mbps"] == 1 and f["jain"] == 1, f
    assert f["relay_probe_mbps"] == 0 and f["cross_probe_mbps"] == 2 and f["jain_probe"] == 0.5, f

    live_log = probe_log[:4] + [{"at_us": t * 100_000, "event": "live", "delay_ms": d}
                                for t, d in [(15, 100), (22, 300), (35, 110), (38, 120)]]
    d = live_delay(sorted(live_log, key=lambda e: e["at_us"]))
    assert d["live_delay_p95_probe_ms"] == 300 and d["live_delay_p95_idle_ms"] == 120, d
    assert d["live_delay_p50_ms"] == 120 and d["live_delay_p95_ms"] == 300, d


if __name__ == "__main__":
    self_test()
    if sys.argv[1:2] == ["--summarize"]:
        summarize(Path(sys.argv[2]))
        sys.exit(0)
    sys.exit(cell_main(sys.argv[1:]))
