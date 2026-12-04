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
 * dash.js v5.3.0's live ABR rules as `abr-controller` plugins: its default for low-latency live
 * (`ThroughputRule` with `SwitchHistoryRule`) and LoL+ (`LoLpRule`).
 *
 * One group, one second of video, stands for dash.js's segment. Its throughput sample is dash.js's
 * low-latency one (`_calculateThroughputValuesForFetch`): the bytes of the chunks that came in
 * bursts over the time those bursts took, idle time between them left out. Here a chunk is an
 * object that arrived over more than one read. Both rules decide once a group, as dash.js does
 * once a segment.
 *
 * Left out: `InsufficientBufferRule`, which dash.js runs only outside low-latency mode; BOLA, which
 * starts only above a 12 s buffer; LoL+'s playback-rate control, as the player's live buffer keeps
 * the latency; and LoL+'s running per-segment QoE, which no decision reads.
 */

import type { DataObjectEvent } from 'moqtail'
import { definePlugin } from 'moqtail/player'
import { LadderController, now, type Decision, type Ladder, type ProbeMode } from './controller'

export interface DashConfig {
  mode?: ProbeMode
  onDecision?: (decision: Decision) => void
}

// Settings.js: abr.throughput
const FAST_HALF_LIFE = 3
const SLOW_HALF_LIFE = 8
const WEIGHT_PER_MS = 0.0015
const SAFETY = 0.9
// Settings.js: abr.rules.switchHistoryRule.parameters
const HISTORY_SIZE = 8
const HISTORY_DROPS = 0.075
// LoLpRule.js
const LOLP_TARGET_LATENCY = 1.5
const LOLP_BUFFER_MIN = 0.3
/** The publisher's group length, standing for dash.js's segment duration. */
const SEGMENT_SECONDS = 1

/** dash.js's EWMA throughput: two half-lives, weighted by download time. */
export class Ewma {
  #fast = 0
  #slow = 0
  #weight = 0

  /** A sample of `bps` that took `ms` to download. */
  add(bps: number, ms: number): void {
    const weight = WEIGHT_PER_MS * ms
    const fast = 0.5 ** (weight / FAST_HALF_LIFE)
    const slow = 0.5 ** (weight / SLOW_HALF_LIFE)
    this.#fast = (1 - fast) * bps + fast * this.#fast
    this.#slow = (1 - slow) * bps + slow * this.#slow
    this.#weight += weight
  }

  /** `getSafeAverageThroughput`: the lower of the two averages, corrected for start-up, times 0.9. */
  get safe(): number {
    if (this.#weight <= 0) return NaN

    const fast = this.#fast / (1 - 0.5 ** (this.#weight / FAST_HALF_LIFE))
    const slow = this.#slow / (1 - 0.5 ** (this.#weight / SLOW_HALF_LIFE))
    return Math.min(fast, slow) * SAFETY
  }
}

/** `getOptimalRepresentationForBitrate`: the highest bitrate within `bps`, else the lowest. */
export function optimalFor(ladder: readonly number[], bps: number): number {
  const fitting = ladder.filter((b) => b <= bps)
  return fitting.length > 0 ? Math.max(...fitting) : Math.min(...ladder)
}

/** `SwitchRequestHistory` with `SwitchHistoryRule`: drops among the last 8 decisions, by rung. */
export class SwitchHistory {
  #entries: { from: number; drop: boolean }[] = []

  /** One decision: from `current` to `next`. */
  push(current: number, next: number): void {
    this.#entries.push({ from: current, drop: next < current })
    if (this.#entries.length > HISTORY_SIZE) this.#entries.shift()
  }

  /** The rung the rule caps at, if any: walking up, where drops pass 7.5 % of the rest. */
  cap(ladder: readonly number[]): number | undefined {
    let drops = 0
    let noDrops = 0
    for (const [i, bitrate] of ladder.entries()) {
      const entries = this.#entries.filter((e) => e.from === bitrate)
      if (entries.length === 0) continue

      const here = entries.filter((e) => e.drop).length
      drops += here
      noDrops += entries.length - here
      if (drops + noDrops >= HISTORY_SIZE && drops / noDrops > HISTORY_DROPS) {
        return i > 0 && here > 0 ? ladder[i - 1] : bitrate
      }
    }
    return undefined
  }
}

/**
 * Collects each track's group bursts into throughput samples. A group ends when its track's next
 * group starts; kept per track, the interleaved groups of the old and new track during a switch
 * don't cut each other short.
 */
export class GroupSample {
  readonly #groups = new Map<string, { stream: number; bytes: number; ms: number }>()

