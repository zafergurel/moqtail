# What probing adds to a relay's load under an ABR: a model

Draft for review, 2026-12-05; jitter added (section 5.1), cost per object and cores (3.1, 3.2). Numbers come from `a2-sweep`, `a2-sweep-off` and `pilot6-base`
(see `dev/probing-study-notes.md`). Section 7 lists what the review found, and section 8 lists the
decisions that are yours to make.

## 1. The question and the short answer

A viewer whose ABR uses track probes asks the relay for extra traffic now and then: a probe
before an up-switch, and repeated probes while it sits below a rung it can't reach. The question
is how much of the relay's load those probes are, for a given mix of viewers.

The short answer: probing's share of the relay's CPU is about 1.8 times probing's share of the
bytes it sends, and the bytes share depends almost entirely on how often viewers probe. With the
player's current rules:

| Viewers                                          | Probe bytes / media bytes | Relay CPU share of probing |
| ------------------------------------------------ | ------------------------: | -------------------------: |
| At the top rung                                  |                       0 % |                        0 % |
| Stuck below a rung, backoff at its 40 s maximum  |                     2.9 % |                      4.9 % |
| Stuck below a rung, measured (trace D, 60–120 s) |                    6–10 % |                    10–15 % |
| Short, eventful sessions (`pilot6-base`, all)    |                    10.9 % |                     16.4 % |
| A mix: 70 % top, 20 % stuck, 10 % climbing       |                     1.7 % |                      2.9 % |

The mix is an example, not a measurement. Section 9 replaces it with one day of real viewers
(Puffer), probing added to Puffer's own ABRs where they missed an up-switch: probing is
0.01–0.02 % of the relay's CPU, and the default limit of 64 probes at once refuses almost none
(0.09 % at 1,645 viewers fully in step).

## 2. The model

For N viewers, the relay's CPU is

    CPU = N × (α · M + β · P)

- M: a viewer's mean media rate, in Mbit/s.
- P: a viewer's mean probe rate, in Mbit/s, averaged over the session (probe bits / session
  time).
- α: the relay's CPU per Mbit of media.
- β: the relay's CPU per Mbit of probe.

Probing's share of the relay's CPU is then

    share = β·P / (α·M + β·P) = k·ρ / (1 + k·ρ),   with ρ = P / M and k = β / α

ρ is probing's share of the bytes, measured per viewer or per audience. k is the relay's relative
cost of a probe byte, measured once per relay build.

P splits into how often a viewer probes and how big each probe is:

    P = λ · b

- λ: probes a viewer gets per second.
- b: the bits of one probe. The player asks for 1 s at `next / 0.9 − current`, so with a
  ladder that doubles, b ≈ 1.22 × M × 1 s. A probe is about 1.2 s of the viewer's own media.

So, for a doubling ladder, ρ ≈ 1.22 · λ (λ in probes per second), whatever the bitrate.

## 3. The relay's constants, from A2

`a2-sweep` and `a2-sweep-off` ran 50 to 500 viewers of a 1 Mbps track (Cubic, 3 reps). The CPU
figures repeat within about 1 point of a core between reps.

| Constant | Value                                                         | From                                           |
| -------- | ------------------------------------------------------------- | ---------------------------------------------- |
| α        | 1.64 ms of CPU per Mbit of media (0.164 % of a core per Mbps) | no probes, 500 viewers: 83.7 % of a core       |
| β        | 2.6–3.3 ms of CPU per Mbit of probe                           | staggered, aligned and every2, 300–500 viewers |
| k = β/α  | 1.6–2.0; the examples use 1.8                                 |                                                |

Per probe, β is 3.2–4.0 ms of CPU for one `d1000-r1222223` probe (1.22 Mbit):

| Run                       | Viewers | Probes started a second | CPU per probe |
| ------------------------- | ------: | ----------------------: | ------------: |
| staggered, default limits |     300 |                      30 |        3.3 ms |
| staggered, default limits |     500 |                      50 |        3.2 ms |
| aligned, limits off       |     300 |                      30 |        3.5 ms |
| aligned, limits off       |     400 |                      40 |        3.7 ms |
| every2, limits off        |     300 |                     150 |        3.6 ms |
| every2, limits off        |     500 |                     250 |        4.0 ms |

