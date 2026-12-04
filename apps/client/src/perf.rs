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

//! Load generation: many subscriber sessions from one process, measuring what
//! arrives and how long it took from the publisher, and reporting it as JSON.
//!
//! The publisher stamps each object with its send time in the LOC Timestamp
//! property (`--timestamp`). Latency is the receive time minus that stamp, so the
//! publisher and the subscribers must share a clock: run them on one machine, or on
//! machines that keep NTP time.
//!
//! Each session is one viewer with counts of its own, so a report can say which
//! viewers were served. Probe objects are left out: they are not media.

use crate::cli::{ProbeSchedule, Transport};
use crate::connection::MoqConnection;
use crate::subscriber::{self, SubscribeConfig};
use anyhow::Result;
use moqtail::model::common::location::Location;
use moqtail::model::common::pair::KeyValuePair;
use moqtail::model::property::constant::LOCPropertyId;
use moqtail::model::property::object_property::ObjectProperty;
use serde_json::{Value, json};
use std::collections::BTreeMap;
use std::sync::Arc;
use std::sync::Mutex;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};
use tracing::{info, warn};

/// Microseconds since the Unix epoch on this machine's clock.
pub fn now_micros() -> u64 {
  SystemTime::now()
    .duration_since(UNIX_EPOCH)
    .map(|d| d.as_micros() as u64)
    .unwrap_or(0)
}

/// The LOC Timestamp property carrying the send time.
pub fn send_timestamp() -> Option<ObjectProperty> {
  KeyValuePair::try_new_varint(LOCPropertyId::Timestamp as u64, now_micros())
    .and_then(ObjectProperty::deserialize)
    .ok()
}

/// What one viewer of a load run has received since the measured window began.
pub struct SessionRecorder {
  /// Objects that arrive before this, in microseconds since the Unix epoch, are warm-up.
  measure_from_us: u64,
  stats: Mutex<SessionStats>,
}

#[derive(Default)]
struct SessionStats {
  objects: u64,
  bytes: u64,
  without_timestamp: u64,
  /// End-to-end latency of each timestamped object, in microseconds.
  latencies_us: Vec<u64>,
  /// Per group: the objects received and the largest Object ID among them.
  groups: BTreeMap<u64, (u64, u64)>,
  probes: u64,
  probes_refused: u64,
  probes_failed: u64,
}

impl SessionRecorder {
  pub fn new(measure_from_us: u64) -> Self {
    Self {
      measure_from_us,
      stats: Mutex::default(),
    }
  }

  /// Counts one object of the subscription `owner`, and its latency when it carries
  /// a send time.
  pub fn record(
    &self,
    owner: u64,
    location: &Location,
    payload_len: usize,
    properties: Option<&Vec<ObjectProperty>>,
  ) {
    let received = now_micros();
    if owner >= crate::probe::FIRST_REQUEST_ID || received < self.measure_from_us {
      return;
    }

    let mut stats = self.stats.lock().unwrap();
    stats.objects += 1;
    stats.bytes += payload_len as u64;
    match sent_at(properties) {
      Some(sent) => stats.latencies_us.push(received.saturating_sub(sent)),
      None => stats.without_timestamp += 1,
    }
    let group = stats.groups.entry(location.group).or_default();
    group.0 += 1;
    group.1 = group.1.max(location.object);
  }

  /// Counts one probe by how it ended: run, refused, or failed.
  pub fn probe(&self, summary: &Value) {
    let mut stats = self.stats.lock().unwrap();
    stats.probes += 1;
    if summary.get("refused").is_some() {
      stats.probes_refused += 1;
    } else if summary.get("error").is_some() {
      stats.probes_failed += 1;
    }
  }
}

/// The send time an object carries, in microseconds, if it carries one.
pub fn sent_at(properties: Option<&Vec<ObjectProperty>>) -> Option<u64> {
  properties?.iter().find_map(|p| match p {
    ObjectProperty::Unknown {
      kvp: KeyValuePair::VarInt { type_value, value },
    } if *type_value == LOCPropertyId::Timestamp as u64 => Some(*value),
    _ => None,
  })
}

/// How a load run is shaped.
pub struct LoadConfig {
  pub server: String,
  pub transport: Transport,
  pub no_cert_validation: bool,
  pub sessions: u32,
  /// Sessions started per second; 0 starts them all at once.
  pub ramp: u32,
  pub report: Option<String>,
  /// The first sessions, which never probe.
  pub controls: u32,
  /// When each probing session's first probe starts.
  pub schedule: ProbeSchedule,
  /// Seconds from the start of the run before anything is counted.
  pub measure_from: u64,
}

