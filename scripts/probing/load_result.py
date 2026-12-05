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

"""Scores the relay load test (part 2, A): trials, capacity searches, and a run summary.

  load_result.py baseline <trial>            prints the baseline delay: the median of the
                                             viewers' live delay p99, in microseconds
  load_result.py trial <trial> --n N --baseline-us B [--bound-ms 50] [--nic-mbps 934]
                                             writes <trial>.json; exits 0 if every viewer
                                             was served, 1 if not, 2 if the tester was the limit
  load_result.py cell <cell> --trials <trial>...
                                             writes <cell>.json with the capacity found
  load_result.py --summarize <results dir>   prints the run's table

A trial is <trial>.report.json (the client's load report), <trial>.tester.csv and
<trial>.relay.csv (sample_host.py on the client host and the relay host).

A viewer is served when its session ended normally, it lost no object and its live delay p99
is within --bound-ms of the baseline's. A trial counts only while the client host stays under
80 % of its CPU and of its NIC, and its UDP sockets drop nothing for a full buffer: past that,
the tester would be measured, not the relay.
"""
import argparse
import json
import re
import statistics
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

TESTER_LIMIT = 0.8


def percentile(values, p):
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * p / 100))]


def read_samples(path):
    """Per-second rates from a sample_host.py CSV: CPU in % of one core (process) and of the
    host, memory in MB, the interface in Mbps and packets per second."""
    lines = Path(path).read_text().splitlines() if Path(path).is_file() else []
    if len(lines) < 4:
        return []
    meta = dict(kv.split("=") for kv in lines[0].lstrip("# ").split())
    tck, cpus = int(meta["clk_tck"]), int(meta["cpus"])
    columns = lines[1].split(",")
    rows = [dict(zip(columns, map(int, line.split(",")))) for line in lines[2:] if line.count(",") == len(columns) - 1]

    rates = []
    for a, b in zip(rows, rows[1:]):
        seconds = (b["t_us"] - a["t_us"]) / 1e6
        total = b["cpu_total"] - a["cpu_total"]
        if seconds <= 0 or total <= 0:
            continue
        rates.append({
            "t_us": b["t_us"],
            "proc_cpu": 100 * (b["proc_utime"] + b["proc_stime"] - a["proc_utime"] - a["proc_stime"]) / tck / seconds,
            "proc_sys": 100 * (b["proc_stime"] - a["proc_stime"]) / tck / seconds,
            "host_cpu": 100 * (1 - (b["cpu_idle"] - a["cpu_idle"]) / total),
            "softirq": 100 * (b["cpu_softirq"] - a["cpu_softirq"]) / total,
            "rss_mb": b["rss_kb"] / 1024,
            "threads": b["threads"],
            "rx_mbps": 8 * (b["rx_bytes"] - a["rx_bytes"]) / seconds / 1e6,
            "tx_mbps": 8 * (b["tx_bytes"] - a["tx_bytes"]) / seconds / 1e6,
            "tx_pps": (b["tx_packets"] - a["tx_packets"]) / seconds,
            # Linux also counts frames of protocols it doesn't handle as receive drops
            "rx_drops": b["rx_dropped"] - a["rx_dropped"],
            "tx_drops": b["tx_dropped"] - a["tx_dropped"],
            # The NIC had no buffer for them: on the client host, the tester collected them too late.
            # r8152 keeps the count in 16 bits, so a drop in it is a wrap.
            "nic_rx_missed": (b.get("nic_rx_missed", 0) - a.get("nic_rx_missed", 0)) % 65536,
            # A full socket buffer drops the packet: on the client host, the tester fell behind
            "udp_rcvbuf_errors": b.get("udp_rcvbuf_errors", 0) - a.get("udp_rcvbuf_errors", 0),
            "udp_sndbuf_errors": b.get("udp_sndbuf_errors", 0) - a.get("udp_sndbuf_errors", 0),
            "cpus": cpus,
        })
    return rates


def summarize_samples(rates, since_us):
    window = [r for r in rates if r["t_us"] >= since_us]
    if not window:
        return None
    out = {}
    for key in ("proc_cpu", "proc_sys", "host_cpu", "softirq", "rx_mbps", "tx_mbps", "tx_pps"):
        values = [r[key] for r in window]
        out[f"{key}_mean"] = round(statistics.mean(values), 2)
        out[f"{key}_p95"] = round(percentile(values, 95), 2)
    out["rss_mb_max"] = round(max(r["rss_mb"] for r in window), 1)
    out["threads_max"] = max(r["threads"] for r in window)
    out["rx_drops"] = sum(r["rx_drops"] for r in window)
    out["tx_drops"] = sum(r["tx_drops"] for r in window)
    out["nic_rx_missed"] = sum(r["nic_rx_missed"] for r in window)
    out["udp_rcvbuf_errors"] = sum(r["udp_rcvbuf_errors"] for r in window)
    out["udp_sndbuf_errors"] = sum(r["udp_sndbuf_errors"] for r in window)
    return out


