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

//! What a receiver learns from the objects of a probe.
//!
//! Each object carries the sender's clock at release and is stamped with the
//! receiver's clock on arrival. The two clocks are not synchronized, so nothing
//! here uses their difference as a delay: only how that difference changes over
//! the probe, and the rates each clock shows on its own.

/// One probe object as the receiver saw it. Times are microseconds on each end's
/// own clock.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Sample {
  pub sent: u64,
  pub received: u64,
  pub bytes: u64,
}

/// A stream whose delays rise in more than this share of steps is taken to be
/// sent faster than the path carries. The value pathload uses for its PCT metric.
/// On an idle path, jitter alone crosses it often, so it is a starting point for
/// tuning against measurements rather than a verdict by itself.
pub const RISING_PCT: f64 = 0.55;
/// The same for the PDT metric: the rise from start to end, over the sum of all steps.
pub const RISING_PDT: f64 = 0.4;
/// Below this share of the send rate, the receive rate shows a saturated link.
const UNSATURATED: f64 = 0.9;
/// A saturated link is estimated at this share of the receive rate, to leave headroom.
const UTILIZATION: f64 = 0.95;
/// A receive rate this many times the send rate is a measurement error, not a link.
const MAX_RATE_RATIO: f64 = 2.0;

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Measurement {
  pub objects: usize,
  pub bytes: u64,
  /// Bits per second the sender released the probe at, by its own clock.
  pub send_rate: f64,
  /// Bits per second the probe arrived at, by the receiver's clock. The first
  /// object's bytes lie before the interval, so a probe that opens with a large
  /// key object reads low here by that object's share.
  pub receive_rate: f64,
  /// Share of steps between consecutive delay medians that go up: 0.5 when the
  /// delays are unrelated, 1 when they only rise.
  pub pct: f64,
  /// Rise of the delay from the first median to the last, over the sum of the
  /// absolute steps: 0 when the delays are unrelated, 1 when they only rise.
  pub pdt: f64,
  /// Milliseconds the largest delay median lies above the first.
  pub delay_rise_ms: f64,
  /// Milliseconds the delay grows per second of sending, by a least-squares line.
  pub delay_slope_ms_per_s: f64,
}

impl Measurement {
  /// The capacity the probe saw, the way a send-side estimator judges a probe
  /// cluster: the lower of the two rates, with a margin once the receive rate
  /// shows the link was saturated. `None` when the rates contradict each other.
  pub fn estimate(&self) -> Option<f64> {
    if self.send_rate <= 0.0 || self.receive_rate / self.send_rate > MAX_RATE_RATIO {
      return None;
    }
    if self.receive_rate < UNSATURATED * self.send_rate {
      return Some(UTILIZATION * self.receive_rate);
    }

    Some(self.send_rate.min(self.receive_rate))
  }
}

/// Measures a probe from its objects in arrival order. `None` for fewer than two
/// objects, or when either clock did not advance over the probe.
pub fn measure(samples: &[Sample]) -> Option<Measurement> {
  let (first, last) = (samples.first()?, samples.last()?);
  let bytes: u64 = samples.iter().map(|sample| sample.bytes).sum();

  // A rate needs an interval, and the object at one end of it lies outside: the
  // last one sent has not been followed by anything, the first one received was
  // preceded by nothing.
  let sending = last
    .sent
    .checked_sub(first.sent)
    .filter(|&micros| micros > 0)?;
  let receiving = last
    .received
    .checked_sub(first.received)
    .filter(|&micros| micros > 0)?;
  let send_rate = (bytes - last.bytes) as f64 * 8e6 / sending as f64;
  let receive_rate = (bytes - first.bytes) as f64 * 8e6 / receiving as f64;

  let delays: Vec<f64> = samples
    .iter()
    .map(|sample| sample.received as f64 - sample.sent as f64)
    .collect();
  let medians = group_medians(&delays);
  let (pct, pdt) = trend(&medians);
  let highest = medians.iter().copied().fold(f64::MIN, f64::max);

  Some(Measurement {
    objects: samples.len(),
    bytes,
    send_rate,
    receive_rate,
    pct,
    pdt,
    delay_rise_ms: (highest - medians[0]) / 1000.0,
    delay_slope_ms_per_s: slope(samples, &delays),
  })
}

/// The medians of about sqrt(n) runs of consecutive delays, which keeps one late
/// object from reading as a trend.
fn group_medians(delays: &[f64]) -> Vec<f64> {
  let size = (delays.len() as f64).sqrt().floor().max(1.0) as usize;

  delays
    .chunks_exact(size)
    .map(|group| {
      let mut sorted = group.to_vec();
      sorted.sort_by(f64::total_cmp);
      sorted[size / 2]
    })
    .collect()
}

