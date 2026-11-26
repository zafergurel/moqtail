/**
 * Copyright 2026 The MOQtail Authors
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *     http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */

/** Lets Chrome accept the relay's self-signed, short-lived certificate by its SHA-256. */
export function certificateOptions(hex: string): WebTransportOptions {
  const value = new Uint8Array(hex.match(/../g)!.map((byte) => parseInt(byte, 16)))
  return { serverCertificateHashes: [{ algorithm: 'sha-256', value }] }
}
