// Copyright 2026 The MOQtail Authors
//
// Licensed under the Apache License, Version 2.0 (the "License");
// you may not use this file except in compliance with the License.
// You may obtain a copy of the License at
//
//     http://www.apache.org/licenses/LICENSE-2.0
//
// Unless required by applicable law or agreed to in writing, software
// distributed under the License is distributed on an "AS IS" BASIS,
// WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
// See the License for the specific language governing permissions and
// limitations under the License.

//! Writes a probe to the subscriber: one stream per group, each object stamped with
//! the time it was handed to the stream.

use crate::reason_phrase;
use bytes::Bytes;
use moqtail::model::common::pair::KeyValuePair;
use moqtail::model::control::constant::PublishDoneStatusCode;
use moqtail::model::control::control_message::ControlMessage;
use moqtail::model::control::publish_done::PublishDone;
use moqtail::model::data::subgroup_header::SubgroupHeader;
use moqtail::model::data::subgroup_object::SubgroupObject;
use moqtail::model::error::StreamResetCode;
use moqtail::model::property::constant::LOCPropertyId;
use moqtail::model::property::object_property::ObjectProperty;
use moqtail::transport::connection::TransportSendStream;
use moqtail_probe::schedule::{ProbeObject, schedule};
use moqtail_probe::shape::{Pace, Shape};
use relay_hooks::session_tracks::SessionPeer;
use serde_json::json;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};
use tokio::time::sleep_until;
use tracing::info;

/// Probe objects yield to everything else: a probe measures what the media leaves over.
const PUBLISHER_PRIORITY: u8 = 255;

pub(crate) struct Probe {
  pub name: String,
  pub shape: Shape,
  /// The probe ends this long after its start, wherever it has got to.
  pub deadline: Duration,
  /// Bits per second a greedy probe is held to.
  pub max_rate: u64,
  pub track_alias: u64,
  pub request_id: u64,
  pub subscriber_priority: u8,
}

/// What a probe did, for the log line that describes it.
#[derive(Default)]
struct Sent {
  bytes: u64,
  objects: u64,
  streams: u64,
  /// Time spent waiting for the transport to take data: the link was the limit.
  blocked: Duration,
  /// Why the probe stopped before its schedule ended, if it did.
  stopped: Option<&'static str>,
}

/// One open group stream and the last object written to it.
struct GroupStream {
  stream: TransportSendStream,
  previous_object_id: Option<u64>,
  finished: bool,
}

impl Drop for GroupStream {
  /// A stream dropped before it was finished belongs to a probe that was cancelled
  /// or failed. Resetting it stops the data still queued, which would otherwise
  /// keep loading the link the subscriber wanted to free.
  fn drop(&mut self) {
    if !self.finished {
      let _ = self.stream.reset(StreamResetCode::Cancelled.to_u64());
    }
  }
}

/// Sends the probe, ends the subscription with PUBLISH_DONE and logs what happened.
pub(crate) async fn send_probe(peer: &dyn SessionPeer, probe: &Probe) {
  let connection = peer.connection();
  let before = connection.quic_stats().path;
  let started = Instant::now();

  let sent = write_objects(peer, probe, started).await;

  let done = PublishDone::new(
    PublishDoneStatusCode::TrackEnded,
    sent.streams,
    reason_phrase(sent.stopped.unwrap_or("probe complete")),
  );
  peer
    .respond(
      probe.request_id,
      ControlMessage::PublishDone(Box::new(done)),
    )
    .await;

  let after = connection.quic_stats().path;
  let record = json!({
    "connection": peer.connection_id(),
    "request": probe.request_id,
    "name": probe.name,
    "rate": probe.shape.rate(),
    "object_size": probe.shape.object_size,
    "planned_bytes": probe.shape.bytes,
    "bytes": sent.bytes,
    "objects": sent.objects,
    "streams": sent.streams,
    "elapsed_ms": started.elapsed().as_millis() as u64,
    "blocked_ms": sent.blocked.as_millis() as u64,
    "stopped": sent.stopped,
    "cwnd": [before.cwnd, after.cwnd],
    "rtt_us": [before.rtt.as_micros() as u64, after.rtt.as_micros() as u64],
    "lost_packets": after.lost_packets - before.lost_packets,
  });
  info!(target: "relay::probe", "{record}");
}

