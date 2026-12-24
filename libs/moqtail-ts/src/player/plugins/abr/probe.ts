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
 * Live delivery is paced by the publisher, so it never shows capacity above the current bitrate.
 * A `'fetch'` probe FETCHes objects that already arrived, which the relay sends as fast as the link
 * allows below live priority, and measures everything that arrives meanwhile. A `'track'` probe
 * subscribes to a paced probe track the relay generates, at the rate the next rendition adds, and
 * passes when nearly all of that rate arrives.
 */

import type { MOQtailClient } from '@/client/client'
import { GroupOrder, LocationFilterType } from '@/model/constants'
import { FullTrackName } from '@/model/data/full_track_name'
import { locationFilter } from '@/model/parameters'
import { CONFIRMING, UP_EVIDENCE, UP_MARGIN, type Observation } from './features'

/** @public How a probe asks for data: FETCHes of cached objects, or a probe track the relay paces. */
export type ProbeBackend = 'fetch' | 'track'

/** An object that arrived whole. */
export interface KnownObject {
  id: bigint
  bytes: number
}

/** A group of a track whose objects all arrived: the next group of the track had started. */
export interface KnownGroup {
  track: string
  group: bigint
  objects: readonly KnownObject[]
}

interface ObjectLocation {
  group: bigint
  object: bigint
}

/** One FETCH of a probe: `start` to `end` inclusive. */
interface ProbeRange {
  start: ObjectLocation
  end: ObjectLocation
  objects: number
  bytes: number
}

/** An object received, `at` in seconds. */
export interface Arrival {
  at: number
  bytes: number
  /** When the relay sent it, wall-clock seconds: a track probe's objects carry it. */
  sent?: number
}

/** What a track probe showed: room for its rate, none, or too much jitter to tell. */
export type ProbeVerdict = 'pass' | 'fail' | 'unsure'

/** The track a probe FETCHes from. */
export interface ProbeTarget {
  name: string
  fullTrackName: FullTrackName
}

/** A probe carries the difference to the next bitrate for this many seconds. */
const PROBE_SECONDS = 1
/** Seconds a probe may take; what arrived by then is measured, the rest is cancelled. */
const PROBE_TIMEOUT = 2
/** Seconds of a probe's round trip before its data can arrive. */
const PROBE_ALLOWANCE = 0.25
/** Below this share of the pace that would show room, a probe can no longer show it, so it ends early. */
const PROBE_BEHIND = 0.5
/** Below live media's 128: the relay sends a probe only when live leaves the link idle. */
const PROBE_PRIORITY = 200
/** The relay's probe tracks, which it generates for the session that asks. */
const PROBE_NAMESPACE = '.session/.probe'
/** The lowest: a track probe takes only what live media leaves over. */
const TRACK_PROBE_PRIORITY = 255
/** A track probe passes when this share of its rate arrives: WebRTC's rule for paced probes. */
const UNSATURATED = 0.95
/** Below this share of a track probe's bytes, the link cut it short, and its arrivals can't be timed. */
const PROBE_DELIVERED = 0.9
/** A track probe the relay ended has delivered all it will once nothing arrived for this many seconds. */
const PROBE_QUIET = 0.5
/** Standard errors by which a track probe's delay trend must clear its limit to decide. */
const TREND_CONFIDENCE = 2
/**
 * Track probes in a row that must pass to go up. Each verdict is already a test with confidence, so
 * fewer are needed than FETCH's `CONFIRMING`; one alone still passed on a link without room in 8 of 600
 * sessions, all with loss or a competing flow.
 */
const TRACK_CONFIRMING = 2

/** Bytes a probe for `next` needs on top of live delivery at `current`, both in bits per second. */
export function probeBytes(current: number, next: number): number {
  return Math.floor(((next - current) / 8) * PROBE_SECONDS)
}

/**
 * The rate of a track probe for `next` on top of `current`, in bits per second: up to the link
 * a FETCH estimate must show for `next`, `UP_MARGIN` above it, so a pass means the same.
 */
export function trackProbeRate(current: number, next: number): number {
  return Math.ceil(next / UP_MARGIN) - current
}

/**
 * Whether a track probe sent at `rate` bits per second arrived at nearly that rate. Most of its
 * bytes must arrive: a probe the link cut short arrives in one burst that reads as fast.
 */
