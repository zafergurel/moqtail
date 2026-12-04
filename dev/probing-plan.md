# Probe tracks: design, implementation plan and test plan

Implements downlink probes from `draft-gurel-moq-probing` in MOQtail, then measures which
probe shapes and values make a good up-switch decision.

## 1. Scope

In:

- Downlink probes: SUBSCRIBE in (`.session`, `.probe`), Dynamic Probe Names, presets, the
  probe catalog, limits, error mapping, the probe object format.
- A relay config key for the congestion controller, so tests can compare BBR and Cubic.
- A probing mode in the Rust test client (`apps/client`), which is the measurement tool.
- Later, a probe-track backend for the player's ABR prober, next to the FETCH one it has.

Out, and why:

- Uplink probes (`.session`, `.sink`). The draft marks discovery and the result report TBD,
  and switching does not need them.
- The empty-namespace `.probe/<name>` form. It is a SHOULD and an open issue in the draft.
- Publisher-served probes. Same TODO state in the draft.

## 2. Design

### 2.1 Layout: core and plugins under `apps/relay`

Probing is an extension of the relay, so it is its own crate under the relay's `plugins/`
folder, not a file inside the core's `src/`. The core moved to `apps/relay/core` to make room.

```text
apps/relay/core/            the relay crate: knows no plugin, talks to them through relay-hooks
apps/relay/plugins/probe/   the probe plugin (crate relay-probe)
apps/relay/                 what operators use: Dockerfile, cert/, relay.example.yaml
apps/relay/plugins/api/     the observability plugin (crate relay-api), moved from apps/relay-api
libs/relay-hooks/           the seam: SessionTracks, SessionPeer, ProbeSettings
libs/moqtail-probe/         pure probe logic, shared by relay-probe and apps/client
```

| Crate                      | Depends on                                | Imported by                               |
| -------------------------- | ----------------------------------------- | ----------------------------------------- |
| `libs/moqtail-probe`       | nothing of the relay                      | `apps/relay/plugins/probe`, `apps/client` |
| `apps/relay/plugins/probe` | `moqtail-probe`, `relay-hooks`, `moqtail` | the relay's `main.rs` only                |
| `libs/relay-hooks`         | `moqtail` (for message types)             | core and plugins                          |

The relay has a cargo feature `probing = ["dep:relay-probe"]`, like `observability`. A test
keeps `relay_api`, `relay_probe` and `moqtail_probe` out of the core's `src/server`.

### 2.2 `libs/moqtail-probe` (new, pure logic)

Both ends must resolve a name to the same shape, so this lives in one crate.

| Module     | Holds                                                                                           |
| ---------- | ----------------------------------------------------------------------------------------------- |
| `name`     | Parse a Dynamic Probe Name; every validation rule of the draft; `Invalid` errors                |
| `shape`    | `resolve()`: the draft's pseudocode. Output: paced or greedy, `s k g f r b d`                   |
| `schedule` | Iterator over objects: `(index, group, object_id, size, release_offset)`, last object truncated |
| `limits`   | Per-probe limit check, `Admission` for session and relay-wide limits                            |
| `catalog`  | Presets to the catalog JSON                                                                     |
| `measure`  | Receiver-side estimators over `(send_ts, recv_ts, bytes)` samples (section 4.4)                 |

`Admission` holds the relay-wide counters (concurrent probes, total probe rate) and one
entry per session (running probe, end time of the last one, bytes in the last 60 s). It
returns a permit that releases on drop, or `LoadLimit { retry_after }`.

Tests in the crate: the three resolved examples from the draft's table, one case per
validation rule, schedule totals equal `b`, admission and release.

### 2.3 The seam in `libs/relay-hooks`

Two traits, one per direction, the same way `Inspect` and `Reporter` work today.

```rust
/// The plugin implements it. The core calls it for a SUBSCRIBE whose namespace
/// starts with `.session`. `false` when the namespace is not the plugin's; the core
/// then rejects the request as it does today.
pub trait SessionTracks: Send + Sync {
  fn subscribe(&self, subscribe: Subscribe, peer: Arc<dyn SessionPeer>) -> bool;
  fn cancel(&self, connection_id: u64, request_id: u64);
}

/// The core implements it: the one session a session-scoped track is served to.
pub trait SessionPeer: Send + Sync {
  fn connection_id(&self) -> u64;
  /// Sends SUBSCRIBE_OK, REQUEST_ERROR or PUBLISH_DONE on the request's stream.
  fn respond(&self, request_id: u64, message: ControlMessage) -> BoxFuture<'_, bool>;
  fn open_stream(&self, priority: i32) -> BoxFuture<'_, Result<TransportSendStream>>;
  fn new_track_alias(&self) -> u64;
  fn stream_priority(&self, subscriber: u8, publisher: u8, group: u64) -> i32;
  fn quic_stats(&self) -> quinn::ConnectionStats;
}
```

`ProbeSettings` also lives here, in `relay_hooks::settings`, next to `ApiSettings`.

### 2.4 Changes to the relay core

1. `server/session_tracks.rs`, new: `SessionPeer` for the core's client, about 40 lines of
   delegation to methods that exist (`send_response`, `connection.open_uni`,
   `assign_track_alias`, `compute_stream_priority`).
2. `subscribe_handler.rs`: one branch just before `reserved_namespace_rejection`. About 8
   lines.
3. `cancel_subscription`: when no track subscription matches the request id, call
   `SessionTracks::cancel`. About 4 lines.
4. `config.rs`: `pub probe: ProbeSettings`, and `congestion_control` (section 2.6).
5. `main.rs`: `#[cfg(feature = "probing")] relay_probe::install(&config.probe);`

Nothing else changes: no new `TrackOrigin`, no entry in the track manager, no cache, no
subscription object. A probe never touches those, which is also what the draft requires
(never cached, never aggregated, never forwarded).

### 2.5 `apps/relay/plugins/probe` (the plugin)

On a SUBSCRIBE in (`.session`, `.probe`):

1. Track name `catalog`: SUBSCRIBE_OK, one object with the catalog JSON, keep it open.
2. Otherwise resolve the name (preset table first, then the grammar), check per-probe
   limits, ask `Admission`.
3. On failure send REQUEST_ERROR: `DOES_NOT_EXIST` with retry 0 for invalid and per-probe
   limits, `EXCESSIVE_LOAD` with the retry interval for session and relay-wide limits. The
   reason phrase names the field unless `probe.hide_limits` is set.
4. On success send SUBSCRIBE_OK with a fresh track alias, then spawn the sender task.

The sender task walks `schedule`:

- One uni stream per group, Subgroup ID 0, publisher priority 255. Stream priority comes
  from the core's own mapping with the SUBSCRIBE's subscriber priority, so a probe sorts
  below media exactly as media tracks sort among themselves.
- Each object: LOC Timestamp (0x10) set to the wall clock at release, Video Frame Marking
  (0x09) on the first object of a group when `g` is present, zero payload from one shared
  zero buffer.
- Paced: sleep until `t0 + i / f`, then `write_all`. A blocked write delays the following
  objects; it does not skip them. The timestamp is taken when the object is handed to the
  stream, so the receiver sees the backlog as growing delay.
- Greedy: write back to back, held to `max_rate` by a token bucket.
- Stop at `b` bytes or `d` ms, FIN the stream, send PUBLISH_DONE, drop the permit.
- On cancel or a closed connection: reset the stream, drop the permit.

At the end the task logs one JSON line at `info` under the target `relay::probe`: name,
resolved shape, bytes and objects written, wall time, time spent blocked in writes, and
`cwnd`, `rtt`, lost packets at start and end. The tests read this as the sender-side record.
No new HTTP endpoint in the first version.

### 2.6 Config

