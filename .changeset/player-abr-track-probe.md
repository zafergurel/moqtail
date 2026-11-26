---
'moqtail': minor
---

`abr({ probe: 'track' })` probes with the relay's paced probe tracks instead of FETCHes of cached objects. Each probe subscribes for 1 s at the bitrate the next rendition adds, plus 4 % for headers, and one probe that arrives at 0.95 of its rate moves the player up one rendition. It needs a relay with probing enabled. `'fetch'` stays the default.
