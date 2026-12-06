# Post outline: the relay load test whose limit was never the relay

Source: `dev/probing-study-notes.md` (D15, D17; "The first A2 pass"; "Where the load test's
delay comes from"; "The load test's limit after the storm"; "`a2-pass2` and the relay host's
qdisc"; "`a2-sweep`"; "`a2-sweep-off`"; "The relay on one core") and
`dev/probing-abr-load-model.md` (sections 3.1, 3.2 and 9). Numbers are from there; check them again
before publishing.

Working titles:

- "Our MOQ relay topped out at 60 viewers. The relay was at 10 % CPU."
- "Four bugs outside the relay: debugging a MOQ relay load test"
- "The average rate lies: fan-out bursts, a sleepy laptop and an ACPI storm"

## 1. Hook

- The load test said the relay serves about 60 viewers of a 1 Mbps stream. Past that, every
  viewer's p99 rose together, to 520 ms at 80.
- The relay used 7 to 14 % of one core, and its object processing p99 stayed under 1.3 ms.
- So the limit was somewhere else. Finding it took three days and three wrong turns. None of the
  causes was in the relay.

## 2. What we measure and why

- Context: MOQtail's probe tracks study. Part 2 asks what probes cost the relay (A).
- The reference model, borrowed from accepted benchmarking norms:
  - RFC 2544: throughput is the most load with no loss, found by binary search, with trials
    of at least 60 s.
  - RFC 7502 (SIP) and draft-evens-moq-bench: count served sessions, not bytes.
  - The KITE WebRTC SFU comparison (André et al., IPTComm 2018): the WebRTC parallel.
- The definition of "served": a viewer loses no object and its p99 stays within 50 ms of a
  baseline, the median p99 of 5 control viewers alone.
- Trials last 120 s after a 20 s warm-up. The search doubles from 10 viewers, then bisects to
  5 %.
- The rule that matters for this story: a trial counts only while the tester stays under 80 %
  of its CPU and NIC. The tester has to be shown not to be the limit.
- The setup: the relay on ubuntu (an HP ZBook 17 G5); all viewers come from one client process
  on hp (an i5-1035G1 laptop with a USB 3 gigabit adapter); a 1 Gbps LAN.

## 3. First symptom: everyone gets slow together (`a2-pass1`)

- 10 to 60 viewers passed. 70 and 80 failed.
- Every viewer's p99 rose together, not with its place in the fan-out order. So the relay
  wasn't serving them one after another.
- hp's NIC received 82 Mbps against the 89 Mbps the relay sent: something was being resent.
- The tester's CPU grew faster than the viewer count. That made the tester the first suspect.

## 4. Wrong turn: blame the client

- Table: p99 for one client process, then 2 × 40 and 4 × 20 processes, then loopback on the
  relay host, then different tokio worker counts.
- Splitting the client made it worse (median 44 → 272 ms). So it wasn't a lock in the client.
- Over loopback, the relay served 80 viewers at a p99 of 1.6 ms. The relay was clean.
- The same load varied tenfold from run to run. That pointed to something outside both
  processes.

## 5. Culprit 1: an ACPI interrupt storm on the relay host

- GPE 0x69 fired about 4,100 times a second on CPU 0: 2.37 billion in total, so it had been
  running for about 6.7 days. `kacpi_notify` workers took about 30 % of that core.
- The NIC's interrupt moves between cores. Whenever it landed on CPU 0, packets waited behind
  the storm.
- The fix: `echo disable > /sys/firmware/acpi/interrupts/gpe69`. ACPI interrupts fell to about
  10 a second, and 80 viewers went to a p99 of about 11 ms with no tail.
- Did it affect part 1's results? No. It takes many connections at once to show: 5 to 20
  viewers stayed within 1.5 to 2.4 ms while it ran.
- The harness now measures the ACPI interrupt rate before every run. A load test refuses to
  start above 500 a second.
- Aside: a firmware bug on a 2023 BIOS. The disable doesn't survive a reboot until the systemd
  unit is installed.

## 6. Culprit 2: loss that no counter saw

- After the storm fix, 80 viewers still failed. The relay's own API showed real QUIC loss:
  about 6 % of packets, about 3 congestion events a second per viewer, a congestion window held
  near 6 KB.
- The search through the counters: the relay's qdisc, both NICs, hp's UDP buffers and its
  softnet backlog. None of them moved.
- A red herring: iperf3 UDP lost 0.14 % at 90 Mbps. That turned out to be iperf3's own socket
  buffer, not the path.
- Ruling out false loss detection on a sub-ms LAN: with 100 ms of delay added, the loss stayed.
- The loopback run is the control: on the relay host, 0 lost packets.
- The break: install `ethtool` on hp. The USB adapter's `rx_missed` counter matched QUIC's
  lost packets almost exactly (38,494 against 38,450 at 90 s). The counter isn't in
  `/sys/class/net/*/statistics`, which is why nothing saw it.

## 7. Two more wrong fixes

- Raise the receive ring from 100 to 4,096: no change. The chip drops packets before the
  driver's ring.
- Turn off USB 3 link power saving (U1/U2): no better (32,394 missed).

## 8. Culprit 3: the CPU was asleep when the burst arrived

- The arithmetic: hp's C3 takes 1,048 µs to wake. At 1 Gbps, that's 125 KB arriving while the
  CPU wakes.
- The relay sends each 4,125-byte object to all 80 viewers back to back: 330 KB at line rate,
  30 times a second. The average is about 100 Mbps; the instantaneous rate is 1 Gbps.
- The adapter's small on-chip FIFO fills before the CPU collects it.
- The proof, as a table: as is, twice; LPM off; C2 and C3 off, twice; quarter-size bursts at
  the same rate. With C2 and C3 off, and with smaller bursts, nothing was lost.
- The run-to-run variance (807 vs 14,681 drops) comes from how often a burst happens to catch
  the CPU in C3.

## 9. Culprit 4: a forgotten queue on the relay host

- With hp fixed, `a2-pass2` stopped at 390 to 400 viewers for every probe schedule. The relay
  used under 1 % of a core per 10 viewers.
- The relay host's NIC had a root HTB from an earlier traffic-shaping script. Its `default 0`
  sends unclassified traffic, which is all of the relay's, to a 1,000-packet direct FIFO.
- The arithmetic: about 3 packets per viewer per frame, sent back to back. Past about 350
  viewers one frame's burst overflows the FIFO.
- Taking the HTB off (the kernel default, `fq_codel` with 10,240 packets) served 420 viewers
  with no loss, and 640 until hp's adapter dropped again.
- The same lesson a third time: a queue sized for an average rate drops fan-out bursts.
- The harness now takes the root HTB off for a load test and puts it back, class for class.

## 10. What changed in the harness

- An ACPI interrupt-rate check before each run.
- During a load test, the tester keeps only idle states that wake within 10 µs
  (`cpupower idle-set -D 10`), and re-enables them all on exit.
- The tester-limit rule gained UDP receive-buffer errors and the NIC's missed packets (read
  from `ethtool -S`). The second would have caught culprit 3 on the first run.