export function trackProbePassed(probe: readonly Arrival[], rate: number): boolean {
  if (probe.length < 2) return false

  const total = probe.reduce((sum, arrival) => sum + arrival.bytes, 0)
  if (total * 8 < PROBE_DELIVERED * rate * PROBE_SECONDS) return false

  // The first object marks when receiving began, so its bytes arrived before the interval
  const first = probe[0]!
  const last = probe[probe.length - 1]!
  const seconds = last.at - first.at

  return seconds > 0 && ((total - first.bytes) * 8) / seconds >= UNSATURATED * rate
}

/**
 * Whether a track probe sent at `rate` bits per second showed room for that rate, judged by the
 * trend of its objects' one-way delay. Over a link with room the delay stays flat; over one
 * without, it grows by the shortfall: 1 / (arrival rate over sending rate) - 1 per second. A line
 * through every object averages out jitter, and its scatter tells how much there was, so a probe
 * decides only when the trend clears the 0.95 limit by `TREND_CONFIDENCE` standard errors. Objects
 * without a send time fall back to `trackProbePassed`.
 */
export function trackProbeVerdict(probe: readonly Arrival[], rate: number): ProbeVerdict {
  const total = probe.reduce((sum, arrival) => sum + arrival.bytes, 0)
  if (total * 8 < PROBE_DELIVERED * rate * PROBE_SECONDS) return 'fail'

  const stamped = probe.every((arrival) => arrival.sent !== undefined)
  if (!stamped || probe.length < 3) return trackProbePassed(probe, rate) ? 'pass' : 'fail'

  const trend = delayTrend(probe)
  if (trend === undefined) return 'unsure'

  const limit = 1 / UNSATURATED - 1
  if (trend.slope + TREND_CONFIDENCE * trend.error <= limit) return 'pass'
  if (trend.slope - TREND_CONFIDENCE * trend.error > limit) return 'fail'
  return 'unsure'
}

/**
 * The FETCHes that carry closest to `targetBytes`. The known groups are walked oldest first as one
 * run, and the run stops at the object whose total lands closest to the target, at least one
 * object. A target beyond the whole run repeats it: the relay still has those objects cached.
 */
export function planProbe(groups: readonly KnownGroup[], targetBytes: number): ProbeRange[] {
  const objects = groups.flatMap(({ group, objects }) => objects.map(({ id, bytes }) => ({ group, id, bytes })))
  const total = objects.reduce((sum, { bytes }) => sum + bytes, 0)
  if (objects.length === 0 || total <= 0 || targetBytes <= 0) return []

  const prefix = (count: number, bytes: number): ProbeRange => ({
    start: { group: objects[0]!.group, object: objects[0]!.id },
    end: { group: objects[count - 1]!.group, object: objects[count - 1]!.id },
    objects: count,
    bytes,
  })

  const plan = Array.from({ length: Math.floor(targetBytes / total) }, () => prefix(objects.length, total))
  const rest = targetBytes - total * plan.length

  let count = 0
  let bytes = 0
  while (count < objects.length && bytes + objects[count]!.bytes < rest) bytes += objects[count++]!.bytes
  // The object that crosses the target goes in when that lands closer
  if (count < objects.length && bytes + objects[count]!.bytes - rest <= rest - bytes) bytes += objects[count++]!.bytes
  if (count === 0 && plan.length === 0) bytes += objects[count++]!.bytes
  if (count > 0) plan.push(prefix(count, bytes))

  return plan
}

/**
 * Link capacity a probe saw, in bytes per second: every byte that arrived from the request to the
 * last probe object, the probe's and `others`', over that time. Timing from the request, not the
 * first object, keeps bursts out: loss recovery releases held stream data at once, which squeezes
 * arrivals together. It costs about one RTT of underestimate.
 */
export function probeEstimate(probe: readonly Arrival[], others: readonly Arrival[], requestedAt: number): number {
  if (probe.length === 0) return 0

  const last = probe.reduce((latest, { at }) => Math.max(latest, at), -Infinity)
  const within = others.filter(({ at }) => at > requestedAt && at <= last)

  const bytes = [...probe, ...within].reduce((sum, arrival) => sum + arrival.bytes, 0)
  return bytes / Math.max(last - requestedAt, 1e-3)
}

interface InFlight {
  client: MOQtailClient
  track: string
  requestedAt: number
  /** Request ids, once FETCH_OK names them, for cancelling. */
  requestIds: Set<bigint>
  fetches: number
  /** Aborts reading the FETCH streams, which stops their data at the client. */
  abort: AbortController
  arrivals: Arrival[]
  expectedObjects: number
  expectedBytes: number
  /** A track probe's rate in bits per second; undefined for a FETCH probe. */
  rate?: number
  /** A track probe's SUBSCRIBE, once accepted, for unsubscribing. */
  subscription?: bigint
  /** The relay ended the track probe, or refused it. */
  ended: boolean
  /** Seconds the relay asked to wait before probing again, when it refused the track probe. */
  retryAfter?: number
  /** When the wait the relay asked for is over, from the first settle after the refusal. */
  retryAt?: number
}

