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

As of 2026-12-04.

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
- **A2 is blocked by hp's USB adapter:** it drops packets past about 40 viewers (`rx_missed`
  matches QUIC's lost packets; a 4,096 ring doesn't help), while the relay itself serves 80
  viewers over loopback with no loss at 1.7 ms. Next: the user wires a Mac as the client.
- **GPE 0x69's disable doesn't survive a reboot yet:** a systemd unit for it was refused by
  the permission check; the user installs it.
- The draft's change is on its PR branch, not pushed.
- **Running:** nothing.

## The final probe method

What part 2 uses, in the library (`abr({ probe: 'track' })`) and in SWMA (`swma.ts`):

| Part          | Choice                                                                                                                                         | Decision |
| ------------- | ---------------------------------------------------------------------------------------------------------------------------------------------- | -------- |
| Track         | `.session/.probe/d1000-r<rate>-g1`, priority 255                                                                                               |          |
| Rate          | next / 0.9 − current: fills the link to the next bitrate over the up margin                                                                    | D2       |
| Layout        | one object per group, so one stream per object, 20 ms pacing                                                                                   | D3       |
| Judge         | at least 0.9 of the bytes, then the one-way delay trend over the relay's send stamps, against 1 / 0.95 − 1 with two standard errors; or unsure | D1, D2   |
| Refusals      | a refusal with a retry interval waits it out: no estimate, no failure                                                                          | D4       |
| Evidence      | two passes in a row, each fresh for 10 s                                                                                                       | D5       |
| Up-switch     | on that evidence, without asking the model                                                                                                     | D6       |
| Backoff       | a fail backs off (5, 10, 15 s in the library); unsure and refused don't                                                                        | D1, D4   |
| FETCH backend | unchanged: three fresh estimates, the model decides                                                                                            | D8       |

## Decisions

### D1. Judge track probes by delay trend, not by rate

