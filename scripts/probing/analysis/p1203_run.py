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

"""Scores each phase 4 session with ITU-T P.1203 mode 0 (video only) and prints the means."""
import json, sys, statistics, collections, logging
from itu_p1203 import P1203Standalone

RES = {500000: "640x360", 1000000: "854x480", 2000000: "1280x720", 4000000: "1280x720", 8000000: "1280x720"}

def to_media(wall, stalls):
    # Media time excludes the stalls that ended before this wall-clock offset.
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

sessions = json.load(open(sys.argv[1]))
scores = []
for s in sessions:
    r = P1203Standalone(report(s), quiet=True).calculate_complete()
    scores.append(dict(cc=s["cc"], trace=s["trace"], method=s["method"], rep=s["rep"], mos=r["O46"], o35=r["O35"], o23=r["O23"]))
json.dump(scores, open(sys.argv[2], "w"))

g = collections.defaultdict(list)
for x in scores: g[(x["trace"], x["method"], x["cc"])].append(x)
print("trace method cc n MOS sd O35(no stall) O23(stall)")
for k in sorted(g):
    v = g[k]; m = [x["mos"] for x in v]
    print(*k, len(v), f"{statistics.mean(m):.2f}", f"{statistics.stdev(m):.2f}",
          f"{statistics.mean(x['o35'] for x in v):.2f}", f"{statistics.mean(x['o23'] for x in v):.2f}")
