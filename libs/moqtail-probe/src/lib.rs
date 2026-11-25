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

//! Probe tracks: tracks of synthetic objects that measure the bandwidth of one hop.
//!
//! This crate is the part both ends share, with no I/O: a probe's track name is
//! parsed ([`name`]), resolved into the shape both ends agree on ([`shape`]) and
//! walked object by object ([`schedule`]). The sender's limits ([`limits`]) and the
//! catalog of presets ([`catalog`]) are here too, so a sender is only the loop that
//! writes what the schedule yields. A receiver turns what arrived into rates and a
//! delay trend with [`measure`].

pub mod catalog;
pub mod limits;
pub mod measure;
pub mod name;
pub mod schedule;
pub mod shape;

/// First field of every namespace whose tracks belong to one session.
pub const SESSION_NAMESPACE: &[u8] = b".session";
/// Second field of the namespace of downlink probes.
pub const PROBE_NAMESPACE: &[u8] = b".probe";
/// Track name of the probe catalog.
pub const CATALOG_TRACK: &[u8] = b"catalog";

/// Why a probe request is refused. `Invalid` and `PerProbeLimit` can never succeed
/// at this sender; the load limits of [`limits::Admission`] can, later.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Rejection {
  /// The name is malformed, or its parameters contradict each other.
  Invalid(String),
  /// The probe is well formed but larger than this sender allows.
  PerProbeLimit(String),
}

impl Rejection {
  /// The detail, such as `r exceeds 50000000`.
  pub fn reason(&self) -> &str {
    match self {
      Self::Invalid(reason) | Self::PerProbeLimit(reason) => reason,
    }
  }
}
