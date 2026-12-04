# Probe tracks study: to do

Everything still open for the study, parts 1 and 2. Add an item as soon as it comes up; tick it
when done. Plans: `dev/probing-plan.md` (part 1), `dev/probing-study-2-plan.md` (part 2).

## Part 1 follow-ups

- [x] Re-judge phases 4 and 5: not needed. The final runs (`p4m-*`, `p5-*`) have no `track`
      wrong up-switch at all; the 0.4 to 0.6 on trace D came from the superseded first phase 4
      run (`p4-bbr`, `p4-cubic`). Checked again with the new judge on trace D (`p4d-judge`, 10
      sessions): still none.
- [x] Library judge: byte check only. Counting live bytes failed 8 of 43 probes from 0.5 Mbps on
      a 3.8 Mbps link in `p4d-judge` (the old judge 2 of 18), and the probe alone is what measures
      the room: from 1 Mbps to 2 Mbps it must show 1 Mbps free.
- [x] Check the byte-check-only judge on trace D (`p4d-bytes`, 10 sessions): no wrong up; from
      0.5 Mbps 25 pass, 2 fail (part 1's `p4m-bbr` 14 / 2).
- [ ] Find why `p4d-bytes` passed 7 of 28 probes from 2 Mbps on the 3.8 Mbps link, where 4 Mbps
      doesn't fit (`p4m-bbr`, same rate rule without the byte check: 1 of 28). The log can't tell:
      a pass records next / 0.9, not what the probe measured, and `throughput_bps` is the
      controller's estimate, not live media during the probe. The play page now logs every probe
      object (`probe_object`: arrival and send stamp), so the next runs can be judged offline.
- [x] Judge a track probe by its pacing window (dropped for the delay trend, which holds under
      jitter): pass if 0.95 of its bytes arrive within its first
      object + 1 s + a grace. On part 1's 1 s probes (`p1c-*`, 360), probes with room had 95 % of
      bytes by +0.97 s at the latest; lateness grows with the shortfall, so the grace sets the
      pass ratio (about 0.95 / (1 + grace)): 0.1 s passes probes 14 % short. Choose the grace.
- [~] A judge that holds on jittery paths, not only the lab. Built in the library and `swma.ts`
  (`trackProbeVerdict`, `probeVerdict`); `experiment.sh --jitter` adds netem slots. Testing.
  Was: Fixed windows fail there: with
  synthetic jitter (mean 30 ms) on `p1c-*` arrivals, the 1 s window passed 171 of 200 probes
  with room. Candidate: the delay trend of each probe object (arrival minus the relay's send
  stamp) with a confidence bound from the probe's own scatter; pass, fail, or unsure, where
  unsure repeats or lengthens the probe and doesn't back off. At 30 ms: 155 pass, 44 unsure,
  1 fail with room; 0 pass of 160 without. Check that the player can read the send stamp
  property, and validate on a real jittery path (netem jitter, Wi-Fi). Scratchpad scripts:
  `grace.py`, `trend.py`.
- [ ] Update the technical report artifact with the 1 → 2 Mbps phase 1 results.
- [x] Push and tag quinn-perf's `perf-no-gso` branch (`~/projects/quinn-bbr3` on the hosts; not on
      GitHub). Only when asked.
- [ ] Tag the paper and the draft at the part 1 state. Only when asked.

## Paper: how the probe judge was found

- [ ] Write the story into the paper: pacing works (part 1); then the rate judge's failures (a
      probe cut short reads as fast; live counted in passes; no fixed window or grace holds on
      jittery paths); then the delay-trend judge with a confidence bound and an unsure answer.
      Results: the `p4d-*` runs, the jitter runs (`p4d-trend-j0/30/90`), and the part 1 re-judge.
- [x] Part 1 re-judged offline with the trend judge (`scripts/probing/analysis/rejudge_trend.py`,
      every Rust-client run with paced probes). Plain paced probes (4416): rate judge 20 wrong
      passes, 299 wrong fails; trend judge 1 wrong pass, 92 wrong fails, 359 unsure (8 %). Part 1's
      conclusion that pacing works holds and gets stronger. An offline analysis only: part 1's
      reported results still use the rate judge. Truth bands: room >= the probe rate
      should pass, < 0.9 of it should fail.
