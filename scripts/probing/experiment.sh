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

# Probe-track experiments. Runs on the subscriber machine (hp); starts the relay
# and a live publisher on the relay host over SSH, shapes the link to this machine
# with tc there, and runs one client session per cell: a live track, then one probe.
# With --traces a cell is instead one session on a ladder of renditions while the
# link rate follows a trace, and the client switches as it sees fit. With the
# methods fetch and track that session is the browser player in headless Chrome,
# playing a video ladder that a headless Chrome on the relay host publishes.
#
# A cell is one combination of congestion controller, link rate, delay, queue,
# loss, probe name and repetition. Its results are written as <cell>.json once
# it is done, so --resume skips it.
#
# Usage: bash scripts/probing/experiment.sh [options]
#
#   --cc <list>         Congestion controllers, bbr and/or cubic (default bbr)
#   --rates <list>      Link rates in bit/s; 0 leaves the rate unshaped (default 0)
#   --delays <list>     Round-trip delay added on the downlink, ms (default 100)
#   --queues <list>     Drop-tail queue, ms of drain time at the link rate (default 300)
#   --losses <list>     Random loss, percent (default 0)
#   --jitter <ms>       netem slots on the downlink: packets leave in bursts at random
#                       intervals of up to this many ms, as on Wi-Fi (default 0)
#   --probes <list>     Probe track names, such as d1000-r3000000 (required)
#   --reps <n>          Repetitions per cell (default 10)
#   --live <bps>        Bitrate of the live track playing during the probe (default 1000000)
#   --next <bps>        Bitrate the probe decides about, for scoring (default 4000000)
#   --fps <n>           Objects per second of the live track (default 30)
#   --warmup <s>        Seconds of live playback before the probe (default 5)
#   --cross <kind>      Competing traffic through the same shaped link, one long flow
#                       from the relay host: none, tcp (Cubic, iperf3) or quic-bbr3
#                       (BBRv3, quinn's perf tool from PERF) (default none)
#   --traces <list>     Link traces A, B, C, D (see trace_steps) or recorded ones named after
#                       scripts/probing/traces/<name>.steps; replaces --rates
#                       and --probes
#   --methods <list>    How the client goes up the ladder: none and/or paced for the
#                       test client; fetch and/or track for the browser player's
#                       abr({ probe }); swma, throughput or lolp for the browser
#                       player's SWMA or dash.js rule, each also with -gate to put
#                       each up behind a track probe (default none,paced)
#   --video <file>      With a browser player method: the video file on the relay host
#                       that the publisher loops
#   --trace-reference <bps>  Scales each trace so its reference capacity (2 Mbps for
#                       A, 4 Mbps for the others) becomes this (default: unscaled)
#   --ladder <list>     Rendition bitrates, lowest first (default
#                       500000,1000000,2000000,4000000,8000000)
#   --probe-ms <ms>     Duration of the paced probes (default 1000)
#   --load              The relay load test (part 2, A): a cell is one capacity search,
#                       the most viewers the relay serves with no lost object and live
#                       p99 within --delay-bound of a baseline, on an unshaped link. It
#                       takes --cc, --reps, --live and the options below, not the others
#   --schedules <list>  Probes in a load test: none, staggered (every --probe-every s,
#                       spread out), aligned (all at once) and/or every2 (every 2 s,
#                       spread out) (default none,staggered,aligned,every2)
#   --limits <list>     Relay probe limits in a load test: default, c8 (relay_concurrent
#                       8) and/or off (default default)
#   --load-probe <name> The probe each viewer runs (default d1000-r1222223-g1: from 1 to
#                       2 Mbps over the 0.9 up margin)
#   --probe-every <s>   Seconds between a viewer's probes (default 10)
#   --controls <n>      Viewers in every trial that never probe (default 5)
#   --viewers <n>       The first trial's viewers; the search doubles from it (default 10)
#   --max-viewers <n>   The most viewers a trial has (default 700)
#   --sweep <list>      Run these viewer counts in every cell instead of a search, for
#                       the relay's cost by load (e.g. 50,100,200,300,400,500)
#   --trial-s <s>       Seconds per trial (default 120)
#   --measure-from <s>  Seconds of warm-up per trial, not counted (default 20)
#   --precision <pct>   The search stops when the bracket is this close (default 5)
#   --delay-bound <ms>  A viewer's live p99 may exceed the baseline's by this (default 50)
#   --nic-mbps <n>      What this host's NIC carries, for the tester's limit (default 934)
#   --relay-cpu <list>  Pin the relay to these CPUs of the relay host (e.g. 3 or 3,4,5),
#                       for its capacity per core; the publisher keeps off those cores and
#                       their sibling threads
#   --build             Build the binaries on both hosts first
#   --output <dir>      Results directory (default results/probing_<time>)
#   --resume            Continue an existing --output directory
#
# Lists are comma-separated. Configuration is read from scripts/.env:
#   RELAY_SSH       user@ip of the relay host; the IP is also where tc points from
#   RELAY_PROJECT   the probing checkout on the relay host
#   PERF            quinn's perf tool, at the same path on both hosts, for
#                   --cross quic-bbr3
#                   (default ~/projects/quinn-bbr3/target/release/quinn-perf)

set -euo pipefail

INVOCATION="$0 $*"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"

CC_LIST="bbr"; RATES="0"; DELAYS="100"; QUEUES="300"; LOSSES="0"; JITTER=0; PROBES=""
REPS=10; LIVE=1000000; NEXT=4000000; FPS=30; WARMUP=5; CROSS=none
BUILD=false; RESUME=false; OUTPUT_DIR=""
TRACES=""; TRACE_REFERENCE=""; METHODS="none,paced"; LADDER="500000,1000000,2000000,4000000,8000000"; PROBE_MS=1000
VIDEO=""
LOAD=false; SCHEDULES="none,staggered,aligned,every2"; LIMITS="default"; LOAD_PROBE="d1000-r1222223-g1"
SWEEP=; PROBE_EVERY=10; CONTROLS=5; VIEWERS_START=10; VIEWERS_MAX=700; TRIAL_S=120; MEASURE_FROM=20; PRECISION=5
DELAY_BOUND=50; NIC_MBPS=934; RELAY_CPU=

while [ $# -gt 0 ]; do
  case "$1" in
    --cc) CC_LIST="$2"; shift 2 ;;
    --rates) RATES="$2"; shift 2 ;;
    --delays) DELAYS="$2"; shift 2 ;;
    --queues) QUEUES="$2"; shift 2 ;;
    --losses) LOSSES="$2"; shift 2 ;;
    --jitter) JITTER="$2"; shift 2 ;;
    --probes) PROBES="$2"; shift 2 ;;
    --reps) REPS="$2"; shift 2 ;;
    --live) LIVE="$2"; shift 2 ;;
    --next) NEXT="$2"; shift 2 ;;
    --fps) FPS="$2"; shift 2 ;;
    --warmup) WARMUP="$2"; shift 2 ;;
    --cross) CROSS="$2"; shift 2 ;;
    --traces) TRACES="$2"; shift 2 ;;
    --methods) METHODS="$2"; shift 2 ;;
    --trace-reference) TRACE_REFERENCE="$2"; shift 2 ;;
    --ladder) LADDER="$2"; shift 2 ;;
    --probe-ms) PROBE_MS="$2"; shift 2 ;;
    --video) VIDEO="$2"; shift 2 ;;
    --load) LOAD=true; shift ;;
    --schedules) SCHEDULES="$2"; shift 2 ;;
    --limits) LIMITS="$2"; shift 2 ;;
    --load-probe) LOAD_PROBE="$2"; shift 2 ;;
    --probe-every) PROBE_EVERY="$2"; shift 2 ;;
    --controls) CONTROLS="$2"; shift 2 ;;
    --viewers) VIEWERS_START="$2"; shift 2 ;;
    --max-viewers) VIEWERS_MAX="$2"; shift 2 ;;
    --sweep) SWEEP="$2"; shift 2 ;;
    --trial-s) TRIAL_S="$2"; shift 2 ;;
    --measure-from) MEASURE_FROM="$2"; shift 2 ;;
    --precision) PRECISION="$2"; shift 2 ;;
    --delay-bound) DELAY_BOUND="$2"; shift 2 ;;
    --nic-mbps) NIC_MBPS="$2"; shift 2 ;;
    --relay-cpu) RELAY_CPU="$2"; shift 2 ;;
    --build) BUILD=true; shift ;;
    --output) OUTPUT_DIR="$2"; shift 2 ;;
    --resume) RESUME=true; shift ;;
    --help|-h) sed -n '16,85p' "$0"; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done

