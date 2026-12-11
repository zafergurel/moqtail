# Probe tracks study: project notes

The study's journal: where it stands, what was decided and why, what's open, and what each run
found. Plans: `dev/probing-plan.md` (part 1), `dev/probing-study-2-plan.md` (part 2).

How to keep it:

- **Status** is rewritten whenever it changes.
- **Decisions** get a new entry for every choice of method, with the reason and the evidence.
  An entry that's overturned stays, marked as replaced, with a pointer to the newer one.
- **Open items** get anything open as soon as it comes up. A finished item moves to
  **Findings** or **Decisions**.
- **Findings** hold what the runs showed, by topic, with the run names.
- **Journal** gets one line per day of work.

## Status

As of 2026-12-12.

- **SWMA's two probe triggers are measured apart (D20, `trig-*`):** the stuck timer is what cuts
  time below fit (D −52 %, B −32 %); the gate cuts stalls and lifts MOS on A and B, and blocks
  the only wrong ups SWMA made (with a competing flow), at the cost of time below fit. See
  findings, "SWMA's probe triggers apart".

- **Part 1** is done, tagged `probing-study-1` on the `zafergurel` fork, and its raw results are
  backed up. Its reported results stand as run: one stream per probe, the rate judge, three
  passes, and the player's FETCH-trained model deciding. See D1 and D7 for how to state that.
- **The probe method** is final for part 2 (see "The final probe method" below). One choice is
  open: the confirming probe (D9).
- **Part 2** has started. `pilot6-base` (the final method, SWMA's backoff fix, live delay) is
  scored. It found a scorer bug that miscounted wrong up-switches in every browser-player run,
  part 1's phases 4 and 5 included. Fixed, the stored results rescored, and part 1's tables,
  the deck, the technical report and the draft corrected.
- **Probes' delay cost on trace D** fails criterion 3 and is accepted and stated (D14).
- **A is built** (`experiment.sh --load`, `load_result.py`, `sample_host.py`, the client's
  per-viewer load report). The first A2 pass (`a2-pass1`) was stopped: the load client on hp,
  not the relay, sets the limit near 60 viewers (see findings).
- **B's rules are built:** dash.js's throughput rule and LoL+ (`player/dashjs.ts`), on a base
  shared with SWMA (`player/controller.ts`), and run in the player (`rules-smoke2`). LoL+ flaps
  on the player's short live buffer; kept as dash.js (D16).
- **The relay host's ACPI interrupt storm is stopped** (GPE 0x69 disabled until the next
  reboot; see findings). It was the load test's limit, not the client or the relay.
- **hp's adapter drops are explained and fixed:** hp's CPU deep sleep (C2, C3) wakes too late
  for the relay's bursts. The load test keeps hp out of deep sleep (32aec294) and counts NIC
  missed packets as the tester's limit (9e57d58c).
- **`a2-pass2` measured the test bed, not the relay:** 390 to 400 viewers for every schedule,
  set by the 1,000-packet direct queue of the root HTB on the relay host's NIC (see findings).
  The relay used under 1 % of a core per 10 viewers, spread over 12 threads. On the user's
  decision, a load test now takes the root HTB off for its run and puts it back (D17).
- **A2 is a sweep, then a per-core limit (D18):** `a2-sweep` is done: every schedule served
  every load from 50 to 500 viewers in all 3 reps. The relay's CPU grows linearly, to 84 % of one
  core at 500 viewers without probes; probes add 3 (aligned), 16 (staggered) and 28 (every2)
  points there, but the default limits refused most aligned and every2 probes (see findings).
  On the user's decision, both sweeps stay in the results (D19): limits off for what a probe
  costs, default limits for how the relay's probe limits keep it scaling and bound what a flood of
  probe requests (a DoS) can take. `a2-sweep-off` is done: without limits, every2 doubles the relay's
  CPU at 500 viewers (+100 points), and aligned fills the 1 Gbps link and fails at 500 (see
  findings). Next: the relay's limit pinned to one core, with a small-object track.

## Open items

### Before part 2

- [ ] D9: the confirming probe, the user's decision.
- [ ] Score `pilot6-base` against the pilot's criteria (plan, "Pilot"): time below fit, wrong
      ups, MOS, probe bytes, live delay p95 while probing against not. Compare with
      `pilot5-base` and `pilot4-base`.
- [ ] Open decision: B's run budget.

### Part 2 work

- [ ] The relay's scaling with cores, a model parameter (the user, 2026-12-05): one core cost
      0.088 % of a core per 1 Mbps viewer against 0.167 % on all 12 threads, so cores add
      capacity with diminishing returns. `--relay-cpu` takes a list of physical cores;
      Done: each added core costs about 7 % more CPU per viewer (1.08 at 2 cores, 1.14 at 3;
      model section 3.2). Viewer capacity past one core is hp's limit, not the relay's: hp
      missed packets in 5 of 7 trials at 1,280 viewers or more. Needs a second tester host.
- [x] A capacity search ended on one viewer that failed to connect (`a2-core2-100k30` rep 1
      at 155 viewers, the relay at 11 %). The user's decision: one failed connection doesn't
      fail a trial; two do.
