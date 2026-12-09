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

A timing trail is a short list of entries: which node handled something, at which stage, and when. It travels in
two places.

- **On a request.** A subscriber's SUBSCRIBE or FETCH goes up the relay chain toward the publisher, and the answer
  comes back down. Each node adds its entries to the answer: when the request arrived, when it was passed upstream,
  when the upstream answer came back, and when it answered. The subscriber reads, hop by hop, why the join took as
  long as it did.
- **On an object.** The publisher marks a sampled object as traced by giving it a trail with the capture time and
  its own stages. Each relay adds the time the object arrived and the time it left. The subscriber adds its receive
  time, and the player its decode and render times, locally.
- **With clock offsets.** A node that receives a traced object also writes how far its clock is from the previous
  node's, measured with a ping and pong between the two, the exchange NTP uses. The end subscriber
  adds up the offsets and puts every entry, from capture to render, on the publisher's clock.

```text
request:  SUBSCRIBE ──▶ relay B ──▶ relay A ──▶ publisher
          SUBSCRIBE_OK ◀── [B in, up, back, out] ◀── [A in, up, back, out] ◀── [P in, out]

object:   capture ─ encode ─ send ──▶ relay A (in, out) ──▶ relay B (in, out) ──▶ receive ─ decode ─ render
```

Together they explain the time to first frame: how long the request took, then how long the first object took to
arrive and be drawn.

The end subscriber has the whole picture. An operator gets it too, in two ways: every relay exports what it sees to
OpenTelemetry, as traces and metrics, and a sampled set of players send their completed trails back to the edge
relay as timing reports. Both are behind the authorization token: the token decides who may receive trails, and
the relay decides which players it wants reports from, for example a quarter of them.

Three properties make it cheap and useful:

- Only sampled objects carry a trail, by default the first object of every Nth group. Other objects are unchanged.
- The time spent inside one machine is the difference of two readings of that machine's own clock, so it is exact
  without any clock synchronization. For requests this goes further: each link's round trip is also exact (1.6).
- One-way times between machines use the offsets in the trail, with an error bound of half the ping round trip per hop,
  or synchronized clocks where the trail says a node has them (1.7).

### What changes

| Part                         | Change                                                                                                                                                                                      | Default                                        |
| ---------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------- |
| moqtail-rs                   | The trail codec, the object property, the message parameter and the setup option                                                                                                            | —                                              |
| Relay (`apps/relay`)         | A `Trail` hook seam in the core; a timing plugin that adds the relay's times and clock offsets, checks tokens, collects timing reports and exports to OpenTelemetry; a `trails` API feature | plugin not built in; API feature off; OTLP off |
| Rust client (`apps/client`)  | `--timing-trail <N>`: traces objects on the publisher; asks for the control trail and prints per-stage times, on the publisher's clock, on the subscriber                                   | off                                            |
| moqtail-ts client            | A hook to stamp an object just before it is sent; the two control trail message parameters                                                                                                  | unused unless set                              |
| moqtail-ts player            | A read-only `observer` plugin feature, and an opt-in `measure` plugin with `TimingMetrics` that sends timing reports when the relay asks                                                    | not loaded                                     |
| client-js app                | A `measure` toggle, a Timing tab, and real capture and encode times from the browser publisher                                                                                              | off                                            |
| Dashboard (`apps/dashboard`) | A Timing page from the publisher to the edge relay: where time goes, per request, per session, per object                                                                                   | shows nothing until traces exist               |

Nothing changes for anyone who does not turn it on: untraced objects carry no extra bytes, relays that do not know
the object property forward it untouched, the control trail is sent only to peers that asked for it, and apps that
do not import the plugin do not ship it.

New dependencies, all in the relay's timing plugin and behind its features: `opentelemetry`, `opentelemetry_sdk` and
`opentelemetry-otlp` for the export, and a token verifier (open choice 8). The core and the TS packages get none.

### How we will do it

1. Object trail: the property in Rust, the Rust publisher and subscriber, relay ingress and egress, and clock
   offsets. Measured on one machine, then across the home test hosts.
2. Control trail: the same list on control responses, a setup option that turns it on per session, and a trace ID
   that links one request across relays.
3. Monitoring: the relay API, Prometheus, OpenTelemetry and the dashboard, by object, request, session, track,
   namespace and overall.
4. Browser: the `measure` plugin and the client-js app, which add decode and render and real encode times.
5. Access and reports: the token decides who receives trails and who may report; sampled players send timing
   reports to the edge relay, which exports them with its own spans.

The numbers from these runs then go into an Internet-Draft. A [dashboard mock](timing-trail-dashboard-mock.html)
shows the views we plan to add.

The rest of this document gives the details: the wire format with worked bytes for both trails, one flow that shows
them together, and the steps per phase.

## 1. Payloads

### 1.1 Where each trail sits

The object trail is one Object Property in the object's property list. Nothing else on the wire changes.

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

The control trail is a message parameter with the same value format, on SUBSCRIBE_OK, FETCH_OK and REQUEST_OK
(PUBLISH_OK is an alias of REQUEST_OK in moqtail-rs). REQUEST_ERROR has no parameters field, so a refused
request's trail stays on the relays that saw it, in their records (5.3). For PUBLISH and PUBLISH_NAMESPACE, which
travel from the publisher toward subscribers, it rides on the forwarded request instead (section 2).

- Type: an odd prototype value outside the message parameters moqtail-rs defines (0x02–0x25 today), fixed in 3.1.
- The request carries a second parameter, the Request Trace ID: 16 bytes, the W3C trace ID when
  draft-sharma-moq-trace-context's `traceparent` is present, random otherwise. A relay copies it into the request
  it sends upstream.
