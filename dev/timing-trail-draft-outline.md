# Outline: Object Timing Trail for MOQT

Working name: `draft-gurel-moq-timing-trail-00` (Standards Track, individual).

## Positioning

This draft takes pieces that already exist and fills one gap: a per-object, ordered record of when each stage
handled an object, from encoder to renderer. It defines no new capture timestamp and no collector. It needs no
clock-sync protocol: each hop measures its clock offset to the previous hop with a ping and pong, the exchange NTP uses, and carries it in the
trail. Timing reports reuse the trail format on an ordinary MOQT track.

| Reused, not redefined                                                                   | From                                                                                     |
| --------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------- |
| Capture time as an object property (ms since the Unix epoch, set once by the publisher) | draft-nandakumar-moq-tempo-00 `CaptureTimestamp`                                         |
| Publisher-side stage names and the "offset from capture" idea                           | WebRTC `video-timing` RTP header extension                                               |
| Relays appending per-hop entries to an object                                           | draft-altanai-moq-relay-geocode-02 (path-trace entry), IOAM RFC 9197 (Incremental Trace) |
| Time spent inside one node, from that node's own clock, and an overflow flag            | IOAM RFC 9197 (transit delay field, O-bit)                                               |
| Clock-sync scenarios and drift handling                                                 | draft-nandakumar-moq-tempo-00                                                            |
| Subscriber arrival and playout reports                                                  | draft-liu-moq-feedback-03 (MQF)                                                          |
| Request-level correlation with tracing systems                                          | draft-sharma-moq-trace-context-00                                                        |
| Out-of-band export alternative                                                          | IOAM DEX RFC 9326, draft-pardue-moq-qlog-moq-events                                      |

The LOC `Timestamp` (0x10) is not a capture time. LOC defines it as the timestamp of the encoded frame: wall-clock
µs since the Unix epoch only when no Timescale is sent, and media time with an application-defined epoch otherwise.
MSF and most players send a Timescale, so the trail cannot anchor on it.

The gap: no document gives a single ordered list across publisher stages, every relay ingress and egress, and
the player, keyed to one object. Geocode has hops without times, TEMPO has one time without hops, video-timing
has two network slots, MQF has the subscriber alone. IOAM has all of it, but per IP packet inside an IOAM domain,
not per MOQT object across relays.

## 1. Introduction

- Problem: operators see one end-to-end latency number and cannot tell which stage spent it.
- Goal: for a sampled object, a subscriber (or an operator) can read how long each stage took.
- Non-goals: clock synchronization, per-object timing on every object, authenticated timing, congestion control.

## 2. Conventions and terminology

- Stage, Node, Trail, Entry, Residence time (time an object spent inside one node, from its own clock),
  Link time (time between nodes, needs synchronized clocks).

## 3. Overview

- The Original Publisher marks an object as traced by adding a `TIMING_TRAIL` Object Property with its own entries.
- Each relay that supports the extension appends an ingress entry on receipt and an egress entry on send.
- The subscriber adds receive, decode and render. It may send the completed trail back as a timing report when the
  edge relay asks for one (8b).
- Key point: residence times need no clock sync. Link times use per-hop offsets that each receiving node estimates
  and writes into the trail, with an error bound of half the exchange's round trip. A trail is useful even when clocks are not
  synchronized. IOAM's transit delay rests on the same idea; TEMPO, the only MOQ timing draft with relay
  stamps, requires NTP on every relay.
- Figure: publisher → relay A → relay B → subscriber, with the entries each one writes.

## 4. Stages

Registry with initial values. Publisher stages follow `video-timing` names.

| Code | Stage                                                  | Writer                                                        |
| ---- | ------------------------------------------------------ | ------------------------------------------------------------- |
| 0x0  | capture (the anchor: absolute µs since the Unix epoch) | publisher; equals TEMPO `CaptureTimestamp` when both are sent |
| 0x1  | encode start                                           | publisher                                                     |
| 0x2  | encode end                                             | publisher                                                     |
| 0x3  | packaged (object built)                                | publisher                                                     |
| 0x4  | publisher send (handed to QUIC stream or datagram)     | publisher                                                     |
| 0x5  | relay ingress (object fully received)                  | relay                                                         |
| 0x6  | relay egress, forwarded live                           | relay                                                         |
| 0x7  | relay egress, served from cache                        | relay                                                         |
| 0x8  | subscriber receive                                     | subscriber; upstream only in timing reports                   |
| 0x9  | decode start                                           | player; upstream only in timing reports                       |
| 0xA  | decode end                                             | player; upstream only in timing reports                       |
| 0xB  | rendered                                               | player; upstream only in timing reports                       |

