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

//! The relay plugin that serves probe tracks.
//!
//! A subscriber asks for a track under `.session/.probe` whose name describes a
//! probe, and the relay generates it for that one subscription: synthetic objects
//! at the lowest priority, each stamped with its send time, so the subscriber can
//! tell whether the link to it carries more than its media uses.
//!
//! The relay core never imports this crate. `install` registers the plugin through
//! `relay_hooks::session_tracks`, and the core hands over the requests it owns.

mod sender;

use moqtail::model::common::reason_phrase::ReasonPhrase;
use moqtail::model::control::control_message::ControlMessage;
use moqtail::model::control::request_error::RequestError;
use moqtail::model::control::subscribe::Subscribe;
use moqtail::model::control::subscribe_ok::SubscribeOk;
use moqtail::model::error::RequestErrorCode;
use moqtail::model::parameter::message_parameter::MessageParameter;
use moqtail_probe::catalog::{Preset, catalog};
use moqtail_probe::limits::{Admission, LoadLimits, Permit, ProbeLimits};
use moqtail_probe::name::{ProbeParams, is_dynamic, parse};
use moqtail_probe::shape::{Shape, resolve};
use moqtail_probe::{CATALOG_TRACK, PROBE_NAMESPACE, Rejection, SESSION_NAMESPACE};
use relay_hooks::session_tracks::{SessionPeer, SessionTracks};
use relay_hooks::settings::ProbeSettings;
use std::collections::HashMap;
use std::sync::{Arc, Mutex, Weak};
use std::time::{Duration, Instant};
use tokio::task::AbortHandle;
use tracing::info;

/// Subscriber priority of a SUBSCRIBE that names none.
const DEFAULT_SUBSCRIBER_PRIORITY: u8 = 128;

/// Starts serving probe tracks when `probe.enable` is set. An error names a preset
/// that cannot be served, and stops the relay at startup.
pub fn install(settings: &ProbeSettings) -> Result<(), String> {
  if !settings.enable {
    return Ok(());
  }

  let probes = Probes::new(settings)?;
  relay_hooks::session_tracks::install(probes);
  info!("Probe tracks are served under .session/.probe");

  Ok(())
}

struct Probes {
  /// This handler itself, for the tasks it spawns.
  this: Weak<Probes>,
  limits: ProbeLimits,
  admission: Arc<Admission>,
  presets: HashMap<Vec<u8>, ProbeParams>,
  catalog: bytes::Bytes,
  hide_limits: bool,
  /// Each request this handler took, by connection and request id, so a closed
  /// request stream stops its sender task.
  requests: Mutex<HashMap<(u64, u64), Request>>,
}

enum Request {
  Serving(AbortHandle),
  /// Kept after the task ended, so the request stream closing afterwards is still
  /// recognized as one of this handler's.
  Done(Instant),
}

/// How long a finished request is remembered. Its stream closes right after the
/// subscription ends, so this only has to outlast a slow subscriber.
const REMEMBER_DONE: Duration = Duration::from_secs(60);

/// A probe the relay refused, as the REQUEST_ERROR that says so.
#[derive(Debug)]
struct Refusal {
  code: RequestErrorCode,
  /// How long until the request can succeed; `None` when it never can.
  retry_after: Option<Duration>,
  reason: String,
}

impl Probes {
  fn new(settings: &ProbeSettings) -> Result<Arc<Self>, String> {
    let presets: Vec<Preset> = settings
      .presets
      .iter()
      .map(|(name, preset)| Preset {
        name: name.clone(),
        label: preset.label.clone(),
        probe_name: preset.probe.clone(),
      })
      .collect();
    let catalog = serde_json::to_vec(&catalog(&presets)?).map_err(|e| e.to_string())?;

    let mut by_name = HashMap::new();
    for preset in &presets {
      by_name.insert(preset.name.clone().into_bytes(), preset.params()?);
    }

    let limits = ProbeLimits {
      max_duration: settings.max_duration,
      max_bytes: settings.max_bytes,
      max_rate: settings.max_rate,
      max_object_size: settings.max_object_size,
      max_object_rate: settings.max_object_rate,
      allow_greedy: settings.allow_greedy,
    };
    let load = LoadLimits {
      session_concurrent: settings.session_concurrent,
      session_min_gap: settings.session_min_gap,
      session_bytes: settings.session_bytes_per_minute,
      session_window: Duration::from_secs(60),
      total_concurrent: settings.relay_concurrent,
      total_rate: settings.relay_total_rate,
    };

    Ok(Arc::new_cyclic(|this| Self {
      this: this.clone(),
      admission: Arc::new(Admission::new(load, limits.max_rate)),
      limits,
      presets: by_name,
      catalog: catalog.into(),
      hide_limits: settings.hide_limits,
      requests: Mutex::default(),
    }))
  }