interface Estimate {
  bytesPerSecond: number
  /** Seconds it has aged while the controller was free to act on it. */
  age: number
}

/** Runs one probe at a time and keeps what the last few probes found. */
export class Prober {
  readonly #confirming: number
  #inFlight: InFlight | undefined
  /** The track the last track probe subscribed to, whose late objects are still the probe's. */
  #probeTrack: string | undefined
  #estimates: Estimate[] = []
  /** When the last probe ended with an estimate; unlike `#endedAt`, forgotten with the estimates. */
  #estimatedAt: number | undefined
  #failures = 0
  #endedAt: number | undefined

  constructor(backend: ProbeBackend = 'fetch') {
    this.#confirming = backend === 'track' ? TRACK_CONFIRMING : CONFIRMING
  }

  get probing(): boolean {
    return this.#inFlight !== undefined
  }

  /** The median of the recent estimates in bytes per second, if not forgotten. */
  get estimate(): number | undefined {
    return this.#estimates.length > 0 ? median(this.#estimates.map((e) => e.bytesPerSecond)) : undefined
  }

  start(client: MOQtailClient, target: ProbeTarget, ranges: readonly ProbeRange[], now: number): void {
    const inFlight: InFlight = {
      client,
      track: target.name,
      requestedAt: now,
      requestIds: new Set(),
      fetches: ranges.length,
      abort: new AbortController(),
      arrivals: [],
      expectedObjects: ranges.reduce((sum, range) => sum + range.objects, 0),
      expectedBytes: ranges.reduce((sum, range) => sum + range.bytes, 0),
      ended: false,
    }
    this.#inFlight = inFlight
    for (const range of ranges) void this.#fetch(inFlight, target.fullTrackName, range)
  }

  /** Starts a track probe for room for `next` on top of `current`, both in bits per second. */
  startTrack(client: MOQtailClient, current: number, next: number, now: number): void {
    const rate = trackProbeRate(current, next)
    // g1: each object on its own stream, so a lost packet holds up only its own object
    const track = `d${PROBE_SECONDS * 1000}-r${rate}-g1`
    const inFlight: InFlight = {
      client,
      track,
      requestedAt: now,
      requestIds: new Set(),
      // Its objects come on subgroup streams, which carry no request id: they are matched by track
      fetches: 1,
      abort: new AbortController(),
      arrivals: [],
      expectedObjects: Infinity,
      expectedBytes: (rate / 8) * PROBE_SECONDS,
      rate,
      ended: false,
    }
    this.#inFlight = inFlight
    this.#probeTrack = track
    void this.#subscribe(inFlight)
  }

  /** Whether `track` is a track probe's, so its objects are not media. */
  carries(track: string | undefined): boolean {
    return track !== undefined && track === this.#probeTrack
  }

  /**
   * Counts an object of a fetch stream: by request id, and by track until every FETCH_OK named its
   * request, since on a congested link FETCH_OK can come after the objects. Fill FETCHes of the same
   * track are not the probe's.
   */
  received(track: string | undefined, requestId: bigint | undefined, arrival: Arrival): void {
    const inFlight = this.#inFlight
    if (!inFlight) return

    const ours = requestId !== undefined && inFlight.requestIds.has(requestId)
    const unnamed = inFlight.requestIds.size < inFlight.fetches && track !== undefined && track === inFlight.track

    if (ours || unnamed) inFlight.arrivals.push(arrival)
  }

  /**
   * Ends the probe in flight once its objects all arrived, it fell behind its pace, or it timed out,
   * and returns its estimate. `others` are the live objects received meanwhile; `nextBitrate` is the
   * one probed for, undefined at the top of the ladder.
   */
  settle(now: number, others: readonly Arrival[], nextBitrate: number | undefined): number | undefined {
    const inFlight = this.#inFlight
    if (!inFlight) return undefined

    const { rate } = inFlight
    if (rate !== undefined) return this.#settleTrack(inFlight, rate, now, others, nextBitrate)

    const deadline = inFlight.requestedAt + PROBE_TIMEOUT
    const arrivals = inFlight.arrivals.filter(({ at }) => at <= deadline)
    const complete = arrivals.length >= inFlight.expectedObjects
    if (!complete && !behindPace(inFlight, arrivals, now) && now < deadline) return undefined

    this.cancel()

    const bytesPerSecond = probeEstimate(arrivals, others, inFlight.requestedAt)
    const room = nextBitrate === undefined || bytesPerSecond * 8 >= nextBitrate
    this.#record(bytesPerSecond, room, now)

    return bytesPerSecond
  }