- [ ] Model of probing's share of relay load under an ABR: draft for the user's review in
      `dev/probing-abr-load-model.md` (λ measured from `pilot6-base`; its section 8 has the
      decisions). The first notes:
  - Real-data λ (the user, 2026-12-06): no new load test; α and κ come from A2, λ and b from
    real sessions. Candidate: Stanford Puffer (`video_sent`: per-chunk format and
    `delivery_rate`, live TV, since 2019). Replay the player's probe rules offline over each
    session's throughput, then apply the model. Catch: an app-limited rate hides headroom above
    the current rung. Licence not stated. One day downloaded to hp (the user's approval):
    `~/projects/moqtail-probing/puffer/2026-11-29T11_2026-11-30T11/`, 14 GB unpacked. First
    look: 2,673 sessions, 44,639 streams, 7,899 watch hours, 494 streams at once (median
    minute), 688 at most. Stream length deciles 3–680 s: most streams are channel surfing.
    7 channels, 10 rungs each, 0.15–4.6 Mbps. 91 % of chunks at the top rung; 7.7 % below it
    with a delivery rate past the next rung / 0.9. Next: replay the probe rules per stream.
    Replay plan, reviewed: keep Puffer's own rung choices and add our probes on top (an
    upper bound); probes fire on 'gate' as well as 'stuck'; bracket capacity between
    size / (ack − sent) and `delivery_rate`; judge with part 1's measured error rates, not a
    clean threshold; cost probes per object and packet; `pilot6-base` predates ff08b858, so
    the Python port is checked against a short new run of the current player.
    Missed up-switch spots (first pass, scratch script): below the top for 10 s, throughput
    (`delivery_rate`) ≥ next rung / 0.9, no move up. Puffer's buffer sits at its 15 s cap,
    so it can't mark spots; its ABR changes rung almost every chunk, so "10 s on one rung"
    is never met. Result: 1,700 of 44,639 streams, 65 of 696 h below top; one probe per 10 s
    gives 4.1 probes per watch hour, 19 starting per minute (median), 142 at most, up to 21
    in one second. The 21: distinct sessions, 20 on `fox`: a shared channel event puts
    viewers in step (cause not checked yet).
    Built (the user, 2026-12-06): `scripts/probing/analysis/puffer_replay.py`, model doc
    section 9. Takes only each viewer's network and timing from Puffer and runs our player
    (SWMA + gate and stuck probes) on it; overlaying Puffer's own rung choices failed, as Puffer
    switches every chunk and picks lower rungs for picture quality. Results: 33–38 probes per
    watch hour, 64 % in a stream's first 2 min (the climb); probing 0.3–0.5 % of relay CPU;
    an 8-core relay carries ~1,230 viewers (media-bound); the limit of 64 refuses nothing to
    1,645 viewers (3.5 % in step) and fails past ~3,300 (> 20 %, retries pile up). Sizing: one
    probe slot per 25 viewers a relay carries. Puffer's `logs/expt_settings` holds a
    `secret_key` field: cite the dataset, don't republish its files.
  - Relay CPU = N × (α·r + κ·λ). r is a viewer's mean media rate; λ is its probes a second;
    α ≈ 0.164 % of a core per Mbps of media; κ ≈ 3.2–4.0 ms of CPU per `d1000-r1222223`
    probe, from `a2-sweep` and `a2-sweep-off`. A probe byte costs about 1.7–1.9 media bytes.
    Probing's share is κλ / (αr + κλ).
  - λ comes from the ABR: none at the top rung; one probe per rung climbed (startup, after a
    drop); and for a viewer whose capacity sits between rungs, failed probes repeated under
    backoff, about 1/g_max. Measure it per method and trace from part 1 and B's probe logs.
  - Check: staggered (λ = 0.1) predicts 17 % of CPU, against 19 % measured at 500 viewers.
  - Peaks: independent viewers have about Poisson(N·λ·d) probes at once; events that hit many
    viewers together (a shared bottleneck dropping, a stream starting) align them, and aligned
    is that bound. `relay_concurrent` caps the peak.
  - To validate: a load schedule that replays the probe times of ABR sessions, predicted
    against measured CPU. To split κ into a per-probe and a per-byte part: vary the probe's
    duration at a fixed probe rate.

- [ ] Work items 1 to 8 of `dev/probing-study-2-plan.md`.
- [ ] Live delay on trace A's drop: in `live-smoke` A rep 1, the link falls from 5 to 1.2 Mbps at
      60 s while SWMA plays 2 Mbps; SWMA goes down only at 80.8 s (the 15 s cool-off after its
      up at 50.2 s), stalling all along, and the 2 Mbps track's delay grows to 10 s: nothing
      drops the backlog, and the player plays it out. Session p95 is then 8–10 s, set by this
      drop, not by probes. Decide how to score delay cost: per the plan's criterion 3, on trace
      D only, or as p95 while probing against the seconds around it, excluding congestion.
- [ ] Split wrong up-switches into probe errors and timing (the link dropped between the decision
      and the switch landing).
- [ ] Move the pilot scoring (`pilot_sessions.py` and the P.1203 run) into the repo's scoring
      scripts (part 2 work item 8).
- [ ] Move the replay scripts (scratchpad `replay.mts`, `pup.mts`, `fetch_expiry.py`) into
      `scripts/probing/analysis` if they're used again.

### The judge

- [ ] Validate the trend judge on a real jittery path (Wi-Fi).
- [ ] Find why `p4d-bytes` passed 7 of 28 probes from 2 Mbps on the 3.8 Mbps link (`p4m-bbr`,
      same rate rule without the byte check: 1 of 28). Its logs can't tell: a pass records
      next / 0.9, not what the probe measured. The play page now logs every probe object
      (`probe_object`), so later runs can be judged offline.
- [ ] Lower-envelope trend (minimum delay in 8 slices, then the same fit): with synthetic 30 ms
      jitter, 11 wrong passes and 151 wrong fails against 27 and 211 for the fit through every
      object, but more unsure (1623 against 1293). It doesn't fix the loss and Cubic cases.
      Decide with the real jitter runs (`p4d-trend-j30/90`), which have run. Script: scratchpad
      `envelope.py`.
- [ ] A probe that stalls, then bursts: `p4d-trend-j0` rep 5, from 2 Mbps on 3.8 Mbps (no room).
      5 objects on time, nothing for about 550 ms, the held objects together, then a delay that
      drains (546 ms down to 92 ms). The fit falls (slope −0.26), so it passed. Likely the
      head-of-line shape that `g1` removes (D3); check whether any `g1` run shows it. Comparing
      the floor at the probe's ends catches it but fails far more probes with room under jitter
      (535 wrong fails at 30 ms against 211). Script: scratchpad `ends.py`.
- [ ] One unexplained `g1` wrong pass remains.
- [ ] If the judge changes again, update the draft's probe rule.

### Part 1

- [ ] Part 1 never used `g1`: its probe names carry no `-g`, so each probe was one group on one
      stream (phase 0 `b…-d…`, phases 1 and 2 `d…-r…`, phase 4 `d1000-r…`; phase 3 not
      recorded). `g1` changes what goes over the link, so it can't be re-judged offline: showing
      it for part 1 means rerunning cells, the loss cells first (`p2-loss`, 241 sessions, under an
      hour). Only when agreed.
- [ ] Put the re-judged verdicts into part 1's phase 1–3 tables, if wanted (minutes, from the
      logs). A full part 1 rerun would take about 37 h (phases 1–3 about 18 h, 4–5 about 19.5 h).
- [ ] Update the technical report artifact with the 1 → 2 Mbps phase 1 results.
- [ ] Tag the paper and the draft at the part 1 state. Only when asked.

### Paper and draft

- [ ] Split track's smoothness from its caution: how much of the stall and switch gap over FETCH
      comes from climbing less (38 against 122 up-switches), from the phase 4 logs.
- [ ] Restate the draft's player paragraph to match D13 (it says half the switches and a third
      less stall time, which stands, but not that the viewer sees no difference).
- [ ] Write the story: pacing works (part 1); the rate judge's failures (a probe cut short reads
      as fast; live counted in passes; no window or grace holds on jittery paths); the
      delay-trend judge with a confidence bound and an unsure answer (D1); one stream per object
      (D3); refusals (D4); two passes as a confident judge (D5); the model misreading track
      passes (D6); frame-shaped probes (D11). Results: the `p4d-*` runs, the jitter runs and the
      part 1 re-judge.

### Housekeeping

- [ ] `spread` is public API: run `npm run docs:build` and check the generated reference.

## Decisions

D1 to D19 are cited above; their entries were removed with the rest of this section in
e9cea2b0 and are in git history before it.

### D20. Measure the gate and the stuck timer apart (2026-12-11)