  /// The shape of the probe `name` asks for and the permit to send it.
  fn admit(&self, name: &[u8], session: u64) -> Result<(Shape, Permit), Refusal> {
    let params = if is_dynamic(name) {
      parse(name)
    } else {
      let preset = self.presets.get(name).copied();
      preset.ok_or_else(|| Rejection::Invalid("unknown preset".to_string()))
    };

    let shape = params
      .and_then(|params| resolve(&params))
      .and_then(|shape| self.limits.check(&shape).map(|()| shape))
      .map_err(|rejection| self.never(rejection))?;

    let permit = self
      .admission
      .admit(session, &shape, Instant::now())
      .map_err(|limit| Refusal {
        code: RequestErrorCode::ExcessiveLoad,
        retry_after: Some(limit.retry_after),
        reason: limit.reason.to_string(),
      })?;

    Ok((shape, permit))
  }

  /// The refusal of a probe that can never run here. A probe track that cannot be
  /// generated does not exist, whatever the reason.
  fn never(&self, rejection: Rejection) -> Refusal {
    let reason = match rejection {
      Rejection::PerProbeLimit(_) if self.hide_limits => "probe rejected".to_string(),
      rejection => rejection.reason().to_string(),
    };

    Refusal {
      code: RequestErrorCode::DoesNotExist,
      retry_after: None,
      reason,
    }
  }

  async fn serve(self: Arc<Self>, subscribe: Subscribe, peer: Arc<dyn SessionPeer>) {
    let request_id = subscribe.request_id;
    let name = subscribe.track_name.as_bytes();
    let subscriber_priority = subscribe
      .subscribe_parameters
      .iter()
      .find_map(|parameter| match parameter {
        MessageParameter::SubscriberPriority { priority } => Some(*priority),
        _ => None,
      })
      .unwrap_or(DEFAULT_SUBSCRIBER_PRIORITY);

    if name == CATALOG_TRACK {
      let track_alias = accept(peer.as_ref(), request_id).await;
      sender::send_catalog(
        peer.as_ref(),
        track_alias,
        subscriber_priority,
        &self.catalog,
      )
      .await;
      // The catalog stays subscribed until the subscriber leaves: there is nothing
      // more to send unless the presets change, and they are fixed at startup.
      return;
    }

    let (shape, permit) = match self.admit(name, peer.connection_id()) {
      Ok(admitted) => admitted,
      Err(refusal) => {
        info!(
          "Refusing probe {} for connection {}: {}",
          String::from_utf8_lossy(name),
          peer.connection_id(),
          refusal.reason
        );
        peer.respond(request_id, refusal.into_message()).await;
        return;
      }
    };

    let track_alias = accept(peer.as_ref(), request_id).await;
    let probe = sender::Probe {
      name: String::from_utf8_lossy(name).into_owned(),
      shape,
      deadline: self.limits.deadline(&shape),
      max_rate: self.limits.max_rate,
      track_alias,
      request_id,
      subscriber_priority,
    };
    sender::send_probe(peer.as_ref(), &probe).await;

    drop(permit);
  }
}

impl SessionTracks for Probes {
  fn subscribe(&self, subscribe: Subscribe, peer: Arc<dyn SessionPeer>) -> bool {
    let namespace = &subscribe.track_namespace.fields;
    let ours = namespace.len() == 2
      && namespace[0].as_bytes() == SESSION_NAMESPACE
      && namespace[1].as_bytes() == PROBE_NAMESPACE;
    if !ours {
      return false;
    }

    let key = (peer.connection_id(), subscribe.request_id);
    let Some(probes) = self.this.upgrade() else {
      return false;
    };

    // Held across the spawn, so the task cannot mark its entry before it is there.
    let mut requests = self.requests.lock().unwrap();
    requests.retain(|_, request| match request {
      Request::Serving(_) => true,
      Request::Done(at) => at.elapsed() < REMEMBER_DONE,
    });

    let task = tokio::spawn(async move {
      probes.clone().serve(subscribe, peer).await;
      let mut requests = probes.requests.lock().unwrap();
      requests.insert(key, Request::Done(Instant::now()));
    });
    requests.insert(key, Request::Serving(task.abort_handle()));

    true
  }