- [ ] Paper and draft: frame-shaped probes imitate a video stream but don't measure bandwidth.
      Of 1030 (`-f30-g30-k5`): the rate judge failed 353 with room, the trend judge passed 138
      without. Why: each keyframe is a burst the relay can't write out at once, so the objects
      after it are written and stamped late (stamped send rate 0.77 to 0.88 of the target; plain
      probes within 0.03 %). The wait happens before the stamp, so a short link looks flat.
      Judging against the pacing schedule instead of the stamps still passes 98: the bursts make
      the delay jump within each group. Recommend constant-rate probes for measurement; the
      player uses only those. In the draft, say a probe track for bandwidth estimation should be
      sent at a constant rate.
- [x] Remaining wrong fails with the trend judge, `p2-delay` (45) and `p2-loss` (47): the
      transport, not the judge, and both fail safe (no wrong up-switch). `p2-delay`: all Cubic at
      300 and 600 ms RTT (BBR passes every one); the delay jumps about 110 ms while Cubic's window
      grows, then drains, so the link has room the transport can't use within the probe. The rate
      judge failed these too. `p2-loss`: a lost packet holds up the probe's stream for about an
      RTT (head-of-line), so objects arrive late in a run and the delay saw-tooths; Cubic at 5 %
      loss delivered no probe data at all (60 of 60).
- [ ] Lower-envelope trend (minimum delay in 8 slices of the probe, then the same fit): with
      synthetic 30 ms jitter, 11 wrong passes and 151 wrong fails against 27 and 211 for the fit
      through every object, but more unsure (1623 against 1293). It doesn't fix the loss and
      Cubic cases. Skipping the probe's start lets many short links pass (139 wrong passes):
      rejected. Decide after the real jitter runs (`p4d-trend-j30/90`). Script: scratchpad
      `envelope.py`.
- [ ] A probe that stalls, then bursts: `p4d-trend-j0` rep 5, from 2 Mbps on 3.8 Mbps (no room).
      5 objects on time, then nothing for about 550 ms, then the held objects together, then a
      delay that drains for the rest of the probe (546 ms down to 92 ms). The fit falls (slope
      -0.26), so it passed. The probe ended 92 ms later than it started (0.09 per second, over
      the 0.053 limit). Cause unknown: a drop at the full queue and a resend holding up the
      stream, or the page reading late. The lower envelope doesn't catch it; comparing the
      floor at the probe's ends does, but fails far more probes with room under jitter (ends
      q1/4: 535 wrong fails at 30 ms against 211). Look at more of these in the jitter runs
      before changing the judge. Script: scratchpad `ends.py`.
- [x] Phases 4 and 5 can't be re-judged offline: the player logged no probe objects then. Rerun
      their `track` cells with the trend judge to show the results hold. Skipped (user,
      2026-12-04): with the model deciding, two passes and three are the same within noise on
      trace D (pooled 55.2 against 53.8 s below fit, 95 % interval of the difference -22 to
      +25 s; sessions are bimodal, 0 or about 118 s), and the final method with the model gave no
      wrong up-switch there either (`p4d-fix-*`, `p4d-two-*`). Part 1 stands, stated as: track
      probes judged by rate, with the FETCH-trained model; traces A to C weren't checked with the
      final method.

- [ ] Paper and draft: a probe for bandwidth estimation sends each object on its own stream
      (`g1`), not a group's objects on one stream. On one stream a lost packet holds up every
      later object (head-of-line blocking): they arrive late together and the delay saw-tooths,
      hiding the queue or faking one. Datagrams avoid that too but go out ahead of every stream
      in quinn (`quinn-proto` writes DATAGRAM frames before STREAM frames), so a datagram probe
      would take its room from live media instead of what live leaves over. Testing
      (`p4d-trend-*` one stream per group, against the same runs with `g1`); write it up with the
      results either way.

- [ ] Part 1 never used `g1`. Its probe names carry no `-g`, so each probe was one group on
      one stream (phase 0 `b…-d…`, phases 1 and 2 `d…-r…`, phase 4 `d1000-r…`). `g1` was tested
      only in the player on trace D (`p4d-obj-*`, `p4d-g4-*`). It changes what the link does
      (one stream per object), so it can't be re-judged offline: showing it for part 1 means
      rerunning cells, the loss cells first (phase 2 `p2-loss`, 241 sessions, under an hour).
      Only when agreed.