Decided before part 2 (built in the library and `swma.ts`: `trackProbeVerdict`, `probeVerdict`).
A probe passes when at least 0.9 of its bytes arrive and the slope of its one-way delay (arrival
minus the relay's send stamp, fitted over send time), plus two standard errors, stays under the
0.95 limit. It fails when the slope minus two standard errors is over the limit. Otherwise it's
unsure: it records nothing and doesn't back off.

Why:

1. **Part 2 runs where the rate judge breaks.** Part 1 ran in a clean lab: fixed delay, no
   jitter, loss only in phase 2. Part 2 adds 1 % loss and a competing TCP flow, and any real path
   has jitter. The rate judge fails there in three ways:
   - A probe cut short reads as fast: the rate is computed over the bytes that did arrive (pilot
     run 4, trace A: 4.37 Mbps on a 1.2 Mbps link). That's why the byte check came first (D2).
   - Under jitter, arrival times scatter, so any window-based judge either fails probes with room
     or passes ones without (synthetic 30 ms jitter on `p1c-*` arrivals: the 1 s window passed
     only 171 of 200 probes with room).
   - In the player on trace D, the rate judge with the byte check (`p4d-bytes`) passed 7 of 28
     probes from 2 Mbps, where 4 Mbps doesn't fit. The delay-trend judge (`p4d-trend-*`): 1 of
     22 with no jitter, 2 of 29 at 30 ms, 2 of 19 at 90 ms.
2. **It measures the cause, not a symptom.** A link without room builds a queue, so each object's
   delay grows over the probe. The trend judge fits that growth directly, so jitter averages out
   over the probe's 50 objects instead of moving a window's edge. The two-standard-error bound
   gives an honest "unsure" when the scatter is too large to tell, where the rate judge has to
   pick pass or fail.
3. **In part 2 a wrong pass costs more.** In part 1's phases 1–3 a verdict was only scored. In
   part 2 every up-switch of the dash.js default, LoL+ and SWMA rules waits for a passing probe,
   so a wrong pass becomes a wrong up-switch and probably a stall. The judge with the fewest wrong
   passes matters most there.
4. **It doesn't overturn part 1.** Re-judging phases 1–3 offline from their logs keeps part 1's
   conclusion that pacing works, and makes it stronger: over 4416 plain paced probes, 1 wrong
   pass instead of 20, 92 wrong fails instead of 299, 359 unsure (8 %)
   (`scripts/probing/analysis/rejudge_trend.py`, f47cab9f). The re-judge is an offline analysis
   only: part 1's reported results still use the rate judge. So the change refines the method,
   and part 1 still counts.

Weak spots to state in the paper:

- The closed-loop jitter evidence is trace D only, 10 sessions per condition: 7 of 28 against
  1–2 per condition is small.
- No real jittery path (Wi-Fi) has been tested yet (open item).
- The one-object-per-group layout (D3) and two passes (D5) are separate changes, each with its own
  evidence. Name them apart so the judge doesn't get credit for what they fixed: the wrong passes
  left in `p4d-trend-*` all had the head-of-line shape that D3 removes.

Rejected along the way:

- A pacing-window judge (pass if 0.95 of the bytes arrive within first object + 1 s + a grace).
  On `p1c-*`, probes with room had 95 % of their bytes by +0.97 s at the latest, but lateness
  grows with the shortfall, so the grace sets the pass ratio (about 0.95 / (1 + grace)): 0.1 s
  passes probes 14 % short. No grace holds under jitter.
- Skipping the probe's start before the fit: lets many short links pass (139 wrong passes).
- Judging against the planned pacing schedule instead of the stamps: same verdicts as the stamps
  on part 1's plain probes, so the stamps stay (they also catch a relay that falls behind).
- Lower-envelope trend and comparing the floor at the probe's ends: open items below.

### D2. Judge a probe on its own bytes, with a byte check

From the pilot. Pass only if at least 0.9 of the probe's bytes arrived, so a probe cut short by a
link drop can't read as fast. Count only the probe's bytes, not live media: probing exists to
measure the room, and from 1 Mbps to 2 Mbps the probe must show 1 Mbps free by itself. Counting
live bytes failed 8 of 43 probes from 0.5 Mbps on a 3.8 Mbps link (`p4d-judge`; the old judge 2
of 18). Probe size went back to the nominal bitrates (next over the margin minus current), as in
the library; the pilot's runs 3 and 4 used the measured live rate and need rerunning.

### D3. One object per group (`g1`)

Each probe object goes on its own stream. On one stream, a lost packet holds up every later
object (head-of-line blocking): they arrive late together and the delay saw-tooths, hiding the
queue or faking one.

- `g1` against one stream per probe, trace D, 10 sessions each (`p4d-obj-*` against
  `p4d-trend-*`): wrong passes from 2 Mbps, no jitter / 30 ms / 90 ms / 1 % loss, 1/0/1/0 against
  1/2/2/2. Fail or unsure with room 0/1/15/3 against 0/1/18/15; under loss, unsure drops from 15
  to 1. No wrong up-switch with either.
- `g4` (4 objects per stream) against `g1`, 90 ms and 1 % loss (`p4d-g4-j90`, `p4d-g4-l1`, built
  with `-g4`, not committed): wrong passes from 2 Mbps, one stream per probe 2/2, `g1` 1/0, `g4`
  1/1; fail or unsure with room 18/15, 15/3, 14/12. Under loss `g4` is close to one stream: 3
  objects behind a loss are enough to hide the queue's trend.
- The relay's send stamps keep the 20 ms schedule with `g1` (lag over a probe at most 1 ms in all
  four `p4d-obj-*` runs), so waiting for stream credit doesn't hide a queue.
- Datagrams also avoid head-of-line blocking, but quinn writes DATAGRAM frames before STREAM
  frames, so a datagram probe would take its room from live media instead of what live leaves
  over.

Part 1 never used `g1` (open item below).

### D4. A refusal with a retry interval is no failure

The relay allows one probe per session at a time and 1 s from the end of the last one
(`session_min_gap`). A probe sent sooner gets "too soon after the last probe" with a retry
interval. The library used to count that as a failed probe and back off: in `p4d-obj-j0`, 6 of
12 misses from 0.5 Mbps were refusals. Now the probe stays in flight until the interval is over,
then ends with no estimate and no failure; a refusal never to retry still fails (c283c490,
library and SWMA). The relay has no bug.

### D5. Two passes for track probes, not three

The three came from FETCH, whose estimate is one noisy burst of cached objects, so the median of
three filters outliers. A track verdict is already a test with confidence, so fewer are needed.
Three are also slow: with the model probing every 7–15 s, three passes span 8.5–45 s and often
outlive the 10 s a pass stays fresh. Forcing three probes closer together would burst the link
(three in about 4 s), so the count went down instead.

