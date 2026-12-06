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

"""Probing load from real viewers: the player's probe rules replayed over a day of Puffer.

Puffer (puffer.stanford.edu) is a live TV service whose public logs hold every 2 s chunk of
every viewer: when it was sent, when the client acknowledged it, its rung, and TCP's delivery
rate. From each viewer the replay takes only the link and the times, and runs our player on
them (scripts/probing/player): SWMA picks the rung, starting at the lowest, and probes come
before every up:

- gate: SWMA wants up, which waits for two passing probes in a row;
- stuck: below the top rung, STUCK_AFTER s without a switch, and the backoff over.

A probe passes when the link carries its target over UP_MARGIN. The link is bracketed: low is a
chunk's size over its send-to-ack time, high is TCP's delivery rate. A fail grows the backoff.

`load` puts every viewer's probes on one clock, scales the audience, admits them against the
relay's limit, and prices media and probes with the A2 load test's constants
(dev/probing-abr-load-model.md, section 3).

usage:
  puffer_replay.py replay <day dir>   probes_low.csv, probes_high.csv and day.json, in <day dir>
  puffer_replay.py load <day dir>     the report
"""

import collections
import csv
import heapq
import json
import math
import os
import random
import sys

# The player's probe rules (scripts/probing/player/controller.ts)
STUCK_AFTER = 10.0
BACKOFF = [5.0, 10.0, 20.0, 40.0]
UP_MARGIN = 0.9
PROBE_SECONDS = 1.0
# Judged once the relay ended it and nothing came for 0.5 s
PROBE_JUDGED = PROBE_SECONDS + 0.5
PASS_FRESH = 10.0
# SWMA, the part 2 player's rule (scripts/probing/player/swma.ts); its congestion rule is left out
WINDOW = 2
UP = 2.3
DOWN = 1.5
SIGNALS = 3
SIGNAL_WINDOW = 5.0
COOL_OFF = 15.0
STARTUP = 5.0
# One pass alone is wrong about once in 17 (part 1)
WRONG_PASS = 1 / 17
# The library's prober's default object rate; each object on its own stream (g1)
PROBE_OBJECTS = 50

# Puffer: 2.002 s chunks
CHUNK_SECONDS = 2.002
# A day's file starts at 11:00 UTC; a stream with a chunk this soon was already playing
CARRIED_OVER = 10.0
# A rung within 10 % of the one below it is the same rung to a player
RUNG_STEP = 1.1

# The relay, from A2 (dev/probing-abr-load-model.md, sections 3.1 and 3.2)
OBJECT_US = 11.0
PACKET_US = 6.5
PACKET_BYTES = 1400
MEDIA_OBJECTS = 30
CORE_CONTENTION = 0.07
# One core runs late from 75-85 % CPU
USABLE = 0.75
# A probe's object opens its own stream: a probe byte cost 1.8 media bytes on 12 threads, the
# per-object fit explains part of that; this is the rest, as an upper bound
PROBE_OVERHEAD = (1.0, 1.3)

# The relay's limit on probes at once and its retry (libs/moqtail-probe/src/limits.rs)
TOTAL_CONCURRENT = 64
TOTAL_RATE = 500e6
RETRY_AFTER = 1.0

SCALES = (1, 2, 5, 10, 20)
SHIFT = 600.0
CAPS = (16, 32, 64, 128, 256)
CORES = (1, 2, 4, 6, 8)


def ladders(size_csv):
    """Per channel, the rung of each format: formats within RUNG_STEP of a lower one share it."""
    bits = collections.defaultdict(lambda: collections.defaultdict(lambda: [0, 0]))
    with open(size_csv) as f:
        rows = csv.reader(f)
        next(rows)
        for _, fmt, channel, _, size in rows:
            total = bits[channel][fmt]
            total[0] += int(size) * 8
            total[1] += 1

    result = {}
    for channel, formats in bits.items():
        rates = {fmt: b / n / CHUNK_SECONDS for fmt, (b, n) in formats.items()}
        result[channel] = rungs_of(rates)
    return result


def rungs_of(rates):
    """(rung of each format, bitrate of each rung) from each format's bitrate."""
    rungs = []
    of = {}
    for fmt, rate in sorted(rates.items(), key=lambda item: item[1]):
        if not rungs or rate >= rungs[-1] * RUNG_STEP:
            rungs.append(rate)
        of[fmt] = len(rungs) - 1
    return of, rungs