  /** Drops estimates the link has since contradicted. The failures, and so the backoff, stay. */
  forgetEstimates(): void {
    this.#estimates = []
    this.#estimatedAt = undefined
  }

  /** Ages the estimates as evidence; the controller skips it while a switch settles. */
  age(seconds: number): void {
    for (const estimate of this.#estimates) estimate.age += seconds
  }

  /** A move down: the link dropped, so probing again waits, without escalating the backoff. */
  steppedDown(now: number): void {
    this.#failures = Math.max(this.#failures, 1)
    this.#endedAt = now
  }

  /** A move up the ladder: what failed below says nothing about the next rendition. */
  forgetFailures(): void {
    this.#failures = 0
  }

  /**
   * Cancels the probe in flight: the relay stops serving its FETCHes or its track, and the client
   * stops reading their streams, so data already on its way stops too.
   */
  cancel(): void {
    const inFlight = this.#inFlight
    if (!inFlight) return

    this.#inFlight = undefined
    inFlight.abort.abort()

    // The session may be gone, with the request
    for (const id of inFlight.requestIds) {
      Promise.resolve(inFlight.client.fetchCancel(id)).catch(() => {})
    }
    if (inFlight.subscription !== undefined && !inFlight.ended) {
      Promise.resolve(inFlight.client.unsubscribe(inFlight.subscription)).catch(() => {})
    }
  }

  observe(
    now: number,
  ): Pick<Observation, 'probeEstimate' | 'probeAge' | 'evidence' | 'probing' | 'probeFailures' | 'sinceProbe'> {
    const fresh = this.#estimates.filter(({ age }) => age < UP_EVIDENCE).map((e) => e.bytesPerSecond)
    return {
      probeEstimate: this.estimate ?? null,
      probeAge: this.#estimatedAt === undefined ? null : now - this.#estimatedAt,
      evidence: fresh.length === this.#confirming ? lowerMedian(fresh) : null,
      probing: this.probing,
      probeFailures: this.#failures,
      sinceProbe: this.#endedAt === undefined ? null : now - this.#endedAt,
    }
  }

  /**
   * Ends a track probe once the relay ended it and its objects stopped, or it timed out. A pass
   * is reported as just enough room for `nextBitrate`; a probe sized for that rendition says
   * nothing about a higher one. A fail is reported as what arrived, like a FETCH probe. An unsure
   * probe reports nothing and leaves the backoff alone, so the next probe may follow at once.
   */
  #settleTrack(
    inFlight: InFlight,
    rate: number,
    now: number,
    others: readonly Arrival[],
    nextBitrate: number | undefined,
  ): number | undefined {
    // A refusal says nothing about the link: the probe stays in flight until the relay takes another
    if (inFlight.retryAfter !== undefined) {
      inFlight.retryAt ??= now + inFlight.retryAfter
      if (now < inFlight.retryAt) return undefined

      this.cancel()
      return undefined
    }

    const deadline = inFlight.requestedAt + PROBE_SECONDS + PROBE_TIMEOUT
    const lastAt = inFlight.arrivals.at(-1)?.at ?? inFlight.requestedAt
    const over = inFlight.ended && now - lastAt >= PROBE_QUIET
    if (!over && now < deadline) return undefined

    this.cancel()

    const arrivals = inFlight.arrivals.filter(({ at }) => at <= deadline)
    const verdict = nextBitrate === undefined ? 'fail' : trackProbeVerdict(arrivals, rate)
    if (verdict === 'unsure') {
      this.#endedAt = now
      return undefined
    }

    const passed = nextBitrate !== undefined && verdict === 'pass'
    // Rounded up: the up rule multiplies by UP_MARGIN again, and exact division lands a hair under the bitrate
    const bytesPerSecond = passed
      ? Math.ceil(nextBitrate / 8 / UP_MARGIN)
      : probeEstimate(arrivals, others, inFlight.requestedAt)
    this.#record(bytesPerSecond, passed, now)

    return bytesPerSecond
  }

