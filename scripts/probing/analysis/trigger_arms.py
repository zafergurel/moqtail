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

"""Scores SWMA's probe trigger arms (swma, swma-gate, swma-stuck, swma-probe) apart.

  trigger_arms.py timelines <out.json> <run dir>...    sessions for p1203_run.py
  trigger_arms.py report [--mos <mos.json>] <run dir>... the tables, as markdown

The condition of a session is `cross` with a competing flow, `loss` with random loss, else
`base`; p1203_run.py's trace is `<condition>-<trace>`. A rung fits as in player_result.py.

Stuck: an episode is at least STUCK_S below the rung that fits. It ends when the player reaches
the fit, by a probe-led up (cause `stuck`), SWMA's own up (`swma`, or `gate` once a probe let
it through), the link falling to the rung, or the session ending (still stuck).

Gate: SWMA wanting an up shows only in the gate arms, as gate probes. A want is the gate probes
for one target with no switch between them; it ends in an up, a veto (any probe of it failed) or
no verdict (refused, unsure, or the rule stopped wanting). It is right when its target fit as its
first probe started. Without the gate, SWMA's ups are its wants. With both triggers a stuck probe
can be the second pass for the same target as a gate pass; that up is the gate's (SWMA's), not a
probe-led one.

Live delay: p95 while a probe runs (the half-second decisions that say `probing`) against the
AROUND_S seconds before and after those, per session, then the mean over sessions.
"""

import json
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from player_result import DECISION_US, percentile  # noqa: E402
from trace_result import OVERHEAD, jsonl, value_at  # noqa: E402

LADDER = [500_000, 1_000_000, 2_000_000, 4_000_000, 8_000_000]
ARMS = ["swma", "swma-gate", "swma-stuck", "swma-probe"]
# The rule's own ups: SWMA's, or dash.js's throughput rule (`history` when its switch history caps it)
RULE_UPS = ("swma", "throughput", "history")
RULES = ("swma", "throughput")
STUCK_S = 10
AFTER_UP_S = 10
AROUND_S = 5
UP_MARGIN = 0.9


def condition(cell):
    if cell.get("cross", "none") != "none":
        return "cross"
    return "loss" if cell["loss_pct"] > 0 else "base"


def sessions(runs):
    for run in runs:
        for path in sorted(Path(run).glob("*.player.jsonl")):
            cell = json.loads(Path(str(path).replace(".player.jsonl", ".json")).read_text())
            if "failed" in cell or not cell["method"].startswith(RULES):
                continue
            log = sorted(jsonl(path), key=lambda e: e["at_us"])
            link = [tuple(int(x) for x in line.split(","))
                    for line in Path(str(path).replace(".player.jsonl", ".link.csv")).read_text().splitlines()]
            yield cell, log, link


