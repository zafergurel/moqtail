#!/usr/bin/env bash
# Copyright 2026 The MOQtail Authors
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

# Copies this checkout to the probing directories of both test hosts, stamps both
# with the same SOURCE, and builds there. Run it from a development machine:
#
#   bash scripts/probing/deploy.sh [--no-build]
#
# The hosts' own checkouts are never touched: the copies go to their own folders,
# and results/, target/ and the hosts' .env files are kept across deploys.
# HP_SSH, UBUNTU_SSH, HP_DIR and UBUNTU_DIR override the defaults below.

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/../.." && pwd)"
HP_SSH="${HP_SSH:-zafer@zafer-hp}"
UBUNTU_SSH="${UBUNTU_SSH:-zafer@ubuntu}"
HP_DIR="${HP_DIR:-/home/zafer/projects/moqtail-probing}"
UBUNTU_DIR="${UBUNTU_DIR:-/home/zafer/projects/moqtail/probing-test}"
# The relay host as the subscriber host reaches it: over the LAN the link is shaped on.
RELAY_SSH_FROM_HP="${RELAY_SSH_FROM_HP:-zafer@192.168.1.22}"
RELAY_INTERFACE="${RELAY_INTERFACE:-enp0s31f6}"
BUILD=true
[ "${1:-}" = "--no-build" ] && BUILD=false

# What is deployed: the commit and a hash of every change on top of it.
cd "$ROOT_DIR"
changes=$( { git diff HEAD; git ls-files --others --exclude-standard | xargs cat 2>/dev/null; } | shasum | cut -c1-12)
SOURCE="$(git rev-parse --short HEAD)+$changes"
echo "Deploying $SOURCE"

copy() {
  local target=$1 dir=$2
  rsync -az --delete \
    --exclude .git --exclude target --exclude node_modules --exclude results --exclude puffer --exclude __pycache__ \
    --exclude 'docs/.vitepress/dist' --exclude 'docs/.vitepress/cache' \
    --exclude 'scripts/.env' --exclude 'scripts/tc/.env' --exclude 'apps/relay/cert/*.pem' \
    "$ROOT_DIR/" "$target:$dir/"
  ssh "$target" "echo '$SOURCE' > $dir/SOURCE"
}

copy "$UBUNTU_SSH" "$UBUNTU_DIR"
copy "$HP_SSH" "$HP_DIR"

# Host settings, written once and then left to the hosts.
ssh "$UBUNTU_SSH" "cd $UBUNTU_DIR && { [ -f scripts/tc/.env ] || echo 'INTERFACE=$RELAY_INTERFACE' > scripts/tc/.env; } \
  && { [ -f apps/relay/cert/cert.pem ] || openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes \
       -days 3650 -subj /CN=localhost -keyout apps/relay/cert/key.pem -out apps/relay/cert/cert.pem 2>/dev/null; }"
ssh "$HP_SSH" "cd $HP_DIR && [ -f scripts/.env ] || printf 'RELAY_SSH=\"%s\"\nRELAY_PROJECT=\"%s\"\n' '$RELAY_SSH_FROM_HP' '$UBUNTU_DIR' > scripts/.env"

if $BUILD; then
  echo "Building on the relay host and the subscriber host..."
  ssh "$UBUNTU_SSH" "source ~/.cargo/env && cd $UBUNTU_DIR && cargo build --release -p relay -p client 2>&1 | tail -2" &
  ssh "$HP_SSH" "source ~/.cargo/env && cd $HP_DIR && cargo build --release -p client 2>&1 | tail -2" &
  wait
fi
echo "Deployed $SOURCE"
