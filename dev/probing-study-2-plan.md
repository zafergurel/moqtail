# Probe tracks study, part 2

Part 1 (`dev/probing-plan.md`, tag `probing-study-1` on `zafergurel/moqtail`) showed that track
probes judge a switch correctly and that, in the browser player, they do as well as FETCH probes
on quality and better on switches. Part 2 asks what they cost the relay, and whether gating
up-switches on a probe improves established ABR rules, and under which conditions.

Part 2 uses track probes only. FETCH probes are not run again; part 1's numbers stand for them.

To avoid confusion with part 1's phases 0 to 5, part 2's experiments are named A and B.

## Questions

| ID  | Question                                                                                                                                                                                                                     |
| --- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| A   | What do probes cost the relay in CPU, memory and NIC load? How does the cost grow when many viewers probe at once?                                                                                                           |
| B   | For the dash.js default, LoL+ and SWMA, how do switches and MOS change when every up-switch needs a passing track probe? Under which conditions do probes help, and where don't they (low capacity, loss, a competing flow)? |

## What part 2 starts from

Checked against the source on 2026-12-02.

**Relay probe limits** (`apps/relay/relay.example.yaml`, `probe:`):

| Scope       | Keys and defaults                                                                                            |
| ----------- | ------------------------------------------------------------------------------------------------------------ |
| One probe   | `max_duration` 5 s, `max_bytes` 10 MB, `max_rate` 50 Mbps, `max_object_size` 1 MiB, `max_object_rate` 1000/s |
| One session | `session_concurrent` 1, `session_min_gap` 1 s, `session_bytes_per_minute` 50 MB                              |
| The relay   | `relay_concurrent` 64, `relay_total_rate` 500 Mbps                                                           |

**The player's ABR** (`libs/moqtail-ts/src/player/plugins/abr`). `abr()` is a small neural network
that picks Down, Stay, Up or Probe every 500 ms; hand-written rules decide which actions are
legal. With `probe: 'track'` a probe subscribes to `.session/.probe/d1000-r<rate>-g1` at
priority 255, where the rate fills the link up to the next bitrate over a 0.9 margin. The live
buffer (`liveBuffer()`) holds a 1 s target latency by default.

**The probe method** changed after part 1, before any part 2 run. Part 2 uses it everywhere: in
the library and in every harness controller. The decisions and their evidence are in
`dev/probing-study-notes.md` (D1 to D6, D10).

| Part      | Part 1                        | Part 2                                                                                                            |
| --------- | ----------------------------- | ----------------------------------------------------------------------------------------------------------------- |
| Layout    | the whole probe on one stream | one object per group, so one stream per object (`-g1`)                                                            |
| Judge     | rate: 0.95 of the probe rate  | at least 0.9 of the bytes, then the one-way delay trend against 1 / 0.95 - 1, by two standard errors; else unsure |
| Refusal   | a failed probe                | waits out the relay's retry interval, no failure                                                                  |
| Evidence  | three passes (as FETCH)       | two passes in a row, each fresh for 10 s                                                                          |
| Up-switch | the model decides             | on that evidence, without the model; SWMA re-probes on its next tick after a first pass                           |

An unsure probe records nothing and doesn't back off.

Any plugin can supply its own controller: `definePlugin` and the `AbrController` interface
(`attach`, `detach`) are public, and the player takes the first `abr-controller` feature. So new
ABR rules can live in the harness player (`scripts/probing/player`) without changing the
library's API.

**SWMA**, as implemented in the moq-vs-dash demo
(`~/development/moq-vs-dash/repos/demo/src/lib`):

- A sample is the throughput of one object as it arrives (`TPEstimator`), smoothed by a sliding
  window of the last 2 samples with outliers beyond 2 standard deviations dropped (`SWMA`).
- Up: the estimate exceeds 2.3 times the current bitrate on 3 events within 5 s. It goes to the
  highest rendition whose bitrate times 2.3 is within the estimate.