A probe byte costs the relay about 1.8 media bytes. The likely reasons: a probe sets up a
subscription and its own stream per object (`g1`), and a media byte is shared by a fan-out
that's already set up. The data can't yet tell a cost per probe from a cost per byte, because
every A2 probe had the same size (section 7.1).

### 3.1 Cost per object and per packet, on one core

The `a2-core-*` runs pinned the relay to one core (`--relay-cpu 3`), no probes, 3 reps:

| Track                  | Packets per object | Relay CPU per viewer | CPU per object delivered | One core serves             |
| ---------------------- | -----------------: | -------------------: | -----------------------: | --------------------------- |
| 100 kbps, 30 objects/s |                  1 |    0.053 % of a core |                  17.5 µs | 1,415 viewers [1,370–1,550] |
| 1 Mbps, 30 objects/s   |                  3 |              0.085 % |                  28.3 µs | ≥ 640 (the link at 1,000)   |
| 1 Mbps, 10 objects/s   |                  9 |              0.070 % |                    70 µs | 320–640 (the link's bursts) |

The two 1 Mbps tracks send the same bytes and packets a second and differ by 20 %; the two
30-object tracks send the same objects and differ by 60 %. So the cost is neither per byte nor
per packet alone. A fit to all three:

    CPU per viewer-second = objects/s × (11 µs + 6.5 µs × packets per object)

The model's α·M and β·P become the same form with the media's and the probe's objects and
packets. For media at 30 objects a second it changes little; it matters for probes, whose
objects (`g1`, one per stream) and packets differ from the media's, and is the likely reason a
probe byte costs about 1.8 media bytes. Section 7.1 has the probe-duration run that would fit
β the same way.

On one core, viewers run late from 75–85 % CPU, not 100 %: each object has to reach every
viewer before the next is due, and the burst doesn't fit before the average does.

### 3.2 Cores: diminishing returns

Relay CPU per viewer of 100 kbps with the relay pinned to 1, 2 and 3 physical cores
(`a2-core-100k30`, `a2-core2-100k30`, `a2-core3-100k30`):

|                                    Cores |   640 viewers | 1,280 viewers | Against 1 core |
| ---------------------------------------: | ------------: | ------------: | -------------: |
|                                        1 | 0.053–0.055 % | 0.051–0.052 % |              1 |
|                                        2 | 0.056–0.058 % | 0.056–0.057 % |           1.08 |
|                                        3 | 0.059–0.061 % |       0.059 % |           1.14 |
| 6 cores, 12 threads (1 Mbps, `a2-sweep`) |               |               |           1.96 |

Each core added costs about 7 % more CPU per viewer, a contention term:

    CPU per viewer on n cores = CPU on 1 core × (1 + σ·(n − 1)),   σ ≈ 0.07

At 12 threads that predicts 1.77 against the 1.96 measured (6 cores with hyperthreads, a
different track): roughly right. CPU capacity then grows as n / (1 + σ·(n − 1)): 1.87 cores' worth at 2 cores, 2.6 at 3, and at 12 threads 6.8 (6.1 with the measured 1.96).

Viewer capacity on more than one core isn't measured yet: hp, the tester, missed packets in 5 of the 7 trials
at 1,280 viewers or more on 2 and 3 cores (about 38,000 packets a second and up), and in one at
640, before the relay's limit. 2
cores served 2,560 viewers at 70 % per core with every viewer served, more than twice one core's
1,415. More cores share each object's fan-out, so the deadline that limits one core at 75–85 %
loosens. Measuring it needs a second tester host.

## 4. How often a viewer probes (λ), from the player's rules

The player (`scripts/probing/player/controller.ts`) probes in two cases:

- **gate:** the ABR rule wants to go up, and a probe has to pass first.
- **stuck:** the viewer is below the top rung, nothing changed for 10 s (`STUCK_AFTER`: no up,
  down or stall), and the backoff is over.

A failed probe grows the backoff: 5, 10, 20, then 40 s (`BACKOFF`). A pass resets it. An
up-switch needs two passes in a row (`PASS_FRESH` 10 s), so it costs at least two probes.

That gives a viewer four states:

| State                            | λ                                              | ρ (doubling ladder)       |
| -------------------------------- | ---------------------------------------------- | ------------------------- |
| At the top rung                  | 0                                              | 0                         |
| Climbing (startup, after a drop) | 2 or more probes per rung climbed              | 2.44 s of media per rung  |
| Stuck, probes always fail        | 1 per about 42.5 s once the backoff is at 40 s | 1.22 / 42.5 = 2.9 %       |
| Stuck near the next rung         | higher: a probe that passes resets the backoff | measured 6–10 % (trace D) |

The "stuck near the next rung" row matters most. On trace D (a constant 3.8 Mbps), viewers stuck
at 2 Mbps keep probing for 4 Mbps (a 2.44 Mbps probe on top of 2 Mbps media is 4.44 Mbps, over
the link). Most probes fail, but some pass. In 3 of 5 reps a viewer went up to 4 Mbps and came
back down, and each pass reset the backoff. Its probes came 1 to 23 s apart, not 40.

### Measured: `pilot6-base` (SWMA with probes, BBR, 5 reps per trace)

| Trace                       |  Session | Probes started a minute (median) | ρ (median) |
| --------------------------- | -------: | -------------------------------: | ---------: |
| A: 2, 5, 1.2, 2 Mbps steps  |    100 s |                              8.5 |      9.6 % |
| B: 8, 4, 7, 2, 4 Mbps steps |    125 s |                             10.6 |     13.4 % |
| D: 3.8 Mbps constant        |    120 s |                              6.5 |      8.9 % |
| All 15 sessions             | 28.6 min |                              8.8 |     10.9 % |

- ρ is measured from the probe objects the player received, against the media bytes.
- 69 of the 252 probe starts (27 %) delivered no bytes, and 65 of them were followed by a new
  start within 1.5 s: refusals, most likely "too soon after the last probe" (the relay's 1 s
  `session_min_gap`). They cost a control round trip, not bytes. Delivered probes: 6.4 a minute.
- pilot6 ran a player that logged one decision per tick, so a probe's outcome was overwritten
  when the next probe started in the same tick. The current player logs all of them (ff08b858).
- These sessions are short and start at the lowest rung, so climbing dominates. None reached
  the top rung (8 Mbps). They are the busy end of the range, not a typical session.

## 5. Peaks: probes at once

The mean doesn't size the relay; the peak does. The relay holds a probe for about its 1 s
duration.

**Independent viewers.** With N viewers stuck and probing once per 42.5 s, the probes running at
once are about Poisson with mean N / 42.5. Against the default `relay_concurrent: 64`:

| Viewers stuck | Mean probes at once | P(more than 64 at once) |
| ------------: | ------------------: | ----------------------: |
|           500 |                11.8 |                   1e-16 |
|         1,000 |                23.5 |                   2e-12 |
|         2,000 |                47.1 |                   0.8 % |
|         3,000 |                70.6 |                    76 % |

**Viewers in step.** An event that hits many viewers at once (a shared bottleneck dropping, a
stream starting, the relay itself congesting) puts them in step. The player's timers then keep
them in step: `STUCK_AFTER` counts from the same down-switch, and the backoff steps are fixed.
So N viewers probe in the same second, 10 s after the event. That's the `aligned` schedule, and
A2 measured it:

- Limits off, 500 viewers of 1 Mbps: the probe second needs 1.12 Gbps, the link carries 977 Mbps,
  and 171 to 198 viewers ran late in every rep.
- Default limits, same load: 87 % of the probes refused, every viewer served.

The worst case comes when the event is the relay's own congestion: viewers drop, then probe
together 10 s later, and add load where there's least room. The limits are what stop that
feedback, which is the case for having them (D19).

### 5.1 Jitter: spreading viewers in step

Jitter scales each of the player's waits by a random factor. Symmetric jitter leaves a viewer's
mean wait, and so λ and the mean share, unchanged. It changes only the peak. Two kinds help:

- **Timer jitter:** `STUCK_AFTER` and each `BACKOFF` step scaled by U(1 − j, 1 + j).
- **A spread first probe after an event:** the first wait drawn from U(10, 10 + s) s, so it is
  never shorter than now. Combined here with ±25 % on the backoff.

A simulation (`scripts/probing/analysis/probe_peaks.py timers`): N viewers knocked
down by one event at t = 0, every probe fails afterwards (the worst case for the backoff), each
probe held 1 s, judged 2.5 s after its start, no relay limit. Most probes running at once:

| Player timers                       | 500 viewers: first round | 500: after 120 s | 2,000: first round | 2,000: after 120 s |
| ----------------------------------- | -----------------------: | ---------------: | -----------------: | -----------------: |
| Fixed (today)                       |                      500 |              500 |              2,000 |              2,000 |
| ±10 %                               |                      285 |               66 |              1,037 |                246 |
| ±25 %                               |                      123 |               38 |                436 |                106 |
| ±50 %                               |                      105 |               24 |                411 |                 74 |
| First probe in 10–30 s, ±25 % after |                       78 |                - |                263 |                  - |
| First probe in 10–50 s, ±25 % after |                       53 |                - |                177 |                  - |

- Without jitter the group never comes apart: every round is the aligned peak.
- Timer jitter breaks the group up over a few rounds: after two minutes, ±25 % brings 500
  viewers from 500 to 38 probes at once, about the 12 of independent viewers.
- The first round is the hard one. Jitter on a 10 s wait spreads it over a few seconds, and
  the early viewers' second probes (5 s later) land on the late viewers' first. Only a wider
  first wait gets 500 viewers under 64 at once.
- The price is time: a first wait of 10–50 s delays a viewer's recovery by 20 s on average.
  Probes per viewer in the first minute fall from 3.7 to 3.0.
- At 2,000 viewers no player-side spread above gets under 64. The relay's limit stays the
  backstop; jitter makes it refuse fewer probes.

**On the relay's side, the retry time.** A simulation (`scripts/probing/analysis/probe_peaks.py retry`) of N requests
arriving together, a limit of 64, each probe held 1 s:

| Viewers in step | Retry after                | Refusals | Last probe admitted |
| --------------: | -------------------------- | -------: | ------------------: |
|             500 | 1 s, fixed (today)         |    1,708 |               7.0 s |
|             500 | 1 s + U(0, waiting / 64) s |      476 |               9.0 s |
|           2,000 | 1 s, fixed (today)         |   30,256 |              31.0 s |
|           2,000 | 1 s + U(0, waiting / 64) s |    2,262 |              34.1 s |

Spreading the retry over the time the queue needs cuts refusals 3.6 to 13 times, for 2 to 3 s
more until the last probe runs. The relay knows how many probes it's refusing, so it can size
the window itself.

The model with jitter: the mean share (sections 2 to 4) is unchanged; the peak for G viewers in
step is about G × h / W, where h is how long the relay holds a probe (about 1 s) and W the
width of the first wait's spread, until the rounds overlap. The relay's limit C caps it, and a
spread retry keeps the refusals near G instead of G² / 2C.

## 6. Worked example

A relay serving 2,000 viewers of a ladder topping at 8 Mbps, 70 % at the top, 20 % stuck, 10 %
climbing:

- ρ = 0.2 × 2.9 % + 0.1 × 10.9 % = 1.7 % (weighting each viewer equally; viewers at the top have
  the highest M and no probes, so weighting by bitrate makes it lower).
- CPU share = 1.8 × 1.7 % / (1 + 1.8 × 1.7 %) = 2.9 %.
- With stuck viewers at trace D's measured 8 % instead of 2.9 %: ρ = 2.7 %, CPU share 4.6 %.
- Peak: 400 stuck viewers average 9.4 probes at once; 64 is not reached unless an event puts
  them in step. If an event puts all 2,000 in step, today's timers ask for 2,000 at once; with
  ±25 % jitter and a first wait of 10–50 s, about 177, which the limit of 64 still refuses in
  part, but with a spread retry about 2,300 refusals instead of 30,000.

## 7. Review: what's uncertain or wrong

### 7.1 The model

- **β mixes a per-probe and a per-byte cost.** Every A2 probe was the same size, so the two can't
  be separated. If most of β is per probe, short probes cost almost as much as long ones and the
  model's `P = λ·b` form understates small probes. Fix: an A2 run with `--load-probe` at 0.5 s
  and 2 s, same schedule.
- **α and β are per object and per packet, not per byte** (section 3.1): about 11 µs per object
  delivered and 6.5 µs per packet, on one core. Small objects (audio, low rungs) cost more per
  bit than α says. The constants in section 3 are from all 12 threads, about twice one core's
  CPU per viewer (section 3.2); their ratio k holds, their absolute values don't for one core.
- **λ for stuck viewers is not set by the backoff alone.** Near a rung, false passes reset it
  (section 4). λ_stuck needs the pass probability, which depends on how close the capacity is to
  `next / 0.9`. Measure it on traces with capacity at, say, 0.8, 0.9 and 1.0 × `next / 0.9`.
- **The pilot sessions are short.** 100–125 s from the lowest rung is mostly climbing. A
  population estimate needs long sessions (10 min or more) per state, and a realistic share of
  viewers at the top.
- **CPU, not bytes, is the relay's limit only when the NIC has room.** On the 1 Gbps test bed,
  the link failed first (aligned, 500 viewers). The model should carry both: relay CPU and egress
  bits, with peaks for each.

### 7.2 The player: timers that keep viewers in step

`STUCK_AFTER` (10 s) and `BACKOFF` (5, 10, 20, 40 s) are fixed. Viewers that drop together probe
together, and keep doing so. Section 5.1 models the fix: ±25 % on every wait breaks a group up
within two minutes, and a first wait spread over 10–50 s after an event cuts the first round
about tenfold, at the cost of a slower recovery. This is a player change, not a relay change.

### 7.3 The relay: a fixed 1 s retry

When the relay refuses a probe because too many are running or the total rate is used up, it
says retry in `session_min_gap` (1 s), whatever the load (`libs/moqtail-probe/src/limits.rs`).
The player waits exactly that. So refused viewers retry together each second: with 500 viewers
in step and a limit of 64, about 1,700 refusals over 7 s. Section 5.1 models a retry spread over
the time the queue needs: 476 refusals instead of 1,708 for 500 viewers, and 2,262 instead of
30,256 for 2,000.

Separately, 27 % of `pilot6-base`'s probe starts delivered nothing and were retried about 1 s
later, most likely refused as "too soon after the last probe": the player asks for its next
probe before the relay's 1 s gap is over. Waiting `session_min_gap` in the player would save
those round trips.

### 7.4 What the A2 load test doesn't cover

A2's viewers probe on fixed schedules and never retry a refusal. The player retries. So A2's
default-limits results understate the control-message load under refusals, and overstate how
evenly probes spread.

## 8. Decisions for you

1. **The audience mix.** The share is dominated by how many viewers sit stuck below a rung. Do we
   take it from a published source (a CDN or player study), from the study's own traces, or
   present the share as a function of the mix (a chart over % stuck)?
2. **Validate with a replay test?** A load schedule where each viewer replays the probe times of
   a recorded ABR session, then predicted CPU against measured. It needs a new `--schedules`
   value that reads probe times from player logs.
3. **The β split and the packet question.** Add a probe-duration run to A2 (section 7.1)?
4. **Player jitter and the relay's retry time (5.1, 7.2, 7.3).** Change them now, which changes
   the method under test, or record them as findings and leave the method as part 1 had it? If
   we change them: how much jitter (±25 % is the suggestion), and is a first wait of up to 50 s
   after an event an acceptable slower recovery? An A2 run with `aligned` and the new timers
   would confirm the simulation.
5. **Long sessions for λ.** Use part 2's B runs (if they're long enough), or add a few 10-minute
   sessions per trace?