log() { echo "[$(date '+%H:%M:%S')] $*"; }
die() { log "ERROR: $*"; exit 1; }

# The browser player's harness ABR rules (player/swma.ts, player/dashjs.ts): alone, or with the
# probe gate (-gate)
RULES="(swma(-u[0-9]+-d[0-9]+)?|throughput|lolp)(-gate)?"
if [ -n "$TRACES" ]; then
  # One cell per method: the method takes the place of the probe, the trace that
  # of the rate.
  PROBES="$METHODS"; RATES="$TRACES"
  for t in ${TRACES//,/ }; do
    [[ "$t" =~ ^[ABCD]$ ]] || [ -f "$SCRIPT_DIR/traces/$t.steps" ] \
      || die "--traces are A, B, C, D or a name in scripts/probing/traces/"
  done
  [[ "$METHODS" =~ ^(none|paced|fetch|track|$RULES)(,(none|paced|fetch|track|$RULES))*$ ]] \
    || die "--methods are none, paced, fetch, track, or a rule: swma, throughput, lolp, each also with -gate"
fi
# The browser player's methods need the video publisher, the test client's the synthetic ones.
PLAYER=false
if [[ ",$METHODS," =~ ,(fetch|track|$RULES), ]]; then
  [[ "$METHODS" =~ ^(fetch|track|$RULES)(,(fetch|track|$RULES))*$ ]] \
    || die "the browser player's methods don't mix with none and paced"
  [ -n "$VIDEO" ] || die "--video is required with a browser player method"
  PLAYER=true
fi
if $LOAD; then
  [ -z "$TRACES" ] || die "--load doesn't take --traces"
  [[ "$SCHEDULES" =~ ^(none|staggered|aligned|every2)(,(none|staggered|aligned|every2))*$ ]] \
    || die "--schedules are none, staggered, aligned or every2"
  [[ "$LIMITS" =~ ^(default|c8|off)(,(default|c8|off))*$ ]] || die "--limits are default, c8 or off"
  PROBES="$LOAD_PROBE"
  # Every viewer is a UDP socket of the one client process; the usual soft limit of 1024
  # files would turn the tester's limit into failed connections.
  ulimit -n 65536 2>/dev/null || die "a load test needs 65536 open files; ulimit -Hn is $(ulimit -Hn)"
fi
[ -n "$PROBES" ] || die "--probes is required"
[[ "$RELAY_CPU" =~ ^([0-9]+(,[0-9]+)*)?$ ]] || die "--relay-cpu is a list of CPU numbers"
[[ "$CROSS" =~ ^(none|tcp|quic-bbr3)$ ]] || die "--cross is none, tcp or quic-bbr3"
for name in ${PROBES//,/ }; do
  [[ "$name" =~ ^[a-z0-9-]+$ ]] || die "probe name '$name' is not a track name this script handles"
done

# shellcheck source=/dev/null
source "$ROOT_DIR/scripts/.env" 2>/dev/null || die "scripts/.env is missing (RELAY_SSH, RELAY_PROJECT)"
[ -n "${RELAY_SSH:-}" ] && [ -n "${RELAY_PROJECT:-}" ] || die "set RELAY_SSH and RELAY_PROJECT in scripts/.env"
RELAY_IP="${RELAY_SSH#*@}"
PORT=4433
# The tc class and iptables mark of this harness; others use their own.
TC_MARK=42
NAMESPACE=probing
REMOTE_DIR=/tmp/moqtail-probing
LOCK="$REMOTE_DIR.lock"
# The cross-traffic flow comes from this port on the relay host: iperf3's over TCP,
# perf's over UDP.
CROSS_PORT=5299
PERF="${PERF:-$HOME/projects/quinn-bbr3/target/release/quinn-perf}"
# The harness pages' servers, each on its own host's localhost.
PUBLISH_PAGE_PORT=8090
PLAY_PAGE_PORT=8091
VIDEO_NAMESPACE=probing/video
# The relay's certificate in player runs, by its SHA-256: Chrome takes a pinned hash
# only for a certificate valid at most 14 days, so each relay start makes one.
CERT_HASH=""
# Set once a load test limits this host's CPU idle states, for cleanup.
CPU_IDLE_LIMITED=
# The commands that put back the relay host's root HTB a load test took off, for cleanup.
HTB_RESTORE=
# The page server and Chrome of the player cell in progress, for cleanup.
PLAYER_PIDS=""
# Seconds without a rates line (posted every 5 s) after which the video publisher counts as down
PUBLISHER_STALE_S=15
# Extra relay config: the probe limits of a load test's --limits, and the relay's API,
# whose object processing times a load trial keeps.
PROBE_LIMITS_YAML=""
RELAY_API_YAML=""
API_PORT=4480

OUTPUT_DIR="${OUTPUT_DIR:-$ROOT_DIR/results/probing_$(date +%Y%m%d_%H%M%S)}"
RUN_ID="$(basename "$OUTPUT_DIR")"
if [ -d "$OUTPUT_DIR" ] && ! $RESUME && [ -n "$(ls -A "$OUTPUT_DIR" | grep -v '^\.expctl$' || true)" ]; then
  die "$OUTPUT_DIR has results; pass --resume to continue it"
fi
mkdir -p "$OUTPUT_DIR"

relay() { ssh -o ConnectTimeout=10 -o BatchMode=yes "$RELAY_SSH" "$@"; }

SUBSCRIBER_IP=$(ip route get "$RELAY_IP" | awk '{for(i=1;i<=NF;i++) if ($i=="src") {print $(i+1); exit}}')
SUBSCRIBER_IFACE=$(ip route get "$RELAY_IP" | awk '{for(i=1;i<=NF;i++) if ($i=="dev") {print $(i+1); exit}}')
[ -n "$SUBSCRIBER_IP" ] || die "no route to $RELAY_IP"

# ── Both hosts run the same source ──────────────────────────────────────────────

LOCAL_SOURCE=$(cat "$ROOT_DIR/SOURCE" 2>/dev/null || echo none)
REMOTE_SOURCE=$(relay "cat $RELAY_PROJECT/SOURCE 2>/dev/null || echo none")
[ "$LOCAL_SOURCE" = "$REMOTE_SOURCE" ] || die "the hosts run different sources: here $LOCAL_SOURCE, relay $REMOTE_SOURCE"

if $BUILD; then
  log "Building on the relay host..."
  relay "source ~/.cargo/env && cd $RELAY_PROJECT && cargo build --release -p relay -p client 2>&1 | tail -2"
  log "Building here..."
  source "$HOME/.cargo/env" 2>/dev/null || true
  (cd "$ROOT_DIR" && cargo build --release -p client 2>&1 | tail -2)
fi
CLIENT="$ROOT_DIR/target/release/client"
[ -x "$CLIENT" ] || die "$CLIENT is missing; run with --build"

# ── One run at a time on the relay host ─────────────────────────────────────────

# The lock names the run holding it, so a resumed run takes its own lock back.
holder=$(relay "mkdir $LOCK 2>/dev/null && echo $RUN_ID > $LOCK/run; cat $LOCK/run")
[ "$holder" = "$RUN_ID" ] || die "the relay host is in use by run $holder (remove $LOCK there if it is stale)"

relay_pid() { relay "cat $REMOTE_DIR/relay.pid 2>/dev/null || true"; }

port_taken_by_other() {
  local ours
  ours=$(relay_pid)
  relay "ss -lunpH 'sport = :$PORT' 2>/dev/null" | grep -q . || return 1
  [ -z "$ours" ] && return 0
  ! relay "kill -0 $ours 2>/dev/null"
}

# ── Relay and publisher ─────────────────────────────────────────────────────────

CURRENT_CC=""

start_relay() {
  local cc=$1
  stop_relay
  port_taken_by_other && die "something else listens on UDP $PORT on the relay host"
  log "Starting the relay (congestion_control: $cc)..."
  local cert=$RELAY_PROJECT/apps/relay/cert/cert.pem key=$RELAY_PROJECT/apps/relay/cert/key.pem
  if $PLAYER; then
    cert=$REMOTE_DIR/cert.pem; key=$REMOTE_DIR/key.pem
    CERT_HASH=$(relay "mkdir -p $REMOTE_DIR && openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes \
      -days 13 -subj /CN=localhost -keyout $key -out $cert 2>/dev/null \
      && openssl x509 -in $cert -outform der | openssl dgst -sha256 -hex | sed 's/.*= //'")
    [ -n "$CERT_HASH" ] || die "no certificate for the relay"
  fi
  relay "mkdir -p $REMOTE_DIR && cat > $REMOTE_DIR/relay-$cc.yaml" <<YAML
bind: '[::]:$PORT'
cert_file: $cert
key_file: $key
congestion_control: $cc
# tc counts a segmentation-offload buffer as one packet, which would make the
# emulated queue many times longer than set.
segmentation_offload: false
probe:
  enable: true
$PROBE_LIMITS_YAML
$RELAY_API_YAML
YAML
  # `;`, not `&&`: `a && b &` would background a subshell that keeps SSH waiting,
  # and $! would name the subshell instead of the relay.
  # tokio sizes its worker pool from the CPU affinity, so a pinned relay runs one worker.
  local pin=""
  if [ -n "$RELAY_CPU" ]; then
    pin="taskset -c $RELAY_CPU"
  fi
  relay "cd $RELAY_PROJECT; nohup $pin target/release/relay --config $REMOTE_DIR/relay-$cc.yaml \
    > $REMOTE_DIR/relay.log 2>&1 < /dev/null & echo \$! > $REMOTE_DIR/relay.pid"
  sleep 2
  relay "kill -0 \$(cat $REMOTE_DIR/relay.pid)" || die "the relay did not start: $(relay "tail -5 $REMOTE_DIR/relay.log")"
  if [ -n "$RELAY_CPU" ]; then
    log "The relay runs on CPUs $RELAY_CPU: $(relay "taskset -cp \$(cat $REMOTE_DIR/relay.pid) | sed 's/.*: //'; \
      ls /proc/\$(cat $REMOTE_DIR/relay.pid)/task | wc -l") (CPUs, threads)"
  fi
  CURRENT_CC=$cc
  start_publisher
}

stop_relay() {
  stop_publisher
  relay "[ -f $REMOTE_DIR/relay.pid ] && kill -INT \$(cat $REMOTE_DIR/relay.pid) 2>/dev/null; rm -f $REMOTE_DIR/relay.pid; true"
  sleep 1
}

# One publisher per track: `live`, or with --traces one per rung of the ladder. For
# the browser player, one headless Chrome that publishes every rung.
start_publisher() {
  if $PLAYER; then
    start_video_publisher
    return
  fi

  local interval=$(( 1000 / FPS ))
  local pin=""
  if [ -n "$RELAY_CPU" ]; then
    # shortcut: reads thread_siblings_list as a comma list, as on the relay host; a host that
    # writes ranges (0-1) would need them expanded
    pin="taskset -c $(relay "siblings=; for r in ${RELAY_CPU//,/ }; do \
      siblings=\$siblings,\$(cat /sys/devices/system/cpu/cpu\$r/topology/thread_siblings_list); done; \
      for c in \$(seq 0 \$((\$(nproc --all) - 1))); do [[ \"\$siblings,\" == *\",\$c,\"* ]] || echo \$c; done | paste -sd,")"
  fi
  local tracks
  if [ -n "$TRACES" ]; then
    tracks=${LADDER//,/ }
  else
    tracks=live
  fi

  for track in $tracks; do
    local bitrate=$LIVE name=live
    if [ "$track" != live ]; then
      bitrate=$track; name=r$track
    fi
    # A constant bitrate: --interval ms between objects of payload bytes.
    local payload=$(( bitrate * interval / 8000 ))
    log "Starting the publisher of $name: ${bitrate} bit/s, $payload bytes every ${interval} ms"
    relay "cd $RELAY_PROJECT; nohup $pin target/release/client --server moqt://127.0.0.1:$PORT \
      --no-cert-validation --command publish --namespace $NAMESPACE --track-name $name \
      --payload-size $payload --interval $interval --objects-per-group $FPS \
      --group-count 1000000 --timestamp > $REMOTE_DIR/publisher-$name.log 2>&1 < /dev/null & \
      echo \$! > $REMOTE_DIR/publisher-$name.pid"
  done
  sleep 3
}

stop_publisher() {
  # Chrome writes its profile for a moment after it is told to stop
  relay "for pid in $REMOTE_DIR/publisher-*.pid; do [ -f \$pid ] && kill \$(cat \$pid) 2>/dev/null; rm -f \$pid; done; \
    sleep 1; rm -rf $REMOTE_DIR/chrome-publisher; true"
}

# The page server and Chrome both count as publishers, so either one down restarts both.
start_video_publisher() {
  local page="http://127.0.0.1:$PUBLISH_PAGE_PORT/publish.html?relay=https://127.0.0.1:$PORT&certHash=$CERT_HASH"
  page+="&namespace=$VIDEO_NAMESPACE&ladder=$LADDER"
  log "Starting the video publisher: $LADDER"
  relay "cd $RELAY_PROJECT; rm -f $REMOTE_DIR/publish.jsonl; rm -rf $REMOTE_DIR/chrome-publisher; \
    nohup python3 scripts/probing/player/serve.py $PUBLISH_PAGE_PORT $REMOTE_DIR/publish.jsonl $VIDEO \
      > $REMOTE_DIR/publisher-serve.log 2>&1 < /dev/null & echo \$! > $REMOTE_DIR/publisher-serve.pid; sleep 1; \
    nohup google-chrome --headless=new --user-data-dir=$REMOTE_DIR/chrome-publisher --no-first-run \
      --password-store=basic --autoplay-policy=no-user-gesture-required '$page' \
      > $REMOTE_DIR/publisher-chrome.log 2>&1 < /dev/null & echo \$! > $REMOTE_DIR/publisher-chrome.pid"

  local waited
  for waited in $(seq 1 30); do
    relay "grep -q '\"rates\"' $REMOTE_DIR/publish.jsonl 2>/dev/null" && return 0
    sleep 1
  done
  die "the video publisher did not start: $(relay "tail -c 400 $REMOTE_DIR/publish.jsonl 2>/dev/null")"
}

ensure_running() {
  local alive stale=""
  # A browser publisher whose session died keeps its Chrome running but stops posting its rates
  if $PLAYER; then
    stale="[ \$((\$(date +%s) - \$(stat -c %Y $REMOTE_DIR/publish.jsonl 2>/dev/null || echo 0))) -lt $PUBLISHER_STALE_S ] || echo down;"
  fi
  alive=$(relay "kill -0 \$(cat $REMOTE_DIR/relay.pid 2>/dev/null) 2>/dev/null && echo relay; \
    for pid in $REMOTE_DIR/publisher-*.pid; do kill -0 \$(cat \$pid 2>/dev/null) 2>/dev/null || echo down; done; \
    ls $REMOTE_DIR/publisher-*.pid >/dev/null 2>&1 || echo down; $stale true")
  if ! grep -q relay <<<"$alive"; then
    log "The relay is down; restarting it"
    start_relay "$CURRENT_CC"
  elif grep -q down <<<"$alive" && $PLAYER; then
    # The relay keeps a restarted browser publisher's tracks from flowing, so it restarts too
    log "The video publisher is down; restarting it with the relay"
    start_relay "$CURRENT_CC"
  elif grep -q down <<<"$alive"; then
    log "A publisher is down; restarting them"
    stop_publisher
    start_publisher
  fi

  if [ "$CROSS" != none ] && { [ -z "$CROSS_PID" ] || ! kill -0 "$CROSS_PID" 2>/dev/null; }; then
    start_cross
  fi
}

# ── Cross traffic ───────────────────────────────────────────────────────────────

CROSS_PID=""
OFFLOAD_SAVED=""

# One long flow from the relay host to this machine, marked into the same tc class as
# the relay's traffic so both share the queue: Cubic over TCP (iperf3 in reverse) or
# BBRv3 over QUIC (perf, which downloads from its server).
setup_cross() {
  local iface proto
  iface=$(relay "ip route get $SUBSCRIBER_IP" | awk '{for(i=1;i<=NF;i++) if ($i=="dev") {print $(i+1); exit}}')
  # TCP hands tc 64 kB segmentation buffers, which the queue limit in packets cannot
  # bound; off for the run, restored by cleanup. perf turns off its own UDP offload.
  OFFLOAD_SAVED="$iface $(relay "ethtool -k $iface" | awk '/^tcp-segmentation-offload:/{t=$2} /^generic-segmentation-offload:/{g=$2} END{print t, g}')"
  log "Cross traffic: one $CROSS flow from port $CROSS_PORT; tso and gso off on $iface (were: ${OFFLOAD_SAVED#* })"
  relay "sudo ethtool -K $iface tso off gso off" || die "ethtool failed on the relay host"
  proto=tcp
  if [ "$CROSS" = quic-bbr3 ]; then
    proto=udp
  fi
  relay "sudo iptables -t mangle -C OUTPUT -p $proto --sport $CROSS_PORT -d $SUBSCRIBER_IP -j MARK --set-mark $TC_MARK 2>/dev/null \
    || sudo iptables -t mangle -A OUTPUT -p $proto --sport $CROSS_PORT -d $SUBSCRIBER_IP -j MARK --set-mark $TC_MARK" \
    || die "iptables failed on the relay host"
  relay "mkdir -p $REMOTE_DIR"
  if [ "$CROSS" = tcp ]; then
    relay "iperf3 -s -p $CROSS_PORT -D -I $REMOTE_DIR/iperf.pid --logfile $REMOTE_DIR/iperf.log" \
      || die "iperf3 server did not start on the relay host"
  else
    relay "nohup $PERF server --listen 0.0.0.0:$CROSS_PORT --congestion bbr3 --no-gso > $REMOTE_DIR/perf.log 2>&1 < /dev/null & echo \$! > $REMOTE_DIR/perf.pid" \
      || die "perf server did not start on the relay host"
  fi
  setup_flow_counters "$proto"
  sleep 1
}

start_cross() {
  if [ -n "$CROSS_PID" ]; then
    log "The cross-traffic flow is down; restarting it"
  fi
  if [ "$CROSS" = tcp ]; then
    iperf3 -c "$RELAY_IP" -p "$CROSS_PORT" -B "$SUBSCRIBER_IP" -R -C cubic -t 86400 -i 10 \
      > "$OUTPUT_DIR/cross.log" 2>&1 &
  else
    "$PERF" client "$RELAY_IP:$CROSS_PORT" --local-addr "$SUBSCRIBER_IP:0" \
      --download-size 1G --upload-size 0 --duration 86400 --interval 10 \
      > "$OUTPUT_DIR/cross.log" 2>&1 &
  fi
  CROSS_PID=$!
  sleep 5
}

# Byte counters on this host for the relay's flow and the cross-traffic flow, in a
# chain of their own, read by sample_flows.
setup_flow_counters() {
  local proto=$1
  sudo -n iptables -t mangle -N PROBING_FLOWS 2>/dev/null || sudo -n iptables -t mangle -F PROBING_FLOWS \
    || die "iptables needs passwordless sudo on this host"
  sudo -n iptables -t mangle -A PROBING_FLOWS -p udp --sport "$PORT"
  sudo -n iptables -t mangle -A PROBING_FLOWS -p "$proto" --sport "$CROSS_PORT"
  sudo -n iptables -t mangle -C PREROUTING -s "$RELAY_IP" -j PROBING_FLOWS 2>/dev/null \
    || sudo -n iptables -t mangle -A PREROUTING -s "$RELAY_IP" -j PROBING_FLOWS
}

teardown_flow_counters() {
  sudo -n iptables -t mangle -D PREROUTING -s "$RELAY_IP" -j PROBING_FLOWS 2>/dev/null || true
  sudo -n iptables -t mangle -F PROBING_FLOWS 2>/dev/null || true
  sudo -n iptables -t mangle -X PROBING_FLOWS 2>/dev/null || true
}

# Prints "<time>,<relay bytes>,<cross bytes>" every 200 ms: the bytes received so far
# from each flow, by this host's clock.
sample_flows() {
  while true; do
    echo "$(date +%s%6N),$(sudo -n iptables -t mangle -L PROBING_FLOWS -v -x -n | awk 'NR > 2 {printf "%s%s", sep, $2; sep = ","}')"
    sleep 0.2
  done
}

teardown_cross() {
  if [ -n "$CROSS_PID" ]; then
    kill "$CROSS_PID" 2>/dev/null || true
  fi
  CROSS_PID=""
  relay "for f in $REMOTE_DIR/iperf.pid $REMOTE_DIR/perf.pid; do [ -f \$f ] && kill \$(cat \$f) 2>/dev/null; rm -f \$f; done; \
    for proto in tcp udp; do sudo iptables -t mangle -D OUTPUT -p \$proto --sport $CROSS_PORT -d $SUBSCRIBER_IP -j MARK --set-mark $TC_MARK 2>/dev/null; done; true"
  teardown_flow_counters
  if [ -n "$OFFLOAD_SAVED" ]; then
    read -r iface tso gso <<<"$OFFLOAD_SAVED"
    relay "sudo ethtool -K $iface tso $tso gso $gso" || log "could not restore tso/gso on $iface: set tso $tso gso $gso"
    OFFLOAD_SAVED=""
  fi
}

# ── Link shaping ────────────────────────────────────────────────────────────────

set_link() {
  local rate=$1 delay=$2 queue=$3 loss=$4
  log "Link: rate=${rate} delay=${delay}ms queue=${queue}ms loss=${loss}% jitter=${JITTER}ms"
  relay "sudo bash $RELAY_PROJECT/scripts/tc/set_bandwidth.sh $rate $SUBSCRIBER_IP $TC_MARK $delay set $queue $loss $JITTER >/dev/null" \
    || die "tc failed on the relay host"
  echo "$(date +%s%6N),$rate,$delay,$queue,$loss" >> "$OUTPUT_DIR/link.csv"
  sleep 2
}

clear_link() {
  relay "sudo bash $RELAY_PROJECT/scripts/tc/set_bandwidth.sh 0 $SUBSCRIBER_IP $TC_MARK 0 purge >/dev/null 2>&1; true"
}

cleanup() {
  log "Cleaning up: link, relay, publisher, cross traffic, lock"
  if [ -n "$PLAYER_PIDS" ]; then
    kill $PLAYER_PIDS 2>/dev/null || true
  fi
  relay "[ -f $REMOTE_DIR/trace.pid ] && kill \$(cat $REMOTE_DIR/trace.pid) 2>/dev/null; rm -f $REMOTE_DIR/trace.pid; true"
  teardown_cross
  clear_link
  stop_relay
  if [ -n "$HTB_RESTORE" ]; then
    restore_root_htb
  fi
  if [ -n "$CPU_IDLE_LIMITED" ]; then
    sudo -n cpupower idle-set -E >/dev/null || log "WARNING: could not re-enable this host's CPU idle states"
  fi
  relay "rm -rf $LOCK"
}
trap cleanup EXIT
trap 'exit 143' TERM INT

# ── Cells ───────────────────────────────────────────────────────────────────────

# Seconds a probe can run: its d, or the relay's maximum when it names none.
probe_seconds() {
  local d
  d=$(grep -oE '(^|-)d[0-9]+' <<<"$1" | grep -oE '[0-9]+' || true)
  echo $(( ${d:-5000} / 1000 + 1 ))
}

# The steps of a trace: one "<second> <bit/s>" line each, then "<second> end".
# With --trace-reference every rate is scaled to that reference capacity.
trace_steps() {
  # A recorded trace plays as cut (see analysis/make_traces.py).
  if [ -f "$SCRIPT_DIR/traces/$1.steps" ]; then
    cat "$SCRIPT_DIR/traces/$1.steps"
    return
  fi
  local reference=4000000
  [ "$1" = A ] && reference=2000000
  native_trace_steps "$1" | awk -v to="${TRACE_REFERENCE:-$reference}" -v from="$reference" \
    '$2 == "end" {print; next} {printf "%d %d\n", $1, $2 * to / from}'
}

native_trace_steps() {
  case "$1" in
    # RFC 8867 section 5.1 with a 2 Mbps reference.
    A) printf '%s\n' "0 2000000" "40 5000000" "60 1200000" "80 2000000" "100 end" ;;
    # RFC 8867 section 5.2's schedule with a 4 Mbps reference.
    B) printf '%s\n' "0 8000000" "25 4000000" "50 7000000" "75 2000000" "100 4000000" "125 end" ;;
    # Room for the 4 Mbps rung for 9 s, then 4 s without; 13 s is no multiple of
    # the 5 s between probes, so the drops land at every point of a probe.
    C) local t
       for t in $(seq 0 13 117); do
         printf '%s\n' "$t 4720000" "$(( t + 9 )) 2360000"
       done
       echo "130 end" ;;
    # Just under the 4 Mbps rung.
    D) printf '%s\n' "0 3800000" "120 end" ;;
  esac
}

# The play page's query for a browser player method.
player_query() {
  case "$1" in
    swma*|throughput*|lolp*) echo "abr=$1" ;;
    *) echo "probe=$1" ;;
  esac
}

