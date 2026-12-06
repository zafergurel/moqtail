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

Numbers come from `puffer_replay.py load` on 2026-11-29 (dev/probing-abr-load-model.md, section 9).
"""

import os

HERE = os.path.dirname(os.path.abspath(__file__))

# Per hour from 11:00 UTC: viewers watching on average, probes started (low network reading)
HOURLY = [(126.1, 1882), (131.9, 3003), (151.1, 3390), (227.6, 8888), (370.8, 13951), (475.8, 18525),
          (490.0, 17683), (490.0, 21353), (489.9, 17349), (489.8, 18961), (489.6, 19665), (489.9, 13031),
          (490.0, 10982), (486.0, 18543), (486.2, 23113), (478.9, 18727), (482.6, 22942), (371.1, 19802),
          (204.0, 11763), (149.0, 6418), (103.4, 4684), (81.5, 2693), (72.0, 1415), (67.1, 1133)]

# Probes running at once, by audience: (viewers, spread out: most, in step: most)
AT_ONCE = [(329, 27, 27), (658, 42, 54), (1645, 73, 135), (3289, 131, 270), (6579, 234, 540)]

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
    xmax, ymax = 7000, 600

    def px(v):
        return left + plot_w * v / xmax

    def py(v):
        return top + plot_h * (1 - v / ymax)

    out = [f'<svg viewBox="0 0 {width} {height}" width="{width}" height="{height}">']
    for y in (0, 200, 400, 600):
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


# Stream 1261 (abc), low reading: (seconds, rung Mbps) after each switch; probes (seconds, kind, passed)
EXAMPLE_RUNGS = [(0, 1), (14.4, 2), (27.4, 3), (40.4, 4), (53.4, 5), (66.4, 6), (79.4, 7), (92.4, 8), (105.4, 9),
                 (124.9, 10)]
EXAMPLE_PROBES = [(9.9, "gate", True), (11.4, "stuck", True), (12.9, "stuck", True)] + [
    (t + d, "stuck", True) for t in (24.4, 37.4, 50.4, 63.4, 76.4, 89.4, 102.4) for d in (0, 1.5)] + [
    (115.4, "stuck", False), (121.9, "stuck", True), (123.4, "stuck", True)]

# Stream 1261 per chunk: (seconds, rung Puffer's own player chose, highest rung the network carried
# over UP_MARGIN), from the same log
EXAMPLE_REAL = [[0.0, 10, 10], [0.2, 8, 10], [0.7, 10, 10], [1.5, 8, 10], [2.4, 10, 10], [3.2, 10, 10], [3.5, 10, 10], [3.8, 10, 10], [4.2, 10, 10], [4.5, 10, 10], [5.8, 10, 10], [7.7, 10, 10], [9.9, 10, 10], [12.6, 10, 10], [14.6, 10, 10], [16.3, 10, 10], [18.7, 10, 10], [20.5, 10, 10], [22.1, 10, 10], [24.2, 10, 10], [25.9, 10, 10], [28.3, 10, 10], [29.8, 10, 10], [32.0, 10, 10], [34.4, 10, 10], [36.0, 10, 10], [38.2, 10, 10], [40.6, 10, 10], [42.9, 10, 10], [45.2, 10, 10], [46.6, 10, 10], [48.1, 10, 10], [49.9, 10, 10], [52.2, 10, 10], [54.0, 10, 10], [55.9, 10, 10], [58.0, 10, 10], [60.2, 10, 10], [61.9, 10, 10], [63.9, 10, 10], [65.9, 10, 10], [67.9, 10, 10], [69.8, 10, 10], [71.8, 10, 10], [73.8, 10, 10], [76.2, 10, 10], [78.4, 10, 10], [80.1, 10, 10], [82.0, 10, 10], [84.0, 10, 10], [86.1, 10, 10], [87.9, 10, 10], [89.7, 10, 10], [92.4, 10, 10], [94.3, 10, 10], [95.9, 10, 10], [98.5, 10, 10], [99.9, 10, 10], [101.8, 10, 10], [103.8, 10, 10], [105.7, 10, 10], [108.6, 10, 10], [110.6, 10, 10], [112.6, 10, 10], [114.8, 10, 9], [116.4, 10, 10], [118.3, 10, 10], [120.5, 10, 10], [122.0, 10, 10], [123.9, 10, 10], [126.2, 10, 10], [128.2, 10, 10], [131.1, 10, 10], [132.8, 10, 10], [134.2, 10, 10], [136.3, 10, 10], [138.2, 10, 10]]


def example_chart(width=680, height=410):
    """The example viewer's rung over time, with its probes underneath."""
    left, right, top, bottom = 150, 16, 10, 112
    plot_w = width - left - right
    plot_h = height - top - bottom
    tmax = 140

    def px(t):
        return left + plot_w * t / tmax

    def py(rung):
        return top + plot_h * (10 - rung) / 9

    out = [f'<svg viewBox="0 0 {width} {height}" width="{width}" height="{height}">']
    for rung in range(1, 11):
        mbps, fmt = LADDERS["abc"][rung - 1]
        out.append(f'<line x1="{left}" x2="{left + plot_w}" y1="{py(rung)}" y2="{py(rung)}" stroke="{GRID}"/>')
        out.append(f'<text x="{left - 8}" y="{py(rung) + 4}" text-anchor="end" font-size="12" fill="{INK2}">'
                   f'{rung} · {fmt.split("-")[0].split("x")[1]}p · {mbps:.2f} Mbps</text>')
    real = []
    for i, (t, rung, _) in enumerate(EXAMPLE_REAL):
        end = EXAMPLE_REAL[i + 1][0] if i + 1 < len(EXAMPLE_REAL) else tmax
        real += [f"{px(t):.1f},{py(rung) + 3:.1f}", f"{px(end):.1f},{py(rung) + 3:.1f}"]
    out.append(f'<polyline points="{" ".join(real)}" fill="none" stroke="{ORANGE}" stroke-width="2.5"/>')
    for t, _, carried in EXAMPLE_REAL:
        out.append(f'<circle cx="{px(t):.1f}" cy="{py(carried) - 5:.1f}" r="2.6" fill="#fcfcfb" stroke="{INK2}" stroke-width="1"/>')
    pts = []
    for i, (t, rung) in enumerate(EXAMPLE_RUNGS):
        end = EXAMPLE_RUNGS[i + 1][0] if i + 1 < len(EXAMPLE_RUNGS) else tmax
        pts += [f"{px(t):.1f},{py(rung):.1f}", f"{px(end):.1f},{py(rung):.1f}"]
    out.append(f'<polyline points="{" ".join(pts)}" fill="none" stroke="{BLUE}" stroke-width="2.5"/>')

    lane = top + plot_h + 26
    out.append(f'<text x="{left - 8}" y="{lane + 4}" text-anchor="end" font-size="12" fill="{INK2}">probes</text>')
    for t, kind, passed in EXAMPLE_PROBES:
        color = ORANGE if kind == "gate" else INK2
        if passed:
            out.append(f'<circle cx="{px(t):.1f}" cy="{lane}" r="4.5" fill="{color}" stroke="#fcfcfb" stroke-width="1.5"/>')
        else:
            out.append(f'<path d="M{px(t) - 5:.1f},{lane - 5} l10,10 m0,-10 l-10,10" stroke="{INK}" stroke-width="2"/>')
    for t in (0, 20, 40, 60, 80, 100, 120, 140):
        out.append(f'<text x="{px(t):.1f}" y="{lane + 28}" text-anchor="middle" font-size="12" fill="{INK2}">{t} s</text>')
    legend = lane + 50
    out.append(f'<line x1="{left}" x2="{left + 18}" y1="{legend - 4}" y2="{legend - 4}" stroke="{BLUE}" stroke-width="2.5"/>'
               f'<text x="{left + 24}" y="{legend}" font-size="12" fill="{INK}">our player (replayed)</text>')
    out.append(f'<line x1="{left + 160}" x2="{left + 178}" y1="{legend - 4}" y2="{legend - 4}" stroke="{ORANGE}" stroke-width="2.5"/>'
               f'<text x="{left + 184}" y="{legend}" font-size="12" fill="{INK}">Puffer\'s player (recorded)</text>')
    out.append(f'<circle cx="{left + 346}" cy="{legend - 4}" r="3" fill="#fcfcfb" stroke="{INK2}" stroke-width="1"/>'
               f'<text x="{left + 354}" y="{legend}" font-size="12" fill="{INK}">rung the network could carry</text>')
    legend += 20
    out.append(f'<circle cx="{left + 6}" cy="{legend - 4}" r="4.5" fill="{ORANGE}"/>'
               f'<text x="{left + 16}" y="{legend}" font-size="12" fill="{INK2}">probe: SWMA asks to go up</text>')
    out.append(f'<circle cx="{left + 190}" cy="{legend - 4}" r="4.5" fill="{INK2}"/>'
               f'<text x="{left + 200}" y="{legend}" font-size="12" fill="{INK2}">probe: 10 s below the top</text>')
    out.append(f'<path d="M{left + 370},{legend - 9} l10,10 m0,-10 l-10,10" stroke="{INK}" stroke-width="2"/>'
               f'<text x="{left + 386}" y="{legend}" font-size="12" fill="{INK2}">failed probe</text>')
    out.append("</svg>")
    return "".join(out)


