# Timing trail: where a MOQ object spends its time

## Summary

### The problem

A live MOQ stream passes through many stages between a camera and a screen: capture, encode, the publisher's send
queue, one or more relays, the network between them, the player's decoder and its renderer. When the end-to-end
latency is too high, or a viewer waits too long for the first frame, today we see one number. We cannot say which
stage spent the time.

Each part of MOQtail measures something on its own. The relay measures how long an object stays inside it, the Rust
client measures send-to-receive latency, and the player knows when it draws a frame. Nothing ties these together
for one object or one request, across machines.

### What exists elsewhere

We read every active MOQ draft and the related work outside the IETF. Pieces exist, but no one records the whole
path: the LOC draft has a frame timestamp, TEMPO keeps only the last relay's send time, the geocode draft lists
relays without times, IOAM (RFC 9197) does per-hop timing for IP packets, and WebRTC's video-timing extension
records encode stages. Our design reuses their ideas instead of inventing new ones; the
[draft outline](timing-trail-draft-outline.md) lists each source.

### The idea

A traced object carries a small list, the timing trail, as one Object Property. The publisher starts it with the
capture time and adds its own stages. Each relay adds the time the object arrived and the time it left. The player
adds receive, decode and render. Reading the list gives the time spent at every stage:

```text
capture ─ encode ─ send ──▶ relay A (in, out) ──▶ relay B (in, out) ──▶ receive ─ decode ─ render
```

Two properties make it cheap and useful:

- Only sampled objects carry it, by default the first object of every Nth group. Other objects are unchanged.
- The time an object spends inside one machine is the difference of two readings of that machine's own clock, so
  it is exact without any clock synchronization. Only the time between machines needs synchronized clocks, and the
  trail says which clocks were synchronized.

The same list on control responses (SUBSCRIBE_OK, FETCH_OK and others) shows where a request spent its time, so we
can explain a slow join hop by hop.

### What changes

| Part                         | Change                                                                                                                                        | Default                          |
| ---------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------- |
| moqtail-rs                   | The trail property and its parameter twin: encode, decode, append                                                                             | —                                |
| Relay (`apps/relay`)         | Adds arrival and departure times to traced objects; adds its times to control responses; a new `trails` API feature and Prometheus histograms | API feature off                  |
| Rust client (`apps/client`)  | `--timing-trail <N>` on the publisher; per-stage report on the subscriber                                                                     | off                              |
| moqtail-ts client            | A hook to stamp an object just before it is sent                                                                                              | unused unless set                |
| moqtail-ts player            | A read-only `observer` plugin feature, and an opt-in `measure` plugin with `TimingMetrics`                                                    | not loaded                       |
| client-js app                | A `measure` toggle, a Timing tab, and real capture and encode times from the browser publisher                                                | off                              |
| Dashboard (`apps/dashboard`) | A Timing page from the publisher to the edge relay: where time goes, per request, per session, per object                                     | shows nothing until traces exist |

Nothing changes for anyone who does not turn it on: untraced objects carry no extra bytes, relays that do not know
the property forward it untouched, and apps that do not import the plugin do not ship it.

### How we will do it

1. Object trail: the property in Rust, the Rust publisher and subscriber, and relay ingress and egress. Measured on
   one machine, then across the home test hosts.
2. Control trail: the same list on control responses, plus a trace ID that links one request across relays.
3. Monitoring: the relay API, Prometheus and the dashboard, by object, request, session, track, namespace and
   overall.
4. Browser: the `measure` plugin and the client-js app, which add decode and render and real encode times.

The numbers from these runs then go into an Internet-Draft. A [dashboard mock](timing-trail-dashboard-mock.html)
shows the views we plan to add.

The rest of this document gives the details: the wire format with worked bytes, the flows, and the steps per part.

## 1. Payloads

### 1.1 Where the trail sits

The trail is one Object Property in the object's property list. Nothing else on the wire changes.

