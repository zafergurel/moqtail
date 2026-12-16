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
 * What every harness ABR rule (SWMA, dash.js's throughput rule, LoL+) shares: the video ladder,
 * the switch to the lowest rung at the start, switching, and the track probes.
 *
 * A rule only reads the media and asks for ups and downs. Two triggers add track probes: a gate
 * (an up the rule wants waits for a passing probe for its target) and a stuck timer (the rule could
 * have gone up for `STUCK_AFTER` s and didn't: probe the next rung). `mode` turns on the gate (`gate`), the stuck timer
 * (`stuck`), both (`probe`) or neither (`none`). An up on probe evidence needs two passes in a row.
 *
 * A rung probes confirmed stays until the player stalls on it or its forward buffer runs low: a
 * rule's down from it waits. The rule's estimate can sit under its own down band on a link the
 * probes showed has room, and acting on it would undo every probe-led up. A stall, or a buffer
 * draining toward one, is the evidence the probes were wrong or the link fell. A `-nohold` mode
 * leaves that out, to measure what the hold does.
 */

import { FullTrackName, GroupOrder, type DataObjectEvent } from 'moqtail'
import {
  followData,
  rangeAt,
  type AbrController,
  type MediaSinkElement,
  type MediaSourceElement,
  type MOQtailPlayer,
  type PlayerState,
  type Rendition,
} from 'moqtail/player'

type Triggers = 'gate' | 'stuck' | 'probe'
export type ProbeMode = 'none' | Triggers | `${Triggers}-nohold`

/** What the controller did on a tick, for the harness log. */
export interface Decision {
  action: 'Stay' | 'Up' | 'Down' | 'Probe'
  /** Why an up, a down or a probe happened: the rule's reason, or the probe's outcome. */
  cause?:
    | 'start'
    | 'swma'
    | 'congestion'
    | 'throughput'
    | 'history'
    | 'lolp'
    | 'gate'
    | 'stuck'
    | 'veto'
    | 'unsure'
    | 'refused'
    | 'confirm'
    | 'held'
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

export interface Ladder {
  source: MediaSourceElement
  renditions: Rendition[]
  playing: Rendition
}

/** `sent` is the relay's send stamp, wall-clock seconds. */
export type Arrival = { at: number; bytes: number; sent?: number }

/** A probe-led up: its rung, and when that rung started playing. */
export type Confirmed = { bitrate: number; landedAt?: number }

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
/** Stalls starting this soon after a switch lands are the switch's own (most last under a second). */
const SWITCH_SETTLE = 2.5
/** Below this forward buffer (s) a held down goes through: the live buffer sits near 1 s. */
const BUFFER_LOW = 0.5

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

export abstract class LadderController implements AbrController {
  readonly #mode: ProbeMode
  readonly #onDecision: ((decision: Decision) => void) | undefined
  #player: MOQtailPlayer | undefined
  #sink: MediaSinkElement | undefined
  #stop: (() => void) | undefined
  #attachedAt = NaN
  #started = false
  #switchedAt = -Infinity
  #upAt = -Infinity
  #downAt = -Infinity
  #stallAt = -Infinity
  #probe: Probe | undefined
  #probeFailures = 0
  #probeEndedAt = -Infinity
  /** The pass waiting for a second one in a row. */
  #passed: { target: number; at: number } | undefined
  #confirmed: Confirmed | undefined
  /** Every probe track asked for: their objects keep coming after a probe is judged. */
  readonly #probeTracks = new Set<string>()
  /** The bitrate of the switch asked for last, until it plays. */
  #requested: number | undefined
  /** What happened since the last tick, logged one decision each. */
  #pending: Partial<Decision>[] = []

  constructor(mode: ProbeMode, onDecision?: (decision: Decision) => void) {
    this.#mode = mode
    this.#onDecision = onDecision
  }

  /** The rule's throughput estimate in bits per second, NaN before it has one. */
  protected abstract get estimate(): number

  /** One media object of `track`, never a probe's. */
  protected abstract onMedia(event: DataObjectEvent, track: string): void

  /** Listens to what else the rule needs; returns how to stop. */
  protected listen(_player: MOQtailPlayer): () => void {
    return () => {}
  }

  /**
   * When the rule may next go up on its own, in seconds of `now()`: the end of its cool-off. The
   * stuck timer counts from then, so probes only add the ups the rule can't see.
   */
  protected get readyAt(): number {
    return -Infinity
  }

  /** When the last up or down happened, in seconds of `now()`. */
  protected get switchedAt(): number {
    return this.#switchedAt
  }

  protected get stallAt(): number {
    return this.#stallAt
  }

  attach(player: MOQtailPlayer, sink: MediaSinkElement): void {
    this.detach()
    this.#player = player
    this.#sink = sink
    this.#attachedAt = now()

    const unfollow = followData(player, (event, track) => {
      if (event.kind !== 'object' || track === undefined) return

      const probe = this.#probe
      if (probe && track === probe.track) {
        const arrival: Arrival = { at: event.at / 1000, bytes: event.payloadLength }
        if (event.locTimestamp !== undefined) arrival.sent = Number(event.locTimestamp) / 1e6
        probe.arrivals.push(arrival)
        return
      }
      if (this.#probeTracks.has(track)) return

      this.onMedia(event, track)
    })

    const onState = (state: PlayerState) => {
      if (state === 'stalled') this.#stallAt = now()
    }
    player.on('statechange', onState)
    const unlisten = this.listen(player)

    const timer = setInterval(() => this.#tick(), TICK_MS)
    this.#stop = () => {
      clearInterval(timer)
      unfollow()
      unlisten()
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

  /** An up the rule wants: straight away, or behind a probe when the gate is on. */
  protected up(ladder: Ladder, target: number, cause: Decision['cause'], at: number): void {
    if (!triggersOf(this.#mode).gate) {
      this.#switch(ladder, target, 'Up', cause, at)
      return
    }
    if (this.#probe || !this.#probeAllowed(at)) return

    this.#startProbe(ladder.playing.bitrate, target, 'gate', at)
  }

  /** A down the rule wants, unless the rung is one probes confirmed and the player is doing fine on it. */
  protected down(ladder: Ladder, target: number, cause: Decision['cause'], at: number): void {
    const rung = this.#requested ?? ladder.playing.bitrate
    if (!this.#mode.endsWith('-nohold') && keepsConfirmed(this.#confirmed, rung, this.#stallAt, this.forwardBuffer())) {
      this.#pending.push({ action: 'Stay', cause: 'held' })
      return
    }

    this.#switch(ladder, target, 'Down', cause, at)
  }

  protected ladder(): Ladder | undefined {
    const source = this.#player ? videoSource(this.#player) : undefined
    const renditions = (source?.getRenditions() ?? []).filter((r) => r.selected).sort((a, b) => a.bitrate - b.bitrate)
    const playing = renditions.find((r) => r.active)
    if (!source || !playing || renditions.length < 2) return undefined

    return { source, renditions, playing }
  }

  protected forwardBuffer(): number {
    const sink = this.#sink
    if (!sink) return 0

    const range = rangeAt(sink.currentTime, sink.buffered)
    return range === -1 ? 0 : sink.buffered.end(range) - sink.currentTime
  }

  #tick(): void {
    const ladder = this.ladder()
    if (!ladder) return

    const at = now()
    if (!this.#started) this.#startLowest(ladder)
    this.#settleProbe(ladder, at)

    if (triggersOf(this.#mode).stuck && !this.#probe && this.#stuck(ladder, at)) {
      const next = ladder.renditions[ladder.renditions.indexOf(ladder.playing) + 1]!
      this.#startProbe(ladder.playing.bitrate, next.bitrate, 'stuck', at)
    }

    if (this.#requested === ladder.playing.bitrate) this.#requested = undefined
    if (this.#confirmed?.bitrate === ladder.playing.bitrate) this.#confirmed.landedAt ??= at
    const pending = this.#pending.length > 0 ? this.#pending : [{}]
    this.#pending = []
    for (const event of pending) {
      this.#onDecision?.({
        action: 'Stay',
        ...event,
        playing: ladder.playing.bitrate,
        estimateBps: this.estimate,
        probing: this.#probe !== undefined,
        probeFailures: this.#probeFailures,
        forwardBuffer: this.forwardBuffer(),
      })
    }
  }

  /** Sessions start at the lowest rung, outside the rule's own switches, so no cool-off follows. */
  #startLowest(ladder: Ladder): void {
    this.#started = true

    const lowest = ladder.renditions[0]!
    if (ladder.playing === lowest) return

    this.#pending.push({ action: 'Down', cause: 'start', switchedTo: lowest.bitrate })
    this.#requested = lowest.bitrate
    ladder.source.switch(lowest.id).catch(() => {
      if (this.#requested === lowest.bitrate) this.#requested = undefined
    })
  }

  /** Below the top, `STUCK_AFTER` s with no up, down or stall since the rule was ready, and the backoff over. */
  #stuck(ladder: Ladder, at: number): boolean {
    const top = ladder.renditions[ladder.renditions.length - 1]!
    // From attach, not the first estimate: with keyframes that arrive in one read there is none
    const calmSince = Math.max(this.#upAt, this.#downAt, this.#stallAt, this.#attachedAt)
    return ladder.playing !== top && stuckDue(at, calmSince, this.readyAt) && this.#probeAllowed(at)
  }

  #probeAllowed(at: number): boolean {
    const wait = this.#probeFailures === 0 ? 0 : BACKOFF[Math.min(this.#probeFailures, BACKOFF.length) - 1]!
    return at - this.#probeEndedAt >= wait
  }

  #startProbe(current: number, target: number, cause: 'gate' | 'stuck', at: number): void {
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
      startedAt: at,
      arrivals: [],
      ended: false,
      cancel: () => abort.abort(),
    }
    this.#probe = probe
    this.#probeTracks.add(track)
    this.#pending.push({ action: 'Probe', cause, probeRateBps: rate })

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
  #settleProbe(ladder: Ladder, at: number): void {
    const probe = this.#probe
    if (!probe) return

    // A refusal says nothing about the link, so the backoff stays as it was
    if (probe.retryAfter !== undefined) {
      probe.retryAt ??= at + probe.retryAfter
      if (at < probe.retryAt) return

      this.#probe = undefined
      this.#pending.push({ action: 'Stay', cause: 'refused' })
      return
    }

    // Judged early, a probe sees only the objects that came before the queue filled
    const lastAt = probe.arrivals.at(-1)?.at ?? probe.startedAt
    const over = probe.ended && at - lastAt >= PROBE_QUIET
    if (!over && at - probe.startedAt < PROBE_SECONDS + PROBE_TIMEOUT) return

    probe.cancel()
    this.#probe = undefined
    this.#probeEndedAt = at

    const resultBps = arrivalRate(probe.arrivals)
    const verdict = probeVerdict(probe.arrivals, probe.rate)
    // Too much jitter to tell: the backoff doesn't grow, as in the library's prober
    if (verdict === 'unsure') {
      this.#pending.push({ action: 'Stay', cause: 'unsure', probeResultBps: resultBps })
      return
    }
    if (verdict === 'fail') {
      this.#passed = undefined
      this.#probeFailures++
      this.#pending.push({ action: 'Stay', cause: 'veto', probeResultBps: resultBps })
      return
    }

    // A pass ends the backoff, as in the library's prober, so the confirming probe can follow at once
    this.#probeFailures = 0

    // One pass alone is wrong about once in 17, two in a row hardly ever
    const passed = this.#passed
    if (passed === undefined || passed.target !== probe.target || at - passed.at >= PASS_FRESH) {
      this.#passed = { target: probe.target, at }
      this.#pending.push({ action: 'Stay', cause: 'confirm', probeResultBps: resultBps })
      return
    }

    this.#switch(ladder, probe.target, 'Up', probe.cause, at, resultBps)
  }

  #switch(
    ladder: Ladder,
    bitrate: number,
    action: 'Up' | 'Down',
    cause: Decision['cause'],
    at: number,
    probeResultBps?: number,
  ): void {
    const target = ladder.renditions.find((r) => r.bitrate === bitrate)
    // A switch already asked for waits for its switch point; asking again would only restart it
    if (!target || target === ladder.playing || bitrate === this.#requested) return

    this.#switchedAt = at
    this.#passed = undefined
    // Only a probe-led up has these causes
    this.#confirmed = action === 'Up' && (cause === 'gate' || cause === 'stuck') ? { bitrate } : undefined
    if (action === 'Up') {
      this.#upAt = at
      this.#probeFailures = 0
    } else {
      this.#downAt = at
    }

    this.#requested = bitrate
    this.#pending.push({ action, cause, switchedTo: bitrate, probeResultBps })
    // The latest switch wins: a superseded one rejects, and a failed one frees its rung
    ladder.source.switch(target.id).catch(() => {
      if (this.#requested === bitrate) this.#requested = undefined
    })
  }
}

/** Whether the stuck timer is due: `STUCK_AFTER` s since the later of the last calm start and the rule being ready. */
export function stuckDue(at: number, calmSince: number, readyAt: number): boolean {
  return at - Math.max(calmSince, readyAt) >= STUCK_AFTER
}

/**
 * Whether a rule's down from `rung` waits: probes confirmed it, no stall began after it settled,
 * and the forward buffer (s) isn't running low.
 */
export function keepsConfirmed(
  confirmed: Confirmed | undefined,
  rung: number,
  stallAt: number,
  buffer: number,
): boolean {
  if (confirmed === undefined || confirmed.bitrate !== rung) return false
  if (buffer < BUFFER_LOW) return false

  return confirmed.landedAt === undefined || stallAt < confirmed.landedAt + SWITCH_SETTLE
}

/** Which probe triggers `mode` turns on. */
export function triggersOf(mode: ProbeMode): { gate: boolean; stuck: boolean } {
  const triggers = mode.replace(/-nohold$/, '')
  return { gate: triggers === 'gate' || triggers === 'probe', stuck: triggers === 'stuck' || triggers === 'probe' }
}

/** A harness `abr` name: a rule, then `-probe` (both triggers), `-gate`, `-stuck` or nothing, each also with `-nohold`. */
export function parseRuleName(name: string): { rule: string; mode: ProbeMode } {
  const match = /^(.*?)-((?:probe|gate|stuck)(?:-nohold)?)$/.exec(name)
  return match ? { rule: match[1]!, mode: match[2] as ProbeMode } : { rule: name, mode: 'none' }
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

/** Seconds on this page's monotonic clock. */
export function now(): number {
  return performance.now() / 1000
}

function videoSource(player: MOQtailPlayer): MediaSourceElement | undefined {
  return player.mediaSources.find((s) => s.getRenditions().some((r) => r.height !== undefined))
}