- For the per-core runs, three more tester limits, each found when a result looked wrong:
  - hp's client could open only 1,024 files, one per viewer's UDP socket: past about 1,020
    viewers new viewers failed to connect, and the search read it as the relay's limit. A load
    test now raises it to 65,536.
  - The USB adapter's missed-packet counter is 16 bits and wraps: one trial scored −62,540
    missed packets. The scoring now reads it modulo 65,536.
  - One viewer of 160 that failed to connect, with the relay at 11 %, ended a search at 155. One
    failed connection no longer fails a trial; two do.
- `--relay-cpu` pins the relay to a list of physical cores, and keeps the publisher off them
  and their hyperthread siblings.
- RFC 2544 already says this: calibrate the tester before trusting the device under test.

## 11. Takeaways

- Fan-out makes microbursts. A relay that sends one object to N subscribers produces line-rate
  bursts N objects long, whatever the average rate. Size receivers, testers and
  every queue between them for the burst: two of the culprits were small queues.
- Loopback on the device under test is the cheapest control there is.
- The relay's per-connection QUIC stats (lost packets, congestion events, cwnd) were the
  evidence that the loss was real. Expose them.
- Some counters live only in `ethtool -S`. Read them before blaming the network.
- A laptop makes a poor load tester unless its power management is pinned.
- Variance is a clue: a tenfold spread on the same load means something outside the process
  under test.
