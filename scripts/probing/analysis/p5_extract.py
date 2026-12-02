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

"""Per-session timelines and cell metrics for the no-competitor and competing-flow player runs."""
import json, glob, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from trace_result import jsonl
R = sys.argv[1].rstrip("/") + "/"
runs = [("none", "20261127_142447_p4m-cubic"), ("none", "20261128_090309_p4m-bbr3"),
        ("tcp", "20261130_113643_p5-tcp"), ("quic-bbr3", "20261130_113643_p5-quic-bbr3")]
KEYS = ["mean_bps", "best_bps", "switches", "up_switches", "wrong_up_switches", "stalled_s",
        "relay_mbps", "cross_mbps", "jain", "cross_probe_mbps", "jain_probe"]
out = []
for cross, run in runs:
    for f in glob.glob(R + run + "/*_rep*.json"):
        d = json.load(open(f))
        if "failed" in d or "mean_bps" not in d: continue
        log = list(jsonl(Path(f[:-5] + ".player.jsonl")))
        started = next(e["at_us"] for e in log if e["event"] == "state" and e["state"] == "playing")
        end = log[-1]["at_us"]
        first = next(e["playing"] for e in log if e["event"] == "decision" and e["at_us"] >= started)
        rend = [((e["at_us"]-started)/1e6, e["bitrate"]) for e in log if e["event"] == "rendition" and e["at_us"] > started]
        states = [e for e in log if e["event"] == "state" and e["at_us"] >= started]
        stalls = [((e["at_us"]-started)/1e6, ((n["at_us"] if n else end)-e["at_us"])/1e6) for e, n in zip(states, states[1:]+[None]) if e["state"] == "stalled"]
        row = dict(cross=cross, cc=d["cc"], trace=d["trace"], method=d["method"], rep=d["rep"],
                   seconds=(end-started)/1e6, first=first, rend=rend, stalls=stalls)
        row.update({k: d.get(k) for k in KEYS}); row["stall_count"] = d["stalls"]
        out.append(row)
json.dump(out, open(sys.argv[2], "w")); print(len(out))
