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

"""Per probe: WebRTC 'fits' at 0.9N and 1.18N, right on all links, live p95 rise at 0.9N.
Usage: p1c_compare.py <run dir>..."""
import json, sys, statistics
from collections import defaultdict
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import summarize as s

def verdict(c, ratio):
    sm = c["probe_summary"]
    if "refused" in sm: return None
    if sm.get("target_rate"):
        send, recv = sm.get("send_rate"), sm.get("receive_rate")
        return None if not send or recv is None else recv >= ratio * send
    est = sm.get("estimate")
    return None if est is None else est >= c["next_bps"] - c["live_bps"]

for run in sys.argv[1:]:
    cells = [json.loads(p.read_text()) for p in sorted(Path(run).glob("*_rep*.json"))]
    cells = [c for c in cells if "failed" not in c]
    n = cells[0]["next_bps"]; under, margin = round(0.9 * n), round(1.18 * n)
    g = defaultdict(list)
    for c in cells: g[c["probe"]].append(c)
    print(f"\n## {Path(run).name}  next={n/1e6} under={under/1e6} margin={margin/1e6}")
    print("| probe | fits@0.9N r.90 | fits@0.9N r.95 | fits@1.18N r.90 | fits@1.18N r.95 | wrong all links r.95 | live p95 rise @0.9N ms |")
    print("|---|---|---|---|---|---|---|")
    def key(p):
        d = int(p.split("d")[-1].split("-")[0]) if p.startswith("d") else int(p.split("-d")[1])
        return (p.startswith("b"), d, p)
    for probe in sorted(g, key=key):
        cs = g[probe]
        at = lambda rate, r: sum(1 for c in cs if c["rate"] in (rate,) and verdict(c, r)) 
        # rates may not be exact (2360000 vs 0.9*N), so match nearest
        rates = sorted({c["rate"] for c in cs})
        near = lambda x: min(rates, key=lambda r: abs(r - x))
        u, m = near(under), near(margin)
        wrong = sum(1 for c in cs if verdict(c, .95) is not None and verdict(c, .95) != s.fits(c))
        rise = [s.live_rise(c) for c in cs if c["rate"] == u and s.live_rise(c) is not None]
        nu = sum(1 for c in cs if c["rate"] == u); nm = sum(1 for c in cs if c["rate"] == m)
        print(f"| {probe} | {at(u,.9)}/{nu} | {at(u,.95)}/{nu} | {at(m,.9)}/{nm} | {at(m,.95)}/{nm} | {wrong}/{len(cs)} | {round(statistics.quantile if False else statistics.mean(rise)) if rise else '-'} |")
