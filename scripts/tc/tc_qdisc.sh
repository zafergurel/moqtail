#!/usr/bin/env bash

# Sets up HTB bandwidth shaping and/or netem delay on an interface for a
# specific destination IP/port, using iptables packet marking.
#
# Usage:
#   ./tc_qdisc.sh <rate_bps> <interface> <dest_addr> <port> <proto> <mark> [delay_ms] [queue_ms] [loss_pct] [jitter_ms]
#
#   rate_bps  : bandwidth cap in bps; 0 = no bandwidth limit (delay-only)
#   delay_ms  : one-way downstream delay in ms (default 0)
#   queue_ms  : drop-tail queue at rate_bps, in ms of drain time (default: netem's
#               1000 packets, whatever the rate)
#   loss_pct  : random loss in percent, such as 0.5 (default 0)
#   jitter_ms : netem slots: packets wait for the next slot, opened at random intervals of
#               up to jitter_ms, and leave in a burst, in order, as on Wi-Fi (default 0)
#
# At least one of rate_bps > 0, delay_ms > 0, queue_ms or loss_pct must be set.
# Calling it again changes the class and its netem leaf in place, so a rate change
# keeps the packets already queued.

TC="/usr/sbin/tc"
IPTABLES="/usr/sbin/iptables"

RATE="$1"
INTERFACE_1="$2"
DEST_ADDRESS="$3"
PORT="$4"
PROTO="$5"
MARK="$6"
DELAY_MS="${7:-0}"
QUEUE_MS="${8:-}"
LOSS_PCT="${9:-0}"
JITTER_MS="${10:-0}"

MARK_HEX=$(printf '%x' "$MARK")

# Delay-only: substitute a 1 Gbps dummy rate so HTB passes everything through
# but the class handle exists as a netem attachment point.
if [ "$RATE" -eq 0 ] 2>/dev/null; then
  if [ "$DELAY_MS" -gt 0 ] 2>/dev/null || [ -n "$QUEUE_MS" ] || [ "$LOSS_PCT" != "0" ] || [ "$JITTER_MS" != "0" ]; then
    RATE=1000000000
  else
    echo "Neither rate nor delay specified — nothing to do."
    exit 0
  fi
fi

CEIL=$(echo "$RATE*1.1" | bc | cut -d. -f1)

if [ -z "$INTERFACE_1" ] || [ -z "$DEST_ADDRESS" ] || [ -z "$PORT" ] || [ -z "$RATE" ] || [ -z "$CEIL" ]; then
  echo "Usage: ./tc_qdisc.sh <rate_bps> <interface> <dest_addr> <port> <proto> <mark> [delay_ms]"
  exit 1
fi

# ── HTB root qdisc ────────────────────────────────────────────────────────────

if $TC qdisc show dev $INTERFACE_1 | grep -q "qdisc htb 1:"; then
  echo "root qdisc already exists"
else
  echo "adding root qdisc"
  $TC qdisc add dev $INTERFACE_1 root handle 1: htb
fi

# ── HTB class ─────────────────────────────────────────────────────────────────

if $TC class show dev $INTERFACE_1 | grep -q "class htb 1:${MARK_HEX}"; then
  echo "class 1:${MARK} (1:0x${MARK_HEX}) already exists, updating rate and ceiling"
  $TC class change dev $INTERFACE_1 parent 1: classid 1:${MARK_HEX} htb rate $RATE ceil $CEIL prio 0 burst 15k quantum 1514
else
  echo "adding class 1:${MARK} (1:0x${MARK_HEX})"
  $TC class add dev $INTERFACE_1 parent 1: classid 1:${MARK_HEX} htb rate $RATE ceil $CEIL prio 0 burst 15k quantum 1514
fi

# ── netem leaf qdisc (delay) ──────────────────────────────────────────────────

# netem holds the packets it delays as well as the backlog, so its limit covers
# both: the packets that arrive at RATE over queue_ms + delay_ms. A sender that
# fills the path MTU sends 1500-byte frames on Ethernet; one that uses segmentation
# offload hands tc much larger buffers, which this limit cannot bound.
NETEM="delay ${DELAY_MS}ms"
if [ -n "$QUEUE_MS" ]; then
  LIMIT=$(( RATE / 8 * (QUEUE_MS + DELAY_MS) / 1000 / 1500 ))
  [ "$LIMIT" -lt 4 ] && LIMIT=4
  NETEM="$NETEM limit $LIMIT"
fi
if [ "$LOSS_PCT" != "0" ]; then
  NETEM="$NETEM loss random ${LOSS_PCT}%"
fi
if [ "$JITTER_MS" != "0" ]; then
  NETEM="$NETEM slot 0ms ${JITTER_MS}ms"
fi

if [ "$DELAY_MS" -gt 0 ] 2>/dev/null || [ -n "$QUEUE_MS" ] || [ "$LOSS_PCT" != "0" ] || [ "$JITTER_MS" != "0" ]; then
  CURRENT=$($TC qdisc show dev $INTERFACE_1 parent 1:${MARK_HEX})
  # "change" keeps slots it isn't given, so dropping them needs a new netem
  if echo "$CURRENT" | grep -q "qdisc netem" && { [ "$JITTER_MS" != "0" ] || ! echo "$CURRENT" | grep -q "slot"; }; then
    echo "changing netem under class 1:${MARK_HEX}: $NETEM"
    $TC qdisc change dev $INTERFACE_1 parent 1:${MARK_HEX} netem $NETEM
  else
    $TC qdisc del dev $INTERFACE_1 parent 1:${MARK_HEX} 2>/dev/null || true
    echo "adding netem under class 1:${MARK_HEX}: $NETEM"
    $TC qdisc add dev $INTERFACE_1 parent 1:${MARK_HEX} netem $NETEM
  fi
else
  $TC qdisc del dev $INTERFACE_1 parent 1:${MARK_HEX} 2>/dev/null || true
fi

# ── tc filter ─────────────────────────────────────────────────────────────────

if $TC filter show dev $INTERFACE_1 | grep -q "classid 1:${MARK_HEX}"; then
  echo "filter 1:${MARK} (1:0x${MARK_HEX}) already exists"
else
  echo "adding filter 1:${MARK} (1:0x${MARK_HEX})"
  $TC filter add dev $INTERFACE_1 parent 1: prio 0 protocol ip handle $MARK fw flowid 1:$MARK_HEX
fi

# ── iptables MARK rule ────────────────────────────────────────────────────────

if $IPTABLES -n -L OUTPUT -t mangle | grep -q -E "MARK.+$DEST_ADDRESS.+$PROTO.+$PORT.+MARK set 0x${MARK_HEX}"; then
  echo "iptables rule already exists for $PROTO → $DEST_ADDRESS:$PORT mark $MARK (0x${MARK_HEX})"
else
  echo "adding iptables rule for $PROTO → $DEST_ADDRESS:$PORT mark $MARK"
  $IPTABLES -A OUTPUT -t mangle -p $PROTO --sport $PORT -d $DEST_ADDRESS -j MARK --set-mark $MARK
fi
