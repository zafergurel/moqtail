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
 * Publishes a looping video file as a ladder of CMAF renditions with an MSF catalog, one
 * WebCodecs encoder per rung, for the player experiments. Runs in headless Chrome on the relay
 * host: `publish.html?relay=<url>&certHash=<hex>&namespace=<ns as a/b>&ladder=<bps,...>`. Progress goes to
 * `/log`.
 */

import {
  FullTrackName,
  isRequestError,
  LiveTrackSource,
  Location,
  LOCProperties,
  MOQtailClient,
  MoqtObject,
  ObjectForwardingPreference,
  ObjectStatus,
  Tuple,
} from 'moqtail'
import type { CatalogJson } from 'moqtail/player'
import { CMAFMuxer } from '../../../apps/client-js/src/lib/cmaf-muxer'
import { certificateOptions } from './certificate'

interface Rung {
  name: string
  config: VideoEncoderConfig
  canvas: OffscreenCanvas
  encoder: VideoEncoder
  muxer: CMAFMuxer
  controller: ReadableStreamDefaultController<MoqtObject>
  fullTrackName: FullTrackName
  group: bigint
  object: bigint
  initData: string | undefined
  bytes: number
  dropped: number
  /** Per frame in encode order: whether it starts a group, which the encoder's own extra key frames don't. */
  groupStarts: boolean[]
}

/** One group a second, as the synthetic publishers of phase 3 had. */
const KEY_EVERY_SECONDS = 1
/** As the demo publisher: without a target the player sits at the live edge and stalls. */
const TARGET_LATENCY_MS = 1000
const REPORT_EVERY_MS = 5000

const params = new URLSearchParams(location.search)
const relay = params.get('relay')!
const certHash = params.get('certHash')!
const namespace = params.get('namespace') ?? 'probing/video'
const ladder = (params.get('ladder') ?? '500000,1000000,2000000,4000000,8000000').split(',').map(Number)

void main().catch((error: unknown) => report({ event: 'error', message: String(error) }))

async function main(): Promise<void> {
  // From memory: reading the file as it plays stalls now and then, and a stall is a gap downstream
  const video = document.querySelector('video')!
  video.src = URL.createObjectURL(await (await fetch('/media.mp4')).blob())
  await video.play()
  const source = video.captureStream().getVideoTracks()[0]!
  const { frameRate = 24 } = source.getSettings()

  const client = new MOQtailClient({ url: relay, transportOptions: certificateOptions(certHash) })
  await client.init()
  client.webTransport.closed.then(
    (info) => report({ event: 'session_closed', code: info.closeCode, reason: info.reason }),
    (error: unknown) => report({ event: 'session_closed', message: String(error) }),
  )
  await client.publishNamespace(Tuple.fromUtf8Path(namespace))

  const catalog = await track(client, 'catalog', 0)
  const rungs: Rung[] = []
  for (const bitrate of ladder) rungs.push(await rung(client, bitrate, frameRate))
  report({ event: 'publishing', rungs: rungs.map((r) => r.config) })

  let frames = 0
  setInterval(() => publishCatalog(catalog, rungs), 1000)
  setInterval(() => {
    report({
      event: 'rates',
      bps: Object.fromEntries(rungs.map((r) => [r.name, (r.bytes * 8000) / REPORT_EVERY_MS])),
      dropped: Object.fromEntries(rungs.map((r) => [r.name, r.dropped])),
      fps: (frames * 1000) / REPORT_EVERY_MS,
    })
    frames = 0
    for (const r of rungs) {
      r.bytes = 0
      r.dropped = 0
    }
  }, REPORT_EVERY_MS)

  // @ts-expect-error MediaStreamTrackProcessor is Chrome's
  const reader = new MediaStreamTrackProcessor({
    track: source,
  }).readable.getReader() as ReadableStreamDefaultReader<VideoFrame>
  const keyEvery = Math.round(frameRate * KEY_EVERY_SECONDS)
  for (let count = 0; ; count++) {
    const { value: frame, done } = await reader.read()
    if (done) break

    // Evenly spaced by count, so the media has no holes when the source hiccups or loops
    const timestamp = Math.round((count * 1e6) / frameRate)
    for (const r of rungs) encode(r, frame, timestamp, count % keyEvery === 0)
    frame.close()
    frames++
  }
}

