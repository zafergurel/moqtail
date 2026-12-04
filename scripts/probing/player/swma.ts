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
 * Sessions start at the lowest rung: on the first tick with a ladder the controller switches there,
 * outside SWMA's rules, so no cool-off follows.
 *
 * With `mode: 'probe'` two triggers add track probes: a gate (an up SWMA wants waits for a passing
 * probe for its target) and a stuck timer (no up for `STUCK_AFTER` s: probe the next rung).
 */

import { FullTrackName, GroupOrder } from 'moqtail'
import {
  definePlugin,
  eachClient,
  followData,
  rangeAt,
  type AbrController,
  type MediaSinkElement,
  type MediaSourceElement,
  type MOQtailPlayer,
  type PlayerState,
  type Rendition,
} from 'moqtail/player'

export type SwmaMode = 'none' | 'probe'

/** What the controller did on a tick, for the harness log. */
export interface SwmaDecision {
  action: 'Stay' | 'Up' | 'Down' | 'Probe'
  /** Why an up, a down or a probe happened. */
  cause?: 'start' | 'swma' | 'congestion' | 'gate' | 'stuck' | 'veto' | 'unsure' | 'refused' | 'confirm'
  playing: number
  switchedTo?: number
  estimateBps: number
  probing: boolean
  probeFailures: number
  probeResultBps?: number
  /** Set when a probe starts: the rate it asked for. */
  probeRateBps?: number
  forwardBuffer: number
}

export interface SwmaConfig {
  mode?: SwmaMode
  onDecision?: (decision: SwmaDecision) => void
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

// The probe triggers, from part 1
const TICK_MS = 500
const STUCK_AFTER = 10
const BACKOFF = [5, 10, 20, 40]
const UP_MARGIN = 0.9
const UNSATURATED = 0.95
const PROBE_SECONDS = 1
// As the library's prober: judged once the relay ended it and nothing arrived for `PROBE_QUIET` s
const PROBE_TIMEOUT = 2.5
const PROBE_QUIET = 0.5
/** Below this share of a probe's bytes the link cut it short, and its arrivals can't be timed. */
const PROBE_DELIVERED = 0.9
/** Standard errors by which a probe's delay trend must clear its limit to decide. */
const TREND_CONFIDENCE = 2
/** As the library's track probes: up only on a second pass in a row, while the first is this fresh (s). */
const PASS_FRESH = 10
const PROBE_NAMESPACE = '.session/.probe'
const PROBE_PRIORITY = 255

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

/** A track probe's rate for `next` on top of `current`, both in bits per second, as part 1. */
export function probeRate(current: number, next: number): number {
  return Math.ceil(next / UP_MARGIN) - current
}

/** A probe's own rate in bits per second, from its first object to its last (`at` in seconds). */
export function arrivalRate(probe: readonly Arrival[]): number | undefined {
  if (probe.length < 2) return undefined

  const first = probe[0]!
  const last = probe[probe.length - 1]!
  const seconds = last.at - first.at
  if (!(seconds > 0)) return undefined

  // The first object marks when receiving began, so its bytes arrived before the interval
  const bytes = probe.reduce((sum, a) => sum + a.bytes, 0) - first.bytes
  return (bytes * 8) / seconds
}

/**
 * What a probe sent at `rate` showed, as the library's prober judges it: most of its bytes must
 * arrive, and the trend of their one-way delay (arrival minus the relay's send stamp) must clear
 * the 0.95 limit by `TREND_CONFIDENCE` standard errors either way, or it is unsure.
 */
export function probeVerdict(probe: readonly Arrival[], rate: number): 'pass' | 'fail' | 'unsure' {
  const total = probe.reduce((sum, a) => sum + a.bytes, 0)
  if (total * 8 < PROBE_DELIVERED * rate * PROBE_SECONDS) return 'fail'

  const trend = delayTrend(probe)
  if (trend === undefined) return 'unsure'

  const limit = 1 / UNSATURATED - 1
  if (trend.slope + TREND_CONFIDENCE * trend.error <= limit) return 'pass'
  if (trend.slope - TREND_CONFIDENCE * trend.error > limit) return 'fail'
  return 'unsure'
}

/** The least-squares slope of one-way delay over send time, and its standard error. */
export function delayTrend(probe: readonly Arrival[]): { slope: number; error: number } | undefined {
  const stamped = probe.filter((a) => a.sent !== undefined)
  const n = stamped.length
  if (n < 3) return undefined

  // The two clocks differ by a constant, which the slope doesn't see
  const xs = stamped.map((a) => a.sent!)
  const ys = stamped.map((a) => a.at - a.sent!)
  const meanX = xs.reduce((sum, x) => sum + x, 0) / n
  const meanY = ys.reduce((sum, y) => sum + y, 0) / n

  const sxx = xs.reduce((sum, x) => sum + (x - meanX) ** 2, 0)
  if (sxx === 0) return undefined

  const slope = xs.reduce((sum, x, i) => sum + (x - meanX) * (ys[i]! - meanY), 0) / sxx
  const residuals = xs.reduce((sum, x, i) => sum + (ys[i]! - meanY - slope * (x - meanX)) ** 2, 0)
  return { slope, error: Math.sqrt(residuals / (n - 2) / sxx) }
}

/** `sent` is the relay's send stamp, wall-clock seconds. */
type Arrival = { at: number; bytes: number; sent?: number }

interface Probe {
  track: string
  target: number
  rate: number
  cause: 'gate' | 'stuck'
  startedAt: number
  arrivals: Arrival[]
  ended: boolean
  /** Seconds the relay asked to wait, when it refused the probe for now. */
  retryAfter?: number
  retryAt?: number
  cancel: () => void
}

export class SwmaController implements AbrController {
  readonly #mode: SwmaMode
  readonly #onDecision: ((decision: SwmaDecision) => void) | undefined
  readonly #average = new SlidingAverage(WINDOW)
  #player: MOQtailPlayer | undefined
  #sink: MediaSinkElement | undefined
  #stop: (() => void) | undefined
  #attachedAt = NaN
  #started = false
  #estimate = NaN
  #startedAt = NaN
  #signals: { at: number; kind: 'high' | 'low' | 'skip' }[] = []
  #switchedAt = -Infinity
  #congestionAt = -Infinity
  #upAt = -Infinity
  #downAt = -Infinity
  #stallAt = -Infinity
  #probe: Probe | undefined
  #probeFailures = 0
  #probeEndedAt = -Infinity
  /** The pass waiting for a second one in a row. */
  #passed: { target: number; at: number } | undefined
  #pending: Partial<SwmaDecision> | undefined

