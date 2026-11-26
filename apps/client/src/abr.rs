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

//! Moves a subscription up and down a ladder of renditions as the link changes.
//!
//! Live media arrives at its own bitrate whatever the link could carry, so its
//! receive rate says when the link is too small but never when it has room. Going
//! down is judged from the live objects: a queue building up, or the media falling
//! behind. Going up is judged by a paced probe for the next rung, or, without
//! probes, by a calm spell. Every switch is a SUBSCRIBE with SWITCH_FROM.

use crate::perf::now_micros;
use crate::probe::{Recorder, probe};
use crate::routing::{Router, Window};
use crate::subscriber::{subscribe_track, watch_until_done};
use anyhow::Result;
use clap::ValueEnum;
use moqtail::model::control::constant::{GroupOrder, SwitchMode};
use moqtail::model::parameter::location_filter::LocationFilter;
use moqtail::model::parameter::message_parameter::MessageParameter;
use moqtail::transport::connection::TransportConnection;
use moqtail_probe::measure::Sample;
use serde_json::{Value, json};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};
use tokio::task::JoinHandle;
use tracing::warn;

#[derive(Debug, Clone, Copy, PartialEq, Eq, ValueEnum)]
pub enum Method {
  /// Up one rung after a calm spell; what a player without probes can do.
  None,
  /// Up one rung when a paced probe for the difference arrives intact.
  Paced,
}

#[derive(Clone)]
pub struct AbrConfig {
  /// Bitrates of the renditions, lowest first; rung `b` is the track `r<b>`.
  pub ladder: Vec<u64>,
  pub method: Method,
  /// Duration of each paced probe, ms.
  pub probe_ms: u64,
  /// Seconds the session lasts.
  pub duration: u64,
  pub namespace: String,
  pub priority: u8,
  pub group_order: GroupOrder,
}

/// Shaka's `abr.switchInterval`: at least this long before going up again.
const HOLD: Duration = Duration::from_secs(8);
/// Going down waits only until the rung switched to has started: live media
/// cannot ride out a queue on a buffer the way Shaka's segments do.
const DOWN_HOLD: Duration = Duration::from_secs(2);
/// A switch takes effect at the next group, at most this long after it is asked for.
const GROUP: Duration = Duration::from_secs(1);
/// WebRTC probes this often while the sender is application-limited.
const PROBE_EVERY: Duration = Duration::from_secs(5);
/// Each failed probe from a rung doubles the wait before the next, up to this. A
/// link that keeps failing is likely flat, and every probe costs a queue there.
const PROBE_BACKOFF_MAX: Duration = Duration::from_secs(40);
/// Without probes, this long without congestion before going up.
const CALM: Duration = Duration::from_secs(10);
/// Headers on top of a rung's bitrate. Live media runs a few percent under its
/// nominal bitrate, so a probe of exactly N − L passes on a link of exactly N, where
/// N's headers then do not fit.
const OVERHEAD: f64 = 1.04;
/// A paced probe passes when this share of its send rate arrives.
const UNSATURATED: f64 = 0.95;
/// Live delay this far above the lowest seen means a queue is building.
const QUEUE_MS: f64 = 150.0;
/// A probe starts only on a link this clear: probing a link that is already
/// queueing hides the queue behind the probe's own.
const CLEAR_MS: f64 = 50.0;
/// The media falls behind when it arrives at less than this share of its bitrate.
/// The media runs a few percent under its nominal bitrate, and a 2 s window of it
/// jitters, so this leaves a wide margin; a queue building trips sooner anyway.
const BEHIND: f64 = 0.8;
/// Going down picks the highest rung within this share of the live receive rate.
const DOWN_SHARE: f64 = 0.85;
/// The live receive rate is read over this window.
const RATE_WINDOW: Duration = Duration::from_secs(2);
/// The live delay is read over this window.
const DELAY_WINDOW: Duration = Duration::from_millis(500);
/// A probe's own queue drains within this long of its end; congestion read then is
/// the probe's, not the link's.
const PROBE_DRAIN: Duration = Duration::from_secs(1);
/// A probe still running this long after its duration is stuck on a link that
/// collapsed, and congestion counts again.
const PROBE_OVERRUN: Duration = Duration::from_secs(2);
const TICK: Duration = Duration::from_millis(250);
/// Request IDs of switches start here, clear of the probes' and the first SUBSCRIBE's.
const FIRST_SWITCH_ID: u64 = 10_000;
const FIRST_PROBE_ID: u64 = 100;

pub fn track_name(bitrate: u64) -> String {
  format!("r{bitrate}")
}