- A peer that receives an unknown message parameter closes the session with a protocol violation (moqtail-rs does
  this in `MessageParameter::deserialize`). So, unlike the object property, the control trail is sent only to a peer
  that sent the `TIMING_TRAIL` setup option. A relay sends the option upstream only if it supports the trail.
  Setup options are safe to send: receivers ignore unknown ones (`Setup::validate_incoming`).
- moqtail-ts skips message parameter types it does not know, and its `MessageParameters` is a typed object, so the
  TS client must learn both parameters before the player can send the trace ID or read the trail (6.6).

### 1.2 Trail value

```text
TIMING_TRAIL value {
  Flags (8),           // bit 0 overflow: an entry was not added for size
                       // bit 1 truncated: earlier entries were collapsed at a trust boundary
  Entry (..) ...,      // until the end of the value
}

Entry {
  Stage (vi64),        // table 1.3
  Node ID (vi64),      // 0 = unknown
  Clock (8),           // bits 0-6: 0 unsynchronized, 1 NTP, 2 PTP
                       // bit 7: Offset and Offset Error follow
  Time (vi64),         // first entry: µs since the Unix epoch
                       // later entries: zigzag(µs since the previous entry)
  [Offset (vi64)],     // zigzag(µs): this node's clock minus the previous node's (1.7)
  [Offset Error (vi64)], // µs: the bound on Offset, half the ping round trip
}
```

The offset fields hang off the Clock byte, not the stage, so a reader parses every entry without knowing its stage.
A receiving node writes them on its ingress entry (0x5), and the subscriber on its local receive entry (0x8).

Entries are in the order they were added. Zigzag maps a signed delta to an unsigned one (0, -1, 1, -2 → 0, 1, 2, 3),
because the order of adding is not always the order in time: two nodes' clocks can disagree, and in a control trail
a relay adds its "request received" entry after the upstream entries, though it happened before them.

### 1.3 Stages

| Code    | Stage                                           | Writer                        | In the prototype                  |
| ------- | ----------------------------------------------- | ----------------------------- | --------------------------------- |
|         | **Object trail**                                |                               |                                   |
| 0x0     | capture (absolute anchor)                       | publisher                     | yes: the time the object is built |
| 0x1     | encode start                                    | publisher                     | later, `moqtail-pub`, client-js   |
| 0x2     | encode end                                      | publisher                     | later, `moqtail-pub`, client-js   |
| 0x3     | packaged                                        | publisher                     | later                             |
| 0x4     | publisher send                                  | publisher                     | yes                               |
| 0x5     | relay ingress                                   | relay                         | yes                               |
| 0x6     | relay egress, live                              | relay                         | yes                               |
| 0x7     | relay egress, from cache                        | relay                         | yes                               |
| 0x8     | subscriber receive                              | subscriber                    | yes, in timing reports only       |
| 0x9–0xB | decode start, decode end, rendered              | player                        | TS player, in timing reports only |
|         | **Control trail**                               |                               |                                   |
| 0x10    | request sent                                    | requester, local only         | yes, not on the wire              |
| 0x11    | request received                                | each relay, and the publisher | yes                               |
| 0x12    | upstream request sent                           | relay that forwards           | yes                               |
| 0x13    | upstream response received                      | relay that forwarded          | yes                               |
| 0x14    | answered from local state (no upstream request) | relay                         | yes                               |
| 0x15    | response sent                                   | each relay, and the publisher | yes                               |

### 1.4 Worked example: object trail

Publisher P (node 0x01, NTP), relay A (node 0xA1, NTP), relay B (node 0xB2, unsynchronized clock, 3.2 ms ahead of
A; best ping round trip A ↔ B 8 ms). Capture at 2026-12-07 12:00:00 UTC = 1796644800000000 µs. Bytes are computed with the
moqtail-rs varint rules (leading ones give the length).

| Entry                         | Stage | Node | Clock | Time          | Bytes                              | Size |
| ----------------------------- | ----- | ---- | ----- | ------------- | ---------------------------------- | ---- |
| P capture                     | 0x0   | 0x01 | 1     | absolute      | `00 01 01 FE 06 62 09 F7 17 70 00` | 11 B |
| P send                        | 0x4   | 0x01 | 1     | +1 200 µs     | `04 01 01 89 60`                   | 5 B  |
| A ingress                     | 0x5   | 0xA1 | 1     | +18 000 µs    | `05 80 A1 01 C0 8C A0`             | 7 B  |
| A egress live                 | 0x6   | 0xA1 | 1     | +350 µs       | `06 80 A1 01 82 BC`                | 6 B  |
| B ingress, offset +3.2 ± 4 ms | 0x5   | 0xB2 | 0x80  | +9 200 µs     | `05 80 B2 80 C0 47 E0 99 00 8F A0` | 11 B |
| B egress live                 | 0x6   | 0xB2 | 0     | +410 µs       | `06 80 B2 00 83 34`                | 6 B  |
| B egress cache (late joiner)  | 0x7   | 0xB2 | 0     | +4 500 000 µs | `07 80 B2 00 E0 89 54 40`          | 8 B  |

The whole property, as it grows (type `B8 01`, then the length, then flags `00` and the entries):