Evidence, 120 trace D sessions (fail resets, unsure and refused skipped): from 2 Mbps (no room)
one pass happened 13 times, two in a row once, three never; from 0.5 and 1 Mbps (room) 124, 98
and 82 times. One pass alone passes wrongly about once in 17; two in a row about once in 120
sessions. For the paper: a judge with confidence needs fewer probes, so less probe traffic and a
faster climb. FETCH keeps three (D8). Commit 1d4edc87 (`TRACK_CONFIRMING = 2`, the lower of the
two counts).

### D6. Go up on track evidence without asking the model

The model blocks track up-switches. Replaying it over decisions where up was allowed
(`p4d-two-j0` from 1 Mbps, 91 decisions at a mean buffer of 0.91 s): 0 ups taken, 0.6 expected.
A track pass is recorded as just enough for the next rendition (2.2x the playing bitrate), while
a FETCH estimate is what the link carried (3.8x at 1 Mbps on trace D). At a 1 s buffer the
model's odds of Up are 0.7 % a decision at 2.2x, 16 % at 3.8x, 74 % at 6x. The buffer matters
less (0.7 % at 1 s, 1.7 % at 2 s, 7.6 % at 5 s) and the live target keeps it near 1 s. The model
learned "a small margin means wait", and every track pass looks like one.

So with two fresh track passes the controller goes up without the model (1d4edc87); SWMA does the
same, logging the first pass as cause `confirm`. Retraining the model with track probes was the
alternative.

### D7. Skip the phase 4 and 5 track reruns; part 1 stands

2026-12-04, the user. Phases 4 and 5 can't be re-judged offline (no probe-object logs). With the
model deciding, two passes and three are the same within noise on trace D: pooled 55.2 against
53.8 s below fit, 95 % interval of the difference −22 to +25 s, and sessions are bimodal (0 or
about 118 s). The final method with the model gave no wrong up-switch either (`p4d-fix-*`,
`p4d-two-*`). The up rule (D6) does better (46.6 s pooled), but that's partly a change to the
controller, not the probe.

State part 1 as: paced probes on one stream, judged by rate, with the FETCH-trained model. Its
phase 4 and 5 track time below fit is biased against track by the model (D6). Traces A to C
weren't checked with the final method.

### D8. FETCH stays as part 1 had it

FETCH keeps three fresh estimates and the model's up decision. It has the same expiry problem as
track (see findings), but it works as part 1 showed, and the model was trained on it. The
comparison then credits track partly for rules FETCH didn't get; state that.

### D9. The confirming probe: open

After a lone track pass, probe again as soon as the relay's gap allows, instead of waiting for the
model. In the up-rule runs, 83 of 132 first passes expired before the model probed again. Cost:
two probes about a second apart. Library only; SWMA already does this (D10). Waiting for the
user's decision.

### D10. SWMA re-probes on its tick and lets the relay enforce the gap

SWMA checks every 0.5 s tick whether it may probe, and a pass adds nothing to its backoff, so it
tries again on the next tick. It judges a probe 0.5 s after the relay ends it (`PROBE_QUIET`), so
the next request leaves 0.5–1 s after the end, and the relay refuses one that's too soon; SWMA
waits out the retry interval (D4). The effective gap is the relay's 1 s. A 1 s wait in SWMA would
only save an occasional refused request (one round trip) and would hard-code the relay's setting
in the client. Not measured: how often SWMA's second probe is refused.

### D16. LoL+ runs as dash.js does, short live buffer and all

The user's call, 2026-12-04, after `rules-smoke2`. LoL+ shifts down whenever the buffer, less
one segment's download time at the current rung, falls under 0.3 s (`LearningAbrController`).
With the player's live buffer at about 0.9 s and 1 s groups, 2 Mbps on trace D (3.35 Mbps
estimate) leaves 0.28 s, so it drops to 1 Mbps, where the map picks 2 Mbps again: 108 switches
and 8 s stalled in 120 s, against 2 switches for the throughput rule. The port stays faithful;
the results state that LoL+ flaps with a sub-second live buffer and 1 s segments, rather than
giving it a larger buffer than the other rules.

### D15. Relay cost (A): measure capacity, by the benchmarking norms

The user's call, 2026-12-04: A follows a reference model from accepted load-test practice.
Written into the part 2 plan ("The reference model"):