```text
Subgroup object (properties-present header type)
┌───────────────┬─────────────────────┬────────────────────────────────────────────┬─────────┐
│ Object ID Δ   │ Properties Length   │ Properties (KVPs, ascending type, Δ-typed) │ Payload │
│ vi64          │ vi64                │ … [LOC 0x10] … [TIMING_TRAIL 0x3801]       │ …       │
└───────────────┴─────────────────────┴────────────────────────────────────────────┴─────────┘
```

- Type: `0x3801`, odd, so a length-prefixed byte string. It is in the application-specific 2-byte range
  (0x3800–0x3FFF), which needs no registration. The draft asks IANA for a real codepoint later.
- It has the highest type the prototype sends, so it is always the last KVP. A relay appends to the end of the
  property block without reordering anything.
- Its type field is a delta from the previous KVP: `0x3801` (`B8 01`) when it is the only property, or `0x37F1`
  (`B7 F1`) after a LOC Timestamp (0x10).

### 1.2 Property value

```text
TIMING_TRAIL value {
  Flags (8),           // bit 0 overflow: an entry was not added for size
                       // bit 1 truncated: earlier entries were collapsed at a trust boundary
  Entry (..) ...,      // until the end of the value
}

Entry {
  Stage (vi64),        // table 1.3
  Node ID (vi64),      // 0 = unknown
  Clock (8),           // 0 unsynchronized, 1 NTP, 2 PTP
  Time (vi64),         // first entry: µs since the Unix epoch
                       // later entries: zigzag(µs since the previous entry)
}
```

Zigzag maps a signed delta to an unsigned one (0, -1, 1, -2 → 0, 1, 2, 3), because the clocks of two nodes can put a
later stage before an earlier one.

### 1.3 Stages

| Code    | Stage                              | Writer             | In the prototype                  |
| ------- | ---------------------------------- | ------------------ | --------------------------------- |
| 0x0     | capture (absolute anchor)          | publisher          | yes: the time the object is built |
| 0x1     | encode start                       | publisher          | later, `moqtail-pub`              |
| 0x2     | encode end                         | publisher          | later, `moqtail-pub`              |
| 0x3     | packaged                           | publisher          | later                             |
| 0x4     | publisher send                     | publisher          | yes                               |
| 0x5     | relay ingress                      | relay              | yes                               |
| 0x6     | relay egress, live                 | relay              | yes                               |
| 0x7     | relay egress, from cache           | relay              | yes                               |
| 0x8     | subscriber receive                 | subscriber, local  | yes, not on the wire              |
| 0x9–0xB | decode start, decode end, rendered | player, local only | later, TS player                  |

### 1.4 Worked example

Publisher P (node 0x01, NTP), relay A (node 0xA1, NTP), relay B (node 0xB2, unsynchronized clock). Capture at
2026-12-07 12:00:00 UTC = 1796644800000000 µs. Bytes are computed with the moqtail-rs varint rules (leading ones give
the length).

| Entry                        | Stage | Node | Clock | Time          | Bytes                              | Size |
| ---------------------------- | ----- | ---- | ----- | ------------- | ---------------------------------- | ---- |
| P capture                    | 0x0   | 0x01 | 1     | absolute      | `00 01 01 FE 06 62 09 F7 17 70 00` | 11 B |
| P send                       | 0x4   | 0x01 | 1     | +1 200 µs     | `04 01 01 89 60`                   | 5 B  |
| A ingress                    | 0x5   | 0xA1 | 1     | +18 000 µs    | `05 80 A1 01 C0 8C A0`             | 7 B  |
| A egress live                | 0x6   | 0xA1 | 1     | +350 µs       | `06 80 A1 01 82 BC`                | 6 B  |
| B ingress                    | 0x5   | 0xB2 | 0     | +9 200 µs     | `05 80 B2 00 C0 47 E0`             | 7 B  |
| B egress live                | 0x6   | 0xB2 | 0     | +410 µs       | `06 80 B2 00 83 34`                | 6 B  |
| B egress cache (late joiner) | 0x7   | 0xB2 | 0     | +4 500 000 µs | `07 80 B2 00 E0 89 54 40`          | 8 B  |

The whole property, as it grows (type `B8 01`, then the length, then flags `00` and the entries):

