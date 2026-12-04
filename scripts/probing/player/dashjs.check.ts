// Self-check of dashjs.ts's pure rules: npx tsx scripts/probing/player/dashjs.check.ts
import assert from 'node:assert/strict'
import type { DataObjectEvent } from 'moqtail'
import { Ewma, GroupSample, Lolp, optimalFor, SwitchHistory } from './dashjs'

const ladder = [0.5e6, 1e6, 2e6, 4e6, 8e6]

// A steady 3 Mbps reads as 3 Mbps from the first sample (the start-up correction), times 0.9
const ewma = new Ewma()
assert.ok(Number.isNaN(ewma.safe))
ewma.add(3e6, 100)
assert.ok(Math.abs(ewma.safe - 2.7e6) < 1)
// A drop to 1 Mbps: the fast average follows first, and the lower of the two counts
for (let i = 0; i < 20; i++) ewma.add(1e6, 100)
const afterDrop = ewma.safe
assert.ok(afterDrop < 2.7e6 && afterDrop > 0.9e6, String(afterDrop))

assert.equal(optimalFor(ladder, 2.7e6), 2e6)
assert.equal(optimalFor(ladder, 0.3e6), 0.5e6)

// Eight decisions at 2 Mbps, one of them a drop: 1 / 7 is over 7.5 %, so it caps a rung lower
const history = new SwitchHistory()
for (let i = 0; i < 7; i++) history.push(2e6, 2e6)
assert.equal(history.cap(ladder), undefined)
history.push(2e6, 1e6)
assert.equal(history.cap(ladder), 1e6)
// Old decisions fall out after eight more
for (let i = 0; i < 8; i++) history.push(4e6, 4e6)
assert.equal(history.cap(ladder), undefined)

// A group's sample: the bytes after each object's first read over the time those reads took
const object = (streamId: number, at: number, firstReadAt?: number, laterBytes = 0) =>
  ({
    kind: 'object',
    streamId,
    at,
    payloadLength: 0,
    spread: firstReadAt === undefined ? undefined : { firstReadAt, laterBytes },
  }) as unknown as DataObjectEvent
const groups = new GroupSample()
assert.equal(groups.add(object(1, 10, 6, 4000), 'r2'), undefined)
assert.equal(groups.add(object(1, 50, 48, 1000), 'r2'), undefined)
// The new track's group interleaves with the old one's without ending it
assert.equal(groups.add(object(2, 60, 59, 500), 'r4'), undefined)
assert.equal(groups.add(object(1, 70), 'r2'), undefined)
// r2's next group ends its first: 5000 bytes over 6 ms
assert.deepEqual(groups.add(object(3, 1000), 'r2'), { bps: (5000 * 8 * 1000) / 6, ms: 6 })

// A seeded random, so the map's start is the same every run
let seed = 7
const random = () => ((seed = (seed * 16807) % 2147483647) - 1) / 2147483646

// Plenty of buffer and 10 Mbps: LoL+ picks a rung the throughput carries, not the top
const lolp = new Lolp(ladder, random)
const pick = lolp.next(10e6, 1, 1.5, 0.5e6)
assert.ok(ladder.includes(pick) && pick < 10e6, String(pick))
// With the buffer about to run dry, it shifts down to the highest rung the throughput carries
assert.equal(new Lolp(ladder, random).next(1.5e6, 1, 0.2, 2e6), 1e6)
// Under 1 Mbps it never picks a rung above the throughput while the buffer is low
assert.equal(new Lolp(ladder, random).next(0.8e6, 1, 0.2, 1e6), 0.5e6)
console.log('dashjs ok')
