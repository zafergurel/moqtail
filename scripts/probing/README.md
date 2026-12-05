# Probing experiments

Measures probe tracks on a shaped link: a subscriber plays a live track, runs one
probe, and the scripts record what arrived and whether each verdict rule got the
link right. The test plan these scripts serve is `dev/probing-plan.md`.

| Host            | Role                                                   | Folder                            |
| --------------- | ------------------------------------------------------ | --------------------------------- |
| hp (subscriber) | `expctl-probing` on port 8081, the client, the results | `~/projects/moqtail-probing`      |
| ubuntu (relay)  | the relay, the live publisher, `tc` towards hp         | `~/projects/moqtail/probing-test` |

Both folders are copies made by `deploy.sh`, apart from the hosts' own checkouts.

## Deploy

From a development machine, after a change:

```bash
bash scripts/probing/deploy.sh
```

It copies the checkout to both hosts, stamps both with the same `SOURCE`, and builds
the relay and the client. An experiment refuses to start when the two stamps differ.

## Install the service on hp

Once:

```bash
mkdir -p ~/.config/expctl-probing ~/.config/systemd/user
echo "EXPCTL_TOKEN=$(python3 -c 'import secrets; print(secrets.token_urlsafe(24))')" > ~/.config/expctl-probing/env
chmod 600 ~/.config/expctl-probing/env
ln -sf ~/projects/moqtail-probing/scripts/probing/expctl-probing.service ~/.config/systemd/user/
systemctl --user daemon-reload && systemctl --user enable --now expctl-probing
```

## Run

From any machine with the token:

```bash
export EXPCTL_URL=http://zafer-hp:8081 EXPCTL_TOKEN_FILE=~/.config/expctl-probing/token
scripts/expctl/expctl start --name phase1-bbr -- --cc bbr --rates 2000000,3600000,4000000,4700000,6000000,12000000 \
  --probes d1000-r3000000,d1000-r3440000,d1000-r3710000,b375000-d1000 --reps 10
scripts/expctl/expctl list
scripts/expctl/expctl log <id>
scripts/expctl/expctl report <id>
```

`stop` ends a run and clears the link; `resume` continues it, skipping every cell
that has a `<cell>.json`. See `bash scripts/probing/experiment.sh --help` for the
options.

With `--cross tcp` a run also starts an iperf3 server on the relay host (TCP port 5299) and one long Cubic flow from it to hp, marked into the probing tc class. For the
run it turns TSO and GSO off on the relay host's interface, so that the queue limit
counts real packets, and turns them back to their earlier state when it ends.

With `--traces` a cell is one session on a ladder of renditions instead of one probe. The
relay host runs a publisher per rung (track `r<bitrate>`), the link rate follows the trace
(see `trace_steps` in `experiment.sh`), and the client switches with `--abr-ladder` and
`--abr-method none|paced`. `trace_result.py` scores the cells and writes `results.md`:

```bash
scripts/expctl/expctl start --name p3-bbr -- --cc bbr --reps 10 --traces A,B,C,D --methods none,paced
```

With the methods `fetch` and `track`, a trace cell plays real video in the browser player
instead, with `abr({ probe: 'fetch' | 'track' })`. Build the pages in `player/` before
deploying, since `deploy.sh` copies the built `player/dist/`:

```bash
(cd libs/moqtail-ts && npm run build) && npx vite build --config scripts/probing/player/vite.config.ts
scripts/expctl/expctl start --name p4-bbr -- --cc bbr --reps 10 --traces A,B,C,D --methods fetch,track \
  --video /path/on/the/relay/host/video.mp4
```

The relay host runs headless Chrome with `player/publish.html`: it loops the video and
publishes one CMAF rendition per rung of `--ladder`, namespace `probing/video`, from one
WebCodecs encoder each. hp runs headless Chrome with `player/play.html`, which logs every ABR
decision, rendition change and stall. `player/serve.py` serves the pages on each host's
localhost. Each relay start makes a certificate valid for 13 days, which Chrome accepts by
its hash. A browser publisher that restarts restarts the relay with it: after a publisher restart,
the relay delivered no objects of its tracks, even to a new subscriber.
`player_result.py` scores the cells.

## Relay load test