```text
P → A      20 B   B8 01 11 00 | 00 01 01 FE 06 62 09 F7 17 70 00 | 04 01 01 89 60
A → B      33 B   B8 01 1E 00 | … P entries … | 05 80 A1 01 C0 8C A0 | 06 80 A1 01 82 BC
B → S      46 B   B8 01 2B 00 | … P and A entries … | 05 80 B2 00 C0 47 E0 | 06 80 B2 00 83 34
```

What the subscriber S reads from the last trail, with its own receive time 21 000 µs after B's egress:

| Span                | Value    | Trust                                   |
| ------------------- | -------- | --------------------------------------- |
| P build → send      | 1.2 ms   | exact, one clock                        |
| P → A link          | 18.0 ms  | both clocks NTP                         |
| inside A            | 0.35 ms  | exact, one clock                        |
| A → B link          | 9.2 ms   | B's clock unsynchronized: estimate only |
| inside B            | 0.41 ms  | exact, one clock                        |
| B → S link          | 21.0 ms  | depends on S's clock                    |
| capture → S receive | 50.16 ms | needs P and S synchronized              |

Cost: 20 B per traced object from the publisher, plus 13 B per relay. Untraced objects carry nothing.

## 2. Flow

```mermaid
sequenceDiagram
  autonumber
  participant P as Publisher (node 0x01)
  participant A as Relay A (node 0xA1)
  participant B as Relay B (node 0xB2)
  participant S1 as Subscriber S1 (live)
  participant S2 as Subscriber S2 (joins late)

  Note over P: Object 0 of every Nth Group is traced
  P->>P: build object, add capture (abs time)
  P->>A: object + trail [capture, send]
  Note over A: on arrival: add ingress, then cache
  A->>A: cache keeps [capture, send, A-in]
  A->>B: copy for B + A-out(live)
  Note over B: on arrival: add ingress, then cache
  B->>S1: copy for S1 + B-out(live)
  S1->>S1: decode trail, add local receive, print stage times
  Note over S2: 4.5 s later
  S2->>B: FETCH or joining SUBSCRIBE
  B->>S2: cached copy + B-out(cache)
  S2->>S2: trail shows 4.5 s inside B, from cache
```

Rules the flow follows:

- Only the publisher starts a trail. A relay adds entries only to an object that already has one.
- Ingress is added before the object goes into the cache, so the cached copy holds the trail up to ingress.
- Egress is added to each subscriber's copy as it is serialized for that subscriber. Copies to different subscribers
  differ only in their last entry. The relay already serializes each object per subscriber stream, so this adds no
  new copy of the payload.
- A relay that does not know the property forwards it unchanged, as MOQT requires.

## 3. Phase 1 steps: object trail

### 3.1 moqtail-rs: the property

- New `libs/moqtail-rs/src/model/property/timing_trail.rs`: `TimingTrail { flags, entries }`, `TrailEntry { stage,
node, clock, time_us }`, `Stage` enum, encode and decode with absolute-then-zigzag times, `push(stage, node, clock,
now)`.
- Add `ObjectProperty::TimingTrail` next to `PriorGroupIdGap` in `object_property.rs`, with its constant in
  `constant.rs`.
- Tests: the byte strings in 1.4 round-trip; a negative delta round-trips; an unknown stage is kept.

### 3.2 apps/client: publisher

- Flag `--timing-trail <N>`: trace object 0 of every Nth Group. Default off.
- In `Publisher::object_properties` (`apps/client/src/publisher.rs`), add the trail with a capture entry when the
  object is built. Add the send entry right before `send_object`, after any queueing.
- Every subgroup header the client opens already promises the properties field (`SubgroupHeader::new_with_explicit_id`
  is called with it set), so a traced object needs no header change.

### 3.3 apps/relay: ingress and egress

- Node ID: the relay's existing mesh `hop_id` when it is set. Otherwise a new key `timing_trail.node_id`, and
  `timing_trail.enabled` (default true). Update `apps/relay/relay.example.yaml`, `docs/relay/configure.md` and
  `docs/relay/reference/cli.md`.