```text
P → A      20 B   B8 01 11 00 | 00 01 01 FE 06 62 09 F7 17 70 00 | 04 01 01 89 60
A → B      33 B   B8 01 1E 00 | … P entries … | 05 80 A1 01 C0 8C A0 | 06 80 A1 01 82 BC
B → S      50 B   B8 01 2F 00 | … P and A entries … | 05 80 B2 80 C0 47 E0 99 00 8F A0 | 06 80 B2 00 83 34
```

What the subscriber S reads from the last trail. S's clock reads 21 000 µs after B's egress; S estimates its own
offset to B as +1.0 ms ± 10 ms (best ping round trip S ↔ B 20 ms):

| Span                | Raw      | Corrected | Trust                                    |
| ------------------- | -------- | --------- | ---------------------------------------- |
| P build → send      | 1.2 ms   | 1.2 ms    | exact, one clock                         |
| P → A link          | 18.0 ms  | 18.0 ms   | both clocks NTP                          |
| inside A            | 0.35 ms  | 0.35 ms   | exact, one clock                         |
| A → B link          | 9.2 ms   | 6.0 ms    | B's offset: ± 4 ms                       |
| inside B            | 0.41 ms  | 0.41 ms   | exact, one clock                         |
| B → S link          | 21.0 ms  | 20.0 ms   | S's offset: ± 10 ms                      |
| capture → S receive | 50.16 ms | 45.96 ms  | the offsets add up: ± 14 ms at the worst |

The error bounds are worst cases: they assume the whole ping round trip is spent in one direction. Real paths are far
less lopsided, and the runs in 3.5 measure how far.

Cost: 20 B per traced object from the publisher, plus 13 B per relay, or 17 B for a relay that writes an offset.
Untraced objects carry nothing.

### 1.5 Worked example: control trail

The same nodes. S sends SUBSCRIBE at time 0 (its own clock, not on the wire). P's "request received" is the anchor,
12:00:00 UTC. Times in the second column are what each node's clock read, relative to S's send, for the reader's
benefit only.

| Entry                        | At (µs) | Stage | Node | Clock | Time (delta) | Bytes                              |
| ---------------------------- | ------- | ----- | ---- | ----- | ------------ | ---------------------------------- |
| P request received           | 31 170  | 0x11  | 0x01 | 1     | absolute     | `11 01 01 FE 06 62 09 F7 17 70 00` |
| P response sent              | 31 470  | 0x15  | 0x01 | 1     | +300         | `15 01 01 82 58`                   |
| A request received           | 22 080  | 0x11  | 0xA1 | 1     | −9 390       | `11 80 A1 01 C0 49 5B`             |
| A upstream request sent      | 22 170  | 0x12  | 0xA1 | 1     | +90          | `12 80 A1 01 80 B4`                |
| A upstream response received | 40 470  | 0x13  | 0xA1 | 1     | +18 300      | `13 80 A1 01 C0 8E F8`             |
| A response sent              | 40 530  | 0x15  | 0xA1 | 1     | +60          | `15 80 A1 01 78`                   |
| B request received           | 10 000  | 0x11  | 0xB2 | 0     | −30 530      | `11 80 B2 00 C0 EE 83`             |
| B upstream request sent      | 10 080  | 0x12  | 0xB2 | 0     | +80          | `12 80 B2 00 80 A0`                |
| B upstream response received | 52 530  | 0x13  | 0xB2 | 0     | +42 450      | `13 80 B2 00 C1 4B A4`             |
| B response sent              | 52 600  | 0x15  | 0xB2 | 0     | +70          | `15 80 B2 00 80 8C`                |

The value grows from 17 B (P → A) to 42 B (A → B) to 68 B (B → S), plus the parameter's type and length.

### 1.6 What the control trail gives without clock sync

S receives SUBSCRIBE_OK at 62 600 µs on its own clock. Every number below is a difference of two readings of one
clock, so each is exact even though B's clock is not synchronized:

| Span                                 | How                                   | Value   |
| ------------------------------------ | ------------------------------------- | ------- |
| inside P                             | P 0x15 − P 0x11                       | 0.30 ms |
| inside A (before and after upstream) | (A 0x12 − A 0x11) + (A 0x15 − A 0x13) | 0.15 ms |
| inside B                             | (B 0x12 − B 0x11) + (B 0x15 − B 0x13) | 0.15 ms |
| A ↔ P round trip                     | (A 0x13 − A 0x12) − (P 0x15 − P 0x11) | 18.0 ms |
| B ↔ A round trip                     | (B 0x13 − B 0x12) − (A 0x15 − A 0x11) | 24.0 ms |
| S ↔ B round trip                     | S's own wait − (B 0x15 − B 0x11)      | 20.0 ms |
| total, as S saw it                   | S's own clock                         | 62.6 ms |

The round trips and residences add up to the total. This is the main reason the control trail is worth having:
an operator sees which link or which relay made a join slow, with no NTP anywhere.

### 1.7 Clock offsets

Each node measures its clock offset to the node it receives objects from with a two-way timestamp exchange, the
one NTP uses, on the MOQT control stream between the two:

```text
N → M   TIMING_PING { t1 }               // t1: N sends, on N's clock
M → N   TIMING_PONG { t1, t2, t3 }       // t2: M receives, t3: M answers, on M's clock
        t4: N receives, on N's clock

offset = ((t4 − t3) + (t1 − t2)) / 2     // N's clock − M's clock
delay  = (t4 − t1) − (t3 − t2)           // the exchange's round trip, without M's hold time
error  = delay / 2
```

- The round trip has to come from the same exchange as the timestamps. QUIC's RTT (quinn `PathStats`, browser
  `getStats()`) is not a substitute: it times one packet and its ACK at the transport layer, while object times are
  taken at the application layer and include the object's transfer, the send buffer and pacing. Pairing the two
  leaves the offset without a valid bound.