- The benchmark is capacity, as in RFC 2544 (the most load forwarded with no loss, by binary
  search, trials of at least 60 s), RFC 7502 (its SIP version: the most sessions sustained
  without failure), draft-evens-moq-bench (MOQ relays: how many subscribers a relay supports;
  objects lost, receive variance, bits per second) and the KITE comparison of WebRTC SFUs
  (André et al., IPTComm 2018: load up until quality fails, client quality beside server CPU).
- A viewer is served when it loses no object and its live p99 is within 50 ms of the baseline
  (the control viewers alone); a trial passes when every viewer is served. The 50 ms bound is
  ours.
- Probing's cost is the capacity it takes (1 − with probes / without), plus CPU and delay below
  capacity. A1 adds `-g1` against one group a probe, since one stream per object is likely the
  probe's main relay cost; A2 uses the final rate (≈ 1.22 Mbps for 1 → 2 Mbps).
- The user's desktop Chrome on ubuntu is closed during A.
- hp alone is the tester: its NIC carries 934 Mbps (iperf3; a USB 3 gigabit adapter, not
  100 Mbps). It is calibrated against a relay on itself first, and a trial counts only under
  80 % of its CPU and NIC.

### D14. Accept probes' live delay cost on trace D, and state it

The user's call, 2026-12-04. `pilot6-base` fails criterion 3 on trace D: while a probe runs,
live p95 is 414–726 ms against 190–219 ms otherwise, where the plan allowed 100 ms more. The
cost is accepted, not tuned away. A probe that finds no room has to load the link past capacity
to show it, so it fills the bottleneck queue (300 ms here) until it ends; the relay's low
priority orders only its own send queue. Part 1 found the same floor (at least 45 ms in phase 1,
571 ms under BBR for a 6 Mbps probe on a 4 Mbps link in phase 0). Shorter probes would cut the
cost but gave false fits at 500 ms in part 1. The backoff bounds how often it happens. Part 2
reports delay while probing beside session delay, on trace D, and states this cost as the
price of probing; the criterion stays as written and is reported as failed.

### D13. Part 1's headline: track probes are as good as FETCH, not much better

The user's call, 2026-12-04, after the wrong-up recount. With the same up rule, the viewer sees no
difference: the same bitrate (1.41 against 1.44 Mbps, p 0.52) and MOS (3.51 against 3.41,
p 0.16), and no wrong up-switch with either. Track switches half as often and stalls a third less
(both p < 0.001), but it goes up a third as often (38 against 122), so part of that may be
caution. What it adds is by design: nothing cached, a cost bounded by r × d, and a yes or no for
one step. The deck's conclusion, verdict and track vs FETCH slides and the technical report say
this now.

### D12. Part 2: no low-capacity condition; start at the lowest rung

From the pilot, written into the part 2 plan on 2026-12-04. At low capacity the rung that fits is
mostly the lowest, so SWMA has nowhere to be stuck (`pilot3-low`: trace D 0 s below fit with and
without probes, trace A 20 s of 98 with and without). Starting every session at the lowest rung
gives the baseline traces the stuck-low case instead (`pilot4-base`: 68 % of A, 99 % of D below
fit without probes). B shrinks from about 618 sessions and 49 h to 513 and 41 h.

### D11. Constant-rate probes for measurement

Frame-shaped probes imitate a video stream but don't measure bandwidth. Of 1030 (`-f30-g30-k5`),
the rate judge failed 353 with room and the trend judge passed 138 without. Each keyframe is a
burst the relay can't write out at once, so the objects after it are written and stamped late
(stamped send rate 0.77 to 0.88 of the target; plain probes within 0.03 %). The wait comes before
the stamp, so a short link looks flat. Judging against the pacing schedule still passes 98: the
bursts make the delay jump within each group. The player uses only constant-rate probes; the
draft should say a probe track for bandwidth estimation is sent at a constant rate.

## Open items

### Before part 2

- [ ] D9: the confirming probe, the user's decision.
- [ ] Score `pilot6-base` against the pilot's criteria (plan, "Pilot"): time below fit, wrong
      ups, MOS, probe bytes, live delay p95 while probing against not. Compare with
      `pilot5-base` and `pilot4-base`.
- [ ] Open decision: B's run budget.

### Part 2 work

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

The root HTB on the relay host's NIC also has a 7 Mbit class (1:1) for packets marked 1; it
isn't this harness's (mark 42), and the relay's traffic doesn't use it.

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
