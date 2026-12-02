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

"""Extracts the phase 4 sessions: <results dir> <sessions.json> <timelines.json>.

sessions.json feeds p4_report.py (switch sequence and cell metrics), timelines.json feeds
p1203_run.py (first rung, renditions and stalls, in seconds from the first frame).
"""
import json, glob, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from trace_result import jsonl

R = sys.argv[1].rstrip("/") + "/"
runs = [("BBR", "20261127_142447_p4m-bbr"), ("Cubic", "20261127_142447_p4m-cubic"), ("BBRv3", "20261128_090309_p4m-bbr3")]
sessions, timelines = [], []
for cc, run in runs:
    for f in glob.glob(R + run + "/*_rep*.json"):
        d = json.load(open(f))
        if "failed" in d or "mean_bps" not in d: continue
        log = list(jsonl(Path(f[:-5] + ".player.jsonl")))
        t0 = log[0]["at_us"]
        started = next(e["at_us"] for e in log if e["event"] == "state" and e["state"] == "playing")
        end = log[-1]["at_us"]
        first = next(e["playing"] for e in log if e["event"] == "decision" and e["at_us"] >= started)
        rend = [e for e in log if e["event"] == "rendition" and e["at_us"] > started]
        seq = [(0.0, first)] + [((e["at_us"] - started) / 1e6, e["bitrate"]) for e in rend]
        ups = sum(1 for a, b in zip(seq, seq[1:]) if b[1] > a[1])
        downs = sum(1 for a, b in zip(seq, seq[1:]) if b[1] < a[1])
        assert ups == d["up_switches"] and ups + downs == d["switches"], f
        sessions.append(dict(cc=cc, run=run, trace=d["trace"], method=d["method"], rep=d["rep"], seconds=d["seconds"],
            mean=d["mean_bps"], best=d["best_bps"], below=d["below_s"], above=d["above_s"], ups=ups, downs=downs,
            wrong=d["wrong_up_switches"], stalls=d["stalls"], stalled=d["stalled_s"], probes=d["probes"],
            seq=[(round(t, 1), b) for t, b in seq]))
        states = [e for e in log if e["event"] == "state" and e["at_us"] >= started]
        stalls = [((e["at_us"]-started)/1e6, ((n["at_us"] if n else end)-e["at_us"])/1e6) for e, n in zip(states, states[1:]+[None]) if e["state"] == "stalled"]
        timelines.append(dict(cc=cc, trace=d["trace"], method=d["method"], rep=d["rep"], seconds=(end-started)/1e6,
            startup=(started-t0)/1e6, first=first, rend=seq[1:], stalls=stalls))
json.dump(sessions, open(sys.argv[2], "w"))
json.dump(timelines, open(sys.argv[3], "w"))
print(len(sessions), "sessions")
