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

"""Scores the three competition conditions: P.1203 MOS, means and track vs FETCH permutation tests."""
import json, sys, random, statistics, collections
sys.path.insert(0, sys.argv[0].rsplit("/", 1)[0])
from itu_p1203 import P1203Standalone

RES = {500000: "640x360", 1000000: "854x480", 2000000: "1280x720", 4000000: "1280x720", 8000000: "1280x720"}

def to_media(wall, stalls):
    return wall - sum(d for s, d in stalls if s + d <= wall)

def report(s):
    stalls = s["stalls"]
    media_end = s["seconds"] - sum(d for _, d in stalls)
    changes = [(0.0, s["first"])] + [(to_media(t, stalls), b) for t, b in s["rend"]]
    segs = []
    for (t, b), nxt in zip(changes, changes[1:] + [(media_end, None)]):
        if nxt[0] - t > 0.001:
            segs.append({"codec": "h264", "start": round(t, 3), "duration": round(nxt[0] - t, 3),
                         "resolution": RES[b], "bitrate": b / 1000, "fps": 24.0})
    stalling = [[round(to_media(t, stalls), 3), round(d, 3)] for t, d in stalls if d > 0]
    return {"I11": {"segments": [], "streamId": 1}, "I13": {"segments": segs, "streamId": 1},
            "I23": {"stalling": stalling, "streamId": 1}, "IGen": {"device": "pc", "displaySize": "1920x1080"}}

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

rows = json.load(open(sys.argv[1]))
for r in rows:
    r["mos"] = P1203Standalone(report(r), quiet=True).calculate_complete()["O46"]
    r["mbps"] = r["mean_bps"] / 1e6
    r["wrong"] = r["wrong_up_switches"]
json.dump(rows, open(sys.argv[2], "w"))

M = ["mos", "mbps", "stalled_s", "stall_count", "switches", "wrong", "relay_mbps", "cross_mbps", "jain", "cross_probe_mbps", "jain_probe"]
def mean(v): v = [x for x in v if x is not None]; return statistics.mean(v) if v else float("nan")
print("cross cc method n " + " ".join(M))
g = collections.defaultdict(list)
for r in rows: g[(r["cross"], r["cc"], r["method"])].append(r)
for k in sorted(g):
    print(*k, len(g[k]), *(f"{mean([r[m] for r in g[k]]):.2f}" for m in M))
print("\ntrack - fetch per condition (both controllers), permutation p")
for cross in ["none", "tcp", "quic-bbr3"]:
    sub = [r for r in rows if r["cross"] == cross]
    out = []
    for m in ["mos", "mbps", "stalled_s", "switches", "wrong"] + (["cross_probe_mbps", "jain_probe"] if cross != "none" else []):
        s2 = [r for r in sub if r[m] is not None]
        d, p = perm_p(s2, m, 2000)
        out.append(f"{m} {d:+.2f} (p {p:.3f})")
    print(cross, len(sub), "; ".join(out))
print("\ncompetitor effect per method (mean of competing - none)")
for cross in ["tcp", "quic-bbr3"]:
    for meth in ["fetch", "track"]:
        a = [r for r in rows if r["cross"] == cross and r["method"] == meth]
        b = [r for r in rows if r["cross"] == "none" and r["method"] == meth]
        print(cross, meth, *(f"{m} {mean([r[m] for r in a]) - mean([r[m] for r in b]):+.2f}" for m in ["mos", "mbps", "stalled_s"]))
