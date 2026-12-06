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

"""Builds the Puffer results deck (deck.html); print it to PDF with Chrome.

Numbers come from `puffer_replay.py replay` and `load` on 2026-11-29
(dev/probing-abr-load-model.md, section 9).
"""

import os

HERE = os.path.dirname(os.path.abspath(__file__))

# Per hour from 11:00 UTC: viewers watching on average; probes started, lower and upper bound
VIEWERS = [126.1, 131.9, 151.1, 227.6, 370.8, 475.8, 490.0, 490.0, 489.9, 489.8, 489.6, 489.9, 490.0, 486.0, 486.2,
           478.9, 482.6, 371.1, 204.0, 149.0, 103.4, 81.5, 72.0, 67.1]
PROBES_LOWER = [147, 92, 17, 135, 184, 673, 231, 471, 471, 239, 379, 393, 346, 478, 409, 457, 728, 421, 532, 310, 188,
                63, 54, 141]

# Probes running at once, by audience (lower bound): (viewers, spread out: most, in step: most)
AT_ONCE = [(329, 17, 17), (658, 24, 34), (1645, 24, 85), (3289, 32, 170), (6579, 42, 340)]

BLUE = "#2a78d6"
ORANGE = "#eb6834"
INK = "#0b0b0b"
INK2 = "#52514e"
GRID = "#e4e3df"


def bars(values, width, height, color, label_every=3, ymax=None, unit=""):
    """A single-series bar chart, hours on x."""
    left, bottom, top = 44, 26, 10
    plot_w = width - left - 8
    plot_h = height - bottom - top
    ymax = ymax or max(values)
    step = plot_w / len(values)
    out = [f'<svg viewBox="0 0 {width} {height}" width="{width}" height="{height}">']
    for frac in (0, 0.5, 1):
        y = top + plot_h * (1 - frac)
        out.append(f'<line x1="{left}" x2="{width - 8}" y1="{y}" y2="{y}" stroke="{GRID}" stroke-width="1"/>')
        out.append(f'<text x="{left - 6}" y="{y + 4}" text-anchor="end" font-size="12" fill="{INK2}">'
                   f'{ymax * frac:,.0f}{unit}</text>')
    for i, v in enumerate(values):
        h = plot_h * v / ymax
        x = left + i * step + 1
        out.append(f'<rect x="{x:.1f}" y="{top + plot_h - h:.1f}" width="{step - 2:.1f}" height="{h:.1f}" '
                   f'rx="2" fill="{color}"/>')
        if i % label_every == 0:
            hour = (11 + i) % 24
            out.append(f'<text x="{x + (step - 2) / 2:.1f}" y="{height - 8}" text-anchor="middle" '
                       f'font-size="12" fill="{INK2}">{hour:02d}:00</text>')
    out.append("</svg>")
    return "".join(out)


def at_once_chart(width=560, height=300):
    """Probes at once against audience size: spread out and in step, with the limit of 64."""
    left, bottom, top, right = 50, 40, 14, 90
    plot_w = width - left - right
    plot_h = height - bottom - top
    xs = [v for v, _, _ in AT_ONCE]
    xmax, ymax = 7000, 400

    def px(v):
        return left + plot_w * v / xmax

    def py(v):
        return top + plot_h * (1 - v / ymax)

    out = [f'<svg viewBox="0 0 {width} {height}" width="{width}" height="{height}">']
    for y in (0, 100, 200, 300, 400):
        out.append(f'<line x1="{left}" x2="{left + plot_w}" y1="{py(y)}" y2="{py(y)}" stroke="{GRID}"/>')
        out.append(f'<text x="{left - 6}" y="{py(y) + 4}" text-anchor="end" font-size="12" fill="{INK2}">{y}</text>')
    for x in (0, 2000, 4000, 6000):
        out.append(f'<text x="{px(x)}" y="{height - 18}" text-anchor="middle" font-size="12" fill="{INK2}">{x:,}</text>')
    out.append(f'<text x="{left + plot_w / 2}" y="{height - 2}" text-anchor="middle" font-size="12" '
               f'fill="{INK2}">viewers watching (average)</text>')
    # The relay's default limit
    out.append(f'<line x1="{left}" x2="{left + plot_w}" y1="{py(64)}" y2="{py(64)}" stroke="{INK2}" '
               f'stroke-width="1.5" stroke-dasharray="5 4"/>')
    out.append(f'<text x="{left + plot_w + 6}" y="{py(64) + 4}" font-size="12" fill="{INK2}">limit 64</text>')
    for idx, color, name in ((2, ORANGE, "in step"), (1, BLUE, "spread out")):
        pts = " ".join(f"{px(v[0]):.1f},{py(v[idx]):.1f}" for v in AT_ONCE)
        out.append(f'<polyline points="{pts}" fill="none" stroke="{color}" stroke-width="2"/>')
        for v in AT_ONCE:
            out.append(f'<circle cx="{px(v[0]):.1f}" cy="{py(v[idx]):.1f}" r="4.5" fill="{color}" '
                       f'stroke="#fcfcfb" stroke-width="2"/>')
        last = AT_ONCE[-1]
        out.append(f'<text x="{px(last[0]) + 8:.1f}" y="{py(last[idx]) + 4:.1f}" font-size="13" '
                   f'fill="{INK}">{name}</text>')
    out.append("</svg>")
    return "".join(out)


