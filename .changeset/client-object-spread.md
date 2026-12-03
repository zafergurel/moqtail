---
'moqtail': minor
---

Incoming `DataObjectEvent`s carry `spread` when the object's bytes came in more than one read: when the read with its first bytes came, and how many bytes came after it. Those bytes over the time to the event are how fast the link delivered the object, without the idle time between objects.