  #record(bytesPerSecond: number, room: boolean, now: number): void {
    this.#failures = room ? 0 : this.#failures + 1
    this.#estimates = [...this.#estimates, { bytesPerSecond, age: 0 }].slice(-this.#confirming)
    this.#estimatedAt = now
    this.#endedAt = now
  }

  async #fetch(inFlight: InFlight, fullTrackName: FullTrackName, { start, end }: ProbeRange): Promise<void> {
    const filter = locationFilter(LocationFilterType.AbsoluteRange, start.group, start.object, end.group, end.object)

    try {
      const result = await inFlight.client.fetch({
        priority: PROBE_PRIORITY,
        groupOrder: GroupOrder.Ascending,
        fullTrackName,
        locationFilter: filter,
      })

      // A refused FETCH leaves the probe to time out with what else arrived
      if (!('stream' in result)) return
      if (this.#inFlight !== inFlight) {
        // The probe ended before this FETCH was accepted, so its cancel missed it
        result.stream.cancel().catch(() => {})
        Promise.resolve(inFlight.client.fetchCancel(result.requestId)).catch(() => {})
        return
      }

      inFlight.requestIds.add(result.requestId)
      // Arrivals are counted from the client's data events, so the objects themselves are dropped
      await result.stream.pipeTo(new WritableStream(), { signal: inFlight.abort.signal })
    } catch {
      // A cancelled probe errors its stream
    }
  }

  async #subscribe(inFlight: InFlight): Promise<void> {
    try {
      const result = await inFlight.client.subscribe({
        fullTrackName: FullTrackName.tryNew(PROBE_NAMESPACE, inFlight.track),
        priority: TRACK_PROBE_PRIORITY,
        groupOrder: GroupOrder.Ascending,
        forward: true,
      })

      // A refusal to retry later waits that out; one never to retry counts as a failed probe
      if (!('stream' in result)) {
        if (result.retryInterval > 0n) inFlight.retryAfter = Number(result.retryInterval - 1n) / 1000
        inFlight.ended = true
        return
      }
      if (this.#inFlight !== inFlight) {
        // The probe ended before the SUBSCRIBE was accepted, so its cancel missed it
        result.stream.cancel().catch(() => {})
        Promise.resolve(inFlight.client.unsubscribe(result.requestId)).catch(() => {})
        return
      }

      inFlight.subscription = result.requestId
      void result.done.then(() => {
        inFlight.ended = true
      })
      // Arrivals are counted from the client's data events, so the objects themselves are dropped
      await result.stream.pipeTo(new WritableStream(), { signal: inFlight.abort.signal })
    } catch {
      // A cancelled probe errors its stream, and a closed session its SUBSCRIBE
      inFlight.ended = true
    }
  }
}

/** Under `PROBE_BEHIND` of the pace that would show room, once the round trip is allowed for. */
function behindPace(inFlight: InFlight, arrivals: readonly Arrival[], now: number): boolean {
  const elapsed = now - inFlight.requestedAt - PROBE_ALLOWANCE
  const delivered = arrivals.reduce((sum, { bytes }) => sum + bytes, 0)
  return elapsed > 0 && delivered < ((PROBE_BEHIND * inFlight.expectedBytes) / PROBE_SECONDS) * elapsed
}

function median(values: readonly number[]): number {
  const ordered = [...values].sort((a, b) => a - b)
  const middle = Math.floor(ordered.length / 2)
  return ordered.length % 2 === 1 ? ordered[middle]! : (ordered[middle - 1]! + ordered[middle]!) / 2
}

/** The median, or the lower of the middle two: of two estimates, both must show room. */
function lowerMedian(values: readonly number[]): number {
  const ordered = [...values].sort((a, b) => a - b)
  return ordered[Math.ceil(ordered.length / 2) - 1]!
}

/** The least-squares slope of one-way delay over send time, and its standard error. */
function delayTrend(probe: readonly Arrival[]): { slope: number; error: number } | undefined {
  // The two clocks differ by a constant, which the slope doesn't see
  const xs = probe.map((arrival) => arrival.sent!)
  const ys = probe.map((arrival) => arrival.at - arrival.sent!)
  const n = probe.length
  const meanX = xs.reduce((sum, x) => sum + x, 0) / n
  const meanY = ys.reduce((sum, y) => sum + y, 0) / n

  const sxx = xs.reduce((sum, x) => sum + (x - meanX) ** 2, 0)
  if (sxx === 0) return undefined

  const slope = xs.reduce((sum, x, i) => sum + (x - meanX) * (ys[i]! - meanY), 0) / sxx
  const residuals = xs.reduce((sum, x, i) => sum + (ys[i]! - meanY - slope * (x - meanX)) ** 2, 0)
  return { slope, error: Math.sqrt(residuals / (n - 2) / sxx) }
}