`congestion_control` is a new top-level relay key: `bbr` (default, today's behaviour) or
`cubic`. It replaces the hard-coded `BbrConfig` in `AppConfig::transport_config`. It applies
to every connection of the process, so a test changes it by restarting the relay.

Under `probe:`. `enable` defaults to false, for the same reason `ssts_enable` does: the
draft is not adopted.

| Key                        | Default     |
| -------------------------- | ----------- |
| `enable`                   | `false`     |
| `max_duration`             | `5s`        |
| `max_bytes`                | 10,000,000  |
| `max_rate`                 | 50,000,000  |
| `max_object_size`          | 1,048,576   |
| `session_concurrent`       | 1           |
| `session_min_gap`          | `1s`        |
| `session_bytes_per_minute` | 50,000,000  |
| `relay_concurrent`         | 64          |
| `relay_total_rate`         | 500,000,000 |
| `allow_greedy`             | `true`      |
| `hide_limits`              | `false`     |
| `presets`                  | `{}`        |

The two relay-wide defaults are my choice: the draft leaves them to the operator.

### 2.7 Clients

**Rust client (`apps/client`), first.** Flags on `subscribe`, modelled on `--switch-after`:

- `--probe <name>`: probe name to run, repeatable (cycled).
- `--probe-after <s>`, `--probe-every <s>`: when the first one starts and the period.
- `--probe-log <file>`: one CSV row per probe object and per live object.
- `--switch-on-probe <rule>`: perform the existing `--switch-track` switch when a probe
  passes `rule` (section 4.4), instead of on a timer.

**TypeScript, second, and only for the browser phase.** Yes, the browser test changes
TypeScript, in the player's ABR plugin and the demo app. The client library is not touched.

| File                                              | Change                                                                                        |
| ------------------------------------------------- | --------------------------------------------------------------------------------------------- |
| `libs/moqtail-ts/src/player/plugins/abr/probe.ts` | `Prober` gets a second backend: SUBSCRIBE to a probe track instead of FETCHing cached objects |
| `.../abr/index.ts`, `controller.ts`               | Option `abr({ probe: 'fetch' \| 'track' })`; `'fetch'` stays the default                      |
| `apps/client-js`                                  | A URL parameter that picks the backend, and the ABR decisions exported for the harness        |
| `docs/ts/player/*`                                | The new option                                                                                |

Arrivals, estimates, backoff and the policy model stay as they are. This work waits for the
test results, because they decide which probe name the player asks for.

## 3. Implementation plan

Each step is one PR and leaves the tree green.

| #   | Step                                                                                      | Done when                                                                                   |
| --- | ----------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------- |
| 1   | `congestion_control` config key, with its docs                                            | Relay starts with `bbr` and with `cubic`; an unknown value is refused at startup            |
| 2   | `libs/moqtail-probe`: `name`, `shape`, `schedule`, `limits`, `catalog`                    | Crate tests pass, including the draft's three examples                                      |
| 3   | Seam in `relay-hooks`; core side: `session_tracks.rs`, subscribe branch, cancel           | Relay builds with and without `probing`; `.session` requests still rejected with it off     |
| 4   | `apps/relay/plugins/probe`: catalog, admission, sender task, error mapping, JSON log line | Relay integration test: a paced probe delivers `b` bytes then PUBLISH_DONE; each error code |
| 5   | Rust client: `--probe*` flags, CSV log, `measure` estimators                              | Local run prints an estimate for a paced and a greedy probe                                 |
| 6   | Docs: `relay.example.yaml`, `docs/relay/configure.md`, `docs/relay/reference/cli.md`      | `npm run docs:build` passes                                                                 |
| 7   | Harness: test branch and checkouts (4.7), `expctl` changes and probing script (4.6)       | A smoke run queued from the Mac finishes on hp and survives `stop` and `resume`             |
| 8   | Phases 0 to 3                                                                             | Result tables, and a chosen probe for the up-switch                                         |
| 9   | Player backend `probe: 'track'` with the chosen values, then phase 4                      | Browser run: an up-switch after a passing probe                                             |

## 4. Test plan

### 4.1 The decision the tests have to make

A viewer plays the 1 Mbps track. The next track it wants is 4 Mbps. The gap is 3 Mbps. Which
probe tells it, quickly and without hurting the 1 Mbps playback, whether 4 Mbps fits?

Everything else in this plan supports that one choice: shape (paced or greedy), rate, length,
and the rule that turns the samples into yes or no.

**What I expect, to be confirmed or refuted.** A paced probe at the gap, about 3 Mbps for
about a second, judged by its delay trend, is the right default. Three reasons:

- It asks the actual question. "Does 1 + 3 fit?" needs no capacity estimate above 4.
- Its cost is bounded by its name: at most `r × d` bytes, at most `r` on the wire.
- Rising one-way delay under a stream sent at rate R is the classic sign that R is above the
  available bandwidth (the pathload method), and the LOC timestamps give exactly that.

Greedy is the challenger. It returns a number, so it can justify skipping rungs, and it is
what HTTP players do with every segment. But it takes all it can get, so it is the most
disruptive, and a short one may measure the congestion controller instead of the link.

**The risk that can overturn this: what the congestion controller does after a long quiet
spell.** The relay's connection has been sending 1 Mbps, limited by the application. Asked
for 4, two opposite things can happen, and I cannot tell which from reading the code:

- A slow ramp. The relay's BBR (quinn 0.11.19) is BBR version 1: in its steady state it
  sends at 1.25 times its bandwidth estimate for one phase in eight, each about one round
  trip. From 1 to 4 Mbps that is roughly 50 round trips, about 5 s at the 100 ms baseline.
  Until then the probe is held at the sender and shows rising delay on a link with plenty
  of room: a false "does not fit".
- A stale high estimate. quinn drops every application-limited sample from its bandwidth
  filter. The BBR draft keeps such a sample when it is above the current estimate; quinn
  does not. So the estimate may still be the one from the connection's start-up, and the
  probe goes out at once, possibly faster than the link can carry.

Phase 0 measures which one happens, under `bbr` and `cubic`, before anything else. It sets
the lower bound on `d` and decides whether one 3 Mbps probe or two smaller steps is the
better way up.

### 4.2 Reference points from practice

Every value below was read from its source on 2026-11-25. The last column says what the
plan takes from it.

**WebRTC send-side probing** (libwebrtc `main`: `goog_cc/probe_controller.cc`,
`pacing/bitrate_prober.cc`, `goog_cc/probe_bitrate_estimator.cc`)

| Value                                                                                                      | Source constant                                                      | Used here                                           |
| ---------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------- | --------------------------------------------------- |
| First probes at 3 and 6 times the start bitrate                                                            | `first_exponential_probe_scale` 3.0, `second_…` 6.0                  | Shows rung-skipping probes are normal practice      |
| Probe again at 2 times the estimate when the estimate is above 0.7 of the last probe                       | `further_exponential_probe_scale` 2, `further_probe_threshold` 0.7   | The stepwise candidate P-step                       |
| A probe cluster is at least 5 packets and 15 ms                                                            | `kMinProbePacketsSent` 5, `kMinProbeDurationMs` 15                   | Not reachable: the client sees objects, not packets |
| Wait at most 1 s for a probe result                                                                        | `kMaxWaitingTimeForProbingResultMs` 1000                             | Verdict timeout candidate                           |
| A cluster counts when 80 % of its packets and bytes arrived                                                | `kMinReceivedProbesRatio` .80, `kMinReceivedBytesRatio` .80          | Completion threshold candidate                      |
| Estimate = min(send rate, receive rate); when receive rate is under 0.9 of send rate, 0.95 of receive rate | `kMinRatioForUnsaturatedLink` 0.9, `kTargetUtilizationFraction` 0.95 | Verdict rule "WebRTC"                               |
| Probe every 5 s at 2 times the rate while application-limited                                              | `alr_probing_interval` 5 s, `alr_probe_scale` 2                      | Probe period in phase 3                             |
| Probe cap of 5 Mbps when no maximum bitrate is set                                                         | `kDefaultMaxProbingBitrateBps` 5000000                               | Context only                                        |

**BBR**

| Value                                                                                                                | Source                                                        | Used here                        |
| -------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------- | -------------------------------- |
| Version 1: gain cycle of 8 phases, 5/4, 3/4, then 1 six times; each phase about one round trip                       | draft-cardwell-iccrg-bbr-congestion-control-00, section 4.3.4 | The ramp estimate                |
| Version 1: start-up gain 2/ln 2 (about 2.89); bandwidth filter over 10 round trips                                   | same draft, section 2                                         | Phase 0 expectations             |
| Version 1: an application-limited sample counts only when it is above the estimate                                   | same draft, section 4.1.1.4                                   | Phase 0 expectations             |
| Version 3: gains 0.90 down, 1.0 cruise, 1.0 refill, 1.25 up; a bandwidth probe every 2 to 3 s                        | draft-ietf-ccwg-bbr-07 (2 November 2026)                      | Context: not what the relay runs |
| The relay: gain cycle `[1.25, 0.75, 1, 1, 1, 1, 1, 1]`, start-up gain 2.885, all application-limited samples dropped | quinn-proto 0.11.19, `congestion/bbr`                         | What is actually under test      |

**HTTP players**

| Player  | Value                                                                                  | Setting                                                                            | Used here                 |
| ------- | -------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------- | ------------------------- |
| dash.js | Safety factor 0.9; throughput EWMA half-lives 3 s and 8 s                              | `streaming.abr.throughput.bandwidthSafetyFactor`, `…ewma.*`                        | Margin 0.9                |
| Shaka   | Up when the estimate reaches the next bitrate / 0.85; down below the current / 0.95    | `abr.bandwidthUpgradeTarget` 0.85, `bandwidthDowngradeTarget` 0.95                 | Margin 0.85; phase 3 rule |
| Shaka   | At least 8 s between switches                                                          | `abr.switchInterval` 8                                                             | Phase 3 hold time         |
| Shaka   | Ignore samples under 16 kB; no estimate before 128 kB in total; half-lives 2 s and 5 s | `abr.advanced.minBytes`, `minTotalBytes`, `fastHalfLife`, `slowHalfLife`           | Lower bound on greedy `b` |
| hls.js  | Up factor 0.7, down factor 0.95; live EWMA half-lives 3 s and 9 s                      | `abrBandWidthUpFactor`, `abrBandWidthFactor`, `abrEwmaFastLive`, `abrEwmaSlowLive` | Margin 0.7                |

All three estimate from greedy segment downloads. That is the precedent for the greedy
candidates.

**pathload** (Jain and Dovrolis, SIGCOMM 2002)

| Value                                                                                                                                     | Used here                                   |
| ----------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------- |
| Principle (SLoPS): send a periodic stream at rate R; one-way delays rise when R is above the available bandwidth                          | The paced verdict                           |
| A stream is K = 100 packets; delays are reduced to √K group medians before testing                                                        | Median filtering of object delays           |
| Rising trend when PCT > 0.55 (share of consecutive medians that increase) or PDT > 0.4 (end-to-start rise over the sum of absolute steps) | Verdict rule "SLoPS"                        |
| A fleet is N = 12 streams; the fleet decides when 70 % of them agree                                                                      | Why the player takes the median of 3 probes |
| Abort on more than 10 % loss in a stream                                                                                                  | Early stop rule candidate                   |

**RFC 8867 and RFC 8868.** RFC 8868 gives the metrics and the parameter ranges; RFC 8867
gives the test cases. My earlier draft of this plan put both under RFC 8868.

| Value                                                                                                                             | Source               | Used here             |
| --------------------------------------------------------------------------------------------------------------------------------- | -------------------- | --------------------- |
| Default path: 50 ms one way, tail-drop queue of 300 ms, no loss, 1 Mbps reference capacity                                        | RFC 8867 section 4.2 | Baseline link         |
| Variable capacity, one flow: 100 s; capacity 1.0, then 2.5 at 40 s, 0.6 at 60 s, 1.0 at 80 s, times the reference                 | RFC 8867 section 5.1 | Phase 3 trace A       |
| Variable capacity, several flows: 125 s; 2.0, 1.0 at 25 s, 1.75 at 50 s, 0.5 at 75 s, 1.0 at 100 s, times a 2 Mbps reference      | RFC 8867 section 5.2 | Phase 3 trace B       |
| Media against one long TCP flow: 120 s, 2 Mbps, queue 300 to 1000 ms                                                              | RFC 8867 section 5.6 | Phase 2 cross traffic |
| One-way delay 0 to 1, 50, 150, 300 ms                                                                                             | RFC 8868 section 4.1 | Phase 2 delay         |
| Loss 0, 1, 5, 10, 20 %                                                                                                            | RFC 8868 section 4.2 | Phase 2 loss          |
| Queue 70 ms, 300 to 500 ms, 1000 to 2000 ms; drop-tail                                                                            | RFC 8868 section 4.3 | Phase 2 queue         |
| Metrics: sending and receiving rate at 200 ms intervals, packet delay, loss, convergence time, oscillation, bandwidth utilization | RFC 8868 section 3   | Section 4.4           |

The RFC 8867 section 5.6 row is the one value here I have only from a summary of the page,
not from its text. Read that section before the cross-traffic cell is built.

**MOQtail player today** (`plugins/abr/probe.ts`, `features.ts`): a FETCH of cached objects,
1 s of the gap, priority 200, 2 s timeout; up-switch when the median of the last 3
estimates times 0.9 covers the next bitrate; down-switch to what fits in 0.8 of measured
throughput; probe backoff 5, 10, 15 s. This is the FETCH baseline, unchanged.

The margins translate into probe rates. To switch to N from L with safety factor m, the link
must carry N / m, so the probe rate is `N / m - L`. For 1 → 4 Mbps:

| Margin m      | Link must carry | Probe rate r |
| ------------- | --------------- | ------------ |
| 1.0 (the gap) | 4.0 Mbps        | 3.0 Mbps     |
| 0.9 (dash.js) | 4.44 Mbps       | 3.44 Mbps    |
| 0.85 (Shaka)  | 4.71 Mbps       | 3.71 Mbps    |
| 0.7 (hls.js)  | 5.71 Mbps       | 4.71 Mbps    |

### 4.3 Setup

```text
hp.home.gurel                             ubuntu.home.gurel (192.168.1.22)
  expctl service (queue, resume, report)
  experiment script  ---- ssh ---------->  starts relay and publisher, sets tc
  apps/client (subscriber)   <---------    relay :4433  <-- loopback --  publisher (ladder)
                                           tc on enp0s31f6 egress, UDP port 4433 to hp
                                           (rate, queue, round-trip delay, loss)
```

Seen on the hosts on 2026-11-25, as user `zafer`:

- Both run Linux x86_64 with `tc`, `cargo` and `python3`. `sudo tc` needs no password on
  ubuntu.
- LAN round trip between them is under 1 ms, so all delay in a test is the delay `tc` adds.
- hp has two interfaces on the same subnet, Wi-Fi (`.203`) and USB Ethernet (`.240`). The
  existing scripts pick the address with `ip route get`; the run must confirm it is the
  Ethernet one, or the Wi-Fi link becomes the bottleneck.
- ubuntu already runs another relay in Docker on port 4443. The test relay uses 4433.
- `iperf3` 3.9 is on both hosts and Chrome 158 is on hp, installed on 2026-11-25.

What the existing `scripts/tc` does, read and measured with `iperf3` on 2026-11-25:

| Property          | Finding                                                                                                                                                                      | Consequence for this plan                                                                                  |
| ----------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------- |
| Rate              | An HTB class, selected by an iptables mark on UDP source port 4433 to the client. Set to 4 Mbps it passed 4.0 Mbps of Ethernet frames, which is 3.86 Mbps of UDP payload     | The rate is exact. Capacity C is counted in frame bytes; the ladder leaves about 4 % for headers           |
| Ceiling           | `ceil` is 1.1 times the rate, but the class has nothing to borrow from, so it had no effect                                                                                  | None                                                                                                       |
| Queue             | Always 1000 packets: the interface default without delay, netem's default with delay. At 4 Mbps that is about 2.5 s; at 1 Mbps about 10 s                                    | Far from the 300 ms baseline. The queue must be set per cell                                               |
| Delay             | A netem leaf under the class, downlink only                                                                                                                                  | The whole round trip goes on this leaf: 100 ms for the 50 ms each way of RFC 8867. Nothing is shaped on hp |
| Loss              | Not supported                                                                                                                                                                | Needs a netem `loss` argument                                                                              |
| Changing the rate | Every call deletes and re-adds the leaf, which drops the queued packets                                                                                                      | Phase 3 changes the rate mid-run, so it needs an update path that keeps the leaf                           |
| Cleaning up       | `del` removes the iptables rule and leaves the class. `clear_all.sh` removes the root qdisc, flushes the whole mangle OUTPUT table and runs `killall sleep` and `killall tc` | The probing script removes only its own class, leaf, filter and rule, and never calls `clear_all.sh`       |

So the tc change is: always attach a netem leaf with `delay`, `loss` and `limit`; compute
`limit` in packets as `C × (queue + delay) / (8 × 1250)`, because the leaf holds the delayed
packets as well as the backlog; add an update call that changes rate and limit in place.
About 30 lines in `tc_qdisc.sh`, kept compatible with the calls `experiment.sh` makes today.
The queue is then right to within the spread of packet sizes, which `iperf3` confirms per
profile.

Parts:

- **Bottleneck.** Rate C with delay, loss and queue length on ubuntu's egress, for UDP port
  4433 towards hp. SSH and the publisher are not shaped. C is the ground truth. Check each
  profile once with `iperf3 -u`.
- **Baseline link**, the RFC 8867 default path: 50 ms each way (applied as 100 ms on the
  downlink), tail-drop queue of 300 ms at rate C, no loss, no cross traffic.
- **Ladder.** Synthetic constant-bitrate tracks from the test client with send timestamps:
  0.5, 1, 2, 4 and 8 Mbps, 30 objects a second, 1 s groups, first object 5 times the others.
  Synthetic because the ground truth needs exact bitrates. Real video comes in phase 4.
- **Truth.** For current rung L and next rung N on a link of C: the switch fits when
  `C >= N`, and fits with margin m when `C >= N / m`.
- **Congestion control.** Every phase 0 and phase 1 cell runs under `bbr` and under `cubic`.
- **Clocks.** Nothing depends on synchronized clocks. Probe measures use differences of
  timestamps; live latency is reported relative to the run's minimum.

### 4.4 What is logged and what is derived

Logged:

| Source              | Record                                                                                            |
| ------------------- | ------------------------------------------------------------------------------------------------- |
| Client, per object  | run id, probe id or live track, group, object, bytes, LOC send timestamp, monotonic receive time  |
| Client, per request | SUBSCRIBE sent, SUBSCRIBE_OK or error (code, retry interval), PUBLISH_DONE, switch events         |
| Relay, per probe    | the JSON line of section 2.5                                                                      |
| Harness             | every `tc` change with its time: the bandwidth schedule                                           |
| Per run             | `metadata.json`: git commit, relay config, congestion controller, link, ladder, probe, repetition |

Raw samples are kept so that verdict rules are swept offline. A new rule never needs a new
run.

Derived per probe (in `moqtail-probe::measure`, and again offline):

- **Receive rate**: bytes over first-to-last arrival, first object excluded.
- **Total rate**: probe plus live bytes from the request to the last probe object. This is
  what the player's FETCH prober reports, so the two are comparable.
- **Completion**: share of `b` that arrived within `d` plus a 250 ms allowance.
- **Delay trend**: slope of `(receive time - send timestamp)` over the probe, in ms per
  second, and its maximum rise above the first objects. A constant clock offset cancels.
- **Verdict**, three candidate rules, all computed from the same samples:
  - "SLoPS": does not fit when PCT > 0.55 or PDT > 0.4 over group medians of the delays.
  - "WebRTC": estimate = min(send rate, receive rate), times 0.95 when the receive rate is
    under 0.9 of the send rate; fits when the estimate covers `r`. After phase 1 a paced probe
    fits when its receive rate is at least 0.95 of its send rate (see the phase 1 results).
  - "Completion": fits when at least 80 % of `b` arrived within `d` plus 250 ms.

  The thresholds start at the published values and are then swept offline.

Derived per cell, the metrics the candidates are ranked on:

| Metric            | Definition                                                                    | Why                                            |
| ----------------- | ----------------------------------------------------------------------------- | ---------------------------------------------- |
| False fit rate    | Share of probes that said yes on a link where N does not fit                  | The costly error: it causes a stall or a spike |
| False no-fit rate | Share that said no where N fits with margin                                   | The cheap error: quality left unused           |
| Estimate error    | `(estimate - (C - L)) / (C - L)`, greedy and FETCH only                       | Whether the number can justify skipping a rung |
| Time to verdict   | Request sent to verdict known                                                 | How fast the player can react                  |
| Live latency rise | Live object latency p95 and max in the probe window, minus the 2 s before     | The price the viewer pays for the probe        |
| Live loss         | Live objects late by more than one group, relay packets lost during the probe | Same                                           |
| Probe bytes       | Bytes sent for the probe                                                      | Cost to the relay and the viewer's data plan   |

For the switching phases the RFC 8868 section 3 measures are added, taken at 200 ms
intervals: receive rate, bandwidth utilization (rate over capacity), convergence time after
a capacity step, and oscillation (switch count). With them: wrong up-switches (a down-switch
or stall inside 10 s), stall count, rebuffer ratio and live latency.

### 4.5 Phases

**Phase 0: sanity and the ramp.** About two hours.

1. Client and relay byte counts agree for one paced and one greedy probe.
2. A probe well above the link shows a rising delay trend; one well below does not.
3. The ramp. Play 1 Mbps for 30 s on a 20 Mbps link, then run a 5 s greedy probe. Plot
   receive rate at 200 ms intervals. Read off the time to reach 2, 4 and 8 Mbps, and whether
   the first burst overshoots. Repeat for one-way delays of 1, 50 and 150 ms, under `bbr`
   and `cubic`, and once after only 2 s of playback, when the start-up estimate is fresh.

The ramp result fixes the durations worth testing in phase 1. If 1 → 4 Mbps takes longer
than the relay's 5 s maximum, a single 3 Mbps probe cannot work there, and only the stepwise
candidate remains. If the first burst overshoots instead, the greedy candidates need the
`max_rate` cap set near the top rung.

**These phase 0 results are invalid, and so are runs `phase1-bbr` (428 cells) and
`phase1-cubic`.** The relay used UDP segmentation offload, so tc counted each buffer of up to
about 44 datagrams as one packet: the 300 ms queue held up to 2.3 s of data (564 kB in 70
"packets" at 2 Mbps, measured). Rates were right; queueing delay, live latency cost and loss
were not. The relay now has `segmentation_offload`, which the experiments turn off; the queue
then held 119.5 kB in 80 packets of 1,494 bytes, and the tc script sizes its limit for
1,500-byte packets. Phase 0 and phase 1 run again as `p0b-*` and `p1b-*`. Two more bugs found
in the same pause: a greedy probe was written into the transport at once, so `d` bounded the
writing, not the delivery (the relay now resets its streams at `d`); and the sender waited for
each group to be acknowledged before opening the next. The client now ends a probing session
when its probe is over, since a paced probe on a slow link drains for several times `d`.

**Phase 0 results, first attempt (2026-11-25, invalid, see above).** Runs `phase0-sanity`, `phase0-ramp-2s` and
`phase0-ramp-30s` on hp: 80 cells, none failed; relay and client byte counts matched in all 80.

- The delay trend separates the cases. On a 4 Mbps link with 1 Mbps live, a 1 Mbps probe kept
  flat delay; a 6 Mbps probe raised it by 660 to 850 ms and arrived at 2.9 to 3.3 Mbps, the
  capacity left over after the live track.
- There is no slow ramp. A greedy probe on a 20 Mbps link reached 16 Mbps in 200 ms at 2 ms
  round trip, 400 to 600 ms at 100 ms, and 600 to 1,440 ms at 300 ms, and peaked at 18.6 to
  19 Mbps. After 30 s of 1 Mbps playback BBR got there sooner than after 2 s (400 against
  640 ms at 100 ms; 600 against 1,320 ms at 300 ms): quinn keeps its start-up estimate through
  the application-limited period. Cubic was the same after 2 s and 30 s.
- Probes that go above the link are expensive, whatever their priority. A paced probe above
  the link raised live latency by about 0.8 s at p95; a greedy probe on a 20 Mbps link with
  room to spare raised it by 230 to 530 ms and cost up to 6 live objects, because it fills the
  bottleneck queue that the live track shares. Priority 255 only orders the relay's own send
  queue.

**Phase 0 results, rerun (2026-11-25).** Runs `20261125_105108_p0b-*` with segmentation
offload off: 80 cells, none failed; relay and client byte counts matched in all 80. Scored with
`summarize.py`. The first attempt's conclusions hold; its delay and latency figures do not.

- On a 4 Mbps link with 1 Mbps live, a 1 Mbps probe arrived at 1.0 Mbps with no delay rise and
  raised live p95 by 4 ms (BBR) and 14 ms (Cubic). A 6 Mbps probe arrived at 2.72 (BBR) and
  2.93 Mbps (Cubic), raised its own delay by about 1.1 s, and raised live p95 by 571 and 811 ms,
  with 18 and 14 live gaps over 5 probes. The WebRTC and Completion rules judged all 20 probes
  right; SLoPS called 4 of the 10 fitting probes "no fit".
- There is still no slow ramp. A greedy probe on a 20 Mbps link reached 16 Mbps in 200 ms at a
  2 ms round trip. At 100 ms it took 600 ms (BBR after 2 s of playback), 400 ms (BBR after 30 s)
  and 600 ms (Cubic, both). At 300 ms it took 1,120 and 600 ms (BBR, 2 s and 30 s) and 1,400 ms
  (Cubic, both). BBR is faster after the longer playback, as before.
- A greedy probe with room to spare raised live p95 by 227 to 630 ms, with up to 36 live gaps
  over 5 probes (BBR at 100 ms after 2 s of playback).

**Phase 0 results, BBR version 3 (2026-11-28).** Runs `20261128_075728_p0v3-*` on branch
`feat/relay-bbr3`, which adds `congestion_control: bbr3` on a backport of quinn's BBRv3
(quinn-rs/quinn#2481) to quinn-proto 0.11, kept on the `bbr3-0.11` branch of a fork. Same
cells as the rerun: 40 cells, none failed. Scored with `summarize.py`.

- On a 4 Mbps link with 1 Mbps live, a 1 Mbps probe arrived at 1.01 Mbps, raised its own delay
  by 43 ms and live p95 by 9 ms. A 6 Mbps probe arrived at 2.84 Mbps, raised its own delay by
  933 ms and live p95 by 144 ms, with no live gaps (BBR 571 ms and 18 gaps, Cubic 811 ms and
  14). The WebRTC and Completion rules judged all 10 probes right.
- The ramp is slower than BBR's and does not improve with playback. To 16 Mbps at 100 ms it took
  600 ms after 2 s of playback and 720 ms after 30 s (BBR 600 and 400); at 300 ms, 1,560 and
  1,520 ms (BBR 1,120 and 600, Cubic 1,400). BBRv3 does not keep its start-up estimate through
  the application-limited period. It peaked at 18.6 Mbps, against BBR's bursts of up to 53.
- A greedy probe with room to spare raised live p95 by 5 to 215 ms with no live gaps, against
  227 to 630 ms and up to 36 gaps under BBR and Cubic. One greedy probe at 300 ms hit its 5 s
  limit with 93 % of its bytes delivered, so its byte counts differ.

Consequences for phase 1: a paced probe's duration is not bound by the ramp, so the 250 and
500 ms cells stay. The stepwise candidate P-step loses its reason and is dropped. Greedy
candidates stay as challengers, but their live cost is now the number to beat. The FETCH
baseline F needs a FETCH probe in the Rust client, which does not exist yet; phase 1 runs
without it and F moves to phase 4, where the player provides it.

**Phase 1: the 1 → 4 Mbps decision.** The client plays 1 Mbps and probes. No switch happens;
only the verdict is scored. A player usually steps up one rung (1 → 2). Phase 1 starts with the
two-rung jump as the stress case: the probe is three times the playing rate, which shows the
sender's ramp and the gap between greedy and paced probes most clearly. A second run repeats it
for 1 → 2.

Candidates:

| ID        | Probe                                            | Name at 1 s                        |
| --------- | ------------------------------------------------ | ---------------------------------- |
| P-gap     | Paced, smooth, the gap                           | `d1000-r3000000`                   |
| P-0.9     | Paced, smooth, margin 0.9                        | `d1000-r3440000`                   |
| P-0.85    | Paced, smooth, margin 0.85                       | `d1000-r3710000`                   |
| P-video   | Paced, shaped like the 4 Mbps track's extra load | `d1000-f30-g30-k5-r3000000`        |
| P-step    | Paced, two steps: 1 Mbps, then 2 Mbps more       | `d1000-r1000000`, `d1000-r2000000` |
| G-gap     | Greedy, the same bytes as P-gap                  | `b375000-d1000`                    |
| G-segment | Greedy, one second of the 4 Mbps track           | `b500000-d2000`                    |
| F         | FETCH probe, as the player does today            | not a probe track                  |

Factors:

| Factor      | Values                                                                                        |
| ----------- | --------------------------------------------------------------------------------------------- |
| Link C      | 2.0, 3.6, 4.0, 4.7, 6.0, 12 Mbps: far too small, just under, exact, with margin, roomy, ample |
| Duration    | 250, 500, 1000, 2000 ms for the P and G candidates, trimmed by the phase 0 ramp               |
| Congestion  | `bbr`, `cubic`                                                                                |
| Repetitions | 10, with 3 s between probes                                                                   |

About 1,400 probes per congestion controller, near 3 hours each, unattended.

How the winner is picked, in this order:

1. Drop every candidate with a false fit rate above 5 % at C = 3.6 Mbps.
2. Drop every candidate whose live latency rise at C = 3.6 Mbps exceeds one frame interval
   at p95.
3. Of the rest, take the lowest false no-fit rate at C = 4.7 Mbps.
4. Break ties by time to verdict, then by probe bytes.

The same table answers the side questions: whether a margin on `r` is worth its bytes, whether
the video-like shape changes the verdict, and whether greedy's estimate is good enough to
skip rungs.

**Phase 1 results (runs `p1b-bbr` and `p1b-cubic`, 2026-11-25).** 1,440 cells each, none
failed; 100 ms round trip, 300 ms queue, no loss.

- Step 2 cannot be met. No candidate that is right at 3.6 Mbps keeps the live p95 rise under
  one frame (33 ms) there; under `cubic` the cheapest probe costs 45 ms. A probe has to load
  the link past its capacity long enough to be seen, and the live track shares that queue.
- With the published thresholds, only P-gap at 1 s (`d1000-r3000000`, rule "WebRTC") is right
  on every link under both controllers. It costs 134 ms (`bbr`) and 167 ms (`cubic`) at p95.
- Raising the WebRTC unsaturated ratio from 0.9 to 0.95 makes P-gap at 500 ms
  (`d500-r3000000`) right on every 3.6 and 4.7 Mbps probe under both controllers (0 of 10
  "fits" at 3.6, 10 of 10 at 4.7), at 55 ms (`bbr`) and 90 ms (`cubic`). At 250 ms the same
  rule misses 9 of 10 probes at 4.7 Mbps under `cubic`. **Provisional winner: P-gap at 500 ms
  with ratio 0.95.** The ratio was chosen after seeing both runs, so phase 2 is its first
  independent check.
- Short greedy probes measure the sender's congestion window, not the link. Under `bbr` a
  250 ms greedy probe received about the link rate (3.55 to 3.75 Mbps on 3.6, 4.63 to 4.89 on
  4.7), because quinn's BBR keeps its start-up estimate through the application-limited
  playback (cwnd 870 kB at the probe). Under `cubic` the cwnd was 19 kB, the probe ran in slow
  start, and it received 2.85 Mbps on 3.6 and only 3.83 on 12 Mbps. The "Capacity" rule, fitted
  to the `bbr` run, said "no fit" on every `cubic` link. Greedy probes are dropped as verdict
  candidates, and the "Capacity" rule is removed.
- Greedy probes of 1 s and longer cost 260 to 780 ms of live latency.
- Margins on `r` (P-0.9, P-0.85) only add live cost: with "WebRTC" they say "no fit" on the
  4.0 Mbps link, where N fits with no margin.
- "SLoPS" cannot judge greedy probes (PCT and PDT are 1.0 on every link). On paced probes under
  `bbr` it says "no fit" on 3 to 7 of 10 probes even at 6 and 12 Mbps.
- "Completion" says "fits" on every 3.6 Mbps probe: the 300 ms queue and the 250 ms allowance
  absorb a 0.4 Mbps overload.

All of it holds for one path with no competing traffic.

**Phase 1 at the one-rung step: 1 → 2 Mbps (runs `p1c-bbr` and `p1c-cubic`, 2026-12-01).** The
same matrix scaled to a 1 Mbps gap: P-gap `r1000000`, P-0.9 `r1220000`, P-0.85 `r1350000`, P-video
`f30-g30-k5-r1000000` at 250, 500, 1000 and 2000 ms; greedy `b31250-d250`, `b62500-d500`,
`b125000-d1000`, `b250000-d2000`, `b500000-d4000` (at 1 → 2 the gap and the segment sizes mostly
coincide); links 1.4, 1.8, 2.0, 2.36, 3.0 and 6.0 Mbps in the same roles as phase 1's. 1,260 cells
each, none failed.

| P-gap, ratio 0.95: wrong of 60 | 1 → 2 `bbr` | 1 → 2 `cubic` | 1 → 4 `bbr` | 1 → 4 `cubic` |
| ------------------------------ | ----------- | ------------- | ----------- | ------------- |
| 250 ms                         | 3           | 3             | 0           | 21            |
| 500 ms                         | 3           | 0             | 0           | 8             |
| 1000 ms                        | 0           | 0             | 0           | 7             |

- P-gap at 1 s with ratio 0.95 is right on every 1 → 2 probe under both controllers, the exact
  2.0 Mbps link included. At 1 → 4 under `cubic` it misses 7 of 10 on the exact link, saying "no
  fit" where N only just fits. **The winner holds for both steps: P-gap at 1 s, ratio 0.95.**
- The 500 ms probe under `bbr` says "fits" on 3 of 10 probes at 1.8 Mbps, as phase 2 found.
- The ratio is confirmed independently. At WebRTC's 0.9, P-gap says "fits" on the 1.8 Mbps link
  on 9, 10 and 10 of 10 probes at 250, 500 and 1000 ms under `bbr`, and 4, 9 and 6 under `cubic`.
  At 1 → 4 the 1 s probe made no such error at 0.9.
- The 1 s probe costs less at 1 → 2: a live p95 rise of 90 ms (`bbr`) and 95 ms (`cubic`) on
  1.8 Mbps, against 134 and 167 ms on 3.6 Mbps at 1 → 4.
- The other candidates behave as at 1 → 4. Margins say "no fit" on all 10 probes on the exact
  link and cost up to 5 times more. P-video is wrong on most probes at 250 and 500 ms. Greedy
  probes of 250 and 500 ms say "fits" on 1.8 Mbps on 49 of 50 probes: they measure the cwnd.

**Phase 2: does it generalize.** The top two candidates and F only.

| Factor        | Values                                                                |
| ------------- | --------------------------------------------------------------------- |
| Rung pair     | 0.5 → 1, 1 → 2, 2 → 8 Mbps, with links at 0.9, 1.0 and 1.18 times N   |
| One-way delay | 1, 50, 150, 300 ms (RFC 8868 section 4.1)                             |
| Queue         | 70, 300, 1000 ms (RFC 8868 section 4.3)                               |
| Random loss   | 0, 1, 5 % (RFC 8868 section 4.2; 10 and 20 % left out as unplayable)  |
| Cross traffic | none; one long TCP flow through the same class (RFC 8867 section 5.6) |

One factor at a time away from the baseline. Output: the conditions under which the phase 1
choice stops holding, and whether `d` should scale with the round trip.

As run (2026-11-25): P-gap at 500 ms and 1 s, each with `r` = N − L; F waits for phase 4.
The baseline is phase 1's 1 → 4 Mbps at 100 ms round trip, 300 ms queue, no loss, with links
at 3.6, 4.0 and 4.72 Mbps. tc delays only the downlink, so the one-way delays become added
round trips of 2, 300 and 600 ms (100 ms is the baseline); the delay run adds P-gap at 2 s,
since 500 ms is less than one round trip at 600 ms. The cross-traffic run (`--cross tcp`) keeps
one Cubic iperf3 flow from the relay host to hp in the same tc class for the whole run, with
TSO and GSO off on the relay host's interface so the queue limit holds; its links are 4.72, 8
and 9.44 Mbps, since the flow takes about half the link, so its verdicts are read per link.

**Phase 2 results (runs `p2-*`, 2026-11-26).** 1,500 cells, none failed. WebRTC rule at
0.95, false fits / false no-fits per CC; "knife edge" means link = N.

| Run             | Probe | BBR    | Cubic  | Where the misses are                                                        |
| --------------- | ----- | ------ | ------ | --------------------------------------------------------------------------- |
| 0.5 → 1         | 500   | 5 / 0  | 0 / 0  | BBR false fits at 0.9 N: receive 0.96 of send                               |
| 0.5 → 1         | 1000  | 0 / 0  | 0 / 0  |                                                                             |
| 1 → 2           | 500   | 6 / 0  | 0 / 0  | BBR false fits at 0.9 N                                                     |
| 1 → 2           | 1000  | 0 / 0  | 0 / 0  |                                                                             |
| 2 → 8           | 500   | 0 / 0  | 0 / 10 | Cubic knife edge                                                            |
| 2 → 8           | 1000  | 0 / 0  | 0 / 10 | Cubic knife edge                                                            |
| RTT 2, 300, 600 | 500   | 0 / 0  | 0 / 40 | Cubic at 300 and 600 ms, on 4.0 and 4.72: cwnd can't reach 3 Mbps in 500 ms |
| RTT 2, 300, 600 | 1000  | 0 / 0  | 0 / 20 | Cubic knife edge at 300 and 600 ms                                          |
| RTT 2, 300, 600 | 2000  | 0 / 0  | 0 / 20 | Cubic knife edge; on 3.6 it costs 450–840 ms of live p95 and 4–80 gaps      |
| Queue 70, 1000  | 500   | 0 / 0  | 0 / 17 | Cubic knife edge                                                            |
| Queue 70, 1000  | 1000  | 0 / 0  | 0 / 15 | Cubic knife edge                                                            |
| Loss 1, 5 %     | 500   | 4 / 15 | 0 / 20 | see below                                                                   |
| Loss 1, 5 %     | 1000  | 1 / 17 | 0 / 18 | see below                                                                   |

- The live track runs about 3 % under its nominal rate in every pair, so that does not explain
  the low-rate false fits. 500 ms leaves too little margin: at 0.9 N the receive ratio lands at
  0.96, just over 0.95. 1 s got every pair right.
- Round trip: under Cubic a 500 ms probe is cwnd-limited once the round trip reaches 300 ms and
  says "does not fit" on a link that fits. 1 s holds to 600 ms apart from the knife edge, which
  phase 1 already showed. 2 s adds nothing and hurts the live track. BBR is unaffected.
- Queue: a 70 ms queue drops packets during the probe on 3.6 Mbps (BBR d1000: 6 live gaps,
  294 ms live p95 rise), but the verdicts stay right.
- Loss: with BBR the misses are mostly "does not fit" at 4.0 and 4.72 Mbps, from lost probe
  objects, plus a few false fits at 3.6. Quinn's Cubic carries only about 0.5 Mbps of probe at
  1 % loss and none at 5 % (the live track itself breaks up), matching the loss-limited TCP
  rate of about 1.2 Mbps at 1 % and 0.5 Mbps at 5 % for a 100 ms round trip. Its "does not fit"
  is right for the transport even where the link rate says otherwise.
- Cross traffic: the iperf3 flow ran the whole run (one connection, 6.6 Mbps median over 10 s
  intervals) and cleanup restored TSO, GSO and the iptables rules. Probes received 1–2 Mbps of
  3 Mbps on every link, and every rule says "does not fit" almost always. An app-limited flow
  can't take its share from a queue-filling TCP flow within 1 s; whether the switch would have
  fit needs the real switch in phase 3.

Answer to the phase 2 question: the phase 1 choice of 500 ms holds for BBR at any round trip up
to 600 ms and any queue tested, but gives false fits at low rates and false "does not fit"
under Cubic at round trips of 300 ms and more. 1 s has no false fits anywhere without loss,
and its only misses are Cubic's knife edge. Proposed for phase 3: P-gap at 1 s, `r` = N − L, WebRTC
rule at 0.95. A fixed 1 s covered every round trip tested, so `d` need not scale with it up to
600 ms; longer paths are untested.

**Phase 3: real switches on a changing link.** The client starts on the lowest rung, probes
every 5 s (WebRTC's interval while application-limited) and switches with SWITCH_FROM when a
probe passes. All methods use Shaka's rule and values: up when the estimate reaches the next
bitrate / 0.85, down when it falls below the current bitrate / 0.95, at least 8 s between
switches.

| Method       | Values                                                                                                                     |
| ------------ | -------------------------------------------------------------------------------------------------------------------------- |
| No probe     | Up one rung after 10 calm seconds. A throughput rule cannot go up on paced live media, which is the problem probing solves |
| FETCH probe  | The player's current values (section 4.2)                                                                                  |
| Paced probe  | The phase 1 winner                                                                                                         |
| Greedy probe | The best greedy candidate of phase 1, also allowed to skip rungs on its estimate                                           |

Link traces:

- A: RFC 8867 section 5.1, 100 s, with a 2 Mbps reference: 2, then 5 at 40 s, 1.2 at 60 s,
  2 at 80 s.
- B: RFC 8867 section 5.2's schedule, 125 s, with a 4 Mbps reference: 8, 4, 7, 2, 4 Mbps.
- C: a step down in the middle of a probe.
- D: a flat line just under a rung, 120 s.

Measured: mean bitrate, time below the highest rung that fits, wrong up-switches, live
latency p95 and max, probe bytes as a share of media bytes, and probe requests refused by a
limit. The last one tests the draft's default limits.

As run (2026-11-26): runs `p3-bbr` and `p3-cubic`, 10 repetitions of each trace and method,
100 ms round trip, 300 ms queue. Only two methods: the greedy probe was dropped in phase 1 and
the FETCH probe waits for phase 4. The ladder is 0.5, 1, 2, 4 and 8 Mbps, one publisher per
rung. The client's controller is `apps/client/src/abr.rs` (`--abr-ladder`), and it departs
from the rule above where live media differs from Shaka's segments:

- Up: a paced probe of 1 s at `r` = N − L that passes the WebRTC rule at 0.95 moves one rung
  up. Shaka's N / 0.85 is not applied on top: the probe is sized for N, and phases 1 and 2
  scored the 0.95 rule as the margin. A probe starts only while the live queue is under 50 ms,
  at most every 5 s, and at least 8 s after the last switch. Each failed probe from a rung
  doubles that wait, up to 40 s, and a switch resets it to 5 s: on trace D, where every probe
  fails, probes every 5 s took 19 % of the bytes. The backoff came after `p3-bbr` and
  `p3-cubic`, which ran without it.
- Down: from the live objects, since their receive rate never exceeds their bitrate. A queue
  over 150 ms (median one-way delay over 500 ms, above the lowest seen), or a receive rate
  under 0.8 of the rung over 2 s, moves to the highest rung within 0.85 of the receive rate.
  It waits 2 s after a switch, not 8: a live player has no buffer to ride the queue out on.
  While a probe runs, up to its duration plus 2 s, and for 1 s after it, both signals are
  the probe's own and are ignored. After going down the queue signal waits until the old
  rung's queue has drained.
- No probe: up one rung after 10 s without either signal.

The traces on the relay host's tc, timed by hp's clock: A and B as above; C alternates 9 s at
4.72 Mbps with 4 s at 2.36 Mbps for 130 s, so the drops fall at every point of the 5 s probe
cycle; D is 3.8 Mbps for 120 s, under the 4 Mbps rung. `scripts/probing/trace_result.py`
scores a rung as fitting when its bitrate times 1.04 (the header overhead measured with
iperf3) is at most the link rate, so a rung equal to the link does not fit.

Five one-repetition smoke runs (`p3-smoke` to `p3-smoke5`) shaped the controller. Each fixed
one failure: down-switches held for 8 s let the queue reach 4 to 15 s; the old rung's queue
triggered further down-switches; a probe stuck on a collapsed link blocked the loop for up to
10 s; a probe's own queue read as congestion; probing a link that already queued hid the
queue. Two misses remain in the last smoke run and are left to the full runs to measure: a
probe passes on a link equal to N (trace B's wrong up-switches), and a probe for 8 Mbps from
4 Mbps on a 5 Mbps link builds a queue of over 1 s.

Results: `20261126_082956_p3-bbr` and `20261126_082956_p3-cubic`, RTT 100 ms, queue 300 ms,
no loss, 10 repetitions, all 160 cells measured. Means over the repetitions; "best" is the
mean bitrate of always playing the highest rung that fits, and the delay is the live p95
rise over the session's lowest.

| CC    | Trace | Method | Mean / best Mbps | Below best s | Above best s | Wrong ups | p95 rise ms | Probe bytes % |
| ----- | ----- | ------ | ---------------- | ------------ | ------------ | --------- | ----------- | ------------- |
| BBR   | A     | none   | 1.44 / 1.60      | 50.8         | 26.6         | 4.0       | 2925        | 0             |
| BBR   | A     | paced  | 1.54 / 1.60      | 27.4         | 21.2         | 3.0       | 394         | 7.6           |
| BBR   | B     | none   | 2.71 / 2.60      | 29.6         | 44.0         | 7.5       | 826         | 0             |
| BBR   | B     | paced  | 2.42 / 2.60      | 34.1         | 28.6         | 4.9       | 570         | 10.7          |
| BBR   | C     | none   | 2.29 / 3.38      | 72.6         | 8.8          | 1.3       | 590         | 0             |
| BBR   | C     | paced  | 2.32 / 3.38      | 70.0         | 9.1          | 0.0       | 332         | 6.3           |
| BBR   | D     | none   | 2.17 / 2.00      | 18.3         | 22.0         | 8.0       | 149         | 0             |
| BBR   | D     | paced  | 1.80 / 2.00      | 18.8         | 0.0          | 0.0       | 57          | 18.9          |
| Cubic | A     | none   | 1.73 / 1.60      | 26.3         | 26.6         | 6.7       | 984         | 0             |
| Cubic | A     | paced  | 1.55 / 1.60      | 27.4         | 21.4         | 3.0       | 290         | 7.4           |
| Cubic | B     | none   | 2.71 / 2.60      | 24.8         | 43.9         | 7.6       | 563         | 0             |
| Cubic | B     | paced  | 2.47 / 2.60      | 31.1         | 33.8         | 4.5       | 410         | 10.3          |
| Cubic | C     | none   | 2.24 / 3.38      | 74.9         | 9.1          | 1.6       | 525         | 0             |
| Cubic | C     | paced  | 2.33 / 3.38      | 69.5         | 8.6          | 0.0       | 317         | 6.3           |
| Cubic | D     | none   | 2.17 / 2.00      | 18.3         | 21.7         | 8.0       | 150         | 0             |
| Cubic | D     | paced  | 1.80 / 2.00      | 18.8         | 0.0          | 0.0       | 57          | 18.9          |

- Probing lowers the live delay on every trace and both CCs, by 1.4 to 7.4 times at the p95,
  and removes the wrong up-switches on C and D. A mean above best is not a gain: it is time
  on a rung that does not fit, paid for in delay.
- Every wrong up-switch with probes, 154 of them, is onto a link exactly equal to the rung
  (1 to 2 Mbps on 2 Mbps, 2 to 4 Mbps on 4 Mbps). The probe passes there because the live
  media runs about 3 % under its nominal bitrate, so live plus probe just fits; the rung's
  headers do not. Sizing the probe for the rung's overhead, not N − L, is the candidate fix.
- On C neither method follows a 9 s high spell: the 8 s hold after a switch outlasts it.
  Trace C measures that the probe does not climb into the drops, which it does not.
- On D every probe fails, and probing every 5 s took 19 % of the bytes. This led to the
  backoff above.
- BBR and Cubic give nearly the same table: at 300 ms of queue and no loss the switching
  rules, not the CC, decide the result.

Follow-up `20261126_151123_p3-sized`, BBR, paced, 10 repetitions: the probe is sized for the
next rung's headers, at N × 1.04 − L, and failed probes back off as above.

| Trace | Version    | Mean / best Mbps | Below best s | Above best s | Wrong ups | p95 rise ms | Probes | Probe bytes % |
| ----- | ---------- | ---------------- | ------------ | ------------ | --------- | ----------- | ------ | ------------- |
| B     | `p3-bbr`   | 2.42 / 2.60      | 34.1         | 28.6         | 4.9       | 570         | 12.9   | 10.7          |
| B     | `p3-sized` | 2.14 / 2.60      | 37.8         | 22.3         | 2.3       | 279         | 9.5    | 7.4           |
| D     | `p3-bbr`   | 1.80 / 2.00      | 18.8         | 0.0          | 0.0       | 57          | 21.0   | 18.9          |
| D     | `p3-sized` | 1.80 / 2.00      | 18.8         | 0.0          | 0.0       | 12          | 6.0    | 4.9           |

- The backoff cuts trace D's probes from 21 to 6 and their bytes from 19 % to 5 %, with no
  other change.
- The sized probe halves trace B's wrong up-switches and its delay, at 0.28 Mbps of mean
  bitrate. The 23 that remain are still onto a link equal to the rung, with 0.956 to 0.983 of
  the probe received. A link 4 % short delays a 1 s probe by its excess rather than dropping
  it while a 300 ms queue holds that excess, so the 0.95 rule cannot separate it from a link
  that fits. Not yet checked against the probe's arrival times.

**Phase 4: the player.** After implementation step 9. Headless Chrome on hp with real video
from the publisher, `abr({ probe: 'fetch' })` against `abr({ probe: 'track' })`, on the
phase 3 traces. Measured from the player's telemetry: stalls, rebuffer ratio, mean bitrate,
switch count, live latency. This checks that the phase 3 result survives a real buffer and a
real decoder.

As run, `20261126_235205_p4-bbr` and `p4-cubic`: 100 ms RTT, 300 ms queue, no loss, 10
repetitions. The publisher is headless Chrome on ubuntu encoding Big Buck Bunny to the ladder
0.5, 1, 2, 4 and 8 Mbps. The scorer is `scripts/probing/player_result.py`. Live latency and
probe bytes are not measured; the mean forward buffer stands in for latency. Switches count when
they land, not when they are asked for.

Wrong up-switches in phases 4 and 5 are counted again with the fixed scorer (2026-12-04). The
first scorer judged each up-switch against the link at the switch before it, not at its own
time, so an up made after the link rose could count as wrong, and the reverse. The stored
results were rescored in place; the originals are in each run's `orig-scorer/`.

| CC    | Trace | Probe   | Mean / best Mbps | Below best s | Above best s | Wrong ups | Stalls | Rebuffer % | Probes |
| ----- | ----- | ------- | ---------------- | ------------ | ------------ | --------- | ------ | ---------- | ------ |
| BBR   | A     | `fetch` | 0.92 / 1.60      | 55.3         | 6.0          | 0.0       | 3.7    | 4.6        | 12.9   |
| BBR   | A     | `track` | 1.26 / 1.60      | 39.8         | 19.8         | 1.0       | 7.2    | 10.3       | 7.5    |
| BBR   | B     | `fetch` | 1.43 / 2.58      | 93.0         | 4.5          | 0.0       | 2.5    | 1.9        | 13.6   |
| BBR   | B     | `track` | 2.02 / 2.58      | 59.2         | 13.6         | 1.4       | 6.4    | 11.1       | 9.2    |
| BBR   | C     | `fetch` | 1.49 / 3.37      | 108.6        | 0.0          | 0.0       | 1.7    | 1.1        | 8.8    |
| BBR   | C     | `track` | 1.73 / 3.37      | 98.1         | 9.1          | 0.9       | 11.4   | 6.9        | 12.9   |
| BBR   | D     | `fetch` | 1.48 / 2.00      | 50.7         | 0.0          | 0.0       | 2.8    | 2.1        | 11.9   |
| BBR   | D     | `track` | 1.91 / 2.00      | 16.1         | 4.3          | 0.4       | 2.3    | 2.4        | 5.6    |
| Cubic | A     | `fetch` | 1.03 / 1.61      | 51.1         | 13.9         | 0.1       | 3.3    | 1.9        | 12.2   |
| Cubic | A     | `track` | 1.23 / 1.60      | 34.3         | 18.8         | 0.6       | 3.8    | 2.6        | 6.6    |
| Cubic | B     | `fetch` | 1.55 / 2.57      | 83.0         | 11.7         | 0.2       | 2.5    | 1.3        | 13.0   |
| Cubic | B     | `track` | 2.21 / 2.58      | 54.8         | 20.2         | 0.9       | 4.6    | 9.7        | 9.0    |
| Cubic | C     | `fetch` | 1.60 / 3.37      | 101.9        | 0.0          | 0.0       | 2.2    | 0.8        | 9.7    |
| Cubic | C     | `track` | 1.96 / 3.37      | 87.5         | 9.1          | 0.6       | 6.5    | 2.7        | 11.1   |
| Cubic | D     | `fetch` | 1.48 / 2.00      | 45.7         | 0.0          | 0.0       | 1.7    | 9.7        | 10.1   |
| Cubic | D     | `track` | 2.14 / 2.00      | 10.0         | 14.8         | 0.6       | 0.8    | 0.7        | 5.1    |

- `track` plays 0.2 to 0.7 Mbps more than `fetch` on every trace, and spends 10 to 40 s less
  below the best rung, with fewer probes on A, B and D.
- `track` makes more wrong up-switches than `fetch` on every trace (0.4 to 1.4 a session
  against 0 to 0.2), so the second criterion of 4.8 fails for the player. On B it stalls 2 to 3
  times as often and rebuffers 10 % of the time. The player goes up on one passing probe, where
  `fetch` needs three estimates and the phase 3 client held 8 s after a switch.
- The player also probes on a congested link: unlike the phase 3 client, it does not wait for
  the queue to clear first. On C under BBR that gives 11 stalls a session.
- On D, a 3.8 Mbps link, `track` spends 10 to 16 s below the 2 Mbps rung where `fetch`
  spends 46 to 51, and then goes up onto 4 Mbps now and then (above best 4 to 15 s).
- The Cubic D `fetch` rebuffer of 9.7 % is one repetition that stalled for 107 s; the other
  nine stalled for 0 to 4 s.
- Midway through the BBR run the publisher's WebTransport session closed with its Chrome still
  running, and 15 cells failed. The harness now counts a publisher that posts no rates line for
  15 s as down and restarts it with the relay; the failed cells were rerun.
- The publisher's death, and the 107 s stall above, came from the CMAF muxer keeping every
  sample: the publisher page grew about 200 MB a minute and died 67 to 69 min after each start.

Rerun, `20261127_142447_p4m-cubic` and `p4m-bbr`, same settings, both methods. Two changes:
the publisher releases each sample once its segment is out, and `track` follows the same up
rule as `fetch`. A track probe carries the next bitrate over the up margin, a passing probe
counts as one estimate, three fresh estimates are evidence, and the model decides. Each run
kept one publisher start for its whole length (about 3 h), and no cell failed. These rows
replace the table above.

| CC    | Trace | Probe   | Mean / best Mbps | Below best s | Above best s | Switches | Wrong ups | Stalls | Stalled s | Rebuffer % | Probes |
| ----- | ----- | ------- | ---------------- | ------------ | ------------ | -------- | --------- | ------ | --------- | ---------- | ------ |
| BBR   | A     | `fetch` | 0.90 / 1.61      | 57.3         | 7.2          | 3.4      | 0.0       | 4.0    | 3.3       | 3.4        | 11.3   |
| BBR   | A     | `track` | 0.65 / 1.60      | 82.9         | 2.8          | 2.2      | 0.0       | 3.2    | 2.0       | 2.0        | 13.8   |
| BBR   | B     | `fetch` | 1.56 / 2.58      | 84.0         | 8.5          | 2.7      | 0.0       | 1.8    | 2.3       | 1.8        | 11.0   |
| BBR   | B     | `track` | 1.48 / 2.57      | 85.1         | 10.3         | 1.4      | 0.0       | 2.1    | 2.2       | 1.7        | 8.8    |
| BBR   | C     | `fetch` | 1.25 / 3.36      | 114.4        | 0.0          | 3.3      | 0.0       | 2.3    | 2.1       | 1.6        | 13.1   |
| BBR   | C     | `track` | 1.36 / 3.36      | 110.5        | 0.0          | 1.2      | 0.0       | 3.1    | 2.3       | 1.8        | 10.0   |
| BBR   | D     | `fetch` | 1.81 / 2.00      | 20.9         | 0.0          | 1.0      | 0.0       | 1.2    | 1.2       | 1.0        | 6.0    |
| BBR   | D     | `track` | 1.74 / 2.00      | 24.4         | 0.0          | 0.5      | 0.0       | 0.3    | 0.3       | 0.3        | 5.4    |
| Cubic | A     | `fetch` | 1.12 / 1.60      | 42.6         | 16.5         | 2.7      | 0.0       | 3.2    | 1.6       | 1.6        | 9.4    |
| Cubic | A     | `track` | 1.15 / 1.60      | 51.2         | 25.4         | 1.4      | 0.0       | 2.0    | 1.5       | 1.5        | 10.0   |
| Cubic | B     | `fetch` | 1.67 / 2.58      | 76.0         | 12.3         | 2.0      | 0.0       | 1.4    | 1.1       | 0.9        | 9.2    |
| Cubic | B     | `track` | 1.56 / 2.58      | 75.5         | 16.5         | 1.1      | 0.0       | 1.1    | 0.5       | 0.4        | 8.7    |
| Cubic | C     | `fetch` | 1.46 / 3.37      | 109.0        | 0.0          | 1.9      | 0.0       | 1.6    | 1.3       | 1.0        | 9.4    |
| Cubic | C     | `track` | 1.76 / 3.37      | 98.3         | 0.0          | 0.7      | 0.0       | 1.5    | 0.6       | 0.5        | 6.5    |
| Cubic | D     | `fetch` | 1.64 / 2.00      | 34.3         | 0.0          | 1.5      | 0.0       | 1.7    | 1.1       | 1.0        | 7.5    |
| Cubic | D     | `track` | 1.54 / 2.00      | 45.4         | 0.0          | 0.8      | 0.0       | 0.5    | 0.3       | 0.3        | 6.3    |

- Neither method makes a wrong up-switch on any trace. `track` switches about half as often.
  Under the same rule the second criterion of 4.8 now holds. (The first scorer gave `fetch`
  0.1 to 0.3 a session on A and B; see the note on the scorer above.)
- Mean bitrate is within 0.11 Mbps of `fetch` on six of eight rows. `track` is 0.30 Mbps ahead
  on Cubic C and 0.25 behind on BBR A, where it spends 83 s below best against 57; not yet
  looked into. Means over 10 repetitions, with no test of significance.
- `track` stalls for as long as or less than `fetch` on every row but BBR C (2.3 s against
  2.1). No cell stalls for more than a few seconds; the long stalls on D are gone.
- Against the first run, the shared rule costs `track` 0.1 to 0.6 Mbps and takes its wrong
  up-switches from 0.4 to 1.4 to none.

BBR version 3, `20261128_090309_p4m-bbr3`, same settings and both methods, on branch
`feat/relay-bbr3`: 80 cells, none failed.

| CC    | Trace | Probe   | Mean / best Mbps | Below best s | Above best s | Switches | Wrong ups | Stalls | Stalled s | Rebuffer % | Probes |
| ----- | ----- | ------- | ---------------- | ------------ | ------------ | -------- | --------- | ------ | --------- | ---------- | ------ |
| BBRv3 | A     | `fetch` | 0.98 / 1.60      | 44.9         | 10.4         | 3.3      | 0.0       | 2.6    | 1.8       | 1.8        | 10.5   |
| BBRv3 | A     | `track` | 1.02 / 1.60      | 48.6         | 19.9         | 1.6      | 0.0       | 1.2    | 0.6       | 0.6        | 8.8    |
| BBRv3 | B     | `fetch` | 1.62 / 2.57      | 80.7         | 6.1          | 2.5      | 0.0       | 1.8    | 1.8       | 1.5        | 10.6   |
| BBRv3 | B     | `track` | 1.61 / 2.57      | 81.1         | 11.6         | 1.2      | 0.0       | 2.0    | 1.8       | 1.5        | 7.5    |
| BBRv3 | C     | `fetch` | 1.53 / 3.37      | 103.2        | 0.0          | 2.4      | 0.0       | 2.6    | 1.3       | 1.0        | 10.6   |
| BBRv3 | C     | `track` | 1.47 / 3.36      | 105.4        | 0.0          | 0.9      | 0.0       | 1.1    | 0.5       | 0.4        | 9.1    |
| BBRv3 | D     | `fetch` | 1.72 / 2.00      | 25.8         | 0.0          | 1.6      | 0.0       | 1.4    | 0.7       | 0.6        | 7.4    |
| BBRv3 | D     | `track` | 1.58 / 2.00      | 39.6         | 0.0          | 0.6      | 0.0       | 0.7    | 0.4       | 0.3        | 6.6    |

- `track` on BBR A, 0.65 Mbps, gets 1.02 under BBRv3, level with `fetch`, with 1.2 stalls
  against 3.2. Its delay cost to the live track in phase 0 is the likely reason; the session
  logs were not checked.
- Both methods gain 0.05 to 0.28 Mbps over BBR on B and C, and lose about 0.1 on D, where
  `track` spends 40 s below best against 26 for `fetch`: it moves up late, which fits the
  slower ramp.
- Neither method makes a wrong up-switch. `track` switches about half as often as `fetch`, and
  stalls less than `fetch` on A, C and D.
- One run of 10 repetitions per row, no loss and no competing flow. BBRv3's fairness against
  Cubic flows is not tested.

Scores over the three runs (2026-11-29). Each session is scored twice. Linear QoE (Yin et al.,
SIGCOMM 2015, as used by MPC and Pensieve): per 4 s segment, bitrate − |bitrate change| − 4.3 ×
stall seconds, in Mbps. ITU-T P.1203 mode 0 with the reference code `itu-p1203`, video only,
PC display, no amendments, giving a MOS from 1 to 5. Its inputs are the rendition timeline in
media time, each rung's bitrate and resolution (640×360 at 0.5 Mbps, 854×480 at 1, 1280×720 at
2 to 8; H.264, 24 fps) and each stall's media time and length. Start-up time is not counted.
P.1203 was fitted to on-demand sessions, so the MOS is read as a ranking.

| Trace | CC    | Linear QoE, `fetch` / `track` | P.1203 MOS, `fetch` / `track` |
| ----- | ----- | ----------------------------- | ----------------------------- |
| A     | BBR   | 0.22 / 0.22                   | 2.60 / 2.53                   |
| A     | Cubic | 0.75 / 0.82                   | 2.91 / 2.98                   |
| A     | BBRv3 | 0.55 / 0.85                   | 2.93 / 3.18                   |
| B     | BBR   | 1.16 / 1.13                   | 3.40 / 3.16                   |
| B     | Cubic | 1.45 / 1.46                   | 3.69 / 3.80                   |
| B     | BBRv3 | 1.27 / 1.31                   | 3.39 / 3.32                   |
| C     | BBR   | 0.86 / 1.01                   | 3.32 / 3.18                   |
| C     | Cubic | 1.23 / 1.65                   | 3.58 / 3.87                   |
| C     | BBRv3 | 1.27 / 1.37                   | 3.44 / 3.65                   |
| D     | BBR   | 1.60 / 1.68                   | 4.07 / 4.26                   |
| D     | Cubic | 1.41 / 1.47                   | 3.72 / 4.09                   |
| D     | BBRv3 | 1.56 / 1.51                   | 3.83 / 4.10                   |

- Both scores rank the controllers the same way. Mean MOS over the four traces, `fetch` /
  `track`: Cubic 3.48 / 3.69, BBRv3 3.40 / 3.56, BBR 3.35 / 3.28. BBRv3 beats BBR on A and C
  under both scores, and BBR leads on D. Session-to-session spread is 0.2 to 0.9, so gaps under
  about 0.3 may be noise.
- `track` against `fetch` over all 240 sessions, with p from a permutation test that shuffles
  the method labels within each trace and controller pair:

| Measure            | `fetch` | `track` | p       |
| ------------------ | ------- | ------- | ------- |
| Wrong up-switches  | 0       | 0       | —       |
| Up / down switches | 122/161 | 38/98   | < 0.001 |
| Stalls             | 256     | 188     | 0.001   |
| Stalled seconds    | 195.6   | 130.7   | < 0.001 |
| Mean bitrate, Mbps | 1.44    | 1.41    | 0.52    |
| P.1203 MOS, mean   | 3.41    | 3.51    | 0.16    |

- Neither method switches up wrongly. `track` switches half as often and stalls a third less,
  at the same bitrate. Its MOS is higher under Cubic (+0.21) and BBRv3 (+0.17) and lower under BBR
  (−0.06), which is not significant over 10 repetitions per row.
- Most of `track`'s switches are down: it moved up 38 times in 120 sessions. It is safe partly
  because it rarely climbs, which fits its longer time below best on D.

The controllers against each other, by the same permutation test with the controller labels
shuffled within each trace and method (80 sessions per controller). Each figure is the second
controller minus the first, per session.

| Comparison    | MOS             | Mean bitrate, Mbps | Stalled s         | Switches       |
| ------------- | --------------- | ------------------ | ----------------- | -------------- |
| Cubic − BBR   | +0.27 (p 0.003) | +0.14 (p 0.01)     | −0.93 (p < 0.001) | −0.45 (p 0.02) |
| BBRv3 − BBR   | +0.17 (p 0.06)  | +0.10 (p 0.05)     | −0.83 (p < 0.001) | −0.20 (p 0.33) |
| Cubic − BBRv3 | +0.10 (p 0.29)  | +0.05 (p 0.42)     | −0.11 (p 0.44)    | −0.25 (p 0.18) |

- Cubic beats BBR on every measure but wrong up-switches, where neither leads. BBR's bursts
  (up to 53 Mbps on a 20 Mbps link in phase 0) fill the queue; the player reads the delay as
  congestion, switches down and stalls.
- BBRv3 removes most of BBR's stall time and is level with Cubic in the player. The two differ
  in what a probe costs the live track: a 6 Mbps probe on a 4 Mbps link raised live p95 by
  811 ms under Cubic and 144 ms under BBRv3 (phase 0).
- The relay's example config sets `congestion_control: bbr`, the worst of the three here. Every
  run had one flow on the link and no loss, Cubic's best case: a run with loss and a competing
  flow comes before changing the default.

**Phase 5: competing flows.** The phase 4 player on traces A–D, 100 ms round trip, 300 ms
queue, no loss, with a bulk download from the relay host to hp sharing the shaped link for the
whole session. `experiment.sh --cross tcp|quic-bbr3` picks the competitor: iperf3 with Cubic
(`-R -C cubic`), or `quinn-perf` from the BBRv3 backport with `--congestion bbr3` and the
`--no-gso` flag added on a local branch (`perf-no-gso`). An iptables mangle chain on hp counts
the relay's and the competitor's bytes, sampled every 0.2 s into `<cell>.flows.csv`. With a
competitor, a rung counts as fitting when it fits half the link. The relay runs Cubic or
BBRv3, 10 repetitions per trace, controller and method: 160 sessions per competitor, 11.1 h
in all (2026-11-30). The phase 4 Cubic and BBRv3 runs are the no-competitor baseline.

Means per session over both relay controllers, 80 sessions per row; wrong up-switches summed.

| Competitor  | Method  | MOS  | Mbps | Stalled s | Switches | Wrong ups |
| ----------- | ------- | ---- | ---- | --------- | -------- | --------- |
| None        | `fetch` | 3.44 | 1.47 | 1.3       | 2.2      | 0         |
| None        | `track` | 3.62 | 1.46 | 0.8       | 1.0      | 0         |
| QUIC, BBRv3 | `fetch` | 2.10 | 0.62 | 5.1       | 2.2      | 2         |
| QUIC, BBRv3 | `track` | 2.09 | 0.59 | 4.0       | 1.1      | 0         |
| TCP, Cubic  | `fetch` | 1.65 | 0.57 | 14.6      | 1.4      | 0         |
| TCP, Cubic  | `track` | 1.67 | 0.57 | 13.6      | 1.0      | 0         |

`track` − `fetch` per session, p from the permutation test with the method labels shuffled
within each trace and relay controller. Jain's index is (Σx)² / (n·Σx²) over the relay's and
the competitor's rates, measured over the decisions that ran a probe.

| Measure                        | Against QUIC, BBRv3 | Against TCP, Cubic |
| ------------------------------ | ------------------- | ------------------ |
| Switches                       | −1.04 (p < 0.001)   | −0.41 (p < 0.001)  |
| Wrong up-switches              | −0.03 (p 0.47)      | 0.00               |
| Stalled s                      | −1.10 (p < 0.001)   | −1.06 (p 0.16)     |
| Mean bitrate, Mbps             | −0.03 (p 0.09)      | 0.00 (p 0.95)      |
| P.1203 MOS                     | 0.00 (p 0.96)       | +0.02 (p 0.50)     |
| Competitor while probing, Mbps | −0.49 (p < 0.001)   | −0.87 (p < 0.001)  |
| Jain while probing             | +0.05 (p < 0.001)   | +0.03 (p 0.008)    |

- A competitor costs the player 1.3 to 2.0 MOS points with either method. The player plays
  about 0.6 Mbps, near the lowest rung, where half the link would carry 0.8 to 1.7 Mbps. The
  competitor takes about 3 Mbps; Jain over the session is 0.70 to 0.76.
- The relay sends only what the player plays, so its share is the player's choice, not what
  its controller could win. A Cubic and a BBRv3 relay get the same share against both
  competitors (0.62 to 0.76 Mbps). Whether the probe or the switching rule keeps the player
  down, under the standing queue the competitor builds, is not checked.
- `track` keeps its lead in switches, and against QUIC BBRv3 in stalls. Wrong up-switches are
  rare for both: 2 `fetch` sessions of 80 against QUIC BBRv3, none otherwise.
  The MOS is level: the competitor sets the score.
- While a `track` probe runs, the competitor's rate is lower and Jain is higher than during a
  `fetch` probe. Why the competitor gains more during a `fetch` probe is not checked.

### 4.6 Running the tests: on hp, with expctl

The tests run on hp and do not need the Mac. The Mac only deploys, queues runs and reads
results. Everything below is in `scripts/probing/`, with its README.

**Reused.** `expctl`, the controller written for the switch experiments (copied from
branch `switch-test-d22` with `scripts/tc/`). It is a systemd user service with lingering
on, so it survives logout and reboot, and it keeps all state on disk: queue, stop and resume
over one HTTP API, a CLI and a web page; one run at a time; each run in `results/<id>/` with
`state.json`, `run.log` and `exit_code` under `.expctl/`; resume skips every cell that has a
result file.

**Added.**

1. `expctl` reads `EXPCTL_SCRIPT`, `EXPCTL_REPORT` and, in the CLI, `EXPCTL_TOKEN_FILE`, so a
   second instance, `expctl-probing` on port 8081, runs `scripts/probing/experiment.sh`.
2. `scripts/probing/experiment.sh`: per congestion controller it starts the relay and a live
   publisher on ubuntu; per link it sets tc in place; per cell it runs one client session
   (live playback for `--warmup` seconds, then one probe) and collects the client's CSV and
   summary and the relay's probe record.
3. `scripts/probing/cell_result.py` turns a cell's files into `<cell>.json`: the probe
   summary, the relay record, live latency rise, completion and the probe's rate in 200 ms
   bins. A cell without a probe summary is retried once, then recorded as failed.
4. `scripts/tc` gains queue length, loss, a change in place, and `purge` for one mark.
5. `scripts/probing/summarize.py` prints the measurement and verdict tables of section 4.4.
   `expctl report` calls it.

The WebRTC verdict for a paced probe is its saturation test (receive rate at least 0.9 of
the send rate), not "estimate covers the rate": the estimate is capped at the send rate, so
the second form fails on rounding alone.

The files of a run are listed in the README.

### 4.7 Code on the hosts

Both ends must run the same code, or the probe format on the wire can differ.
`scripts/probing/deploy.sh` copies the checkout with rsync to one folder per host, stamps
both with the same `SOURCE` (the commit and a hash of the changes on top), and builds there.
The experiment refuses to start when the stamps differ, and records the stamp in
`experiment-metadata.json`.

| Where  | Your checkout (untouched)                       | Probing copy                      |
| ------ | ----------------------------------------------- | --------------------------------- |
| hp     | `~/projects/moqtail`, `switch-test-d22`         | `~/projects/moqtail-probing`      |
| ubuntu | `~/projects/moqtail/moqtail`, `switch-test-d22` | `~/projects/moqtail/probing-test` |

Copies, not git worktrees, so a deploy needs no commit. `results/`, `target/` and the hosts'
`.env` files survive a deploy.

The two harnesses share one relay host, port and link, so two runs at once would spoil each
other. The probing run takes a lock on ubuntu (`/tmp/moqtail-probing.lock`, naming the run, so
a resumed run takes it back), refuses while another process listens on UDP 4433, and touches
only its own tc mark (42) and pid files. The switch experiments do not check the lock and
stop any process named `relay`, so only one kind may run at a time.

### 4.8 What a good result looks like

- One candidate passes the phase 1 filter under both congestion controllers.
- Probe tracks make no more wrong up-switches than FETCH probes in phase 3, for equal or
  fewer probe bytes.
- The default limits never refuse a probe the client wanted.

If no paced candidate passes because of the ramp, the draft's "Downlink Use" advice (one
probe at `r = R2 - R1`) needs a duration rule or a stepwise rule before the player work
starts.

## 5. Open points

- Cross-session priority: a probe yields to its own session's media only. Phase 2's cross
  traffic cell shows the effect on a TCP flow; a second MOQT viewer is not tested.
- Datagram probes are an open issue in the draft and are not covered.
- The verdict on the client sees object arrivals, not packets, so cluster-style probes of a
  few milliseconds, as WebRTC sends, cannot be judged. 250 ms is the shortest cell for that
  reason.
- BBR version 3 is tested on a backport that upstream has not merged
  (`feat/relay-bbr3`). Runs with loss are not tested.
- Against a competing flow the player stays near the lowest rung with either probe method
  (phase 5); whether the probe verdict or the switching rule holds it down is not checked.
