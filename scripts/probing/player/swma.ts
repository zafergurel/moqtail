/**
 * Copyright 2026 The MOQtail Authors
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *     http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */

/**
 * SWMA, the ABR rule of the moq-vs-dash demo (`src/lib/internal/aggregator/moq.ts` and
 * `TPEstimator` in `src/lib/moq/common/utils.ts`), as an `abr-controller` plugin.
 *
 * A sample is the first object of each group, the keyframe, when it arrived over more than one
 * read: its bytes after the first read over the time they took. Samples go through a sliding window
 * of 2 with a 2-sigma outlier filter. Each estimate is one event for the up and down rules.
 *
 * Two changes from the demo. When no lower rung fits within the estimate over `DOWN`, the demo
 * holds the current rung; this port goes to the lowest. A link that falls below the lowest rung
 * times `DOWN` otherwise leaves the player on its rung, stalling, until an estimate recovers. And
 * the cool-off holds only ups: a down, or the congestion rule, runs during it, since waiting to go
 * down on a link that fell means stalling. Signals from before a switch don't count after it.
 *
 * The ladder, the start at the lowest rung and the probe triggers of `mode` are `controller.ts`'s.
 */

import type { DataObjectEvent } from 'moqtail'
import { definePlugin, eachClient, type MOQtailPlayer } from 'moqtail/player'
import { LadderController, now, type Decision, type Ladder, type ProbeMode } from './controller'

export interface SwmaConfig {
  mode?: ProbeMode
  /** Up when the estimate is over this times the rung, to the highest rung within the estimate over it. */
  up?: number
  /** Down when the estimate is under this times the rung, to the highest rung within the estimate over it. */
  down?: number
  onDecision?: (decision: Decision) => void
}

// The demo's values
const WINDOW = 2
const UP = 2.3
const DOWN = 1.5
const SIGNALS = 3
const SIGNAL_WINDOW = 5
const COOL_OFF = 15
const STARTUP = 5
const SKIPS = 5
const CONGESTION_WINDOW = 5
const MIN_SAMPLE_SECONDS = 0.001

/** The demo's `SWMA`: the mean of the last `size` values within 2 sample deviations of their mean. */
export class SlidingAverage {
  readonly #size: number
  #values: number[] = []
  #last = NaN

  constructor(size: number) {
    this.#size = size
  }

  next(value: number): number {
    this.#values.push(value)
    if (this.#values.length > this.#size) this.#values.shift()

    const mean = this.#values.reduce((a, b) => a + b, 0) / this.#values.length
    const deviation = Math.sqrt(
      this.#values.map((x) => (x - mean) ** 2).reduce((a, b) => a + b, 0) / (this.#values.length - 1),
    )
    const kept = this.#values.filter((x) => Math.abs(x - mean) < 2 * deviation && x > 0)
    // One value has no deviation: the demo's average is then NaN, which no rule acts on
    this.#last = kept.reduce((a, b) => a + b, 0) / kept.length
    return this.#last
  }

  reset(): void {
    this.#values = []
    this.#last = NaN
  }
}

/** The highest bitrate `multiplier` times below `estimate` that passes `keep`, if any. */
export function highestWithin(
  ladder: readonly number[],
  estimate: number,
  multiplier: number,
  keep: (b: number) => boolean,
): number | undefined {
  return ladder.filter((b) => keep(b) && b * multiplier <= estimate).sort((a, b) => b - a)[0]
}

/** Whether SWMA may go `direction` at `at`: both wait out `STARTUP`, only up the cool-off. */
export function mayGo(direction: 'up' | 'down', at: number, startedAt: number, coolOffStart: number): boolean {
  if (at - startedAt < STARTUP) return false
  if (direction === 'down') return true

  return at - coolOffStart >= COOL_OFF
}

/** The down target: the highest lower rung within `estimate` over `margin`, else the lowest rung. */
export function downTarget(
  ladder: readonly number[],
  estimate: number,
  current: number,
  margin = DOWN,
): number | undefined {
  const lowest = Math.min(...ladder)
  if (lowest >= current) return undefined

  return highestWithin(ladder, estimate, margin, (b) => b < current) ?? lowest
}

export class SwmaController extends LadderController {
  readonly #up: number
  readonly #down: number
  readonly #average = new SlidingAverage(WINDOW)
  readonly #firstSeen = new Set<number>()
  #estimate = NaN
  #startedAt = NaN
  #signals: { at: number; kind: 'high' | 'low' | 'skip' }[] = []
  #congestionAt = -Infinity