- The offset is a property of the two clocks, not of the traffic, so it is measured on small control messages and
  applied to object times. A link's time is then ingress − upstream egress − offset, which includes the object's
  transfer time, as it should.
- N pings every 2 s and keeps the exchange with the smallest delay in the last W seconds (default 10 s), the NTP
  clock filter: queuing only adds delay, so the fastest exchange is the most accurate. Error = that exchange's
  delay / 2, the worst case where the whole round trip went one way.
- Both messages are prototype control message types, sent only between peers that both sent the `TIMING_TRAIL`
  setup option: moqtail-rs closes the session on a control message type it does not know, as it does for message
  parameters (1.1).
- Every node that receives objects pings its upstream: a relay its upstream relay or the publisher, the subscriber
  its edge relay. Every node that sends objects answers, the publisher included.
- Requests add free samples: a relay's 0x12 and 0x13 with its upstream's 0x11 and 0x15 are the same four
  timestamps. The relay feeds them to the same filter.
- A node whose Clock field says NTP or PTP may skip the exchange; a reader then takes the offset as 0 with that
  clock's error.
- QUIC's smoothed RTT still has one use: the estimated last link for subscribers that send no timing reports (5.3).

The receiving node writes the offset and its error on its ingress entry (1.2). The end subscriber chains them: the
publisher's clock reading for any entry is that entry's time minus the sum of the offsets between the publisher and
the entry's node. The corrected column in 1.4 is computed this way. The errors add up along the path.

## 2. Flow

One subscriber joins through two relays, objects flow, and a second subscriber joins late at the edge.

```mermaid
sequenceDiagram
  autonumber
  participant P as Publisher (node 0x01)
  participant A as Relay A (node 0xA1)
  participant B as Relay B (node 0xB2)
  participant S1 as Subscriber S1
  participant S2 as Subscriber S2 (joins late)

  Note over P,S1: Setup: each session sends the TIMING_TRAIL setup option
  P->>A: PUBLISH_NAMESPACE
  Note over A: namespace known, no subscribers yet

  Note over P,S1: Request: the control trail grows on the way back
  S1->>B: SUBSCRIBE (trace id)
  Note over B: 0x11 received
  B->>A: SUBSCRIBE (same trace id)
  Note over B: 0x12 upstream sent
  Note over A: 0x11 received
  A->>P: SUBSCRIBE (same trace id)
  Note over A: 0x12 upstream sent
  Note over P: 0x11 received
  P->>A: SUBSCRIBE_OK + [P 0x11, 0x15]
  Note over A: 0x13 upstream answered, 0x15 sent
  A->>B: SUBSCRIBE_OK + [P …, A 0x11, 0x12, 0x13, 0x15]
  Note over B: 0x13 upstream answered, 0x15 sent
  B->>S1: SUBSCRIBE_OK + [P …, A …, B 0x11, 0x12, 0x13, 0x15]
  S1->>S1: per-hop residence and round trips (1.6)

  Note over P,S1: Objects: object 0 of every Nth group carries a trail
  P->>P: build object, add capture (absolute time)
  P->>A: object + [capture, send]
  Note over A: add ingress, then cache [capture, send, A-in]
  A->>B: copy for B + A-out(live)
  Note over B: add ingress, then cache
  B->>S1: copy for S1 + B-out(live)
  S1->>S1: add local receive, first object closes time to first frame

  Note over B,S2: 4.5 s later: late join, answered at the edge
  S2->>B: SUBSCRIBE (new trace id)
  B->>S2: SUBSCRIBE_OK + [B 0x11, 0x14, 0x15]
  S2->>B: FETCH (current group)
  B->>S2: FETCH_OK + [B 0x11, 0x14, 0x15]
  B->>S2: cached object + B-out(cache)
  S2->>S2: trail shows 4.5 s inside B, from cache
```

Rules for the object trail:

- Only the publisher starts a trail. A relay adds entries only to an object that already has one.
- Ingress is added before the object goes into the cache, so the cached copy holds the trail up to ingress.
- Egress is added to each subscriber's copy as it is serialized for that subscriber. Copies to different subscribers
  differ only in their last entry. The relay already serializes each object per subscriber stream, so this adds no
  new copy of the payload.
- A relay that does not know the property forwards it unchanged, as MOQT requires. It writes no offset, so the next
  node's offset covers two links and the reader sees one hop with no entries.
- Each receiving node writes its offset to the node before it on its ingress entry (1.7).
- A relay sends trails only to a subscriber whose token allows it, and keeps trails from a publisher whose token
  does not allow writing them (section 7).

Rules for the control trail:

- MOQT message parameters apply to one hop only. A relay reads the trail from its upstream response and copies it,
  extended, into its downstream response.
- One upstream request often serves many downstream requests. Each downstream response gets a copy of the shared
  upstream entries plus its own. A late joiner sees that the upstream part finished before it asked.
- A relay that already has the track answers with 0x11, 0x14, 0x15 only, as for S2. A short trail means "joined at
  the nearest relay".
- PUBLISH and PUBLISH_NAMESPACE go the other way: the publisher sends them, and each relay passes its own copy on
  toward subscribers. For these the trail rides on the request itself: each relay adds 0x11 when it receives it
  and 0x12 when it passes it on, so the endpoint at the end sees when every relay learned of the track or
  namespace. PUBLISH_OK still carries the answering relay's entries back to the publisher.
- Toward a peer that did not send the setup option, a relay sends neither the trail nor the trace ID (1.1).

