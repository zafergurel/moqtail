// Self-check of swma.ts's pure rules: npx tsx scripts/probing/player/swma.check.ts
import assert from 'node:assert/strict'
import { arrivalRate, highestWithin, probePassed, probeRate, SlidingAverage } from './swma'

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
// A 1.2 Mbps probe: 15_000 bytes every 0.1 s
const probe = Array.from({ length: 11 }, (_, i) => ({ at: i * 0.1, bytes: 15_000 }))
assert.equal(arrivalRate(probe), 1.2e6)
assert.ok(probePassed(probe, 1.2e6))
assert.ok(!probePassed(probe, 1.3e6)) // 0.92 of it
assert.ok(!probePassed(probe.slice(0, 1), 1.2e6))
// Cut short: 4 of 11 objects, arriving fast
const burst = probe.slice(0, 4).map((a, i) => ({ ...a, at: i * 0.01 }))
assert.ok(arrivalRate(burst)! > 1.2e6)
assert.ok(!probePassed(burst, 1.2e6))
console.log('swma ok')
