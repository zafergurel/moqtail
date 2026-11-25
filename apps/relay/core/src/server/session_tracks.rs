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

//! The session a session-scoped track is served to, as a plugin sees it.

use crate::server::session::client::MOQTClient;
use crate::server::session::session_context::SessionContext;
use crate::server::utils::compute_stream_priority;
use moqtail::model::control::constant::GroupOrder;
use moqtail::model::control::control_message::ControlMessage;
use moqtail::transport::connection::TransportConnection;
use relay_hooks::BoxFuture;
use relay_hooks::session_tracks::SessionPeer;
use std::sync::Arc;

pub(crate) struct Peer {
  client: Arc<MOQTClient>,
  context: Arc<SessionContext>,
}

impl Peer {
  pub(crate) fn new(client: Arc<MOQTClient>, context: Arc<SessionContext>) -> Self {
    Self { client, context }
  }
}

impl SessionPeer for Peer {
  fn connection_id(&self) -> u64 {
    self.context.connection_id as u64
  }

  fn connection(&self) -> TransportConnection {
    self.context.connection.clone()
  }

  fn respond(&self, request_id: u64, message: ControlMessage) -> BoxFuture<'_, bool> {
    Box::pin(self.client.send_response(request_id, message))
  }

  fn new_track_alias(&self) -> u64 {
    // A track id of its own, so the alias is free under either alias mode.
    let relay_track_id = self.context.track_manager.generate_relay_track_id();
    self.client.assign_track_alias(relay_track_id)
  }

  fn stream_priority(&self, subscriber_priority: u8, publisher_priority: u8, group_id: u64) -> i32 {
    compute_stream_priority(
      subscriber_priority,
      publisher_priority,
      GroupOrder::Ascending,
      group_id,
    )
  }
}