if (import.meta.vitest) {
  const { describe, test, expect, vi } = import.meta.vitest

  /** Groups with object ids 0, 1, … and the given sizes. */
  const known = (...groups: [number, ...number[]][]): KnownGroup[] =>
    groups.map(([group, ...sizes]) => ({
      track: 'v',
      group: BigInt(group),
      objects: sizes.map((bytes, id) => ({ id: BigInt(id), bytes })),
    }))

  const summary = (plan: ProbeRange[]) =>
    plan.map((r) => `${r.start.group}.${r.start.object}-${r.end.group}.${r.end.object} ${r.objects}/${r.bytes}`)

  describe('planProbe', () => {
    const groups = known([7, 100, 10, 10], [8, 100, 10, 10])

    test('stops at the object that lands closest to the target, at least one', () => {
      expect(summary(planProbe(groups, 114))).toEqual(['7.0-7.1 2/110'])
      expect(summary(planProbe(groups, 116))).toEqual(['7.0-7.2 3/120'])
      expect(summary(planProbe(groups, 20))).toEqual(['7.0-7.0 1/100'])
    })

    test('repeats the whole run for a target beyond it', () => {
      expect(summary(planProbe(groups, 300))).toEqual(['7.0-8.2 6/240', '7.0-7.0 1/100'])
      expect(summary(planProbe(groups, 250))).toEqual(['7.0-8.2 6/240'])
    })

    test('plans nothing without objects or a target', () => {
      expect(planProbe([], 100)).toEqual([])
      expect(planProbe(groups, 0)).toEqual([])
    })
  })

  test('probeEstimate counts every byte from the request to the last probe object', () => {
    const probe = [
      { at: 0.1, bytes: 1000 },
      { at: 0.5, bytes: 1000 },
    ]

    const live = [
      { at: -0.1, bytes: 500 }, // before the request
      { at: 0.3, bytes: 500 },
      { at: 0.6, bytes: 500 }, // after the last probe object
    ]

    expect(probeEstimate(probe, live, 0)).toBe(2500 / 0.5)
    expect(probeEstimate([], live, 0)).toBe(0)
  })

  test('trackProbeRate fills the link up to UP_MARGIN above the next bitrate', () => {
    expect(trackProbeRate(1_000_000, 2_000_000)).toBe(1_222_223)
    expect(trackProbeRate(4_000_000, 8_000_000)).toBe(4_888_889)
  })

  test('trackProbePassed needs nearly the whole rate and most of the bytes to arrive', () => {
    // 10 objects of 1000 bytes, 0.1 s apart: 9000 bytes over 0.9 s after the first, 80 kbps
    const paced = (gap: number) => Array.from({ length: 10 }, (_, i) => ({ at: i * gap, bytes: 1000 }))

    expect(trackProbePassed(paced(0.1), 80_000)).toBe(true)
    expect(trackProbePassed(paced(0.1), 84_000)).toBe(true) // 0.952 of it
    expect(trackProbePassed(paced(0.11), 80_000)).toBe(false) // 0.91 of it
    // Cut short: 4 of 10 objects arrived, quickly
    expect(trackProbePassed(paced(0.01).slice(0, 4), 80_000)).toBe(false)
    expect(trackProbePassed(paced(0.1).slice(0, 1), 80_000)).toBe(false)
  })

  test('trackProbeVerdict judges the delay trend, and stays unsure in heavy jitter', () => {
    // 50 objects of 2000 bytes sent 20 ms apart: 800 kbps
    const rate = 800_000
    const probe = (delay: (i: number) => number) =>
      Array.from({ length: 50 }, (_, i) => ({ sent: 1000 + i * 0.02, at: i * 0.02 + delay(i), bytes: 2000 }))
    // Fixed scatter instead of random: alternating ±`ms` of extra delay
    const jitter = (ms: number) => (i: number) => (i % 2 === 0 ? ms : -ms) / 1000

    expect(trackProbeVerdict(probe(jitter(5)), rate)).toBe('pass')
    // Arriving at 0.8 of the sending rate: the delay grows 0.25 s per second
    expect(
      trackProbeVerdict(
        probe((i) => i * 0.02 * 0.25),
        rate,
      ),
    ).toBe('fail')
    // Arriving at 0.96 of it: 0.0417 s per second, under the 0.0526 limit, but 30 ms of scatter hides that
    expect(
      trackProbeVerdict(
        probe((i) => i * 0.02 * 0.0417 + jitter(30)(i)),
        rate,
      ),
    ).toBe('unsure')
    // Cut short: 20 of 50 objects
    expect(trackProbeVerdict(probe(jitter(5)).slice(0, 20), rate)).toBe('fail')
    // Without send times, the rate rule
    expect(
      trackProbeVerdict(
        probe(jitter(0)).map(({ at, bytes }) => ({ at, bytes })),
        rate,
      ),
    ).toBe('pass')
  })

  describe('Prober', () => {
    const fakeClient = () => {
      let requestId = 0n
      return {
        fetch: vi.fn(async () => ({ requestId: ++requestId, stream: new ReadableStream({ start: (c) => c.close() }) })),
        fetchCancel: vi.fn(async () => {}),
      }
    }

    const target = { name: 'v', fullTrackName: {} as FullTrackName }
    const plan = planProbe(known([1, 1000, 1000]), 2000)

    test('settles once every planned object arrived, and counts probes that found no room', async () => {
      const client = fakeClient()
      const prober = new Prober()

      prober.start(client as unknown as MOQtailClient, target, plan, 10)
      await vi.waitFor(() => expect(client.fetch).toHaveBeenCalledTimes(1))

      prober.received('v', 1n, { at: 10.1, bytes: 1000 })
      expect(prober.settle(10.1, [], 1e6)).toBeUndefined()

      prober.received('other', undefined, { at: 10.15, bytes: 1000 })
      prober.received('v', 1n, { at: 10.2, bytes: 1000 })
      expect(prober.settle(10.2, [], 1e6)).toBeCloseTo(10_000)

      expect(prober.observe(11)).toMatchObject({
        probeEstimate: expect.closeTo(10_000),
        probing: false,
        probeFailures: 1,
        sinceProbe: expect.closeTo(0.8),
      })
    })

    test('ends early once it falls behind the pace that would show room, then cancels', async () => {
      const client = fakeClient()
      const prober = new Prober()
      prober.start(client as unknown as MOQtailClient, target, plan, 0)
      await vi.waitFor(() => expect(client.fetch).toHaveBeenCalled())
      await Promise.resolve()

      expect(prober.settle(0.2, [], 1e6)).toBeUndefined() // within the round trip's allowance
      expect(prober.settle(0.5, [], 1e6)).toBe(0) // nothing yet, half of its pace was due
      expect(client.fetchCancel).toHaveBeenCalledWith(1n)

      prober.forgetEstimates()
      expect(prober.observe(3)).toMatchObject({ probeEstimate: null, probeAge: null, probeFailures: 1 })

      prober.forgetFailures()
      expect(prober.observe(3).probeFailures).toBe(0)
    })

    test('confirms room only with three fresh estimates, by their median', async () => {
      const prober = new Prober()
      const probeOnce = async (now: number, bytes: number) => {
        const client = fakeClient()
        prober.start(client as unknown as MOQtailClient, target, plan, now)
        await vi.waitFor(() => expect(client.fetch).toHaveBeenCalled())

        prober.received('v', 1n, { at: now + 0.1, bytes })
        prober.received('v', 1n, { at: now + 0.2, bytes })
        prober.settle(now + 0.2, [], 1e6)
      }

      await probeOnce(0, 1000)
      await probeOnce(1, 9000) // an outlier

      expect(prober.observe(2).evidence).toBeNull()
      await probeOnce(2, 1000)

      expect(prober.observe(3).evidence).toBeCloseTo(10_000) // the median, not the outlier

      prober.age(10)
      expect(prober.observe(3).evidence).toBeNull() // no longer fresh
    })

    describe('track probe', () => {
      const trackClient = (result: 'accept' | 'refuse', retryInterval = 0n) => {
        const done = Promise.withResolvers<undefined>()
        return {
          done,
          subscribe: vi.fn(async () =>
            result === 'accept'
              ? { requestId: 5n, stream: new ReadableStream(), done: done.promise }
              : { kind: 'requestError', errorCode: 1n, retryInterval, reasonPhrase: 'refused' },
          ),
          unsubscribe: vi.fn(async () => {}),
        }
      }

      test('subscribes to the paced track, and two passes in a row are evidence for exactly the next bitrate', async () => {
        const prober = new Prober('track')
        const probeOnce = async (start: number, objects: number) => {
          const client = trackClient('accept')
          prober.startTrack(client as unknown as MOQtailClient, 1e6, 2e6, start)
          await vi.waitFor(() => expect(client.subscribe).toHaveBeenCalled())
          expect(prober.carries('d1000-r1222223-g1')).toBe(true)

          // 1.2 Mbps: 15_000 bytes every 0.1 s, the last `objects` of the 11
          for (let i = 11 - objects; i < 11; i++) {
            prober.received('d1000-r1222223-g1', undefined, { at: start + 0.1 + i * 0.1, bytes: 15_000 })
          }
          expect(prober.settle(start + 1.2, [], 2e6)).toBeUndefined() // the relay has not ended it

          client.done.resolve(undefined)
          await Promise.resolve()
          expect(prober.settle(start + 1.4, [], 2e6)).toBeUndefined() // not yet quiet
          return prober.settle(start + 1.6, [], 2e6)
        }

        expect(await probeOnce(0, 11)).toBeCloseTo(2e6 / 8 / UP_MARGIN, 0)
        expect(prober.observe(2).evidence).toBeNull() // one pass is not enough
        await probeOnce(2, 5) // half its bytes: a fail
        await probeOnce(4, 11)
        expect(prober.observe(6).evidence! * 8 * UP_MARGIN).toBeLessThan(2e6) // a fail, then a pass
        await probeOnce(6, 11)

        // The passes must clear the up rule, which takes UP_MARGIN of them, and not reach the rung above
        const { evidence, probeFailures } = prober.observe(8)
        expect(probeFailures).toBe(0)
        expect(evidence! * 8 * UP_MARGIN).toBeGreaterThanOrEqual(2e6)
        expect(evidence! * 8 * UP_MARGIN).toBeLessThan(2e6 + 100)
      })

      test('an unsure probe reports nothing and leaves the backoff alone', async () => {
        const client = trackClient('accept')
        const prober = new Prober()
        prober.startTrack(client as unknown as MOQtailClient, 1e6, 2e6, 0)
        await vi.waitFor(() => expect(client.subscribe).toHaveBeenCalled())

        // 1.2 Mbps sent evenly, arriving with ±60 ms of scatter around a delay that grows 3 % a second
        for (let i = 0; i <= 10; i++) {
          const jitter = i % 2 === 0 ? 0.06 : -0.06
          prober.received('d1000-r1222223-g1', undefined, {
            sent: 50 + i * 0.1,
            at: 0.2 + i * 0.103 + jitter,
            bytes: 15_000,
          })
        }
        client.done.resolve(undefined)
        await Promise.resolve()

        expect(prober.settle(2, [], 2e6)).toBeUndefined()
        expect(prober.observe(2)).toMatchObject({
          probeEstimate: null,
          probeFailures: 0,
          probing: false,
          sinceProbe: 0,
        })
      })

      test('a probe refused for good fails and backs off', async () => {
        const client = trackClient('refuse')
        const prober = new Prober()
        prober.startTrack(client as unknown as MOQtailClient, 1e6, 2e6, 0)
        await vi.waitFor(() => expect(client.subscribe).toHaveBeenCalled())
        await Promise.resolve()

        expect(prober.settle(0.6, [], 2e6)).toBe(0)
        expect(prober.observe(1)).toMatchObject({ probeEstimate: 0, probeFailures: 1, probing: false }) // no room
      })

      test('a probe refused for now stays in flight until the relay takes another, and is no failure', async () => {
        const client = trackClient('refuse', 401n) // 400 ms
        const prober = new Prober()
        prober.startTrack(client as unknown as MOQtailClient, 1e6, 2e6, 0)
        await vi.waitFor(() => expect(client.subscribe).toHaveBeenCalled())
        await Promise.resolve()

        expect(prober.settle(0.1, [], 2e6)).toBeUndefined()
        expect(prober.settle(0.4, [], 2e6)).toBeUndefined()
        expect(prober.probing).toBe(true)

        expect(prober.settle(0.5, [], 2e6)).toBeUndefined()
        expect(prober.observe(0.5)).toMatchObject({ probeEstimate: null, probeFailures: 0, probing: false })
      })
    })

    test("counts the track's other FETCHes only until FETCH_OK named the probe's", async () => {
      const client = fakeClient()
      const prober = new Prober()
      prober.start(client as unknown as MOQtailClient, target, plan, 0)

      prober.received('v', 7n, { at: 0.05, bytes: 1000 }) // before FETCH_OK: by track
      await vi.waitFor(() => expect(client.fetch).toHaveBeenCalled())
      await Promise.resolve()

      prober.received('v', 7n, { at: 0.1, bytes: 1000 }) // a fill of the same track
      expect(prober.settle(0.1, [], 1e6)).toBeUndefined()

      prober.received('v', 1n, { at: 0.2, bytes: 1000 })
      expect(prober.settle(0.2, [], 1e6)).toBeCloseTo(10_000)
    })
  })
}