fn trend(medians: &[f64]) -> (f64, f64) {
  let steps: Vec<f64> = medians.windows(2).map(|pair| pair[1] - pair[0]).collect();
  if steps.is_empty() {
    return (0.5, 0.0);
  }

  let rising = steps.iter().filter(|&&step| step > 0.0).count();
  let travelled: f64 = steps.iter().map(|step| step.abs()).sum();
  let pdt = if travelled > 0.0 {
    (medians[medians.len() - 1] - medians[0]) / travelled
  } else {
    0.0
  };

  (rising as f64 / steps.len() as f64, pdt)
}

/// Least-squares slope of delay over send time, in milliseconds per second.
fn slope(samples: &[Sample], delays: &[f64]) -> f64 {
  let n = samples.len() as f64;
  let times: Vec<f64> = samples
    .iter()
    .map(|sample| (sample.sent - samples[0].sent) as f64 / 1e6)
    .collect();
  let mean_time = times.iter().sum::<f64>() / n;
  let mean_delay = delays.iter().sum::<f64>() / n;

  let covariance: f64 = times
    .iter()
    .zip(delays)
    .map(|(time, delay)| (time - mean_time) * (delay - mean_delay))
    .sum();
  let variance: f64 = times.iter().map(|time| (time - mean_time).powi(2)).sum();
  if variance == 0.0 {
    return 0.0;
  }

  covariance / variance / 1000.0
}

#[cfg(test)]
mod tests {
  use super::*;

  /// 50 objects of 750 bytes sent every 20 ms (300 kbps), each arriving `delay(i)`
  /// microseconds after it was sent, on a receiver clock an hour ahead.
  fn probe(delay: impl Fn(u64) -> u64) -> Vec<Sample> {
    const CLOCK_OFFSET: u64 = 3_600_000_000;
    (0..50)
      .map(|i| Sample {
        sent: 1_000_000 + i * 20_000,
        received: 1_000_000 + i * 20_000 + delay(i) + CLOCK_OFFSET,
        bytes: 750,
      })
      .collect()
  }

  #[test]
  fn a_probe_the_link_carries_arrives_at_its_rate_with_flat_delay() {
    // Jitter of a few hundred microseconds around a constant delay.
    let measured = measure(&probe(|i| 50_000 + (i * 7919) % 400)).unwrap();

    assert!((measured.send_rate - 300_000.0).abs() < 1.0);
    assert!((measured.receive_rate - 300_000.0).abs() < 1_000.0);
    assert!(measured.pdt < RISING_PDT);
    assert!(measured.delay_rise_ms < 1.0);
    assert!(measured.delay_slope_ms_per_s.abs() < 1.0);
    assert!((measured.estimate().unwrap() - 300_000.0).abs() < 1_000.0);
  }

  #[test]
  fn a_probe_above_the_link_shows_rising_delay_and_the_links_rate() {
    // The link carries 200 kbps: each 750-byte object takes 30 ms to cross, so
    // every object waits 10 ms longer than the one before.
    let measured = measure(&probe(|i| 50_000 + i * 10_000)).unwrap();

    assert!((measured.receive_rate - 200_000.0).abs() < 1.0);
    assert_eq!(measured.pct, 1.0);
    assert!(measured.pdt > RISING_PDT);
    assert!((measured.delay_slope_ms_per_s - 500.0).abs() < 1.0);
    assert!(measured.delay_rise_ms > 400.0);
    assert!((measured.estimate().unwrap() - 190_000.0).abs() < 1.0);
  }

  #[test]
  fn too_little_to_measure_gives_nothing() {
    assert_eq!(measure(&[]), None);
    assert_eq!(measure(&probe(|_| 0)[..1]), None);

    // Everything arrived in one read: the receive interval is empty.
    let burst: Vec<Sample> = probe(|_| 0)
      .iter()
      .map(|s| Sample { received: 5, ..*s })
      .collect();
    assert_eq!(measure(&burst), None);
  }

  #[test]
  fn rates_that_contradict_each_other_give_no_estimate() {
    // Sent over a second, received in a tenth of one: held back and released at once.
    let squeezed: Vec<Sample> = probe(|_| 0)
      .iter()
      .enumerate()
      .map(|(i, s)| Sample {
        received: 9_000_000 + i as u64 * 2_000,
        ..*s
      })
      .collect();
    assert_eq!(measure(&squeezed).unwrap().estimate(), None);
  }
}