  fn cancel(&self, connection_id: u64, request_id: u64) -> bool {
    let request = self
      .requests
      .lock()
      .unwrap()
      .remove(&(connection_id, request_id));

    match request {
      Some(Request::Serving(task)) => {
        // Aborting drops the sender's streams and its permit with it.
        task.abort();
        true
      }
      Some(Request::Done(_)) => true,
      None => false,
    }
  }
}

impl Refusal {
  fn into_message(self) -> ControlMessage {
    // On the wire: 0 for never, otherwise the wait in milliseconds plus one.
    let retry_interval = self
      .retry_after
      .map_or(0, |wait| wait.as_millis() as u64 + 1);
    let reason = reason_phrase(&self.reason);

    ControlMessage::RequestError(Box::new(RequestError::new(
      self.code,
      retry_interval,
      reason,
    )))
  }
}

/// `text` as a Reason Phrase, or a fixed one when it is too long to send.
fn reason_phrase(text: &str) -> ReasonPhrase {
  ReasonPhrase::try_new(text.to_string())
    .unwrap_or_else(|_| ReasonPhrase::try_new("probe".to_string()).expect("a short phrase"))
}

/// Answers the SUBSCRIBE with SUBSCRIBE_OK and returns the Track Alias it gave.
async fn accept(peer: &dyn SessionPeer, request_id: u64) -> u64 {
  let track_alias = peer.new_track_alias();
  let ok = SubscribeOk::new(track_alias, Vec::new(), Vec::new());
  peer
    .respond(request_id, ControlMessage::SubscribeOk(Box::new(ok)))
    .await;

  track_alias
}

#[cfg(test)]
mod tests {
  use super::*;
  use relay_hooks::settings::ProbePreset;

  fn probes(settings: ProbeSettings) -> Arc<Probes> {
    Probes::new(&settings).unwrap()
  }

  fn refusal(probes: &Probes, name: &str) -> RequestError {
    let Err(refusal) = probes.admit(name.as_bytes(), 1) else {
      panic!("{name} was admitted");
    };
    match refusal.into_message() {
      ControlMessage::RequestError(error) => *error,
      other => panic!("{other:?}"),
    }
  }

  #[test]
  fn a_probe_that_can_never_run_does_not_exist_and_one_refused_for_load_can_be_retried() {
    let probes = probes(ProbeSettings::default());

    let invalid = refusal(&probes, "d1000-k5-r300000");
    assert_eq!(invalid.error_code, RequestErrorCode::DoesNotExist);
    assert_eq!(invalid.retry_interval, 0);

    let too_large = refusal(&probes, "d9000-r300000");
    assert_eq!(too_large.error_code, RequestErrorCode::DoesNotExist);
    assert_eq!(too_large.reason_phrase.as_str(), "d exceeds 5000");

    let _running = probes.admit(b"d1000-r300000", 1).unwrap();
    let busy = refusal(&probes, "d1000-r300000");
    assert_eq!(busy.error_code, RequestErrorCode::ExcessiveLoad);
    // The wait in milliseconds plus one, so that zero keeps meaning never.
    assert_eq!(busy.retry_interval, 1001);
  }

  #[test]
  fn limits_can_be_kept_out_of_the_answer() {
    let probes = probes(ProbeSettings {
      hide_limits: true,
      ..Default::default()
    });
    assert_eq!(
      refusal(&probes, "d9000-r300000").reason_phrase.as_str(),
      "probe rejected"
    );
    // What is wrong with a malformed name is no secret.
    assert_eq!(
      refusal(&probes, "d1000").reason_phrase.as_str(),
      "a greedy probe needs b"
    );
  }

  #[test]
  fn a_preset_is_served_under_its_name_and_a_bad_one_stops_the_relay_at_startup() {
    let preset = |probe: &str| ProbePreset {
      probe: probe.to_string(),
      label: None,
    };
    let with = |name: &str, probe: &str| ProbeSettings {
      presets: [(name.to_string(), preset(probe))].into(),
      ..Default::default()
    };

    let probes = probes(with("sd-check", "d1000-f30-g30-r1000000"));
    let (shape, _permit) = probes.admit(b"sd-check", 1).unwrap();
    assert_eq!(shape.rate(), Some(1_000_000));
    assert!(String::from_utf8_lossy(&probes.catalog).contains("sd-check"));

    assert!(Probes::new(&with("d1000", "d1000-r1000000")).is_err());
    assert!(Probes::new(&with("broken", "r1000000")).is_err());
  }
}
