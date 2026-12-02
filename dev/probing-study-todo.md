# Probe tracks study: to do

Everything still open for the study, parts 1 and 2. Add an item as soon as it comes up; tick it
when done. Plans: `dev/probing-plan.md` (part 1), `dev/probing-study-2-plan.md` (part 2).

## Part 1 follow-ups

- [ ] Re-judge the passing probes of phases 4 and 5 offline, approximately: the logs have no
      per-object times, only objects per second per track (`media` events, the probe track's
      included) and the live receive rate every 0.5 s (`throughput_bps` in decisions). Byte check:
      the probe's object count against its track's. Live check: probe rate plus the live rate at
      the probe against the target. Count the up-switches the new judge would have blocked,
      wrong and right, against the link trace. It can't replay what a session would have done
      after a block.
- [ ] If the re-judge changes the picture, note it in `dev/probing-plan.md` phase 4, the paper and
      the deck.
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

- [ ] Pass a probe only if most of its bytes arrived. A probe cut short by a link drop arrives
      in a short burst and reads as fast (pilot run 4, trace A: 4.37 Mbps on a 1.2 Mbps link).
      Fix in `scripts/probing/player/swma.ts`.
- [ ] Decide whether the library prober (`libs/moqtail-ts/src/player/plugins/abr/probe.ts`)
      takes the same judge: probe and live bytes together, plus the byte check. It has the same
      gap.
- [ ] If the judge changes, update the draft's probe rule.
- [ ] Probe size from the measured live rate (`swma.ts`): keep it or go back to the nominal
      bitrate. The pilot's logs showed live at or above nominal on the 2 Mbps rung, so it changed
      little.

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