async function rung(client: MOQtailClient, bitrate: number, framerate: number): Promise<Rung> {
  const height = bitrate < 1_000_000 ? 360 : bitrate < 2_000_000 ? 480 : 720
  const width = Math.round((height * 16) / 9 / 2) * 2
  const config: VideoEncoderConfig = {
    // One codec string for every rung, so a switch needs no SourceBuffer.changeType
    codec: 'avc1.42e01f',
    width,
    height,
    bitrate,
    bitrateMode: 'constant',
    framerate,
    latencyMode: 'realtime',
    avc: { format: 'avc' },
  }
  const { supported } = await VideoEncoder.isConfigSupported(config)
  if (!supported) throw new Error(`no encoder for ${JSON.stringify(config)}`)

  const name = `r${bitrate}`
  const { controller, fullTrackName } = await track(client, name, 1)
  const muxer = new CMAFMuxer()
  const encoder = new VideoEncoder({
    output: (chunk, meta) => {
      if (chunk.type === 'key' && !muxer['initialized']) {
        muxer.initVideo(width, height, (meta?.decoderConfig?.description as ArrayBuffer) ?? new ArrayBuffer(0))
      }
      muxer.addVideoChunk(chunk, meta ?? undefined)
    },
    error: (error) => report({ event: 'error', rung: name, message: error.message }),
  })
  encoder.configure(config)

  const r: Rung = {
    name,
    config,
    canvas: new OffscreenCanvas(width, height),
    encoder,
    muxer,
    controller,
    fullTrackName,
    group: 0n,
    object: 0n,
    initData: undefined,
    bytes: 0,
    dropped: 0,
    groupStarts: [],
  }
  muxer.onInit = (moov: Uint8Array) => {
    r.initData = btoa(String.fromCharCode(...moov))
  }
  muxer.onSegment = ({ data, isKey }: { data: Uint8Array; isKey: boolean }) =>
    send(r, data, isKey, r.groupStarts.shift() ?? false)
  return r
}

async function track(client: MOQtailClient, name: string, priority: number) {
  const fullTrackName = FullTrackName.tryNew(namespace, name)
  let controller!: ReadableStreamDefaultController<MoqtObject>
  const stream = new ReadableStream<MoqtObject>({ start: (c) => (controller = c) })

  client.addOrUpdateTrack({
    fullTrackName,
    trackSource: { live: new LiveTrackSource(stream) },
    publisherPriority: priority,
  })
  const alias = client.trackSources.get(fullTrackName.toString())!.trackAlias!
  const published = await client.publish(fullTrackName, true, alias)
  if (isRequestError(published)) throw new Error(`the relay refused ${name}: ${published.reasonPhrase}`)

  return { controller, fullTrackName, group: 0n }
}

/** Scales the frame to the rung's size; one canvas per rung keeps the encoders apart. */
function encode(r: Rung, frame: VideoFrame, timestamp: number, keyFrame: boolean): void {
  // A slow encoder drops frames rather than falling behind live
  if (r.encoder.encodeQueueSize > 2) {
    r.dropped++
    return
  }

  const context = r.canvas.getContext('2d')!
  context.drawImage(frame, 0, 0, r.config.width, r.config.height)
  const scaled = new VideoFrame(r.canvas, {
    timestamp,
    // Without one, the muxer gives every sample 1/30 s
    duration: Math.round(1e6 / r.config.framerate!),
    alpha: 'discard',
  })
  r.groupStarts.push(keyFrame)
  r.encoder.encode(scaled, { keyFrame })
  scaled.close()
}

/** Groups start at the key frames asked for, at the same frames on every rung, so switch points line up. */
function send(r: Rung, payload: Uint8Array, isKey: boolean, groupStart: boolean): void {
  if (groupStart && r.group > 0n) {
    // A player ending a track at a group boundary waits for this, since a relay may not end it for it
    const end = MoqtObject.newWithStatus(
      r.fullTrackName,
      new Location(r.group, r.object),
      1,
      ObjectForwardingPreference.Subgroup,
      0n,
      null,
      ObjectStatus.EndOfGroup,
    )
    r.controller.enqueue(end)
  }
  if (groupStart) {
    r.group++
    r.object = 0n
  }

  const properties = new LOCProperties()
    .addTimestamp(Date.now() * 1000)
    .addVideoFrameMarking(isKey)
    .build()
  const object = MoqtObject.newWithPayload(
    r.fullTrackName,
    new Location(r.group, r.object),
    1,
    ObjectForwardingPreference.Subgroup,
    0n,
    properties,
    payload,
  )
  r.object++
  r.bytes += payload.byteLength
  r.controller.enqueue(object)
}

function publishCatalog(catalog: Awaited<ReturnType<typeof track>>, rungs: Rung[]): void {
  const ready = rungs.filter((r) => r.initData)
  const json: CatalogJson = {
    version: 'draft-01',
    generatedAt: Date.now(),
    tracks: ready.map((r) => ({
      name: r.name,
      role: 'video',
      packaging: 'cmaf',
      isLive: true,
      targetLatency: TARGET_LATENCY_MS,
      renderGroup: 1,
      altGroup: 1,
      initRef: r.name,
      codec: r.config.codec,
      width: r.config.width,
      height: r.config.height,
      bitrate: r.config.bitrate,
      framerate: r.config.framerate,
      timescale: 90000,
    })),
    initDataList: ready.map((r) => ({ id: r.name, type: 'inline', data: r.initData! })),
  }

  const object = MoqtObject.newWithPayload(
    catalog.fullTrackName,
    new Location(catalog.group, 0n),
    0,
    ObjectForwardingPreference.Subgroup,
    0n,
    null,
    new TextEncoder().encode(JSON.stringify(json)),
  )
  catalog.group++
  catalog.controller.enqueue(object)
}

function report(entry: object): void {
  void fetch('/log', { method: 'POST', body: JSON.stringify({ at_us: Date.now() * 1000, ...entry }) + '\n' })
}
