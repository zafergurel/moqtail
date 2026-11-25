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

//! What a probe sender allows: the size of one probe, and how many run at once.

use crate::Rejection;
use crate::shape::{Pace, Shape};
use std::collections::{HashMap, VecDeque};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

/// Limits on a single probe. A probe over one of them can never run at this sender.
#[derive(Debug, Clone, PartialEq)]
pub struct ProbeLimits {
  pub max_duration: Duration,
  pub max_bytes: u64,
  /// Bits per second. Also the rate a greedy probe is held to.
  pub max_rate: u64,
  /// Bytes of the largest object, which is the first of a group.
  pub max_object_size: u64,
  /// Objects per second, which bounds the work a probe costs the sender per byte.
  pub max_object_rate: u64,
  pub allow_greedy: bool,
}

impl Default for ProbeLimits {
  fn default() -> Self {
    Self {
      max_duration: Duration::from_secs(5),
      max_bytes: 10_000_000,
      max_rate: 50_000_000,
      max_object_size: 1 << 20,
      max_object_rate: 1000,
      allow_greedy: true,
    }
  }
}

impl ProbeLimits {
  /// Refuses a probe that is larger than these limits. Nothing is clamped: a
  /// receiver that measured a smaller probe than it asked for would draw the wrong
  /// conclusion.
  pub fn check(&self, shape: &Shape) -> Result<(), Rejection> {
    let exceeds =
      |field: &str, limit: u64| Err(Rejection::PerProbeLimit(format!("{field} exceeds {limit}")));

    match shape.pace {
      Pace::Paced { rate, object_rate } => {
        if rate > self.max_rate {
          return exceeds("r", self.max_rate);
        }
        if object_rate > self.max_object_rate as f64 {
          return exceeds("f", self.max_object_rate);
        }
      }
      Pace::Greedy if !self.allow_greedy => {
        return Err(Rejection::PerProbeLimit(
          "greedy probes are not accepted".to_string(),
        ));
      }
      Pace::Greedy => {}
    }
    if shape.key_object_size() > self.max_object_size {
      return exceeds("object size", self.max_object_size);
    }
    if shape.bytes > self.max_bytes {
      return exceeds("b", self.max_bytes);
    }
    if shape
      .duration
      .is_some_and(|duration| duration > self.max_duration)
    {
      return exceeds("d", self.max_duration.as_millis() as u64);
    }

    Ok(())
  }

  /// How long a probe of `shape` may run: its own duration, or the maximum for a
  /// greedy probe that names none.
  pub fn deadline(&self, shape: &Shape) -> Duration {
    shape.duration.unwrap_or(self.max_duration)
  }
}

/// Limits on probes running together. A probe refused by one of them can succeed later.
#[derive(Debug, Clone, PartialEq)]
pub struct LoadLimits {
  /// Probes one session may run at once.
  pub session_concurrent: usize,
  /// Time a session waits between the end of one probe and the start of the next.
  pub session_min_gap: Duration,
  /// Probe bytes one session may ask for within `session_window`.
  pub session_bytes: u64,
  pub session_window: Duration,
  /// Probes all sessions together may run at once.
  pub total_concurrent: usize,
  /// Bits per second all running probes together may be sent at.
  pub total_rate: u64,
}

impl Default for LoadLimits {
  fn default() -> Self {
    Self {
      session_concurrent: 1,
      session_min_gap: Duration::from_secs(1),
      session_bytes: 50_000_000,
      session_window: Duration::from_secs(60),
      total_concurrent: 64,
      total_rate: 500_000_000,
    }
  }
}

/// A probe refused for load, with the time after which it is expected to succeed.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LoadLimit {
  pub reason: &'static str,
  pub retry_after: Duration,
}

/// Counts the probes of one sender, for all its sessions.
pub struct Admission {
  limits: LoadLimits,
  /// The rate a greedy probe counts as, since it has none of its own.
  greedy_rate: u64,
  state: Mutex<State>,
}