def served(viewer, limit_us):
    """Why a viewer was not served, or None if it was."""
    if viewer["outcome"] != "Served":
        return viewer["outcome"]
    if viewer["objects"] == 0:
        return "no objects"
    if viewer["lost"] > 0:
        return "lost objects"
    if viewer["latency_us"]["p99"] is None or viewer["latency_us"]["p99"] > limit_us:
        return "late"
    return None


def baseline_us(report):
    return statistics.median(v["latency_us"]["p99"] for v in report["viewers"] if v["latency_us"]["p99"] is not None)


def score_trial(report, tester, relay, n, base_us, bound_ms, nic_mbps):
    """The trial's verdict: every viewer served, and the tester under its limits."""
    # Host samples count from where the client starts counting objects
    since_us = report.get("measure_from_us", 0)
    limit_us = base_us + bound_ms * 1000
    reasons = defaultdict(int)
    for viewer in report["viewers"]:
        why = served(viewer, limit_us)
        if why:
            reasons[why] += 1

    tester_stats = summarize_samples(tester, since_us)
    tester_limited = bool(tester_stats) and (
        tester_stats["host_cpu_p95"] > 100 * TESTER_LIMIT or tester_stats["rx_mbps_p95"] > TESTER_LIMIT * nic_mbps
        or tester_stats["udp_rcvbuf_errors"] > 0 or tester_stats["nic_rx_missed"] > 0)
    viewers = report["viewers"]
    # One handshake that failed among many is noise, not the relay's limit (the user's decision)
    failed = sum(reasons.values())
    passed = failed == 0 or (failed == 1 and reasons.get("ConnectFailed") == 1)
    return {
        "n": n,
        "pass": passed,
        "tester_limited": tester_limited,
        "served": len(viewers) - sum(reasons.values()),
        "not_served": dict(reasons),
        "baseline_p99_us": base_us,
        "limit_p99_us": limit_us,
        "p99_us_max": max((v["latency_us"]["p99"] or 0 for v in viewers), default=None),
        "p99_us_median": statistics.median([v["latency_us"]["p99"] or 0 for v in viewers]) if viewers else None,
        "control_p99_us_max": max((v["latency_us"]["p99"] or 0 for v in viewers if v["control"]), default=None),
        "lost": sum(v["lost"] for v in viewers),
        "probes": sum(v["probes"] for v in viewers),
        "probes_refused": sum(v["probes_refused"] for v in viewers),
        "probes_failed": sum(v["probes_failed"] for v in viewers),
        "relay": summarize_samples(relay, since_us),
        "tester": tester_stats,
    }


def capacity(trials):
    """The most viewers served: the largest passing n below every failing one."""
    failing = [t["n"] for t in trials if not t["pass"] and not t["tester_limited"]]
    ceiling = min(failing, default=None)
    passing = [t["n"] for t in trials if t["pass"] and not t["tester_limited"] and (ceiling is None or t["n"] < ceiling)]
    return {
        "capacity": max(passing, default=0),
        "first_failure": ceiling,
        # No failure seen: the capacity is at least what was tried
        "lower_bound_only": ceiling is None,
        "tester_limited": any(t["tester_limited"] for t in trials),
    }


def trial_main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("trial")
    ap.add_argument("--n", type=int, required=True)
    ap.add_argument("--baseline-us", type=float, required=True)
    ap.add_argument("--bound-ms", type=float, default=50)
    ap.add_argument("--nic-mbps", type=float, default=934)
    a = ap.parse_args(argv)

    trial = a.trial
    report_path = Path(f"{trial}.report.json")
    if not report_path.is_file():
        result = {"n": a.n, "pass": False, "tester_limited": False, "error": "no report"}
    else:
        result = score_trial(json.loads(report_path.read_text()), read_samples(f"{trial}.tester.csv"),
                             read_samples(f"{trial}.relay.csv"), a.n, a.baseline_us, a.bound_ms, a.nic_mbps)
    result["trial"] = Path(trial).name
    Path(f"{trial}.json").write_text(json.dumps(result, indent=2) + "\n")
    print(f"{Path(trial).name}: {'pass' if result['pass'] else 'fail'}"
          f"{' (tester limited)' if result['tester_limited'] else ''} {result.get('not_served', '')}")
    return 2 if result["tester_limited"] else 0 if result["pass"] else 1