`--load` measures the relay's capacity (part 2, A; see `dev/probing-study-2-plan.md`, "The
reference model"): the most viewers it serves on an unshaped link, each losing no object and
with its live p99 within `--delay-bound` ms of a baseline trial of the control viewers alone. One
viewer that fails to connect doesn't fail a trial; two do.
A cell is one capacity search: trials of `--trial-s` seconds, doubling the viewers from
`--viewers` until one fails, then bisecting. All viewers come from one client process on hp
(`--sessions`), playing the `live` track (`--live` bit/s in `--fps` objects a second, 1 Mbps
in 30 by default); all but `--controls` of them probe with `--load-probe` on each of
`--schedules`. With `--sweep <list>`, a cell runs each of those viewer counts instead of a
search, and the summary adds a table of the relay's cost by load. `--relay-cpu <list>` pins the relay to those CPUs of the relay host, for its capacity per core and
how it scales with cores; the publisher keeps off those cores and their sibling threads.

```bash
scripts/expctl/expctl start --name a2-cubic -- --load --cc cubic --reps 3 --limits default,c8,off
scripts/expctl/expctl start --name a2-sweep -- --load --cc cubic --reps 3 --sweep 50,100,200,300,400,500
scripts/expctl/expctl start --name a2-core-100k -- --load --cc cubic --reps 3 --schedules none \
  --relay-cpu 3 --live 100000 --max-viewers 2000
```

`sample_host.py` samples the relay process and its host on the relay host, and the client and
its host on hp, every second. A trial counts only while hp stays under 80 % of its CPU and its
NIC (`--nic-mbps`), and neither its NIC nor its UDP sockets drop a packet. The relay runs its API on 127.0.0.1 so each trial keeps its object
processing times. For the run, hp keeps only the CPU idle states that wake within 10 µs
(`cpupower idle-set -D 10`, re-enabled on exit): from deeper sleep it collects the relay's
bursts to every viewer too late, and its USB NIC drops them. The run also takes the root HTB
the shaping scripts leave off the relay host's NIC, and puts it back on exit: the relay's
unshaped traffic would otherwise go through HTB's 1,000-packet direct queue, which drops a
frame's burst to a few hundred viewers. `relay-htb.txt` in the results keeps the commands that
put it back. Close the desktop Chrome on the relay host first: the run refuses to start
while one runs. `load_result.py` scores trials and cells, and summarizes the run.

## Files of a run

In `results/<id>/` on hp:

| File                        | Holds                                                                     |
| --------------------------- | ------------------------------------------------------------------------- |
| `experiment-metadata.json`  | The source stamp, the subscriber's address and interface, the matrix      |
| `link.csv`                  | Every link change, with its time                                          |
| `cross.log`                 | The iperf3 cross-traffic flow, with `--cross tcp`                         |
| `<cell>.json`               | The cell's measurements; its presence marks the cell done                 |
| `<cell>.csv`                | Every object received, live and probe                                     |
| `<cell>.csv.probes.jsonl`   | The client's summary of the probe                                         |
| `<cell>.relay.jsonl`        | The relay's record of the probe                                           |
| `<cell>.client.log`         | The client's log                                                          |
| `<cell>.link.csv`           | With `--traces`: each link rate step, by hp's clock                       |
| `<cell>_n<N>.report.json`   | With `--load`: the client's report of a trial of N viewers                |
| `<cell>_n<N>.relay.csv`     | With `--load`: the relay process and host, every second                   |
| `<cell>_n<N>.tester.csv`    | With `--load`: the client process and hp, every second                    |
| `<cell>_n<N>.json`          | With `--load`: the trial's verdict; `<cell>.json` holds the capacity      |
| `relay-htb.txt`             | With `--load`: the relay host's root HTB, and the commands to put it back |
| `<cell>.csv.switches.jsonl` | With `--traces`: each switch the client made, and why                     |
| `<cell>.player.jsonl`       | With `fetch` or `track`: what the browser player logged                   |
| `<cell>.chrome.log`         | With `fetch` or `track`: headless Chrome's own output                     |
| `results.md`                | `summarize.py` output, written when the run ends                          |

## Sharing the relay host

The switch experiments (`scripts/experiment.sh` in the hosts' own checkouts) use the
same relay host, port and link, and stop any process named `relay` there. Run one kind
at a time. The probing run takes a lock on the relay host and refuses to start while
another process listens on UDP 4433, but the switch experiments do not check it.
