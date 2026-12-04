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

//! Runs probe tracks beside a subscription and records what arrives.
//!
//! A probe is a subscription to a synthetic track the relay generates, whose name
//! describes it. The objects of every subscription are written to a CSV file as
//! they arrive, and each probe ends with one JSON line: what was asked for, what
//! arrived, and what that says about the link.

use crate::perf::now_micros;
use crate::routing::{Router, Window};
use crate::subscriber::{Refused, subscribe_track};
use anyhow::{Context, Result};
use moqtail::model::control::constant::GroupOrder;
use moqtail::model::control::control_message::ControlMessage;
use moqtail::transport::connection::TransportConnection;
use moqtail_probe::measure::{Sample, measure};
use moqtail_probe::name::{is_dynamic, parse};
use moqtail_probe::shape::{Shape, resolve};
use serde_json::{Value, json};
use std::collections::{HashMap, VecDeque};
use std::fs::File;
use std::io::{BufWriter, Write};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};
use tracing::{info, warn};

const NAMESPACE: &str = ".session/.probe";
/// The lowest: with the relay's lowest publisher priority, a probe takes only what
/// the media leaves over.
const SUBSCRIBER_PRIORITY: u8 = 255;
/// Request IDs of probes start here, clear of the ones the subscriptions use.
pub(crate) const FIRST_REQUEST_ID: u64 = 100;
/// A probe whose objects stopped arriving for this long after the relay ended it
/// has delivered all it will.
const QUIET: Duration = Duration::from_secs(1);
/// However slow the link, a probe is given up on this long after the relay ended it.
const GIVE_UP: Duration = Duration::from_secs(10);
/// Live arrivals older than this are dropped from the window `live_since` reads.
const LIVE_WINDOW_US: u64 = 5_000_000;

#[derive(Clone)]
pub struct ProbeConfig {
  /// Probe names, run in turn.
  pub names: Vec<String>,
  /// Seconds after subscribing that the first probe starts.
  pub after: u64,
  /// Seconds from the start of one probe to the start of the next.
  pub every: u64,
  /// Probes to run; 0 runs each name once.
  pub count: u64,
  /// The CSV file of objects; the probe summaries go beside it as `<file>.probes.jsonl`.
  pub log: Option<String>,
  /// When the first probe starts, in place of `after`; a load test sets it per viewer.
  pub start_at: Option<Instant>,
  /// The load-test viewer whose probes these are, to count them.
  pub session: Option<Arc<crate::perf::SessionRecorder>>,
}

/// Where arriving objects are written, and where the samples of the probe in
/// flight collect.
pub struct Recorder {
  started: Instant,
  objects: Option<Mutex<BufWriter<File>>>,
  summaries: Option<Mutex<File>>,
  switches: Option<Mutex<File>>,
  probes: Mutex<HashMap<u64, Arrivals>>,
  /// The recent objects of every subscription that is not a probe.
  live: Mutex<VecDeque<Sample>>,
}

#[derive(Default)]
struct Arrivals {
  samples: Vec<Sample>,
  last: Option<Instant>,
}

impl Recorder {
  pub fn new(log: Option<&str>) -> Result<Arc<Self>> {
    let (objects, summaries, switches) = match log {
      Some(path) => {
        let mut objects = BufWriter::new(File::create(path).with_context(|| path.to_string())?);
        writeln!(
          objects,
          "received_us,elapsed_us,request_id,subscription,group,object,bytes,sent_us"
        )?;
        let summaries = format!("{path}.probes.jsonl");
        let summaries = File::create(&summaries).with_context(|| summaries.clone())?;
        let switches = format!("{path}.switches.jsonl");
        let switches = File::create(&switches).with_context(|| switches.clone())?;
        (
          Some(Mutex::new(objects)),
          Some(Mutex::new(summaries)),
          Some(Mutex::new(switches)),
        )
      }
      None => (None, None, None),
    };

    Ok(Arc::new(Self {
      started: Instant::now(),
      objects,
      summaries,
      switches,
      probes: Mutex::default(),
      live: Mutex::default(),
    }))
  }

