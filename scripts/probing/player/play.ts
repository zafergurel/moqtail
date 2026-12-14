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
 * Plays the publisher's ladder with `abr({ probe })` and posts what the player did to `/log`,
 * one JSON line per decision, rendition change and state change, timed by this host's clock.
 * Runs in headless Chrome on the subscriber host: `play.html?source=<MSF URL>&certHash=<hex>&probe=fetch|track`.
 * `&abr=<rule>` or `&abr=<rule>-<probe|gate|stuck>` plays with a harness rule instead: `swma` (`swma.ts`), or
 * dash.js's `throughput` or `lolp` (`dashjs.ts`); `-probe` adds both probe triggers, `-gate` or
 * `-stuck` only one.
 */

import { Action, abr, eachClient, followData, liveBuffer, MOQtailPlayer } from 'moqtail/player'
import { LogLevel, setLogLevel } from 'moqtail'
import { certificateOptions } from './certificate'
import { parseRuleName, type Decision } from './controller'
import { lolp, throughputAbr } from './dashjs'
import { swma } from './swma'

const FLUSH_MS = 1000

const params = new URLSearchParams(location.search)
const source = params.get('source')!
const probe = params.get('probe') === 'track' ? 'track' : 'fetch'
const controller = params.get('abr') ?? 'ml'
const actions = Object.fromEntries(Object.entries(Action).map(([name, value]) => [value, name]))

let lines: string[] = []
setInterval(flush, FLUSH_MS)

// `debug` copies the library's console output into the log
if (params.has('debug')) {
  setLogLevel(LogLevel.DEBUG)
  for (const level of ['debug', 'log', 'warn', 'error'] as const) {
    const original = console[level].bind(console)
    console[level] = (...args: unknown[]) => {
      original(...args)
      log({
        event: 'console',
        level,
        text: args
          .map((a) => (typeof a === 'string' ? a : safe(a)))
          .join(' ')
          .slice(0, 500),
      })
    }
  }
}

const video = document.querySelector('video')!
const player = new MOQtailPlayer({
  // Without a hash, the relay's certificate must be trusted
  ...(params.has('certHash') && { client: { transportOptions: certificateOptions(params.get('certHash')!) } }),
  plugins: [liveBuffer(), controller === 'ml' ? mlAbr() : ruleAbr(controller)],
})
  .source(source)
  .sink(video)

function mlAbr() {
  return abr({
    probe,
    onDecision: ({ action, observation: o, probeResult, switchedTo, warmingUp }) =>
      log({
        event: 'decision',
        action: actions[action],
        requested: o.ladder[o.requested],
        playing: o.activeBitrate,
        switched_to: switchedTo === undefined ? null : o.ladder[switchedTo],
        probe_result_bps: probeResult === undefined ? null : probeResult * 8,
        probing: o.probing,
        probe_failures: o.probeFailures,
        forward_buffer: o.forwardBuffer,
        stalled_time: o.stalledTime,
        throughput_bps: o.throughput * 8,
        warming_up: warmingUp ?? false,
      }),
  })
}

function ruleAbr(name: string) {
  const rules = { swma, throughput: throughputAbr, lolp }
  const { rule: ruleName, mode } = parseRuleName(name)
  // `swma-u<up>-d<down>`, bands in tenths (`swma-u18-d12`: 1.8 and 1.2): SWMA's band sweep
  const bands = /^swma-u(\d+)-d(\d+)$/.exec(ruleName)
  const rule = bands ? swma : rules[ruleName as keyof typeof rules]
  if (!rule) {
    // Logged first: the flush timer is already running, so the harness sees why nothing plays
    log({ event: 'error', message: `unknown abr: ${name}` })
    throw new TypeError(`unknown abr: ${name}`)
  }

  return rule({
    mode,
    ...(bands && { up: Number(bands[1]) / 10, down: Number(bands[2]) / 10 }),
    onDecision: (d: Decision) =>
      log({
        event: 'decision',
        action: d.action,
        cause: d.cause ?? null,
        playing: d.playing,
        switched_to: d.switchedTo ?? null,
        probe_result_bps: d.probeResultBps ?? null,
        probe_rate_bps: d.probeRateBps ?? null,
        probing: d.probing,
        probe_failures: d.probeFailures,
        forward_buffer: d.forwardBuffer,
        estimate_bps: Number.isNaN(d.estimateBps) ? null : d.estimateBps,
      }),
  })
}

player.on('statechange', (state) => log({ event: 'state', state }))
eachClient(player, (client) => {
  const onGap = (requestId: bigint, from: { group: bigint; object: bigint }, to: { group: bigint; object: bigint }) =>
    log({
      event: 'gap',
      request: Number(requestId),
      from: `${from.group}.${from.object}`,
      to: `${to.group}.${to.object}`,
    })
  client.on('orderinggap', onGap)
  return () => client.off('orderinggap', onGap)
})
player.on('renditionchange', (_source, rendition) => log({ event: 'rendition', bitrate: rendition.bitrate }))
player.on('error', (error) => log({ event: 'error', message: String(error) }))
player.on('warning', (warning) => log({ event: 'warning', message: String(warning) }))

video.muted = true
let objects: Record<string, number> = {}
followData(player, (event, track) => {
  if (event.kind === 'object') objects[track ?? '?'] = (objects[track ?? '?'] ?? 0) + 1
  // Every probe object, so a probe can be judged again offline: arrival and the relay's send time, µs
  if (event.kind === 'object' && track?.startsWith('d') && event.locTimestamp !== undefined) {
    log({
      event: 'probe_object',
      track,
      arrived_us: Math.round((performance.timeOrigin + event.at) * 1000),
      sent_us: Number(event.locTimestamp),
      bytes: event.payloadLength,
    })
  }
  if (event.kind === 'object' && event.objectStatus !== undefined) {
    log({
      event: 'status',
      track,
      group: Number(event.groupId),
      object: Number(event.objectId),
      status: event.objectStatus,
    })
  }
  if (event.kind === 'end') log({ event: 'stream_end', track, reason: event.reason })
  // Live delay: the publisher stamps each object with its wall clock when it sends it, and the hosts keep NTP time
  if (event.kind === 'object' && track?.startsWith('r') && event.locTimestamp !== undefined) {
    const delayMs = performance.timeOrigin + event.at - Number(event.locTimestamp) / 1000
    log({ event: 'live', track, group: Number(event.groupId), delay_ms: Math.round(delayMs * 10) / 10 })
  }
})
setInterval(() => {
  const { buffered, currentTime } = video
  const ranges = Array.from({ length: buffered.length }, (_, i) => [buffered.start(i), buffered.end(i)])
  log({
    event: 'media',
    current_time: currentTime,
    buffered: ranges,
    dropped_frames: video.getVideoPlaybackQuality().droppedVideoFrames,
    objects,
  })
  objects = {}
}, 1000)
void player.start().then(
  () => log({ event: 'started' }),
  (error: unknown) => log({ event: 'error', message: String(error) }),
)

function log(entry: object): void {
  lines.push(JSON.stringify({ at_us: Date.now() * 1000, ...entry }))
}

function safe(value: unknown): string {
  try {
    return JSON.stringify(value, (_, v: unknown) => (typeof v === 'bigint' ? v.toString() : v))
  } catch {
    return String(value)
  }
}

function flush(): void {
  if (lines.length === 0) return

  void fetch('/log', { method: 'POST', body: lines.join('\n') + '\n' })
  lines = []
}