- To know what a core buys, pin the device under test. Spread over 12 threads, the relay used
  twice the CPU per viewer it used on one core.
- Size a limit from a real audience, not a guess. Too small, it fails all at once, not a bit
  at a time, as refused requests retry in step.
- Measure cost in the units the work comes in. The relay's cost is per object delivered and per
  packet, not per byte or per Mbps.

## 12. Results

Two sweeps, Cubic, 50 to 500 viewers, 3 reps, then the relay pinned to 1, 2 and 3 cores, then
what those costs mean for a real audience. Present them in this order.

### 12.1 What a probe costs: limits off (`a2-sweep-off`)

- The relay serves every probe. Table from the notes ("`a2-sweep-off`"): relay CPU without
  probes, and what aligned and every2 add at each load.
- The baseline: the relay costs about 0.17 % of a core per 1 Mbps viewer; 500 viewers take
  84 % of one core on a 12-thread host.
- every2 (each viewer probes every 2 s) doubles the relay's CPU at 500 viewers: +100 points.
- aligned (every viewer probes in the same second) fills the link: at 500 viewers the probe
  second needs 1.12 Gbps, the relay sends 977 Mbps, and 171 to 198 viewers run late in every
  rep. The mean rate is only 570 Mbps: another burst the average hides.
- How the relay's CPU splits between objects and packets is in 12.3.

### 12.2 Why a relay limits probes: default limits (`a2-sweep`)

- The same loads with the relay's default probe limits (64 probes at once). Every schedule
  served every load.
- The limits refused up to 87 % of aligned's probes and 74 % of every2's at 500 viewers. At 500
  viewers aligned added 3 points of CPU and every2 28, against 17 and 100 without limits.
  aligned served all 500 viewers, against none of the 3 reps without limits.
- Staggered (about a tenth of the viewers probing at once) stayed under the limit: no
  refusals, +16 points at 500 viewers. A well-spread schedule loses nothing to the limits.
- The point for readers: the limits keep the relay scaling whatever its subscribers ask for. A
  relay that serves probes without them turns a flood of probe requests into a cheap DoS.

### 12.3 What one core serves, and what more cores add (`a2-core-*`)