async fn write_objects(peer: &dyn SessionPeer, probe: &Probe, started: Instant) -> Sent {
  let shape = &probe.shape;
  let zeros = Bytes::from(vec![0u8; shape.key_object_size().min(shape.bytes) as usize]);
  let mut sent = Sent::default();
  let mut group: Option<GroupStream> = None;
  let mut closing = Vec::new();
  // A greedy probe is written into the transport at once, so its duration bounds
  // delivery, not writing: what has not arrived by then is dropped. A paced probe
  // stops releasing objects at its duration and lets the last ones drain.
  let delivery_deadline = matches!(shape.pace, Pace::Greedy).then(|| started + probe.deadline);

  for object in schedule(shape) {
    let release = match shape.pace {
      Pace::Paced { .. } => object.release,
      // Held to the maximum rate: an object leaves once the bytes before it had time to.
      Pace::Greedy => Duration::from_secs_f64(sent.bytes as f64 * 8.0 / probe.max_rate as f64),
    };
    sleep_until((started + release).into()).await;

    if started.elapsed() >= probe.deadline {
      sent.stopped = Some("probe reached its time limit");
      break;
    }

    if object.starts_group() {
      if let Some(previous) = group.take() {
        // Finishing waits for every byte to be acknowledged; the next group must not.
        closing.push(tokio::spawn(close(previous, delivery_deadline)));
      }
      match open_group(peer, probe, object.group).await {
        Some(stream) => group = Some(stream),
        None => {
          sent.stopped = Some("could not open a stream");
          break;
        }
      }
      sent.streams += 1;
    }
    let Some(open) = group.as_mut() else {
      break;
    };

    let waiting = Instant::now();
    let written = write_object(open, &object, &zeros).await;
    sent.blocked += waiting.elapsed();

    if !written {
      // The subscriber stopped the stream or the connection is gone.
      sent.stopped = Some("the subscriber stopped the probe");
      return sent;
    }
    sent.bytes += object.size;
    sent.objects += 1;
  }

  if let Some(last) = group {
    closing.push(tokio::spawn(close(last, delivery_deadline)));
  }
  for stream in closing {
    if !stream.await.unwrap_or(false) && sent.stopped.is_none() {
      sent.stopped = Some("probe reached its time limit");
    }
  }

  sent
}

async fn open_group(peer: &dyn SessionPeer, probe: &Probe, group_id: u64) -> Option<GroupStream> {
  let mut stream = peer.connection().open_uni().await.ok()?;
  stream.set_priority(peer.stream_priority(
    probe.subscriber_priority,
    PUBLISHER_PRIORITY,
    group_id,
  ));

  let header = SubgroupHeader::new_fixed_zero_id(
    probe.track_alias,
    group_id,
    Some(PUBLISHER_PRIORITY),
    true,
    false,
    true,
  );
  stream.write_all(&header.serialize(None).ok()?).await.ok()?;

  Some(GroupStream {
    stream,
    previous_object_id: None,
    finished: false,
  })
}

async fn write_object(group: &mut GroupStream, object: &ProbeObject, zeros: &Bytes) -> bool {
  let subgroup_object = SubgroupObject {
    object_id: object.object_id,
    properties: Some(vec![send_time()]),
    object_status: None,
    payload: Some(zeros.slice(..object.size as usize)),
  };
  let Ok((header, payload)) = subgroup_object.serialize_parts(group.previous_object_id, true)
  else {
    return false;
  };
  group.previous_object_id = Some(object.object_id);

  if group.stream.write_all(&header).await.is_err() {
    return false;
  }
  match payload {
    Some(payload) => group.stream.write_all(&payload).await.is_ok(),
    None => true,
  }
}

/// Finishes a group's stream once its data has arrived, or by `deadline`, after
/// which the stream is reset and the rest of its data dropped. `false` when the
/// stream did not finish.
async fn close(mut group: GroupStream, deadline: Option<Instant>) -> bool {
  let finishing = group.stream.finish();
  let finished = match deadline {
    Some(deadline) => tokio::time::timeout_at(deadline.into(), finishing)
      .await
      .ok(),
    None => Some(finishing.await),
  };

  // An unfinished stream is reset when `group` is dropped.
  group.finished = matches!(finished, Some(Ok(())));
  group.finished
}

/// The wall clock now, in microseconds, as the property a receiver reads send times from.
fn send_time() -> ObjectProperty {
  let micros = SystemTime::now()
    .duration_since(UNIX_EPOCH)
    .map_or(0, |since| since.as_micros() as u64);
  let pair = KeyValuePair::try_new_varint(LOCPropertyId::Timestamp as u64, micros)
    .expect("a timestamp is a valid property");

  ObjectProperty::Unknown { kvp: pair }
}

/// Sends the catalog as the only object of its track.
pub(crate) async fn send_catalog(
  peer: &dyn SessionPeer,
  track_alias: u64,
  subscriber_priority: u8,
  catalog: &Bytes,
) {
  let Ok(mut stream) = peer.connection().open_uni().await else {
    return;
  };
  stream.set_priority(peer.stream_priority(subscriber_priority, 0, 0));

  let header = SubgroupHeader::new_fixed_zero_id(track_alias, 0, Some(0), false, false, true);
  let object = SubgroupObject {
    object_id: 0,
    properties: None,
    object_status: None,
    payload: Some(catalog.clone()),
  };
  let (Ok(header), Ok(object)) = (header.serialize(None), object.serialize(None, false)) else {
    return;
  };

  if stream.write_all(&header).await.is_ok() && stream.write_all(&object).await.is_ok() {
    let _ = stream.finish().await;
  }
}