def slide(title, body, note=""):
    foot = f'<div class="note">{note}</div>' if note else ""
    return f'<section class="slide"><h2>{title}</h2><div class="body">{body}</div>{foot}</section>'


def build():
    viewers = [v for v, _ in HOURLY]
    per_viewer = [p / v for v, p in HOURLY]
    slides = []

    slides.append('''<section class="slide title">
<h1>How much load does probing put on a relay?</h1>
<p class="sub">Answered with one day of real viewers from Stanford's Puffer</p>
<p class="meta">MOQtail probe tracks study, part 2 · December 2026</p>
</section>''')

    slides.append(slide("The short answer", '''
<ul class="big">
<li>With real viewers, probing is <b>0.3–0.5 %</b> of the relay's CPU. Sending the video is the rest.</li>
<li>One 8-core relay can serve about <b>1,230</b> of these viewers. The video limits it, not probing.</li>
<li>The relay's limit of <b>64 probes at once</b> never gets in the way for an audience one relay can serve.</li>
<li>A limit that is too small fails all at once, not a little at a time. Rule of thumb: <b>one probe slot per 25 viewers</b>.</li>
</ul>'''))

    slides.append(slide("What a probe is", '''
<div class="two">
<div>
<p>A video player watches at one quality (a <b>rung</b> of the bitrate ladder). Before it moves up a rung,
it wants to know the network can carry it.</p>
<p>A <b>probe</b> asks the relay for 1 second of extra traffic at the rate of the next rung. If that traffic
arrives in time, the probe <b>passes</b> and the player moves up.</p>
<p>So every probe is extra work for the relay. The question is how much, for real viewers.</p>
</div>
<div class="box">
<p class="boxtitle">Our player's rules</p>
<ul>
<li>Start at the lowest rung.</li>
<li>Move up only after <b>two passing probes</b> in a row.</li>
<li>Below the top rung for 10 s with no change: probe the next rung.</li>
<li>After a failed probe, wait 5, 10, 20, then 40 s.</li>
<li>Wait 15 s between any two switches.</li>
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
<tr><td>delivery rate</td><td>TCP's own speed measure</td><td>a second reading of network speed</td></tr>
<tr><td>chunk sizes per rung</td><td>size of every rung of every chunk</td><td>the bitrate ladder of each channel</td></tr>
</table>
<p>So for every viewer we know <b>their network speed every 2 seconds</b>, from start to end.</p>'''))

    slides.append(slide("The bitrate ladder", f'''
<div class="two wide-left">
<div>{ladder_table()}</div>
<div>
<ul class="tight">
<li>Puffer encodes every chunk in <b>10 versions</b>: the rungs of the ladder.</li>
<li>Each rung is a resolution and an encoder quality setting (CRF: lower is better quality and more bits).</li>
<li>The bitrate of a rung is its average over the day, from the size of every chunk.</li>
<li>Each channel has its own ladder: from about <b>0.2 Mbps</b> (240p) to <b>3–5 Mbps</b> (720p or 1080p).</li>
<li>Our player moves along these rungs. A probe for rung n+1 asks for (rung n+1 ÷ 0.9) − rung n.</li>
</ul>
</div>
</div>''', "Mbps per rung per channel on 2026-11-29. Rungs within 10 % of each other would count as one; none were."))

    slides.append(slide("How we used the data", '''
<div class="flow">
<div class="step"><b>1. Each viewer's network</b><span>Network speed every 2 s, from the log</span></div>
<div class="arrow">→</div>
<div class="step"><b>2. Our player on it</b><span>Run our player's rules on that network: when would it probe?</span></div>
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
<li>When each viewer started and stopped</li>
<li>Which channel they watched</li>
<li>Their network speed, every 2 s</li>
<li><span class="struck">Which rung Puffer's player chose</span>: not used</li>
</ul>
</div>
<div class="plus">+</div>
<div class="box">
<p class="boxtitle">Our player's rules</p>
<ul class="tight">
<li>Start at the lowest rung</li>
<li>SWMA picks the rung</li>
<li>Two passing probes before every move up</li>
<li>A probe after 10 s below the top</li>
</ul>
</div>
<div class="plus">=</div>
<div class="box">
<p class="boxtitle">Replayed</p>
<ul class="tight">
<li>The rung our player would have played</li>
<li>Every probe it would have sent: when, how big, pass or fail</li>
</ul>
</div>
</div>
<ul>
<li>A replay re-runs the recorded day with <b>one thing changed: the player</b>. Like re-driving a recorded trip in a simulator: same road and traffic, a new driver.</li>
<li>For each viewer we step through the log, 2 s at a time, and apply our player's rules to the network speed at that moment. A probe passes if that speed can carry the next rung.</li>
<li>It is a calculation over the log: <b>no relay runs</b> and nothing is sent. All 44,123 streams take about 2 minutes.</li>
</ul>'''))

    slides.append(slide("Step 2 in detail: replaying a viewer", '''
<ul>
<li>We take only the <b>network</b> and the <b>timing</b> from Puffer. Puffer's own quality choices are not used:
Puffer changes quality every chunk, and our player does not work that way.</li>
<li>Each viewer starts at the lowest rung, and our player's rules decide every move, at the moments Puffer recorded.</li>
<li>A probe <b>passes</b> if the viewer's network speed at that moment can carry the next rung with 10 % to spare.
One failed probe in 17 passes anyway, as our earlier tests measured.</li>
<li>The network speed is read <b>two ways</b>, because neither is exact:
<ul><li><b>low</b>: chunk size ÷ (time acknowledged − time sent). It includes a round trip, so it reads a bit slow.</li>
<li><b>high</b>: TCP's delivery rate. It measures short bursts, so it reads a bit fast.</li></ul>
We report both. They differ by about 15 %.</li>
</ul>'''))

    slides.append(slide("Example: one real viewer, replayed", f'''
<div class="two example">
<div>{example_chart()}</div>
<div>
<ul class="tight">
<li>A real viewer of ABC. The <b>small circles</b>: the network could carry the top rung almost all the time.</li>
<li><b>Orange</b>: what Puffer's player really did. It played the top rung from the start.</li>
<li><b>Blue</b>: our player on the same network. It starts at rung 1 and climbs <b>one rung at a time</b>: 9 steps, 20 small probes, 2 minutes.</li>
<li>Why one rung: at 9.9 s SWMA asks for rung 10 and its probe passes, but before its second probe the <b>10 s timer</b> probes only the next rung. After each switch SWMA waits 15 s, the timer only 10 s, so the timer always wins.</li>
</ul>
</div>
</div>''', "Stream 1261 of the day, low network reading. The real player does the same: it judges a probe and starts the timer's probe in the same step."))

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
<li>A probe at 0.87 Mbps, 50 small objects/s: about 0.0015 % of a core per viewer, averaged over the day.</li>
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

    slides.append(slide("Result 1: how often viewers probe", f'''
<div class="two wide-left">
<div>
<p class="charttitle">Viewers watching, by hour (UTC)</p>
{bars(viewers, 620, 150, BLUE, ymax=500)}
<p class="charttitle">Probes per viewer per hour, by hour (UTC)</p>
{bars(per_viewer, 620, 150, BLUE, ymax=60)}
</div>
<div>
<ul>
<li>A viewer probes about <b>38 times per hour</b> watched (33 with the high reading).</li>
<li><b>64 %</b> of all probes come in a viewer's <b>first 2 minutes</b>: the climb from the lowest rung, two probes per rung.</li>
<li>92–94 % of probes pass.</li>
<li>A probe asks for about <b>0.87 Mbps</b> for 1 second.</li>
</ul>
</div>
</div>''', "Viewers level off at about 490 from 17:00 to 04:00 UTC (US afternoon and evening)."))

    slides.append(slide("Result 2: the cost on the relay", '''
<div class="two">
<div class="box">
<table class="plain nums">
<tr><td>CPU per viewer, video</td><td>0.33 % of a core</td></tr>
<tr><td>CPU per viewer, probes</td><td>0.0011–0.0017 % of a core</td></tr>
<tr><td><b>Probing's share of relay CPU</b></td><td><b>0.3–0.5 %</b></td></tr>
</table>
</div>
<div>
<p class="boxtitle">Viewers one relay can serve</p>
<table class="plain nums">
<tr><td>1 core</td><td>229</td></tr>
<tr><td>2 cores</td><td>428</td></tr>
<tr><td>4 cores</td><td>758</td></tr>
<tr><td>6 cores</td><td>1,019</td></tr>
<tr><td>8 cores</td><td>1,231</td></tr>
</table>
</div>
</div>
<p style="margin-top:28px">The video is almost all of the work. At 4.8 Mbps each, 1,231 viewers also need about 6 Gbps of network.</p>''',
                         "Each core counted as full at 75 %, where our lab test saw viewers start to fall behind."))

    slides.append(slide("Result 3: probes at the same moment", f'''
<div class="two wide-left">
<div>
<p class="charttitle">Most probes running at once, by audience size</p>
{at_once_chart()}
</div>
<div>
<ul>
<li>Puffer's own day: at most <b>27</b> probes at once.</li>
<li>That peak is a real event: <b>22 viewers of one channel</b>, who started hours apart, probed in the same second.
Something on the channel knocked them all down together.</li>
<li>So real viewers <b>do fall into step</b>. The in-step line is not only theory.</li>
<li>Above the dashed line, the relay refuses some probes for a moment. They ask again 1 s later, and the peak passes: see the next slide.</li>
</ul>
</div>
</div>'''))

    slides.append(slide("Result 4: the relay's limit on probes", '''
<p>Share of probes refused at least once (low reading; the high reading is lower):</p>
<table class="grid nums center">
<tr><th>Limit</th><th>329 viewers</th><th>658</th><th>1,645</th><th>3,289</th><th>6,579</th></tr>
<tr><td>16</td><td>0.9 %</td><td class="bad">over 20 %</td><td></td><td></td><td></td></tr>
<tr><td>32</td><td>0 %</td><td>0.1 %</td><td class="bad">over 20 %</td><td></td><td></td></tr>
<tr><td><b>64 (default)</b></td><td>0 %</td><td>0 %</td><td>0.01 % (in step 3.5 %)</td><td class="bad">over 20 %</td><td></td></tr>
<tr><td>128</td><td>0 %</td><td>0 %</td><td>0 %</td><td>0 % (in step 3.5 %)</td><td class="bad">over 20 %</td></tr>
<tr><td>256</td><td>0 %</td><td>0 %</td><td>0 %</td><td>0 %</td><td>0 % (in step 3.5 %)</td></tr>
</table>
<ul>
<li>The default of 64 refuses nothing up to 1,645 viewers, more than one 8-core relay serves.</li>
<li>Too small, a limit fails <b>all at once</b>: refused probes all retry after exactly 1 s and pile up.</li>
<li><b>Sizing rule: one probe slot per 25 viewers</b> the relay can serve. 64 probes at once cost about 0.1 of a core.</li>
</ul>'''))

    slides.append(slide("What this does not show", '''
<ul>
<li><b>One day of one service.</b> More days (a weekday, a big live event) would show how much it varies.</li>
<li><b>Puffer's top rung is only 3–5 Mbps.</b> A service with a higher top rung keeps more viewers below the top, so they probe more.</li>
<li><b>The network speed is estimated</b> from Puffer's chunks, two ways, because neither reading is exact.</li>
<li><b>The relay costs come from our 6-core lab host.</b> The 8-core numbers are the model's estimate.</li>
<li>The result is an <b>upper bound</b>: viewers already watching at the start of the day, and one of our player's rules, were left out in the direction that adds probes.</li>
</ul>'''))

    slides.append(slide("Summary", '''
<ul class="big">
<li>We replayed one day of <b>real viewers' networks</b> (Stanford's Puffer) through our player's probing rules.</li>
<li>Probing costs the relay <b>0.3–0.5 %</b> of its CPU. The video is the rest.</li>
<li>Most probing is the <b>start-up climb</b>, one rung at a time.</li>
<li>Real viewers <b>fall into step</b> on shared events. The relay's limit on probes at once keeps such bursts, and floods, bounded.</li>
<li>The default limit of <b>64</b> fits one relay's whole audience, with room to spare.</li>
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