# Plays a trace on the relay host's tc. Prints one "<time>,<bit/s>" line per step,
# timed by this host's clock as the step is applied, the clock the client logs by.
play_trace() {
  local trace=$1 delay=$2 queue=$3 loss=$4
  relay "bash -s" <<<"$(
    echo "echo \$\$ > $REMOTE_DIR/trace.pid"
    echo 'start=$(date +%s%N)'
    while read -r at rate; do
      echo "while [ \$(( (\$(date +%s%N) - start) / 1000000 )) -lt $(( at * 1000 )) ]; do sleep 0.01; done"
      [ "$rate" = end ] && break
      echo "sudo bash $RELAY_PROJECT/scripts/tc/set_bandwidth.sh $rate $SUBSCRIBER_IP $TC_MARK $delay set $queue $loss $JITTER >/dev/null && echo $rate"
    done < <(trace_steps "$trace")
  )" | while read -r rate; do echo "$(date +%s%6N),$rate"; done
}

trace_seconds() {
  trace_steps "$1" | awk '$2 == "end" {print $1}'
}

run_trace_cell() {
  local cell=$1 cc=$2 trace=$3 delay=$4 queue=$5 loss=$6 method=$7 rep=$8 last_try=${9:-}
  local out="$OUTPUT_DIR/$cell"
  local seconds
  seconds=$(trace_seconds "$trace")
  set_link "$(trace_steps "$trace" | awk 'NR == 1 {print $2}')" "$delay" "$queue" "$loss"

  play_trace "$trace" "$delay" "$queue" "$loss" > "$out.link.csv" &
  local trace_pid=$!
  RUST_LOG=info timeout $(( seconds + 30 )) "$CLIENT" --server "moqt://$RELAY_IP:$PORT" --no-cert-validation \
    --command subscribe --namespace "$NAMESPACE" --track-name "r${LADDER%%,*}" --duration "$seconds" \
    --abr-ladder "$LADDER" --abr-method "$method" --abr-probe-ms "$PROBE_MS" --probe-log "$out.csv" \
    > "$out.client.log" 2>&1 || log "client exited with $?"
  wait "$trace_pid" || log "the trace exited with $?"

  python3 "$SCRIPT_DIR/trace_result.py" "$out" --cc "$cc" --trace "$trace" --delay "$delay" \
    --queue "$queue" --loss "$loss" --method "$method" --rep "$rep" --ladder "$LADDER" $last_try
}

