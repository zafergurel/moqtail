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

//! Dynamic Probe Names: `key value` fields joined by `-`, such as `d2000-r300000`.

use crate::Rejection;

/// Largest value a field may carry: it has to fit a variable-length integer.
const MAX_VALUE: u64 = (1 << 62) - 1;

/// The fields of a Dynamic Probe Name, each `None` when the name leaves it out.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct ProbeParams {
  /// `r`: target payload rate in bits per second. Absent for a greedy probe.
  pub rate: Option<u64>,
  /// `d`: maximum duration in milliseconds.
  pub duration: Option<u64>,
  /// `b`: maximum total payload bytes.
  pub bytes: Option<u64>,
  /// `f`: objects per second.
  pub object_rate: Option<u64>,
  /// `s`: base object payload size in bytes.
  pub object_size: Option<u64>,
  /// `g`: objects per group.
  pub group_size: Option<u64>,
  /// `k`: size of the first object of each group, as a multiple of `s`.
  pub key_multiplier: Option<u64>,
}

/// True when `name` has the form of a Dynamic Probe Name: a lowercase letter and a
/// decimal number without leading zeros, repeated with `-` between. Any other name
/// is a preset's. The keys are not checked here, so `x5` has the form and is then
/// refused by [`parse`] rather than looked up as a preset.
pub fn is_dynamic(name: &[u8]) -> bool {
  !name.is_empty() && name.split(|&byte| byte == b'-').all(is_field)
}

fn is_field(field: &[u8]) -> bool {
  let Some((key, value)) = field.split_first() else {
    return false;
  };
  let digits = !value.is_empty() && value.iter().all(u8::is_ascii_digit);
  let leading_zero = value.len() > 1 && value[0] == b'0';

  key.is_ascii_lowercase() && digits && !leading_zero
}

/// Reads the fields of a Dynamic Probe Name. Fields may come in any order.
pub fn parse(name: &[u8]) -> Result<ProbeParams, Rejection> {
  if !is_dynamic(name) {
    return Err(invalid("not a probe name"));
  }

  let mut params = ProbeParams::default();
  for field in name.split(|&byte| byte == b'-') {
    let key = field[0] as char;
    let slot = match key {
      'r' => &mut params.rate,
      'd' => &mut params.duration,
      'b' => &mut params.bytes,
      'f' => &mut params.object_rate,
      's' => &mut params.object_size,
      'g' => &mut params.group_size,
      'k' => &mut params.key_multiplier,
      _ => return Err(invalid(format!("unknown key {key}"))),
    };
    if slot.is_some() {
      return Err(invalid(format!("{key} appears more than once")));
    }

    // `is_dynamic` left only ASCII digits, so the text is valid; only its size can fail.
    let value = std::str::from_utf8(&field[1..])
      .ok()
      .and_then(|digits| digits.parse::<u64>().ok())
      .filter(|&value| value <= MAX_VALUE)
      .ok_or_else(|| invalid(format!("{key} is too large")))?;
    if value == 0 {
      return Err(invalid(format!("{key} is zero")));
    }

    *slot = Some(value);
  }

  Ok(params)
}

fn invalid(reason: impl Into<String>) -> Rejection {
  Rejection::Invalid(reason.into())
}

#[cfg(test)]
mod tests {
  use super::*;

  #[test]
  fn fields_are_read_in_any_order() {
    let params = parse(b"d2000-f30-g30-k5-r3000000").unwrap();
    assert_eq!(parse(b"r3000000-k5-g30-f30-d2000").unwrap(), params);
    assert_eq!(params.rate, Some(3_000_000));
    assert_eq!(params.duration, Some(2000));
    assert_eq!(params.object_rate, Some(30));
    assert_eq!(params.group_size, Some(30));
    assert_eq!(params.key_multiplier, Some(5));
    assert_eq!(params.bytes, None);
  }

  #[test]
  fn names_without_the_form_are_presets() {
    for preset in [
      "hd-check", "burst", "catalog", "", "d-r5", "D5", "d5-", "d05", "d5_r6",
    ] {
      assert!(!is_dynamic(preset.as_bytes()), "{preset}");
    }
    assert!(is_dynamic(b"d0"));
    assert!(is_dynamic(b"x5"));
  }

  #[test]
  fn malformed_fields_are_refused() {
    for name in [
      "x5",
      "d5-d6",
      "d0",
      "d4611686018427387904",
      "d99999999999999999999999",
    ] {
      assert!(
        matches!(parse(name.as_bytes()), Err(Rejection::Invalid(_))),
        "{name}"
      );
    }
    assert_eq!(
      parse(b"d4611686018427387903").unwrap().duration,
      Some(MAX_VALUE)
    );
  }
}