## 3. Phase 1 steps: object trail

### 3.1 moqtail-rs: the codec and property

- New `libs/moqtail-rs/src/model/property/timing_trail.rs`: `TimingTrail { flags, entries }`, `TrailEntry { stage,
node, clock, time_us }`, `Stage` enum, encode and decode with absolute-then-zigzag times, `push(stage, node, clock,
now)`. Phase 2 reuses it for the message parameter.
- Add `ObjectProperty::TimingTrail` next to `PriorGroupIdGap` in `object_property.rs`, with its constant in
  `constant.rs`.
- The `TIMING_TRAIL` setup option (an even type, value 1) and two control messages, `TimingPing { t1 }` and
  `TimingPong { t1, t2, t3 }`, with prototype type values, in `model/control/`. Phase 1 needs them for offsets
  (1.7); phase 2 reuses the option for the control trail.
- Tests: the byte strings in 1.4 and 1.5 round-trip; a negative delta round-trips; an unknown stage is kept; ping
  and pong round-trip; the offset and delay formulas of 1.7 give the known answer for made-up t1 to t4.

### 3.2 apps/client: publisher

- Flag `--timing-trail <N>`: trace object 0 of every Nth Group. Default off.
- In `Publisher::object_properties` (`apps/client/src/publisher.rs`), add the trail with a capture entry when the
  object is built. Add the send entry right before `send_object`, after any queueing.
- Every subgroup header the client opens already promises the properties field (`SubgroupHeader::new_with_explicit_id`
  is called with it set), so a traced object needs no header change.

### 3.3 apps/relay: a timing plugin

The trail lives in a relay plugin, the way probe tracks do on `feat/probe-tracks`: a crate under
`apps/relay/plugins/`, behind a cargo feature, joined to the core through a `relay-hooks` seam. The core calls the
hook at a few points and knows nothing about trails. A relay built without the feature has none of the code, which
gives the baseline for the cost measurements in 3.5.

- Seam, `libs/relay-hooks/src/trail.rs`: a `Trail` trait the plugin implements, with `install` and `handler()` like
  `SessionTracks`. When nothing is installed, each call site costs one `None` check.

  ```rust
  /// Stamps timing entries on traced objects and control messages. A plugin implements it.
  pub trait Trail: Send + Sync {
    /// An object arrived, before it is cached. Phase 1.
    /// `from` names the upstream session, whose current offset the plugin writes (1.7).
    fn object_in(&self, track: &FullTrackName, from: &Peer, properties: &mut Option<Vec<ObjectProperty>>);
    /// One subscriber's copy is about to be serialized; `size_limit` is set for datagrams. Phase 1.
    fn object_out(&self, egress: Egress, properties: &mut Option<Vec<ObjectProperty>>, size_limit: Option<usize>);
    /// Whether to offer and accept the TIMING_TRAIL setup option. Phase 2.
    fn negotiates(&self) -> bool;
    /// A request or response passes a stage; `parameters` is the message's own list. Phase 2.
    fn control(&self, stage: ControlStage, request: RequestRef, parameters: &mut Vec<MessageParameter>);
    /// The records the API serves (5.3). Phase 3.
    fn records(&self, query: TrailQuery) -> TrailRecords;
  }
  ```

  Properties are `ObjectProperty` values, as `Object` and `Datagram` hold them; a trail is
  `ObjectProperty::TimingTrail` once 3.1 adds it. `Egress` names the subscription (connection and request ID) and
  whether the copy is live or from the cache, so the plugin can write 0x6 or 0x7 and keep the egress record for 5.3.

- Call sites in the core, each one line:
  - Ingress, in `track/ingest.rs`: `new_subgroup_object` already clones the object for the cache and for the
    fan-out event; stamp one copy before both. `new_datagram` caches a converted object but fans out the original
    `Datagram`, so stamp the datagram's properties before both. `cache_fetched_object` too.
  - Egress, live: in `stream_writer.rs` before `serialize_subgroup_parts`, and in `delivery.rs` for datagrams.
    `serialize_subgroup_parts` returns the header and properties apart from the payload, so a per-subscriber
    property block does not copy the payload.
  - Egress, from cache: FETCH delivery (`message_handlers/fetch_handler/delivery.rs`) and subscription fills
    (`subscription/fill.rs`).
- Plugin, `apps/relay/plugins/timing` (crate `relay-timing`, feature `timing-trail`): uses the codec from 3.1,
  pushes 0x5, 0x6 and 0x7, and sets the overflow flag when a datagram would exceed its limit.
- Offsets: the core sends TIMING_PING upstream and answers TIMING_PONG downstream through the seam, for peers
  that sent the setup option; the plugin keeps the best exchange per upstream session (1.7) and writes its offset
  on 0x5.
- Settings under `timing_trail:` in `relay-hooks/src/settings.rs`, as probe does: `node_id` (default: the mesh
  `hop_id`), `offset_window` (default 10 s). Update `apps/relay/relay.example.yaml`, `docs/relay/configure.md` and
  `docs/relay/reference/cli.md`.
- Tests: built without the feature, or with it and an object without a trail, the object is forwarded byte for
  byte; with a trail, the subscriber sees ingress and egress in order; two subscribers get different last entries;
  the offset filter, fed exchanges with added one-way queuing, returns the offset within the bound.

### 3.4 apps/client: subscriber

- In `perf.rs`, decode the trail of each traced object, add the local receive time and its own offset to the edge
  relay, from its pings (1.7).
- Report per span: count, p50, p95, max, raw and corrected, in the existing JSON report, plus a one-line trace per
  object at debug level.