- Down: the estimate is under 1.5 times the current bitrate on 3 events within 5 s. It goes to
  the highest rendition whose bitrate times 1.5 is within the estimate. When none is, the demo stays
  where it is; the port goes to the lowest rendition (D21), the way the method should be: a link
  below the lowest rung's margin otherwise leaves the player stalling on its rung.
- Congestion: 5 skipped groups within 5 s send it to the lowest rendition and reset the
  estimate. The port counts skips from every media request's `orderinggap`, not only the
  playing track's, and takes one sample per group (its keyframe).
- 15 s cool-off after a switch or a congestion event; ABR starts 5 s after the first estimate. The
  demo's cool-off holds every decision; the port's holds only ups (D22), the way the method should
  be: a down is the safe direction, and waiting on a link that fell means stalling.

**dash.js** v5.3.0 (`src/core/Settings.js`, `src/streaming/controllers/AbrController.js`):

- Active by default: ThroughputRule, BolaRule, InsufficientBufferRule (safety 0.7),
  SwitchHistoryRule and AbandonRequestsRule. DroppedFramesRule, L2A and LoL+ are off.
- Throughput: EWMA with a fast half-life of 3 s and a slow one of 8 s, the lower of the two,
  times a safety factor of 0.9.
- The default strategy is dynamic: it uses BOLA once the buffer reaches `hybridSwitchBufferTime`
  (12 s) and goes back to throughput below half of it (6 s). With a live buffer of 1 to 4 s it
  never reaches BOLA, so the dash.js default is, in effect, the throughput rule with the buffer
  and switch-history rules. BOLA is not tested.

**Hosts.**

| Host                         | CPU                           | Memory | NIC   |
| ---------------------------- | ----------------------------- | ------ | ----- |
| Relay and publisher (ubuntu) | i7-8750H, 6 cores, 12 threads | 32 GB  | 1 GbE |
| Client (hp)                  | i5-1035G1, 4 cores, 8 threads | 8 GB   | 1 GbE |

The relay host has `pidstat`, `mpstat`, `sar` and `perf`. The client host has `perf`. The user's
desktop Chrome on the relay host is closed during A. hp's NIC carries 934 Mbps (iperf3,
2026-12-04).

## A: relay cost

### The reference model

A measures probes against the relay's capacity for plain media, by the method the IETF's
benchmarking working group uses for network devices, and as WebRTC media servers are load
tested:

- **RFC 2544** (benchmarking methodology) and **RFC 1242** (its terms). Throughput is the
  highest load the device under test forwards with no loss, found by a binary search over the
  offered load. Each trial runs for at least 60 s, and latency is measured at that load.
- **RFC 7502** (benchmarking SIP devices) applies RFC 2544 to a session protocol: the benchmark
  is the highest session rate the device sustains over an extended period without failures.
- **draft-evens-moq-bench** (benchmarking MOQ relays; an expired individual draft) applies the
  same idea to MOQ: one publisher, a relay, and N subscribers, and the benchmark is how many
  subscribers the relay supports. Its per-subscriber metrics are objects sent and received, lost
  objects, receive variance against the publishing interval, and bits per second. Its example
  results accept a load with no lost objects and relay CPU under 95 % of a core.
- **WebRTC media servers** (the KITE comparison of open-source SFUs, André et al., IPTComm
  2018): load rises one client at a time until quality fails, with each server on identical
  hardware, and client-side quality (bitrate, RTT, frozen video) beside server CPU, memory and
  bandwidth.

So A measures **capacity**: the most viewers the relay serves while every viewer gets every
object on time, first with media alone, then with probes. The cost of probing is the capacity
it takes away, and the CPU and delay it adds below that point.

**Device under test:** the relay process on ubuntu, with its default config, `congestion_control`
Cubic, probing on. **Tester:** the Rust client on hp, one process with N sessions. The publisher
runs on ubuntu beside the relay, as in part 1. The user's desktop Chrome on ubuntu is closed for
A, so the relay host runs only the relay, the publisher and the samplers.

