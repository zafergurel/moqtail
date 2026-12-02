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

import random, statistics, collections

def perm_p(rows, metric, n=10000, rng=random.Random(1)):
    # Shuffle the method labels within each trace x controller cell.
    cells = collections.defaultdict(list)
    for r in rows: cells[(r["trace"], r["cc"])].append(r)
    def diff(lab):
        t = [r[metric] for r, m in lab if m == "track"]; f = [r[metric] for r, m in lab if m == "fetch"]
        return statistics.mean(t) - statistics.mean(f)
    base = [(r, r["method"]) for c in cells.values() for r in c]
    obs = diff(base)
    hits = 0
    for _ in range(n):
        lab = []
        for c in cells.values():
            ms = [r["method"] for r in c]; rng.shuffle(ms); lab += list(zip(c, ms))
        if abs(diff(lab)) >= abs(obs) - 1e-12: hits += 1
    return obs, (hits + 1) / (n + 1)