  constructor(mode: SwmaMode, onDecision?: (decision: SwmaDecision) => void) {
    this.#mode = mode
    this.#onDecision = onDecision
  }

  attach(player: MOQtailPlayer, sink: MediaSinkElement): void {
    this.detach()
    this.#player = player
    this.#sink = sink
    this.#attachedAt = seconds()

    const firstSeen = new Set<number>()
    const unfollow = followData(player, (event, track) => {
      if (event.kind !== 'object' || track === undefined) return

      const probe = this.#probe
      if (probe && track === probe.track) {
        const arrival: Arrival = { at: event.at / 1000, bytes: event.payloadLength }
        if (event.locTimestamp !== undefined) arrival.sent = Number(event.locTimestamp) / 1e6
        probe.arrivals.push(arrival)
        return
      }

      // The first object of each group's stream is the keyframe the demo measures
      if (firstSeen.has(event.streamId)) return
      firstSeen.add(event.streamId)

      const spread = event.spread
      const seconds = spread ? (event.at - spread.firstReadAt) / 1000 : 0
      if (spread && seconds > MIN_SAMPLE_SECONDS) this.#sample((spread.laterBytes * 8) / seconds)
    })

    const onState = (state: PlayerState) => {
      if (state === 'stalled') this.#stallAt = seconds()
    }
    player.on('statechange', onState)

    // The demo's skipped group: a media request stopped waiting for a group's objects. Several
    // gaps in one group count once.
    const gapped = new Set<string>()
    const onGap = (requestId: bigint, from: { group: bigint }) => {
      const key = `${requestId}:${from.group}`
      if (gapped.has(key)) return

      gapped.add(key)
      this.#skipped()
    }
    const unclient = eachClient(player, (client) => {
      client.on('orderinggap', onGap)
      return () => client.off('orderinggap', onGap)
    })

    const timer = setInterval(() => this.#tick(), TICK_MS)
    this.#stop = () => {
      clearInterval(timer)
      unfollow()
      unclient()
      player.off('statechange', onState)
    }
  }

  detach(): void {
    this.#stop?.()
    this.#stop = undefined
    this.#probe?.cancel()
    this.#probe = undefined
    this.#player = undefined
  }