run_player_cell() {
  local cell=$1 cc=$2 trace=$3 delay=$4 queue=$5 loss=$6 method=$7 rep=$8 last_try=${9:-}
  local out="$OUTPUT_DIR/$cell"
  local seconds
  seconds=$(trace_seconds "$trace")
  set_link "$(trace_steps "$trace" | awk 'NR == 1 {print $2}')" "$delay" "$queue" "$loss"

  local source="moqt://$RELAY_IP:$PORT%23msf:${VIDEO_NAMESPACE//\//-}--catalog"
  rm -f "$out.player.jsonl"; rm -rf "$OUTPUT_DIR/.chrome"
  python3 "$SCRIPT_DIR/player/serve.py" "$PLAY_PAGE_PORT" "$out.player.jsonl" > /dev/null 2>&1 &
  local serve_pid=$!
  sleep 1
  play_trace "$trace" "$delay" "$queue" "$loss" > "$out.link.csv" &
  local trace_pid=$!
  local flows_pid=""
  if [ "$CROSS" != none ]; then
    sample_flows > "$out.flows.csv" &
    flows_pid=$!
  fi
  # Off GNOME Keyring: with no desktop session its unlock prompt fails and Chrome never loads the page
  google-chrome --headless=new --user-data-dir="$OUTPUT_DIR/.chrome" --no-first-run \
    --password-store=basic --autoplay-policy=no-user-gesture-required \
    "http://127.0.0.1:$PLAY_PAGE_PORT/play.html?source=$source&certHash=$CERT_HASH&$(player_query "$method")" \
    > "$out.chrome.log" 2>&1 < /dev/null &
  local chrome_pid=$!
  PLAYER_PIDS="$serve_pid $chrome_pid $flows_pid"

  wait "$trace_pid" || log "the trace exited with $?"
  # The page posts its log once a second
  sleep 2
  kill "$chrome_pid" "$serve_pid" $flows_pid 2>/dev/null || true
  wait "$chrome_pid" "$serve_pid" $flows_pid 2>/dev/null || true
  PLAYER_PIDS=""
  rm -rf "$OUTPUT_DIR/.chrome"

  python3 "$SCRIPT_DIR/player_result.py" "$out" --cc "$cc" --trace "$trace" --delay "$delay" \
    --queue "$queue" --loss "$loss" --method "$method" --rep "$rep" --ladder "$LADDER" --cross "$CROSS" $last_try
}