## 9. Real viewers: one day of Puffer

Sections 4–6 take how often viewers probe from our own pilot runs and an assumed audience. This
section takes it from real viewers and their real ABRs instead, with
`scripts/probing/analysis/puffer_replay.py`.

### 9.1 Why Puffer

[Puffer](https://puffer.stanford.edu/data-description) is a live TV service run by Stanford for
research. Real viewers watch seven US channels on their own home networks, and Puffer publishes
a log of every 2 s chunk it sends: when it sent the chunk, when the viewer acknowledged it, the
rung, its size and the ABR the viewer had. That gives what no lab run can:

- real networks: each viewer's throughput, second by second, for the whole session;
- a real audience: when viewers arrive and leave, how long they stay, which channel they watch;
- one clock for everyone: so probes from all viewers can be counted at the same moment.

The day used is Sunday 2026-11-29 (11:00 to 11:00 UTC): 44,123 streams (a stream is one
channel in one session), 7,894 watch hours, 329 viewers at once on average and 501 at most.
Each channel has 10 rungs, from 0.15–0.23 Mbps to 3.0–5.1 Mbps; the viewers' media averaged
4.8 Mbps.

Why this day:

- **Recent.** Puffer has grown since 2019: a typical day's log is five times larger (median
  32 MB in 2019, 155 MB in 2026). A recent day matches the service as it is now.