- Open: define "received" as last byte of the object (MQF does) and "sent" as the moment it is written to the
  stream (not acknowledged).

## 5. The TIMING_TRAIL Object Property

- Object Property, odd type (length-prefixed bytes), codepoint TBD.
- MOQT lets a relay change a property only where the property's definition allows it, so this definition must
  say explicitly that a supporting relay appends entries. A relay that does not support it forwards it unchanged.
- Not an Immutable Property, because relays append to it.
- Layout:
  - Flags (8): overflow (an entry was dropped for size), truncated at trust boundary.
  - Entries, until the end of the value, each:
    - Stage (vi64).
    - Node ID (vi64). Reuse the Hop ID from draft-lcurley-moq-cluster / moq-lite when present; 0 means unknown.
    - Clock (8): source (unsynced, NTP, PTP), and a bit saying an offset follows.
    - Time (µs). The first entry (stage 0x0) is absolute, since the Unix epoch. Later entries are signed zigzag
      deltas from the previous entry.
    - Optional Offset (zigzag µs) and Offset Error (µs): this node's clock minus the previous node's, from a
      TIMING_PING / TIMING_PONG exchange on the control stream (NTP's four timestamps), keeping the exchange with the
      smallest round trip in a window. The error is half that round trip. The transport RTT is not used: it is
      measured at another layer than the timestamps, so it gives no valid bound. Requests passing the same link give
      the same four timestamps for free.
- Size: about 5 to 8 bytes per entry; a 4-relay path costs under 64 bytes per traced object.
- Maximum entries (configurable, default 16). A relay that would exceed it sets the overflow flag and stops appending.

## 6. Sampling and opt-in

- The Original Publisher decides which objects carry a trail. Track Property `TIMING_TRAIL_SAMPLING` (TBD) states
  the rule, for example the first object of every Nth Group. Relays never start a trail.
- Setup option `TIMING_TRAIL` (TBD) negotiates support per session.
- Toward a peer that did not negotiate support, a relay removes the property.
- Open: should a SUBSCRIBE parameter let a subscriber ask for a higher sampling rate, aggregated upstream by relays?
  Deferred to keep the first version publisher-driven.

## 7. Relay behaviour

- On ingress of a traced object: append a stage 0x5 entry.
- On egress to each subscriber: append 0x6 or 0x7 to that subscriber's copy only. The cached copy keeps the trail
  up to ingress, so a later cache hit shows how long the object sat in the cache.
- MOQT neither allows nor forbids properties that differ per downstream subscriber. Per-subscriber egress entries
  cost one property serialization per subscriber on fan-out. Fallback if the WG objects: stamp egress once, at
  the first send.
- FETCH: the same rule applies, with stage 0x7.
- Datagrams: append only if the result still fits; otherwise set overflow.
- A relay MUST NOT change earlier entries.
- At a trust boundary a relay MAY collapse earlier entries into one entry with Node ID 0, as cluster `HOP_PATH`
  allows. It sets the truncated flag.

## 8. Subscriber and player

- The subscriber adds receive (0x8) with its own offset to the edge relay, then decode and render. With the chained
  offsets it reads every entry on the publisher's clock: it is the only node that always has the whole path.
- It sends them upstream only in a timing report (8b). MQF's Object Entry is fixed (Group ID, Object ID, Status,
  receive delta), so it cannot carry per-object decode and render without an MQF format change.
- Browser players can take receive and render times from `requestVideoFrameCallback`.

## 8a. Control trail

- The same entry format as a message parameter on SUBSCRIBE_OK, FETCH_OK and REQUEST_OK (which also answers
  PUBLISH), with stages: request received, upstream request sent, upstream response received, answered from local
  state, response sent. REQUEST_ERROR has no parameters field, so a refused request's trail stays with the relays
  that saw it.
- Each relay copies the upstream response's trail into its downstream response and adds its own entries, since
  message parameters apply to one hop only.
- A request trace ID on the request lets every hop log the same chain. Reuse the trace ID of
  draft-sharma-moq-trace-context, which already continues a trace across relays but puts no times on the wire.
- Each hop's time comes from one clock, so the control trail needs no clock sync. It also gives each link's round
  trip exactly: a relay's upstream wait minus the upstream node's own residence.
- MOQT treats an unknown message parameter as a protocol violation, so the control trail and the trace ID are sent
  only to a peer that sent the `TIMING_TRAIL` setup option.
- With the first object's trail, it gives time to first frame broken down by hop.

## 8b. Reporting