  /** Adds an object; returns the finished group's sample when it starts its track's next group. */
  add(event: DataObjectEvent, track: string): { bps: number; ms: number } | undefined {
    let group = this.#groups.get(track)
    let finished: { bps: number; ms: number } | undefined
    if (group?.stream !== event.streamId) {
      if (group && group.ms > 0) finished = { bps: (group.bytes * 8 * 1000) / group.ms, ms: group.ms }
      group = { stream: event.streamId, bytes: 0, ms: 0 }
      this.#groups.set(track, group)
    }

    const spread = event.spread
    if (spread && event.at > spread.firstReadAt) {
      group.bytes += spread.laterBytes
      group.ms += event.at - spread.firstReadAt
    }
    return finished
  }
}

/** dash.js's throughput, sampled once a group, and a decision on each sample. */
abstract class DashRuleController extends LadderController {
  readonly #ewma = new Ewma()
  readonly #group = new GroupSample()

  protected get estimate(): number {
    return this.#ewma.safe
  }

  /** The next rung for `throughput`: dash.js's safe average, bit/s. */
  protected abstract choose(ladder: Ladder, throughput: number): { bitrate: number; cause: Decision['cause'] }

  protected onMedia(event: DataObjectEvent, track: string): void {
    const sample = this.#group.add(event, track)
    if (!sample) return

    this.#ewma.add(sample.bps, sample.ms)
    const ladder = this.ladder()
    const throughput = this.#ewma.safe
    if (!ladder || Number.isNaN(throughput)) return

    const current = ladder.playing.bitrate
    const { bitrate, cause } = this.choose(ladder, throughput)
    if (bitrate > current) this.up(ladder, bitrate, cause, now())
    if (bitrate < current) this.down(ladder, bitrate, cause, now())
  }
}

/** dash.js's low-latency default: the throughput rule, capped by the switch history rule. */
export class ThroughputRuleController extends DashRuleController {
  readonly #history = new SwitchHistory()

  protected choose(ladder: Ladder, throughput: number): { bitrate: number; cause: Decision['cause'] } {
    const bitrates = ladder.renditions.map((r) => r.bitrate)
    const wanted = optimalFor(bitrates, throughput)
    const cap = this.#history.cap(bitrates)
    // The rules' lowest request wins, as `getMinSwitchRequest`
    const bitrate = cap !== undefined && cap < wanted ? cap : wanted
    this.#history.push(ladder.playing.bitrate, bitrate)
    return { bitrate, cause: bitrate === wanted ? 'throughput' : 'history' }
  }
}

type Neuron = {
  bitrate: number
  state: { throughput: number; latency: number; rebuffer: number; switch: number }
}

/** `LoLpQoEEvaluator.calculateSingleUseQoe`, as dash.js calls it: the bitrate in bit/s. */
function singleUseQoe(bitrate: number, rebuffer: number, latency: number, minKbps: number, maxKbps: number): number {
  const latencyPenalty = latency <= 1.1 ? minKbps * 0.05 : maxKbps * 0.1
  // Playback speed stays 1, so its penalty is 0
  return SEGMENT_SECONDS * bitrate - maxKbps * rebuffer - latencyPenalty * latency
}

/** `LoLpWeightSelector`'s weight vectors: every choice of [0.2 … 1] for the four weights. */
const WEIGHT_OPTIONS: number[][] = (() => {
  const values = [0.2, 0.4, 0.6, 0.8, 1]
  let options: number[][] = [[]]
  for (let i = 0; i < 4; i++) options = options.flatMap((o) => values.map((v) => [...o, v]))
  return options
})()

function nextBuffer(buffer: number, downloadTime: number): number {
  return downloadTime > SEGMENT_SECONDS ? buffer - SEGMENT_SECONDS : buffer + SEGMENT_SECONDS - downloadTime
}

function distance(a: readonly number[], b: readonly number[], weights: readonly number[]): number {
  const sum = a.reduce((total, x, i) => total + weights[i]! * (x - b[i]!) ** 2, 0)
  return Math.sign(sum || 1) * Math.sqrt(Math.abs(sum))
}

function stateOf(n: Neuron): number[] {
  return [n.state.throughput, n.state.latency, n.state.rebuffer, n.state.switch]
}

/** LoL+'s self-organizing map (`LearningAbrController`) with dynamic weights (`LoLpWeightSelector`). */
export class Lolp {
  readonly #random: () => number
  #neurons: Neuron[] = []
  #norm = 1
  #minBitrate = 0
  #weights: number[] | undefined
  #previousLatency = 0