run_cell() {
  if $PLAYER; then
    run_player_cell "$@"
    return
  fi
  if [ -n "$TRACES" ]; then
    run_trace_cell "$@"
    return
  fi
  local cell=$1 cc=$2 rate=$3 delay=$4 queue=$5 loss=$6 probe=$7 rep=$8 last_try=${9:-}
  local out="$OUTPUT_DIR/$cell"
  # The client ends the session once the probe is over; this only caps it. A paced
  # probe on a slow link drains for several times its duration.
  local seconds=$(( WARMUP + $(probe_seconds "$probe") + 20 ))
  local offset
  offset=$(relay "stat -c %s $REMOTE_DIR/relay.log")

  RUST_LOG=info timeout $(( seconds + 30 )) "$CLIENT" --server "moqt://$RELAY_IP:$PORT" --no-cert-validation \
    --command subscribe --namespace "$NAMESPACE" --track-name live --duration "$seconds" \
    --probe "$probe" --probe-after "$WARMUP" --probe-count 1 --probe-log "$out.csv" \
    > "$out.client.log" 2>&1 || log "client exited with $?"

  relay "tail -c +$(( offset + 1 )) $REMOTE_DIR/relay.log" \
    | sed 's/\x1b\[[0-9;]*m//g' | grep 'relay::probe' | sed 's/^.*relay::probe: //' > "$out.relay.jsonl" || true

  python3 "$SCRIPT_DIR/cell_result.py" "$out" --cc "$cc" --rate "$rate" --delay "$delay" \
    --queue "$queue" --loss "$loss" --probe "$probe" --rep "$rep" --live "$LIVE" --next "$NEXT" \
    --warmup "$WARMUP" $last_try
}

