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

"""Re-judges part 1's probes with three judges: the rate judge part 1 reported, the delay trend
over the relay's send stamps (the player's judge), and the delay trend over the planned pacing
schedule. Truth: room >= the probe rate should pass, under 0.9 of it should fail.
Usage: rejudge_trend.py <run dir>..."""
import csv, glob, json, math, sys, collections
LIMIT = 1 / 0.95 - 1
def trend(xs, ys):
    n = len(xs)
    if n < 3: return "fail"
    mx, my = sum(xs) / n, sum(ys) / n; sxx = sum((x - mx) ** 2 for x in xs)
    if sxx == 0: return "unsure"
    b = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    se = math.sqrt(sum((y - my - b * (x - mx)) ** 2 for x, y in zip(xs, ys)) / (n - 2) / sxx)
    return "pass" if b + 2 * se <= LIMIT else "fail" if b - 2 * se > LIMIT else "unsure"
total = collections.Counter()
for run in sys.argv[1:]:
    t = collections.Counter()
    for j in glob.glob(f"{run}/*_rep*.json"):
        c = json.load(open(j)); s = c.get("probe_summary") or {}
        if "failed" in c or "refused" in s or not s.get("target_rate") or not s.get("planned_bytes"): continue
        shaped = "-f" in c["probe"]
        req = str(s["request_id"]); rate = s["target_rate"]
        rows = sorted((int(r["sent_us"]) / 1e6, int(r["received_us"]) / 1e6, int(r["bytes"]))
                      for r in csv.DictReader(open(j[:-5] + ".csv")) if r["request_id"] == req and r["sent_us"])
        send, recv = s.get("send_rate"), s.get("receive_rate")
        if not send or recv is None or len(rows) < 1: continue
        room = (c["rate"] - c["live_bps"]) / rate if c["rate"] else 99
        truth = "pass" if room >= 1 else "fail" if room < 0.9 else "either"
        delivered = sum(b for *_, b in rows) >= 0.9 * s["planned_bytes"]
        verdicts = {"rate": "pass" if recv >= 0.95 * send else "fail"}
        verdicts["stamp"] = trend([x for x, _, _ in rows], [r - x for x, r, _ in rows]) if delivered else "fail"
        due, acc = [], 0
        for _, _, b in rows: due.append(acc * 8 / rate); acc += b
        verdicts["schedule"] = trend(due, [r - d for (_, r, _), d in zip(rows, due)]) if delivered else "fail"
        kind = "shaped" if shaped else "plain"
        for judge, v in verdicts.items():
            t[(kind, judge, truth, v)] += 1; total[(kind, judge, truth, v)] += 1
    name = run.rstrip("/").rsplit("/", 1)[-1]
    for kind in ("plain", "shaped"):
        line = []
        for judge in ("rate", "stamp", "schedule"):
            wp = t[(kind, judge, "fail", "pass")]; wf = t[(kind, judge, "pass", "fail")]
            un = sum(v for k, v in t.items() if k[:2] == (kind, judge) and k[3] == "unsure")
            line.append(f"{judge}: wrong pass {wp}, wrong fail {wf}, unsure {un}")
        n = sum(v for k, v in t.items() if k[:2] == (kind, "rate"))
        if n: print(f"{name:32} {kind:6} n={n:4} | " + " | ".join(line))
print("ALL")
for kind in ("plain", "shaped"):
    n = sum(v for k, v in total.items() if k[:2] == (kind, "rate"))
    for judge in ("rate", "stamp", "schedule"):
        wp = total[(kind, judge, "fail", "pass")]; wf = total[(kind, judge, "pass", "fail")]
        un = sum(v for k, v in total.items() if k[:2] == (kind, judge) and k[3] == "unsure")
        print(f"  {kind:6} n={n} {judge:8} wrong pass {wp:4} wrong fail {wf:4} unsure {un:4}")
