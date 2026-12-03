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

//! The objects of a probe, in the order they are sent.

use crate::shape::{Pace, Shape};
use std::time::Duration;

/// One object of a probe.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ProbeObject {
  pub group: u64,
  pub object_id: u64,
  /// Payload bytes. The last object is cut short so the probe ends on its byte count.
  pub size: u64,
  /// When the object is released, from the start of the probe. Zero for a greedy
  /// probe, whose objects go out back to back.
  pub release: Duration,
}

impl ProbeObject {
  /// True for the object that opens a group.
  pub fn starts_group(&self) -> bool {
    self.object_id == 0
  }
}

/// Walks the objects of `shape` until its bytes are spent or, for a paced probe, its
/// duration is over. A sender that falls behind stops on the clock too; the schedule
/// knows only the planned times.
pub fn schedule(shape: &Shape) -> Schedule {
  Schedule {
    shape: *shape,
    index: 0,
    sent: 0,
  }
}

pub struct Schedule {
  shape: Shape,
  index: u64,
  sent: u64,
}

impl Iterator for Schedule {
  type Item = ProbeObject;

  fn next(&mut self) -> Option<ProbeObject> {
    let shape = &self.shape;
    if self.sent >= shape.bytes {
      return None;
    }

    let release = match shape.pace {
      Pace::Paced { object_rate, .. } => Duration::from_secs_f64(self.index as f64 / object_rate),
      Pace::Greedy => Duration::ZERO,
    };
    let paced = matches!(shape.pace, Pace::Paced { .. });
    if paced && shape.duration.is_some_and(|duration| release >= duration) {
      return None;
    }

    let (group, object_id) = match shape.group_size {
      Some(group_size) => (self.index / group_size, self.index % group_size),
      None => (0, self.index),
    };
    let full = if object_id == 0 {
      shape.key_object_size()
    } else {
      shape.object_size
    };
    let size = full.min(shape.bytes - self.sent);

    self.index += 1;
    self.sent += size;

    Some(ProbeObject {
      group,
      object_id,
      size,
      release,
    })
  }
}

#[cfg(test)]
mod tests {
  use super::*;
  use crate::name::parse;
  use crate::shape::resolve;

  fn objects(name: &str) -> Vec<ProbeObject> {
    schedule(&resolve(&parse(name.as_bytes()).unwrap()).unwrap()).collect()
  }

  fn total(objects: &[ProbeObject]) -> u64 {
    objects.iter().map(|object| object.size).sum()
  }

  #[test]
  fn a_smooth_probe_is_one_group_released_at_the_object_rate() {
    let objects = objects("d2000-r300000");
    assert_eq!(objects.len(), 100);
    assert_eq!(total(&objects), 75_000);
    assert!(
      objects
        .iter()
        .all(|object| object.group == 0 && object.size == 750)
    );
    assert_eq!(objects[1].release, Duration::from_millis(20));
    assert_eq!(objects[99].object_id, 99);
  }

  #[test]
  fn g1_puts_each_object_of_a_smooth_probe_in_a_group_of_its_own() {
    let objects = objects("d2000-r300000-g1");
    assert_eq!(objects.len(), 100);
    assert_eq!(total(&objects), 75_000);
    assert!(objects.iter().enumerate().all(|(i, object)| {
      object.group == i as u64 && object.starts_group() && object.size == 750
    }));
    assert_eq!(objects[1].release, Duration::from_millis(20));
  }

  #[test]
  fn a_greedy_probe_ends_on_its_byte_count_with_a_short_last_object() {
    let objects = objects("b500000");
    assert_eq!(objects.len(), 31);
    assert_eq!(total(&objects), 500_000);
    assert_eq!(objects[30].size, 500_000 - 30 * 16_384);
    assert!(objects.iter().all(|object| object.release.is_zero()));
  }

  #[test]
  fn a_video_like_probe_opens_each_group_with_a_key_object() {
    let objects = objects("d2000-f30-g30-k5-r3000000");
    assert_eq!(objects.len(), 60);
    assert_eq!(objects[59].group, 1);
    assert_eq!(objects[59].object_id, 29);
    for object in &objects {
      let expected = if object.starts_group() {
        55_145
      } else {
        11_029
      };
      assert_eq!(object.size, expected);
    }
    assert_eq!(objects[30].release, Duration::from_secs(1));
  }

  #[test]
  fn with_both_limits_the_first_one_reached_ends_the_probe() {
    assert_eq!(total(&objects("b10000-d2000-r300000")), 10_000);
    assert_eq!(objects("b10000000-d1000-r300000").len(), 50);
  }
}
