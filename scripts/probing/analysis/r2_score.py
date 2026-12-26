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


"""Compares FETCH and track probes in the player (R2): the paper's table and paired tests.

  r2_score.py <results dir>...

Live delay around probes is taken over the WINDOW_US after every probe request, the same
for both backends. `live_delay_p95_probe_ms` in the cell files is not comparable: it counts
delay only while a half-second decision still says `probing`, and most FETCH probes start
and end between two decisions.
"""

import json
import random
import sys
from collections import defaultdict
from multiprocessing import Pool
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from player_result import percentile
from trace_result import jsonl

WINDOW_US = 3_000_000
SWAPS = 10_000
# Label, field, and whether the table sums it over the sessions instead of averaging.
FIELDS = [
    ("FP", "wrong_up_switches_ahead", True), ("ups", "up_switches", True), ("switches", "switches", True),
    ("stalled s", "stalled_s", False), ("Mbps", "mbps", False), ("p95 ms", "live_delay_p95_ms", False),
    ("p95 after probe ms", "after_probe_ms", False), ("probes", "probes", False),
]


def after_probes(log):
    """95th-percentile live delay over the WINDOW_US after each probe request, each object once."""
    asked = [e["at_us"] for e in log if e["event"] == "decision" and e["action"] == "Probe"]
    return percentile([e["delay_ms"] for e in log if e["event"] == "live"
                       and any(t <= e["at_us"] < t + WINDOW_US for t in asked)], 95)


def load(path):
    cell = json.loads(path.read_text())
    if "failed" in cell:
        return cell
    log = list(jsonl(path.with_suffix(".player.jsonl")))
    started = next(e["at_us"] for e in log if e["event"] == "state" and e["state"] == "playing")
    cell["after_probe_ms"] = after_probes([e for e in log if e["at_us"] >= started])
    cell["mbps"] = cell["mean_bps"] / 1e6
    return cell


def paired(cells, field):
    """Mean track minus FETCH over the pairs that have both, and its two-sided p by swapping labels."""
    pairs = defaultdict(dict)
    for c in cells:
        pairs[c["cross"], c["cc"], c["trace"], c["rep"]][c["method"]] = c.get(field)
    diffs = [p["track"] - p["fetch"] for p in pairs.values()
             if p.get("track") is not None and p.get("fetch") is not None]
    rng = random.Random(1)
    seen = abs(sum(diffs)) - 1e-9
    extreme = sum(abs(sum(d if rng.random() < 0.5 else -d for d in diffs)) >= seen for _ in range(SWAPS))
    return len(diffs), sum(diffs) / len(diffs), (1 + extreme) / (1 + SWAPS)


def self_test():
    log = [{"at_us": 0, "event": "decision", "action": "Probe"}, {"at_us": 1, "event": "decision", "action": "Probe"},
           {"at_us": 2, "event": "live", "delay_ms": 5}, {"at_us": WINDOW_US + 1, "event": "live", "delay_ms": 900}]
    assert after_probes(log) == 5
    cells = [{"cross": "none", "cc": "bbr", "trace": "A", "rep": r, "method": m, "x": v}
             for r in range(10) for m, v in (("track", 1), ("fetch", 2))]
    n, diff, p = paired(cells, "x")
    assert n == 10 and diff == -1 and p < 0.01


def main(dirs):
    with Pool() as pool:
        cells = pool.map(load, [p for d in dirs for p in sorted(Path(d).glob("*_rep*.json"))])
    print(f"{len(cells)} sessions, {sum('failed' in c for c in cells)} failed")
    cells = [c for c in cells if "failed" not in c]
    for cross in [*sorted({c["cross"] for c in cells}), None]:
        group = [c for c in cells if cross in (None, c["cross"])]
        print(f"\n{cross or 'all'}")
        for label, field, summed in FIELDS:
            row = []
            for method in ("fetch", "track"):
                values = [c[field] for c in group if c["method"] == method and c.get(field) is not None]
                row.append(sum(values) / (1 if summed else len(values)))
            n, diff, p = paired(group, field)
            print(f"  {label:20} fetch {row[0]:8.2f}  track {row[1]:8.2f}  diff {diff:9.3f}  p {p:.4f}  pairs {n}")


if __name__ == "__main__":
    self_test()
    main(sys.argv[1:])
