# Probe tracks study: analysis scripts

The scripts that turned the study's raw runs into the numbers in `dev/probing-plan.md`, the
paper and the deck. Each takes paths as arguments; run them with any Python 3 except where
P.1203 is needed.

P.1203 scores need the ITU-T reference implementation, `itu-p1203`. Its licence allows
non-commercial research only. It isn't on PyPI and doesn't install on Python 3.14; install it
from its repository in a virtual environment of its own:

```bash
python3.12 -m venv ~/.venvs/p1203 && ~/.venvs/p1203/bin/pip install git+https://github.com/itu-p1203/itu-p1203
```

## Part 1

| Script            | Input                             | Output                                                                                                    |
| ----------------- | --------------------------------- | --------------------------------------------------------------------------------------------------------- |
| `p1c_compare.py`  | Phase 1 run directories           | Per probe: WebRTC verdicts at 0.9 N and 1.18 N, at ratios 0.9 and 0.95, wrong of all links, live p95 rise |
| `p4_extract.py`   | The results directory             | Phase 4 `sessions.json` and `timelines.json`                                                              |
| `p1203_run.py`    | `timelines.json` (P.1203 venv)    | Per-session MOS and the means per trace, method and controller                                            |
| `p4_report.py`    | `sessions.json`, the MOS file     | The phase 4 session report (`dev/probing-phase4-sessions.md`)                                             |
| `p5_extract.py`   | The results directory             | Phase 5 sessions, with and without a competing flow                                                       |
| `p5_score.py`     | Phase 5 sessions (P.1203 venv)    | Scored sessions, the means and the track against FETCH permutation tests                                  |
| `p5_fill.py`      | Scored sessions, deck slide files | Fills the phase 5 slide placeholders                                                                      |
| `p5_score_lib.py` |                                   | The permutation test shared by `p5_fill.py`                                                               |
| `probe_peaks.py`  | None (a simulation)               | Probe peaks for viewers in step, by player timer jitter and the relay's retry time (`timers`, `retry`)    |

The run names the extract scripts read are the part 1 runs: `p4m-bbr`, `p4m-cubic` and
`p4m-bbr3` for phase 4, and those plus `p5-tcp` and `p5-quic-bbr3` for phase 5.

Phase 4, end to end:

```bash
python3 scripts/probing/analysis/p4_extract.py <results> p4_sessions.json p4_timelines.json
~/.venvs/p1203/bin/python scripts/probing/analysis/p1203_run.py p4_timelines.json p4_mos.json
python3 scripts/probing/analysis/p4_report.py p4_sessions.json p4_mos.json > dev/probing-phase4-sessions.md
```

## Part 2

| Script              | Input                    | Output                                                                                            |
| ------------------- | ------------------------ | ------------------------------------------------------------------------------------------------- |
| `pilot_sessions.py` | Pilot run directories    | Sessions in `p1203_run.py`'s format, trace tagged by run                                          |
| `rejudge_trend.py`  | Part 1 run directories   | Part 1's probes judged by rate, by delay trend over send stamps, and over the pacing schedule     |
| `r1_score.py`       | `r1-*` run directories   | The verdicts against the room each link had, and the rate at which one pass alone was wrong       |
| `r2_score.py`       | `r2-*` run directories   | FETCH against track probes in the player: the paper's table and the paired permutation tests      |
| `puffer_replay.py`  | A day of Puffer's logs   | Probes added to Puffer's ABRs where they missed an up-switch; probes at once, the limit, the cost |
| `trigger_arms.py`   | `trig-*` run directories | SWMA's probe triggers apart: stuck episodes, the gate's wants, live delay around probes, MOS      |

A day of Puffer's logs is a directory from the `puffer-data-release` bucket
(puffer.stanford.edu/data-description). `replay` reads `video_sent.sorted.csv` and
`video_acked.sorted.csv`, the day's two files sorted by time, since a few hundred rows are out of
place:

```bash
for n in video_sent video_acked; do tail -n +2 <day>/${n}_<day>.csv | LC_ALL=C sort -t, -k1,1n > <day>/$n.sorted.csv; done
python3 scripts/probing/analysis/puffer_replay.py replay <day>
python3 scripts/probing/analysis/puffer_replay.py load <day>
```

The trigger arms (`trig-base`, `trig-loss`, `trig-cross`), end to end:

```bash
python3 scripts/probing/analysis/trigger_arms.py timelines trig_timelines.json <run>...
~/.venvs/p1203/bin/python scripts/probing/analysis/p1203_run.py trig_timelines.json trig_mos.json
python3 scripts/probing/analysis/trigger_arms.py report --mos trig_mos.json <run>...
```

## Going back to part 1

Part 1 is tagged `probing-study-1` on `zafergurel/moqtail`. To run it again:

1. Check out the tag in a worktree of its own: `git worktree add ../moqtail-part1 probing-study-1`.
2. Build the library and the player pages there. `player/dist` is not in git:
   `(cd libs/moqtail-ts && npm ci && npm run build) && npx vite build --config scripts/probing/player/vite.config.ts`.
3. Deploy from that worktree: `bash scripts/probing/deploy.sh`. It copies the checkout to both
   hosts and builds the relay and the client there; `results/` and the hosts' `.env` files stay.
4. For BBRv3 runs, deploy the `probing-study-1-relay-bbr3` tag instead. Its relay pins quinn to
   the `probing-study-1` tag on `zafergurel/quinn`.
5. Phase 5's QUIC BBRv3 competitor runs quinn's perf tool with a `--no-gso` flag: tag
   `probing-study-1-perf` on `zafergurel/quinn` (branch `perf-no-gso`). On both hosts:
   `git clone -b probing-study-1-perf https://github.com/zafergurel/quinn ~/projects/quinn-bbr3 && cd ~/projects/quinn-bbr3 && cargo build --release -p perf`.
   `experiment.sh` looks for it at `~/projects/quinn-bbr3/target/release/quinn-perf` (`PERF`).
6. The analysis scripts are in this directory at tag `probing-study-1-analysis`; part 1's own
   tag predates them.

The raw results of part 1 are backed up outside the hosts, in `~/development/moqtail-probing-results`
on the development machine.
