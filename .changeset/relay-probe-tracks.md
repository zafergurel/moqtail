---
'relay': minor
'relay-hooks': minor
---

The relay can serve probe tracks: with `probe.enable`, a subscriber subscribes to a track under `.session/.probe` whose name describes a probe, such as `d1000-r3000000`, and the relay generates it for that subscription so the subscriber can measure the bandwidth of its link. `congestion_control` chooses between `bbr` and `cubic`. The relay crate moved to `apps/relay/core`, and its plugins are under `apps/relay/plugins`: the HTTP API moved there from `apps/relay-api`.
