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

"""Fills the phase 5 slide placeholders from p5_scored.json."""
import json, sys, statistics, re
sys.path.insert(0, sys.argv[0].rsplit("/", 1)[0])
from p5_score_lib import perm_p
rows = json.load(open(sys.argv[1]))
mean = statistics.mean
v = {}
for c, cross in [("N", "none"), ("Q", "quic-bbr3"), ("T", "tcp")]:
    for m, meth in [("F", "fetch"), ("T", "track")]:
        g = [r for r in rows if r["cross"] == cross and r["method"] == meth]
        v[f"{c}_{m}_MOS"] = f"{mean(r['mos'] for r in g):.2f}"
        v[f"{c}_{m}_MBPS"] = f"{mean(r['mbps'] for r in g):.2f}"
        v[f"{c}_{m}_ST"] = f"{mean(r['stalled_s'] for r in g):.1f}"
        v[f"{c}_{m}_SW"] = f"{mean(r['switches'] for r in g):.1f}"
        v[f"{c}_{m}_WR"] = str(sum(r['wrong'] for r in g))
def pfmt(p): return "p &lt; 0.001" if p < 0.001 else f"p {p:.2f}" if p >= 0.01 else f"p {p:.3f}"
def num(d, nd): return (f"{d:+.{nd}f}").replace("-", "−")
for c, cross in [("Q", "quic-bbr3"), ("T", "tcp")]:
    sub = [r for r in rows if r["cross"] == cross]
    for k, m, nd in [("SW", "switches", 2), ("WR", "wrong", 2), ("ST", "stalled_s", 2), ("MBPS", "mbps", 2), ("MOS", "mos", 2), ("CP", "cross_probe_mbps", 2), ("JP", "jain_probe", 2)]:
        s2 = [r for r in sub if r[m] is not None]
        d, p = perm_p(s2, m, 5000)
        v[f"{c}_{k}"] = f"{num(d, nd)} ({pfmt(p)})"
print(json.dumps(v, indent=0, ensure_ascii=False))
for f in sys.argv[2:]:
    t = open(f).read()
    t = re.sub(r"\{([A-Z_]+)\}", lambda m: v[m.group(1)], t)
    open(f, "w").write(t)