class Session:
    def __init__(self, cell, log, link):
        self.cell = cell
        self.started = next(e["at_us"] for e in log if e["event"] == "state" and e["state"] == "playing")
        self.end = log[-1]["at_us"]
        self.decisions = [e for e in log if e["event"] == "decision" and e["at_us"] >= self.started]
        first = self.decisions[0]["playing"]
        renditions = [e for e in log if e["event"] == "rendition" and e["at_us"] > self.started]
        self.rung_times = [self.started] + [e["at_us"] for e in renditions]
        self.rung_values = [first] + [e["bitrate"] for e in renditions]
        self.link_times = [t for t, _ in link]
        self.link_values = [r for _, r in link]
        self.share = 0.5 if condition(cell) == "cross" else 1.0
        states = [e for e in log if e["event"] == "state" and e["at_us"] >= self.started]
        self.stalls = [(e["at_us"], n["at_us"] if n else self.end)
                       for e, n in zip(states, states[1:] + [None]) if e["state"] == "stalled"]
        self.live = [e for e in log if e["event"] == "live" and e["at_us"] >= self.started]

    def fit(self, at):
        rate = value_at(self.link_times, self.link_values, at) * self.share
        return max([b for b in LADDER if b * OVERHEAD <= rate], default=LADDER[0])

    def rung(self, at):
        return value_at(self.rung_times, self.rung_values, at)

    def ups(self):
        """(landed at, bitrate, cause): the cause is that of the last Up asked for that rung."""
        out = []
        for i in range(1, len(self.rung_times)):
            at, bitrate = self.rung_times[i], self.rung_values[i]
            if bitrate <= self.rung_values[i - 1]:
                continue
            asked = [d for d in self.decisions if d["action"] == "Up" and d["switched_to"] == bitrate and d["at_us"] <= at]
            cause = asked[-1]["cause"] if asked else None
            if asked and asked[-1]["at_us"] in self.gate_completed():
                cause = "gate"
            out.append((at, bitrate, cause))
        return out

    def gate_completed(self):
        """When each Up that finished a gate want was asked for."""
        return {at for _, _, outcome, _, at in self._wants() if outcome == "up"}

    def stalled_between(self, t, u):
        return sum(max(0, min(b, u) - max(a, t)) for a, b in self.stalls) / 1e6

    def stuck_episodes(self):
        """(start, end, how it ended) of every STUCK_S or longer stretch below the fit."""
        cuts = sorted({self.started, self.end, *(t for t in self.rung_times + self.link_times if self.started < t < self.end)})
        stretches = []
        for t, u in zip(cuts, cuts[1:]):
            if self.rung(t) < self.fit(t):
                if stretches and stretches[-1][1] == t:
                    stretches[-1][1] = u
                else:
                    stretches.append([t, u])
        ups = {at: cause for at, _, cause in self.ups()}
        episodes = []
        for t, u in stretches:
            if (u - t) / 1e6 < STUCK_S:
                continue
            if u >= self.end:
                how = "still stuck"
            elif u in ups:
                how = "probe-led up" if ups[u] == "stuck" else "SWMA up"
            else:
                how = "link fell"
            episodes.append((t, u, how))
        return episodes

    def gate_wants(self):
        """(start, target, outcome, delay s) of each up SWMA wanted through the gate."""
        return [w[:4] for w in self._wants()]

    def _wants(self):
        wants = []
        current = None
        last_cause = None

        def close(outcome=None, at=None):
            nonlocal current
            if current is None:
                return
            if outcome is None:
                outcome = "vetoed" if "veto" in current["results"] else "no verdict"
            delay = (at - current["start"]) / 1e6 if at is not None else None
            wants.append((current["start"], current["target"], outcome, delay, at))
            current = None

        for d in self.decisions:
            if d["action"] == "Probe":
                last_cause = d["cause"]
                if d["cause"] != "gate":
                    continue
                target = rung_of(d["probe_rate_bps"], d["playing"])
                if current is None or current["target"] != target:
                    close()
                    current = {"start": d["at_us"], "target": target, "results": []}
            elif d["action"] == "Stay" and d.get("cause") in ("veto", "confirm", "unsure", "refused"):
                if current is not None and last_cause == "gate":
                    current["results"].append(d["cause"])
            elif d["action"] == "Up" and current is not None and (
                d["cause"] == "gate"
                or (d["cause"] == "stuck" and d["switched_to"] == current["target"] and "confirm" in current["results"])
            ):
                close("up", d["at_us"])
            elif d["action"] in ("Up", "Down"):
                close()
        close()
        return wants

    def live_delay(self):
        probing = [(d["at_us"], d["at_us"] + DECISION_US) for d in self.decisions if d.get("probing")]
        if not probing:
            return None, None
        margin = AROUND_S * 1_000_000

        def inside(at, pad):
            return any(p - pad <= at < q + pad for p, q in probing)

        during = [e["delay_ms"] for e in self.live if inside(e["at_us"], 0)]
        around = [e["delay_ms"] for e in self.live if inside(e["at_us"], margin) and not inside(e["at_us"], 0)]
        return percentile(during, 95), percentile(around, 95)

    def timeline(self):
        """The session in p1203_run.py's format."""
        start = self.started
        return {
            "cc": self.cell["cc"], "trace": f"{condition(self.cell)}-{self.cell['trace']}",
            "method": self.cell["method"], "rep": self.cell["rep"], "seconds": (self.end - start) / 1e6,
            "first": self.rung_values[0],
            "rend": [((t - start) / 1e6, b) for t, b in zip(self.rung_times[1:], self.rung_values[1:])],
            "stalls": [((a - start) / 1e6, (b - a) / 1e6) for a, b in self.stalls],
        }


def rung_of(rate, playing):
    """The target of a probe sent at `rate` on top of `playing` (controller.ts's probeRate)."""
    return min(LADDER, key=lambda b: abs(b - (rate + playing) * UP_MARGIN))