#[derive(Default)]
struct State {
  running: usize,
  rate: u64,
  sessions: HashMap<u64, Session>,
}

#[derive(Default)]
struct Session {
  running: usize,
  ended: Option<Instant>,
  /// The bytes of each probe admitted within the window, oldest first.
  admitted: VecDeque<(Instant, u64)>,
}

/// One admitted probe. Dropping it ends the probe for the limits.
pub struct Permit {
  admission: Arc<Admission>,
  session: u64,
  rate: u64,
}

impl Admission {
  pub fn new(limits: LoadLimits, greedy_rate: u64) -> Self {
    Self {
      limits,
      greedy_rate,
      state: Mutex::default(),
    }
  }

  /// Admits a probe of `shape` for `session`, or says when to try again. A probe
  /// counts its whole byte budget when it is admitted, whether or not it runs to the end.
  pub fn admit(
    self: &Arc<Self>,
    session: u64,
    shape: &Shape,
    now: Instant,
  ) -> Result<Permit, LoadLimit> {
    let limits = &self.limits;
    let rate = shape.rate().unwrap_or(self.greedy_rate);
    let refuse = |reason, retry_after| {
      Err(LoadLimit {
        reason,
        retry_after,
      })
    };

    let mut state = self.state.lock().unwrap();
    state.forget_idle(now, limits);

    if state.running >= limits.total_concurrent {
      return refuse("too many probes are running", limits.session_min_gap);
    }
    if state.rate + rate > limits.total_rate {
      return refuse(
        "probes are using all the rate allowed",
        limits.session_min_gap,
      );
    }

    let entry = state.sessions.entry(session).or_default();
    if entry.running >= limits.session_concurrent {
      return refuse("a probe is already running", limits.session_min_gap);
    }
    let waited = entry
      .ended
      .map(|ended| now.saturating_duration_since(ended));
    if let Some(waited) = waited.filter(|&waited| waited < limits.session_min_gap) {
      return refuse(
        "too soon after the last probe",
        limits.session_min_gap - waited,
      );
    }
    let used: u64 = entry.admitted.iter().map(|&(_, bytes)| bytes).sum();
    if used + shape.bytes > limits.session_bytes {
      let oldest = entry.admitted.front().map_or(now, |&(at, _)| at);
      let retry_after = (oldest + limits.session_window).saturating_duration_since(now);
      return refuse("the session's probe byte budget is used up", retry_after);
    }

    entry.running += 1;
    entry.admitted.push_back((now, shape.bytes));
    state.running += 1;
    state.rate += rate;

    Ok(Permit {
      admission: self.clone(),
      session,
      rate,
    })
  }
}

impl State {
  /// Drops what no limit looks at any more, so a session that left costs nothing.
  fn forget_idle(&mut self, now: Instant, limits: &LoadLimits) {
    self.sessions.retain(|_, session| {
      while session
        .admitted
        .front()
        .is_some_and(|&(at, _)| now.saturating_duration_since(at) >= limits.session_window)
      {
        session.admitted.pop_front();
      }

      let resting = session
        .ended
        .is_some_and(|ended| now.saturating_duration_since(ended) < limits.session_min_gap);
      session.running > 0 || resting || !session.admitted.is_empty()
    });
  }
}

impl std::fmt::Debug for Permit {
  fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
    f.debug_struct("Permit")
      .field("session", &self.session)
      .field("rate", &self.rate)
      .finish()
  }
}

impl Drop for Permit {
  fn drop(&mut self) {
    let mut state = self.admission.state.lock().unwrap();
    state.running -= 1;
    state.rate -= self.rate;

    if let Some(session) = state.sessions.get_mut(&self.session) {
      session.running -= 1;
      session.ended = Some(Instant::now());
    }
  }
}

#[cfg(test)]
mod tests {
  use super::*;
  use crate::name::parse;
  use crate::shape::resolve;

  fn shape(name: &str) -> Shape {
    resolve(&parse(name.as_bytes()).unwrap()).unwrap()
  }

