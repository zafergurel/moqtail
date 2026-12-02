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

import json, sys, collections, statistics as st
sess = json.load(open(sys.argv[1])); mos = json.load(open(sys.argv[2]))
M = {(x["cc"], x["trace"], x["method"], x["rep"]): x["mos"] for x in mos}
CCS = ["BBR", "Cubic", "BBRv3"]; RUN = {"BBR": "20261127_142447_p4m-bbr", "Cubic": "20261127_142447_p4m-cubic", "BBRv3": "20261128_090309_p4m-bbr3"}
for x in sess:
    ch = sum(abs(b[1] - a[1]) for a, b in zip(x["seq"], x["seq"][1:])) / 1e6
    x["qoe"] = x["mean"] / 1e6 - (4.3 * x["stalled"] + ch) * 4 / x["seconds"]
    x["mos"] = M[(x["cc"], x["trace"], x["method"], x["rep"])]
def r(b): return {500000: "0.5", 1000000: "1", 2000000: "2", 4000000: "4", 8000000: "8"}[b]
def path(seq): return " → ".join(f"{r(b)}" if t == 0 else f"{r(b)} ({t:.0f} s)" for t, b in seq)
g = collections.defaultdict(list)
for x in sess: g[(x["trace"], x["cc"], x["method"])].append(x)
P = print
P("""# Phase 4 sessions: switches, stalls and scores

Every session of the three phase 4 runs, with the switches it made and two quality scores.
Generated from the runs' per-session logs on hp; nothing here is in git.

## The runs

| Controller | Run | Relay build |
| ---------- | --- | ----------- |""")
for cc in CCS: P(f"| {cc} | `{RUN[cc]}` | {'`feat/relay-bbr3`' if cc == 'BBRv3' else '`feat/probe-tracks`'} |")
P("""
Each run plays 4 traces × 2 probe methods × 10 repetitions = 80 sessions. None failed.

- **Session.** A headless Chrome on hp opens `play.html`, which runs the moqtail player with
  `abr({ probe: 'fetch' })` or `abr({ probe: 'track' })` against the relay on ubuntu. The relay
  serves a live publisher: a headless Chrome on ubuntu encoding Big Buck Bunny (720p, 24 fps)
  into five H.264 rungs with WebCodecs. tc on the relay shapes the link to hp.
- **Ladder.** 0.5 Mbps at 640×360, 1 Mbps at 854×480, and 2, 4 and 8 Mbps at 1280×720.
- **Link.** 100 ms round trip, a 300 ms tail-drop queue, no loss. Capacity follows the trace:

| Trace | Length | Capacity over time | Highest rung that fits |
| ----- | ------ | ------------------ | ---------------------- |
| A | 100 s | 2 Mbps, 5 at 40 s, 1.2 at 60 s, 2 at 80 s (RFC 8867 5.1, 2 Mbps reference) | 1, 4, 1, 1 Mbps |
| B | 125 s | 8 Mbps, 4 at 25 s, 7 at 50 s, 2 at 75 s, 4 at 100 s (RFC 8867 5.2, 4 Mbps reference) | 4, 2, 4, 1, 2 Mbps |
| C | 130 s | 4.72 Mbps for 9 s, then 2.36 for 4 s, repeated | 4, then 2 Mbps |
| D | 120 s | 3.8 Mbps throughout, just under the 4 Mbps rung | 2 Mbps |

A rung fits when its bitrate × 1.04 is within the capacity (`OVERHEAD` in `trace_result.py`).
The live track takes the whole link, so "fits" counts the live track alone.

- **Switches** count when the new rung starts playing, from the player's `rendition` events,
  from the first `playing` state to the end. Up = to a higher rung, down = to a lower one.
  **Wrong up**: an up-switch to a rung above the highest that fits at that moment.
- **Stalls**: from a `stalled` state to the next state. Start-up time is not counted.
- **Linear QoE** (Yin et al., SIGCOMM 2015; used by MPC and Pensieve): per 4 s segment,
  bitrate − |bitrate change| − 4.3 × stall seconds, in Mbps.
- **P.1203 MOS** (ITU-T P.1203 mode 0, reference code `itu-p1203`, video only, PC display at
  1080p, no amendments): 1 = bad, 5 = excellent. Inputs per session: the rendition timeline
  in media time (rung bitrate, resolution, 24 fps, H.264) and each stall's media time and length.
  P.1203 was fitted to on-demand sessions of 1 to 5 minutes; read the MOS as a ranking.

## Summary

Means per session over 10 repetitions. Pairs are FETCH / track.

| Trace | CC | Up | Down | All switches | Wrong ups | Stalls | Stalled s | Mean Mbps | Linear QoE | P.1203 MOS |
| ----- | -- | -- | ---- | ------------ | --------- | ------ | --------- | --------- | ---------- | ---------- |""")
def m(v, k, d=1): return f"{st.mean(x[k] for x in v):.{d}f}"
for t in "ABCD":
    for cc in CCS:
        f, k = g[(t, cc, "fetch")], g[(t, cc, "track")]
        cols = [("ups", 1), ("downs", 1), ("sw", 1), ("wrong", 1), ("stalls", 1), ("stalled", 1), ("mb", 2), ("qoe", 2), ("mos", 2)]
        for x in f + k: x["sw"] = x["ups"] + x["downs"]; x["mb"] = x["mean"] / 1e6
        P(f"| {t} | {cc} | " + " | ".join(f"{m(f, c, d)} / {m(k, c, d)}" for c, d in cols) + " |")