  constructor(ladder: readonly number[], random: () => number = Math.random) {
    this.#random = random
    this.#norm = Math.sqrt(ladder.reduce((sum, b) => sum + b * b, 0))
    this.#minBitrate = Math.min(...ladder)
    this.#neurons = ladder.map((bitrate) => ({
      bitrate,
      state: { throughput: bitrate / this.#norm, latency: 0, rebuffer: 0, switch: 0 },
    }))
    // dash.js starts the weights at the last of its k-means++ centres
    this.#weights = this.#centres().at(-1)
  }

  /** `getNextQuality`: the bitrate to play next. Throughput in bit/s, latency and buffer in s. */
  next(throughput: number, latency: number, buffer: number, current: number): number {
    let throughputNormalized = throughput / this.#norm
    if (throughputNormalized > 1) throughputNormalized = Math.max(...this.#neurons.map((n) => n.state.throughput))
    const latencyNormalized = latency / 100

    const currentNeuron = this.#neurons.find((n) => n.bitrate === current)!
    const downloadTime = (currentNeuron.bitrate * SEGMENT_SECONDS) / throughput
    const rebuffer = Math.max(0, downloadTime - buffer)
    if (buffer - downloadTime < LOLP_BUFFER_MIN) return this.#downShift(currentNeuron, throughput)

    const weights = this.#findWeights(latency, buffer, throughput) ?? this.#weights!
    this.#weights = weights

    let winner = this.#neurons[0]!
    let minDistance = Infinity
    for (const neuron of this.#neurons) {
      const distanceWeights = [...weights]
      const isBufferLow = nextBuffer(buffer, (neuron.bitrate * SEGMENT_SECONDS) / throughput) < LOLP_BUFFER_MIN
      // 10 kbit/s of headroom over the rendition, else pushed away
      if ((neuron.bitrate > throughput - 10_000 || isBufferLow) && neuron.bitrate !== this.#minBitrate) {
        distanceWeights[0] = 100
      }
      const d = distance(stateOf(neuron), [throughputNormalized, 0, 0, 0], distanceWeights)
      if (d < minDistance) {
        minDistance = d
        winner = neuron
      }
    }

    const bitrateSwitch = Math.abs(currentNeuron.bitrate - winner.bitrate) / this.#norm
    this.#update(currentNeuron, [throughputNormalized, latencyNormalized, rebuffer, bitrateSwitch])
    this.#update(winner, [throughputNormalized, 0, 0, bitrateSwitch])
    return winner.bitrate
  }

  #downShift(current: Neuron, throughput: number): number {
    const lower = this.#neurons.filter((n) => n.bitrate < current.bitrate && throughput > n.bitrate)
    return lower.length > 0 ? Math.max(...lower.map((n) => n.bitrate)) : current.bitrate
  }

