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

"""The gate against its ABR alone on recorded traces, per trace set, without MOS.

Each trace is a cell. An arm's value is the mean of its trace means; the interval resamples
sessions within each trace (bootstrap) and the p value swaps the two arms' labels within each
trace, as arm_stats.py does.

  cell_stats.py <run dir>
"""

import json
import random
import sys
from collections import defaultdict
from pathlib import Path

DRAWS = 10_000
SETS = {"n3g": "Norway 3G", "g4g": "Ghent 4G", "mm": "Mahimahi LTE"}
METRICS = [
    ("stalled s", lambda c: c["stalled_s"]),
    ("stalls", lambda c: c["stalls"]),
    ("Mbps", lambda c: c["mean_bps"] / 1e6),
    ("below fit s", lambda c: c["below_ahead_s"]),
    ("ups", lambda c: c["up_switches"]),
    ("wrong ups", lambda c: c["wrong_up_switches_ahead"]),
    ("probes", lambda c: c["probes"]),
]
PAIRS = [("swma-u18-d12", "swma-u18-d12-gate"), ("throughput", "throughput-gate")]


def load(run):
    """trace -> arm -> [session dict]."""
    data = defaultdict(lambda: defaultdict(list))
    for path in Path(run).glob("bbr_*.json"):
        c = json.loads(path.read_text())
        if not c.get("problem"):
            data[c["trace"]][c["method"]].append(c)
    return data


def mean(xs):
    return sum(xs) / len(xs)


def diff(cells, f):
    """Mean over traces of (b mean - a mean); cells is [(a sessions, b sessions)]."""
    return mean([mean([f(c) for c in b]) - mean([f(c) for c in a]) for a, b in cells])


def interval(rng, cells, f):
    draws = sorted(
        diff([(rng.choices(a, k=len(a)), rng.choices(b, k=len(b))) for a, b in cells], f)
        for _ in range(DRAWS)
    )
    return draws[int(0.025 * DRAWS)], draws[int(0.975 * DRAWS)]


def p_value(rng, cells, f):
    observed = abs(diff(cells, f))
    hits = 0
    for _ in range(DRAWS):
        shuffled = []
        for a, b in cells:
            pool = a + b
            rng.shuffle(pool)
            shuffled.append((pool[:len(a)], pool[len(a):]))
        hits += abs(diff(shuffled, f)) >= observed
    return hits / DRAWS


def report(data, traces, title, rng):
    print(f"\n### {title} ({len(traces)} traces)\n")
    print("| ABR | metric | alone | + gate | gate − alone [95 %] | p |")
    print("|---|---|---|---|---|---|")
    for alone, gated in PAIRS:
        cells = [(data[t][alone], data[t][gated]) for t in traces if data[t][alone] and data[t][gated]]
        for name, f in METRICS:
            a = mean([mean([f(c) for c in x]) for x, _ in cells])
            b = mean([mean([f(c) for c in y]) for _, y in cells])
            lo, hi = interval(rng, cells, f)
            p = p_value(rng, cells, f) if name != "probes" else float("nan")
            print(f"| {alone.split('-')[0]} | {name} | {a:.2f} | {b:.2f} | {b - a:+.2f} [{lo:+.2f}, {hi:+.2f}] | {p:.3f} |")


def main(run):
    rng = random.Random(1)
    data = load(run)
    for prefix, title in SETS.items():
        report(data, sorted(t for t in data if t.startswith(prefix + "-")), title, rng)
    report(data, sorted(t for t in data if not t.startswith("n3g-")), "4G and LTE", rng)
    report(data, sorted(data), "All", rng)


def self_test():
    a = [{"x": 1}, {"x": 3}]
    b = [{"x": 4}, {"x": 6}]
    assert diff([(a, b)], lambda c: c["x"]) == 3
    assert p_value(random.Random(1), [(a, a)], lambda c: c["x"]) == 1.0


if __name__ == "__main__":
    self_test()
    main(sys.argv[1])