- Ingress: where a live object arrives, before `cache.add_object` (`apps/relay/src/server/track/ingest.rs`), push
  stage 0x5 if the object has a trail. Objects an upstream FETCH brings in (`cache_fetched_object`) get it too.
- Egress, live: in `stream_writer.rs` before `serialize_subgroup_parts`, and in `delivery.rs` for datagrams, push
  stage 0x6 on that subscriber's copy.
- Egress, from cache: FETCH responses and subscription fills push 0x7. Find both paths in `requests/` and
  `subscription/fill.rs`.
- Datagrams: skip the egress entry if the datagram would exceed its size limit, and set the overflow flag.
- Tests: an object without a trail is forwarded byte for byte; with a trail, the subscriber sees ingress and egress
  in order; two subscribers get different last entries.

### 3.4 apps/client: subscriber

- In `perf.rs`, decode the trail of each traced object and add the local receive time.
- Report per span: count, p50, p95, max, in the existing JSON report, plus a one-line trace per object at debug level.

### 3.5 Run it

- Local: publisher → relay → relay → subscriber on one machine (all one clock, so every span is exact).
- Home hosts: publisher and relay on ubuntu.home.gurel, subscriber on hp.home.gurel, to see unsynchronized link spans.
- Measure: bytes per traced object, and relay CPU with tracing on every object against tracing off.

### 3.6 Later

- `moqtail-pub`: encode start and end, packaged.
- TS player: decode and render times, shown on the subscriber (section 6). They are not sent back upstream.
- Then the draft repo, with the numbers from 3.5 and 5.6.

## 4. Phase 2: control trail

The object trail says where a frame spent its time. The control trail says where a request spent its time: how
long each relay took to decide, to forward upstream, and to answer. Together they explain time to first frame.

### 4.1 Payload

- A message parameter `TIMING_TRAIL` (type TBD, application range for the prototype) on SUBSCRIBE_OK, FETCH_OK,
  PUBLISH_OK, REQUEST_OK and REQUEST_ERROR. Same value format as the object trail (1.2), new stage codes:

  | Code | Stage                                           | Writer                        |
  | ---- | ----------------------------------------------- | ----------------------------- |
  | 0x10 | request sent                                    | requester, local only         |
  | 0x11 | request received                                | each relay, and the publisher |
  | 0x12 | upstream request sent                           | relay that forwards           |
  | 0x13 | upstream response received                      | relay that forwarded          |
  | 0x14 | answered from local state (no upstream request) | relay                         |
  | 0x15 | response sent                                   | each relay, and the publisher |

- The requester puts a 16-byte Request Trace ID on the request (parameter TBD). It reuses the W3C trace ID when
  draft-sharma-moq-trace-context's `traceparent` is present. A relay copies it into its upstream request, so
  every hop logs the same ID for one chain of requests.

### 4.2 Flow

```mermaid
sequenceDiagram
  participant S as Subscriber
  participant B as Relay B
  participant A as Relay A
  participant P as Publisher
  S->>B: SUBSCRIBE (trace id)
  Note over B: 0x11 received
  B->>A: SUBSCRIBE (same trace id)
  Note over A: 0x11 received
  A->>P: SUBSCRIBE (same trace id)
  P->>A: SUBSCRIBE_OK + [P 0x11, P 0x15]
  Note over A: add 0x12, 0x13, 0x15
  A->>B: SUBSCRIBE_OK + [P …, A …]
  Note over B: add 0x12, 0x13, 0x15
  B->>S: SUBSCRIBE_OK + [P …, A …, B …]
  Note over S: then the first object's trail closes the time to first frame
```

- Each relay's entries come from its own clock, so the time each hop spent needs no clock sync.
- MOQT message parameters apply to one hop only. A relay reads the trail from its upstream response and copies it,
  extended, into its downstream response.
- One upstream request often serves many downstream requests. Each downstream response gets a copy of the shared
  upstream entries plus its own. A late joiner sees that the upstream part finished before it asked.
- A relay that already has the track answers with 0x11, 0x14, 0x15 only. A short trail means "joined at the
  nearest relay".