# Each channel's ladder on the day, from video_size: (Mbps, format) per rung; format is
# resolution-CRF (lower CRF, higher quality)
LADDERS = {
    "abc": [(0.18, "426x240-26"), (0.34, "640x360-26"), (0.44, "640x360-24"), (0.50, "854x480-26"), (0.66, "854x480-24"),
            (0.87, "854x480-22"), (1.11, "1280x720-26"), (1.53, "1280x720-24"), (2.14, "1280x720-22"), (2.98, "1280x720-20")],
    "cbs": [(0.20, "426x240-26"), (0.47, "640x360-24"), (0.55, "854x480-26"), (0.72, "854x480-24"), (1.02, "1280x720-26"),
            (1.35, "1280x720-24"), (1.82, "1280x720-22"), (2.52, "1280x720-20"), (2.95, "1920x1080-24"), (4.11, "1920x1080-22")],
    "fox": [(0.23, "426x240-26"), (0.42, "640x360-26"), (0.54, "640x360-24"), (0.63, "854x480-26"), (0.82, "854x480-24"),
            (1.09, "854x480-22"), (1.39, "1280x720-26"), (1.86, "1280x720-24"), (2.51, "1280x720-22"), (3.38, "1280x720-20")],
    "kpyx": [(0.16, "426x240-26"), (0.39, "640x360-24"), (0.46, "854x480-26"), (0.60, "854x480-24"), (0.87, "1280x720-26"),
             (1.16, "1280x720-24"), (1.62, "1280x720-22"), (2.33, "1280x720-20"), (2.85, "1920x1080-24"), (4.15, "1920x1080-22")],
    "kron": [(0.20, "426x240-26"), (0.37, "640x360-26"), (0.50, "640x360-24"), (0.57, "854x480-26"), (0.76, "854x480-24"),
             (1.03, "854x480-22"), (1.36, "1280x720-26"), (1.87, "1280x720-24"), (2.58, "1280x720-22"), (3.53, "1280x720-20")],
    "nbc": [(0.21, "426x240-26"), (0.50, "640x360-24"), (0.60, "854x480-26"), (0.79, "854x480-24"), (1.15, "1280x720-26"),
            (1.55, "1280x720-24"), (2.15, "1280x720-22"), (3.04, "1280x720-20"), (3.67, "1920x1080-24"), (5.09, "1920x1080-22")],
    "pbs": [(0.15, "426x240-26"), (0.37, "640x360-24"), (0.44, "854x480-26"), (0.58, "854x480-24"), (0.86, "1280x720-26"),
            (1.18, "1280x720-24"), (1.65, "1280x720-22"), (2.37, "1280x720-20"), (2.96, "1920x1080-24"), (4.11, "1920x1080-22")],
}


def label(fmt):
    """'1280x720-20' as '720p, CRF 20'."""
    size, crf = fmt.split("-")
    return f"{size.split('x')[1]}p, CRF {crf}"


def ladder_table():
    head = "".join(f"<th>{c.upper()}</th>" for c in LADDERS)
    rows = []
    for i in range(10):
        cells = "".join(f"<td>{LADDERS[c][i][0]:.2f}</td>" for c in LADDERS)
        rows.append(f"<tr><td><b>{i + 1}</b></td><td>{label(LADDERS['abc'][i][1])}</td>{cells}</tr>")
    return (f'<table class="grid nums center small"><tr><th>Rung</th><th>ABC format</th>{head}</tr>'
            + "".join(rows) + "</table>")


# Stream 4292 (PBS, Fugu as published, puffer_ttp_20190202), 140 s around its missed up-switch:
# per chunk (seconds, Puffer's rung, ours, the highest rung the network carried over UP_MARGIN);
# our probes (seconds, verdict)
EXAMPLE_PATH = [[0.4, 5, 5, 7], [1.8, 4, 4, 7], [3.9, 5, 5, 7], [5.8, 5, 5, 7], [8.0, 6, 6, 7], [10.1, 6, 6, 7], [12.3, 6, 6, 7], [14.5, 6, 6, 7], [16.4, 6, 6, 7], [18.1, 6, 6, 7], [18.6, 2, 2, 7], [21.0, 5, 5, 7], [23.8, 6, 6, 7], [24.4, 2, 2, 7], [26.4, 5, 5, 7], [28.5, 6, 6, 7], [29.9, 5, 5, 7], [30.9, 4, 4, 7], [32.3, 4, 4, 7], [34.5, 5, 5, 8], [36.4, 5, 5, 8], [38.8, 6, 6, 8], [41.5, 7, 7, 8], [44.2, 7, 7, 7], [46.7, 7, 7, 8], [48.6, 7, 7, 8], [51.4, 7, 7, 8], [54.0, 7, 7, 9], [56.2, 7, 7, 9], [58.5, 7, 8, 8], [60.9, 7, 8, 8], [62.9, 7, 8, 9], [65.5, 7, 8, 9], [67.5, 7, 8, 8], [69.4, 7, 8, 8], [71.2, 7, 8, 8], [73.0, 7, 8, 8], [74.8, 7, 8, 8], [77.1, 7, 8, 8], [79.2, 7, 8, 9], [81.0, 7, 8, 9], [82.8, 7, 8, 7], [84.5, 7, 8, 8], [86.3, 7, 8, 9], [87.8, 7, 8, 8], [89.6, 7, 8, 8], [91.7, 7, 8, 8], [94.3, 7, 8, 8], [96.6, 7, 8, 9], [98.2, 7, 8, 9], [99.7, 7, 8, 9], [101.4, 7, 8, 9], [104.0, 7, 8, 9], [105.4, 9, 9, 10], [107.9, 9, 9, 8], [110.0, 9, 9, 9], [111.5, 9, 9, 10], [113.9, 9, 9, 9], [117.1, 9, 9, 9], [119.4, 9, 9, 9], [121.6, 8, 8, 8], [125.0, 9, 9, 8], [126.9, 7, 7, 8], [128.7, 7, 7, 8], [131.1, 8, 8, 8], [131.4, 5, 5, 7], [133.0, 6, 6, 8], [134.4, 5, 5, 8], [135.9, 7, 7, 8], [138.9, 9, 9, 7]]
EXAMPLE_PROBES = [[18.1, "pass"], [56.2, "pass"], [58.5, "pass"]]


