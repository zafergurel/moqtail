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

"""Probe peaks for viewers an event put in step (dev/probing-abr-load-model.md, section 5.1).

timers: N viewers knocked down at t = 0, every probe failing afterwards. Each waits the
player's STUCK_AFTER, probes, is judged JUDGE s after the start, then waits its backoff. Prints
the most probes running at once, with the waits jittered or the first one spread.

retry: N probe requests at once against the relay's limit of C, each held 1 s. A refused one
retries after a fixed 1 s, or after 1 s plus a random share of the time the queue needs.

usage: probe_peaks.py timers|retry
"""

import heapq
import random
import sys

# The player's timers (scripts/probing/player/controller.ts)
STUCK_AFTER = 10
BACKOFF = [5, 10, 20, 40]
PROBE_S = 1.0
JUDGE = 2.5
HORIZON = 300


def probe_starts(n, first_wait, jitter, seed=1):
    """Start times of every viewer's probes; first_wait(rnd) draws a viewer's first wait."""
    rnd = random.Random(seed)
    starts = []
    for _ in range(n):
        t = first_wait(rnd)
        fails = 0
        while t < HORIZON:
            starts.append(t)
            fails += 1
            t += JUDGE + BACKOFF[min(fails, len(BACKOFF)) - 1] * rnd.uniform(1 - jitter, 1 + jitter)
    return sorted(starts)


def most_at_once(starts, since=0.0):
    """The most probes running at once, each held PROBE_S, among those started from `since`."""
    starts = [t for t in starts if t >= since]
    best = 0
    first = 0
    for i, t in enumerate(starts):
        while starts[first] <= t - PROBE_S:
            first += 1
        best = max(best, i - first + 1)
    return best


def retries(n, limit, spread, seed=1):
    """Refusals and when the last request is admitted, for n requests arriving at t = 0."""
    rnd = random.Random(seed)
    waiting = [(0.0, i) for i in range(n)]
    heapq.heapify(waiting)
    running = []
    refusals = 0
    t = 0.0
    while waiting:
        t, i = heapq.heappop(waiting)
        while running and running[0] <= t:
            heapq.heappop(running)

        if len(running) < limit:
            heapq.heappush(running, t + PROBE_S)
            continue

        refusals += 1
        wait = 1.0
        if spread:
            wait += rnd.uniform(0, (len(waiting) + 1) / limit)
        heapq.heappush(waiting, (t + wait, i))
    return refusals, t


def timers_main():
    for n in (500, 2000):
        for jitter in (0, 0.1, 0.25, 0.5):
            starts = probe_starts(n, lambda rnd, j=jitter: STUCK_AFTER * rnd.uniform(1 - j, 1 + j), jitter)
            print(f"{n} viewers, waits ±{jitter * 100:.0f} %: first round {most_at_once(starts):5}, "
                  f"after 120 s {most_at_once(starts, 120):5}")
        for spread in (20, 40):
            starts = probe_starts(n, lambda rnd, s=spread: STUCK_AFTER + rnd.uniform(0, s), 0.25)
            print(f"{n} viewers, first probe in {STUCK_AFTER}-{STUCK_AFTER + spread} s, ±25 % after: "
                  f"{most_at_once(starts):5}")


def retry_main():
    for n in (500, 2000):
        for spread in (False, True):
            refused, last = retries(n, 64, spread)
            print(f"{n} viewers, limit 64, retry {'spread' if spread else 'fixed 1 s'}: "
                  f"{refused} refusals, last admitted at {last:.1f} s")


def self_test():
    # Fixed timers never break a group up; jitter does
    fixed = probe_starts(100, lambda rnd: STUCK_AFTER, 0)
    assert most_at_once(fixed) == 100 and most_at_once(fixed, 120) == 100
    jittered = probe_starts(100, lambda rnd: STUCK_AFTER * rnd.uniform(0.75, 1.25), 0.25)
    assert most_at_once(jittered, 120) < 50

    # Under the limit nothing is refused; over it, a spread retry refuses less
    assert retries(64, 64, False) == (0, 0.0)
    assert retries(500, 64, True)[0] < retries(500, 64, False)[0]


if __name__ == "__main__":
    self_test()
    commands = {"timers": timers_main, "retry": retry_main}
    if len(sys.argv) != 2 or sys.argv[1] not in commands:
        sys.exit(__doc__.split("usage: ")[1])
    commands[sys.argv[1]]()