class Viewer:
    """One viewer as our player: SWMA on the viewer's link, with probes before every up."""

    def __init__(self, at, rng):
        self.rng = rng
        # Sessions start at the lowest rung
        self.rung = 0
        self.started = at
        self.switched = -math.inf
        self.calm = at
        self.failures = 0
        self.probe_end = -math.inf
        self.passed = None
        self.link = 0.0
        self.samples = []
        self.signals = []

    def wait(self):
        return 0.0 if self.failures == 0 else BACKOFF[min(self.failures, len(BACKOFF)) - 1]

    def switch(self, rung, at):
        self.rung = rung
        self.switched = at
        self.calm = at
        self.passed = None

    def probe(self, at, target, link, rungs, cause, out):
        """Runs one probe for `target` at `at` over a link of `link` b/s."""
        need = math.ceil(rungs[target] / UP_MARGIN)
        verdict = "pass" if link >= need else "fail"
        if verdict == "fail" and self.rng.random() < WRONG_PASS:
            verdict = "pass"
        out.append((at, cause, verdict, need - rungs[self.rung]))

        self.probe_end = at + PROBE_JUDGED
        if verdict == "fail":
            self.failures += 1
            self.passed = None
            return

        self.failures = 0
        fresh = self.passed is not None and self.passed[0] == target and at - self.passed[1] < PASS_FRESH
        if not fresh:
            self.passed = (target, self.probe_end)
            return

        self.switch(target, self.probe_end)

    def signal(self, at, kind):
        """Records a signal and returns how many of its kind fell within SIGNAL_WINDOW."""
        self.signals = [s for s in self.signals if at - s[0] < SIGNAL_WINDOW]
        self.signals.append((at, kind))
        return sum(1 for _, k in self.signals if k == kind)

    def chunk(self, at, link, rungs, out):
        """Probes due before this chunk, on the link seen so far; then SWMA on the chunk's sample."""
        top = len(rungs) - 1
        while self.rung < top:
            due = max(self.calm + STUCK_AFTER, self.probe_end + self.wait())
            if due > at:
                break
            self.probe(due, self.rung + 1, self.link, rungs, "stuck", out)

        self.link = link
        self.samples = (self.samples + [link])[-WINDOW:]
        if len(self.samples) < WINDOW or at - self.started < STARTUP or at - self.switched < COOL_OFF:
            return

        estimate = sum(self.samples) / WINDOW
        current = rungs[self.rung]
        if estimate > current * UP:
            if self.signal(at, "high") < SIGNALS:
                return
            target = max((i for i in range(self.rung + 1, top + 1) if rungs[i] * UP <= estimate), default=None)
            if target is not None and at >= self.probe_end + self.wait():
                self.probe(at, target, link, rungs, "gate", out)
            return

        if estimate < current * DOWN:
            if self.signal(at, "low") < SIGNALS:
                return
            target = max((i for i in range(self.rung) if rungs[i] * DOWN <= estimate), default=None)
            if target is not None:
                self.switch(target, at)


def rows(path, kind):
    with open(path) as f:
        for row in csv.reader(f):
            yield int(row[0]) / 1e9, kind, row


def replay(day):
    """Replays the probe rules over every viewer of a day; writes the probes and the viewers."""
    tag = os.path.basename(os.path.normpath(day))
    ladder = ladders(os.path.join(day, f"video_size_{tag}.csv"))
    rng = random.Random(1)

    day_start = None
    sent = {}
    viewers = {}
    probes = {"low": [], "high": []}
    streams = {}
    events = heapq.merge(rows(os.path.join(day, "video_sent.sorted.csv"), 0),
                         rows(os.path.join(day, "video_acked.sorted.csv"), 1))
    for at, kind, row in events:
        key = (row[1], row[2], row[5])
        if kind == 0:
            sent[key] = (at, row[4], row[6], int(row[7]), int(row[13]) * 8)
            continue

        chunk = sent.pop(key, None)
        if chunk is None or chunk[1] not in ladder:
            continue
        sent_at, channel, fmt, size, rate = chunk
        of, rungs = ladder[channel]
        if fmt not in of:
            continue

        stream = (row[1], row[2])
        info = streams.setdefault(stream, [at, at, channel, 0, len(streams)])
        info[1] = at
        info[3] += size * 8
        if day_start is None:
            day_start = at
        # A stream already playing when the day's file starts isn't starting at the lowest rung
        if info[0] < day_start + CARRIED_OVER:
            continue
        low = size * 8 / max(at - sent_at, 1e-3)
        for name, link in (("low", low), ("high", max(rate, low))):
            viewer = viewers.get((stream, name))
            if viewer is None:
                viewer = viewers[(stream, name)] = Viewer(at, rng)
            out = []
            viewer.chunk(at, link, rungs, out)
            probes[name].extend((t, info[4], channel, cause, verdict, r) for t, cause, verdict, r in out)

    for name, found in probes.items():
        with open(os.path.join(day, f"probes_{name}.csv"), "w", newline="") as f:
            out = csv.writer(f)
            out.writerow(["start", "stream", "channel", "cause", "verdict", "rate_bps"])
            out.writerows(sorted(found))
    with open(os.path.join(day, "day.json"), "w") as f:
        json.dump({"streams": list(streams.values()),
                   "ladders": {c: rungs for c, (_, rungs) in ladder.items()}}, f)
    print(f"{len(streams)} streams; probes: low {len(probes['low'])}, high {len(probes['high'])}")