- **Busy.** A busy day is the hard case for a relay: more viewers at once and more chances for
  them to probe together. If the load and the limit hold on a busy day, they hold on a quiet
  one.
- **A whole day.** All 24 hours, so no interval is picked by hand.

How it was picked: the larger of two recent days (2026-11-29 and 2026-12-04), then ranked
against every published day by the size of its `video_sent` log, which grows with the hours
watched. It is busier than 99 % of the 2,855 days since 2019 and 96 % of the last 12 months;
it is the Sunday after US Thanksgiving. Over the last 12 months a weekday's log is about half
a weekend day's (median 128 against 236 MB). So it is a stress case, not an average day: a
typical weekday and a big live event (the 2024 Super Bowl, 386 MB) would show the range.

### 9.2 Why Puffer's ABR is the baseline

Probing isn't part of one ABR. It is a tool for any ABR that can't tell whether the network has
room for the next rung. Puffer's ABRs are strong, published algorithms (Fugu and its variants,
BOLA, BBA, Maguro, Unagi), run on these same viewers; Puffer gives each session one at random.
So the replay keeps every viewer on Puffer's own ABR and adds probing only where that ABR left
room: the viewer sat below a rung its network could carry, and the ABR didn't move up.

If good ABRs still miss up-switches, probing is needed even with a good ABR. A better ABR
misses fewer, so it needs fewer probes, and the relay's load shrinks with it.

