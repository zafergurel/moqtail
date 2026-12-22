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

"""Scores every probe of the gate arms with the old (rate) and new (trend) verdicts.
Truth: room = link - playing bitrate (link halved under cross, the fair share);
pass if room >= probe rate, fail if room < 0.9 * probe rate, else either (not scored).
Usage: gate_probe_verdicts.py <run dir>..."""
import csv, glob, json, math, re, sys, collections
LIMIT = 1 / 0.95 - 1

def trend(xs, ys):
    n = len(xs)
    if n < 3: return "fail"
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx == 0: return "unsure"
    b = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    se = math.sqrt(sum((y - my - b * (x - mx)) ** 2 for x, y in zip(xs, ys)) / (n - 2) / sxx)
    return "pass" if b + 2 * se <= LIMIT else "fail" if b - 2 * se > LIMIT else "unsure"

def link_at(steps, t0, t1):
    # lowest link rate over [t0, t1]
    rates = [r for t, r in steps if t <= t1]
    before = [r for t, r in steps if t <= t0]
    inside = [r for t, r in steps if t0 < t <= t1]
    return min(([before[-1]] if before else []) + inside) if rates else None

tally = collections.Counter()
for run in sys.argv[1:]:
    cond = run.rstrip('/').rsplit('-', 1)[-1]
    for j in glob.glob(f"{run}/*-gate_rep*.json"):
        c = json.load(open(j))
        base = j[:-5]
        steps = [(int(a) / 1e6, int(b)) for a, b in csv.reader(open(base + '.link.csv'))]
        abr = c['method'].split('-')[0]
        playing, probes = None, collections.defaultdict(list)
        current = {}
        for l in open(base + '.player.jsonl'):
            d = json.loads(l)
            if d['event'] == 'rendition': playing = d['bitrate']
            elif d['event'] == 'probe_object':
                key = d['track']
                lst = probes[key]
                if not lst or d['sent_us'] - lst[-1][-1]['sent_us'] > 1.5e6:
                    lst.append([])
                lst[-1].append({**d, 'playing': playing})
        for track, groups in probes.items():
            rate = int(re.search(r'-r(\d+)', track).group(1))
            for objs in groups:
                objs.sort(key=lambda o: o['sent_us'])
                L = objs[0]['playing'] or 500000
                t0, t1 = objs[0]['sent_us'] / 1e6, objs[-1]['sent_us'] / 1e6
                link = link_at(steps, t0, t1)
                if link is None: continue
                if c.get('cross', 'none') != 'none': link /= 2
                room = (link - L) / rate
                truth = 'pass' if room >= 1 else 'fail' if room < 0.9 else 'either'
                nbytes = sum(o['bytes'] for o in objs)
                planned = rate / 8  # 1 s probe
                sent = [o['sent_us'] / 1e6 for o in objs]
                arr = [o['arrived_us'] / 1e6 for o in objs]
                send_span = max(sent[-1] - sent[0], 1e-3)
                recv_span = max(max(arr) - min(arr), 1e-3)
                send_rate = nbytes * 8 / send_span
                recv_rate = nbytes * 8 / recv_span
                old = 'pass' if nbytes >= 0.9 * planned and recv_rate >= 0.95 * send_rate else 'fail'
                new = trend(sent, [a - s for s, a in zip(sent, arr)]) if nbytes >= 0.9 * planned else 'fail'
                for judge, v in (('old', old), ('new', new)):
                    tally[(abr, cond, judge, truth, v)] += 1

for abr in ('swma', 'throughput'):
    for cond in ('base', 'loss', 'cross'):
        n = sum(v for k, v in tally.items() if k[:3] == (abr, cond, 'old'))
        if not n: continue
        nt = {t: sum(v for k, v in tally.items() if k[:4] == (abr, cond, 'old', t)) for t in ('pass', 'fail', 'either')}
        row = [f"{abr:10} {cond:5} n={n:4} (room {nt['pass']}, no room {nt['fail']}, edge {nt['either']})"]
        for judge in ('old', 'new'):
            wp = tally[(abr, cond, judge, 'fail', 'pass')]
            wf = tally[(abr, cond, judge, 'pass', 'fail')]
            un = sum(v for k, v in tally.items() if k[:3] == (abr, cond, judge) and k[4] == 'unsure')
            row.append(f"{judge}: wrong pass {wp}, wrong fail {wf}, unsure {un}")
        print(' | '.join(row))