- The relay pinned to one core, no probes, a capacity search, 3 reps:

  | Track                  | Packets per object | One core serves                   | CPU per viewer |
  | ---------------------- | -----------------: | --------------------------------- | -------------: |
  | 100 kbps, 30 objects/s |                  1 | 1,415 viewers [1,370–1,550]       |        0.053 % |
  | 1 Mbps, 30 objects/s   |                  3 | ≥ 640 (the link ran out at 1,000) |        0.085 % |
  | 1 Mbps, 10 objects/s   |                  9 | 320–640 (the link's bursts)       |        0.070 % |

- One core can almost fill a 1 Gbps link with 1 Mbps viewers: 85 % of the core at 1,000.
- The cost is per object and per packet: the two 1 Mbps tracks send the same bytes and packets
  and differ by 20 %. About 11 µs per object delivered to a viewer plus 6.5 µs per packet fits
  all three. This corrects the "about 20 µs per packet" of the first sweeps.
- Viewers run late from 75–85 % of the core, not 100 %: each object has to reach every viewer
  before the next is due. One more burst that the average hides.
- The 10 objects/s track fails on the link, with the relay at 45 %: a 12.5 KB object to 640
  viewers is an 8 MB burst, 64 ms on 1 Gbps, over the 50 ms bound.
- More cores, diminishing returns: each core added costs about 7 % more CPU per viewer (1.08
  at 2 cores, 1.14 at 3; 1.96 on all 12 threads). In usable CPU, 2 cores are worth 1.87 and 3
  are worth 2.6.
- Viewer capacity past one core: hp, the tester, ran out first (missed packets in 5 of 7 trials
  at 1,280 viewers or more). 2 cores served all 2,560 viewers at 70 % per core, more than twice
  one core: more cores share each object's fan-out, so the deadline loosens.

### 12.4 What real viewers would cost: a day of Puffer

- The lab gives the cost per probe; how often real viewers probe needs real viewers. Puffer, a
  live TV service Stanford runs for research, publishes a log of every 2 s chunk it sends: when
  it was sent and acknowledged, its rung and TCP's delivery rate. One day (Sunday 2026-11-29):
  44,123 streams, 7,894 watch hours, 329 viewers at once on average.
- The simulation, in one paragraph: take each viewer's network from the log (its chunks'
  throughput, read low and high since neither is exact), run our player's rules on it (start at
  the lowest rung, SWMA picks the rung, two passing probes before every up, a probe after 10 s
  stuck below the top, a growing wait after a fail), put every viewer's probes on one clock,
  stack copies of the day for bigger audiences, and price media and probes with 12.3's costs.
  `scripts/probing/analysis/puffer_replay.py`.
- Probing is 0.3–0.5 % of the relay's CPU. A viewer probes 33–38 times an hour watched, and
  64 % of those are the climb in a stream's first two minutes.
- Probes at once: at most 27 among Puffer's 329 viewers. That 27 is a real shared event: 22
  viewers of one channel, whose streams began hours apart, probed in the same second after
  something on the channel knocked them all down. Audiences fall into step on their own.
- One 8-core relay carries about 1,230 of these viewers (4.8 Mbps each, so also about 6 Gbps);
  media is the limit, not probes.
- The limit of 64 probes at once refuses nothing up to 1,645 viewers, more than one relay
  carries; with every viewer exactly in step, 1.6–3.5 %, each waiting at most 6 s.
- A limit that's too small fails all at once: it holds until the busy hour's average number of
  probes running reaches it, then more than a fifth are refused and pile up, because each
  refused probe asks again exactly 1 s later. 64 fails at about 3,300 viewers, 32 at 1,650.
  Rule of thumb: one probe at once per 25 viewers the relay can carry.
- Answer to 12.2's question, "do the limits hurt normal operation?": not at the default, for
  anything one relay can serve. They only bite on floods, which is their job.

### 12.5 Caveats

- At 400 and 500 viewers the tester (hp) missed a few hundred packets at most and is flagged.
- Capacity on 2 and 3 cores is a lower bound, set by the tester. One tester host can't load
  more than one core of this relay with 100 kbps viewers.
- The Puffer results are one day of one service, whose top rung is 3–5 Mbps; a higher ladder
  keeps more viewers below the top and probing. 8 cores is the model's extrapolation from a
  6-core host. Puffer publishes no licence on its pages: cite the dataset, don't republish
  its files.

## 13. Open questions for discussion

- Production: viewers behind bursty receive paths (USB NICs, laptops, Wi-Fi) see the same
  bursts. Should a relay pace fan-out across connections, not only within each one?
  Not measured.
- Persisting the GPE fix, and whether a BIOS update removes the storm.
- A second tester host, to measure the relay's viewer capacity on several cores.
- A spread retry for refused probes, so a limit that's too small degrades instead of
  collapsing. And starting viewers above the lowest rung, since the climb is most of the
  probing.
- More Puffer days (a weekday, a big live event) and a higher ladder.
