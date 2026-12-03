#!/usr/bin/env bash

usage() {
  echo "Usage: ./set_bandwidth.sh <rate_bps> <client_ip> <mark> [delay_ms] [op] [queue_ms] [loss_pct] [jitter_ms]"
  echo "  rate_bps : bandwidth cap in bps (0 = no limit)"
  echo "  delay_ms : one-way downstream delay in ms (default 0)"
  echo "  op       : set (default), del (the iptables rule), or purge (rule, class,"
  echo "             leaf and filter of this mark, leaving every other mark alone)"
  echo "  queue_ms : drop-tail queue in ms of drain time at rate_bps (default: 1000 packets)"
  echo "  loss_pct : random loss in percent (default 0)"
  echo "  jitter_ms: netem slots opened at random intervals of up to this (default 0)"
  exit 1
}

SCRIPT=$(realpath "$0")
CURRENT_DIR=$(dirname "$SCRIPT")

echo "Current dir: $CURRENT_DIR"

if [ -f "$CURRENT_DIR/.env" ]; then
  source $CURRENT_DIR/.env
fi

if [ -z "$INTERFACE" ]; then
  echo "Please set the INTERFACE variable in .env file"
  exit 1
fi

TC="/sbin/tc"
IPTABLES="/usr/sbin/iptables"

PORT="4433"
PROTO="udp"

RATE="$1"
DEST_ADDRESS="$2"
MARK="$3"
DELAY_MS="${4:-0}"
OP="${5:-set}"
QUEUE_MS="${6:-}"
LOSS_PCT="${7:-0}"
JITTER_MS="${8:-0}"

if [ -z "$RATE" ] || [ -z "$DEST_ADDRESS" ] || [ -z "$MARK" ]; then
  usage
fi

if [[ $OP == "set" ]]; then
  echo "Applying tc: rate=${RATE}bps delay=${DELAY_MS}ms queue=${QUEUE_MS:-default}ms loss=${LOSS_PCT}% jitter=${JITTER_MS}ms"
  $CURRENT_DIR/tc_qdisc.sh $RATE $INTERFACE $DEST_ADDRESS $PORT $PROTO $MARK $DELAY_MS "$QUEUE_MS" $LOSS_PCT $JITTER_MS
elif [[ $OP == "del" ]]; then
  echo "Deleting tc rule"
  $CURRENT_DIR/delete_iptable_rule.sh $DEST_ADDRESS $MARK
elif [[ $OP == "purge" ]]; then
  echo "Removing everything of mark $MARK"
  $CURRENT_DIR/delete_iptable_rule.sh $DEST_ADDRESS $MARK
  MARK_HEX=$(printf '%x' "$MARK")
  PREF=$(/usr/sbin/tc filter show dev $INTERFACE parent 1: | grep "handle 0x${MARK_HEX} " | grep -o 'pref [0-9]*' | head -1 | cut -d' ' -f2)
  if [ -n "$PREF" ]; then
    /usr/sbin/tc filter del dev $INTERFACE parent 1: pref $PREF handle 0x${MARK_HEX} protocol ip fw
  fi
  /usr/sbin/tc qdisc del dev $INTERFACE parent 1:${MARK_HEX} 2>/dev/null || true
  /usr/sbin/tc class del dev $INTERFACE classid 1:${MARK_HEX} 2>/dev/null || true
else
  usage
fi