  /// Records one object of the subscription `request_id`. `sent` is the send time
  /// the object carries, if it carries one.
  pub fn object(
    &self,
    request_id: u64,
    label: &str,
    group: u64,
    object: u64,
    bytes: usize,
    sent: Option<u64>,
  ) {
    let received = now_micros();

    if let Some(sent) = sent {
      let sample = Sample {
        sent,
        received,
        bytes: bytes as u64,
      };
      match self.probes.lock().unwrap().get_mut(&request_id) {
        Some(arrivals) => {
          arrivals.samples.push(sample);
          arrivals.last = Some(Instant::now());
        }
        None => {
          let mut live = self.live.lock().unwrap();
          live.push_back(sample);
          while live
            .front()
            .is_some_and(|oldest| oldest.received + LIVE_WINDOW_US < received)
          {
            live.pop_front();
          }
        }
      }
    }

    if let Some(objects) = &self.objects {
      let elapsed = self.started.elapsed().as_micros();
      let sent = sent.map_or(String::new(), |sent| sent.to_string());
      // A full disk loses rows, not the run.
      let _ = writeln!(
        objects.lock().unwrap(),
        "{received},{elapsed},{request_id},{label},{group},{object},{bytes},{sent}"
      );
    }
  }

  pub(crate) fn summary(&self, summary: &Value) {
    info!("Probe: {summary}");
    if let Some(summaries) = &self.summaries {
      let _ = writeln!(summaries.lock().unwrap(), "{summary}");
    }
  }

  pub(crate) fn switch(&self, switch: &Value) {
    info!("Switch: {switch}");
    if let Some(switches) = &self.switches {
      let _ = writeln!(switches.lock().unwrap(), "{switch}");
    }
  }

  /// The live objects received since `since`, in microseconds of the system clock.
  pub(crate) fn live_since(&self, since: u64) -> Vec<Sample> {
    let live = self.live.lock().unwrap();
    live
      .iter()
      .filter(|sample| sample.received >= since)
      .copied()
      .collect()
  }

  /// Bytes of the probe `request_id` that have arrived, and when the last ones did.
  fn progress(&self, request_id: u64) -> (u64, Option<Instant>) {
    let probes = self.probes.lock().unwrap();
    let Some(arrivals) = probes.get(&request_id) else {
      return (0, None);
    };

    let bytes = arrivals.samples.iter().map(|sample| sample.bytes).sum();
    (bytes, arrivals.last)
  }

  /// Writes out what is buffered. Called once, when receiving ends.
  pub fn flush(&self) {
    if let Some(objects) = &self.objects {
      let _ = objects.lock().unwrap().flush();
    }
  }
}

/// Runs the probes of `config` one after another on `connection`.
pub async fn run(
  connection: Arc<TransportConnection>,
  router: Arc<Mutex<Router>>,
  recorder: Arc<Recorder>,
  config: ProbeConfig,
) {
  let count = match config.count {
    0 => config.names.len() as u64,
    count => count,
  };
  match config.start_at {
    Some(at) => tokio::time::sleep_until(at.into()).await,
    None => tokio::time::sleep(Duration::from_secs(config.after)).await,
  }

  for index in 0..count {
    let started = Instant::now();
    let name = &config.names[index as usize % config.names.len()];
    let request_id = FIRST_REQUEST_ID + 2 * index;

    let summary = probe(&connection, &router, &recorder, name, request_id).await;
    let mut summary = summary.unwrap_or_else(|error| json!({ "error": format!("{error:#}") }));
    summary["probe"] = json!(index);
    summary["name"] = json!(name);
    summary["request_id"] = json!(request_id);
    recorder.summary(&summary);
    if let Some(session) = &config.session {
      session.probe(&summary);
    }

    if index + 1 < count {
      tokio::time::sleep(Duration::from_secs(config.every).saturating_sub(started.elapsed())).await;
    }
  }
}

