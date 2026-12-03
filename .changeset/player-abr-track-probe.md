---
'moqtail': minor
---

`abr({ probe: 'track' })` probes with the relay's paced probe tracks instead of FETCHes of cached objects. Each probe subscribes for 1 s at the rate that fills the link up to the next rendition's bitrate over the up margin. A probe that arrives at 0.95 of its rate, with at least 0.9 of its bytes, counts as an estimate showing room, and the player goes up as with FETCH probes: three recent probes must agree, and the model decides. It needs a relay with probing enabled. `'fetch'` stays the default.