- PUBLISH and PUBLISH_NAMESPACE go the other way: the publisher sends them, and each relay passes its own copy on
  toward subscribers. For these the trail rides on the request itself: each relay adds 0x11 when it receives it
  and 0x12 when it passes it on, so the endpoint at the end sees when every relay learned of the track or
  namespace. PUBLISH_OK still carries the answering relay's entries back to the publisher.

### 4.3 Steps

- moqtail-rs: the parameter and stage codes, reusing the trail codec from 3.1.
- apps/relay: stamp in the control message handlers (`message_handlers/`, `requests/`); copy upstream entries
  into each downstream response; answered-locally path writes 0x14.
- apps/client: send the trace ID, print the control trail and time to first frame.
- Tests: a two-relay chain gives a trail with both relays in order; a second subscriber to the same track gets
  0x14 from the first relay.

## 5. Phase 3: monitoring

### 5.1 Dimensions

| Dimension | Key                                      | Answers                                                                                  |
| --------- | ---------------------------------------- | ---------------------------------------------------------------------------------------- |
| Object    | full track name, Group, Object           | Where did this frame spend its time, hop by hop?                                         |
| Request   | Request Trace ID (one per request chain) | How long did this SUBSCRIBE or FETCH take at each hop, and which objects did it deliver? |
| Session   | node ID + connection ID                  | How is this subscriber or publisher doing over time?                                     |
| Track     | full track name                          | Where does time go for this track?                                                       |
| Namespace | namespace (prefix)                       | The same, rolled up                                                                      |
| Overall   | relay or whole mesh                      | Which stage dominates, and is it changing?                                               |

Links between them:

- Object to request: an egress record names the subscription (session + request ID) it was written for, so each
  delivered object links to the request it was delivered under. One upstream object can serve many requests; the
  link is per egress record, not per object.
- Request across hops: the Request Trace ID.
- Session across hops: none on the wire, and none needed. Each hop's sessions are its own; the request ID joins
  them.

### 5.2 Where the data comes from

- Relays: every relay sees each traced object's trail up to its own egress, and each control trail up to its own
  response. The edge relay sees almost the whole path. The existing `latency` feature already measures ingest,
  queue, write and time to first object per relay; the trail adds the hops before it.
- Subscribers: receive, decode and render. These stay on the subscriber: its own Timing view (6.5) is the only
  place with the whole path. Nothing is sent back upstream.
- Publishers: nothing beyond what they write into the trail.

### 5.3 Collection

- Relay API, new feature `trails` (off by default):
  - `GET /trails/objects`: recent traced objects, filterable by track, namespace, session and request. Each record
    is one egress: the trail, the subscription it was written for, and the relay's own entries.
  - `GET /trails/requests`: recent control trails, by trace ID, session, track.
  - Kept in a ring buffer of a configurable size; the trails also go to the `events` stream for live views.
- Prometheus: per-span histograms (publisher, each link, each relay, last mile, time to first frame) labelled by
  namespace and track only, behind the existing `latency_detail` levels. Object, request and session never become
  labels: they would explode the series count. Those dimensions are served by the API only.
- The last link: the edge relay cannot see when a subscriber received an object, so it estimates the last link as
  half the QUIC smoothed RTT of that subscriber's connection, marked as an estimate.
- No subscriber report-back. It would need a new wire format, upstream traffic from every viewer, and a privacy
  review, and it would duplicate MQF and the CMCD event timeline, which already carry player data upstream. If a
  study later needs decode and render from many viewers in one place, that goes through MQF or CMCD.
- The new feature, endpoints and MCP tools update `docs/relay/observability.md`, `docs/relay/mcp.md` and
  `docs/relay/reference/http-api.md` in the same change.

### 5.4 Dashboard views

Who can see what: a relay sees each trail only up to its own egress. The last link, decode and render are known
only to the subscriber. So the end subscriber is the one place with the whole picture, and the client-js Timing
tab (6.5) is the complete view. The relay dashboard covers the network part, from the publisher to the edge
relay, plus the estimated last link (5.3).

In `apps/dashboard`, next to the existing `Latency` and `Events` pages:

- Overall and per namespace or track: a stacked bar of where the time goes (publisher, each link, each relay,
  last mile), p50 and p95, over time. Spans whose clocks are not synchronized are drawn as estimates.