  /** One estimate: the demo's `measuredBandwidth` event. */
  #sample(bps: number): void {
    const now = seconds()
    this.#estimate = this.#average.next(bps)
    if (Number.isNaN(this.#startedAt)) this.#startedAt = now
    if (!this.#ready(now)) return

    const ladder = this.#ladder()
    if (!ladder) return

    const current = ladder.playing.bitrate
    const bitrates = ladder.renditions.map((r) => r.bitrate)

    if (this.#estimate > current * UP) {
      if (this.#signal(now, 'high') < SIGNALS) return

      const target = highestWithin(bitrates, this.#estimate, UP, (b) => b > current)
      if (target !== undefined) this.#up(ladder, target, 'swma', now)
      return
    }

    if (this.#estimate < current * DOWN) {
      if (this.#signal(now, 'low') < SIGNALS) return

      const target = highestWithin(bitrates, this.#estimate, DOWN, (b) => b < current)
      if (target !== undefined) this.#switch(ladder, target, 'Down', 'swma', now)
    }
  }

  /** `SKIPS` skipped groups within `CONGESTION_WINDOW` s: congestion, so the lowest rung. */
  #skipped(): void {
    const now = seconds()
    if (!this.#ready(now)) return
    if (this.#signal(now, 'skip') < SKIPS) return

    const ladder = this.#ladder()
    if (!ladder) return

    this.#congestionAt = now
    this.#average.reset()
    this.#estimate = NaN
    this.#switch(ladder, ladder.renditions[0]!.bitrate, 'Down', 'congestion', now)
  }

  /** An up SWMA wants: straight away, or behind a probe in probe mode. */
  #up(ladder: Ladder, target: number, cause: 'swma' | 'stuck', now: number): void {
    if (this.#mode === 'none') {
      this.#switch(ladder, target, 'Up', cause, now)
      return
    }
    if (this.#probe || !this.#probeAllowed(now)) return

    this.#startProbe(ladder.playing.bitrate, target, 'gate', now)
  }

  #tick(): void {
    const ladder = this.#ladder()
    if (!ladder) return

    const now = seconds()
    if (!this.#started) this.#startLowest(ladder)
    this.#settleProbe(ladder, now)

    if (this.#mode === 'probe' && !this.#probe && this.#stuck(ladder, now)) {
      const next = ladder.renditions[ladder.renditions.indexOf(ladder.playing) + 1]!
      this.#startProbe(ladder.playing.bitrate, next.bitrate, 'stuck', now)
    }

    const pending = this.#pending
    this.#pending = undefined
    this.#onDecision?.({
      action: 'Stay',
      ...pending,
      playing: ladder.playing.bitrate,
      estimateBps: this.#estimate,
      probing: this.#probe !== undefined,
      probeFailures: this.#probeFailures,
      forwardBuffer: this.#forwardBuffer(),
    })
  }

  #startLowest(ladder: Ladder): void {
    this.#started = true

    const lowest = ladder.renditions[0]!
    if (ladder.playing === lowest) return

    this.#pending = { action: 'Down', cause: 'start', switchedTo: lowest.bitrate }
    ladder.source.switch(lowest.id).catch(() => {})
  }

  /** Below the top, no up, down or stall for `STUCK_AFTER` s, and the backoff over. */
  #stuck(ladder: Ladder, now: number): boolean {
    const top = ladder.renditions[ladder.renditions.length - 1]!
    // From attach, not the first estimate: with keyframes that arrive in one read there is none
    const calmSince = Math.max(this.#upAt, this.#downAt, this.#stallAt, this.#attachedAt)
    return ladder.playing !== top && now - calmSince >= STUCK_AFTER && this.#probeAllowed(now)
  }

  #probeAllowed(now: number): boolean {
    const wait = this.#probeFailures === 0 ? 0 : BACKOFF[Math.min(this.#probeFailures, BACKOFF.length) - 1]!
    return now - this.#probeEndedAt >= wait
  }

  #startProbe(current: number, target: number, cause: 'gate' | 'stuck', now: number): void {
    const client = this.#player?.client
    if (!client) return

    const rate = probeRate(current, target)
    // g1: each object on its own stream, as the library's prober
    const track = `d${PROBE_SECONDS * 1000}-r${rate}-g1`
    const abort = new AbortController()
    const probe: Probe = {
      track,
      target,
      rate,
      cause,
      startedAt: now,
      arrivals: [],
      ended: false,
      cancel: () => abort.abort(),
    }
    this.#probe = probe
    this.#pending = { action: 'Probe', cause, probeRateBps: rate }

    void (async () => {
      try {
        const result = await client.subscribe({
          fullTrackName: FullTrackName.tryNew(PROBE_NAMESPACE, track),
          priority: PROBE_PRIORITY,
          groupOrder: GroupOrder.Ascending,
          forward: true,
        })
        // A refusal to retry later waits that out; one never to retry counts as a failed probe
        if (!('stream' in result)) {
          if (result.retryInterval > 0n) probe.retryAfter = Number(result.retryInterval - 1n) / 1000
          probe.ended = true
          return
        }

        void result.done.then(() => {
          probe.ended = true
        })
        abort.signal.addEventListener('abort', () => {
          void Promise.resolve(client.unsubscribe(result.requestId)).catch(() => {})
        })
        await result.stream.pipeTo(new WritableStream(), { signal: abort.signal })
      } catch {
        // A cancelled probe errors its stream, and a closed session its SUBSCRIBE
        probe.ended = true
      }
    })()
  }

  /** Judges the probe once the relay ended it and its last objects came in, or it timed out. */
  #settleProbe(ladder: Ladder, now: number): void {
    const probe = this.#probe
    if (!probe) return

    // A refusal says nothing about the link, so the backoff stays as it was
    if (probe.retryAfter !== undefined) {
      probe.retryAt ??= now + probe.retryAfter
      if (now < probe.retryAt) return

      this.#probe = undefined
      this.#pending = { action: 'Stay', cause: 'refused' }
      return
    }

    // Judged early, a probe sees only the objects that came before the queue filled
    const lastAt = probe.arrivals.at(-1)?.at ?? probe.startedAt
    const over = probe.ended && now - lastAt >= PROBE_QUIET
    if (!over && now - probe.startedAt < PROBE_SECONDS + PROBE_TIMEOUT) return

    probe.cancel()
    this.#probe = undefined
    this.#probeEndedAt = now

    const resultBps = arrivalRate(probe.arrivals)
    const verdict = probeVerdict(probe.arrivals, probe.rate)
    // Too much jitter to tell: the backoff doesn't grow, as in the library's prober
    if (verdict === 'unsure') {
      this.#pending = { action: 'Stay', cause: 'unsure', probeResultBps: resultBps }
      return
    }
    if (verdict === 'fail') {
      this.#passed = undefined
      this.#probeFailures++
      this.#pending = { action: 'Stay', cause: 'veto', probeResultBps: resultBps }
      return
    }

    // A pass ends the backoff, as in the library's prober, so the confirming probe can follow at once
    this.#probeFailures = 0

    // One pass alone is wrong about once in 17, two in a row hardly ever
    const passed = this.#passed
    if (passed === undefined || passed.target !== probe.target || now - passed.at >= PASS_FRESH) {
      this.#passed = { target: probe.target, at: now }
      this.#pending = { action: 'Stay', cause: 'confirm', probeResultBps: resultBps }
      return
    }

    this.#switch(ladder, probe.target, 'Up', probe.cause, now)
    this.#pending = { ...this.#pending, probeResultBps: resultBps }
  }

  #switch(ladder: Ladder, bitrate: number, action: 'Up' | 'Down', cause: SwmaDecision['cause'], now: number): void {
    const target = ladder.renditions.find((r) => r.bitrate === bitrate)
    if (!target || target === ladder.playing) return

    this.#switchedAt = now
    this.#passed = undefined
    if (action === 'Up') {
      this.#upAt = now
      this.#probeFailures = 0
    } else {
      this.#downAt = now
    }

    this.#pending = { action, cause, switchedTo: bitrate }
    // The latest switch wins: a superseded one rejects
    ladder.source.switch(target.id).catch(() => {})
  }