/// Runs one probe to its end and returns its summary.
pub(crate) async fn probe(
  connection: &Arc<TransportConnection>,
  router: &Mutex<Router>,
  recorder: &Recorder,
  name: &str,
  request_id: u64,
) -> Result<Value> {
  // A preset's shape is the relay's to know; only a probe name can be resolved here.
  let shape: Option<Shape> = is_dynamic(name.as_bytes())
    .then(|| {
      parse(name.as_bytes())
        .and_then(|params| resolve(&params))
        .ok()
    })
    .flatten();

  recorder
    .probes
    .lock()
    .unwrap()
    .insert(request_id, Arrivals::default());
  let subscribed_us = now_micros();
  let subscribed = Instant::now();

  let subscription = subscribe_track(
    connection,
    NAMESPACE,
    name,
    request_id,
    SUBSCRIBER_PRIORITY,
    GroupOrder::Ascending,
    true,
    Vec::new(),
    None,
  )
  .await;
  let (track_alias, _, mut request_stream) = match subscription {
    Ok(subscription) => subscription,
    Err(error) => {
      recorder.probes.lock().unwrap().remove(&request_id);
      let Some(Refused(refusal)) = error.downcast_ref::<Refused>() else {
        return Err(error);
      };
      return Ok(json!({
        "subscribed_us": subscribed_us,
        "refused": format!("{:?}", refusal.error_code),
        // On the wire: 0 for never, otherwise the wait in milliseconds plus one.
        "retry_after_ms": refusal.retry_interval.checked_sub(1),
        "reason": refusal.reason_phrase.as_str(),
      }));
    }
  };
  let accepted = subscribed.elapsed();
  router.lock().unwrap().add(
    request_id,
    format!("probe={name}"),
    track_alias,
    Window::from_parameters(&[], None),
  );

  // The relay ends the subscription when it has written the probe. The objects are
  // still on their way then, behind everything of higher priority.
  let done = loop {
    match tokio::time::timeout(GIVE_UP, request_stream.next_message()).await {
      Ok(Ok(ControlMessage::PublishDone(done))) => break Some(done),
      Ok(Ok(_)) => continue,
      Ok(Err(_)) | Err(_) => break None,
    }
  };
  let ended = subscribed.elapsed();
  let (bytes_at_done, _) = recorder.progress(request_id);

  let planned = shape.map(|shape| shape.bytes);
  let waiting = Instant::now();
  loop {
    let (bytes, last) = recorder.progress(request_id);
    let complete = planned.is_some_and(|planned| bytes >= planned);
    let quiet = last.is_none_or(|last| last.elapsed() >= QUIET) && waiting.elapsed() >= QUIET;
    if complete || quiet || waiting.elapsed() >= GIVE_UP {
      break;
    }
    tokio::time::sleep(Duration::from_millis(20)).await;
  }

  let arrivals = recorder.probes.lock().unwrap().remove(&request_id);
  let samples = arrivals
    .map(|arrivals| arrivals.samples)
    .unwrap_or_default();
  let bytes: u64 = samples.iter().map(|sample| sample.bytes).sum();
  let last_arrival_ms = samples
    .last()
    .map(|sample| sample.received.saturating_sub(subscribed_us) / 1000);

  let mut summary = json!({
    "subscribed_us": subscribed_us,
    "accepted_ms": accepted.as_millis() as u64,
    "ended_ms": ended.as_millis() as u64,
    "last_arrival_ms": last_arrival_ms,
    "ended_by": done.map(|done| done.reason_phrase.as_str().to_string()),
    "target_rate": shape.and_then(|shape| shape.rate()),
    "planned_bytes": planned,
    "bytes": bytes,
    "bytes_when_ended": bytes_at_done,
    "objects": samples.len(),
  });

  match measure(&samples) {
    Some(measured) => {
      summary["send_rate"] = json!(measured.send_rate.round());
      summary["receive_rate"] = json!(measured.receive_rate.round());
      summary["estimate"] = json!(measured.estimate().map(f64::round));
      summary["pct"] = json!(measured.pct);
      summary["pdt"] = json!(measured.pdt);
      summary["delay_rise_ms"] = json!(measured.delay_rise_ms);
      summary["delay_slope_ms_per_s"] = json!(measured.delay_slope_ms_per_s);
    }
    None => warn!("Probe {name}: too few objects arrived to measure"),
  }

  Ok(summary)
}
