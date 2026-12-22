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

"""Compare the scripted link traces A-D with recorded 3G and LTE traces.

Reads the Norway HSDPA 3G logs, the Ghent 4G/LTE logs and Mahimahi's LTE
traces from <dir>, turns each into one rate per second, prints per-set stats
and writes traces-examples.png and traces-cdf.png into <dir>.

Usage: plot_traces.py <dir>   (dir holds norway3g/, ghent4g/, mahimahi/)
"""

import glob
import os
import sys

import matplotlib.pyplot as plt
import numpy as np

LADDER = [0.5, 1, 2, 4, 8]  # Mbps, the study's renditions
WINDOW = 120  # seconds shown per example, as long as a trace cell
SKIP = 60  # seconds skipped at the start of a recording

# experiment.sh native_trace_steps, at their default references.
SCRIPTED = {
    "A": [(0, 2.0), (40, 5.0), (60, 1.2), (80, 2.0), (100, None)],
    "B": [(0, 8.0), (25, 4.0), (50, 7.0), (75, 2.0), (100, 4.0), (125, None)],
    "C": [s for t in range(0, 118, 13) for s in ((t, 4.72), (t + 9, 2.36))] + [(130, None)],
    "D": [(0, 3.8), (120, None)],
}

COLORS = {"Scripted A-D": "#257de0", "Norway 3G": "#f47230", "Ghent 4G": "#00b894", "Mahimahi LTE": "#6a4ce2"}
INK, INK2, GRID = "#191919", "#666666", "#e5e5e5"


def steps_to_seconds(steps):
    out = []
    for (t, rate), (t_next, _) in zip(steps, steps[1:]):
        out += [rate] * (t_next - t)
    return np.array(out)


def byte_log(path):
    """Norway and Ghent logs: columns 5 and 6 are bytes and the ms they took."""
    rates = []
    for line in open(path):
        cols = line.split()
        if len(cols) < 6 or int(cols[5]) < 500:  # Ghent's first line covers a few ms
            continue
        rates.append(int(cols[4]) * 8 / int(cols[5]) / 1000)  # Mbps
    return np.array(rates)