  fn admission(limits: LoadLimits) -> Arc<Admission> {
    Arc::new(Admission::new(limits, 50_000_000))
  }

  #[test]
  fn a_probe_over_a_per_probe_limit_is_refused_by_name() {
    let limits = ProbeLimits::default();
    let refused = |name: &str| match limits.check(&shape(name)) {
      Err(Rejection::PerProbeLimit(reason)) => reason,
      other => panic!("{name}: {other:?}"),
    };

    assert_eq!(refused("d1000-r50000001"), "r exceeds 50000000");
    assert_eq!(refused("d5001-r300000"), "d exceeds 5000");
    assert_eq!(refused("b10000001"), "b exceeds 10000000");
    assert_eq!(refused("b5000000-s1048577"), "object size exceeds 1048576");
    assert_eq!(
      refused("d1000-g2-k1000-r40000000-s2000"),
      "object size exceeds 1048576"
    );
    assert_eq!(refused("d1000-r40000000-s100"), "f exceeds 1000");
    // Exactly at a limit is allowed.
    assert!(limits.check(&shape("d1000-r50000000-s1048576")).is_ok());
    assert!(limits.check(&shape("d5000-r300000")).is_ok());
    assert!(limits.check(&shape("b10000000")).is_ok());
  }

  #[test]
  fn greedy_probes_can_be_turned_off() {
    let limits = ProbeLimits {
      allow_greedy: false,
      ..Default::default()
    };
    assert!(limits.check(&shape("b1000")).is_err());
    assert!(limits.check(&shape("d1000-r300000")).is_ok());
  }

  #[test]
  fn a_session_runs_one_probe_at_a_time_and_rests_between_probes() {
    let admission = admission(LoadLimits::default());
    let probe = shape("d1000-r300000");
    let now = Instant::now();

    let permit = admission.admit(1, &probe, now).unwrap();
    assert_eq!(
      admission.admit(1, &probe, now).unwrap_err().reason,
      "a probe is already running"
    );
    assert!(admission.admit(2, &probe, now).is_ok());

    drop(permit);
    let ended = Instant::now();
    let early = admission
      .admit(1, &probe, ended + Duration::from_millis(400))
      .unwrap_err();
    assert_eq!(early.reason, "too soon after the last probe");
    assert!(early.retry_after <= Duration::from_millis(600));
    assert!(
      admission
        .admit(1, &probe, ended + Duration::from_secs(2))
        .is_ok()
    );
  }

  #[test]
  fn a_session_has_a_byte_budget_that_refills_as_probes_age() {
    let admission = admission(LoadLimits {
      session_min_gap: Duration::ZERO,
      session_bytes: 1_000_000,
      ..Default::default()
    });
    let probe = shape("b600000");
    let now = Instant::now();

    drop(admission.admit(1, &probe, now).unwrap());
    let refused = admission
      .admit(1, &probe, now + Duration::from_secs(10))
      .unwrap_err();
    assert_eq!(refused.retry_after, Duration::from_secs(50));
    assert!(
      admission
        .admit(1, &probe, now + Duration::from_secs(60))
        .is_ok()
    );
  }

  #[test]
  fn all_sessions_together_stay_within_the_total_limits() {
    let admission = admission(LoadLimits {
      total_concurrent: 2,
      total_rate: 60_000_000,
      ..Default::default()
    });
    let now = Instant::now();

    let _paced = admission.admit(1, &shape("d1000-r20000000"), now).unwrap();
    // A greedy probe counts as the maximum rate, so this one does not fit.
    let greedy = admission.admit(2, &shape("b1000"), now).unwrap_err();
    assert_eq!(greedy.reason, "probes are using all the rate allowed");

    let _second = admission.admit(2, &shape("d1000-r300000"), now).unwrap();
    let third = admission
      .admit(3, &shape("d1000-r300000"), now)
      .unwrap_err();
    assert_eq!(third.reason, "too many probes are running");
  }
}