def cell_main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("cell")
    ap.add_argument("--cc", required=True)
    ap.add_argument("--limits", required=True)
    ap.add_argument("--schedule", required=True)
    ap.add_argument("--rep", type=int, required=True)
    ap.add_argument("--trials", nargs="+", required=True)
    ap.add_argument("--sweep", action="store_true", help="the trials are a fixed list of loads, not a search")
    a = ap.parse_args(argv)

    trials = [json.loads(Path(f"{t}.json").read_text()) for t in a.trials]
    result = {"cell": Path(a.cell).name, "cc": a.cc, "limits": a.limits, "schedule": a.schedule, "rep": a.rep,
              "sweep": a.sweep, **capacity(trials), "trials": trials}
    Path(f"{a.cell}.json").write_text(json.dumps(result, indent=2) + "\n")
    print(f"{result['cell']}: capacity {result['capacity']}")
    return 0


def summarize(results):
    # A cell's own file, not its trials' (<cell>_n<N>.json, .report.json, ...)
    cells = [json.loads(p.read_text()) for p in sorted(results.glob("*_rep*.json"))
             if re.fullmatch(r".+_rep\d+", p.stem)]
    groups = defaultdict(list)
    # A sweep's tester-limited trials cap its "capacity" below loads it served: by-load table only
    for c in cells:
        if not c.get("sweep"):
            groups[(c["cc"], c["limits"], c["schedule"])].append(c)

    print(f"# Load run {results.name}\n")
    if not groups:
        print_sweep(cells)
        return
    print("Capacity: the most viewers served (no lost object, live p99 within the bound of the")
    print("baseline). Median over the repetitions, range in brackets; ≥ when no trial failed.")
    print("Cost: the share of capacity lost against no probes, same controller and limits.")
    print("Relay CPU and Mbps: means at the capacity trial.\n")
    print("| cc | limits | schedule | reps | capacity | cost | relay CPU % | relay Mbps | refused | tester limited |")
    print("|" + "---|" * 10)
    for key, group in sorted(groups.items()):
        caps = [c["capacity"] for c in group]
        median = statistics.median(caps)
        reference = groups.get((key[0], key[1], "none"))
        cost = "-"
        if reference and key[2] != "none":
            ref = statistics.median(c["capacity"] for c in reference)
            cost = f"{100 * (1 - median / ref):.0f} %" if ref else "-"
        at_capacity = [t for c in group for t in c["trials"] if t["n"] == c["capacity"] and t.get("relay")]
        cpu = statistics.mean(t["relay"]["proc_cpu_mean"] for t in at_capacity) if at_capacity else None
        mbps = statistics.mean(t["relay"]["tx_mbps_mean"] for t in at_capacity) if at_capacity else None
        refused = sum(t.get("probes_refused", 0) for t in at_capacity)
        bound = "≥ " if any(c["lower_bound_only"] for c in group) else ""
        print(f"| {' | '.join(key)} | {len(group)} | {bound}{median:g} [{min(caps)}–{max(caps)}] | {cost} "
              f"| {'-' if cpu is None else f'{cpu:.0f}'} | {'-' if mbps is None else f'{mbps:.0f}'} | {refused} "
              f"| {'yes' if any(c['tester_limited'] for c in group) else 'no'} |")

    if any(c.get("sweep") for c in cells):
        print_sweep([c for c in cells if c.get("sweep")])


def by_load(cells):
    """Each (cc, limits, schedule, viewers): the trials of every repetition."""
    rows = defaultdict(list)
    for c in cells:
        for t in c["trials"]:
            rows[(c["cc"], c["limits"], c["schedule"], t["n"])].append(t)
    return rows


def refused_share(trials):
    """The share of the trials' probes the relay refused, in %: '-' when none ran."""
    probes = sum(t.get("probes", 0) for t in trials)
    if not probes:
        return "-"
    return f"{100 * sum(t.get('probes_refused', 0) for t in trials) / probes:.0f}"


def print_sweep(cells):
    rows = by_load(cells)
    cpu = {key: statistics.median(t["relay"]["proc_cpu_mean"] for t in trials if t.get("relay"))
           for key, trials in rows.items() if any(t.get("relay") for t in trials)}

    print("\n## By load\n")
    print("Medians over the repetitions. Relay CPU in % of one core; added: over no probes at the same load.")
    # Live delay is measured across the hosts' clocks, whose offset moves between relay starts
    print("Viewer p99: the median viewer's live p99 over the baseline of the same relay start.\n")
    print("| cc | limits | schedule | viewers | reps | served | relay CPU % | added | relay Mbps | viewer p99 + ms "
          "| refused % | tester limited |")
    print("|" + "---|" * 12)
    for key, trials in sorted(rows.items(), key=lambda kv: (kv[0][:2], kv[0][2] != "none", kv[0][2], kv[0][3])):
        relay = [t["relay"] for t in trials if t.get("relay")]
        p99 = [t["p99_us_median"] - t["baseline_p99_us"] for t in trials if t.get("p99_us_median") is not None]
        if key not in cpu or not p99:
            print(f"| {' | '.join(key[:3])} | {key[3]} | {len(trials)} | - | - | - | - | - | - | - |")
            continue

        added = "-"
        reference = cpu.get((*key[:2], "none", key[3]))
        if key[2] != "none" and reference is not None:
            added = f"{cpu[key] - reference:+.1f}"
        mbps = statistics.median(r["tx_mbps_mean"] for r in relay)
        print(f"| {' | '.join(key[:3])} | {key[3]} | {len(trials)} | {sum(t['pass'] for t in trials)}/{len(trials)} "
              f"| {cpu[key]:.1f} | {added} | {mbps:.0f} | {statistics.median(p99) / 1000:+.1f} "
              f"| {refused_share(trials)} | {sum(t['tester_limited'] for t in trials)} |")


