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
"""

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

from trace_result import OVERHEAD, jsonl, steps, value_at

# A session that played for less than this failed.
MIN_PLAYED_US = 5_000_000


def score(log, link, ladder):
    started = next((e["at_us"] for e in log if e["event"] == "state" and e["state"] == "playing"), None)
    end = log[-1]["at_us"]
    first = next(e["playing"] for e in log if e["event"] == "decision" and e["at_us"] >= started)

    renditions = [e for e in log if e["event"] == "rendition" and e["at_us"] > started]
    rung_times = [started] + [e["at_us"] for e in renditions]
    rung_values = [first] + [e["bitrate"] for e in renditions]
    link_times = [t for t, _ in link]
    link_values = [r for _, r in link]

    def fit_at(at):
        rate = value_at(link_times, link_values, at)
        return max([b for b in ladder if b * OVERHEAD <= rate], default=ladder[0])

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

    states = [e for e in log if e["event"] == "state" and e["at_us"] >= started]
    stalls = [(e["at_us"], n["at_us"] if n else end) for e, n in zip(states, states[1:] + [None]) if e["state"] == "stalled"]
    stalled = sum(u - t for t, u in stalls) / 1e6
    decisions = [e for e in log if e["event"] == "decision" and e["at_us"] >= started]
    ups = [(a["at_us"], b["bitrate"]) for a, b in zip([{"at_us": started, "bitrate": first}] + renditions, renditions)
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
        "stalls": len(stalls),
        "stalled_s": stalled,
        "rebuffer_ratio": stalled / span,
        "probes": sum(1 for e in decisions if e["action"] == "Probe"),
        "mean_buffer_s": sum(e["forward_buffer"] for e in decisions) / len(decisions) if decisions else None,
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
    if problem:
        if not a.last_try:
            print(f"{cell.name}: {problem}", file=sys.stderr)
            return 1
        result["failed"] = problem
    else:
        result.update(score(log, link, ladder))

    Path(f"{cell}.json").write_text(json.dumps(result, indent=2) + "\n")
    return 0


def summarize(results):
    cells = [json.loads(p.read_text()) for p in sorted(results.glob("*_rep*.json"))]
    groups = defaultdict(list)
    for c in cells:
        key = (c["cc"], c["trace"], c["delay_ms"], c["queue_ms"], c["loss_pct"], c["method"])
        groups[key].append(c)

    failed = sum(1 for c in cells if "failed" in c)
    print(f"# Player run {results.name}\n")
    print(f"{len(cells)} cells measured, {failed} failed.\n")
    print("Means over the repetitions. Best: the mean bitrate of always playing the highest")
    print("rung that fits. Below / above: seconds on a lower / higher rung than that.\n")
    columns = ["mean_bps", "best_bps", "below_s", "above_s", "switches", "wrong_up_switches",
               "stalls", "stalled_s", "rebuffer_ratio", "probes", "mean_buffer_s"]
    print("| cc | trace | RTT ms | queue ms | loss % | method | n | mean Mbps | best Mbps | below s | above s "
          "| switches | wrong ups | stalls | stalled s | rebuffer % | probes | buffer s |")
    print("|" + "---|" * 18)
    for key, group in sorted(groups.items()):
        ok = [c for c in group if "failed" not in c]
        means = {col: (sum(c[col] for c in ok if c[col] is not None) / len(ok) if ok else None) for col in columns}

        def show(col, scale=1.0, digits=1):
            value = means[col]
            return "-" if value is None else f"{value * scale:.{digits}f}"

        print(f"| {' | '.join(str(k) for k in key)} | {len(ok)} | {show('mean_bps', 1e-6, 2)} "
              f"| {show('best_bps', 1e-6, 2)} | {show('below_s')} | {show('above_s')} | {show('switches')} "
              f"| {show('wrong_up_switches')} | {show('stalls')} | {show('stalled_s')} "
              f"| {show('rebuffer_ratio', 100)} | {show('probes')} | {show('mean_buffer_s', 1, 2)} |")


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


if __name__ == "__main__":
    self_test()
    if sys.argv[1:2] == ["--summarize"]:
        summarize(Path(sys.argv[2]))
        sys.exit(0)
    sys.exit(cell_main(sys.argv[1:]))