# ── Load test (part 2, A) ───────────────────────────────────────────────────────

# The relay's probe limits for a --limits value, as lines of its probe section.
limits_yaml() {
  case "$1" in
    default) ;;
    c8) echo "  relay_concurrent: 8" ;;
    off) printf '  relay_concurrent: 10000\n  relay_total_rate: 100000000000\n' ;;
  esac
}

# One trial: n viewers for --trial-s seconds, with the relay and this host sampled
# throughout. Exits as load_result.py does: 0 every viewer served, 1 not, 2 the tester
# was the limit. A resumed run reads a trial that finished before.
run_load_trial() {
  local trial=$1 n=$2 schedule=$3 baseline_us=$4
  local out="$OUTPUT_DIR/$trial"
  if [ -f "$out.json" ]; then
    python3 -c "import json, sys; t = json.load(open('$out.json')); sys.exit(2 if t['tester_limited'] else 0 if t['pass'] else 1)"
    return
  fi

  local every=$PROBE_EVERY order=staggered
  local probe_args=()
  case "$schedule" in
    aligned) order=aligned ;;
    every2) every=2 ;;
  esac
  if [ "$schedule" != none ]; then
    # The last probe starts before the trial ends, whatever a viewer's offset
    probe_args=(--probe "$LOAD_PROBE" --probe-after "$MEASURE_FROM" --probe-every "$every"
      --probe-schedule "$order" --probe-count $(( (TRIAL_S - MEASURE_FROM) / every - 1 )))
  fi
  # Every session starts within the first 15 s, before the measured window
  local ramp=$(( (n + 14) / 15 ))
  if [ "$ramp" -lt 50 ]; then
    ramp=50
  fi

  log "Trial $trial: $n viewers"
  ensure_running
  relay "nohup python3 $RELAY_PROJECT/scripts/probing/sample_host.py --pid \$(cat $REMOTE_DIR/relay.pid) \
    --iface $RELAY_IFACE > $REMOTE_DIR/sample.csv 2>/dev/null < /dev/null & echo \$! > $REMOTE_DIR/sample.pid"
  RUST_LOG=warn "$CLIENT" --server "moqt://$RELAY_IP:$PORT" --no-cert-validation --command subscribe \
    --namespace "$NAMESPACE" --track-name live --duration "$TRIAL_S" --sessions "$n" --controls "$CONTROLS" \
    --ramp "$ramp" --measure-from "$MEASURE_FROM" --report "$out.report.json" "${probe_args[@]}" \
    > "$out.client.log" 2>&1 &
  local client_pid=$!
  python3 "$SCRIPT_DIR/sample_host.py" --pid "$client_pid" --iface "$SUBSCRIBER_IFACE" > "$out.tester.csv" &
  local sampler_pid=$!
  # The client stops at --duration; this only ends a hang
  ( sleep $(( TRIAL_S + 60 )); kill "$client_pid" 2>/dev/null ) &
  local guard_pid=$!
  wait "$client_pid" || log "client exited with $?"
  kill "$guard_pid" "$sampler_pid" 2>/dev/null || true

  relay "kill \$(cat $REMOTE_DIR/sample.pid) 2>/dev/null; cat $REMOTE_DIR/sample.csv" > "$out.relay.csv" || true
  relay "curl -s 'http://127.0.0.1:$API_PORT/api/v1/latency?window=60s'" > "$out.relay-latency.json" || true
  python3 "$SCRIPT_DIR/load_result.py" trial "$out" --n "$n" --baseline-us "$baseline_us" \
    --bound-ms "$DELAY_BOUND" --nic-mbps "$NIC_MBPS"
}

# The capacity search of one cell (RFC 2544's): double the viewers from --viewers until a
# trial fails, then bisect to within --precision percent.
search_capacity() {
  local cell=$1 cc=$2 limits=$3 schedule=$4 rep=$5 baseline_us=$6
  local n=$VIEWERS_START lo=0 hi=0 rc tolerance
  local trials=()

  while true; do
    rc=0
    run_load_trial "${cell}_n$n" "$n" "$schedule" "$baseline_us" || rc=$?
    trials+=("$OUTPUT_DIR/${cell}_n$n")
    if [ "$rc" -eq 2 ]; then
      log "The client host was the limit at $n viewers; stopping the search"
      break
    fi
    if [ "$rc" -eq 0 ]; then
      lo=$n
    else
      hi=$n
    fi

    if [ "$hi" -eq 0 ]; then
      if [ "$n" -ge "$VIEWERS_MAX" ]; then
        break
      fi
      n=$(( n * 2 > VIEWERS_MAX ? VIEWERS_MAX : n * 2 ))
      continue
    fi
    tolerance=$(( lo * PRECISION / 100 ))
    if [ "$tolerance" -lt 1 ]; then
      tolerance=1
    fi
    if [ $(( hi - lo )) -le "$tolerance" ]; then
      break
    fi
    n=$(( (lo + hi) / 2 ))
    # A trial needs at least one viewer that probes
    if [ "$n" -le "$CONTROLS" ]; then
      break
    fi
  done

  python3 "$SCRIPT_DIR/load_result.py" cell "$OUTPUT_DIR/$cell" --cc "$cc" --limits "$limits" \
    --schedule "$schedule" --rep "$rep" --trials "${trials[@]}"
}

