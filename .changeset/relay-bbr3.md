---
'relay': minor
---

`congestion_control: bbr3` runs BBR version 3 on the relay's connections. It comes from a backport of quinn's BBRv3 pull request to the quinn-proto 0.11 that wtransport uses. `bbr` stays BBR version 1 and the default, and Cubic and BBR version 1 pace as before.