def example_chart(width=680, height=410):
    """The example viewer's rung over time: the network, Puffer's choice and ours; probes underneath."""
    left, right, top, bottom = 150, 16, 10, 112
    plot_w = width - left - right
    plot_h = height - top - bottom
    # The stretch around the missed up-switch
    tmin, tmax = 30, 125
    path = [row for i, row in enumerate(EXAMPLE_PATH)
            if tmin <= row[0] <= tmax or (i + 1 < len(EXAMPLE_PATH) and EXAMPLE_PATH[i + 1][0] > tmin > row[0])]

    def px(t):
        return left + plot_w * (max(t, tmin) - tmin) / (tmax - tmin)

    def py(rung):
        return top + plot_h * (10 - rung) / 9

    def steps(index, offset):
        pts = []
        for i, row in enumerate(path):
            end = path[i + 1][0] if i + 1 < len(path) else tmax
            pts += [f"{px(row[0]):.1f},{py(row[index]) + offset:.1f}", f"{px(end):.1f},{py(row[index]) + offset:.1f}"]
        return " ".join(pts)

    out = [f'<svg viewBox="0 0 {width} {height}" width="{width}" height="{height}">']
    for rung in range(1, 11):
        mbps, fmt = LADDERS["pbs"][rung - 1]
        out.append(f'<line x1="{left}" x2="{left + plot_w}" y1="{py(rung)}" y2="{py(rung)}" stroke="{GRID}"/>')
        out.append(f'<text x="{left - 8}" y="{py(rung) + 4}" text-anchor="end" font-size="12" fill="{INK2}">'
                   f'{rung} · {fmt.split("-")[0].split("x")[1]}p · {mbps:.2f} Mbps</text>')
    out.append(f'<polyline points="{steps(1, 3)}" fill="none" stroke="{ORANGE}" stroke-width="2.5"/>')
    out.append(f'<polyline points="{steps(2, -1)}" fill="none" stroke="{BLUE}" stroke-width="2.5"/>')
    for row in path[1:]:
        out.append(f'<circle cx="{px(row[0]):.1f}" cy="{py(row[3]) - 6:.1f}" r="2.6" fill="#fcfcfb" stroke="{INK2}" stroke-width="1"/>')

    lane = top + plot_h + 26
    out.append(f'<text x="{left - 8}" y="{lane + 4}" text-anchor="end" font-size="12" fill="{INK2}">our probes</text>')
    for t, verdict in EXAMPLE_PROBES:
        if t < tmin:
            continue
        if verdict == "pass":
            out.append(f'<circle cx="{px(t):.1f}" cy="{lane}" r="4.5" fill="{BLUE}" stroke="#fcfcfb" stroke-width="1.5"/>')
        else:
            out.append(f'<path d="M{px(t) - 5:.1f},{lane - 5} l10,10 m0,-10 l-10,10" stroke="{INK}" stroke-width="2"/>')
    for t in (30, 50, 70, 90, 110):
        out.append(f'<text x="{px(t):.1f}" y="{lane + 28}" text-anchor="middle" font-size="12" fill="{INK2}">{t} s</text>')
    legend = lane + 50
    out.append(f'<line x1="{left}" x2="{left + 18}" y1="{legend - 4}" y2="{legend - 4}" stroke="{ORANGE}" stroke-width="2.5"/>'
               f'<text x="{left + 24}" y="{legend}" font-size="12" fill="{INK}">Puffer\'s ABR (recorded)</text>')
    out.append(f'<line x1="{left + 170}" x2="{left + 188}" y1="{legend - 4}" y2="{legend - 4}" stroke="{BLUE}" stroke-width="2.5"/>'
               f'<text x="{left + 194}" y="{legend}" font-size="12" fill="{INK}">with our probes (replayed)</text>')
    legend += 20
    out.append(f'<circle cx="{left + 6}" cy="{legend - 4}" r="2.6" fill="#fcfcfb" stroke="{INK2}" stroke-width="1"/>'
               f'<text x="{left + 16}" y="{legend}" font-size="12" fill="{INK}">highest rung the network could carry</text>')
    out.append(f'<circle cx="{left + 270}" cy="{legend - 4}" r="4.5" fill="{BLUE}"/>'
               f'<text x="{left + 280}" y="{legend}" font-size="12" fill="{INK}">passing probe</text>')
    out.append("</svg>")
    return "".join(out)


def slide(title, body, note=""):
    foot = f'<div class="note">{note}</div>' if note else ""
    return f'<section class="slide"><h2>{title}</h2><div class="body">{body}</div>{foot}</section>'


