#!/usr/bin/env python3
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

"""Samples one process and its host every second, until killed: --pid <pid> --iface <name>.

Prints CSV of cumulative counters from /proc, which load_result.py turns into rates: the
process's CPU ticks and memory, the host's CPU ticks, the interface's bytes, packets and
drops, the NIC's missed packets, and the host's UDP socket buffer overflows. The first line is a comment with the clock
ticks per second and the CPU count.
"""
import argparse
import os
import re
import subprocess
import sys
import time

COLUMNS = ["t_us", "proc_utime", "proc_stime", "rss_kb", "threads", "cpu_total", "cpu_idle",
           "cpu_softirq", "rx_bytes", "rx_packets", "rx_dropped", "tx_bytes", "tx_packets", "tx_dropped",
           "nic_rx_missed", "udp_rcvbuf_errors", "udp_sndbuf_errors"]


def process(pid):
    # The command name is in parentheses and may hold spaces: split after it
    fields = open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()
    utime, stime = int(fields[11]), int(fields[12])
    status = dict(line.split(":", 1) for line in open(f"/proc/{pid}/status") if ":" in line)
    return utime, stime, int(status["VmRSS"].split()[0]), int(status["Threads"])


def host_cpu():
    # cpu user nice system idle iowait irq softirq steal ...
    ticks = [int(x) for x in open("/proc/stat").readline().split()[1:]]
    return sum(ticks), ticks[3] + ticks[4], ticks[6]


def interface(iface):
    base = f"/sys/class/net/{iface}/statistics"
    names = ["rx_bytes", "rx_packets", "rx_dropped", "tx_bytes", "tx_packets", "tx_dropped"]
    return [int(open(f"{base}/{name}").read()) for name in names]


def nic_missed(iface):
    # Packets the NIC dropped for want of a buffer, before the driver saw them. Some drivers
    # (r8152) count them only in ethtool -S, not in /sys/class/net/*/statistics.
    try:
        stats = subprocess.run(["ethtool", "-S", iface], capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return int(open(f"/sys/class/net/{iface}/statistics/rx_missed_errors").read())
    return sum(int(m[1]) for m in re.finditer(r"^\s*rx_missed(?:_errors)?: (\d+)$", stats, re.M))


def udp_buffer_errors():
    # The Udp lines of /proc/net/snmp: names, then values
    names, values = [line.split() for line in open("/proc/net/snmp") if line.startswith("Udp:")][:2]
    row = dict(zip(names[1:], map(int, values[1:])))
    return row["RcvbufErrors"], row["SndbufErrors"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pid", type=int, required=True)
    ap.add_argument("--iface", required=True)
    ap.add_argument("--interval", type=float, default=1.0)
    a = ap.parse_args()

    print(f"# clk_tck={os.sysconf('SC_CLK_TCK')} cpus={os.cpu_count()}")
    print(",".join(COLUMNS), flush=True)
    while True:
        try:
            row = [time.time_ns() // 1000, *process(a.pid), *host_cpu(), *interface(a.iface), nic_missed(a.iface),
                   *udp_buffer_errors()]
        except (FileNotFoundError, ProcessLookupError):
            return 0
        print(",".join(str(x) for x in row), flush=True)
        time.sleep(a.interval)


if __name__ == "__main__":
    sys.exit(main())
