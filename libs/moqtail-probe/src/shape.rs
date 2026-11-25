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

//! From the fields of a probe name to the shape both ends agree on.
//!
//! The fields depend on each other, so a requester gives only some and the rest are
//! derived. The defaults are fixed, so the receiver derives the same shape from the
//! name alone, without asking the sender.

use crate::Rejection;
use crate::name::ProbeParams;
use std::time::Duration;

/// Objects per second of a paced probe that names neither `f` nor `s`: one every 20 ms.
pub const DEFAULT_OBJECT_RATE: u64 = 50;
/// Object size of a greedy probe that names no `s`.
pub const DEFAULT_GREEDY_OBJECT_SIZE: u64 = 16384;

/// When the objects of a probe are released.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Pace {
  /// Object `i` is released `i / object_rate` seconds after the start.
  Paced {
    /// Target payload rate in bits per second.
    rate: u64,
    /// Objects per second. Not a whole number when it is derived from `s`.
    object_rate: f64,
  },
  /// As fast as the hop allows, up to the sender's maximum rate.
  Greedy,
}

/// A probe with every parameter settled.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Shape {
  pub pace: Pace,
  /// Payload bytes of every object but the first of a group.
  pub object_size: u64,
  /// The first object of each group is this many times `object_size`.
  pub key_multiplier: u64,
  /// Objects per group; `None` when the whole probe is one group.
  pub group_size: Option<u64>,
  /// The probe ends after this many payload bytes.
  pub bytes: u64,
  /// The probe ends after this long. `None` for a greedy probe that names no `d`:
  /// it then runs until `bytes`, within the sender's maximum duration.
  pub duration: Option<Duration>,
}

impl Shape {
  /// Payload bytes of the first object of a group.
  pub fn key_object_size(&self) -> u64 {
    self.object_size.saturating_mul(self.key_multiplier)
  }

  /// Bits per second this probe is sent at; `None` for a greedy probe.
  pub fn rate(&self) -> Option<u64> {
    match self.pace {
      Pace::Paced { rate, .. } => Some(rate),
      Pace::Greedy => None,
    }
  }
}

/// Settles every parameter of a probe, or says why its fields cannot go together.
pub fn resolve(params: &ProbeParams) -> Result<Shape, Rejection> {
  if params.duration.is_none() && params.bytes.is_none() {
    return Err(invalid("neither d nor b is present"));
  }
  if params.object_rate.is_some() && params.object_size.is_some() {
    return Err(invalid("f and s are both present"));
  }
  if params.key_multiplier.is_some() && params.group_size.is_none() {
    return Err(invalid("k is present without g"));
  }

  let shape = match params.rate {
    Some(rate) => paced(params, rate)?,
    None => greedy(params)?,
  };

  if shape.object_size < 1 {
    return Err(invalid("r is too low for the object rate"));
  }
  if shape.bytes < 1 {
    return Err(invalid("the probe carries no bytes"));
  }

  Ok(shape)
}

fn greedy(params: &ProbeParams) -> Result<Shape, Rejection> {
  if params.object_rate.is_some() {
    return Err(invalid("f is present without r"));
  }
  let Some(bytes) = params.bytes else {
    return Err(invalid("a greedy probe needs b"));
  };

  Ok(Shape {
    pace: Pace::Greedy,
    object_size: params.object_size.unwrap_or(DEFAULT_GREEDY_OBJECT_SIZE),
    key_multiplier: params.key_multiplier.unwrap_or(1),
    group_size: params.group_size,
    bytes,
    duration: params.duration.map(Duration::from_millis),
  })
}