def score(s):
    ups = s.ups()
    episodes = s.stuck_episodes()
    probe_led = [at for at, _, cause in ups if cause == "stuck"]
    during, around = s.live_delay()
    return {
        "below_s": s.cell["below_s"], "stalled_s": s.cell["stalled_s"], "probes": s.cell["probes"],
        "wrong_ups": sum(1 for at, b, _ in ups if b > s.fit(at)),
        "episodes": [((u - t) / 1e6, how) for t, u, how in episodes],
        "stuck_ups": len(probe_led),
        "stuck_wrong_ups": sum(1 for at, b, cause in ups if cause == "stuck" and b > s.fit(at)),
        "stall_after_stuck_up_s": sum(s.stalled_between(at, at + AFTER_UP_S * 1_000_000) for at in probe_led),
        "swma_ups": sum(1 for _, _, cause in ups if cause in RULE_UPS),
        "swma_wrong_ups": sum(1 for at, b, cause in ups if cause in RULE_UPS and b > s.fit(at)),
        "gate_wrong_ups": sum(1 for at, b, cause in ups if cause == "gate" and b > s.fit(at)),
        "wants": [(t <= s.fit(start), outcome, delay) for start, t, outcome, delay in s.gate_wants()],
        "p95_probe_ms": during, "p95_around_ms": around,
    }


def mean(values):
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


def show(value, digits=1):
    return "-" if value is None else f"{value:.{digits}f}"


def arm_key(method):
    """Sorts the four arms as ARMS, then any SWMA variant (`swma-u<up>-d<down>...`, bands in tenths) by name."""
    return (ARMS.index(method), method) if method in ARMS else (len(ARMS), method)