  constructor(mode: ProbeMode, up: number, down: number, onDecision?: (decision: Decision) => void) {
    super(mode, onDecision)
    this.#up = up
    this.#down = down
  }

  protected get estimate(): number {
    return this.#estimate
  }

  /** The first object of each group's stream is the keyframe the demo measures. */
  protected onMedia(event: DataObjectEvent): void {
    if (this.#firstSeen.has(event.streamId)) return
    this.#firstSeen.add(event.streamId)

    const spread = event.spread
    const seconds = spread ? (event.at - spread.firstReadAt) / 1000 : 0
    if (spread && seconds > MIN_SAMPLE_SECONDS) this.#sample((spread.laterBytes * 8) / seconds)
  }

  /** The demo's skipped group: a media request stopped waiting for a group's objects. */
  protected listen(player: MOQtailPlayer): () => void {
    // Several gaps in one group count once
    const gapped = new Set<string>()
    const onGap = (requestId: bigint, from: { group: bigint }) => {
      const key = `${requestId}:${from.group}`
      if (gapped.has(key)) return

      gapped.add(key)
      this.#skipped()
    }
    return eachClient(player, (client) => {
      client.on('orderinggap', onGap)
      return () => client.off('orderinggap', onGap)
    })
  }

  /** One estimate: the demo's `measuredBandwidth` event. */
  #sample(bps: number): void {
    const at = now()
    this.#estimate = this.#average.next(bps)
    if (Number.isNaN(this.#startedAt)) this.#startedAt = at
    if (!mayGo('down', at, this.#startedAt, this.#coolOffStart())) return

    const ladder = this.ladder()
    if (!ladder) return

    const current = ladder.playing.bitrate
    const bitrates = ladder.renditions.map((r) => r.bitrate)

    if (this.#estimate > current * this.#up) {
      if (!mayGo('up', at, this.#startedAt, this.#coolOffStart())) return
      if (this.#signal(at, 'high') < SIGNALS) return

      const target = highestWithin(bitrates, this.#estimate, this.#up, (b) => b > current)
      if (target !== undefined) this.up(ladder, target, 'swma', at)
      return
    }

    if (this.#estimate < current * this.#down) {
      if (this.#signal(at, 'low') < SIGNALS) return

      const target = downTarget(bitrates, this.#estimate, current, this.#down)
      if (target !== undefined) this.down(ladder, target, 'swma', at)
    }
  }

  /** `SKIPS` skipped groups within `CONGESTION_WINDOW` s: congestion, so the lowest rung. */
  #skipped(): void {
    const at = now()
    if (!mayGo('down', at, this.#startedAt, this.#coolOffStart())) return
    if (this.#signal(at, 'skip') < SKIPS) return

    const ladder: Ladder | undefined = this.ladder()
    if (!ladder) return

    this.#congestionAt = at
    this.#average.reset()
    this.#estimate = NaN
    this.down(ladder, ladder.renditions[0]!.bitrate, 'congestion', at)
  }

  /** Records a signal and returns how many of its kind fell within the window since the last switch. */
  #signal(at: number, kind: 'high' | 'low' | 'skip'): number {
    const window = kind === 'skip' ? CONGESTION_WINDOW : SIGNAL_WINDOW
    const since = this.#coolOffStart()
    this.#signals = this.#signals.filter((s) => at - s.at < window && s.at >= since)
    this.#signals.push({ at, kind })
    return this.#signals.filter((s) => s.kind === kind).length
  }

  /** Before the first estimate SWMA can't say: the stuck timer then counts from attach. */
  protected get readyAt(): number {
    if (Number.isNaN(this.#startedAt)) return -Infinity

    return Math.max(this.#startedAt + STARTUP, this.#coolOffStart() + COOL_OFF)
  }

  #coolOffStart(): number {
    return this.switchedAt > this.#congestionAt ? this.switchedAt : this.#congestionAt
  }
}

/** SWMA as a plugin; the player takes it over `abr()` when both are given. */
export const swma = definePlugin({
  name: 'swma',
  priority: 0,
  init: ({ mode = 'none', up = UP, down = DOWN, onDecision }: SwmaConfig = {}) =>
    new SwmaController(mode, up, down, onDecision),
  features: (controller) => [{ type: 'abr-controller', item: controller }],
})