/// Opens the sessions, each with its own connection and subscription, waits for
/// the subscribe duration to end, and writes the report.
pub async fn run(load: LoadConfig, subscribe: SubscribeConfig) -> Result<()> {
  let started = Instant::now();
  let measure_from_us = now_micros() + load.measure_from * 1_000_000;
  let duration = subscribe.duration;
  let probing = load.sessions.saturating_sub(load.controls);

  let mut viewers = Vec::new();
  for index in 0..load.sessions {
    if load.ramp > 0 && index > 0 && index % load.ramp == 0 {
      tokio::time::sleep(Duration::from_secs(1)).await;
    }

    let recorder = Arc::new(SessionRecorder::new(measure_from_us));
    let control = index < load.controls;
    let mut config = subscribe.clone();
    config.perf = Some(recorder.clone());
    // Sessions started later stop at the same moment as the first ones.
    config.duration = duration.saturating_sub(started.elapsed().as_secs()).max(1);
    config.probe = match config.probe.take() {
      Some(mut probe) if !control => {
        let slot = index - load.controls;
        probe.start_at = Some(first_probe(
          started,
          probe.after,
          probe.every,
          load.schedule,
          slot,
          probing,
        ));
        probe.session = Some(recorder.clone());
        Some(probe)
      }
      _ => None,
    };

    let (server, transport, insecure) =
      (load.server.clone(), load.transport, load.no_cert_validation);
    let task = tokio::spawn(async move {
      match MoqConnection::establish(&server, insecure, transport)
        .await
        .map(|(c, _)| c)
      {
        Ok(moq) => match subscriber::run(moq, config).await {
          Ok(()) => Outcome::Served,
          Err(e) => {
            warn!("Session {index} ended with an error: {e:#}");
            Outcome::EndedWithError
          }
        },
        Err(e) => {
          warn!("Session {index} could not connect: {e:#}");
          Outcome::ConnectFailed
        }
      }
    });
    viewers.push((index, control, recorder, task));
  }

  let mut outcomes = Vec::new();
  for (index, control, recorder, task) in viewers {
    let outcome = task.await.unwrap_or(Outcome::EndedWithError);
    outcomes.push((index, control, recorder, outcome));
  }

  let mut report = build_report(&outcomes, started.elapsed().as_secs_f64());
  report["measure_from_us"] = json!(measure_from_us);
  info!("Load report: {}", report["sessions"]);
  if let Some(path) = &load.report {
    std::fs::write(path, serde_json::to_string_pretty(&report)?)?;
  }
  Ok(())
}

/// How a session ended.
#[derive(Clone, Copy, PartialEq, Debug)]
enum Outcome {
  Served,
  EndedWithError,
  ConnectFailed,
}

/// When a probing viewer's first probe starts: `after` seconds into the run for
/// every viewer at once, or spread evenly over one probe interval from then.
fn first_probe(
  started: Instant,
  after: u64,
  every: u64,
  schedule: ProbeSchedule,
  slot: u32,
  slots: u32,
) -> Instant {
  let first = started + Duration::from_secs(after);
  match schedule {
    ProbeSchedule::Aligned => first,
    ProbeSchedule::Staggered => first + Duration::from_secs(every) * slot / slots.max(1),
  }
}

/// Objects missing from the groups between the first and the last received, which
/// the measured window may have cut. A group holds as many objects as the fullest
/// one received.
fn lost(groups: &BTreeMap<u64, (u64, u64)>) -> u64 {
  let (Some(&first), Some(&last)) = (groups.keys().next(), groups.keys().next_back()) else {
    return 0;
  };
  let per_group = groups
    .values()
    .map(|&(_, largest)| largest + 1)
    .max()
    .unwrap_or(0);

  (first + 1..last)
    .map(|group| {
      let received = groups.get(&group).map_or(0, |&(received, _)| received);
      per_group - received.min(per_group)
    })
    .sum()
}

fn latency(sorted: &[u64]) -> Value {
  json!({
    "count": sorted.len(),
    "p50": percentile(sorted, 0.50),
    "p95": percentile(sorted, 0.95),
    "p99": percentile(sorted, 0.99),
    "max": sorted.last().copied(),
  })
}