### 3.5 Run it

- Local: publisher → relay → relay → subscriber on one machine (all one clock, so every span is exact and every
  offset should come out near 0).
- Home hosts: publisher and relay on ubuntu.home.gurel, subscriber on hp.home.gurel, to see unsynchronized link spans.
  Shift one host's clock on purpose and check that the corrected spans do not move.
- Measure: bytes per traced object, relay CPU with tracing on every object against tracing off, and the real offset
  error against chrony on both hosts.

### 3.6 Later

- `moqtail-pub`: encode start and end, packaged.
- TS player: decode and render times, shown on the subscriber (section 6), and sent upstream only in timing reports
  (section 7).

## 4. Phase 2 steps: control trail

The payload is in 1.1 and 1.5, the flow and its rules in section 2.

- moqtail-rs: the `TIMING_TRAIL` message parameter and the Request Trace ID parameter, reusing the codec from 3.1.
  The setup option already exists from 3.1. Both parameter types become known to
  `MessageParameter::deserialize`, so peers that negotiated the option can read them.
- apps/relay core, through the `Trail` seam (3.3):
  - Pass control parameters to and from a peer only when it sent the setup option. Phase 1 already sends and
    remembers the option for the pings.
  - Call `control` at each stage in the control message handlers (`message_handlers/`, `requests/`): on receipt,
    on forwarding upstream, on the upstream answer, on answering locally, and on sending the response.
  - On the forwarding path, hand the upstream answer's parameters to every downstream response it serves, so the
    plugin can copy the shared entries into each.
- Timing plugin: writes 0x11 to 0x15, copies upstream entries, and keeps the trace ID with each request so the API
  (5.3) can list request chains.
- apps/client: with `--timing-trail`, send the setup option and a trace ID on SUBSCRIBE and FETCH; print the control
  trail as in 1.6, and time to first frame (response received, then first object received).
- Tests: a two-relay chain gives a trail with both relays in order and the round trips of 1.6; a second subscriber
  to the same track gets 0x14 from the first relay; a peer without the option gets no trail and no trace ID, and its
  session stays open.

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
- Session across hops: none on the wire, and none needed. Each hop's sessions are its own; the trace ID joins
  them.

### 5.2 Where the data comes from

- Relays: every relay sees each traced object's trail up to its own egress, and each control trail up to its own
  response. The edge relay sees almost the whole path. The existing `latency` feature already measures ingest,
  queue, write and time to first object per relay; the trail adds the hops before it.
- Subscribers: the last link's round trip for requests, and receive, decode and render for objects. Every
  subscriber shows them in its own Timing view (6.5). The players the relay samples also send them back as timing
  reports (section 7), so for those sessions the relay has the whole path too.
- Publishers: nothing beyond what they write into the trails.

### 5.3 Collection

- The timing plugin keeps the records: each egress record and each control trail, in a ring buffer of a
  configurable size. The API plugin reads them through `relay-hooks`, as it reads the core's state through
  `Inspect`, so neither plugin depends on the other.
- Relay API, new feature `trails` (off by default, empty when the timing plugin is not built in):
  - `GET /trails/objects`: recent traced objects, filterable by track, namespace, session and request. Each record
    is one egress: the trail, the subscription it was written for, and the relay's own entries.
  - `GET /trails/requests`: recent control trails, by trace ID, session, track.
  - The trails also go to the `events` stream for live views.
- Prometheus: per-span histograms (publisher, each link, each relay, the estimated last link, request round trip per
  link, time to first object) labelled by namespace and track only, behind the existing `latency_detail` levels.
  Object, request and session never become labels: they would explode the series count. Those dimensions are served
  by the API only.
- The last link: for a session that sends timing reports, the report has the real receive time. For the others,
  the edge relay estimates the last link as half the QUIC smoothed RTT of that subscriber's connection, marked as an
  estimate.
- Timing reports (section 7) are stored with the egress record they complete, and exported with it (5.7).
- The new feature, endpoints and MCP tools update `docs/relay/observability.md`, `docs/relay/mcp.md` and
  `docs/relay/reference/http-api.md` in the same change.

### 5.4 Dashboard views

Who can see what: a relay sees each trail only up to its own egress. The last link, decode and render are known
only to the subscriber, which is the one place with the whole picture for every object it receives; the client-js
Timing tab (6.5) is that view. The relay dashboard covers the network part, from the publisher to the edge relay,
plus the last link: real for sessions that send timing reports, estimated for the rest (5.3). For reporting
sessions it also shows decode and render.

In `apps/dashboard`, next to the existing `Latency` and `Events` pages:

- Overall and per namespace or track: a stacked bar of where the time goes (publisher, each link, each relay, the
  estimated last link), p50 and p95, over time. Spans whose clocks are not synchronized are drawn as estimates.
- Per request: a waterfall. The request's path hop by hop (residence and round trip per link, 1.6), then the first
  object, then the objects delivered under it as a strip of per-object times.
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
- OpenTelemetry: run a local collector with Grafana Tempo, and check that one object's trace holds the spans of
  every relay it passed, in order, and links to the request trace it was delivered under.

### 5.7 OpenTelemetry

An admin sees what is going on in the tools they already run: every relay exports what it sees over OTLP, and the
collector joins the relays' pieces without any coordination between them.

- Traces, one per traced object. The trace ID is derived, not carried: the first 16 bytes of a hash of the full
  track name, Group and Object. Every relay and every report computes the same ID, so their spans land in one trace
  without adding a byte to the wire.
