// Self-check of swma.ts's pure rules: npx tsx scripts/probing/player/swma.check.ts
import assert from 'node:assert/strict'
import { highestWithin, linkFits, linkRate, probeRate, SlidingAverage } from './swma'

const average = new SlidingAverage(2)
assert.ok(Number.isNaN(average.next(4e6))) // one value: the demo's NaN
assert.equal(average.next(6e6), 5e6)
assert.equal(average.next(8e6), 7e6) // the window keeps two

const ladder = [0.5e6, 1e6, 2e6, 4e6, 8e6]
assert.equal(
  highestWithin(ladder, 5e6, 2.3, (b) => b > 0.5e6),
  2e6,
)
assert.equal(
  highestWithin(ladder, 1e6, 1.5, (b) => b < 2e6),
  0.5e6,
)
assert.equal(
  highestWithin(ladder, 0.5e6, 1.5, (b) => b < 2e6),
  undefined,
)

assert.equal(probeRate(1e6, 2e6), 1222223)
// A 1.2 Mbps probe, and live media at 1 Mbps or at half that: the link must carry 2 / 0.9 Mbps
const probe = Array.from({ length: 11 }, (_, i) => ({ at: i * 0.1, bytes: 15_000 }))
const live = Array.from({ length: 10 }, (_, i) => ({ at: 0.05 + i * 0.1, bytes: 12_500 }))
const halfLive = live.map((a) => ({ ...a, bytes: 6_250 }))
assert.equal(linkRate(probe, live), 2.2e6)
assert.ok(linkFits(linkRate(probe, live), 2e6))
assert.ok(!linkFits(linkRate(probe, halfLive), 2e6))
assert.ok(!linkFits(linkRate(probe.slice(0, 1), live), 2e6))
console.log('swma ok')