**A viewer is served** in a trial when, over the measured window:

1. it loses no objects (each object of each group it subscribed to arrives), and
2. its live delay p99 (send stamp to arrival) is within 50 ms of the baseline: the median p99
   of the five control viewers alone, once per relay start.

A trial passes when every viewer is served. RFC 2544 allows no loss; the delay bound is ours,
because a live viewer fails on delay before it loses objects. 50 ms is about one frame interval
plus clock error between the hosts.

**Trials:** 120 s, the first 20 s discarded as warm-up, so the 100 s measured meet RFC 2544's 60 s
minimum. The capacity search doubles N from 10 until a trial fails, then bisects to within 5 %
(RFC 2544's binary search). Each capacity is found 3 times; report the median and the range.

**Tester calibration** (our rule, so the tester's limits aren't read as the relay's): before A, hp
runs N sessions against a relay on hp itself (loopback), to find where hp's CPU limits it. A trial
counts only if hp stays under 80 % CPU and under 80 % of its NIC (934 Mbps measured with iperf3,
2026-12-04). With 1 Mbps viewers, hp's NIC allows about 750 before probes; if hp's CPU limits
first, the viewers' rendition drops to 0.5 Mbps.

### A1: cost of one probe

One viewer plays one rendition and probes on a schedule. The relay's CPU per second of probe is
set against its CPU per second of serving the same bytes as media to a second subscriber.

| Factor      | Values                                                                                    |
| ----------- | ----------------------------------------------------------------------------------------- |
| Probe rate  | 1, 3, 8, 20 Mbps (`d1000-r<rate>-g1`)                                                     |
| Layout      | `-g1` (one object per group, one stream each; the final method) against one group a probe |
| Object rate | 50 a second (the final method's 20 ms pacing) and 120, at 3 Mbps                          |
| Link        | Unshaped                                                                                  |
| Repetitions | 30 probes a cell                                                                          |

Output: relay CPU microseconds per probe byte, per probe object and per probe stream, against
the same for media. This separates generating and pacing a probe from sending its bytes, and
shows what one stream per object costs.

### A2: capacity with viewers probing

N viewers, each playing the 1 Mbps rendition and probing for the 2 Mbps one at the final
method's rate (2 / 0.9 − 1 ≈ 1.22 Mbps, `d1000-r1222223-g1`). Five control viewers play without
probing in every trial; they are counted in N and must be served like the rest.

| Factor         | Values                                                                          |
| -------------- | ------------------------------------------------------------------------------- |
| Probe schedule | None (the reference); every 10 s, staggered; every 10 s, all at once; every 2 s |
| Relay limits   | Defaults; `relay_concurrent` 8; limits off (`relay_concurrent` 10000)           |
| Link           | Unshaped                                                                        |
| Search         | Capacity search per cell, as above, 3 times                                     |

"All at once" is the flash crowd: every viewer probes in the same second, as after a shared
congestion event. The probe a viewer asks for is the same whether or not the relay refuses it;
refusals are counted, and a refused viewer still has to be served.

Measured every second:

- Relay process: CPU split into user, system and softirq (`pidstat -u -t`, `mpstat`); RSS and
  threads (`pidstat -r`).
- NIC: transmit Mbps and packets per second, drops and errors (`sar -n DEV,EDEV`, `ethtool -S`).
- Relay: object processing time (relay-api `latency_report`, `slowlog`) and probe refusals by
  limit.
- Every viewer: objects received and lost, live delay p50, p95 and p99, receive variance against
  the 1/30 s publishing interval, and bits per second (draft-evens-moq-bench's metrics).
- Client host: CPU and NIC, to discard trials where the tester was the limit.

Output, per schedule and limit setting:

- **Capacity**: viewers served, against the no-probe reference. The cost of probing is the
  share of capacity it takes (1 − capacity with probes / capacity without).
- Relay CPU, memory and NIC load against N, below capacity.
- The control viewers' delay against N, and whether the relay limits keep the relay below its
  capacity under the flash crowd.

### A3: viewers sharing one bottleneck

K browser players behind one shaped link (tc on the relay's egress to the client host's address),
all on the part 1 ladder with `abr({ probe: 'track' })`. With K players probing on one link, each
probe also sees the others' media and probes.

| Factor      | Values                              |
| ----------- | ----------------------------------- |
| Players K   | 1, 2, 4                             |
| Link        | Part 1's traces A to D, scaled by K |
| Congestion  | BBR, Cubic                          |
| Repetitions | 5                                   |

Output: wrong up-switches, stalls and Jain's index across the K players, against K = 1. The
client host runs at most four headless Chrome players; check its CPU before trusting K = 4.

## B: when probes help an ABR rule

B asks where a passive ABR rule goes wrong on up-switches, which probe trigger fixes each
failure, and what the fix costs in switches, MOS, bytes and live latency.

### Controllers

| ID         | Rule                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| ---------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Throughput | dash.js's default for low-latency live (`dashjs.ts`): EWMA throughput (3 s and 8 s half-lives, weighted by download time, the lower) times 0.9, capped by the switch-history rule. The insufficient-buffer rule doesn't run in low-latency mode, and BOLA starts only above a 12 s buffer                                                                                                                                                                        |
| LoL+       | dash.js's LoLpRule (`dashjs.ts`), standalone as dash.js's low-latency samples run it: a self-organizing map picks the rendition from throughput, latency, rebuffering and switch history, with dynamic weights. Its playback-rate control is left off; the player's live buffer keeps latency, as for the other rules. With that buffer (about 0.9 s) and 1 s groups its buffer guard makes it flap between rungs; it stays as dash.js has it (study notes, D16) |
| SWMA       | The moq-vs-dash demo's rule, as above                                                                                                                                                                                                                                                                                                                                                                                                                            |
| ML         | The player's `abr()`, as in part 1. Reference only: it already probes for every up                                                                                                                                                                                                                                                                                                                                                                               |

**The throughput sample.** Live media arrives at its own bitrate, so a sample over a group or a
second only measures the bitrate, never the link: a rule fed that way never goes up (part 1
phase 3's "no probe" method needed a timer to go up at all). The only capacity signal a passive
rule gets is the burst rate of one object: its bytes over the time from its first byte to its
last, idle time between objects excluded. That is SWMA's sample (one per group, its keyframe).
dash.js's low-latency sample (`_calculateThroughputValuesForFetch`) is the same idea over a
segment: the bytes of the chunks that came in bursts over the time those bursts took. The
dash.js rules here take one sample per group from the objects that came in more than one read.

An object's burst rate shows the link only if the object spans several packets and the relay
sends it at once. On part 1's ladder a frame of the 8 Mbps rung is about 30 packets; one of the
0.5 Mbps rung is about 2, and its burst rate is mostly noise. This is why SWMA does poorly on
low-bitrate tracks, and it is the gap probes can fill. Part 1's traces never take the link
below 1.2 Mbps, so its runs barely played the low rungs.

### Where a passive rule goes wrong, and the trigger for each

| Failure                                                                                                                             | Where it shows                                              | Trigger                                                                                                                                                                                                                                       |
| ----------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Stuck low.** The estimate can't see capacity above the current rate, so the rule stays below a rung the link carries              | Low capacity; after trace A's rise at 40 s; trace B's rises | **Stuck timer (S).** No up for T s, below the top, live buffer at its target, no down in the last T s: probe the next rung. On a pass, go up. On a fail, back off as part 1 (5, 10, 20, up to 40 s); a switch resets it. T is 10 s by default |
| **Slow recovery.** After a down, the rule waits out its cool-off (SWMA 15 s) or its slow EWMA (8 s half-life) before it climbs back | Trace A at 80 s; trace B at 50 s and 100 s                  | **Recovery (R).** After a down, once the live latency is back at its target for 2 s, probe the rung it left                                                                                                                                   |
| **Slow start.** The rule starts low and climbs one rung per cool-off (SWMA also waits 5 s for its first estimate)                   | Every session's first seconds; trace B starts at 8 Mbps     | **Startup (U).** Probe the next rung as soon as the first rung plays                                                                                                                                                                          |
| **Climbing one rung at a time.** After a rise, each rung costs a cool-off                                                           | Trace A at 40 s (2 to 5 Mbps); trace B's rises              | **Chain (C).** After an up that S, R or U caused, probe the next rung at once, until one fails                                                                                                                                                |
| **Wrong up.** A burst after a queue drains, or a short spike, reads as capacity                                                     | Loss; the competing flow; trace B's drops                   | **Gate (G).** An up the rule wants waits for a passing probe for its target. A fail vetoes it and starts the backoff                                                                                                                          |

Every probe is `d1000-r<rate>-g1` with `r = N / 0.9 - L`, judged as above. An up on probe
evidence needs two passes in a row for its target; after a first pass the controller probes again
as soon as the relay allows. A probe starts only while the live latency is at its target, and
never at the top rung.

The full probe mode is G + S + R + U + C. The player logs the trigger behind every probe and
every up, and every vetoed up.

### Where probes should not help

These are predictions to check, not assumptions:

- **At the top rung, or with a rule that already sees the link.** A high rung (4 or 8 Mbps)
  with large frames gives the passive rule a usable burst rate; S then finds nothing to do.
- **Capacity just under the next rung** (trace D). Every probe fails. Probes are pure cost, and
  the backoff bounds it.
- **A competing flow.** The share a probe measures moves with the competitor's window. A probe
  can pass by taking bandwidth for 1 s that the competitor then takes back: G and S may add
  wrong ups.
- **Loss.** Part 1 phase 2: loss makes probes fail on links that fit. Probes then veto right
  ups and cost bytes.

### Conditions

Every condition uses part 1's ladder (0.5, 1, 2, 4, 8 Mbps). No ladder is made for part 2: a
ladder chosen to make probes look good would prove nothing. Every session starts at the lowest
rung, so the climb is measured. Each condition changes one thing from the baseline (BBR, 1 s live
buffer, no loss, no competing flow). Traces A, B and D: A and B have the rises, drops and
recoveries the triggers target, D is the case where probes can only cost. Trace C tested a step
during a probe, which part 1 settled.

| Condition      | Change                                                           | Targets                          |
| -------------- | ---------------------------------------------------------------- | -------------------------------- |
| Baseline       | None                                                             | Part 1's setup                   |
| Loss           | 1 % random loss on the shaped link                               | Wrong ups, and false probe fails |
| Competing flow | One TCP Cubic flow on the shaped link (part 1 phase 5's harness) | Wrong ups from a moving share    |

The pilot dropped the low-capacity condition (traces with a 1 Mbps reference). There the rung
that fits is mostly the lowest, so SWMA has nowhere to be stuck: trace D spent 0 s below fit with
and without probes, trace A 20 s of 98 with and without (`pilot3-low`). Starting at the lowest
rung gives the baseline traces the stuck-low case instead: without probes, SWMA spent 68 % of
trace A and 99 % of trace D below fit (`pilot4-base`). `experiment.sh --trace-reference` stays.

### Pilot

Before building three rules and five triggers, one small run checks that the approach works.

- **Build:** SWMA only, in the harness player, with two triggers: the stuck timer (S) and the
  gate (G). The track prober from part 1. A trace reference option in `experiment.sh` for the
  low-capacity traces (`player_result.py` already scores time below fit and wrong ups).
- **Run:** SWMA without probes and with S + G, on traces A and D, at the baseline and at low
  capacity, all on part 1's ladder, 3 repetitions: 24 sessions, about 2 hours.
- **Go, if all three hold:**
  1. Without probes, SWMA spends at least 20 % of the session below the rung that fits at low
     capacity. If not, SWMA isn't stuck in this setup, and B's premise needs rethinking.
  2. With S + G, that time halves or better and MOS rises, with no more wrong ups.
  3. On trace D, where every probe fails, probes cost at most 10 % of the media bytes and at
     most 100 ms of live p95 latency.

The criteria are set before the run. A failed criterion says what to change before B1: the
conditions (1), the triggers (2) or the backoff (3).

**Pilot runs** (BBR, part 1's ladder, 3 sessions a cell; seconds below fit, of about 99 s on A
and 119 s on D, and wrong ups a session):

| Run           | Change from the run before                                                  | A, no probes | A, S + G  | D, no probes | D, S + G  |
| ------------- | --------------------------------------------------------------------------- | ------------ | --------- | ------------ | --------- |
| `pilot-base`  | first build; sessions start at 2 Mbps                                       | 58.7, 0      | 29.3, 0.3 | 0, 0         | 13.9, 1.0 |
| `pilot2-base` | the judge waits for the last probe objects; congestion from `orderinggap`   | 55.2, 0      | 31.1, 0.3 | 0.3, 0       | 13.4, 1.0 |
| `pilot3-base` | sessions start at the lowest rung; probes sized from the measured live rate | 61.1, 0      | 37.1, 0.3 | 118.6, 0     | 33.2, 0.3 |
| `pilot4-base` | the judge counts probe and live bytes together; live delay logged           | 67.5, 0      | 36.1, 0.3 | 118.0, 0     | 36.9, 0   |

Against the criteria (`pilot4-base`): (1) holds: 68 % of trace A and 99 % of trace D below fit;
(2) half holds: time below fit drops 47 % on A and 69 % on D, MOS rises 2.12 to 2.34 on A and
3.60 to 4.00 on D, but A gets 0.3 wrong ups a session against none and stalls rise from 20.9 to
30.2 s; (3) half measured: probes cost 3.5 to 10.7 % of media bytes, one session just over the
10 % limit; the live delay measure didn't work (group numbers don't follow the wall clock).
Wrong ups here are counted with the fixed scorer (2026-12-04). The first scorer judged each
up-switch at the time of the switch before it, and counted 1.0 to 1.3 a session on A; of the
four it counted in `pilot-base`, two were the judge and two timing (a right pass, then the link
dropped before the switch landed).

After the pilot the probe changed again (`dev/probing-study-notes.md`, D1 to D6): back to the
probe's own bytes with a byte check and nominal sizes, then the delay-trend judge, one stream per
object, refusals waited out and two passes in a row. `pilot5-base` reruns the pilot with that
method, on traces A, B and D, 5 sessions a cell. Splitting wrong ups into probe errors and timing
is an open item.

`pilot6-base` (SWMA's backoff fixed, live delay from the publisher's send stamps), 5 sessions a
cell: time below fit falls 31 % on A, 24 % on B and 58 % on D with probes, with no wrong up.
Criterion 3 fails on D: while a probe runs, live p95 is 414–726 ms against 190–219 ms otherwise.
It is accepted, not tuned away: a probe that finds no room must fill the bottleneck queue to
show it, and the relay's priority can't keep live media ahead of a queue on the link. Shorter
probes gave false fits in part 1. B reports live delay while probing beside session delay and
states the cost; the backoff bounds how often it is paid (`dev/probing-study-notes.md`, D14).

**The two pilot triggers apart** (`trig-*`, `trig2-*`; D20 in
`dev/probing-study-notes.md`). `pilot-base` to `pilot6-base` ran only SWMA alone against S + G,
and SWMA alone made no wrong up-switch on A, B and D, so the gate's value was never tested. Four
arms (SWMA, + G, + S, + S + G), 5 sessions a cell, at baseline, 1 % loss and one TCP Cubic flow:

- **S** gets SWMA unstuck where SWMA can't go up itself. Its 10 s count from the end of SWMA's
  15 s cool-off (the first runs counted from the switch, so S fired inside the cool-off and probed
  ups SWMA would have made, at a stall cost). So timed: time below fit −40 % on D (5 of 5 stuck
  episodes ended by a probe-led up), B left to SWMA, no stalls after its ups, 1 wrong up in 47.
- **G** caught the only wrong ups SWMA made, all with the competing flow (2 of 4 on A, 1 of 8 on
  D); loss and trace B's drops didn't fool SWMA. With the flow, G also vetoed nearly every up at
  the fair share (B 13 of 15), so time below fit rose (B 24 → 63 s). Elsewhere it delayed right
  ups by about 5 s and vetoed 1 of 79, and cut stalls (A 17.6 → 3.9 s, B 2.5 → 0.5 s; MOS +0.5 on
  A and B), keeping SWMA lower when the link falls.
- **S + G**: G completes, and MOS matches G alone on B and D with less time below fit on D
  (64 against 94 s). On A it stalls more than G alone (11.6 against 3.9 s): S's early up shifts SWMA's
  cool-off so a right up to 2000k lands 2 s before A falls to 1.2 Mbps, and SWMA's down rule
  then finds no rung below the estimate and holds 2000k for 20 s or more.

So B3's "no G" and "no S" arms are answered for SWMA at baseline and the two conditions; B3 still
needs them for Throughput and LoL+. The wrong-up count by fit at landing misses G's main effect.
S's timing (from the end of the rule's cool-off) applies to B2's full mode. SWMA's down rule, the
demo's, held the top rung when nothing fit the estimate, SWMA's flaw, not the probes'; fixed by
D21. Rerun with it (`trig3-*`), both triggers beat G alone on MOS on A and B, a little lower on D. The
stalls left on A were SWMA's cool-off, which held downs as well as ups for 15 s after a switch;
it holds only ups since D22. Rerun with it (`trig4-*`), SWMA goes down within 6 s of A's fall and
its stalls there fall to 4–6 s; but SWMA's down rule then undoes probe-led ups on D that still
fit, which shrinks S's gain there. Since D23 a rung probes confirmed stays until the player stalls on
it; the hold is the probe layer's, so any rule keeps its own logic and probing stays optional. Rerun
with it (`trig5-*`), S takes D −61 % below fit at baseline (MOS 3.51 → 4.01); a held rung the
link fell just under waits for a stall, or since then for the forward buffer to fall under 0.5 s.
SWMA's own bands come first (D24): a sweep of `UP` and `DOWN` (`sweep1-*`) found 1.8 and 1.2 best
(MOS 3.10 against the demo's 2.96 at baseline and loss, below fit 44 s against 85 s); below the
grid (`sweep2-*`), `DOWN` 1.0 and 0.8 have no better MOS and stall more, so part 2
runs SWMA as `swma-u18-d12` and the probe arms rerun on top of it. Rerun (`trig6-*`), the gate
is what probing adds: MOS 2.67 → 2.80 and stalls 7.6 → 4.9 s over the nine cells, at a cost in
time below fit (42 → 67 s); the stuck timer no longer helps (MOS 2.52). The gate with D23's
hold off (`trig7-*`) has the same MOS (2.80) and fewer stalls (4.0 s), so the hold earns nothing and is
gone: probes only gate ups, and every down the rule asks for goes through. Rerun without it
(`trig8-*`), the stuck timer lowers the MOS in every cell (2.45) and both triggers sit under the
gate alone (2.59), so the gate alone is part 2's probing method on SWMA.
The headline comparison (`head1-*`, one run, 10 sessions a cell): the gate raises SWMA's MOS by
0.25 [0.16, 0.34] and cuts stalls by 4.2 s a session (p < 0.001 each), at 23 s more below fit, and
beats a cautious SWMA (`UP` 2.3) on MOS, stalls and time below fit.

### Stages

B runs in stages after the pilot, each deciding the next.

| Stage | Runs                                                                                                                                                   | Sessions | Hours |
| ----- | ------------------------------------------------------------------------------------------------------------------------------------------------------ | -------- | ----- |
| B1    | No probes: Throughput, LoL+, SWMA × 3 conditions × 3 traces × 5 reps; ML the same, for reference                                                       | 135 + 45 | 14    |
| B2    | Full probe mode: the three rules × 3 conditions × 3 traces × 5 reps                                                                                    | 135      | 11    |
| B3    | Leave one trigger out of the full mode (no G, no S, no R + U + C), the three rules, the two conditions where B2 differs most from B1, 3 traces, 3 reps | 162      | 13    |
| B4    | Stuck timer T at 5 and 20 s against B2's 10 s: Throughput and SWMA, baseline, 3 traces, 3 reps                                                         | 36       | 3     |

About 513 sessions and 41 hours. B1 alone answers where each rule fails, from its logs, before
any probe runs: if a rule never gets stuck, S has nothing to fix for it, and B3 can drop it.

### Scoring

Per session, as part 1: P.1203 mode 0 MOS, linear QoE, stalled seconds, mean bitrate and live
latency.

Per failure, from the trace's ground truth (the highest rung the link carries at each moment):

| Metric                                                                                 | Failure                        |
| -------------------------------------------------------------------------------------- | ------------------------------ |
| Time below fit: share of the session below the highest rung that fits (part 1 phase 3) | Stuck low                      |
| Up-switch delay: from the capacity first fitting a higher rung to the up               | Stuck low                      |
| Recovery time: from the capacity returning after a drop to the rung that fits          | Recovery                       |
| Startup time: from the first frame to the highest rung that fits                       | Startup                        |
| Wrong ups: ups to a rung that doesn't fit, and ups followed by a down within 10 s      | Wrong up                       |
| Down reaction time: from the capacity dropping below the current rung to the down      | (unchanged by probes; a check) |

Cost of probes: probe count and bytes as a share of media bytes, failed probes, vetoed ups that
were right (the link fit), and the live latency p95 during probes against outside them.

Each trigger's effect is the full mode against the mode without it (B3), tested per rule and
condition with the permutation test stratified by trace, as part 1. Output: for each rule and
condition, which failures the rule has without probes, which triggers fix them, and what they
cost. The boundary between "probes help" and "probes only cost" is the finding.

## Work

| #   | Work                                                                                                                                                                                 | Done when                                                              |
| --- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ---------------------------------------------------------------------- |
| 1   | Rust client: probes in `--sessions` load mode (`--probe-every`, staggered or aligned), control sessions, a probe log per session                                                     | 200 sessions probing from hp, with per-session logs                    |
| 2   | Harness: sample relay CPU, memory and NIC at 1 s (`pidstat`, `mpstat`, `sar`, `ethtool -S`) and snapshot the relay-api report                                                        | A smoke cell writes `<cell>.relay-stats.csv`                           |
| 3   | Harness: `experiment.sh --load` for A1 and A2, with relay limit overrides and the capacity search                                                                                    | One A2 cell end to end                                                 |
| 4   | Harness player: Throughput, LoL+ and SWMA controllers as plugins in `scripts/probing/player`, with the probe triggers (G, S, R, U, C) as switches; log each probe's and up's trigger | Each controller's rules have in-source tests; a smoke session per mode |
| 5   | Reuse the track prober from `plugins/abr/probe.ts` in those controllers                                                                                                              | A probe-mode session logs probe verdicts                               |
| 6   | Harness: `--controllers`, `--abr-mode none,full,no-g,no-s,no-ruc`, `--stuck-after`, `--loss`; K players for A3                                                                       | A B cell and an A3 cell run end to end                                 |
| 7   | Harness: `--trace-reference` for the low-capacity traces (done for the pilot; the condition was dropped)                                                                             | A low-capacity trace A plays the 0.5 to 2 Mbps rungs                   |
| 8   | Scoring: extend `player_result.py` and the part 1 scoring scripts with controller, mode, switch metrics and relay stats                                                              | Part 1's phase 4 numbers come out unchanged                            |

Order: 1 to 3, then run A1 and A2 while 4 to 8 are built; then A3 and B.

## Open decisions

- B's run budget: about 41 hours over four stages; B3 and B4 can shrink after B1 and B2.
