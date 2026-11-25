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

//! Session-scoped tracks: tracks under the `.session` namespace, which a relay
//! serves itself to the one session that asks, and never forwards or caches.
//!
//! The core knows only that such a namespace exists. A plugin implements
//! [`SessionTracks`] to serve some of them, and reaches the requesting session
//! through the [`SessionPeer`] the core hands it.

use crate::BoxFuture;
use moqtail::model::control::control_message::ControlMessage;
use moqtail::model::control::subscribe::Subscribe;
use moqtail::transport::connection::TransportConnection;
use std::sync::{Arc, OnceLock};

/// Serves session-scoped tracks. A plugin implements it.
pub trait SessionTracks: Send + Sync {
  /// Takes over a SUBSCRIBE whose namespace starts with `.session`, answering it on
  /// `peer`. `false` when the namespace is not one this handler serves; the core
  /// then refuses the request itself.
  fn subscribe(&self, subscribe: Subscribe, peer: Arc<dyn SessionPeer>) -> bool;

  /// The subscriber closed the request stream of `request_id`. `false` when the
  /// request is not one this handler is serving.
  fn cancel(&self, connection_id: u64, request_id: u64) -> bool;
}

/// The session a session-scoped track is served to. The core implements it.
pub trait SessionPeer: Send + Sync {
  fn connection_id(&self) -> u64;

  /// The session's transport, to open data streams on and read statistics from.
  fn connection(&self) -> TransportConnection;

  /// Sends a message on the request stream of `request_id`. `false` when that
  /// stream is gone.
  fn respond(&self, request_id: u64, message: ControlMessage) -> BoxFuture<'_, bool>;

  /// A Track Alias no other track of this session uses.
  fn new_track_alias(&self) -> u64;

  /// The priority to give a data stream, so that it is scheduled against the
  /// session's other streams the way the relay schedules those among themselves.
  fn stream_priority(&self, subscriber_priority: u8, publisher_priority: u8, group_id: u64) -> i32;
}

static SESSION_TRACKS: OnceLock<Arc<dyn SessionTracks>> = OnceLock::new();

/// Installs the handler of session-scoped tracks, once, before the relay serves
/// anything. Later calls are ignored.
pub fn install(handler: Arc<dyn SessionTracks>) {
  let _ = SESSION_TRACKS.set(handler);
}

/// The installed handler; `None` when the relay serves no session-scoped tracks.
pub fn handler() -> Option<&'static dyn SessionTracks> {
  SESSION_TRACKS.get().map(|handler| handler.as_ref())
}
