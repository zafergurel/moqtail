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

"""Probing load from real viewers: probes added to Puffer's own ABR, where it missed an up-switch.

Puffer (puffer.stanford.edu) is a live TV service whose public logs hold every 2 s chunk of
every viewer: when it was sent, when the client acknowledged it, its rung, and the ABR algorithm
the viewer had. Puffer's ABRs are the baseline: each viewer plays what Puffer chose. Probing is
for one case they can't see: a viewer below a rung its network could carry. A viewer that sat
below the top rung for WINDOW s without a move is stalled, and there the replay adds our
player's probes (scripts/probing/player/controller.ts): two passes in a row move it up a rung,
above Puffer's choice, until Puffer catches up or the network can't hold it.

Two players bound the load:

- lower: probes only where every reading of the last WINDOW s carried the next rung over
  UP_MARGIN, so every probe passes; the fewest probes that still catch every missed up-switch;
- upper: probes wherever the viewer is stalled, as a player that can't see the network does; a
  probe passes on the reading at its time, and a fail waits 5, 10, 20, then 40 s.

The network reading is a chunk's size over its send-to-ack time: it includes a round trip, so
it reads slow, and a missed up-switch it finds is a real one.

`load` puts every viewer's probes on one clock, scales the audience, admits them against the
relay's limit, and prices media and probes with the A2 load test's constants
(dev/probing-abr-load-model.md, section 3).

usage:
  puffer_replay.py replay <day dir>   probes_lower.csv, probes_upper.csv and day.json, in <day dir>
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
BACKOFF = [5.0, 10.0, 20.0, 40.0]
UP_MARGIN = 0.9
PROBE_SECONDS = 1.0
# Judged once the relay ended it and nothing came for 0.5 s
PROBE_JUDGED = PROBE_SECONDS + 0.5
PASS_FRESH = 10.0
# One pass alone passed on a link without room in 8 of 600 sessions (verdict experiments, R1)
WRONG_PASS = 8 / 600
# The library's prober's default object rate; each object on its own stream (g1)
PROBE_OBJECTS = 50
# Below the top rung this long without a move: stalled (the player's STUCK_AFTER)
WINDOW = 10.0
MODES = ("lower", "upper")

# Puffer: 2.002 s chunks
CHUNK_SECONDS = 2.002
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
    """One viewer: Puffer's rung, and the rungs our probes add above it."""

    def __init__(self, at, mode, rng):
        self.mode = mode
        self.rng = rng
        self.rung = None
        # The rung our probes reached above Puffer's, while the network holds it
        self.earned = None
        self.earned_at = None
        # Each rung probes earned: (when, seconds held, why it ended: Puffer got there, or the network)
        self.gains = []
        self.moved = at
        self.failures = 0
        self.probe_end = -math.inf
        self.passed = None
        self.readings = collections.deque()
        self.last = at
        self.puffer = None
        # Seconds played above Puffer's rung
        self.above = 0.0

    def wait(self):
        return 0.0 if self.failures == 0 else BACKOFF[min(self.failures, len(BACKOFF)) - 1]

    def move(self, rung, at):
        self.rung = rung
        self.moved = at
        self.passed = None

    def chunk(self, at, puffer, link, rungs, out):
        """One acknowledged chunk: Puffer's rung for it and the network reading it gave."""
        # The time since the last chunk was played at the rungs chosen then
        if self.rung is not None and self.rung > self.puffer:
            self.above += at - self.last
        self.last = at
        self.puffer = puffer
        self.readings.append((at, link))
        while self.readings[0][0] < at - WINDOW:
            self.readings.popleft()

        # Puffer's moves are its own; a rung our probes earned holds until Puffer reaches it or the
        # network can't carry it
        if self.earned is not None and (puffer >= self.earned or link < rungs[self.earned]):
            ended = "puffer" if puffer >= self.earned else "network"
            self.gains.append((self.earned_at, at - self.earned_at, ended))
            self.earned = None
        rung = puffer if self.earned is None else self.earned
        if rung != self.rung:
            self.move(rung, at)

        if self.rung == len(rungs) - 1 or at - self.moved < WINDOW or at < self.probe_end + self.wait():
            return

        need = math.ceil(rungs[self.rung + 1] / UP_MARGIN)
        if self.mode == "lower" and any(reading < need for _, reading in self.readings):
            return
        self.probe(at, need, link, rungs, out)

    def probe(self, at, need, link, rungs, out):
        verdict = "pass" if link >= need else "fail"
        if verdict == "fail" and self.rng.random() < WRONG_PASS:
            verdict = "pass"
        out.append((at, verdict, need - rungs[self.rung]))

        self.probe_end = at + PROBE_JUDGED
        if verdict == "fail":
            self.failures += 1
            self.passed = None
            return

        self.failures = 0
        target = self.rung + 1
        if self.passed is None or self.passed[0] != target or at - self.passed[1] >= PASS_FRESH:
            self.passed = (target, self.probe_end)
            return

        self.earned = target
        self.earned_at = self.probe_end
        self.move(target, self.probe_end)