- Spans, each from the node that measured it, on the publisher's clock (1.7):
  - the publisher's stages (capture → encode → send), exported by the first relay only: the one whose trail has no
    relay entries before its own;
  - per link: upstream egress → ingress, with the offset error as an attribute;
  - per relay: ingress → egress, with `cache` or `live`, and the subscription it was written for;
  - from timing reports: the last link, decode and render.
- Traces, one per request chain. The trace ID is the Request Trace ID, already a W3C trace ID (1.1). Each relay
  exports its residence and its upstream wait as spans. An object's egress span carries an OTel span link to the
  request trace it was delivered under, which is the object-to-request link of 5.1.
- Metrics: the same per-span histograms as Prometheus (5.3), over OTLP, with the same labels.
- Where: in the timing plugin, behind its `otlp` feature, with a batch exporter fed from the ring buffer by its own
  task, never from the delivery path. Settings `timing_trail.otlp.endpoint` and `service_name`; off when the
  endpoint is unset.
- The relay's other metrics stay on the API plugin's Prometheus endpoint. Sending those over OTLP too is a separate
  change to the API plugin, not part of this work.

## 6. Phase 4: moqtail-ts and the `measure` plugin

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
- The client sends `parameters` on SUBSCRIBE and returns the SUBSCRIBE_OK's parameters (`client/types.ts`), but
  `MessageParameters` is typed and the codec skips unknown types (`model/parameter_codec.ts`). The two control
  trail parameters need fields there (6.6). Setup options need no change: `SetupOptions.extensions` carries raw
  pairs.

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
- Object trail: no setup option needed. Relays that don't know the property forward it untouched, so the plugin
  works against any relay and simply sees fewer entries.
- Control trail: the plugin's `setup` adds the `TIMING_TRAIL` setup option to `extensions`, and `negotiated`
  records whether the relay sent it back. Only then does `requestParameters` add the trace ID, since a relay
  without support would close the session on an unknown parameter (1.1). `negotiated` always returns true: false
  would drop the whole plugin, and the object trail works with any relay.
- `features` returns one `observer` that decodes the trail (codec kept in the plugin folder until a second module
  needs it), adds the trace ID to each request, and joins object, decode and render events by location.
- Config: `onRecord(record)` gets one record per traced object (the full trail plus receive, decode and render) and
  one per request (the control trail). Records stay in the browser unless the relay asks for timing reports
  (section 7); the app decides whether to save them.
- Offset: the client pings the edge relay (6.6) and the plugin reads the offset, as in 1.7, so `TimingMetrics`
  shows the whole path on the publisher's clock.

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

### 6.4 Steps

- Objects first: the `observer` feature with `object`, `decoded`, `presented`; the plugin prints per-stage times.
  Browser test: a traced LOC object produces one record with receive, decode and render in order.
- Then requests: `requestParameters` and `request`, the setup option, and records for SUBSCRIBE and FETCH chains.
  Test: against a relay that did not accept the option, no trace ID is sent.
- Docs: a section in `docs/ts/player/plugins.md`; the API reference follows the `@public` comments.

### 6.5 The client-js app

`apps/client-js` is both a player (on moqtail-ts) and a browser publisher, so it can show the whole path and fill
the publisher stages the Rust client can't.

- Player: a `measure` toggle next to the `ssts` one in `app.tsx`, which adds `measure()` to `video.config.plugins`
  and reconnects, like the other feature toggles.
- A `Timing` tab in `Advanced.tsx`, next to `events`, `messages`, `objects`, `status`, `catalog`. It only reads
  the plugin's `TimingMetrics`; the app computes nothing itself:
  - the control trail of the current subscription, hop by hop, and time to first frame;
  - per span: p50, p95 and the latest value (publisher, each link, each relay, last link, decode, render);
  - recent traced objects as waterfalls, slowest first.