- Per request: a waterfall. The request's path hop by hop, then the first object, then the objects delivered under
  it as a strip of per-object end-to-end times.
- Per session: that session's requests and objects over time; the slowest objects open the object view.
- Per object: a waterfall from capture to the edge relay's egress, then the estimated last link, with the time
  spent inside each relay and on each link, and cache hits marked.
- The relay MCP server gets the same data through two tools, so an agent can answer "why was this join slow".

### 5.5 Merging many relays

Each relay serves only what it saw. The dashboard asks every relay it knows (it already lists the mesh), joins
object records on full track name, Group and Object, and request records on the trace ID. The longest trail per
egress wins; others fill gaps.

### 5.6 Run it

- Local: two relays, one publisher, two subscribers, one joining late. Check that every view shows the same numbers
  as the subscriber's own report.
- Home hosts: the same across ubuntu.home.gurel and hp.home.gurel.
- Measure the cost: API memory for the ring buffer, Prometheus series count, relay CPU with `trails` on and off.

## 6. moqtail-ts: the `measure` plugin

Decode and render happen in the browser, so without moqtail-ts every trail stops at subscriber receive. The player
gets an opt-in plugin, `measure`, for researchers. Apps that don't import it pay nothing: `definePlugin` is marked
side-effect free, so bundlers drop it.

### 6.1 What exists

- Plugins (`src/player/plugin.ts`) have `init`, `setup` (adds setup options), `negotiated`, and `features`. A
  feature today is a switch source, a buffer or ABR controller, or an element. None can watch objects or requests.
- Packets and frames already carry `location` and `properties` through the pad and across the worker boundary
  (`element/worker/transfer.ts`), so the trail reaches the webcodecs transform and the playout sink untouched.
- The playout engine (`elements/playout/engine.ts`) keeps bare `VideoFrame`s and draws them in `#draw`. That is
  the render point; the sink has to remember which location a traced frame came from.

### 6.2 What to add

- A new feature type, `observer`: a read-only hook the player calls when a plugin offers one.

  ```ts
  /** @public Read-only; the player calls it only for objects that carry the property it names. */
  export interface PlayerObserver {
    /** The Object Property types it wants; objects without them are not reported. */
    readonly properties: readonly number[]
    /** Extra parameters for each SUBSCRIBE and FETCH, such as a request trace ID. */
    requestParameters?(track: FullTrackName): KeyValuePair[]
    request?(event: RequestEvent): void // sent, answered (with response parameters), failed
    object?(track: FullTrackName, location: Location, properties: KeyValuePair[], receivedAt: number): void
    decoded?(track: FullTrackName, location: Location, at: number): void
    presented?(track: FullTrackName, location: Location, at: number): void
  }
  ```

- Times are wall-clock µs from `performance.timeOrigin + performance.now()` on whichever thread saw the event.
- The worker posts `decoded` and `presented` only for objects whose properties matched, as `{ track, group,
object, stage, at }`, so an untraced stream costs nothing.
- The playout sink keeps a small map from frame timestamp to location for traced frames only, and reports
  `presented` from `#draw`.

### 6.3 The plugin

- Entry point `moqtail/player/plugins/measure`, like `moqtail/player/elements/*`. A separate npm package only if it
  grows a UI; one package avoids version skew with the wire format.
- No setup option in the prototype: relays that don't know the trail forward it untouched, so the plugin works
  against any relay and simply sees fewer entries.
- `features` returns one `observer` that decodes the trail (codec kept in the plugin folder until a second module
  needs it), adds the trace ID to each request, and joins object, decode and render events by location.
- Config: `onRecord(record)` gets one record per traced object (the full trail plus receive, decode and render) and
  one per request (the control trail). Records stay in the browser; the app decides whether to save them.