def running(starts, at_least=0.0):
    """The most probes running at once and the 99th percentile second, each held PROBE_SECONDS."""
    ends = []
    per_second = collections.Counter()
    for t in starts:
        while ends and ends[0] <= t:
            heapq.heappop(ends)
        heapq.heappush(ends, t + PROBE_SECONDS)
        per_second[int(t)] = max(per_second[int(t)], len(ends))
    if not per_second:
        return 0, 0
    # Every second of the span counts, idle ones too
    values = sorted(list(per_second.values()) + [0] * (int(starts[-1]) - int(starts[0]) + 1 - len(per_second)))
    return values[-1], values[int(len(values) * 0.99)]


def admit(requests, cap, total_rate=TOTAL_RATE, give_up=0.2):
    """Requests (start, rate) against the relay's limit; refused ones retry after RETRY_AFTER.

    Returns the share refused at least once and the 99th percentile delay to admission; past
    `give_up` refused, (None, None): the cap is too small, and its retries only pile up.
    """
    waiting = [(t, i, t, r) for i, (t, r) in enumerate(requests)]
    heapq.heapify(waiting)
    ends = []
    rate = 0.0
    refused = set()
    delays = []
    while waiting:
        t, i, asked, r = heapq.heappop(waiting)
        while ends and ends[0][0] <= t:
            rate -= heapq.heappop(ends)[1]
        if len(ends) >= cap or rate + r > total_rate:
            refused.add(i)
            if len(refused) > give_up * len(requests):
                return None, None
            heapq.heappush(waiting, (t + RETRY_AFTER, i, asked, r))
            continue
        heapq.heappush(ends, (t + PROBE_SECONDS, r))
        rate += r
        delays.append(t - asked)
    delays.sort()
    if not delays:
        return 0.0, 0.0
    return len(refused) / len(delays), delays[int(len(delays) * 0.99)]


def stack(probes, copies, aligned, seed=1):
    """`copies` days of the same audience on one clock: in step (aligned), or each shifted by up
    to SHIFT s, which keeps the day's cycle and its events but not their seconds."""
    rng = random.Random(seed)
    day_start = probes[0][0] if probes else 0.0
    out = []
    for copy in range(copies):
        shift = 0.0 if aligned or copy == 0 else rng.uniform(0, SHIFT)
        out.extend(((t - day_start + shift) % 86400, r) for t, r in probes)
    out.sort()
    return out


def object_cost(bits_per_second, objects_per_second):
    """Seconds of one core per second to deliver a stream (section 3.1's fit)."""
    if bits_per_second <= 0:
        return 0.0
    packets = math.ceil(bits_per_second / 8 / objects_per_second / PACKET_BYTES)
    return objects_per_second * (OBJECT_US + PACKET_US * packets) / 1e6