P("""
## Track against FETCH

Over all 240 sessions. The difference is track minus FETCH per session, averaged over the 12
trace and controller cells; p is from a permutation test that shuffles the method labels
within each cell (3,000 to 5,000 shuffles).

| Measure | FETCH total | Track total | Track − FETCH per session | p |
| ------- | ----------- | ----------- | ------------------------- | - |
| Wrong up-switches | 11 | 0 | −0.09 | < 0.001 |
| Up-switches | 122 | 38 | −0.70 | < 0.001 |
| Down-switches | 161 | 98 | −0.53 | < 0.001 |
| All switches | 283 | 136 | −1.23 | < 0.001 |
| Stalls | 256 | 188 | −0.57 | 0.001 |
| Stalled seconds | 195.6 | 130.7 | −0.54 | < 0.001 |
| Mean bitrate, Mbps | | | −0.03 | 0.52 |
| Seconds below the best rung | 7,931 | 8,481 | +4.6 | 0.16 |
| P.1203 MOS | | | +0.11 (BBR −0.06, Cubic +0.21, BBRv3 +0.17) | 0.16 |

## Sessions

Path: the rung in Mbps at the start of playback, then each switch with its time from the start
of playback.
""")
for t in "ABCD":
    P(f"### Trace {t}\n")
    for cc in CCS:
        for meth in ("fetch", "track"):
            P(f"**{cc}, {meth}**\n")
            P("| Rep | Up | Down | Wrong | Stalls | Stalled s | Mbps | QoE | MOS | Path |")
            P("| --- | -- | ---- | ----- | ------ | --------- | ---- | --- | --- | ---- |")
            for x in sorted(g[(t, cc, meth)], key=lambda x: x["rep"]):
                P(f"| {x['rep']} | {x['ups']} | {x['downs']} | {x['wrong']} | {x['stalls']} | {x['stalled']:.1f} | {x['mean']/1e6:.2f} | {x['qoe']:.2f} | {x['mos']:.2f} | {path(x['seq'])} |")
            v = g[(t, cc, meth)]
            P(f"| **Total** | **{sum(x['ups'] for x in v)}** | **{sum(x['downs'] for x in v)}** | **{sum(x['wrong'] for x in v)}** | **{sum(x['stalls'] for x in v)}** | **{sum(x['stalled'] for x in v):.1f}** | | | | |\n")