`pilot-base` to `pilot6-base` ran only SWMA alone against SWMA with both triggers (gate +
stuck), so neither trigger's own effect was known. On A, B and D SWMA alone made no wrong
up-switch (fixed scorer), so the gate's purpose, blocking an up that a burst fooled SWMA into,
was never tested. The harness rules now take `-gate` and `-stuck` beside `-probe`
(`controller.ts`, `play.ts`, `experiment.sh`; checked in `swma.check.ts`); with the gate off an
up SWMA wants switches at once. Four arms (`swma`, `swma-gate`, `swma-stuck`, `swma-probe`), 5
sessions a cell, BBR, part 1's ladder, as `pilot6-base`. Stuck question: traces A, B, D
(`trig-base`). Gate question: the conditions the part 2 plan lists for wrong ups, all of which the
harness already had: 1 % loss (`trig-loss`, `--losses 1`), one TCP Cubic flow (`trig-cross`,
`--cross tcp`) and trace B's drops (in `trig-base`). hp kept out of deep sleep for the runs
(`cpupower idle-set -D 10`, re-enabled after); GPE 0x69 on the relay host still disabled.
Scored with `scripts/probing/analysis/trigger_arms.py`.

## Findings

### Part 1 checks

- The final phase 4 and 5 runs (`p4m-*`, `p5-*`) have no `track` wrong up-switch. The 0.4 to 0.6
  on trace D came from the superseded first phase 4 run (`p4-bbr`, `p4-cubic`). With the new
  judge on trace D (`p4d-judge`, 10 sessions): still none.