def report(runs, mos_path):
    mos = {}
    if mos_path:
        for m in json.loads(Path(mos_path).read_text()):
            mos[(m["trace"], m["method"], m["rep"])] = m["mos"]
    cells = defaultdict(list)
    for cell, log, link in sessions(runs):
        s = Session(cell, log, link)
        row = score(s)
        row["mos"] = mos.get((f"{condition(cell)}-{cell['trace']}", cell["method"], cell["rep"]))
        cells[(condition(cell), cell["trace"], arm_key(cell["method"]))].append(row)

    print("## Every cell\n")
    print("Means a session. Live p95: while a probe runs / the 5 s around it.\n")
    print("| condition | trace | arm | n | below fit s | MOS | stalled s | wrong ups | probes | live p95 probing ms | live p95 around ms |")
    print("|---|---|---|---|---|---|---|---|---|---|---|")
    for (cond, trace, arm), rows in sorted(cells.items()):
        print(f"| {cond} | {trace} | {arm[1]} | {len(rows)} | {show(mean(r['below_s'] for r in rows))} "
              f"| {show(mean(r['mos'] for r in rows), 2)} | {show(mean(r['stalled_s'] for r in rows))} "
              f"| {show(mean(r['wrong_ups'] for r in rows), 2)} | {show(mean(r['probes'] for r in rows))} "
              f"| {show(mean(r['p95_probe_ms'] for r in rows), 0)} | {show(mean(r['p95_around_ms'] for r in rows), 0)} |")

    print(f"\n## Stuck episodes (at least {STUCK_S} s below fit)\n")
    print("Totals over the cell's sessions; duration is the mean. Stalled after: seconds stalled in the "
          f"{AFTER_UP_S} s after each probe-led up, in all.\n")
    print("| condition | trace | arm | episodes | mean s | probe-led up | SWMA up | link fell | still stuck "
          "| probe-led ups | wrong | stalled after s |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for (cond, trace, arm), rows in sorted(cells.items()):
        episodes = [e for r in rows for e in r["episodes"]]
        ended = defaultdict(int)
        for _, how in episodes:
            ended[how] += 1
        print(f"| {cond} | {trace} | {arm[1]} | {len(episodes)} | {show(mean(d for d, _ in episodes))} "
              f"| {ended['probe-led up']} | {ended['SWMA up']} | {ended['link fell']} | {ended['still stuck']} "
              f"| {sum(r['stuck_ups'] for r in rows)} | {sum(r['stuck_wrong_ups'] for r in rows)} "
              f"| {show(sum(r['stall_after_stuck_up_s'] for r in rows))} |")

    print("\n## SWMA's ups, with and without the gate\n")
    print("Totals over the cell's sessions. Without the gate: SWMA's ups and the wrong ones. With it: "
          "SWMA's wants, wrong (blocked or let through) and right (up, with the mean delay from the "
          "first probe to the up; vetoed; no verdict).\n")
    print("| condition | trace | arm | SWMA ups | wrong | wants | wrong blocked | wrong through "
          "| right up | delay s | right vetoed | right no verdict |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for (cond, trace, arm), rows in sorted(cells.items()):
        wants = [w for r in rows for w in r["wants"]]
        right_up = [d for ok, o, d in wants if ok and o == "up"]
        print(f"| {cond} | {trace} | {arm[1]} | {sum(r['swma_ups'] for r in rows)} "
              f"| {sum(r['swma_wrong_ups'] for r in rows)} | {len(wants)} "
              f"| {sum(1 for ok, o, _ in wants if not ok and o != 'up')} | {sum(r['gate_wrong_ups'] for r in rows)} "
              f"| {len(right_up)} | {show(mean(right_up))} | {sum(1 for ok, o, _ in wants if ok and o == 'vetoed')} "
              f"| {sum(1 for ok, o, _ in wants if ok and o == 'no verdict')} |")


def self_test():
    assert rung_of(1_222_223, 1_000_000) == 2_000_000
    assert rung_of(611_112, 500_000) == 1_000_000
    s = Session.__new__(Session)
    s.cell = {"cc": "bbr", "trace": "A", "loss_pct": 0.0}
    s.started, s.end, s.share = 0, 40_000_000, 1.0
    s.link_times, s.link_values = [0], [4_000_000]
    # 0.5 until 12 s (a stuck up), 1 until 30 s (SWMA's up), then 2: below a 2 Mbps fit until 30 s
    s.rung_times, s.rung_values = [0, 12_000_000, 30_000_000], [500_000, 1_000_000, 2_000_000]
    s.decisions = [
        {"at_us": 0, "action": "Probe", "cause": "gate", "playing": 500_000, "probe_rate_bps": 611_112},
        {"at_us": 3_000_000, "action": "Stay", "cause": "veto"},
        {"at_us": 10_000_000, "action": "Up", "cause": "stuck", "switched_to": 1_000_000},
        {"at_us": 20_000_000, "action": "Probe", "cause": "gate", "playing": 1_000_000, "probe_rate_bps": 1_222_223},
        {"at_us": 29_000_000, "action": "Up", "cause": "gate", "switched_to": 2_000_000},
    ]
    s.stalls = [(13_000_000, 14_000_000)]
    assert s.ups() == [(12_000_000, 1_000_000, "stuck"), (30_000_000, 2_000_000, "gate")]
    assert s.stuck_episodes() == [(0, 30_000_000, "SWMA up")]
    assert s.gate_wants() == [(0, 1_000_000, "vetoed", None), (20_000_000, 2_000_000, "up", 9.0)]
    assert s.stalled_between(12_000_000, 22_000_000) == 1.0
    # A gate pass for 1 Mbps, its confirming probe refused, a stuck pass finishing the pair: the gate's up
    s.decisions = [
        {"at_us": 0, "action": "Probe", "cause": "gate", "playing": 500_000, "probe_rate_bps": 611_112},
        {"at_us": 1_500_000, "action": "Stay", "cause": "confirm"},
        {"at_us": 2_500_000, "action": "Probe", "cause": "stuck", "playing": 500_000, "probe_rate_bps": 611_112},
        {"at_us": 4_500_000, "action": "Up", "cause": "stuck", "switched_to": 1_000_000},
    ]
    s.rung_times, s.rung_values = [0, 5_000_000], [500_000, 1_000_000]
    assert s.gate_wants() == [(0, 1_000_000, "up", 4.5)]
    assert s.ups() == [(5_000_000, 1_000_000, "gate")]
    s.link_times, s.link_values = [0, 25_000_000], [4_000_000, 1_100_000]
    assert s.stuck_episodes() == [(0, 25_000_000, "link fell")]


if __name__ == "__main__":
    self_test()
    if len(sys.argv) > 2 and sys.argv[1] == "timelines":
        out = [Session(*s).timeline() for s in sessions(sys.argv[3:])]
        Path(sys.argv[2]).write_text(json.dumps(out))
        print(len(out), "sessions")
    elif len(sys.argv) > 2 and sys.argv[1] == "report":
        args = sys.argv[2:]
        mos_path = None
        if args[0] == "--mos":
            mos_path, args = args[1], args[2:]
        report(args, mos_path)
    else:
        print(__doc__)