def abr_names(day):
    """Each experiment's ABR, from logs/expt_settings (only its ABR fields are read)."""
    names = {}
    with open(os.path.join(day, "logs", "expt_settings")) as f:
        for line in f:
            key, _, value = line.partition(" ")
            try:
                settings = json.loads(value)
            except ValueError:
                continue
            if "abr" in settings:
                names[key] = settings.get("abr_name") or settings["abr"]
    return names


def rows(path, kind):
    with open(path) as f:
        for row in csv.reader(f):
            yield int(row[0]) / 1e9, kind, row


def replay(day):
    """Replays every viewer of a day with each player; writes the probes and the viewers."""
    tag = os.path.basename(os.path.normpath(day))
    ladder = ladders(os.path.join(day, f"video_size_{tag}.csv"))
    names = abr_names(day)
    rng = random.Random(1)

    sent = {}
    viewers = {}
    probes = {mode: [] for mode in MODES}
    streams = {}
    events = heapq.merge(rows(os.path.join(day, "video_sent.sorted.csv"), 0),
                         rows(os.path.join(day, "video_acked.sorted.csv"), 1))
    for at, kind, row in events:
        key = (row[1], row[2], row[5])
        if kind == 0:
            sent[key] = (at, row[4], row[6], int(row[7]), row[3])
            continue

        chunk = sent.pop(key, None)
        if chunk is None or chunk[1] not in ladder:
            continue
        sent_at, channel, fmt, size, expt = chunk
        of, rungs = ladder[channel]
        if fmt not in of:
            continue

        stream = (row[1], row[2])
        info = streams.setdefault(stream, [at, at, channel, 0, len(streams), names.get(expt, expt), 0.0, 0.0])
        info[1] = at
        info[3] += size * 8
        link = size * 8 / max(at - sent_at, 1e-3)
        for i, mode in enumerate(MODES):
            viewer = viewers.get((stream, mode))
            if viewer is None:
                viewer = viewers[(stream, mode)] = Viewer(at, mode, rng)
            out = []
            viewer.chunk(at, of[fmt], link, rungs, out)
            info[6 + i] = viewer.above
            probes[mode].extend((t, info[4], channel, verdict, r) for t, verdict, r in out)

    gains = {mode: [] for mode in MODES}
    for (stream, mode), viewer in viewers.items():
        if viewer.earned is not None:
            viewer.gains.append((viewer.earned_at, viewer.last - viewer.earned_at, "stream end"))
        gains[mode].extend((streams[stream][4],) + gain for gain in viewer.gains)
    for mode, found in gains.items():
        with open(os.path.join(day, f"gains_{mode}.csv"), "w", newline="") as f:
            out = csv.writer(f)
            out.writerow(["stream", "start", "seconds", "ended"])
            out.writerows(sorted(found))

    for mode, found in probes.items():
        with open(os.path.join(day, f"probes_{mode}.csv"), "w", newline="") as f:
            out = csv.writer(f)
            out.writerow(["start", "stream", "channel", "verdict", "rate_bps"])
            out.writerows(sorted(found))
    with open(os.path.join(day, "day.json"), "w") as f:
        json.dump({"streams": list(streams.values()),
                   "ladders": {c: rungs for c, (_, rungs) in ladder.items()}}, f)
    print(f"{len(streams)} streams; probes: " + ", ".join(f"{m} {len(p)}" for m, p in probes.items()))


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
    abr_watch = collections.Counter()
    for first, last, _, _, _, abr, *_ in streams:
        abr_watch[abr] += last - first + CHUNK_SECONDS
    for i, mode in enumerate(MODES):
        with open(os.path.join(day, f"probes_{mode}.csv")) as f:
            found = [(float(r["start"]), int(r["stream"]), r["verdict"], float(r["rate_bps"])) for r in csv.DictReader(f)]
        verdicts = collections.Counter(v for _, _, v, _ in found)
        rate = sum(r for *_, r in found) / max(len(found), 1)
        probe = sum(object_cost(r, PROBE_OBJECTS) for *_, r in found) * PROBE_SECONDS / watch
        above = sum(stream[6 + i] for stream in streams)
        print(f"\n{mode}: {len(found)} probes, {len(found) / (watch / 3600):.2f} per watch hour, "
              f"mean rate {rate / 1e6:.2f} Mbps; {dict(verdicts)}; streams with a probe "
              f"{len({s for _, s, _, _ in found})}; above Puffer's rung {above / 3600:.0f} h "
              f"({above / watch:.1%} of watch time)")
        with open(os.path.join(day, f"gains_{mode}.csv")) as f:
            gains = [(float(r["seconds"]), r["ended"]) for r in csv.DictReader(f)]
        held = sorted(g for g, _ in gains)
        if held:
            print(f"  rungs gained: {len(held)}, held median {held[len(held) // 2]:.1f} s, "
                  f"90 % {held[int(len(held) * 0.9)]:.1f} s; ended by {dict(collections.Counter(e for _, e in gains))}")
        abr_of = {stream[4]: stream[5] for stream in streams}
        per_abr = collections.Counter(abr_of[s] for _, s, _, _ in found)
        above_abr = collections.Counter()
        for stream in streams:
            above_abr[stream[5]] += stream[6 + i]
        print("  ABR                    watch h  probes/h  above Puffer")
        for abr, seconds in abr_watch.most_common():
            print(f"  {abr:22} {seconds / 3600:7.0f}  {per_abr[abr] / (seconds / 3600):8.2f}  {above_abr[abr] / seconds:11.1%}")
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

    rungs = [1e6, 2e6, 4e6]

    # Upper: stalled 10 s below the top, it probes; on a link that can't carry rung 2, the backoff grows
    viewer = Viewer(0.0, "upper", random.Random(5))
    out = []
    for t in range(0, 40, 2):
        viewer.chunk(float(t), 0, 1e6, rungs, out)
    assert [o[0] for o in out][:2] == [10.0, 18.0] and out[0][2] == math.ceil(2e6 / UP_MARGIN) - 1e6

    # Lower: the same viewer never probes; on a link that carries rung 2, two passes put it a rung
    # above Puffer, until the link can't hold it
    viewer = Viewer(0.0, "lower", random.Random(5))
    out = []
    for t in range(0, 40, 2):
        viewer.chunk(float(t), 0, 1e6, rungs, out)
    assert out == []
    viewer = Viewer(0.0, "lower", random.Random(5))
    for t in range(0, 16, 2):
        viewer.chunk(float(t), 0, 3e6, rungs, out)
    assert [o[0] for o in out] == [10.0, 12.0] and viewer.rung == 1 and viewer.moved == 13.5
    viewer.chunk(16.0, 0, 1.5e6, rungs, out)
    assert viewer.rung == 0 and viewer.above == 4.0 and viewer.gains == [(13.5, 2.5, "network")]

    # Puffer's own down is followed too, when no probe earned the rung
    viewer = Viewer(0.0, "lower", random.Random(5))
    viewer.chunk(0.0, 2, 9e6, rungs, out)
    viewer.chunk(2.0, 1, 9e6, rungs, out)
    assert viewer.rung == 1 and viewer.above == 0.0

    # Puffer's own up is followed, with no probe
    viewer = Viewer(0.0, "upper", random.Random(5))
    out = []
    viewer.chunk(0.0, 0, 9e6, rungs, out)
    viewer.chunk(2.0, 2, 9e6, rungs, out)
    assert viewer.rung == 2 and out == []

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