fn paced(params: &ProbeParams, rate: u64) -> Result<Shape, Rejection> {
  let key_multiplier = params.key_multiplier.unwrap_or(1);

  // A group of g objects weighs as much as `weight` plain ones, so the mean object
  // is `weight / objects` times s. Without g the probe is one group of plain objects.
  let (weight, objects) = match params.group_size {
    Some(group_size) => (
      u128::from(key_multiplier) + u128::from(group_size) - 1,
      u128::from(group_size),
    ),
    None => (1, 1),
  };

  let (object_size, object_rate) = match params.object_size {
    Some(object_size) => {
      let bits_per_group = 8 * u128::from(object_size) * weight;
      let object_rate = (u128::from(rate) * objects) as f64 / bits_per_group as f64;
      (object_size, object_rate)
    }
    None => {
      let object_rate = params.object_rate.unwrap_or(DEFAULT_OBJECT_RATE);
      let object_size = u128::from(rate) * objects / (8 * u128::from(object_rate) * weight);
      // At most r / 8, so it fits.
      (object_size as u64, object_rate as f64)
    }
  };

  let (bytes, duration) = match (params.bytes, params.duration) {
    (Some(bytes), Some(duration)) => (bytes, Duration::from_millis(duration)),
    (None, Some(duration)) => {
      let bytes = u128::from(rate) * u128::from(duration) / 8000;
      let bytes = u64::try_from(bytes).map_err(|_| invalid("the probe is too large"))?;
      (bytes, Duration::from_millis(duration))
    }
    (Some(bytes), None) => (
      bytes,
      Duration::from_secs_f64(8.0 * bytes as f64 / rate as f64),
    ),
    (None, None) => unreachable!("resolve checked that d or b is present"),
  };

  Ok(Shape {
    pace: Pace::Paced { rate, object_rate },
    object_size,
    key_multiplier,
    group_size: params.group_size,
    bytes,
    duration: Some(duration),
  })
}

fn invalid(reason: &str) -> Rejection {
  Rejection::Invalid(reason.to_string())
}

#[cfg(test)]
mod tests {
  use super::*;
  use crate::name::parse;

  fn shape(name: &str) -> Result<Shape, Rejection> {
    resolve(&parse(name.as_bytes())?)
  }

  #[test]
  fn a_smooth_probe_takes_the_default_object_rate() {
    let shape = shape("d2000-r300000").unwrap();
    assert_eq!(
      shape.pace,
      Pace::Paced {
        rate: 300_000,
        object_rate: 50.0
      }
    );
    assert_eq!(shape.object_size, 750);
    assert_eq!(shape.bytes, 75_000);
    assert_eq!(shape.group_size, None);
    assert_eq!(shape.duration, Some(Duration::from_secs(2)));
  }

  #[test]
  fn a_greedy_probe_has_no_rate_and_runs_until_its_bytes() {
    let shape = shape("b500000").unwrap();
    assert_eq!(shape.pace, Pace::Greedy);
    assert_eq!(shape.object_size, 16_384);
    assert_eq!(shape.bytes, 500_000);
    assert_eq!(shape.duration, None);
  }

  #[test]
  fn a_video_like_probe_sizes_objects_so_key_objects_fit_the_rate() {
    let shape = shape("d2000-f30-g30-k5-r3000000").unwrap();
    assert_eq!(shape.object_size, 11_029);
    assert_eq!(shape.key_object_size(), 55_145);
    assert_eq!(shape.bytes, 750_000);
  }

  #[test]
  fn an_object_size_fixes_the_object_rate() {
    let shape = shape("d1000-r800000-s1000").unwrap();
    assert_eq!(
      shape.pace,
      Pace::Paced {
        rate: 800_000,
        object_rate: 100.0
      }
    );
  }

  #[test]
  fn bytes_alone_fix_the_duration_of_a_paced_probe() {
    let shape = shape("b75000-r300000").unwrap();
    assert_eq!(shape.duration, Some(Duration::from_secs(2)));
  }

  #[test]
  fn fields_that_cannot_go_together_are_refused() {
    let refused = [
      "r300000",          // neither d nor b
      "d1000-f30-r1-s10", // f and s
      "d1000-k5-r300000", // k without g
      "d1000",            // greedy without b
      "b1000-f30",        // f without r
      "d1000-f50-r100",   // object size rounds to zero
      "d1-r1",            // no bytes at all
    ];
    for name in refused {
      assert!(matches!(shape(name), Err(Rejection::Invalid(_))), "{name}");
    }
  }
}