What we tried first: replacing Puffer's ABR with the part 2 test player (SWMA). It started at
the lowest rung and climbed one rung at a time, its 10 s stuck timer always ahead of SWMA's 15 s
cool-off, while Puffer's ABR went straight to the top. That measured SWMA's slow start, not
probing, and is dropped.

### 9.3 How the replay works

A replay re-runs the recorded day with one thing added: probing. For each viewer it steps
through the log, one acknowledged chunk (2 s) at a time:

1. **Puffer's move.** The viewer plays the rung Puffer's ABR chose for that chunk.
2. **The network.** The chunk's size over its send-to-ack time. It includes a round trip, so it
   reads slow: a missed up-switch it finds is a real one.
3. **Our probes.** Below the top rung with no move for 10 s (the player's `STUCK_AFTER`), the
   viewer probes the next rung, asking (next ÷ 0.9) − current for 1 s. Two passes in a row move
   it up one rung; a fail waits 5, 10, 20, then 40 s.
4. **The gained rung** holds until Puffer's ABR reaches it itself, or the network can't carry
   it; Puffer's own moves always happen as recorded.

Two players bound the load:

- **Lower:** probes only where every reading of the last 10 s carried the next rung over 0.9.
  Every probe passes: the fewest probes that still catch every missed up-switch.
- **Upper:** probes whenever the viewer is stalled below the top, as a player that can't see the
  network does. A probe passes on the reading at its time; one fail in 17 passes anyway, as part
  1 measured.

Then, as before: every probe goes on one clock; copies of the day stack for bigger audiences
(shifted by up to 10 minutes, or in step); probes go through the relay's limit, a refused one
asking again 1 s later; and media and probes are priced with section 3.1's fit and 3.2's core
scaling, a core counting as full at 75 %.

### 9.4 Results

|                                    |             Lower |              Upper |
| ---------------------------------- | ----------------: | -----------------: |
| Probes                             |             7,559 | 11,443 (24 % fail) |
| Per watch hour                     |              0.96 |               1.45 |
| Streams with a probe               |               627 |                800 |
| Missed up-switches caught          |             2,487 |              2,758 |
| CPU a viewer, probes (one core)    | 0.00003–0.00004 % |  0.00005–0.00006 % |
| Probing's share of the relay's CPU |            0.01 % |        0.01–0.02 % |

Of the 2,487 rungs gained (lower), 86 % ended when Puffer's ABR reached the rung itself, a
median 4.5 s later (18 s or more for 1 in 10); 13 % ended when the network dropped first. In all,
viewers spent 6 hours more at a higher rung. With a 5 s wait instead of 10 s: 6,887 caught,
12.4 hours more, for 3.0–3.9 probes per watch hour.

By ABR (probes per watch hour, lower–upper; missed up-switches caught, lower):

| ABR                                        | Watch h |  Probes/h | Caught |
| ------------------------------------------ | ------: | --------: | -----: |
| Fugu, as published (`puffer_ttp_20190202`) |   1,140 | 0.19–0.53 |     60 |
| Fugu variant cl3                           |   1,123 | 0.12–0.59 |     43 |
| Maguro                                     |   1,119 | 0.34–0.84 |    137 |
| BBA (`linear_bba`)                         |   1,110 | 0.47–0.82 |    181 |
| Unagi                                      |   1,145 | 0.82–1.41 |    339 |
| Fugu variant cl4                           |   1,167 | 1.88–2.71 |    621 |
| BOLA (`bola_causalsim`)                    |   1,090 | 2.91–3.25 |  1,106 |

Every ABR missed some up-switches; the better ones need under a tenth of the probes the worst
needs.

Probes running at once (lower; upper within 15 %):

| Viewers (mean) | Shifted: most | Shifted: 99 % of seconds | In step: most | In step: 99 % |
| -------------: | ------------: | -----------------------: | ------------: | ------------: |
|   329 (Puffer) |            17 |                        2 |            17 |             2 |
|            658 |            24 |                        3 |            34 |             4 |
|          1,645 |            24 |                        4 |            85 |            10 |
|          3,289 |            32 |                        7 |           170 |            20 |
|          6,579 |            42 |                       11 |           340 |            40 |

The most at Puffer's scale, 17, is a real shared event: at 16:56:14 UTC, 17 viewers of one
channel (`fox`), all on BOLA, probed in the same second.

### 9.5 One relay, and its probe limit

Viewers one relay serves, media and probes together: 230 on 1 core, 431 on 2, 762 on 4, 1,024
on 6 and 1,237 on 8. Media is what limits it: at 4.8 Mbps, 1,237 viewers also need about 6 Gbps.

Probes refused at least once (lower; spread out, in step in brackets):

| Limit | 329 viewers |           658 |         1,645 |        3,289 |          6,579 |
| ----: | ----------: | ------------: | ------------: | -----------: | -------------: |
|    16 |      0.01 % | 0.1 % (0.9 %) | 0.1 % (4.8 %) | 0.2 % (17 %) | 0.8 % (> 20 %) |
|    32 |         0 % |  0 % (0.01 %) |   0 % (1.5 %) |  0 % (4.8 %) |  0.02 % (17 %) |
|    64 |         0 % |           0 % |  0 % (0.09 %) |  0 % (1.5 %) |    0 % (4.8 %) |
|   128 |         0 % |           0 % |           0 % | 0 % (0.09 %) |    0 % (1.5 %) |

With real viewers, the default of 64 refuses no probe up to 1,645 viewers spread out, and
0.09 % fully in step: more than one 8-core relay carries. Real probing needs far less; the limit is there for floods, a client or
many asking for probes on purpose.

### 9.6 What this doesn't show

- One day of one service. A weekday and a big live event would show the range.
- After our probes move a viewer up, Puffer's recorded moves go on. A real ABR would react to the
  higher rung; the replay can't know how.
- The network reading is the cautious one, so the missed up-switches found are real, and there
  may be more.
- Puffer's top rung is 3–5 Mbps; a higher ladder keeps more viewers below the top.
- The relay constants are from our 6-core host; 8 cores is the model's extrapolation.
