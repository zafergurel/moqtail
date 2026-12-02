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

"""Turns pilot player logs into the session list p1203_run.py scores; trace is prefixed by the run."""
import json, glob, sys, os
out = []
for run in sys.argv[2:]:
    tag = "low" if "low" in run else "base"
    for f in sorted(glob.glob(run + "/*.player.jsonl")):
        cell = json.load(open(f.replace(".player.jsonl", ".json")))
        e = [json.loads(l) for l in open(f)]
        start = next(x["at_us"] for x in e if x["event"] == "state" and x["state"] == "playing")
        end = e[-1]["at_us"]
        first = next(x["playing"] for x in e if x["event"] == "decision" and x["at_us"] >= start)
        rend = [((x["at_us"] - start) / 1e6, x["bitrate"]) for x in e if x["event"] == "rendition" and x["at_us"] > start]
        states = [x for x in e if x["event"] == "state" and x["at_us"] >= start]
        stalls = [((a["at_us"] - start) / 1e6, ((b["at_us"] if b else end) - a["at_us"]) / 1e6)
                  for a, b in zip(states, states[1:] + [None]) if a["state"] == "stalled"]
        out.append(dict(cc=cell["cc"], trace=f"{tag}-{cell['trace']}", method=cell["method"], rep=cell["rep"],
                        seconds=(end - start) / 1e6, first=first, rend=rend, stalls=stalls))
json.dump(out, open(sys.argv[1], "w"))
print(len(out), "sessions")
