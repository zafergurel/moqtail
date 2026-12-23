# What the paper rests on, and what to rerun (2026-12-23)

Rule (the user's): no result from an old tool or method stays in the paper. The current stack:

- the relay's probe plugin, unchanged since 2026-12-04;
- the final probe, `d1000-r<N/0.9−L>-g1`;
- the delay-trend verdict with the byte check;
- two passes, each fresh for 10 s;
- the player with the switch fix (moqtail#526, `a672a3f1`).

## Inventory

| Paper part                               | Runs                                      | Tools and method                                                                                        | Status                                 |
| ---------------------------------------- | ----------------------------------------- | ------------------------------------------------------------------------------------------------------- | -------------------------------------- |
| Phase 1, probe shape (Table III)         | `phase1-*`, `p1c-*`, 2026-11-25 and 12-01 | Rust client; probe sized N − L; rate rule (0.95 receive ratio)                                          | **Old**                                |
| Phase 2, generalization (Tables I, IV)   | `p2-*`, 2026-11-25                        | same                                                                                                    | **Old**                                |
| Phase 3, closed-loop switching (Table V) | `p3-*`, 2026-11-26                        | Rust client; N − L; rate rule; its own up rule                                                          | **Old**                                |
| Phase 4, track vs FETCH (Table VI)       | `p4m-*`, 2026-11-27/28                    | player before the delay trend, two passes, byte check, one object per group, refusal fix and switch fix | **Old**                                |
| Phase 5, competing flows (Table VII)     | `p5-*`, 2026-11-30                        | same player as phase 4                                                                                  | **Old**                                |
| Re-judge of phases 1–3 (Section III-B)   | phases 1–3 raw arrivals                   | delay trend, but on old runs (probe N − L)                                                              | **Old data**                           |
| Relay cost (Fig. 3, Eq. 1)               | `a2-*`, 2026-12-04/05                     | the current plugin, the final probe shape; CPU doesn't depend on the verdict                            | **Current**                            |
| Puffer replay (Figs. 4, 5)               | offline                                   | the final probe rule; the 1-in-17 single-pass error comes from part 1                                   | **Current**, except that one parameter |
| SWMA bands                               | `sweep3-*`                                | current                                                                                                 | **Current**                            |
| The gate on SWMA (Table VIII, Fig. 6)    | `head2-*`, 270 sessions                   | current                                                                                                 | **Current**                            |
| The gate on dash.js's rule (Table VIII)  | `tput1-*`, 180 sessions                   | current                                                                                                 | **Current**                            |
| The probes' verdicts (Table IX)          | `head2-*` and `tput1-*` probes            | current                                                                                                 | **Current**                            |
| Recorded cellular links (Table X)        | `cell1-*`, 300 sessions                   | current                                                                                                 | **Current**                            |

All of Section V (phases 1–5, 5 tables) and the re-judge rest on old tools. Everything after it
is current.

## What the old parts are for, and what replaces them

### R1. Verdict accuracy on an emulated link (replaces phases 1–2 and the re-judge). Required.

This is the paper's first question and its "never said fits when it did not" claim, so it must
use the verdict that ships.

- **Tool and probe:** the Rust client as before, the final probe, scored with the delay-trend
  verdict (exists in `analysis/rejudge_trend.py`).
- **Ground truth:** the link is at least N plus headers.
- **Matrix, one factor at a time:**
  - switches 0.5→1, 1→2 and 2→4 Mbps;
  - links at 0.8, 0.9, 1.0, 1.1, 1.25 and 2 × N;
  - RTT 2, 100, 300 and 600 ms;
  - queue 70, 300 and 1000 ms;
  - loss 0, 1 and 5 %;
  - one Cubic TCP flow;
  - new: jitter 20 ms (`--jitter`), since a real path has it.
- **Controllers:** BBR and Cubic. **Repetitions:** 10.
- **Ablations**, on the 1→2 baseline only:
  - duration 500 ms and 2 s;
  - a greedy probe;
  - 30 objects per group instead of one.

  These keep the design choices backed.

- **Size:** about 2,000 sessions at about 12 s each (`p2-*` took 10–14 s): **about 7 h.**
- **Outputs:**
  - false fits and false no-fits per factor;
  - the live p95 cost;
  - the single-pass and two-pass wrong-pass rates, which feed R3.

### R2. Track vs FETCH probes in the player (replaces phases 4–5). Required if the paper keeps that comparison.

It answers "why a new track, not FETCH of cached media", the first question a MOQ reviewer
asks. The current player supports both (`play.ts`, `probe=fetch|track`, the library's ML ABR
and prober).

- **Traces:** A, B and D.
- **Controllers:** Cubic and BBRv3. BBR is left out: quinn's BBR bursts at start-up, which
  phase 4 already showed.
- **Competitors:** none, one Cubic TCP flow, one BBRv3 QUIC flow. **Repetitions:** 10.
- **Size:** 3 × 2 × 2 × 3 × 10 = 360 sessions at about 2 min each: **about 12 h.** With 5
  repetitions, about 6 h.
- **Outputs:** wrong ups, stalls, switches, bitrate, live delay, and Jain's index while
  probing.
- **The alternative** is to drop the FETCH comparison and say why. The ABR section already shows
  the track probe working. A MOQ venue would miss the comparison, though.

### R3. Puffer replay rerun (offline, minutes). Required after R1.

Take the single-pass and two-pass wrong-pass rates from R1 instead of part 1's 1 in 17, and rerun
`analysis/puffer_replay.py`. Nothing else changes.

### Phase 3: drop

The ABR section replaces it. Closed-loop switching on traces A–D with a real player and two ABRs
is `head2-*` and `tput1-*`. Phase 3's synthetic-rendition client and its own up rule add nothing
current.

## What the second review asks for that is optional

| Item                                                     | Size                                                | Value                                                                                                               |
| -------------------------------------------------------- | --------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------- |
| The gate on LoL+ (in the player as `lolp`)               | 9 scenarios × 2 arms × 10 = 180 sessions, about 6 h | Answers "why not the low-latency ABRs?". D16: LoL+ flaps with a sub-second buffer, so results may mostly show that. |
| Gate sensitivity: passes 1/2, freshness 5/10/20 s        | 3 scenarios × 4 settings × 10, about 4 h            | Answers "were the parameters tuned on the results?"                                                                 |
| 5G traces (Lumos5G or Irish 5G), more repetitions on LTE | 300 sessions, about 10 h                            | Answers "the traces are old"                                                                                        |

## Totals

- **Required:** R1 (about 7 h) and R2 (6–12 h) on hp, back to back, plus R3 offline. About one
  day of hp time.
- **The paper:** Section V is rewritten from R1 and R2 (5 tables) and phase 3 is dropped. The
  delay-trend paragraph in III-B loses the re-judge, since R1 is the measurement. The abstract's
  part 1 claims are restated from R1.
- **Optional:** LoL+, sensitivity, 5G: about 20 h more.

## Before R1 runs

- Check that the Rust client's probe subscription asks for the final probe name with g1 and
  N/0.9 − L. The runner takes `--probes`, so the probe names are explicit.
- Check that `rejudge_trend.py` scores the client's CSV with the byte check and 2σ, as the
  player does.
- Smoke test: 1 repetition of the baseline, about 10 min.
