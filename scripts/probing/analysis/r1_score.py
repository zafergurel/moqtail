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

"""Scores open-loop probe sessions with the verdict the player ships.

A probe passes when at least 0.9 of its planned bytes arrived and the slope of its one-way delay
(arrival minus the relay's send stamp, over send time) clears 1/0.95 - 1 by two standard errors;
it fails when fewer bytes arrived or the slope is over the limit by two standard errors; else it
is unsure. Truth is the room the link left: (link - live) / probe rate, with the link halved
under a competing flow. Room >= 1 should pass, under 0.9 should fail, between is either.

  r1_score.py <run dir>...    one table row per run, controller and probe
"""

import collections
import csv
import json
import math
import sys
from pathlib import Path

LIMIT = 1 / 0.95 - 1
DELIVERED = 0.9


def trend(xs, ys):
    n = len(xs)
    if n < 3:
        return "unsure"
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx == 0:
        return "unsure"
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    error = math.sqrt(sum((y - my - slope * (x - mx)) ** 2 for x, y in zip(xs, ys)) / (n - 2) / sxx)
    if slope + 2 * error <= LIMIT:
        return "pass"
    if slope - 2 * error > LIMIT:
        return "fail"
    return "unsure"


def verdict(session, rows):
    s = session["probe_summary"]
    if sum(b for *_, b in rows) < DELIVERED * s["planned_bytes"]:
        return "fail"
    return trend([x for x, _, _ in rows], [r - x for x, r, _ in rows])


def probe_rows(json_path, request_id):
    """(sent s, received s, bytes) of the probe's objects."""
    rows = []
    for r in csv.DictReader(open(str(json_path)[:-5] + ".csv")):
        if r["request_id"] == request_id and r["sent_us"]:
            rows.append((int(r["sent_us"]) / 1e6, int(r["received_us"]) / 1e6, int(r["bytes"])))
    return sorted(rows)


def probe_rate(session):
    """The rate the probe asks about; a greedy probe names none, so it is judged as the paced one."""
    return session["probe_summary"].get("target_rate") or session["next_bps"] / 0.9 - session["live_bps"]


def truth(session, cross):
    link = session["rate"] / (2 if cross != "none" else 1)
    room = (link - session["live_bps"]) / probe_rate(session)
    # The links are set in whole bits per second, so the 1.0 link can fall a bit short of the probe
    if room >= 1 - 1e-5:
        return "pass", room
    if room < 0.9:
        return "fail", room
    return "either", room


def score(run):
    meta = json.loads((Path(run) / "experiment-metadata.json").read_text())
    cross = meta.get("cross", "none")
    out = collections.defaultdict(collections.Counter)
    rises = collections.defaultdict(list)
    for path in sorted(Path(run).glob("*_rep*.json")):
        c = json.loads(path.read_text())
        s = c.get("probe_summary") or {}
        if "failed" in c or "refused" in s or not s.get("planned_bytes"):
            out[(c.get("cc"), c.get("probe"))]["skipped"] += 1
            continue
        key = (c["cc"], c["probe"], c["delay_ms"], c["queue_ms"], c["loss_pct"])
        t, room = truth(c, cross)
        v = verdict(c, probe_rows(path, str(s["request_id"])))
        out[key][(t, v)] += 1
        out[key]["n"] += 1
        if t == "fail" and room >= 0.7 and c.get("live_p95_rise_ms") is not None:
            rises[key].append(c["live_p95_rise_ms"])
    return meta, out, rises


def main(runs):
    print("| run | cc | probe | RTT | queue | loss | n | false fit | false no-fit | unsure | p95 rise ms |")
    print("|---|---|---|---|---|---|---|---|---|---|---|")
    totals = collections.Counter()
    for run in runs:
        meta, out, rises = score(run)
        name = Path(run).name.split("_", 2)[-1]
        jitter = meta.get("jitter_ms", 0)
        label = name + (f" jitter {jitter}" if jitter else "") + (f" cross {meta['cross']}" if meta.get("cross", "none") != "none" else "")
        for key in sorted(k for k in out if len(k) == 5):
            c = out[key]
            false_fit = c[("fail", "pass")]
            false_no_fit = c[("pass", "fail")]
            unsure = sum(v for k, v in c.items() if isinstance(k, tuple) and k[1] == "unsure")
            rise = sorted(rises[key])
            median = f"{rise[len(rise) // 2]:.0f}" if rise else "–"
            print(f"| {label} | {key[0]} | {key[1]} | {key[2]} | {key[3]} | {key[4]} | {c['n']} | {false_fit} | {false_no_fit} | {unsure} | {median} |")
            # Single-pass wrong rate on links without room, for the Puffer replay, which sends paced probes
            if "-r" not in key[1]:
                continue
            totals["no room"] += sum(v for k, v in c.items() if isinstance(k, tuple) and k[0] == "fail")
            totals["false fit"] += false_fit
    if totals["no room"]:
        p = totals["false fit"] / totals["no room"]
        print(f"\nSingle-pass wrong passes on links without room: {totals['false fit']} of {totals['no room']} ({p:.4f}); two in a row, if independent, {p * p:.6f}.")


def self_test():
    xs = [i * 0.02 for i in range(50)]
    assert trend(xs, [0.1] * 50) == "pass"  # a flat delay
    assert trend(xs[:2], [0.1, 0.1]) == "unsure"  # as the player: too few objects to fit
    assert trend(xs, [0.1 + 0.001 * (i % 2) for i in range(50)]) == "pass"
    assert trend(xs, [0.1 + 0.2 * x for x in xs]) == "fail"


if __name__ == "__main__":
    self_test()
    main(sys.argv[1:])
