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
- [ ] Check the byte-check-only judge on trace D (as `p4d-judge`, 10 sessions): no wrong up, and
      fails from 0.5 Mbps back near the old 2 of 18.
- [ ] Update the technical report artifact with the 1 → 2 Mbps phase 1 results.
- [x] Push and tag quinn-perf's `perf-no-gso` branch (`~/projects/quinn-bbr3` on the hosts; not on
      GitHub). Only when asked.
- [ ] Tag the paper and the draft at the part 1 state. Only when asked.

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