- Byte-check judge on trace D (`p4d-bytes`, 10 sessions): no wrong up; from 0.5 Mbps 25 pass, 2
  fail (part 1's `p4m-bbr` 14 / 2).
- Wrong fails left with the trend judge, `p2-delay` (45) and `p2-loss` (47), come from the
  transport, not the judge, and both fail safe. `p2-delay`: all Cubic at 300 and 600 ms RTT (BBR
  passes every one); the delay jumps about 110 ms while Cubic's window grows, then drains, so the
  link has room the transport can't use within the probe. The rate judge failed these too.
  `p2-loss`: a lost packet holds up the probe's stream for about an RTT, so objects arrive late
  in a run and the delay saw-tooths; Cubic at 5 % loss delivered no probe data (60 of 60).
- Part 1 run times: phase 0 0.25 h, 1 6.8 h, 2 4.6 h, 3 6.2 h, 4 8.4 h, 5 11.1 h.

### The pilot with the final method (`pilot5-base`)

SWMA without and with probes (S + G), 5 sessions a cell, BBR, part 1's ladder, start at the
lowest rung. Seconds below fit; wrong ups a session (fixed scorer); mean Mbps.

| Trace | No probes     | Probes        |
| ----- | ------------- | ------------- |
| A     | 69.7, 0, 1.06 | 56.3, 0, 1.07 |
| B     | 73.0, 0, 1.69 | 76.0, 0, 1.47 |
| D     | 86.2, 0, 1.25 | 45.2, 0, 1.58 |

- Probes helped on D (time below fit −48 %, no wrong up) but hardly on A (−19 %) and not on B.
  `pilot4-base` (the looser judge) had −47 % on A, with 0.3 wrong ups a session.
- The judge was right: every veto on A and B came where the link carried the next rung but
  not with the 0.9 up margin (A 7 + 3 with no room, B 15 + 1); only one wrong veto, on D.
  Truth bands: room when the link is at least next / 0.9, none under next.
- The cause was SWMA: a pass didn't reset the failure count, so after earlier fails the
  confirming probe waited out the backoff (10 s after two fails) and the first pass expired.
  Trace A rep 3: fails at 29 and 36 s, a pass at 48 s, the next probe at 58 s. The library
  resets the count on a pass (`probe.ts`); SWMA now does too (de6a781f). `pilot6-base` reruns.
- SWMA without probes sometimes climbs on D now (26 and 50 s below fit in two sessions),
  unlike `pilot4-base` (117–119 s every time).

### Scorer bug: wrong up-switches judged at the wrong time

`player_result.py` judged each up-switch at the time of the switch before it, not its own
(`ups` took `a["at_us"]`). An up made after the link rose was judged against the lower link
before it, and the reverse. Fixed: each up is judged when it lands, with a test the old code
fails. Recounted from the logs (old → new wrong ups):

- Part 1 final phase 4 (`p4m-bbr`, `p4m-cubic`, `p4m-bbr3`): FETCH 2/4/5 → 0/0/0; track 0 → 0.
- Part 1 phase 5 (`p5-quic-bbr3`, `p5-tcp`): FETCH 10/2 → 2/0; track 0 → 0.
- Superseded first phase 4 (`p4-bbr`, `p4-cubic`): 54/48 → 37/30; track still has most.
- Pilots: `pilot4-base` 3 → 1; `pilot5-base` 6 → 0; `pilot6-base` 10 → 0.
- `p4d-*`: 0 before and after.

So part 1's "track has fewer wrong up-switches than FETCH" mostly goes away in the final runs:
both are near 0 (FETCH 2 of 480 sessions). This was the open item where a recount from the logs
gave fewer than the scorer.

Rewritten (2026-12-04):

- Every stored cell JSON on hp and in the Mac backup (`~/development/moqtail-probing-results`)
  is rescored in place; only `up_switches` and `wrong_up_switches` change. The originals and
  each run's old `results.md` are in `<run>/orig-scorer/`. `results.md` is regenerated.
- `dev/probing-plan.md`: the three phase 4 tables, the 240-session test (wrong ups 0 / 0) and
  the phase 5 tables (`fetch` 0, 2, 0; against QUIC BBRv3 −0.03, p 0.47; against TCP 0.00).
  The first run's `track` wrong ups are 0.4 to 1.4 a session (was 0.4 to 2.0), so its
  finding stands. `dev/probing-phase4-sessions.md` regenerated (`p4_report.py`, with the
  stored MOS: P.1203 doesn't use the count).
- `dev/probing-study-2-plan.md`: the pilot table (A with probes 0.3 a session in every pilot).
- The deck (phase 4a, 4b, track vs FETCH, verdict, phase 5a, 5b, conclusion) and the technical
  report: "track never switches up wrongly" became "neither method does" (phase 4) and "rare
  for both" (phase 5). The scratchpad deck copy is stale: read the artifact before republishing.
- The draft (branch `implementation-experience`, PR 1): the same two claims.
- Phase 3 is unaffected: `trace_result.py` judges each switch at its own time.

### The pilot with the backoff fix (`pilot6-base`)

SWMA without and with probes, 5 sessions a cell. Seconds below fit; wrong ups (fixed scorer);
stalled s; mean Mbps.

| Trace | No probes           | Probes              |
| ----- | ------------------- | ------------------- |
| A     | 68.7, 0, 21.2, 1.09 | 47.2, 0, 16.8, 1.13 |
| B     | 94.4, 0, 1.8, 1.44  | 71.9, 0, 12.3, 1.76 |
| D     | 99.2, 0, 1.7, 1.14  | 41.8, 0, 1.1, 1.61  |

- Probes now help on all three traces (time below fit −31 %, −24 %, −58 %), with no wrong up.
- B's stalls rise (1.8 → 12.3 s) with time above fit (2.5 → 14.8 s): the player is higher when
  B drops from 7 to 2 Mbps at 75 s, and SWMA's down takes time. Not a probe error.
- Live delay on D: p95 while probing 414–726 ms against 190–219 ms otherwise (all 5 sessions);
  session p95 240–290 ms against 149–195 ms without probes. Criterion 3 (at most 100 ms of p95)
  fails. A probe that finds no room fills the bottleneck queue (300 ms here) until it ends; the
  relay's low priority can't prevent it, as the queue is on the link. `live-smoke` on D showed
  only +50–75 ms (2 sessions, before the backoff fix). Accepted and stated (D14).

### SWMA's probe triggers apart (`trig-base`, `trig-loss`, `trig-cross`, 2026-12-11)

180 sessions, none failed, 6.1 h. 5 sessions a cell, so differences of a few seconds are noise.
Full tables: `trigger_arms.py report` over the three runs. Seconds below fit / MOS / stalled s
(with a competing flow a rung fits within half the link):

| Condition | Trace | SWMA             | + gate           | + stuck          | + both           |
| --------- | ----- | ---------------- | ---------------- | ---------------- | ---------------- |
| base      | A     | 42.3, 2.02, 17.6 | 73.4, 2.59, 3.9  | 41.7, 2.26, 19.6 | 45.7, 2.35, 21.5 |
| base      | B     | 87.3, 2.86, 2.5  | 82.5, 3.35, 0.5  | 59.2, 2.64, 17.0 | 63.2, 2.55, 20.5 |
| base      | D     | 93.9, 3.51, 0.8  | 93.7, 3.50, 0.0  | 44.8, 3.47, 2.1  | 39.6, 3.66, 1.0  |
| loss 1 %  | A     | 47.1, 2.03, 17.7 | 71.1, 2.51, 4.7  | 37.9, 2.15, 17.3 | 44.9, 2.33, 17.6 |
| loss 1 %  | B     | 84.3, 2.86, 2.3  | 83.3, 3.16, 0.9  | 62.3, 2.64, 23.1 | 70.3, 2.55, 16.9 |
| loss 1 %  | D     | 93.6, 3.33, 0.8  | 94.0, 3.50, 0.2  | 56.8, 3.29, 2.0  | 52.5, 3.31, 1.7  |
| TCP flow  | A     | 5.9, 1.94, 23.8  | 20.0, 1.79, 14.7 | 13.3, 1.95, 21.3 | 19.6, 1.84, 13.7 |
| TCP flow  | B     | 24.0, 1.83, 20.0 | 62.7, 2.01, 8.3  | 15.5, 1.93, 14.6 | 55.8, 2.08, 8.6  |
| TCP flow  | D     | 31.3, 2.01, 8.7  | 86.9, 2.09, 4.7  | 20.0, 2.09, 9.9  | 84.2, 1.94, 7.3  |

The stuck question (episodes of at least 10 s below fit, base):

- The stuck timer is what gets SWMA unstuck. On D every SWMA-alone episode lasted the session
  (5 of 5 still stuck, 94 s); with the stuck timer 10 of 11 ended in a probe-led up, mean 20 s.
  On B 11 of 11 ended in a probe-led up (27 s against 44 s alone, where 5 of 10 ran to the end).
  On A the episodes end when the link falls (5 of 6 alone) and the timer ends 3 of 9 itself.
- Probe-led ups were never wrong with the stuck timer alone (0 of 28 base, 0 of 26 with loss);
  with both triggers, 2 of 14 on A and 1 of 13 with loss on A were wrong.
- Stalls in the 10 s after a probe-led up: 0 to 4.3 s in all per cell for the stuck timer alone,
  7 to 17 s with both triggers on A and B. The stuck arms stall more over the session on B
  (2.5 → 17 s): the player is higher when B drops from 7 to 2 Mbps at 75 s, as in `pilot6-base`.
- SWMA never ended an episode itself on A, B or D (base): its own ups land while it is still
  below fit, or not at all.

The gate question:

- SWMA alone made no wrong up on any trace at baseline or with 1 % loss (0 of 95 ups in the
  SWMA-alone and stuck arms). Trace B's drops and 1 % loss don't fool it. Only the competing flow did: 2 of 4
  ups on A and 1 of 8 on D (stuck arm) were wrong. With the gate none got through.
- The gate's cost there: with the TCP flow it vetoed nearly every up SWMA wanted that fit the
  half-link share (B 13 of 15, D 5 of 5, A 4 of 7), so time below fit rose (B 24 → 63 s, D 31 →
  87 s). The probe sees the competitor's window, not the fair share, as the plan predicted.
- At baseline and with loss the gate vetoed no right up (1 of 79 wants, B with loss and both
  triggers); it delayed each by 3.6 to 5.3 s (two passes in a row). 1 % loss didn't fail probes.
- The gate's clearest effect is stalls, not wrong ups: base A 17.6 → 3.9 s, B 2.5 → 0.5 s; TCP
  flow A 23.8 → 14.7, B 20.0 → 8.3, D 8.7 → 4.7; MOS +0.57 on A and +0.49 on B. Its ups were right
  when they landed, so the fit-based wrong-up count misses this: SWMA alone climbs to rungs the
  link carries just before it falls (A at 60 s, B at 75 s), and the gate's ~5 s delay and fewer
  ups (A: 5 against 10) keep it lower when the drop comes. On A it also stays below fit longer
  (42 → 73 s).
- Both triggers together interfere: the stuck timer takes the probe slot between a gate pass
  and its confirming probe, and `#passed` holds one target, so on base A the both-arm had no
  gate want at all and on D 3 of 5 gate wants ended without a verdict. The both-arm's stalls
  follow the stuck arm's, not the gate's.

Live delay p95 while a probe runs against the 5 s around it (mean of session p95s): on D 364–777
ms against 202–244 ms for the stuck and both arms (as `pilot6-base`, D14); gate probes cost
nothing visible (120–166 against 142–215 ms; a gate probe runs only when SWMA's estimate already
says there is room). On A and B the stall backlogs (several seconds) set both numbers, so the
comparison says nothing there; with the TCP flow the competitor's queue does.

### The first A2 pass (`a2-pass1`, stopped)

Cubic, default limits, no probes: 10, 20, 40 and 60 viewers passed; 80 failed (75 late) and 70
failed (23 late). Every viewer's live p99 rose together (4.5 ms at 40, 39 ms at 60, up to
520 ms at 80), not with its position, so the relay's fan-out isn't serializing them. The relay
used 7 to 14 % of one core with processing p99 under 1.3 ms; the load client's CPU grew faster
than its viewers. So the limit is the tester's, and the pass was stopped after the no-probe
cell. hp's NIC carried 82 Mbps against the relay's 89 at 80 viewers: something was resent.

### Where the load test's delay comes from (2026-12-04)

80 viewers, Cubic, no probes, by hand (scripts `split.sh`, `where.sh` in the scratchpad):

| Setup                                   | p99, median viewer | p99, worst viewer |
| --------------------------------------- | ------------------ | ----------------- |
| hp, one client process                  | 44.5 ms            | 322 ms            |
| hp, 2 processes of 40                   | 179 ms             | 1,029 ms          |
| hp, 4 processes of 20                   | 272 ms             | 4,112 ms          |
| relay host itself, loopback             | 1.6 ms             | 1.7 ms            |
| hp, one process, 8 tokio workers, later | 4.4 ms             | 33 ms             |
| hp, one process, 2 tokio workers        | 11.6 ms            | 52 ms             |

No object was lost. The relay is fine over loopback, and splitting the client makes it worse,
so neither the relay's fan-out nor a lock in the client is the cause. The same load varied
tenfold from run to run.

The cause: an ACPI interrupt storm on the relay host (an HP ZBook 17 G5, BIOS Q70 01.25.00 of
2023-06-26). GPE 0x69, handled by a `_L69`/`_E69` method in its DSDT, fired about 4,100 times
a second on CPU 0 (2.37 billion in all), and `kacpi_notify` workers took about 30 % of that
core. The NIC's interrupt moves between cores; when it lands on CPU 0 its packets wait behind
the storm. With the user's approval the GPE was disabled on 2026-12-04
(`echo disable > /sys/firmware/acpi/interrupts/gpe69`, until the next reboot): ACPI
interrupts fell to about 10 a second, and 80 viewers from hp went to a p99 of 11.0 ms for the
median viewer and 11.8 ms for the worst (the tail of 33 to 322 ms is gone). The median moved
from about 2 to 8.6 ms with no spread, which is the hosts' clock offset; each relay start's
baseline absorbs it. `experiment.sh` now measures the ACPI interrupt rate at the start of
every run: it warns over 500 a second, and a load test refuses to start.

Part 1: at 2.37 billion interrupts and about 4,100 a second, the storm had run for about 6.7
days, so it likely started around 2026-11-27, during phase 4, if its rate was steady (not
known). It needs many connections at once to show: with it running, 5 to 20 viewers had a p99
of 1.5 to 2.4 ms. Part 1 had one subscriber of at most about 10 Mbps behind a 100 ms, 300 ms
queue link, so the storm added at most a few ms of jitter there, within the clock offset
between the hosts, and hit every method alike.

### The load test's limit after the storm: packet loss on the LAN (2026-12-04)

With the ACPI storm stopped, `a2-pass1b` still failed 80 viewers (74 late; 10 to 40 passed) and
was stopped. By hand (scratchpad `loss.sh`, `quic.sh`, `quic30.sh`):

- The relay's API (`state`) shows real QUIC loss: about 470 lost packets a second over 80
  viewers in a 120 s run (about 6 %), about 3 congestion events a second per viewer, the
  congestion window held near 6 KB (under two 4 KB objects) and an RTT of 2 to 4 ms on a LAN.
  In 25 s runs, 446 and 711 packets: the rate varies run to run, and so does the p99 (6.8 to
  114 ms for the median viewer).
- No counter on either host sees the drops: not the relay host's root qdisc (an HTB with a
  1,000-packet direct queue, whose 3.1 million drops didn't move), its NIC, hp's NIC, hp's UDP
  buffers or hp's input backlog (`softnet_stat`).
- A smooth iperf3 UDP stream from the relay host to hp loses 0.14 % at 90 Mbps, over hp's USB
  adapter and over its Wi-Fi alike, none at 10 Mbps and none from hp to the relay host. All of
  it is hp's socket buffer (`UdpRcvbufErrors` rose by exactly the loss): an iperf3 artifact,
  not path loss. hp has no other wired NIC: its second interface is Wi-Fi.
- QUIC's loss isn't false loss from a tight threshold on a sub-ms LAN: with the study's 100 ms
  round trip added (delay only), 80 viewers still lost about 170 packets a second, and p99 rose
  to 0.9 to 2 s.
- Over loopback on the relay host, 80 viewers for 120 s lost no packet, had no congestion
  event and a p99 of 1.7 ms. So the relay and its QUIC stack are clean; the loss is after the
  relay host's NIC (the wire, hp's USB adapter, or hp's receive path), and nothing counts it.
  hp's client also uses about a core at 80 viewers (a 1 GHz laptop CPU); the relay host's
  client used far less for the same load.
- The cause: hp's USB adapter (Realtek RTL8153, `r8152` driver v1.12.13, firmware
  rtl8153a-4 v2) drops them. With `ethtool` installed on hp (the user's call), its `rx_missed`
  counter follows QUIC's lost packets: 3,589 against 3,541 at 30 s, 20,969 against 20,828 at
  60 s, 38,494 against 38,450 at 90 s. Its receive ring is 100 packets (the maximum is
  4,096); the relay's bursts to 80 connections overflow it. `rx_missed` isn't in
  `/sys/class/net/*/statistics`, which is why no host counter saw it.
- Raising the ring to 4,096 (`ethtool -G enx00e04c6807d6 rx 4096`, until hp's next reboot)
  didn't help: 39,154 missed against 38,983 lost at 90 s, p99 84 ms for the median viewer.
  The chip drops before the driver's ring. Both times the loss and the client's CPU jumped
  between 30 and 60 s (34 % to 104 % of a core). The user will wire a Mac as another client.

- The cause is hp's CPU sleep, not the adapter (2026-12-04; scratchpad `hpnic.sh`, 80 viewers
  for 60 s, the 4,096 ring kept). hp's C3 takes 1,048 µs to wake: at 1 Gbps that's 125 KB,
  while the relay sends a 330 KB burst per frame (80 copies of 4,125 bytes). The chip's FIFO
  fills before the CPU collects it.

  | Run                                                              | `rx_missed` |   QUIC lost | Median viewer p99 |
  | ---------------------------------------------------------------- | ----------: | ----------: | ----------------: |
  | As is, twice                                                     | 807; 14,681 | 807; 14,653 |   5.8 ms; 78.3 ms |
  | USB 3 link power saving off                                      |      32,394 |      32,320 |           83.3 ms |
  | C2 and C3 off, twice                                             |        0; 0 |        0; 0 |    4.5 ms; 4.4 ms |
  | As is, same rate in quarter-size bursts (1,031 bytes every 8 ms) |           0 |           0 |            6.7 ms |

  Part 1 isn't affected: one viewer's bursts are a few KB.

### `a2-pass2` and the relay host's qdisc (2026-12-05)

`a2-pass2` (Cubic, default limits, hp out of deep sleep): capacity 400 with no probes, 400
staggered, 390 aligned, 390 every2 (cost 0 to 3 %, within the search's 5 %). Every failure was
"late", never lost objects. At 400 viewers the relay used 66 to 96 % of one core, spread evenly
over its 12 tokio workers (about 7 % each at 320), on a 12-CPU host; hp's client used about 16 %
of each of its 8 workers. So neither CPU was the limit.

By hand (scratchpad `edge.sh`, 80 s, 20 s warm-up, hp out of deep sleep):

| Viewers | hp `rx_missed` | Relay qdisc drops | QUIC lost | Congestion events | Viewer p99, median / max |
| ------: | -------------: | ----------------: | --------: | ----------------: | -----------------------: |
|     360 |              0 |             1,859 |       337 |               182 |           13.4 / 13.9 ms |
|     420 |              0 |            88,282 |    16,623 |             7,231 |           49.8 / 84.5 ms |

The relay host's NIC has a root HTB (`tc_qdisc.sh` adds it, `default 0`, and the harness's
purge removes only its own class). Unclassified traffic, which is all of the relay's in a load
test, goes to HTB's direct queue: a FIFO of `direct_qlen 1000` packets. Each frame is one
4,125-byte object to every viewer, about 3 packets each, sent back to back: past about 350
viewers a frame's burst no longer fits in 1,000 packets, and the tail is dropped. QUIC
recovers it (no object lost) but late. A host without the HTB would use its default qdisc
(`fq_codel`, 10,240 packets) instead. Part 1 isn't affected: its traffic was shaped in the
harness's own class, and one viewer's burst is a few packets.

With the HTB off (`fq_codel`, 10,240 packets, ECN on), by hand:

| Viewers | hp `rx_missed` | Qdisc drops | QUIC lost | Congestion events | Viewer p99, median / max |
| ------: | -------------: | ----------: | --------: | ----------------: | -----------------------: |
|     420 |              0 |           2 |         0 |             5,480 |           13.8 / 16.4 ms |
|     640 |            304 |           8 |        26 |            18,766 |           19.7 / 56.7 ms |

The congestion events without loss are `fq_codel`'s ECN marks. At 640 hp's adapter drops
again, now with its CPU out of deep sleep: hp, not the relay, will bound A2 near 640 viewers
(about 670 Mbps), and the tester check flags it.

The root HTB on the relay host's NIC also has a 7 Mbit class (1:1) for packets marked 1; it
isn't this harness's (mark 42), and the relay's traffic doesn't use it.

### `a2-sweep`: probe cost by load (2026-12-05)

Cubic, default limits, 3 reps per load, root HTB off, hp's CPU out of deep sleep. Every trial
served all its viewers. Relay CPU in % of one core (the host has 12 threads); "added" is over no
probes at the same load; viewer p99 is the median viewer's p99 over the baseline of the same
relay start. Medians over the reps.

| Viewers | none CPU | aligned added | staggered added | every2 added | none Mbps | Viewer p99 + ms (none / every2) |
| ------: | -------: | ------------: | --------------: | -----------: | --------: | ------------------------------: |
|      50 |     11.4 |          +1.6 |            +2.1 |         +8.5 |        51 |                     −4.5 / −4.8 |
|     100 |     20.1 |          +2.3 |            +3.1 |        +18.2 |       102 |                     −3.2 / −3.0 |
|     200 |     36.5 |          +2.6 |            +7.0 |        +25.8 |       205 |                     −0.2 / +0.3 |
|     300 |     52.8 |          +2.8 |            +9.8 |        +24.0 |       307 |                     +2.5 / +3.2 |
|     400 |     68.4 |          +3.0 |           +12.9 |        +25.0 |       408 |                     +5.0 / +5.5 |
|     500 |     83.5 |          +3.2 |           +16.1 |        +27.6 |       510 |                     +7.1 / +8.7 |

- Without probes the relay costs about 0.17 % of a core per 1 Mbps viewer. 500 viewers use less
  than one of its 12 threads, so the sweep doesn't reach the relay's limit.
- The relay's default `relay_concurrent: 64` refuses probes past 64 at once. Aligned starts all
  probes together: 33 % refused at 100 viewers, 87 % at 500. every2 runs about n/2 at once: 35 %
  refused at 200, 74 % at 500. Staggered (about n/10 at once) had none refused. So aligned's
  and every2's columns measure the limit at work, not what their probes cost.
- Staggered's cost is like-for-like and grows with load, to about 19 % more CPU at 500.
- The CPU figures repeat closely: the reps of a cell differ by under 1.2 points.
- The tester check flagged every 500-viewer trial and most 400-viewer trials: hp's adapter
  missed 9 to 225 packets out of millions (host CPU 13 to 24 %). No object was lost, but under the
  rule those trials count as the tester's limit. Results at 400 and 500 viewers are indicative.
- `load_result.py --summarize` prints only the by-load table for a sweep: the capacity table
  dropped tester-limited trials and reported a capacity below loads that were served.

### `a2-sweep-off`: probe cost without the relay's limits (2026-12-05)

The same sweep with `--limits off` (`relay_concurrent: 10000`, `relay_total_rate` 100 Gbps): no
probe refused. Medians over 3 reps; CPU in % of one core; Mbps is the relay's mean send rate.
The load probe is `d1000-r1222223-g1`: 1.22 Mbps for 1 s, every 10 s for aligned (all viewers in
the same second), every 2 s for every2 (spread out).

| Viewers | none CPU | aligned added | every2 added | none Mbps | aligned Mbps | every2 Mbps | Served      |
| ------: | -------: | ------------: | -----------: | --------: | -----------: | ----------: | :---------- |
|      50 |     11.4 |          +1.6 |         +8.6 |        51 |           56 |          81 | all         |
|     100 |     20.2 |          +3.1 |        +18.3 |       102 |          114 |         164 | all         |
|     200 |     36.5 |          +6.6 |        +38.7 |       204 |          228 |         332 | all         |
|     300 |     52.9 |         +10.6 |        +53.5 |       307 |          342 |         500 | all         |
|     400 |     68.8 |         +14.8 |        +75.0 |       408 |          456 |         668 | all         |
|     500 |     83.7 |         +17.3 |       +100.1 |       511 |          570 |         836 | aligned 0/3 |

- No probes: within a point of `a2-sweep`, so the two sweeps compare directly.
- every2 without limits doubles the relay's CPU at 500 viewers (+100 points, 1.84 cores); with
  the default limits it added 28 points, 74 % of its probes refused. All viewers were served
  either way: the relay host has 12 threads.
- aligned at 500 fails every rep (171 to 198 viewers late). In the probe second the relay needs
  the stream plus 500 × 1.22 Mbps, 1.12 Gbps: it sends 977 Mbps, the link's limit, for that
  second, and the stream objects queue behind the probes. At 400 viewers it needs 897 Mbps and
  fits (901 measured). The default limits held the same load at 518 Mbps and served everyone.
- The relay's CPU follows packets, not bytes: 19 to 22 µs per packet sent across none and
  aligned at 100 to 500 viewers, though probe packets are smaller (1,351 against 1,443 bytes).
  A correlation, not a controlled test: the single-core run checks it with small objects.
- The tester check flags most 400- and 500-viewer trials: hp's adapter missed 12 to 1,299
  packets, most under every2's 836 Mbps.

### The relay on one core (`a2-core-*`, 2026-12-05)

Cubic, no probes, the relay pinned to CPU 3 (`--relay-cpu 3`), 3 reps, capacity search.

| Run              | Track                  | Packets per object | Capacity                    | Relay CPU per viewer | CPU per object delivered |
| ---------------- | ---------------------- | -----------------: | --------------------------- | -------------------: | -----------------------: |
| `a2-core-100k30` | 100 kbps, 30 objects/s |                  1 | 1,415 [1,370–1,550]         |    0.053 % of a core |                  17.5 µs |
| `a2-core-1m30`   | 1 Mbps, 30 objects/s   |                  3 | ≥ 640 (the link at 1,000)   |    0.085 % of a core |                  28.3 µs |
| `a2-core-1m10`   | 1 Mbps, 10 objects/s   |                  9 | 320–640 (the link's bursts) |    0.070 % of a core |                    70 µs |

- One core costs about half the CPU per viewer of all 12 threads (0.085 % against 0.167 % for
  1 Mbps at 500 viewers): cores add capacity with diminishing returns. 2- and 3-core runs
  (`a2-core2-100k30`, `a2-core3-100k30`) measure how much.
- At 100 kbps viewers run late from 75–85 % of the core: the fan-out of an object has to finish
  before the next is due, and the bursts don't fit before the average does.
- The relay's cost is neither per byte nor per packet alone. `1m30` and `1m10` send the same bytes
  and packets a second, and differ by 20 %; `100k30` and `1m30` send the same objects and differ
  by 60 %. About 11 µs per object delivered to a viewer plus 6.5 µs per packet fits all three.
- `1m10` fails at 640 viewers with the relay at 45 %: each 12.5 KB object goes to 640 viewers
  as an 8 MB burst, 64 ms on the 1 Gbps link, over the 50 ms delay bound. The link's
  serialization of a fan-out burst, not the relay.

### The load test smoke run (`load-smoke`)

Cubic, default limits, no probes and aligned probes, 10 and 20 viewers, 40 s trials (10 s
warm-up). Every trial passed with no lost object; baseline live p99 1.5 ms (median 1.1 ms: the
hosts' clocks agree). At 20 viewers the relay used 4 % of one core and sent 21 Mbps (22 Mbps
with probes, 39 Mbps p95 when 15 probes ran at once); the client on hp used 10 % of one core.

Expectation for A2: at about 0.2 % of a core and 1 Mbps a viewer, the 1 GbE link reaches hp's
80 % limit (about 750 Mbps) near 700 viewers, long before the relay's CPU. Capacity would then
be set by the link, not the relay, and probes would cost capacity mostly by their bytes. If
the first A2 cells show that, drop the viewers' rendition to 0.5 Mbps (or lower) so the object
rate, not the bytes, loads the relay. A1 runs on the same harness as single trials
(`--viewers N --max-viewers N`): relay CPU against Mbps with and without probes.

### The live delay measure (`live-smoke`)

Works (build e0ddc802, SWMA with probes, 2 sessions on A and D). Trace D: p50 110–117 ms on the
100 ms path; p95 235–295 ms; p95 while probing 261 and 334 ms against 210 and 261 ms otherwise,
so probes add about 50–75 ms of p95 there, within criterion 3's 100 ms. Trace A: see the open
item on its drop.

### The probe method on trace D

All 10 sessions per condition, BBR, no jitter / 30 ms / 90 ms / 1 % loss.

- `p4d-trend-j0/j30/j90` (trend judge, one stream per probe): no wrong up-switch. Wrong passes
  from 2 Mbps 1 of 22, 2 of 29, 2 of 19. From 0.5 and 1 Mbps: fail 1 / unsure 1, 0 / 1, 5 / 17.
  Time below fit 39, 41, 79 s. All 5 wrong passes have the head-of-line shape: the stream stalls
  (up to 400 ms between arrivals), then its objects come at once, faster than the link can carry.
- `p4d-fix-*` (`g1`, refusal fix, three passes, model): no wrong up-switch. Wrong passes from
  2 Mbps 2/1/0/2 of 27/14/16/39. Fail or unsure with room 2/1/11/0. Refusals 2/3/9/1, waited out.
  Time below fit 40/70/92/14 s, bimodal (0 or about 118 s). Passes rarely line up: in `fix-j30`
  rep 1, passes at 9, 16.5, 25.5 s age out; passes at 30, 33, 37.5 s go up. Judge probing by
  verdicts, not time below fit.
- `p4d-two-*` (two passes, model): no wrong up-switch. Time below fit 59/47/69/46 s. Passes from
  0.5 Mbps fall from 38/67/90/15 to 11/6/17/13: the player leaves 0.5 sooner, then waits at
  1 Mbps where the model holds it (20–29 passes from 1 Mbps a run). Wrong passes from 2 Mbps
  5/2/2/1 of 92 decided.
- `p4d-up-*` (two passes, up without the model): no wrong up-switch, and no decision with up
  allowed that didn't go up. Time below fit 21/40/72/53 s. What's left is the probe cadence, still
  the model's: 83 of 132 first passes expired before the next probe; median gap 20/22/7.5/14.5 s.
  One 1 % loss session: pass at 31.5 s, next probes at 52.5 s and 98 s.

### FETCH expiry

Part 1's `p4m-bbr`, 10 sessions per trace (scratchpad `fetch_expiry.py`; wall-clock 10 s, so
slightly pessimistic, as estimates don't age while a switch settles). The model probes every
7–8 s on traces A–C and 15.5 s on D (median), so three estimates within 10 s rarely line up:
estimates with room that never joined three fresh ones, A/B/C/D 51/58/51/18; sets of three
19/16/10/2. Once three lined up, FETCH went up within 10 s 42 of 47 times; part 1's track (then
three passes) 17 of 43. CUBIC and BBRv3 on trace D show the same pattern.

### Part 1 reproducibility

- Part 1's analysis scripts are in `scripts/probing/analysis` (`p1c_compare.py`, `p1203_run.py`,
  `p4_report.py`, `p5_extract.py`, `p5_fill.py`, `p5_score.py`, `p5_score_lib.py`,
  `rejudge_trend.py`), with how to install `itu-p1203` (non-commercial licence).
