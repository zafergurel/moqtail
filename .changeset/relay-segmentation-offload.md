---
'relay': minor
---

`segmentation_offload` turns UDP segmentation offload off. Turn it off when `tc` emulates a link on the relay's machine: `tc` counts each offload buffer as one packet, so a queue limit in packets holds dozens of datagrams per packet. Greedy probe tracks now stop at their duration, and probe objects of a new group no longer wait for the previous group to be acknowledged.