- Publisher (`lib/publisher.ts`): with the same toggle on, trace object 0 of every Nth Group and write the real
  publisher stages: capture (the camera frame's arrival), encode start (before `encoder.encode`), encode end (in
  the encoder's `output`), packaged, send. Today it stamps the LOC Timestamp with `Date.now()` at packaging time.
- The existing burned-in timestamp (`embedTimestamp`) stays as the visual check of glass-to-glass time: the trail's
  capture-to-render span should match what the burned-in clock shows.
- Per-object properties already work: the app builds each `MoqtObject` with its own `properties`
  (`lib/publisher.ts` adds LOC Timestamp and Video Frame Marking this way), the KVP list is sorted before encoding,
  and `subgroupHeaderFor` always promises the properties field. So capture, encode and packaged entries need no
  library change. The send entry does: see 6.6.

### 6.6 moqtail-ts client: a send hook, two parameters and pings

- `MessageParameters` gets `timingTrail?: Uint8Array` and `requestTraceId?: Uint8Array`, encoded and decoded in
  `model/parameter_codec.ts` with the type values 3.1 and 4 fix. The client does not interpret them. Test: both
  round-trip on SUBSCRIBE and SUBSCRIBE_OK.

The send hook:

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

Pings: the client gets `TimingPing` and `TimingPong` as control messages. When the session negotiated the setup
option, it pings the relay every 2 s and keeps the best exchange of the window (1.7), and answers pings when it
publishes. It exposes the current offset and error; the `measure` plugin reads them. Test: against a mock relay
with a fixed clock skew, the offset comes out within the error.

## 7. Phase 5: access and timing reports

Trails reveal the relay topology and per-hop load, and reports are upstream traffic from viewers. So both sit
behind the authorization token the relay already receives (`AUTHORIZATION_TOKEN` in SETUP and on requests), and the
relay, not the player, decides how many reports it wants.

### 7.1 What the token decides

The timing plugin verifies the token and reads three permissions from it:

| Permission      | Allows                                          | Without it                                                                                               |
| --------------- | ----------------------------------------------- | -------------------------------------------------------------------------------------------------------- |
| `timing.write`  | A publisher's objects may carry trails          | The relay removes the trail at ingress, so an untrusted client cannot inject trails or inflate them      |
| `timing.read`   | A subscriber receives object and control trails | The relay removes the trail from that subscriber's copies and leaves the control trail off its responses |
| `timing.report` | A player may offer timing reports               | The relay refuses the offer                                                                              |

The relay does not check tokens today: `validate_publish_authorization` is a stub that returns true. So the timing
plugin brings its own verifier, configured under `timing_trail.auth`, and the core passes it each session's token
through the `Trail` seam. Without that setting every session gets all three, which keeps phases 1 to 4 working on a
test bench.

### 7.2 How a player offers reports

The player offers; the relay decides whether to take them.

```mermaid
sequenceDiagram
  participant S as Player
  participant B as Edge relay (timing plugin)
  participant O as OTel collector

  S->>B: PUBLISH_NAMESPACE .timing/reports/reporter-id
  alt token has timing.report and the session is sampled
    B->>S: REQUEST_OK
    B->>S: SUBSCRIBE .timing/reports/reporter-id/reports
    S->>B: report objects (completed trails)
    B->>O: spans of the last link, decode and render
  else token has timing.report, session not sampled
    B->>S: REQUEST_OK (no SUBSCRIBE, so the player sends nothing)
  else no timing.report
    B->>S: REQUEST_ERROR (unauthorized)
  end
```

- PUBLISH_NAMESPACE, not PUBLISH: the relay chooses whether and when to subscribe, so a player that is not sampled
  sends nothing, and the relay can start or stop collecting during the session without asking the player again.
- Sampling: the relay takes a session when a hash of its connection ID falls under `timing_trail.report_sample`
  (for example 0.25). The hash keeps the choice stable for the session.
- The reports namespace starts with `.timing`, which the relay serves itself and never forwards, as probe tracks do
  with `.session` on `feat/probe-tracks`.
- Each report object is one traced object's completed trail: the full track name, the Location, then the trail
  value (1.2) with the player's entries 0x8 to 0xB appended, its offset on 0x8. The codec is the one from 3.1; there
  is no new format.
- Reports use the lowest publisher priority, so media always goes first on the player's session.

### 7.3 Steps

- `relay-hooks`: `Trail::authorize(token) -> TimingAccess`, called once per session and per request that carries a
  token; the core applies `timing.write` at ingress and `timing.read` at egress through the existing calls.
- The seam also needs the relay to subscribe to a track a downstream session publishes and hand the objects to the
  plugin. Probe tracks serve a track to a session; this is the opposite direction, and a new method on the seam.
- Timing plugin: the token verifier, the sampling, the `.timing` namespace, joining each report with its egress
  record, and the report spans for 5.7.
- `measure` plugin: with `report: true`, announce the namespace after setup and publish a report for each traced
  object once the relay subscribes.
- Rust client: `--timing-report`, the same for the Rust subscriber.
- Tests: a subscriber without `timing.read` gets objects without trails; a publisher without `timing.write` has its
  trails removed; with `report_sample: 0.25` about a quarter of 400 test sessions are subscribed; an unsampled player
  sends no report objects.

## 8. Then the draft

The numbers from 3.5, 5.6 and the browser runs go into the draft repo, following the
[outline](timing-trail-draft-outline.md).

## 9. Open choices in the prototype

1. Node ID for relays without a `hop_id`: a configured value, or a hash of the hostname, which is not stable
   across renames.
2. Clock field: the prototype writes 0 unless told otherwise. Reading the real NTP state is platform-specific.
3. Fills and FETCH both count as "from cache". Separating them may matter for the draft.
4. Request Trace ID: our own parameter, or require `traceparent` from draft-sharma-moq-trace-context? Reusing it
   avoids a second ID but ties the prototype to that draft.
5. Last-link estimate: half the smoothed RTT ignores the subscriber's receive queue. Compare it with the
   subscriber's own numbers in the runs of 5.6 before showing it as more than a rough guide.
6. Object trail negotiation: the prototype decides by token (7.1), not by setup option, so a relay without a token
   verifier passes object trails to every peer. The draft may still want the setup option for relays that do not
   check tokens. The control trail already needs it (1.1).
7. Base branch: the `apps/relay/core` and `apps/relay/plugins/` layout and the `relay-hooks` plugin seam come from
   `feat/probe-tracks`, which is not on main yet. Build on it, or, if timing lands first, add the `Trail` seam to
   main's layout (`apps/relay`, `apps/relay-api`) and move the plugin with the rest when probe lands.
8. Token format: a JWT verified with a configured key (the `jsonwebtoken` crate) is the quickest. A CWT-based
   Common Access Token would match what CDNs use, at the cost of a CBOR and COSE stack. Either way the three
   permissions are claims, and the verifier stays in the timing plugin until the core checks tokens itself.
9. Report sampling: by a hash of the connection ID, which is stable for one session only. Sampling by viewer would
   need a stable ID in the token, which the privacy review should decide.
10. Object trace ID: a hash of track name, Group and Object needs nothing on the wire, but two publishers of the
    same track (redundant publishers) share IDs. Adding the publisher's node ID to the hash separates them.
