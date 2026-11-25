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

//! The probe catalog: the presets a sender offers, as a catalog of tracks.

use crate::name::{ProbeParams, is_dynamic, parse};
use crate::shape::resolve;
use serde_json::{Map, Value, json};

/// A name the sender maps to a probe, so a subscriber can ask for `hd-check`
/// instead of spelling the parameters out.
#[derive(Debug, Clone, PartialEq)]
pub struct Preset {
  /// The track name to subscribe to.
  pub name: String,
  pub label: Option<String>,
  /// The Dynamic Probe Name the preset stands for.
  pub probe_name: String,
}

impl Preset {
  /// The fields of the probe this preset stands for, or why it cannot be offered: a
  /// preset must not look like a Dynamic Probe Name, and has to stand for a valid one.
  pub fn params(&self) -> Result<ProbeParams, String> {
    if is_dynamic(self.name.as_bytes()) {
      return Err(format!("preset {} has the form of a probe name", self.name));
    }
    if self.name.as_bytes() == crate::CATALOG_TRACK {
      return Err(format!(
        "preset {} takes the name of the catalog track",
        self.name
      ));
    }

    let params = parse(self.probe_name.as_bytes())
      .and_then(|params| resolve(&params).map(|_| params))
      .map_err(|rejection| format!("preset {}: {}", self.name, rejection.reason()))?;

    Ok(params)
  }
}

/// The catalog that lists `presets`. With no presets it has no tracks, and still
/// tells a subscriber that probe names are served here. It never carries limits:
/// those change with the session's state, so a subscriber learns them only from the
/// answer to a request.
pub fn catalog(presets: &[Preset]) -> Result<Value, String> {
  let tracks = presets.iter().map(track).collect::<Result<Vec<_>, _>>()?;

  Ok(json!({
    "version": 1,
    "streamingFormat": "probe",
    "streamingFormatVersion": "1",
    "commonTrackFields": { "packaging": "loc" },
    "tracks": tracks,
  }))
}

fn track(preset: &Preset) -> Result<Value, String> {
  let params = preset.params()?;

  let mut selection = Map::new();
  if let Some(rate) = params.rate {
    selection.insert("bitrate".to_string(), json!(rate));
  }
  if let Some(object_rate) = params.object_rate {
    selection.insert("framerate".to_string(), json!(object_rate));
  }

  let mut track = Map::new();
  track.insert("name".to_string(), json!(preset.name));
  if let Some(label) = &preset.label {
    track.insert("label".to_string(), json!(label));
  }
  if !selection.is_empty() {
    track.insert("selectionParams".to_string(), Value::Object(selection));
  }
  track.insert("probeName".to_string(), json!(preset.probe_name));

  Ok(Value::Object(track))
}

#[cfg(test)]
mod tests {
  use super::*;

  fn preset(name: &str, probe_name: &str) -> Preset {
    Preset {
      name: name.to_string(),
      label: None,
      probe_name: probe_name.to_string(),
    }
  }

  #[test]
  fn presets_are_listed_as_tracks_with_what_they_stand_for() {
    let hd = Preset {
      label: Some("5 Mbps video-like probe".to_string()),
      ..preset("hd-check", "d1000-f30-g30-k5-r5000000")
    };
    let catalog = catalog(&[hd, preset("burst", "b1000000")]).unwrap();

    assert_eq!(catalog["streamingFormat"], "probe");
    assert_eq!(
      catalog["tracks"],
      json!([
        {
          "name": "hd-check",
          "label": "5 Mbps video-like probe",
          "selectionParams": { "bitrate": 5_000_000, "framerate": 30 },
          "probeName": "d1000-f30-g30-k5-r5000000",
        },
        { "name": "burst", "probeName": "b1000000" },
      ])
    );
  }

  #[test]
  fn a_catalog_without_presets_has_no_tracks() {
    assert_eq!(catalog(&[]).unwrap()["tracks"], json!([]));
  }

  #[test]
  fn a_preset_that_cannot_be_served_is_refused() {
    assert!(catalog(&[preset("d1000", "d1000-r300000")]).is_err());
    assert!(catalog(&[preset("catalog", "d1000-r300000")]).is_err());
    assert!(catalog(&[preset("broken", "r300000")]).is_err());
    assert!(catalog(&[preset("nested", "hd-check")]).is_err());
  }
}