/// Runs the ladder from its lowest rung, which request 0 subscribed to, until the
/// session's duration is up.
pub async fn run(
  connection: Arc<TransportConnection>,
  router: Arc<Mutex<Router>>,
  recorder: Arc<Recorder>,
  config: AbrConfig,
) {
  let started = Instant::now();
  let deadline = started + Duration::from_secs(config.duration);
  let mut rung = 0;
  let mut request_id = 0;
  let mut next_switch_id = FIRST_SWITCH_ID;
  let mut next_probe_id = FIRST_PROBE_ID;
  let mut switched = started;
  let mut congested = started;
  // The probe in flight, the rung it was sent from, and when.
  let mut probing: Option<(JoinHandle<Value>, usize, Instant)> = None;
  let mut probed: Option<Instant> = None;
  let mut probe_wait = PROBE_EVERY;
  let mut drained = started;
  // After going down, the queue the higher rung left drains first.
  let mut recovering = false;
  let mut lowest_delay_ms = f64::INFINITY;

  while Instant::now() < deadline {
    tokio::time::sleep(TICK).await;

    let now_us = now_micros();
    let bitrate = config.ladder[rung];
    let rate = receive_rate(&recorder.live_since(now_us - RATE_WINDOW.as_micros() as u64));
    let delay_ms = median_delay_ms(&recorder.live_since(now_us - DELAY_WINDOW.as_micros() as u64));
    // Congestion read while a probe or its queue is on the link is the probe's.
    let probe_limit = Duration::from_millis(config.probe_ms) + PROBE_OVERRUN;
    let draining = probing
      .as_ref()
      .is_some_and(|(_, _, started)| started.elapsed() < probe_limit)
      || Instant::now() < drained;
    if let Some(delay_ms) = delay_ms
      && !draining
    {
      lowest_delay_ms = lowest_delay_ms.min(delay_ms);
    }
    let queue_ms = delay_ms.map(|delay_ms| delay_ms - lowest_delay_ms);
    if queue_ms.is_some_and(|queue_ms| queue_ms <= QUEUE_MS) {
      recovering = false;
    }

    let queueing = !draining && !recovering && queue_ms.is_some_and(|queue_ms| queue_ms > QUEUE_MS);
    let behind =
      !draining && switched.elapsed() >= RATE_WINDOW + GROUP && rate < BEHIND * bitrate as f64;
    if queueing || behind {
      congested = Instant::now();
    }

    let mut probe_passed = None;
    if let Some((task, from, _)) = probing.take_if(|(task, _, _)| task.is_finished()) {
      let summary = task
        .await
        .unwrap_or_else(|error| json!({ "error": error.to_string() }));
      drained = Instant::now() + PROBE_DRAIN;
      if from == rung && passed(&summary) {
        probe_passed = Some(summary);
      } else if from == rung {
        probe_wait = (probe_wait * 2).min(PROBE_BACKOFF_MAX);
      }
    }

    let target = if queueing || behind {
      if rung == 0 || switched.elapsed() < DOWN_HOLD {
        continue;
      }
      let fits = config
        .ladder
        .iter()
        .rposition(|&rung_bitrate| rung_bitrate as f64 <= DOWN_SHARE * rate)
        .unwrap_or(0);
      Some((fits.min(rung - 1), "down", Value::Null))
    } else if rung + 1 == config.ladder.len() || switched.elapsed() < HOLD {
      None
    } else {
      match config.method {
        Method::None if congested.elapsed() >= CALM => Some((rung + 1, "up-calm", Value::Null)),
        Method::None => None,
        Method::Paced => match probe_passed {
          Some(summary) => Some((rung + 1, "up-probe", summary)),
          None => {
            let clear = queue_ms.is_some_and(|queue_ms| queue_ms < CLEAR_MS);
            if clear
              && probing.is_none()
              && probed.is_none_or(|probed| probed.elapsed() >= probe_wait)
            {
              probed = Some(Instant::now());
              let name = format!(
                "d{}-r{}",
                config.probe_ms,
                probe_rate(bitrate, config.ladder[rung + 1])
              );
              let (connection, router, recorder) =
                (connection.clone(), router.clone(), recorder.clone());
              let request_id = next_probe_id;
              next_probe_id += 2;
              let task = tokio::spawn(async move {
                run_probe(&connection, &router, &recorder, &name, request_id).await
              });
              probing = Some((task, rung, Instant::now()));
            }
            None
          }
        },
      }
    };
    let Some((to, reason, probe)) = target else {
      continue;
    };

    let to_id = next_switch_id;
    next_switch_id += 2;
    match switch(
      &connection,
      &router,
      &config,
      request_id,
      to_id,
      config.ladder[to],
    )
    .await
    {
      Ok(()) => {
        recorder.switch(&json!({
          "at_us": now_micros(),
          "t_ms": started.elapsed().as_millis() as u64,
          "from": bitrate,
          "to": config.ladder[to],
          "reason": reason,
          "receive_rate": rate.round(),
          "queue_ms": queue_ms,
          "probe": probe,
        }));
        recovering = to < rung;
        rung = to;
        // A new rung probes for a different step, so it starts from the short wait.
        probe_wait = PROBE_EVERY;
        request_id = to_id;
        switched = Instant::now();
      }
      Err(error) => warn!("Switch to {} failed: {error:#}", config.ladder[to]),
    }
  }
}