def mahimahi(path):
    """One line per 1500-byte delivery opportunity, in ms."""
    ms = np.loadtxt(path, dtype=np.int64)
    per_s = np.bincount(ms // 1000)
    return per_s * 1500 * 8 / 1e6


def load(root):
    sets = {"Scripted A-D": {k: steps_to_seconds(v) for k, v in SCRIPTED.items()}}
    sets["Norway 3G"] = {
        os.path.relpath(p, root): byte_log(p) for p in sorted(glob.glob(f"{root}/norway3g/*/*.log"))
    }
    sets["Ghent 4G"] = {
        os.path.basename(p): byte_log(p) for p in sorted(glob.glob(f"{root}/ghent4g/report_*.log"))
    }
    sets["Mahimahi LTE"] = {
        os.path.basename(p): mahimahi(p) for p in sorted(glob.glob(f"{root}/mahimahi/*.down"))
    }
    return sets


def stats(traces):
    allr = np.concatenate(list(traces.values()))
    change = np.concatenate([np.abs(np.diff(r)) / np.maximum(r[:-1], 0.1) for r in traces.values()])
    return {
        "traces": len(traces),
        "hours": len(allr) / 3600,
        "median": np.median(allr),
        "p10": np.percentile(allr, 10),
        "p90": np.percentile(allr, 90),
        "below_1": np.mean(allr < 1) * 100,
        "change": np.median(change) * 100,
    }


def example(name, traces):
    """The trace whose median rate is the set's median, so the pick is typical."""
    if name == "Scripted A-D":
        return list(traces.items())
    long = {k: v for k, v in traces.items() if len(v) >= SKIP + WINDOW}
    order = sorted(long, key=lambda k: np.median(long[k]))
    picks = list(dict.fromkeys(order[int(q * (len(order) - 1))] for q in (0.25, 0.5, 0.75, 1.0)))
    picks += [k for k in order if k not in picks][: 4 - len(picks)]
    return [(k, long[k][SKIP:SKIP + WINDOW]) for k in picks]


def short(label):
    """norway3g/bus.ljansbakken-oslo/report...log -> bus.ljansbakken-oslo; report_bus_0004.log -> bus_0004."""
    if label.startswith("norway3g/"):
        return label.split("/")[1]
    return label.replace("report_", "").replace(".log", "").replace(".down", "")


def style(ax):
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(INK2)
    ax.tick_params(colors=INK2, labelsize=8)
    ax.grid(axis="y", color=GRID, linewidth=0.6)
    ax.set_axisbelow(True)


def plot_examples(sets, out):
    fig, axes = plt.subplots(4, 4, figsize=(13, 9), sharex=True)
    for row, (name, traces) in zip(axes, sets.items()):
        picks = example(name, traces)
        top = max(10, np.ceil(max(r.max() for _, r in picks) / 5) * 5)
        for ax, (label, r) in zip(row, picks):
            style(ax)
            for rung in LADDER:
                ax.axhline(rung, color="#b0b0b0", linewidth=0.6, linestyle=(0, (2, 2)))
            ax.step(np.arange(len(r)), r, where="post", color=COLORS[name], linewidth=1.6)
            ax.set_ylim(0, top)
            ax.set_xlim(0, WINDOW + 10)
            ax.set_title(short(label), fontsize=8, color=INK2, loc="left")
        row[0].set_ylabel(f"{name}\nMbps", color=INK, fontsize=9)
    for ax in axes[-1]:
        ax.set_xlabel("seconds", color=INK2, fontsize=8)
    fig.suptitle(
        "Scripted traces A-D vs recorded 3G and LTE traces (dashed: the 0.5-8 Mbps ladder)",
        color=INK, fontsize=11, x=0.01, ha="left",
    )
    fig.tight_layout()
    fig.savefig(out, dpi=150)


def plot_cdf(sets, out):
    fig, (left, right) = plt.subplots(1, 2, figsize=(11, 4))
    for name, traces in sets.items():
        allr = np.sort(np.concatenate(list(traces.values())))
        change = np.sort(np.concatenate(
            [np.abs(np.diff(r)) / np.maximum(r[:-1], 0.1) * 100 for r in traces.values()]
        ))
        left.plot(allr, np.linspace(0, 1, len(allr)), color=COLORS[name], linewidth=2, label=name)
        right.plot(change, np.linspace(0, 1, len(change)), color=COLORS[name], linewidth=2, label=name)
    for rung in LADDER:
        left.axvline(rung, color="#b0b0b0", linewidth=0.6, linestyle=(0, (2, 2)))
    left.set_xscale("log")
    left.set_xlim(0.05, 100)
    left.set_xlabel("rate in one second (Mbps, log)", color=INK2, fontsize=9)
    right.set_xlim(0, 100)
    right.set_xlabel("change from the previous second (%)", color=INK2, fontsize=9)
    for ax in (left, right):
        style(ax)
        ax.set_ylabel("share of seconds", color=INK2, fontsize=9)
    left.legend(frameon=False, fontsize=8, loc="upper left")
    fig.tight_layout()
    fig.savefig(out, dpi=150)


def main(root):
    sets = load(root)
    print(f"{'set':14} {'n':>3} {'hours':>5} {'p10':>5} {'median':>6} {'p90':>5} {'<1Mbps':>6} {'1s change':>9}")
    for name, traces in sets.items():
        s = stats(traces)
        print(
            f"{name:14} {s['traces']:>3} {s['hours']:>5.1f} {s['p10']:>5.2f} {s['median']:>6.2f} "
            f"{s['p90']:>5.2f} {s['below_1']:>5.0f}% {s['change']:>8.0f}%"
        )
    plot_examples(sets, f"{root}/traces-examples.png")
    plot_cdf(sets, f"{root}/traces-cdf.png")


if __name__ == "__main__":
    assert len(steps_to_seconds(SCRIPTED["A"])) == 100
    main(sys.argv[1])