- Relays and subscribers expose trails per object, per request (trace ID), per session, per track and per
  namespace. Object, request and session are too many to be metric labels; they are queried, not aggregated.
- A relay sees a trail up to its own egress. For the last link it has either a timing report or an estimate of
  half the smoothed RTT of the subscriber's connection.
- Timing reports: the player offers a reports namespace with PUBLISH_NAMESPACE; the edge relay subscribes only to
  the players it wants, by authorization and sampling. Each report object is one completed trail, in the same format.
  The relay decides the rate, and an unsampled player sends nothing.
- Export: an implementation can map a trail to an OpenTelemetry trace with a trace ID derived from the track name,
  Group and Object, so every node exports its own spans into one trace without coordination. The control trail
  maps to a trace with the Request Trace ID. This is informative; the draft defines no export format.

## 9. Computing latency

- Residence time of node N: egress minus ingress. Exact on any clock.
- Publisher pipeline: encode, packaging, send queue, each from consecutive publisher entries.
- Link time A → B: B ingress minus A egress, minus B's offset to A. The error is B's offset error, or the clocks'
  own error when both say synchronized.
- End to end: render minus the capture entry, minus the sum of the offsets along the path. The errors add up.

## 10. Relation to other work

- TEMPO `HopTime`: the last egress entry gives the same value. A TEMPO relay can read it from the trail.
- Geocode path trace: this property adds times and stage codes to the same idea. Propose a merge with the geocode
  authors rather than two per-hop properties.
- Trace context: request-level; a trail can be exported with the request's trace ID.
- qlog: an implementation may log the trail in `object_parsed` and `object_created` events.
- Redundant publishers (draft-simon-moq-redundant-publishers): a relay binds each Group to one source, so the
  publisher entries in a trail tell which source served it. The selection wait shows up as relay residence time.

## 11. Security considerations

- Mutable properties are not authenticated (secure-objects), and secure-objects says a subscriber cannot reliably
  detect relay-induced delay. A relay can lie about its own entries and drop others. The trail is a diagnostic,
  not evidence.
- draft-lcurley-moq-e2ee excludes timestamps from authentication because it assumes relays rewrite them. The trail
  never rewrites earlier entries, so it does not depend on that assumption.
- Overhead attack: a peer sends huge trails. The maximum entry count and the overflow rule bound it, and a relay may
  remove trails from publishers its authorization does not allow to write them.
- Timing reports are claims by the player. A relay accepts them only from authorized sessions and at a rate it
  chooses.
- With end-to-end encryption, the trail stays readable to relays by design.

## 12. Privacy considerations

- The trail reveals relay topology, node IDs and processing times, the same exposure geocode discusses.
- Timing side channels: µs times expose load on the publisher and relays.
- Mitigations: sampling, truncation at trust boundaries, coarser time units by policy, and sending trails only to
  subscribers whose authorization allows it.
- Timing reports carry a viewer's decode and render behaviour. They are opt-in at the player, sampled by the relay,
  and keyed by session, not by viewer.

## 13. IANA considerations

- Object Property: `TIMING_TRAIL`.
- Track Property: `TIMING_TRAIL_SAMPLING`.
- Setup option: `TIMING_TRAIL`.
- Control messages: `TIMING_PING`, `TIMING_PONG`.
- New registry: MOQT Timing Trail Stages (Specification Required).

## 14. References

- Normative: draft-ietf-moq-transport.
- Informative: RFC 9197, RFC 9326, WebRTC video-timing and abs-capture-time, draft-nandakumar-moq-tempo, draft-ietf-moq-loc,
  draft-altanai-moq-relay-geocode, draft-liu-moq-feedback, draft-sharma-moq-trace-context,
  draft-pardue-moq-qlog-moq-events, draft-lcurley-moq-cluster, draft-ietf-moq-secure-objects,
  W3C webrtc-stats, WICG video-rvfc.

## Open questions

1. Delta from the previous entry or absolute times? Deltas are smaller but a dropped entry breaks the chain;
   absolute times survive truncation.
2. Should the publisher entries (0x1 to 0x4) live in the trail, or in a separate Immutable Property so they are
   authenticated?
3. Is one Node ID space enough across cluster, moq-lite and MIX, or does the trail carry an opaque identifier?
4. Merge with geocode now, or publish separately and propose the merge at the next meeting?
5. Capture anchor: a trail entry of its own (as above), or require TEMPO `CaptureTimestamp` and depend on TEMPO?
6. Prototype first in MOQtail: publisher stages in `moqtail-pub`, relay entries in `apps/relay`, decode and render
   in the TS player.