# Every viewer count of --sweep, whatever the trial before found: the relay's cost by load.
run_sweep() {
  local cell=$1 cc=$2 limits=$3 schedule=$4 rep=$5 baseline_us=$6
  local n viewers trials=()
  IFS=, read -r -a viewers <<<"$SWEEP"

  for n in "${viewers[@]}"; do
    run_load_trial "${cell}_n$n" "$n" "$schedule" "$baseline_us" || true
    trials+=("$OUTPUT_DIR/${cell}_n$n")
  done

  python3 "$SCRIPT_DIR/load_result.py" cell "$OUTPUT_DIR/$cell" --cc "$cc" --limits "$limits" \
    --schedule "$schedule" --rep "$rep" --sweep --trials "${trials[@]}"
}

# An ACPI interrupt storm on the relay host (as GPE 0x69 on its HP ZBook firmware) takes CPU 0,
# and the NIC's packets wait behind it whenever their interrupt lands there.
check_interrupt_storm() {
  local per_second
  per_second=$(relay "a=\$(awk '/ acpi\$/ {s=0; for (i=2; i<NF-2; i++) s+=\$i; print s}' /proc/interrupts); sleep 1; \
    b=\$(awk '/ acpi\$/ {s=0; for (i=2; i<NF-2; i++) s+=\$i; print s}' /proc/interrupts); echo \$(( b - a ))")
  if [ "${per_second:-0}" -gt 500 ]; then
    log "WARNING: $per_second ACPI interrupts a second on the relay host: an interrupt storm adds jitter"
    return 1
  fi
}

# The shaping scripts leave a root HTB on the relay host's NIC. A load test runs unshaped, so
# all the relay's traffic is unclassified and goes through HTB's 1,000-packet direct FIFO, which
# drops a frame's fan-out burst past about 350 viewers. The load test takes the HTB off for the
# run, so the host's default qdisc carries it, and puts it back on exit: the root, its classes
# and their fw filters. It refuses to when the HTB holds more than it can put back.
remove_root_htb() {
  local qdiscs classes filters
  qdiscs=$(relay "tc qdisc show dev $RELAY_IFACE")
  if ! grep -q '^qdisc htb 1: root ' <<<"$qdiscs"; then
    return 0
  fi
  grep -q '^qdisc htb 1: root .* default 0 ' <<<"$qdiscs" \
    || die "the relay host's root HTB has a default class; take it off by hand before a load test"
  if grep -v '^qdisc htb 1: root \|^qdisc ingress \|^qdisc clsact ' <<<"$qdiscs" | grep -q .; then
    die "the relay host's root HTB has leaf qdiscs; take them off by hand before a load test"
  fi
  classes=$(relay "tc -d class show dev $RELAY_IFACE")
  filters=$(relay "tc filter show dev $RELAY_IFACE parent 1:")
  if grep 'handle' <<<"$filters" | grep -vq ' fw '; then
    die "the relay host's root HTB has filters other than fw; take it off by hand before a load test"
  fi

  HTB_RESTORE="tc qdisc add dev $RELAY_IFACE root handle 1: htb default 0"
  HTB_RESTORE+=$(awk -v dev="$RELAY_IFACE" '$1 == "class" && $2 == "htb" {
      for (i = 4; i < NF; i++) f[$i] = $(i + 1)
      sub(/\/.*/, "", f["burst"])
      printf "; tc class add dev %s parent 1: classid %s htb rate %s ceil %s prio %s burst %s quantum %s",
        dev, $3, f["rate"], f["ceil"], f["prio"], f["burst"], f["quantum"]
    }' <<<"$classes")
  HTB_RESTORE+=$(awk -v dev="$RELAY_IFACE" '/handle/ {
      for (i = 1; i < NF; i++) f[$i] = $(i + 1)
      printf "; tc filter add dev %s parent 1: protocol ip prio 0 handle %s fw flowid %s", dev, f["handle"], f["classid"]
    }' <<<"$filters")
  # Kept with the results, to put it back by hand if cleanup can't
  printf '%s\n' "$qdiscs" "$classes" "$filters" "# restore: $HTB_RESTORE" > "$OUTPUT_DIR/relay-htb.txt"

  relay "sudo tc qdisc del dev $RELAY_IFACE root" || die "could not take the root HTB off the relay host"
  log "Root HTB off the relay host's $RELAY_IFACE for the run (restore: $OUTPUT_DIR/relay-htb.txt)"
}

restore_root_htb() {
  if relay "sudo bash -c '$HTB_RESTORE'" && relay "tc qdisc show dev $RELAY_IFACE" | grep -q '^qdisc htb 1: root '; then
    log "Root HTB back on the relay host's $RELAY_IFACE"
    HTB_RESTORE=
  else
    log "WARNING: could not put the root HTB back on the relay host; see $OUTPUT_DIR/relay-htb.txt"
  fi
}

run_load() {
  RELAY_IFACE=$(relay "ip route get $SUBSCRIBER_IP" | awk '{for(i=1;i<=NF;i++) if ($i=="dev") {print $(i+1); exit}}')
  [ -n "$RELAY_IFACE" ] || die "no route from the relay host to $SUBSCRIBER_IP"
  # The relay host's CPU is what A measures
  if relay "pgrep -x chrome >/dev/null"; then
    die "a desktop Chrome runs on the relay host; close it before a load test"
  fi
  check_interrupt_storm || die "stop the ACPI interrupt storm on the relay host first (dev/probing-study-notes.md)"
  # The relay sends one object to every viewer back to back, a burst at line rate. A tester CPU
  # waking from deep sleep (about 1 ms) collects it too late and the NIC drops the rest, so the
  # tester keeps only the idle states that wake within 10 µs; cleanup re-enables them all.
  sudo -n cpupower idle-set -D 10 >/dev/null || die "cpupower idle-set failed on this host (needs sudo)"
  CPU_IDLE_LIMITED=1
  log "Tester CPU idle states limited to a 10 µs wake latency"

  RELAY_API_YAML=$(printf 'api:\n  enable: true\n  bind: 127.0.0.1:%s\n  features: [health, latency]' "$API_PORT")
  clear_link
  remove_root_htb

  local cc limits schedule rep cell baseline baseline_us pending
  IFS=, read -r -a LIMIT_LIST <<<"$LIMITS"
  IFS=, read -r -a SCHEDULE_LIST <<<"$SCHEDULES"
  for cc in "${CCS[@]}"; do for limits in "${LIMIT_LIST[@]}"; do
    pending=false
    for schedule in "${SCHEDULE_LIST[@]}"; do for rep in $(seq 1 "$REPS"); do
      [ -f "$OUTPUT_DIR/${cc}_${limits}_${schedule}_rep$rep.json" ] || pending=true
    done; done
    if ! $pending; then
      continue
    fi

    PROBE_LIMITS_YAML=$(limits_yaml "$limits")
    start_relay "$cc"
    # The baseline delay: the control viewers alone, nothing else on the relay
    baseline="${cc}_${limits}_baseline"
    run_load_trial "$baseline" "$CONTROLS" none 1000000000 || true
    baseline_us=$(python3 "$SCRIPT_DIR/load_result.py" baseline "$OUTPUT_DIR/$baseline") \
      || die "no baseline: $(tail -3 "$OUTPUT_DIR/$baseline.client.log")"
    log "Baseline live p99 ($cc, limits $limits): $(( baseline_us / 1000 )) ms"

    for schedule in "${SCHEDULE_LIST[@]}"; do for rep in $(seq 1 "$REPS"); do
      cell="${cc}_${limits}_${schedule}_rep$rep"
      [ -f "$OUTPUT_DIR/$cell.json" ] && continue
      log "--- $cell ---"
      if [ -n "$SWEEP" ]; then
        run_sweep "$cell" "$cc" "$limits" "$schedule" "$rep" "$baseline_us"
      else
        search_capacity "$cell" "$cc" "$limits" "$schedule" "$rep" "$baseline_us"
      fi
    done; done
  done; done
}