def load(day):
    with open(os.path.join(day, "day.json")) as f:
        info = json.load(f)
    streams = info["streams"]

    watch = sum(last - first + CHUNK_SECONDS for first, last, *_ in streams)
    media_bps = sum(s[3] for s in streams) / watch
    edges = sorted([(first, 1) for first, *_ in streams] + [(last + CHUNK_SECONDS, -1) for _, last, *_ in streams])
    now = 0
    at_once = []
    for _, step in edges:
        now += step
        at_once.append(now)
    viewers = watch / (edges[-1][0] - edges[0][0])
    print(f"Puffer day: {len(streams)} streams, {watch / 3600:.0f} watch hours, "
          f"{viewers:.0f} viewers at once on average ({max(at_once)} at most), "
          f"media {media_bps / 1e6:.2f} Mbps a viewer")
    print("ladders (Mbps):", {c: [round(r / 1e6, 2) for r in rungs] for c, rungs in info["ladders"].items()})

    media = object_cost(media_bps, MEDIA_OBJECTS)
    for name in ("low", "high"):
        with open(os.path.join(day, f"probes_{name}.csv")) as f:
            found = [(float(r["start"]), r["cause"], r["verdict"], float(r["rate_bps"])) for r in csv.DictReader(f)]
        causes = collections.Counter((c, v) for _, c, v, _ in found)
        rate = sum(r for *_, r in found) / max(len(found), 1)
        probe = sum(object_cost(r, PROBE_OBJECTS) for *_, r in found) * PROBE_SECONDS / watch
        print(f"\nlink {name}: {len(found)} probes, {len(found) / (watch / 3600):.2f} per watch hour, "
              f"mean rate {rate / 1e6:.2f} Mbps; {dict(sorted(causes.items()))}")
        print(f"  CPU a viewer on one core: media {media * 100:.4f} %, probes "
              f"{probe * PROBE_OVERHEAD[0] * 100:.5f}-{probe * PROBE_OVERHEAD[1] * 100:.5f} %; "
              f"probing's share {probe * PROBE_OVERHEAD[0] / (media + probe * PROBE_OVERHEAD[0]):.2%}"
              f"-{probe * PROBE_OVERHEAD[1] / (media + probe * PROBE_OVERHEAD[1]):.2%}")

        requests = [(t, r) for t, _, _, r in found]
        print("  viewers  stacking  running: max p99   probe CPU at max (cores)")
        for k in SCALES:
            for aligned in (False, True):
                starts = [t for t, _ in stack(requests, k, aligned)]
                most, p99 = running(starts)
                peak = most * object_cost(rate, PROBE_OBJECTS) * PROBE_OVERHEAD[1]
                print(f"  {viewers * k:7.0f}  {'in step' if aligned else 'shifted':8}  {most:12} {p99:3}   {peak:.3f}")

        print("  cap    viewers  stacking  refused once  p99 wait (s)")
        for cap in CAPS:
            worst = 0.0
            for k in SCALES:
                # Past a fifth refused, more viewers only refuse more
                if worst > 0.2:
                    break
                for aligned in (False, True):
                    share, wait = admit(stack(requests, k, aligned), cap)
                    stacking = "in step" if aligned else "shifted"
                    if share is None:
                        worst = 1.0
                        print(f"  {cap:4} {viewers * k:9.0f}  {stacking:8}  {'> 20 %':>11}       -")
                        continue
                    worst = max(worst, share)
                    print(f"  {cap:4} {viewers * k:9.0f}  {stacking:8}  {share:11.2%}  {wait:6.1f}")

        print("  cores  viewers one relay serves (media and probes, 75 % of each core)")
        per_viewer = media + probe * PROBE_OVERHEAD[1]
        for n in CORES:
            print(f"  {n:5}  {n * USABLE / (per_viewer * (1 + CORE_CONTENTION * (n - 1))):8.0f}")


def self_test():
    # Formats within 10 % share a rung
    of, rungs = rungs_of({"a": 1e6, "b": 1.05e6, "c": 2e6})
    assert of == {"a": 0, "b": 0, "c": 1} and rungs == [1e6, 2e6]

    # Stuck: a probe 10 s after the last switch, then the backoff after a fail
    rungs = [1e6, 2e6, 4e6]
    viewer = Viewer(0.0, random.Random(5))
    out = []
    for t in range(0, 40, 2):
        viewer.chunk(float(t), 1e6, rungs, out)
    assert [o[0] for o in out][:2] == [10.0, 16.5] and all(o[1] == "stuck" for o in out)
    assert out[0][3] == math.ceil(2e6 / UP_MARGIN) - 1e6

    # Gate: three high estimates after STARTUP, then two passes in a row for the highest rung that fits
    viewer = Viewer(0.0, random.Random(5))
    out = []
    for t in range(0, 10):
        viewer.chunk(float(t), 20e6, rungs, out)
    assert [(o[0], o[1], o[2]) for o in out] == [(7.0, "gate", "pass"), (9.0, "gate", "pass")]
    assert viewer.rung == 2 and viewer.switched == 10.5

    # Two in step: both run at once; under the cap nothing waits, over it some do
    assert running([0.0, 0.0, 5.0]) == (2, 2) and running([0.0, 0.5, 0.7] + [99.0]) == (3, 3)
    assert admit([(0.0, 1.0)] * 4, 4) == (0.0, 0.0)
    share, wait = admit([(0.0, 1.0)] * 8, 4, give_up=1.0)
    assert share == 0.5 and wait == 1.0
    assert admit([(0.0, 1.0)] * 8, 4) == (None, None)

    # Section 3.1's fit: 100 kbps at 30 objects/s is 17.5 us an object
    assert abs(object_cost(100e3, 30) - 30 * 17.5e-6) < 1e-12


if __name__ == "__main__":
    self_test()
    commands = {"replay": replay, "load": load}
    if len(sys.argv) != 3 or sys.argv[1] not in commands:
        sys.exit(__doc__.split("usage:\n")[1])
    commands[sys.argv[1]](sys.argv[2])
