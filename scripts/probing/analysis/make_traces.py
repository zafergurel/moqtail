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

"""Cut 120 s windows from recorded 3G and LTE traces into experiment.sh trace files.

Writes scripts/probing/traces/<name>.steps ("<second> <bit/s>" lines, then
"<seconds> end") and traces/index.csv (where each window came from).

  n3g-01..10  Norway HSDPA 3G (Riiser et al., MMSys 2013), two per mode
  g4g-01..10  Ghent 4G/LTE (van der Hooft et al., IEEE Comm. Letters 2016), rates / 7
  mm-01..06   Mahimahi's LTE traces (Netravali et al., ATC 2015), one per file

A window is kept when its mean is within the 0.5-8 Mbps ladder. The pick is seeded.

Usage: make_traces.py <download dir> <out dir>
"""

import os
import random
import sys

sys.path.insert(0, os.path.dirname(__file__))
from plot_traces import load  # noqa: E402

WINDOW = 120
STEP = 10  # seconds between candidate window starts
FLOOR = 100_000  # bit/s; set_bandwidth.sh reads 0 as no limit
GHENT_SCALE = 1 / 7  # Ghent's median 28.8 Mbps to about 4
LADDER_MBPS = (0.5, 8)
NORWAY_MODES = ("bus", "metro", "tram", "car", "train")


def windows(rates, scale):
    out = []
    for start in range(0, len(rates) - WINDOW + 1, STEP):
        w = [r * scale for r in rates[start:start + WINDOW]]
        if LADDER_MBPS[0] <= sum(w) / WINDOW <= LADDER_MBPS[1]:
            out.append((start, w))
    return out


def pick(rng, traces, keys, scale):
    """A random window of a random key that has one; None if none has."""
    keys = [k for k in keys if windows(traces[k], scale)]
    if not keys:
        return None
    key = rng.choice(keys)
    start, w = rng.choice(windows(traces[key], scale))
    return key, start, w


def main(src, out):
    rng = random.Random(1)
    sets = load(src)
    chosen = []

    norway = sets["Norway 3G"]
    for mode in NORWAY_MODES:
        keys = sorted(k for k in norway if k.split("/")[1].startswith(mode + "."))
        for _ in range(2):
            got = pick(rng, norway, keys, 1)
            keys.remove(got[0])
            chosen.append(("n3g", got, 1))

    ghent = sets["Ghent 4G"]
    keys = sorted(ghent)
    while sum(1 for c in chosen if c[0] == "g4g") < 10:
        got = pick(rng, ghent, keys, GHENT_SCALE)
        keys.remove(got[0])
        chosen.append(("g4g", got, GHENT_SCALE))

    mahimahi = sets["Mahimahi LTE"]
    for key in sorted(mahimahi):
        got = pick(rng, mahimahi, [key], 1)
        if got:
            chosen.append(("mm", got, 1))

    os.makedirs(out, exist_ok=True)
    counts = {}
    index = ["name,source,start_s,scale,mean_mbps,min_mbps,max_mbps"]
    for prefix, (key, start, w), scale in chosen:
        counts[prefix] = counts.get(prefix, 0) + 1
        name = f"{prefix}-{counts[prefix]:02d}"
        with open(f"{out}/{name}.steps", "w") as f:
            for t, mbps in enumerate(w):
                f.write(f"{t} {max(FLOOR, round(mbps * 1e6))}\n")
            f.write(f"{WINDOW} end\n")
        index.append(f"{name},{key},{start},{scale:.4f},{sum(w) / WINDOW:.2f},{min(w):.2f},{max(w):.2f}")
    with open(f"{out}/index.csv", "w") as f:
        f.write("\n".join(index) + "\n")
    print("\n".join(index))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