  /** Records a signal and returns how many of its kind fell within the window. */
  #signal(now: number, kind: 'high' | 'low' | 'skip'): number {
    const window = kind === 'skip' ? CONGESTION_WINDOW : SIGNAL_WINDOW
    this.#signals = this.#signals.filter((s) => now - s.at < window)
    this.#signals.push({ at: now, kind })
    return this.#signals.filter((s) => s.kind === kind).length
  }

  /** ABR runs `STARTUP` s after the first estimate, outside the cool-off. */
  #ready(now: number): boolean {
    if (now - this.#startedAt < STARTUP) return false

    const coolOff = this.#switchedAt > this.#congestionAt ? this.#switchedAt : this.#congestionAt
    return now - coolOff >= COOL_OFF
  }

  #ladder(): Ladder | undefined {
    const source = this.#player ? videoSource(this.#player) : undefined
    const renditions = (source?.getRenditions() ?? []).filter((r) => r.selected).sort((a, b) => a.bitrate - b.bitrate)
    const playing = renditions.find((r) => r.active)
    if (!source || !playing || renditions.length < 2) return undefined

    return { source, renditions, playing }
  }

  #forwardBuffer(): number {
    const sink = this.#sink
    if (!sink) return 0

    const range = rangeAt(sink.currentTime, sink.buffered)
    return range === -1 ? 0 : sink.buffered.end(range) - sink.currentTime
  }
}

/** SWMA as a plugin; the player takes it over `abr()` when both are given. */
export const swma = definePlugin({
  name: 'swma',
  priority: 0,
  init: ({ mode = 'none', onDecision }: SwmaConfig = {}) => new SwmaController(mode, onDecision),
  features: (controller) => [{ type: 'abr-controller', item: controller }],
})

interface Ladder {
  source: MediaSourceElement
  renditions: Rendition[]
  playing: Rendition
}

function videoSource(player: MOQtailPlayer): MediaSourceElement | undefined {
  return player.mediaSources.find((s) => s.getRenditions().some((r) => r.height !== undefined))
}

function seconds(): number {
  return performance.now() / 1000
}