/// The run's totals, as before per-viewer counts, and each viewer's own.
fn build_report(outcomes: &[(u32, bool, Arc<SessionRecorder>, Outcome)], elapsed_s: f64) -> Value {
  let count = |outcome: Outcome| outcomes.iter().filter(|o| o.3 == outcome).count();
  let mut all_latencies = Vec::new();
  let (mut objects, mut bytes, mut lost_objects, mut without_timestamp) = (0, 0, 0, 0);
  let mut viewers = Vec::new();

  for (index, control, recorder, outcome) in outcomes {
    let stats = recorder.stats.lock().unwrap();
    let mut latencies = stats.latencies_us.clone();
    latencies.sort_unstable();
    let viewer_lost = lost(&stats.groups);

    objects += stats.objects;
    bytes += stats.bytes;
    lost_objects += viewer_lost;
    without_timestamp += stats.without_timestamp;
    all_latencies.extend_from_slice(&latencies);
    viewers.push(json!({
      "index": index,
      "control": control,
      "outcome": format!("{outcome:?}"),
      "objects": stats.objects,
      "bytes": stats.bytes,
      "lost": viewer_lost,
      "objects_without_timestamp": stats.without_timestamp,
      "latency_us": latency(&latencies),
      "probes": stats.probes,
      "probes_refused": stats.probes_refused,
      "probes_failed": stats.probes_failed,
    }));
  }
  all_latencies.sort_unstable();

  json!({
    "sessions": {
      "attempted": outcomes.len(),
      "connected": outcomes.len() - count(Outcome::ConnectFailed),
      "failed": count(Outcome::ConnectFailed),
      "ended_with_error": count(Outcome::EndedWithError),
    },
    "elapsed_s": elapsed_s,
    "objects": objects,
    "bytes": bytes,
    "objects_per_s": objects as f64 / elapsed_s,
    "bytes_per_s": bytes as f64 / elapsed_s,
    // Objects missing within the groups each viewer received
    "gaps": lost_objects,
    "objects_without_timestamp": without_timestamp,
    "latency_us": latency(&all_latencies),
    "viewers": viewers,
  })
}

/// The nearest-rank percentile of sorted values; `None` when there are none.
fn percentile(sorted: &[u64], q: f64) -> Option<u64> {
  if sorted.is_empty() {
    return None;
  }
  let rank = ((q * sorted.len() as f64).ceil() as usize).clamp(1, sorted.len());
  Some(sorted[rank - 1])
}

#[cfg(test)]
mod tests {
  use super::*;

  #[test]
  fn percentile_uses_nearest_rank() {
    let values: Vec<u64> = (1..=100).collect();
    assert_eq!(percentile(&values, 0.50), Some(50));
    assert_eq!(percentile(&values, 0.99), Some(99));
    assert_eq!(percentile(&values, 1.0), Some(100));
    assert_eq!(percentile(&[], 0.5), None);
  }

  #[test]
  fn counts_media_but_not_probe_objects() {
    let recorder = Arc::new(SessionRecorder::new(0));
    let stamped = vec![send_timestamp().unwrap()];
    recorder.record(2, &Location::new(7, 0), 100, Some(&stamped));
    recorder.record(2, &Location::new(7, 1), 50, None);
    recorder.record(
      crate::probe::FIRST_REQUEST_ID,
      &Location::new(0, 0),
      1000,
      Some(&stamped),
    );
    recorder.probe(&json!({ "refused": "ExcessiveLoad" }));
    let report = build_report(&[(0, false, recorder, Outcome::Served)], 1.0);
    let viewer = &report["viewers"][0];
    assert_eq!(viewer["objects"], 2);
    assert_eq!(viewer["bytes"], 150);
    assert_eq!(viewer["objects_without_timestamp"], 1);
    assert_eq!(viewer["latency_us"]["count"], 1);
    assert_eq!(viewer["probes_refused"], 1);
    assert_eq!(report["sessions"]["connected"], 1);
  }

  #[test]
  fn warm_up_objects_are_not_counted() {
    let recorder = SessionRecorder::new(now_micros() + 60_000_000);
    recorder.record(2, &Location::new(0, 0), 100, None);
    assert_eq!(recorder.stats.lock().unwrap().objects, 0);
  }

  #[test]
  fn lost_counts_missing_objects_and_groups_inside_the_window() {
    // Groups of 3: group 10 is cut by the window, 11 misses one, 12 is missing, 13 is the edge
    let groups = BTreeMap::from([(10, (1, 2)), (11, (2, 2)), (13, (1, 0))]);
    assert_eq!(lost(&groups), 1 + 3);
    assert_eq!(lost(&BTreeMap::new()), 0);
  }

  #[test]
  fn staggered_probes_spread_over_one_interval() {
    let started = Instant::now();
    let at = |schedule, slot| first_probe(started, 20, 10, schedule, slot, 4) - started;
    assert_eq!(at(ProbeSchedule::Aligned, 3), Duration::from_secs(20));
    assert_eq!(at(ProbeSchedule::Staggered, 0), Duration::from_secs(20));
    assert_eq!(at(ProbeSchedule::Staggered, 2), Duration::from_secs(25));
  }
}