- Raw results (`~/projects/moqtail-probing/results` on hp) are backed up off the hosts.
- To go back: check out `probing-study-1`, build the library and the player pages
  (`player/dist` isn't in git), deploy, and use the `probing-study-1-relay-bbr3` relay for BBRv3
  runs. quinn-perf's `perf-no-gso` branch is pushed and tagged.
- The pilot code is committed on `feat/probe-tracks`: `spread` on `DataObjectEvent`, `swma.ts`,
  `swma.check.ts`, `play.ts`, `experiment.sh` (`swma`, `swma-probe`, `--trace-reference`).

## Journal

- 2026-11-25: part 1 phases 0–2 (`phase0-*`, `phase1-*`, `p0b-*`, `p1b-*`, `p2-*`).
- 2026-11-26: phase 3 (`p3-*`); first phase 4 run (`p4-*`, superseded).
- 2026-11-27: phase 4 (`p4s-*`, `p4m-bbr`, `p4m-cubic`).
- 2026-11-28: phase 0 v3; phase 4 with BBRv3 (`p4m-bbr3`).
- 2026-11-30: phase 5 (`p5-quic-bbr3`, `p5-tcp`).
- 2026-12-01: phase 1 again (`p1c-*`).
- 2026-12-02: part 2 pilot (`pilot*`); the byte check and own-bytes judge (D2).
- 2026-12-03: library judge on trace D (`p4d-judge`, `p4d-bytes`); the trend judge under jitter
  (`p4d-trend-*`, D1); one stream per object (`p4d-obj-*`, `p4d-g4-*`, D3); the refusal fix
  (`p4d-fix-*`, D4).
- 2026-12-04: two passes (`p4d-two-*`, D5); the model replay and the up rule (`p4d-up-*`, D6);
  FETCH expiry; skipped the phase 4 and 5 reruns (D7); the judge rationale (D1); this file
  replaces `dev/probing-study-todo.md`. Part 2 started: plan updated with the pilot and the final
  method (D12); `pilot5-base` queued. Live delay measured from the publisher's send stamps
  (e0ddc802). `pilot5-base`: probes help on D, not on A and B, because SWMA kept its backoff after
  a pass (fixed, de6a781f); `pilot6-base` queued after `live-smoke`. `pilot6-base`: probes help on
  A, B and D; found the wrong-up scorer bug (fixed); probes' delay cost on D fails criterion 3.
  Rescored every stored run with the fixed scorer and corrected part 1's tables, the deck, the
  report and the draft. Part 1's headline: track probes are as good as FETCH, not much better
  (D13); deck and report restated. Probes' delay cost on D accepted and stated (D14). Relay cost
  reference model (D15); hp's NIC measured at 934 Mbps. Built the load test
  (A) and smoke-tested it (`load-smoke`). First A2 pass stopped: the load client is the limit
  near 60 viewers. Built dash.js's throughput rule and LoL+ for B (`dashjs.ts`); `rules-smoke2`:
  the throughput rule as expected, LoL+ flaps on the short live buffer, kept as dash.js (D16).
  Reviewed and fixed the rules (ff08b858). The load test's limit was an ACPI interrupt storm
  on the relay host's CPU 0; GPE 0x69 disabled, 80 viewers now within 12 ms at p99. Then:
  QUIC loss on the LAN path (iperf3 UDP: 0.11 % at 90 Mbps) limits A2 at 80 viewers.
  The loss is hp's CPU deep sleep: with C2 and C3 off, 80 viewers lose nothing (4.5 ms p99).
  The load test now keeps hp's CPU out of deep sleep (32aec294); `a2-pass2` started.
  The tester check counts the NIC's missed packets; the post outline is `dev/post-load-test-outline.md`.
- 2026-12-05: `a2-pass2` done (390 to 400 viewers); the limit is the relay host's HTB direct queue.
  A load test takes the relay host's root HTB off for its run (D17).
  A2 becomes a sweep to 500 viewers and a per-core limit (D18); `a2-sweep` started.
  `a2-sweep` done (231 min): all loads to 500 served; probe cost by load in findings.
  The default limits refused up to 87 % of aligned's probes; `a2-sweep-off` started (D19).
  `a2-sweep-off` done (174 min): every2 doubles the relay's CPU at 500 without limits; aligned
  fills the 1 Gbps link and fails at 500. The relay's CPU follows packets sent.
  `--relay-cpu` built (c032359d); `a2-core-100k30`, `a2-core-1m30` and `a2-core-1m10` queued
  (one core, no probes: packets, objects or bytes). Drafted the ABR probing-share model.
  Measured λ from `pilot6-base`: 8.8 probe starts a minute, probe bytes 10.9 % of media; 27 % of
  starts were refusals. Near a rung, false passes reset the backoff. The model is in
  `dev/probing-abr-load-model.md` for review.
  `a2-core-100k30` failed at 1,280 viewers with 265 viewers unable to connect, the relay at 53 % of
  its core: hp's client had a soft limit of 1,024 open files. A load test now raises it to
  65,536; the three single-core runs restarted.
  Single-core runs done: about 11 µs per object delivered plus 6.5 µs per packet. 2- and 3-core
  runs: +7 % CPU per viewer per added core; capacity past one core limited by hp. r8152's
  `rx_missed` is 16 bits and wraps: `load_result.py` now takes deltas modulo 65,536.
  The model now covers jitter (section 5.1, `scripts/probing/analysis/probe_peaks.py`): ±25 %
  on the player's waits breaks a group in step up within two minutes; a spread retry on the
  relay cuts refusals 3.6 to 13 times.
- 2026-12-06: plan to take λ from real ABR sessions (Puffer) instead of a replay test.
- 2026-12-06: downloaded one Puffer day (2026-11-29) to hp; first look in open items.
- 2026-12-06: found missed up-switch spots in Puffer; a `fox` event put 20 viewers in step.
- 2026-12-06: the Puffer replay: probing 0.3–0.5 % of relay CPU; the limit of 64 holds to 1,645 viewers.
- 2026-12-06: the post outline has the Puffer results (12.4).
- 2026-12-06: a PDF deck of the Puffer results for the advisor (`dev/probing-puffer-deck/`). Its example viewer (stream 1261) shows the climb's cause: the 10 s stuck probe fires before SWMA's 15 s cool-off ends, so SWMA's jump to the top never gets its second pass; the player climbs one rung at a time (9 steps, 20 probes, ~2 min on a 12.8 Mbps network).
- 2026-12-06: why 2026-11-29 (the user: important; in the deck and model doc 9.1): recent, busy (99th percentile of all 2,855 days by `video_sent` size, 96th of the last 12 months; Sunday after Thanksgiving; weekday ≈ half), a whole day. Picked as the larger of two recent days, ranked afterwards.
- 2026-12-06: the Puffer replay rebuilt on Puffer's own ABRs (the user: the SWMA example showed
  SWMA's slow climb, not where probing helps). Probing added only where an ABR sat 10 s below a
  rung the network could carry; lower bound (probe only where it passes) and upper (probe when
  stalled). Results: 2,487 missed up-switches caught; Puffer got there itself a median 4.5 s later
  (p90 18 s); 0.96–1.45 probes per watch hour; 0.01–0.02 % of relay CPU; at most 17 at once
  (17 BOLA viewers of `fox` in one second); the limit of 64 never refuses one within a relay's
  audience (0.09 % at 1,645 fully in step). Per ABR, 0.12–0.19 probes/h (Fugu) to 2.9–3.3 (BOLA). With a 5 s wait: 6,887
  caught, 3.0–3.9 probes/h. The user's rationale, in the deck and model doc 9.2: probing is for
  any ABR; a good ABR needs less, but still some.
- 2026-12-11: SWMA's triggers apart (D20): `-gate` and `-stuck` modes; `trig-base`, `trig-loss`,
  `trig-cross` (180 sessions, 6.1 h). The stuck timer gets SWMA unstuck; the gate cuts stalls and
  blocks the competing flow's wrong ups but vetoes ups at the fair share. `trigger_arms.py`.