- Metrics an app reads: the plugin entry also exports `TimingMetrics`, which keeps the recent records and per-span
  percentiles, so apps read numbers instead of re-implementing aggregation. `measure({ metrics })` fills it.

  ```ts
  import { measure, TimingMetrics } from 'moqtail/player/plugins/measure'

  const metrics = new TimingMetrics({ keep: 500 })
  const player = new MOQtailPlayer({ plugins: [measure({ metrics })] })

  metrics.spans() // per span: count, p50, p95, latest
  metrics.objects() // recent per-object records, full trail + receive, decode, render
  metrics.requests() // recent control trails
  metrics.on('record', fn) // live updates
  ```

### 6.4 Steps, by phase

- Phase 1: `observer` feature with `object`, `decoded`, `presented`; the plugin prints per-stage times. Browser
  test: a traced LOC object produces one record with receive, decode and render in order.
- Phase 2: `requestParameters` and `request`; records for SUBSCRIBE and FETCH chains.
- Docs: a section in `docs/ts/player/plugins.md`; the API reference follows the `@public` comments.

### 6.5 The client-js app

`apps/client-js` is both a player (on moqtail-ts) and a browser publisher, so it can show the whole path and fill
the publisher stages the Rust client can't.

- Player: a `measure` toggle next to the `ssts` one in `app.tsx`, which adds `measure()` to `video.config.plugins`
  and reconnects, like the other feature toggles.
- A `Timing` tab in `Advanced.tsx`, next to `events`, `messages`, `objects`, `status`, `catalog`. It only reads
  the plugin's `TimingMetrics`; the app computes nothing itself:
  - per span: p50, p95 and the latest value (publisher, each link, each relay, last mile, decode, render);
  - recent traced objects as waterfalls, slowest first;
  - the control trail of the current subscription, and time to first frame.
- Publisher (`lib/publisher.ts`): with the same toggle on, trace object 0 of every Nth Group and write the real
  publisher stages: capture (the camera frame's arrival), encode start (before `encoder.encode`), encode end (in
  the encoder's `output`), packaged, send. Today it stamps the LOC Timestamp with `Date.now()` at packaging time.
- The existing burned-in timestamp (`embedTimestamp`) stays as the visual check of glass-to-glass time: the trail's
  capture-to-render span should match what the burned-in clock shows.
- Per-object properties already work: the app builds each `MoqtObject` with its own `properties`
  (`lib/publisher.ts` adds LOC Timestamp and Video Frame Marking this way), the KVP list is sorted before encoding,
  and `subgroupHeaderFor` always promises the properties field. So capture, encode and packaged entries need no
  library change. The send entry does: see 6.6.

### 6.6 moqtail-ts client: a send hook

The app hands objects to a publication through a stream; the publication writes them later, after its lock and
any stream setup. Only the publication knows the moment an object goes out, and it has no hook there today.

- Add an optional `beforeWrite?: (object: MoqtObject) => MoqtObject` to the publication options. Each write path
  calls it right before serializing: subgroup streams and datagrams in `publication/publish.ts`, and the same paths
  in `publication/subscribe.ts` and `fetch.ts`.
- The `measure` plugin is a player plugin and does not publish, so the hook is set by the app. client-js sets it
  when its `measure` toggle is on and uses it to append the send entry (0x4).
- Generic on purpose: it is a per-object stamp, not trail-specific, so it stays in the client with no knowledge of
  the trail. Unset, it costs one `undefined` check per object.
- Tests: a hook that adds a property shows up on the wire for subgroup and datagram objects; no hook leaves the bytes
  unchanged.

## 7. Open choices in the prototype

1. Node ID for relays without a `hop_id`: a configured value, or a hash of the hostname, which is not stable
   across renames.
2. Clock field: the prototype writes 0 unless told otherwise. Reading the real NTP state is platform-specific.
3. Fills and FETCH both count as "from cache". Separating them may matter for the draft.
4. Request Trace ID: our own parameter, or require `traceparent` from draft-sharma-moq-trace-context? Reusing it
   avoids a second ID but ties the prototype to that draft.
5. Last-link estimate: half the smoothed RTT ignores the subscriber's receive queue. Compare it with the
   subscriber's own numbers in the runs of 5.6 before showing it as more than a rough guide.
6. Negotiation: the prototype has none, so every relay passes trails to every peer. The draft needs a setup option
   so a relay can strip trails toward peers that did not ask, for privacy.