def build():
    per_viewer = [p / v for v, p in zip(VIEWERS, PROBES_LOWER)]
    slides = []

    slides.append('''<section class="slide title">
<h1>How much load does probing put on a relay?</h1>
<p class="sub">Answered with one day of real viewers from Stanford's Puffer</p>
<p class="meta">MOQtail probe tracks study, part 2 · December 2026</p>
</section>''')

    slides.append(slide("The short answer", '''
<ul class="big">
<li>Even good ABR algorithms <b>miss up-switches</b>: on a real day, viewers sat below a rung their network could carry <b>2,487 times</b>.</li>
<li>Probing catches them with about <b>1–1.5 probes per hour</b> watched: <b>0.01–0.02 %</b> of the relay's CPU.</li>
<li>Probes running at once stay small: at most <b>17</b> among 329 viewers. The relay's limit of 64 refuses almost none: 0.09 % at 1,645 viewers, even fully in step.</li>
<li>The better the ABR, the less probing it needs. But even the best ones in the data needed some.</li>
</ul>'''))

    slides.append(slide("What a probe is", '''
<div class="two">
<div>
<p>A video player watches at one quality (a <b>rung</b> of the bitrate ladder). Its <b>ABR</b> algorithm decides when to move up or down.</p>
<p>Before moving up, the ABR wants to know the network can carry the next rung. If it can't tell, it stays put, maybe longer than it needs to.</p>
<p>A <b>probe</b> asks the relay for 1 second of extra traffic at the next rung's rate. If it arrives in time, the probe <b>passes</b>. Every probe is extra work for the relay.</p>
</div>
<div class="box">
<p class="boxtitle">Our probing rules, added to an ABR</p>
<ul class="tight">
<li>The ABR picks the rung, as it always does.</li>
<li>Below the top rung for <b>10 s with no move</b>: probe the next rung.</li>
<li><b>Two passes</b> in a row: move up one rung.</li>
<li>After a failed probe, wait 5, 10, 20, then 40 s.</li>
<li>A probe asks for (next rung ÷ 0.9) − current rung, for 1 s.</li>
</ul>
</div>
</div>'''))

    slides.append(slide("Why we used real data", '''
<div class="two">
<div>
<p>Our lab load test tells us what <b>one probe costs</b> the relay.</p>
<p>It cannot tell us <b>how often real viewers probe</b>. That depends on real networks and real habits:
how long people watch, when they switch channels, how often their bandwidth drops.</p>
<p>A lab can only guess these. Real data shows them.</p>
</div>
<div class="box">
<p class="boxtitle">Two parts of the answer</p>
<table class="plain">
<tr><td>Cost of one probe</td><td>from our lab load test</td></tr>
<tr><td>How many probes, and when</td><td>from real viewers (Puffer)</td></tr>
<tr><td>Load on the relay</td><td>the two together</td></tr>
</table>
</div>
</div>'''))

    slides.append(slide("Why Puffer's ABR is the baseline", '''
<div class="two">
<div>
<ul class="tight">
<li><b>Probing is for any ABR.</b> It is not part of one algorithm. Any ABR that can't tell whether the network has room for the next rung can use it.</li>
<li><b>Puffer's ABRs are strong.</b> Fugu, BOLA, BBA and others, published and tested on these same real viewers. Each viewer is randomly given one.</li>
<li>So probing only gets credit where a <b>good ABR left room</b>: the viewer was below a rung its network could carry, and the ABR didn't move up.</li>
<li>If good ABRs still miss up-switches, <b>probing is needed even with a good ABR</b>. A better ABR misses fewer, so it needs fewer probes, and the relay's load shrinks with it.</li>
</ul>
</div>
<div class="box">
<p class="boxtitle">What we tried first</p>
<p style="font-size:18px">We first replaced Puffer's ABR with our own test player (SWMA). It started at the lowest rung and climbed slowly, while Puffer's ABR went straight to the top. That measured SWMA's slow start, not probing, so we dropped it.</p>
</div>
</div>'''))

    slides.append(slide("The dataset: Puffer", '''
<div class="two">
<div>
<p><b>Puffer</b> is a free live TV service run by Stanford University for research. Real people watch
seven US TV channels on their own home internet.</p>
<p>Stanford publishes a log of <b>every 2-second video chunk</b> it sends, every day, since 2019.</p>
<p>We used one full day: <b>Sunday 29 November 2026</b>.</p>
</div>
<div class="box">
<table class="plain nums">
<tr><td>Viewing sessions</td><td>2,673</td></tr>
<tr><td>Streams (one channel in one session)</td><td>44,123</td></tr>
<tr><td>Hours watched</td><td>7,894</td></tr>
<tr><td>Viewers at once, average</td><td>329</td></tr>
<tr><td>Viewers at once, most</td><td>501</td></tr>
<tr><td>Video rate per viewer</td><td>4.8 Mbps</td></tr>
<tr><td>Rungs per channel</td><td>10 (0.2 to 5 Mbps)</td></tr>
</table>
</div>
</div>''', "Source: puffer.stanford.edu/data-description. Files: video_sent, video_acked, video_size."))

    slides.append(slide("Puffer's ABR algorithms", '''
<p>Puffer runs a randomised experiment: each session gets one ABR algorithm at random, and the log says which.
On our day there were seven, all with BBR congestion control:</p>
<table class="grid small">
<tr><th>Name in the log</th><th>What it is</th><th>Hours watched</th></tr>
<tr><td>puffer_ttp_20190202</td><td><b>Fugu</b>, Puffer's own ABR as published in the Puffer paper. TTP is its transmission-time predictor; the name carries the date 2019-02-02.</td><td>1,140</td></tr>
<tr><td>fugu_variant_cl3</td><td>A newer <b>Fugu</b> variant (same algorithm type).</td><td>1,123</td></tr>
<tr><td>fugu_variant_cl4</td><td>Another newer <b>Fugu</b> variant.</td><td>1,167</td></tr>
<tr><td>linear_bba</td><td><b>BBA</b>, buffer-based (Huang et al., SIGCOMM 2014), with a linear map from buffer to bitrate.</td><td>1,110</td></tr>
<tr><td>bola_causalsim</td><td><b>BOLA</b>, buffer-based, the ABR also used in dash.js.</td><td>1,090</td></tr>
<tr><td>maguro</td><td>A newer Puffer algorithm.</td><td>1,119</td></tr>
<tr><td>unagi</td><td>A newer Puffer algorithm.</td><td>1,145</td></tr>
</table>
<p>Each got about 1,100 hours, and the random assignment means each saw similar viewers and networks. So differences between them come from the algorithm.</p>''',
    "From the day's experiment settings (logs/expt_settings). Puffer's pages don't describe the Fugu variants, maguro or unagi."))

    slides.append(slide("Why this day: Sunday 29 November 2026", '''
<div class="two">
<div>
<p class="boxtitle">The reasons</p>
<ul>
<li><b>Recent.</b> Puffer has grown since 2019: a typical day's log is five times larger. A recent day matches the service as it is now.</li>
<li><b>Busy.</b> A busy day is the hard case for a relay: more viewers at once, and more chances for many viewers to probe together. If the load and the limit are fine on a busy day, they are fine on a quiet one.</li>
<li><b>A whole day.</b> All 24 hours, quiet and busy, so no hours are picked by hand.</li>
</ul>
</div>
<div class="box">
<p class="boxtitle">How busy it is</p>
<table class="plain nums">
<tr><td>Busier than, of all 2,855 days since 2019</td><td>99 %</td></tr>
<tr><td>Busier than, of the last 12 months</td><td>96 %</td></tr>
<tr><td>Typical weekday, last 12 months</td><td>about half as busy</td></tr>
</table>
<p style="margin-top:14px;font-size:17px;color:#52514e">"Busy" is the size of the day's log, which grows with the hours watched. It is the Sunday after US Thanksgiving.</p>
</div>
</div>''', "We took the larger of two recent days, then ranked it against every published day. It is a stress case, not an average day."))

    slides.append(slide("What is in each log line", '''
<p>One line per video chunk. We used these fields:</p>
<table class="grid">
<tr><th>Field</th><th>Meaning</th><th>What we use it for</th></tr>
<tr><td>time sent</td><td>when the server sent the chunk</td><td>the viewer's timeline</td></tr>
<tr><td>time acknowledged</td><td>when the viewer confirmed it arrived</td><td>how long the chunk took</td></tr>
<tr><td>session, stream</td><td>which viewer and channel</td><td>follow one viewer</td></tr>
<tr><td>size</td><td>bytes in the chunk</td><td>network speed = size ÷ time taken</td></tr>
<tr><td>format</td><td>the rung Puffer's ABR chose</td><td>the baseline path</td></tr>
<tr><td>experiment</td><td>which ABR the viewer had</td><td>results per ABR</td></tr>
<tr><td>chunk sizes per rung</td><td>size of every rung of every chunk</td><td>the bitrate ladder of each channel</td></tr>
</table>
<p>So for every viewer we know <b>the rung Puffer chose and the network speed, every 2 seconds</b>, from start to end.</p>'''))

    slides.append(slide("The bitrate ladder", f'''
<div class="two wide-left">
<div>{ladder_table()}</div>
<div>
<ul class="tight">
<li>Puffer encodes every chunk in <b>10 versions</b>: the rungs of the ladder.</li>
<li>Each rung is a resolution and an encoder quality setting (CRF: lower is better quality and more bits).</li>
<li>The bitrate of a rung is its average over the day, from the size of every chunk.</li>
<li>Each channel has its own ladder: from about <b>0.2 Mbps</b> (240p) to <b>3–5 Mbps</b> (720p or 1080p).</li>
<li>Puffer's ABR moves along these rungs. A probe for rung n+1 asks for (rung n+1 ÷ 0.9) − rung n.</li>
</ul>
</div>
</div>''', "Mbps per rung per channel on 2026-11-29. Rungs within 10 % of each other would count as one; none were."))

    slides.append(slide("How we used the data", '''
<div class="flow">
<div class="step"><b>1. Each viewer</b><span>Puffer's rung and the network speed every 2 s, from the log</span></div>
<div class="arrow">→</div>
<div class="step"><b>2. Add our probes</b><span>Where Puffer's ABR stayed below a rung the network could carry, probe it</span></div>
<div class="arrow">→</div>
<div class="step"><b>3. One clock</b><span>Put all viewers' probes on one timeline and count them second by second</span></div>
<div class="arrow">→</div>
<div class="step"><b>4. Bigger audiences</b><span>Stack copies of the day: 2×, 5×, 10×, 20× the viewers</span></div>
<div class="arrow">→</div>
<div class="step"><b>5. Relay load</b><span>Cost from the lab test; the limit of probes at once</span></div>
</div>
<p class="center">Steps 1 and 2 are a <b>replay</b>: the next slide explains it.</p>'''))

    slides.append(slide("What a replay is", '''
<div class="replay">
<div class="box">
<p class="boxtitle">Recorded by Puffer</p>
<ul class="tight">
<li>When each viewer started and stopped, and the channel</li>
<li>The rung Puffer's ABR chose for every chunk</li>
<li>The network speed, every 2 s</li>
</ul>
</div>
<div class="plus">+</div>
<div class="box">
<p class="boxtitle">Our probing rules</p>
<ul class="tight">
<li>10 s below the top with no move: probe the next rung</li>
<li>Two passes: up one rung</li>
<li>Hold it until Puffer gets there itself, or the network can't carry it</li>
</ul>
</div>
<div class="plus">=</div>
<div class="box">
<p class="boxtitle">Replayed</p>
<ul class="tight">
<li>Every probe: when, how big, pass or fail</li>
<li>Every rung gained, and how long before Puffer got there itself</li>
</ul>
</div>
</div>
<ul>
<li>A replay re-runs the recorded day with <b>one thing added: probing</b>. Like re-driving a recorded trip in a simulator: same road, same traffic, same driver, with one new tool.</li>
<li>For each viewer we step through the log, 2 s at a time. Puffer's own moves always happen as recorded; a probe passes if the network speed at that moment can carry the next rung.</li>
<li>It is a calculation over the log: <b>no relay runs</b> and nothing is sent. All 44,123 streams take about 2 minutes.</li>
</ul>'''))

    slides.append(slide("Step 2 in detail: two bounds", '''
<div class="two">
<div>
<p class="boxtitle">Lower bound: probe only where it will pass</p>
<p>A probe only where <b>every network reading of the last 10 s</b> could carry the next rung. All of these probes pass: the fewest probes that still catch every missed up-switch.</p>
<p class="boxtitle">Upper bound: probe like a real player</p>
<p>A real player can't see the network, so it probes whenever it has been below the top for 10 s. Some probes fail (24 %) and wait longer before the next.</p>
</div>
<div>
<p class="boxtitle">Details</p>
<ul class="tight">
<li><b>Network speed</b> = chunk size ÷ (time acknowledged − time sent). It includes a round trip, so it reads a little slow: a missed up-switch it finds is a real one.</li>
<li>One failed probe in 17 passes anyway, as our earlier tests measured (upper bound).</li>
<li>After our probes move a viewer up, Puffer's recorded moves go on. The gained rung holds until Puffer reaches it itself or the network can't carry it.</li>
</ul>
</div>
</div>'''))

    slides.append(slide("Example: a missed up-switch, caught by probing", f'''
<div class="two example">
<div>{example_chart()}</div>
<div>
<ul class="tight">
<li>A real viewer of PBS, on <b>Fugu</b>, Puffer's own published ABR.</li>
<li>From about 34 s the <b>network</b> (circles) could carry rung 8, often rung 9.</li>
<li><b>Fugu</b> (orange) stayed at rung 7 for over a minute.</li>
<li>After 10 s with no move, <b>our probes</b> at 56 s and 58 s pass, and the viewer moves up to rung 8 (blue).</li>
<li>Fugu only moved up by itself at 105 s: probing gave this viewer <b>45 s more</b> at the higher rung, for <b>2 small probes</b>.</li>
</ul>
</div>
</div>''', "Stream 4292 of the day, lower bound, from 30 s to 125 s of the stream."))

    slides.append(slide("Steps 4 and 5: bigger audiences and the relay", '''
<div class="two">
<div>
<p class="boxtitle">Bigger audiences</p>
<p>Puffer had about 329 viewers at once. To see larger audiences we lay copies of the day on top of each other, two ways:</p>
<ul>
<li><b>Spread out</b>: each copy moved by up to 10 minutes. Busy hours stay busy, but viewers do not act in the same second.</li>
<li><b>In step</b>: copies line up exactly. Whatever happens to one viewer happens to many at once. This is the worst case.</li>
</ul>
</div>
<div>
<p class="boxtitle">The relay</p>
<ul>
<li>CPU cost of video and probes comes from our lab load test: about <b>11 µs per object</b> plus <b>6.5 µs per packet</b> on one core.</li>
<li>More cores help a bit less each: a viewer costs about <b>7 % more</b> per extra core, relative to its own cost (next slides).</li>
<li>The relay accepts at most <b>C probes at once</b> (default 64). A refused probe asks again 1 s later.</li>
</ul>
</div>
</div>'''))

    slides.append(slide("How the relay spends CPU on video (lab)", '''
<div class="two">
<div>
<p class="boxtitle">The experiment</p>
<ul class="tight">
<li>Our relay pinned to <b>one core</b>; a second machine plays hundreds to thousands of viewers.</li>
<li>Three test streams, each with more viewers until they start to fall behind. 3 repeats each.</li>
<li>CPU per object = the relay's CPU ÷ objects delivered to all viewers.</li>
</ul>
<table class="grid nums small">
<tr><th>Stream</th><th>Packets / object</th><th>Measured</th><th>Model</th></tr>
<tr><td>100 kbps, 30 obj/s</td><td>1</td><td>17.5 µs</td><td>17.5 µs</td></tr>
<tr><td>1 Mbps, 30 obj/s</td><td>3</td><td>28.3 µs</td><td>30.5 µs</td></tr>
<tr><td>1 Mbps, 10 obj/s</td><td>9</td><td>70 µs</td><td>69.5 µs</td></tr>
</table>
</div>
<div>
<p class="boxtitle">What we learned</p>
<ul class="tight">
<li>The cost is <b>not per byte</b>: the two 1 Mbps streams send the same bytes but cost differently.</li>
<li>It is <b>per object</b> sent to a viewer, plus <b>per packet</b>:<br><b>11 µs per object + 6.5 µs per packet</b>.</li>
<li>A Puffer viewer at 4.8 Mbps, sent as one object per frame at 30 frames/s, is 15 packets per object:<br>30 × (11 + 6.5 × 15) µs = 3.3 ms each second = <b>0.33 % of a core</b>.</li>
<li>A probe at about 0.8 Mbps, 50 small objects/s for 1 s, costs about 1.2 ms of one core.</li>
<li>Viewers start to fall behind at <b>75–85 %</b> CPU, not 100 %: every object must reach every viewer before the next one is due. So we count a core as full at 75 %.</li>
</ul>
</div>
</div>''', "An object is one unit the relay forwards, here one video frame. A packet carries at most about 1,400 bytes, so a 4.2 KB object (1 Mbps at 30/s) is 3 packets. From the a2-core runs, load test A2."))

    slides.append(slide("More cores: each one helps a bit less (lab)", '''
<div class="two">
<div>
<p class="boxtitle">Measured: CPU per viewer, relative to one core</p>
<table class="grid nums small">
<tr><th>Relay on</th><th>CPU per viewer</th></tr>
<tr><td>1 core</td><td>1.00×</td></tr>
<tr><td>2 cores</td><td>1.08×</td></tr>
<tr><td>3 cores</td><td>1.14×</td></tr>
<tr><td>6 cores, 12 threads</td><td>1.96×</td></tr>
</table>
<p>1–3 cores: same 100 kbps stream, same viewers; only the cores change. The 12-thread row is a 1 Mbps stream.</p>
</div>
<div>
<p class="boxtitle">What it means</p>
<ul class="tight">
<li>Each extra core makes every viewer cost about <b>7 % more</b> of what it costs on one core. Not 7 % of a core.</li>
<li>So on 8 cores a viewer costs 1.49× (0.49 % instead of 0.33 % of a core), and 8 cores give about <b>5.4 cores' worth</b> of capacity.</li>
<li>It applies to video and probes alike, so <b>probing's share stays the same</b> on any number of cores.</li>
<li>The 7 % rule predicts 1.77× at 12 threads; we measured 1.96× there, with hyperthreads and another stream. Close enough for a rule of thumb.</li>
<li>Above one core the test machine ran out before the relay did, so viewer counts there are estimates.</li>
</ul>
</div>
</div>''', "From the a2-core, a2-core2 and a2-core3 runs (100 kbps stream, 640 and 1,280 viewers) and a2-sweep (12 threads)."))

    slides.append(slide("Result 1: missed up-switches, and what probing gains", f'''
<div class="two wide-left">
<div>
<p class="charttitle">Viewers watching, by hour (UTC)</p>
{bars(VIEWERS, 620, 150, BLUE, ymax=500)}
<p class="charttitle">Probes per viewer per hour, by hour (UTC), lower bound</p>
{bars(per_viewer, 620, 150, BLUE, ymax=2)}
</div>
<div>
<ul class="tight">
<li><b>2,487</b> missed up-switches caught in the day, in 627 streams.</li>
<li><b>0.96–1.45 probes</b> per hour watched.</li>
<li>86 % of the time Puffer reached the rung itself later: a median <b>4.5 s</b> later, 18 s or more for 1 in 10.</li>
<li>13 % ended when the network dropped first.</li>
<li>In all, viewers spent <b>6 hours</b> more at a higher rung.</li>
<li>With a <b>5 s</b> wait instead of 10 s: 6,887 caught, 12.4 hours more, for 3–4 probes per hour.</li>
</ul>
</div>
</div>'''))

    slides.append(slide("Result 2: by ABR algorithm", '''
<table class="grid nums">
<tr><th>Puffer's ABR</th><th>Hours watched</th><th>Probes per hour (lower–upper)</th><th>Missed up-switches caught</th></tr>
<tr><td>Fugu, as published (puffer_ttp_20190202)</td><td>1,140</td><td>0.19–0.53</td><td>60</td></tr>
<tr><td>Fugu variant cl3</td><td>1,123</td><td>0.12–0.59</td><td>43</td></tr>
<tr><td>Maguro</td><td>1,119</td><td>0.34–0.84</td><td>137</td></tr>
<tr><td>BBA (linear_bba)</td><td>1,110</td><td>0.47–0.82</td><td>181</td></tr>
<tr><td>Unagi</td><td>1,145</td><td>0.82–1.41</td><td>339</td></tr>
<tr><td>Fugu variant cl4</td><td>1,167</td><td>1.88–2.71</td><td>621</td></tr>
<tr><td>BOLA (bola_causalsim)</td><td>1,090</td><td>2.91–3.25</td><td>1,106</td></tr>
</table>
<ul class="tight">
<li><b>Every ABR missed some up-switches</b>, even the best.</li>
<li>The better the ABR, the fewer probes: from about 0.1 per hour to 3. The relay's load follows the ABR.</li>
</ul>''', "Each Puffer session is randomly given one ABR, so the groups see similar viewers and networks."))

    slides.append(slide("Result 3: the cost on the relay", '''
<div class="two">
<div class="box">
<table class="plain nums">
<tr><td>CPU per viewer, video</td><td>0.33 % of a core</td></tr>
<tr><td>CPU per viewer, probes</td><td>0.00003–0.00006 % of a core</td></tr>
<tr><td><b>Probing's share of relay CPU</b></td><td><b>0.01–0.02 %</b></td></tr>
</table>
</div>
<div>
<p class="boxtitle">Viewers one relay can serve</p>
<table class="plain nums">
<tr><td>1 core</td><td>230</td></tr>
<tr><td>2 cores</td><td>431</td></tr>
<tr><td>4 cores</td><td>762</td></tr>
<tr><td>6 cores</td><td>1,024</td></tr>
<tr><td>8 cores</td><td>1,237</td></tr>
</table>
</div>
</div>
<p style="margin-top:28px">The video is almost all of the work. At 4.8 Mbps each, 1,237 viewers also need about 6 Gbps of network.</p>''',
                         "Each core counted as full at 75 %, where our lab test saw viewers start to fall behind."))

    slides.append(slide("Result 4: probes at the same moment", f'''
<div class="two wide-left">
<div>
<p class="charttitle">Most probes running at once, by audience size (lower bound)</p>
{at_once_chart()}
</div>
<div>
<ul class="tight">
<li>Puffer's own day: at most <b>17</b> probes at once (18 for the upper bound).</li>
<li>That peak is a real event: <b>17 viewers of one channel, all on BOLA</b>, probed in the same second at 16:56 UTC. Something on the channel held them all below a rung at once.</li>
<li>So real viewers <b>do fall into step</b>. The in-step line is not only theory.</li>
<li>Even in step, 1,645 viewers peak at 85 probes, about 0.13 of a core, for a moment.</li>
</ul>
</div>
</div>'''))

    slides.append(slide("Result 5: the relay's limit on probes", '''
<p>Share of probes refused at least once, lower bound (spread out; in step in brackets):</p>
<table class="grid nums center">
<tr><th>Limit</th><th>329 viewers</th><th>658</th><th>1,645</th><th>3,289</th><th>6,579</th></tr>
<tr><td>16</td><td>0.01 %</td><td>0.1 % (0.9 %)</td><td>0.1 % (4.8 %)</td><td>0.2 % (17 %)</td><td>0.8 % (<span class="bad">over 20 %</span>)</td></tr>
<tr><td>32</td><td>0 %</td><td>0 %</td><td>0 % (1.5 %)</td><td>0 % (4.8 %)</td><td>0.02 % (17 %)</td></tr>
<tr><td><b>64 (default)</b></td><td>0 %</td><td>0 %</td><td>0 % (0.09 %)</td><td>0 % (1.5 %)</td><td>0 % (4.8 %)</td></tr>
<tr><td>128</td><td>0 %</td><td>0 %</td><td>0 %</td><td>0 % (0.09 %)</td><td>0 % (1.5 %)</td></tr>
</table>
<ul class="tight">
<li>With real viewers, the default of 64 <b>refuses no probe</b> up to 1,645 viewers spread out, and 0.09 % fully in step: more than one 8-core relay serves (about 1,240).</li>
<li>Real probing needs far less than 64. The limit is there for <b>floods</b>: a client, or many, asking for probes on purpose. Without it, probes are a cheap way to load a relay.</li>
</ul>'''))

    slides.append(slide("What this does not show", '''
<ul>
<li><b>One day of one service.</b> More days (a weekday, a big live event) would show how much it varies.</li>
<li><b>After our probes move a viewer up, Puffer's recorded moves go on.</b> A real ABR would react to the higher rung; the replay can't know how.</li>
<li><b>The network speed is estimated</b> from Puffer's chunks. We use the cautious reading, so the missed up-switches we find are real, and there may be more.</li>
<li><b>Puffer's top rung is only 3–5 Mbps.</b> A service with a higher top rung keeps more viewers below the top.</li>
<li><b>The relay costs come from our 6-core lab host.</b> The 8-core numbers are the model's estimate.</li>
</ul>'''))

    slides.append(slide("Summary", '''
<ul class="big">
<li>We added our probing to <b>Puffer's own ABRs</b>, replayed over one day of real viewers.</li>
<li>Every ABR, even the best, <b>missed up-switches</b>. Probing caught 2,487 of them and gave viewers 6 hours more at a higher rung.</li>
<li>The cost is tiny: about <b>1–1.5 probes per hour</b> watched, <b>0.01–0.02 %</b> of the relay's CPU.</li>
<li>Viewers do fall into step, but probes at once stay far below the relay's limit of 64.</li>
</ul>''', "Details: dev/probing-abr-load-model.md, section 9. Code: scripts/probing/analysis/puffer_replay.py."))

    css = '''
@page { size: 1280px 720px; margin: 0; }
* { box-sizing: border-box; }
body { margin: 0; font-family: -apple-system, "Helvetica Neue", Arial, sans-serif; color: #0b0b0b; background: #fcfcfb; }
.slide { width: 1280px; height: 720px; padding: 56px 72px; page-break-after: always; position: relative; overflow: hidden; }
.slide h2 { font-size: 36px; margin: 0 0 28px; font-weight: 650; }
.body { font-size: 21px; line-height: 1.45; }
.body p { margin: 0 0 14px; }
ul { margin: 0 0 14px; padding-left: 26px; }
li { margin-bottom: 10px; }
ul ul { margin-top: 8px; }
.body ul.tight { font-size: 19px; } ul.tight li { margin-bottom: 8px; }
ul.big li { font-size: 25px; margin-bottom: 22px; }
.title { display: flex; flex-direction: column; justify-content: center; }
.title h1 { font-size: 52px; margin: 0 0 20px; }
.title .sub { font-size: 28px; color: #52514e; margin: 0 0 40px; }
.title .meta { font-size: 18px; color: #52514e; }
.two { display: grid; grid-template-columns: 1fr 1fr; gap: 48px; }
.two.wide-left { grid-template-columns: 640px 1fr; gap: 40px; }
.two.example { grid-template-columns: 680px 1fr; gap: 28px; }
table.grid.small { font-size: 16px; } table.grid.small td, table.grid.small th { padding: 5px 8px; }
.box { background: #f1f0ec; border-radius: 10px; padding: 22px 26px; }
.boxtitle, .charttitle { font-weight: 650; margin: 0 0 10px !important; }
.charttitle { font-size: 17px; color: #52514e; }
table { border-collapse: collapse; }
table.plain td { padding: 6px 12px 6px 0; vertical-align: top; }
table.plain.nums td:last-child { text-align: right; font-variant-numeric: tabular-nums; padding-left: 24px; white-space: nowrap; }
table.grid { width: 100%; font-size: 18px; margin-bottom: 18px; }
table.grid th { text-align: left; border-bottom: 2px solid #0b0b0b; padding: 8px 10px; }
table.grid td { border-bottom: 1px solid #e4e3df; padding: 8px 10px; }
table.grid.center th, table.grid.center td { text-align: center; }
table.nums td { font-variant-numeric: tabular-nums; }
td.bad { color: #b3261e; font-weight: 600; }
.flow { display: flex; align-items: stretch; gap: 10px; margin: 30px 0 40px; }
.step { flex: 1; background: #f1f0ec; border-radius: 10px; padding: 18px 16px; display: flex; flex-direction: column; gap: 10px; font-size: 18px; }
.step b { font-size: 20px; }
.step span { color: #52514e; line-height: 1.35; }
.arrow { display: flex; align-items: center; font-size: 30px; color: #52514e; }
.center { text-align: center; }
.replay { display: flex; align-items: stretch; gap: 14px; margin-bottom: 26px; }
.replay .box { flex: 1; padding: 18px 20px; }
.replay .plus { display: flex; align-items: center; font-size: 34px; color: #52514e; }
.struck { text-decoration: line-through; color: #8a8984; }
.note { position: absolute; bottom: 30px; left: 72px; right: 72px; font-size: 15px; color: #52514e; }
'''
    html = f'<!DOCTYPE html><html><head><meta charset="utf-8"><title>Probing load with real viewers</title><style>{css}</style></head><body>{"".join(slides)}</body></html>'
    with open(os.path.join(HERE, "deck.html"), "w") as f:
        f.write(html)


if __name__ == "__main__":
    build()
