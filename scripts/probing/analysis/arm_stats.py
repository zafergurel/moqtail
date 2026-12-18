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

"""Means a session per arm with 95 % confidence intervals, and the gate arm's difference from each
other arm with its interval and a p value. Cells are fixed: an arm's mean is the mean of its cell
means, resampled within each cell (bootstrap), and the p value shuffles arm labels within each cell.

  arm_stats.py <mos.json> <run dir>...    mos.json from p1203_run.py
  arm_stats.py --self-test
"""

import json
import random
import sys
from collections import defaultdict
from pathlib import Path

DRAWS = 10_000
METRICS = ["MOS", "stalled s", "below fit s"]


def load(mos_path, runs):
    """cell -> arm -> [(MOS, stalled s, below fit s)], one tuple a session."""
    mos = {(m["trace"], m["method"], m["rep"]): m["mos"] for m in json.loads(Path(mos_path).read_text())}
    data = defaultdict(lambda: defaultdict(list))
    for run in runs:
        for path in Path(run).glob("bbr_*.json"):
            c = json.loads(path.read_text())
            if "failed" in c:
                continue
            cond = "cross" if c.get("cross", "none") != "none" else ("loss" if c["loss_pct"] > 0 else "base")
            cell = f"{cond}-{c['trace']}"
            data[cell][c["method"]].append((mos[(cell, c["method"], c["rep"])], c["stalled_s"], c["below_s"]))
    return data


def grand(data, arm, k):
    """The mean over cells of an arm's cell means of metric k."""
    return sum(sum(x[k] for x in data[c][arm]) / len(data[c][arm]) for c in data) / len(data)


def interval(values):
    values = sorted(values)
    return values[int(0.025 * len(values))], values[int(0.975 * len(values)) - 1]


def resample(data, rng):
    return {c: {a: rng.choices(s, k=len(s)) for a, s in arms.items()} for c, arms in data.items()}


def p_value(data, a, b, k, rng):
    """Two-sided: how often shuffling a's and b's sessions within each cell gives a gap as wide."""
    observed = abs(grand(data, a, k) - grand(data, b, k))
    hits = 0
    for _ in range(DRAWS):
        shuffled = {}
        for c in data:
            pool = data[c][a] + data[c][b]
            rng.shuffle(pool)
            shuffled[c] = {a: pool[:len(data[c][a])], b: pool[len(data[c][a]):]}
        if abs(grand(shuffled, a, k) - grand(shuffled, b, k)) >= observed - 1e-12:
            hits += 1
    return (hits + 1) / (DRAWS + 1)


def report(data):
    rng = random.Random(1)
    arms = sorted({a for c in data for a in data[c]})
    gate = next(a for a in arms if a.endswith("-gate"))
    samples = [resample(data, rng) for _ in range(DRAWS)]

    print("| arm | " + " | ".join(METRICS) + " |\n|---|---|---|---|")
    for a in arms:
        cols = [f"{grand(data, a, k):.2f} [{interval([grand(s, a, k) for s in samples])[0]:.2f}, "
                f"{interval([grand(s, a, k) for s in samples])[1]:.2f}]" for k in range(3)]
        print(f"| {a} | " + " | ".join(cols) + " |")

    print(f"\n| {gate} minus | " + " | ".join(METRICS) + " |\n|---|---|---|---|")
    for other in (a for a in arms if a != gate):
        cols = []
        for k in range(3):
            lo, hi = interval([grand(s, gate, k) - grand(s, other, k) for s in samples])
            cols.append(f"{grand(data, gate, k) - grand(data, other, k):+.2f} [{lo:+.2f}, {hi:+.2f}] "
                        f"p={p_value(data, gate, other, k, rng):.4f}")
        print(f"| {other} | " + " | ".join(cols) + " |")


def self_test():
    rng = random.Random(0)
    data = {"c1": {"x-gate": [(3.0, 1, 10)] * 10, "x": [(2.0, 5, 5)] * 10},
            "c2": {"x-gate": [(4.0, 0, 20)] * 10, "x": [(3.0, 3, 15)] * 10}}
    assert grand(data, "x-gate", 0) == 3.5 and grand(data, "x", 1) == 4
    assert interval(list(range(1000))) == (25, 974)
    # A gap no shuffle reaches gets the smallest p; identical arms get p = 1
    assert p_value(data, "x-gate", "x", 0, rng) == 1 / (DRAWS + 1)
    same = {"c": {"x-gate": [(1.0, 0, 0)] * 5, "x": [(1.0, 0, 0)] * 5}}
    assert p_value(same, "x-gate", "x", 0, rng) == 1.0
    print("arm_stats ok")


if __name__ == "__main__":
    if sys.argv[1:] == ["--self-test"]:
        self_test()
    else:
        report(load(sys.argv[1], sys.argv[2:]))