def self_test():
    viewer = {"outcome": "Served", "objects": 30, "lost": 0, "latency_us": {"p99": 40_000}, "control": True,
              "probes": 0, "probes_refused": 0, "probes_failed": 0}
    assert served(viewer, 50_000) is None
    assert served({**viewer, "lost": 1}, 50_000) == "lost objects"
    assert served({**viewer, "latency_us": {"p99": 60_000}}, 50_000) == "late"
    assert served({**viewer, "outcome": "ConnectFailed"}, 50_000) == "ConnectFailed"

    report = {"viewers": [viewer, {**viewer, "control": False, "latency_us": {"p99": 90_000}}]}
    t = score_trial(report, [], [], 2, 30_000, 50, 934)
    assert not t["pass"] and t["not_served"] == {"late": 1} and t["served"] == 1, t

    # One failed connection passes; two don't
    no_connect = {**viewer, "outcome": "ConnectFailed"}
    assert score_trial({"viewers": [viewer, no_connect]}, [], [], 2, 30_000, 50, 934)["pass"]
    assert not score_trial({"viewers": [viewer, no_connect, no_connect]}, [], [], 3, 30_000, 50, 934)["pass"]

    # A tester whose NIC missed packets limits the trial, whatever its CPU and rate
    columns = "t_us,proc_utime,proc_stime,rss_kb,threads,cpu_total,cpu_idle,cpu_softirq,rx_bytes,rx_packets," \
              "rx_dropped,tx_bytes,tx_packets,tx_dropped,nic_rx_missed,udp_rcvbuf_errors,udp_sndbuf_errors"
    with tempfile.TemporaryDirectory() as tmp:
        for before, after, limited in ((0, 0, False), (0, 3, True), (65534, 1, True)):
            path = Path(tmp, f"{after}.csv")
            path.write_text(f"# clk_tck=100 cpus=8\n{columns}\n0,0,0,0,1,0,0,0,0,0,0,0,0,0,{before},0,0\n"
                            f"1000000,0,0,0,1,800,700,0,0,0,0,0,0,0,{after},0,0\n")
            assert score_trial(report, read_samples(path), [], 2, 30_000, 50, 934)["tester_limited"] is limited
        assert read_samples(path)[0]["nic_rx_missed"] == 3

    trials = [{"n": 10, "pass": True, "tester_limited": False}, {"n": 20, "pass": False, "tester_limited": False},
              {"n": 15, "pass": True, "tester_limited": False}, {"n": 18, "pass": False, "tester_limited": False}]
    assert capacity(trials)["capacity"] == 15 and not capacity(trials)["lower_bound_only"]
    assert capacity(trials[:1])["lower_bound_only"]

    # By load: the added CPU is over no probes at the same viewers
    def sweep_trial(n, cpu):
        return {"n": n, "pass": True, "tester_limited": False, "p99_us_median": 5000, "baseline_p99_us": 2000,
                "probes_refused": 0,
                "relay": {"proc_cpu_mean": cpu, "tx_mbps_mean": n}}
    cells = [{"cc": "cubic", "limits": "default", "schedule": "none", "trials": [sweep_trial(100, 10.0)]},
             {"cc": "cubic", "limits": "default", "schedule": "every2", "trials": [sweep_trial(100, 14.0)]}]
    rows = by_load(cells)
    assert [t["relay"]["proc_cpu_mean"] for t in rows[("cubic", "default", "every2", 100)]] == [14.0]
    assert refused_share([{"probes": 100, "probes_refused": 87}, {"probes": 100, "probes_refused": 0}]) == "44"
    assert refused_share([{"probes": 0}]) == "-"


if __name__ == "__main__":
    self_test()
    commands = {"trial": trial_main, "cell": cell_main}
    if sys.argv[1:2] == ["--summarize"]:
        summarize(Path(sys.argv[2]))
        sys.exit(0)
    if sys.argv[1:2] == ["baseline"]:
        print(round(baseline_us(json.loads(Path(f"{sys.argv[2]}.report.json").read_text()))))
        sys.exit(0)
    sys.exit(commands[sys.argv[1]](sys.argv[2:]))