- [x] `g1` against one stream per group, trace D, 10 sessions each (`p4d-obj-*` against
      `p4d-trend-*`; refused probes counted apart). Wrong passes from 2 Mbps, no jitter / 30 ms /
      90 ms / 1 % loss: 1/0/1/0 against 1/2/2/2 (7 in all against 2). Fail or unsure with room
      (0.5 and 1 Mbps): 0/1/15/3 against 0/1/18/15; under loss unsure drops from 15 to 1.
      No wrong up-switch anywhere. Time below fit is mixed (62/33/57/77 s against
      39/41/79/57 s) and confounded by the refusals (below).
- [x] With `g1`, check that the relay's send stamps keep the 20 ms pacing schedule: they do (lag
      over a probe at most 1 ms in all four runs). Was: Each object
      opens a stream (50 to 125 a second), and the browser limits how many the relay may have
      open. The relay opens the stream, then stamps the object, so a wait for stream credit
      comes before the stamp and doesn't show in the delay: a link without room could look
      flat, as with frame-shaped probes. Check the `p4d-obj-*` runs' `probe_object` stamps
      against the schedule. If they fall behind, judge against the planned schedule instead of
      the stamps (same verdicts as the stamps on part 1's plain probes).

- [x] `g4` (4 objects per stream) against `g1`: a quarter of the streams, and a lost packet holds
      up at most the 3 objects after it (about 60 ms at 20 ms pacing) instead of the rest of the
      probe. `p4d-g4-j90` and `p4d-g4-l1`, built from the `g1` commit with `-g4` in place of
      `-g1`, not committed. Wrong passes from 2 Mbps (90 ms / 1 % loss): per group 2/2, `g1` 1/0,
      `g4` 1/1. Fail or unsure with room (0.5 and 1 Mbps): per group 18/15, `g1` 15/3, `g4` 14/12.
      No wrong up-switch. Under loss `g4` is close to one stream per group: 3 objects behind a
      loss are enough to hide the queue's trend. `g1` stays.

- [x] Trace D with the trend judge, one stream per group (`p4d-trend-j0/j30/j90`, 10 sessions
      each; netem slots up to 0, 30, 90 ms). No wrong up-switch. Wrong passes from 2 Mbps (4 Mbps
      doesn't fit): 1 of 22, 2 of 29, 2 of 19 (byte-check judge `p4d-bytes`: 7 of 28). From 0.5
      and 1 Mbps (room): fail 1 / unsure 1, fail 0 / unsure 1, fail 5 / unsure 17. Time below fit
      39, 41, 79 s. All 5 wrong passes have the head-of-line shape: the probe's stream stalls
      (up to 400 ms between arrivals), then its objects come at once, faster than the 3.8 Mbps
      link can carry, so they were already at the client, held behind a lost packet. The fit
      falls, so they pass. The `g1` runs test the fix.

- [ ] The player probes again before the relay allows: after a pass or an unsure there's no
      backoff, so the next probe goes out about 0.5 s after the relay ended the last one, and the
      relay refuses it (`session_min_gap` 1 s: "too soon after the last probe", with a retry
      interval). The library counts a refusal as a failed probe, so it backs off. `p4d-obj-j0`: 6
      of the 12 misses from 0.5 Mbps are these refusals (no data). Fix after the `g4` build is
      deployed (the chain won't deploy over a changed `probe.ts`): a refusal with a retry interval
      is not a failure, and the next probe waits it out. Score the `p4d-*` runs without refused
      probes; time below fit includes their backoff. Fixed in c283c490 (library and harness:
      the probe stays in flight until the interval is over, no estimate, no failure; a refusal
      never to retry still fails). Rerun `p4d-fix-j0/j30/j90/l1` (`g1`, trace D, 10 sessions
      each) to settle time below fit; then phases 4 and 5 track.

- [x] `p4d-fix-j0/j30/j90/l1` (`g1`, the refusal fix, 10 sessions each). No wrong up-switch.
      Wrong passes from 2 Mbps: 2/1/0/2 of 27/14/16/39 (`g1` before: 1/0/1/0, per group:
      1/2/2/2). Fail or unsure with room (0.5 and 1 Mbps): 2/1/11/0 (`g1` 0/1/15/3). Refusals
      still come (2/3/9/1), now waited out with no failure. Time below fit 40/70/92/14 s, but
      sessions are bimodal: 0 s or about 118 s (the whole session). It's the controller, not the
      probes: up needs 3 fresh passes (each fresh for 10 s), and the model probes every 7–15 s,
      so passes rarely line up (`fix-j30` rep 1: passes at 9, 16.5, 25.5 s age out; passes at
      30, 33, 37.5 s go up; at 1 Mbps passes 9–15 s apart never do). Judge probing by verdicts,
      not time below fit; time below fit needs many more sessions or a controller that probes
      while evidence is building.

- [ ] Two passes instead of three for track probes (`p4d-two-j0/j30/j90/l1`). Why: the 3 came
      from FETCH probes, whose estimate is one burst of cached objects and noisy, so the median
      of 3 filters outliers. A track probe's verdict is already a test: it passes only when the
      delay trend clears the limit by two standard errors, and says unsure when it can't tell.
      So one pass carries confidence a FETCH estimate doesn't, and fewer are needed. Three are
      also slow: the controller probes every 7–15 s, so three passes span 8.5–45 s (median per
      run) and often outlive the 10 s a pass stays fresh, which is why sessions stay at the
      bottom (0 or ~118 s below fit). Forcing the probes closer together would burst the link
      (3 probes in about 4 s), so the count goes down instead. From the 120 trace D sessions so
      far (fail resets, unsure and refused skipped): from 2 Mbps (wrong) 1 pass happened 13
      times, 2 in a row once, 3 in a row never; from 0.5 and 1 Mbps (right) 124, 98 and 82
      times. Two keep most of the safety (one wrong up in 120 sessions, by that count) and
      climb in about half the time. The count is from runs that needed 3, so it needs a real
      run. FETCH keeps 3, and the phase 4 and 5 reruns that confirm part 1 keep 3 for both. For
      the paper: a probe judge with confidence needs fewer probes, so less probe traffic and a
      faster climb.
      Running: built from 63c7a86d with `CONFIRMING = 2` in `features.ts` (deployed as
      `63c7a86d+a6ef62909dbe`), not committed; the source is back at 3, rebuild before the next
      deploy.
      Result (two passes, still asking the model; three-pass `p4d-fix-*` in brackets): no wrong
      up-switch. Time below fit 59/47/69/46 s (40/70/92/14). Passes from 0.5 Mbps fall from
      38/67/90/15 to 11/6/17/13: the player leaves 0.5 sooner, then waits at 1 Mbps, where the
      model holds it (20–29 passes from 1 Mbps a run). Wrong passes from 2 Mbps 5/2/2/1 of 92
      decided. Mixed, as the model replay predicted; `p4d-up-*` drops the model.

- [ ] What blocks the up switch with track probes: the model, through two inputs. Replaying the
      bundled model (its odds of Up over Stay, other inputs approximated) over the decisions where
      up was allowed: `p4d-two-j0` from 1 Mbps, 91 such decisions at a mean buffer of 0.91 s,
      0 ups taken, 0.6 expected; at a 3 s buffer 3.0, at 5 s 7.2. So the buffer matters (about
      0.7 % a decision at 1 s, 1.7 % at 2 s, 7.6 % at 5 s), but the live latency target keeps it
      near 1 s. The bigger input is the probe estimate: a track pass is recorded as just enough
      for the next rendition (2.2x the playing bitrate), while a FETCH estimate is what the link
      carried (3.8x at 1 Mbps on trace D). At a 1 s buffer the model's odds are 0.7 % a decision
      at 2.2x, 16 % at 3.8x and 74 % at 6x. The model learned "a small margin means wait", and
      every track pass looks like a small margin. This also held in part 1's phase 4 and 5 track
      runs, so their time below fit is biased against track by the model, not by the probes.
      Options: go up on track evidence without asking the model; or retrain with track probes.
      Script: scratchpad `replay.mts`, `pup.mts`.

- [ ] The order agreed on 2026-12-04: (1) score the two-pass runs `p4d-two-*`; (2) the up rule:
      two track passes in a row, then up without the model, in the library and in SWMA (done,
      1d4edc87; SWMA logs the first pass as cause `confirm`); check it on trace D, `p4d-up-*`,
      queued by a chain after `p4d-two-*`; (3) rerun phases 4 and 5 track once with the final
      method to confirm part 1 (skipped, see above); (4) part 2 with the final method.

- [ ] The up rule on trace D (`p4d-up-j0/j30/j90/l1`, 10 sessions each). Time below fit
      21/40/72/53 s, against three passes 40/70/92/14 and two passes with the model 59/47/69/46.
      No wrong up-switch, and no decision with up allowed that didn't go up: the rule works.
      What's left is the probe cadence, still the model's: 83 of 132 first passes expired (10 s)
      before the model probed again; median gap to the next probe 20/22/7.5/14.5 s. One l1
      session: pass at 31.5 s, next probe 52.5 s, next 98 s. Candidate fix: after a lone track
      pass, probe again as soon as the relay's gap allows, without asking the model. Needs the
      user's go-ahead (it adds a probe right after each pass).

- [ ] FETCH has the same expiry problem (part 1 `p4m-bbr`, 10 sessions per trace; scratchpad
      `fetch_expiry.py`, wall-clock 10 s, so slightly pessimistic: estimates don't age while a
      switch settles). The model probes every 7-8 s on traces A-C and 15.5 s on D (median), so
      three estimates within 10 s rarely line up: estimates with room for the next rendition that
      never joined three fresh ones, A/B/C/D 51/58/51/18; sets of three, 19/16/10/2. Once three
      lined up, FETCH went up within 10 s 42 of 47 times; part 1's track (then three passes) 17
      of 43, the model reading passes as small margins. So both backends climb slowly because
      of the probe cadence, and a confirming probe would help FETCH too. Changing FETCH changes
      part 1's baseline; decide with the phase 4 and 5 reruns.

## Keeping part 1 reproducible

- [x] Move part 1's analysis scripts out of the session scratchpad into the repo
      (`p1c_compare.py`, `p1203_run.py`, `p4_report.py`, `p5_extract.py`, `p5_fill.py`,
      `p5_score.py`, `p5_score_lib.py`), with how to install `itu-p1203` (non-commercial licence),
      and tag them with part 1. The scratchpad is temporary.
- [x] Back up part 1's raw results (`~/projects/moqtail-probing/results` on hp) somewhere outside
      the hosts.
- [x] Write the steps to go back to part 1's setup: check out `probing-study-1`, build the
      library and the player pages (`player/dist` is not in git), deploy, and use the
      `probing-study-1-relay-bbr3` relay for BBRv3 runs.

## Probe judge (from the pilot)

- [x] Pass a probe only if most of its bytes arrived. A probe cut short by a link drop arrives
      in a short burst and reads as fast (pilot run 4, trace A: 4.37 Mbps on a 1.2 Mbps link).
      Done in `swma.ts` and the library prober.
- [x] Judge a probe on its own rate, not probe and live together: probing exists to measure the
      room, not to rely on live media. Both `swma.ts` and the library.
- [ ] If the judge changes, update the draft's probe rule.
- [x] Probe size: back to the nominal bitrates (next over the margin minus current), as the
      library. Pilot runs 3 and 4 used the measured live rate and the live-inclusive judge; rerun
      the pilot rows that the part 2 plan quotes.

## Measurement

- [ ] A working live delay measure in the play page. Group numbers don't follow the wall clock,
      so the pilot's `group` event gave meaningless delays. Time live media on the client as part
      1's Rust client did, or use LOC timestamps.
- [ ] Split wrong up-switches into probe errors and timing (the link dropped between the decision
      and the switch landing).
- [ ] Find why recomputing wrong up-switches from the logs gave fewer than `player_result.py` on
      some low-capacity sessions.
- [ ] Move the pilot scoring (`pilot_sessions.py` and the P.1203 run, in the scratchpad) into the
      repo's scoring scripts (part 2 work item 8).

## Pilot code: commit

- [x] Commit the pilot code on `feat/probe-tracks` (push to `zafergurel`): the `spread` field on
      `DataObjectEvent` (`data_stream.ts`, `data_event.ts`), `swma.ts`, `swma.check.ts`,
      `play.ts`, `experiment.sh` (`swma`, `swma-probe`, `--trace-reference`).
- [ ] `spread` is public API: run `npm run docs:build` and check the generated reference.

## Part 2 plan updates

- [ ] Write the pilot's results and changes into `dev/probing-study-2-plan.md`: drop the
      low-capacity condition (SWMA can't get stuck below the lowest rung); start every session at
      the lowest rung; congestion from `orderinggap`; the probe judge; the four pilot runs.
- [ ] Document the SWMA port's departures from the demo: skips counted from every media
      request's `orderinggap`, not only the playing track's; one sample per group (its keyframe).
- [ ] Check the LoL+ description against dash.js's `LoLpRule`, and that its playback-rate control
      can be turned off on its own.
- [ ] Check that dash.js's low-latency throughput mode measures per object as the plan says
      (`ThroughputController`).

## Part 2 work

- [ ] Work items 1 to 8 of `dev/probing-study-2-plan.md`.
- [ ] Open decisions: B's run budget; the relay host's desktop Chrome during A; a second client
      host for A2.
