---
'moqtail': minor
---

`abr({ probe: 'track' })` probes with the relay's paced probe tracks instead of FETCHes of cached objects. Each probe subscribes for 1 s at the rate that fills the link up to the next rendition's bitrate over the up margin, with each object on its own stream. A probe passes when at least 0.9 of its bytes arrive and the trend of their one-way delay, from the relay's send stamps, shows them arriving at 0.95 of the rate or more, by two standard errors. One too noisy to tell is unsure: it reports nothing and doesn't add to the backoff. A probe the relay refuses for now waits out its retry interval, and counts no failure. A pass counts as an estimate showing room, and the player goes up when the last two probes both passed, without asking the model. It needs a relay with probing enabled. `'fetch'` stays the default.