write_metadata() {
  python3 - "$OUTPUT_DIR/experiment-metadata.json" <<PYEOF
import json, sys
json.dump({
  "kind": "probing",
  "source": "$LOCAL_SOURCE",
  "command": "$INVOCATION",
  "relay": "$RELAY_SSH",
  "subscriber_ip": "$SUBSCRIBER_IP",
  "subscriber_interface": "$SUBSCRIBER_IFACE",
  "cc": "$CC_LIST".split(","), "rates": [] if "$TRACES" else [int(r) for r in "$RATES".split(",")],
  "delays_ms": [int(d) for d in "$DELAYS".split(",")],
  "queues_ms": [int(q) for q in "$QUEUES".split(",")],
  "losses_pct": [float(l) for l in "$LOSSES".split(",")],
  "jitter_ms": $JITTER,
  "probes": "$PROBES".split(","), "reps": $REPS,
  "live_bps": $LIVE, "next_bps": $NEXT, "fps": $FPS, "warmup_s": $WARMUP, "cross": "$CROSS",
  "traces": "$TRACES".split(",") if "$TRACES" else [],
  "ladder": [int(b) for b in "$LADDER".split(",")], "probe_ms": $PROBE_MS,
  "methods": "$METHODS".split(","), "video": "$VIDEO",
  "trace_reference_bps": int("$TRACE_REFERENCE") if "$TRACE_REFERENCE" else None,
  "load": {
    "schedules": "$SCHEDULES".split(","), "limits": "$LIMITS".split(","), "probe": "$LOAD_PROBE",
    "probe_every_s": $PROBE_EVERY, "controls": $CONTROLS, "viewers_start": $VIEWERS_START,
    "viewers_max": $VIEWERS_MAX, "trial_s": $TRIAL_S, "measure_from_s": $MEASURE_FROM,
    "precision_pct": $PRECISION, "delay_bound_ms": $DELAY_BOUND, "nic_mbps": $NIC_MBPS,
  } if "$LOAD" == "true" else None,
  "relay_cpus": [int(c) for c in "$RELAY_CPU".split(",")] if "$RELAY_CPU" else None,
}, open(sys.argv[1], "w"), indent=2)
PYEOF
}

IFS=, read -r -a CCS <<<"$CC_LIST"
IFS=, read -r -a RATE_LIST <<<"$RATES"
IFS=, read -r -a DELAY_LIST <<<"$DELAYS"
IFS=, read -r -a QUEUE_LIST <<<"$QUEUES"
IFS=, read -r -a LOSS_LIST <<<"$LOSSES"
IFS=, read -r -a PROBE_LIST <<<"$PROBES"

check_interrupt_storm || true
if $LOAD; then
  log "Run $RUN_ID: load test, subscriber $SUBSCRIBER_IP on $SUBSCRIBER_IFACE, relay $RELAY_IP"
  write_metadata
  run_load
  python3 "$SCRIPT_DIR/load_result.py" --summarize "$OUTPUT_DIR" > "$OUTPUT_DIR/results.md"
  log "Done: $OUTPUT_DIR/results.md"
  exit 0
fi

TOTAL=$(( ${#CCS[@]} * ${#RATE_LIST[@]} * ${#DELAY_LIST[@]} * ${#QUEUE_LIST[@]} * ${#LOSS_LIST[@]} * ${#PROBE_LIST[@]} * REPS ))
log "Run $RUN_ID: subscriber $SUBSCRIBER_IP on $SUBSCRIBER_IFACE, relay $RELAY_IP"
log "Total runs: $TOTAL"
write_metadata
if [ "$CROSS" != none ]; then
  setup_cross
fi

done_count=0
for cc in "${CCS[@]}"; do
  pending=false
  for rate in "${RATE_LIST[@]}"; do for delay in "${DELAY_LIST[@]}"; do for queue in "${QUEUE_LIST[@]}"; do
  for loss in "${LOSS_LIST[@]}"; do for probe in "${PROBE_LIST[@]}"; do for rep in $(seq 1 "$REPS"); do
    [ -f "$OUTPUT_DIR/${cc}_c${rate}_d${delay}_q${queue}_l${loss}_${probe}_rep${rep}.json" ] || pending=true
  done; done; done; done; done; done
  if ! $pending; then
    done_count=$(( done_count + ${#RATE_LIST[@]} * ${#DELAY_LIST[@]} * ${#QUEUE_LIST[@]} * ${#LOSS_LIST[@]} * ${#PROBE_LIST[@]} * REPS ))
    continue
  fi

  start_relay "$cc"
  for rate in "${RATE_LIST[@]}"; do for delay in "${DELAY_LIST[@]}"; do for queue in "${QUEUE_LIST[@]}"; do
  for loss in "${LOSS_LIST[@]}"; do
    # A trace sets the link itself, cell by cell.
    link_set=false
    if [ -n "$TRACES" ]; then
      link_set=true
    fi
    for probe in "${PROBE_LIST[@]}"; do for rep in $(seq 1 "$REPS"); do
      cell="${cc}_c${rate}_d${delay}_q${queue}_l${loss}_${probe}_rep${rep}"
      done_count=$(( done_count + 1 ))
      [ -f "$OUTPUT_DIR/$cell.json" ] && continue
      if ! $link_set; then
        set_link "$rate" "$delay" "$queue" "$loss"
        link_set=true
      fi

      log "--- ${cell%_rep*} rep $rep --- ($done_count/$TOTAL)"
      ensure_running
      run_cell "$cell" "$cc" "$rate" "$delay" "$queue" "$loss" "$probe" "$rep" \
        || { log "cell failed; retrying once"; ensure_running; sleep 2; \
             run_cell "$cell" "$cc" "$rate" "$delay" "$queue" "$loss" "$probe" "$rep" --last-try || true; }
    done; done
  done; done; done; done
done

if $PLAYER; then
  python3 "$SCRIPT_DIR/player_result.py" --summarize "$OUTPUT_DIR" > "$OUTPUT_DIR/results.md"
elif [ -n "$TRACES" ]; then
  python3 "$SCRIPT_DIR/trace_result.py" --summarize "$OUTPUT_DIR" > "$OUTPUT_DIR/results.md"
else
  python3 "$SCRIPT_DIR/summarize.py" "$OUTPUT_DIR" > "$OUTPUT_DIR/results.md"
fi
log "Done: $OUTPUT_DIR/results.md"
