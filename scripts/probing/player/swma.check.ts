// Self-check of swma.ts's pure rules: npx tsx scripts/probing/player/swma.check.ts
import assert from 'node:assert/strict'
import {
  arrivalRate,
  delayTrend,
  keepsConfirmed,
  parseRuleName,
  probeRate,
  probeVerdict,
  stuckDue,
  triggersOf,
} from './controller'
import { downTarget, highestWithin, mayGo, SlidingAverage } from './swma'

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
assert.equal(downTarget(ladder, 1e6, 2e6), 0.5e6) // a rung fits: the demo's down
assert.equal(downTarget(ladder, 0.1e6, 2e6), 0.5e6) // none fits: the lowest, where the demo held 2e6
assert.equal(downTarget(ladder, 0.1e6, 0.5e6), undefined) // already the lowest
assert.equal(mayGo('down', 4, 0, -Infinity), false) // startup holds both
assert.equal(mayGo('up', 20, 0, 10), false) // 10 s into the cool-off: no up
assert.equal(mayGo('down', 20, 0, 10), true) // but a down
assert.equal(mayGo('up', 25, 0, 10), true)

assert.equal(probeRate(1e6, 2e6), 1222223)
// A 1.2 Mbps probe: 15_000 bytes sent every 0.1 s
const sentAt = (i: number) => 1000 + i * 0.1
const probe = Array.from({ length: 11 }, (_, i) => ({ sent: sentAt(i), at: i * 0.1, bytes: 15_000 }))
assert.equal(arrivalRate(probe), 1.2e6)
assert.ok(Math.abs(delayTrend(probe)!.slope) < 1e-9)
assert.equal(probeVerdict(probe, 1.2e6), 'pass')
// Arriving at 0.9 of the sending rate: the delay grows 1 / 0.9 - 1 per second
const slow = probe.map((a, i) => ({ ...a, at: (i * 0.1) / 0.9 }))
assert.equal(probeVerdict(slow, 1.2e6), 'fail')
// Flat delay under ±80 ms of scatter: too noisy to tell
const noisy = probe.map((a, i) => ({ ...a, at: a.at + (i % 2 === 0 ? 0.08 : -0.08) }))
assert.equal(probeVerdict(noisy, 1.2e6), 'unsure')
// Cut short: 4 of 11 objects
assert.equal(probeVerdict(probe.slice(0, 4), 1.2e6), 'fail')

// Each harness name selects its triggers: SWMA alone, gate only, stuck only, both
const modes = {
  swma: [false, false],
  'swma-gate': [true, false],
  'swma-stuck': [false, true],
  'swma-probe': [true, true],
}
for (const [name, [gate, stuck]] of Object.entries(modes)) {
  const { rule, mode } = parseRuleName(name)
  assert.equal(rule, 'swma')
  assert.deepEqual(triggersOf(mode), { gate, stuck }, name)
}
assert.deepEqual(parseRuleName('lolp-stuck'), { rule: 'lolp', mode: 'stuck' })
assert.deepEqual(parseRuleName('swma-u18-d12-gate-nohold'), { rule: 'swma-u18-d12', mode: 'gate-nohold' })
assert.deepEqual(triggersOf('gate-nohold'), { gate: true, stuck: false })

// The stuck timer counts from the end of the rule's cool-off: an up at 0, SWMA ready at 15
assert.equal(stuckDue(24.5, 0, 15), false)
assert.equal(stuckDue(25, 0, 15), true)
// A rule without a cool-off: 10 s after the last up
assert.equal(stuckDue(10, 0, -Infinity), true)
console.log('swma ok')

assert.equal(keepsConfirmed(undefined, 1e6, -Infinity, 1), false) // no probe-led up
assert.equal(keepsConfirmed({ bitrate: 1e6 }, 1e6, 50, 1), true) // not landed yet
assert.equal(keepsConfirmed({ bitrate: 1e6, landedAt: 40 }, 1e6, 41, 1), true) // the switch's own stall
assert.equal(keepsConfirmed({ bitrate: 1e6, landedAt: 40 }, 1e6, 45, 1), false) // stalled on the rung
assert.equal(keepsConfirmed({ bitrate: 1e6, landedAt: 40 }, 2e6, -Infinity, 1), false) // another rung
assert.equal(keepsConfirmed({ bitrate: 1e6, landedAt: 40 }, 1e6, -Infinity, 0.3), false) // the buffer runs low
assert.equal(downTarget(ladder, 2.8e6, 4e6, 1.2), 2e6) // a looser down band keeps a higher rung