  /** `findWeightVector`: the weights whose best neuron gives the most QoE within the constraints. */
  #findWeights(latency: number, buffer: number, throughput: number): number[] | undefined {
    const minKbps = this.#minBitrate / 1000
    const maxKbps = Math.max(...this.#neurons.map((n) => n.bitrate)) / 1000
    const deltaLatency = Math.abs(latency - this.#previousLatency)
    this.#previousLatency = latency

    let best: number[] | undefined
    let maxQoe = -Infinity
    for (const neuron of this.#neurons) {
      const downloadTime = (neuron.bitrate * SEGMENT_SECONDS) / throughput
      const next = nextBuffer(buffer, downloadTime)
      const rebuffer = Math.max(0.00001, downloadTime - next)
      const ok = latency <= LOLP_TARGET_LATENCY + deltaLatency && next >= LOLP_BUFFER_MIN
      if (!ok) continue

      for (const w of WEIGHT_OPTIONS) {
        const qoe = singleUseQoe(neuron.bitrate, rebuffer / w[2]!, neuron.state.latency / w[1]!, minKbps, maxKbps)
        if (qoe > maxQoe) {
          maxQoe = qoe
          best = w
        }
      }
    }
    return best
  }

  #update(winner: Neuron, x: readonly number[]): void {
    for (const neuron of this.#neurons) {
      const d = distance(stateOf(neuron), stateOf(winner), [1, 1, 1, 1])
      const neighbourhood = Math.exp(-(d ** 2) / (2 * 0.1 ** 2))
      const s = neuron.state
      s.throughput += (x[0]! - s.throughput) * 0.01 * neighbourhood
      s.latency += (x[1]! - s.latency) * 0.01 * neighbourhood
      s.rebuffer += (x[2]! - s.rebuffer) * 0.01 * neighbourhood
      s.switch += (x[3]! - s.switch) * 0.01 * neighbourhood
    }
  }

  /** `_getInitialKmeansPlusPlusCenters` over random points, sorted from the least similar. */
  #centres(): number[][] {
    const maxThroughput = Math.max(...this.#neurons.map((n) => n.state.throughput))
    const points = Array.from({ length: this.#neurons.length ** 2 }, () => [
      this.#random() * maxThroughput,
      this.#random(),
      this.#random(),
      this.#random(),
    ])
    const ones = [1, 1, 1, 1]
    const centres = [points[0]!]
    while (centres.length < this.#neurons.length) {
      let farthest = points[0]!
      let maxDistance = -Infinity
      for (const p of points) {
        const nearest = Math.min(...centres.map((c) => distance(p, c, ones)))
        if (nearest > maxDistance) {
          maxDistance = nearest
          farthest = p
        }
      }
      centres.push(farthest)
    }

    const spread = centres.map((c, i) => centres.reduce((sum, o, j) => (i === j ? sum : sum + distance(c, o, ones)), 0))
    const first = centres.splice(spread.indexOf(Math.max(...spread)), 1)[0]!
    const sorted = [first]
    while (centres.length > 0) {
      const gaps = centres.map((c) => distance(first, c, ones))
      sorted.push(centres.splice(gaps.indexOf(Math.min(...gaps)), 1)[0]!)
    }
    return sorted
  }
}

/** LoL+, standalone as dash.js's low-latency samples run it, on the same throughput as dash.js. */
export class LolpController extends DashRuleController {
  #lolp: { ladder: string; map: Lolp } | undefined
  /** The latest live object's one-way delay, s: arrival minus the publisher's stamp. */
  #delay = 0

  protected onMedia(event: DataObjectEvent, track: string): void {
    if (event.locTimestamp !== undefined) {
      this.#delay = (performance.timeOrigin + event.at) / 1000 - Number(event.locTimestamp) / 1e6
    }
    super.onMedia(event, track)
  }

  protected choose(ladder: Ladder, throughput: number): { bitrate: number; cause: Decision['cause'] } {
    const bitrates = ladder.renditions.map((r) => r.bitrate)
    // dash.js builds the map once per set of renditions; a new set starts a new map
    const key = bitrates.join(',')
    if (this.#lolp?.ladder !== key) this.#lolp = { ladder: key, map: new Lolp(bitrates) }

    const buffer = this.forwardBuffer()
    // The live latency: how long ago the frame now playing was captured
    const latency = this.#delay + buffer
    return { bitrate: this.#lolp.map.next(throughput, latency, buffer, ladder.playing.bitrate), cause: 'lolp' }
  }
}

export const throughputAbr = definePlugin({
  name: 'dash-throughput',
  priority: 0,
  init: ({ mode = 'none', onDecision }: DashConfig = {}) => new ThroughputRuleController(mode, onDecision),
  features: (controller) => [{ type: 'abr-controller', item: controller }],
})

export const lolp = definePlugin({
  name: 'dash-lolp',
  priority: 0,
  init: ({ mode = 'none', onDecision }: DashConfig = {}) => new LolpController(mode, onDecision),
  features: (controller) => [{ type: 'abr-controller', item: controller }],
})