/// Runs one probe and logs its summary.
async fn run_probe(
  connection: &Arc<TransportConnection>,
  router: &Mutex<Router>,
  recorder: &Recorder,
  name: &str,
  request_id: u64,
) -> Value {
  let summary = probe(connection, router, recorder, name, request_id).await;
  let mut summary = summary.unwrap_or_else(|error| json!({ "error": format!("{error:#}") }));
  summary["name"] = json!(name);
  summary["request_id"] = json!(request_id);
  recorder.summary(&summary);
  summary
}

/// The probe rate that tests room for `next` and its headers on top of `current`.
fn probe_rate(current: u64, next: u64) -> u64 {
  (next as f64 * OVERHEAD).ceil() as u64 - current
}

/// The WebRTC rule: the probe arrived at nearly the rate it was sent.
fn passed(summary: &Value) -> bool {
  let send = summary["send_rate"].as_f64();
  let receive = summary["receive_rate"].as_f64();
  matches!((send, receive), (Some(send), Some(receive)) if send > 0.0 && receive >= UNSATURATED * send)
}

/// Switches from the subscription `from_id` to the track of `bitrate`.
async fn switch(
  connection: &Arc<TransportConnection>,
  router: &Mutex<Router>,
  config: &AbrConfig,
  from_id: u64,
  to_id: u64,
  bitrate: u64,
) -> Result<()> {
  let name = track_name(bitrate);
  let filters = vec![MessageParameter::new_location_filter(
    LocationFilter::NextObject,
  )];
  let (alias, largest, stream) = subscribe_track(
    connection,
    &config.namespace,
    &name,
    to_id,
    config.priority,
    config.group_order,
    true,
    filters.clone(),
    Some(MessageParameter::new_switch_from(
      from_id,
      SwitchMode::Hard,
      false,
    )),
  )
  .await?;

  let label = format!("req={to_id}({name})");
  router.lock().unwrap().add(
    to_id,
    label.clone(),
    alias,
    Window::from_parameters(&filters, largest.as_ref()),
  );
  tokio::spawn(watch_until_done(stream, label));
  Ok(())
}

/// Bits per second over the receive window, counting from its start.
fn receive_rate(samples: &[Sample]) -> f64 {
  let bytes: u64 = samples.iter().map(|sample| sample.bytes).sum();
  bytes as f64 * 8.0 / RATE_WINDOW.as_secs_f64()
}

/// The median one-way delay, in ms, with the two clocks' offset in it.
fn median_delay_ms(samples: &[Sample]) -> Option<f64> {
  let mut delays: Vec<f64> = samples
    .iter()
    .map(|sample| (sample.received as f64 - sample.sent as f64) / 1000.0)
    .collect();
  if delays.is_empty() {
    return None;
  }

  delays.sort_by(f64::total_cmp);
  Some(delays[delays.len() / 2])
}

#[cfg(test)]
mod tests {
  use super::*;

  #[test]
  fn a_probe_passes_when_nearly_all_of_it_arrives() {
    assert!(passed(&json!({ "send_rate": 3e6, "receive_rate": 2.9e6 })));
    assert!(!passed(&json!({ "send_rate": 3e6, "receive_rate": 2.7e6 })));
    assert!(!passed(&json!({ "refused": "Excessive" })));
  }

  #[test]
  fn a_probe_covers_the_next_rungs_headers() {
    assert_eq!(probe_rate(1_000_000, 2_000_000), 1_080_000);
    assert_eq!(probe_rate(4_000_000, 8_000_000), 4_320_000);
  }

  #[test]
  fn the_median_delay_ignores_one_late_object() {
    let sample = |delay_ms: u64| Sample {
      sent: 1_000_000,
      received: 1_000_000 + delay_ms * 1000,
      bytes: 1000,
    };
    let samples = [sample(10), sample(12), sample(500)];

    assert_eq!(median_delay_ms(&samples), Some(12.0));
    assert_eq!(median_delay_ms(&[]), None);
  }
}
