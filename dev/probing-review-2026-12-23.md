# Q1 review of probe-without-mos.tex (2026-12-23)

Verdict: major revision, closer than the last round. The abstract claims, the verdict validation
and real-path evidence (recorded cellular traces) are now addressed. What is left is mostly
baselines, related work and consistency.

## Major

1. **PANDA is missing.** Li et al., "Probe and Adapt" (IEEE JSAC 2014) is the best-known ABR
   built on probing. Related work has no probe-based ABR and no network- or server-assisted
   ABR either: SAND, CMCD/CMSD, the server hints in MOQ discussions. A reviewer in this area
   will ask how Probe Tracks differ from PANDA and from server-side hints.
2. **The baselines are now the cited low-latency ABRs.** The intro says LoL+ and L2A "do well",
   and dash.js ships both. The gate was tested only on two throughput rules. Expect "does the
   gate help LoL+ or L2A?" At least one of them gated, or a reason why not, is needed.
3. **Two verdicts in one paper.** Phases 1–5 and the abstract's "never said a switch fits when
   the link was too small" use the rate rule. The ABR study uses the delay trend, backed by an
   offline re-judge and the gate's probe scoring. A reviewer will want phases 1–2's accuracy
   for the verdict that ships, as a table, or at least the re-judge numbers next to Tables
   III–IV.
4. **Is the trade worth it?** The gate trades bitrate (13–17 %) for stalls (23–29 %). On its
   own link it only delays ups, and on 3G it does nothing. The only quality judgement is a
   P.1203 check that the paper itself reads as a ranking. Needs one QoE model with stated stall
   weights (a linear QoE is already cited) and a sensitivity range, so the reader sees when the
   trade wins.
5. **The Puffer lower bound is an oracle.** It probes only when the recorded rate already shows
   room, so "2,487 caught" is what a perfect prober gets, not what Probe Tracks get. The upper
   bound has no quality outcome. Say "up to", and name a realistic policy's number, or both
   bounds, every time the count is quoted (abstract, conclusion).
6. **The cellular evidence is limited.**
   - The traces are old (HSDPA 2010–11, Sprout LTE 2012) and replay only the rate.
   - Ghent is scaled ÷7.
   - Norway mostly sits below the lowest rung, so the 3G result ("cost nothing") is mostly
     uninformative: about 3 probes a session.
   - Only 3 sessions per window.

   Expect requests for newer traces (5G, e.g. Lumos5G or the Irish 5G set), a lower bottom
   rung for 3G, and more reps.

7. **No sensitivity analysis.** The gate's parameters (two passes, 10 s freshness, 5–40 s
   backoff, the 0.9 margin, the 2σ bound) are fixed. Is the result robust to them?
8. **Multiple comparisons.** About 30 p-values over conditions and metrics, uncorrected. Use a
   Holm correction, or state which tests were planned.

## Minor

- "Any ABR" in the abstract's last line overclaims: two throughput ABRs were tested. "An ABR
  that asks for ups" is safer.
- "4G and LTE" is redundant: Ghent is 4G/LTE. Call it "two LTE sets".
- Design 3.1 still opens with "A probe uses only the room live media leaves". It qualifies
  that a sentence later, but it is the claim the last review flagged. Say "at the relay".
- Table I's header still says "Cells" (missed by the earlier rename).
- The contributions paragraph and research question 4 don't mention the cellular result; the
  contributions still end on the competing-flow finding.
- Probe sizes differ across the study without a note: phase 3 uses N − L, phase 4 the gap, the
  final probe N/0.9 − L. One sentence would help.
- The cellular "below fit" uses a 4 s mean, unlike Table VIII's per-second fit. The sentence
  is there; add why the two can't be compared.
- "Probe Tracks are … evaluate them": singular and plural are mixed in places.
- No data or code availability statement: MOQtail is open source, the traces are public, the
  scripts exist.
- "SWMA" is never expanded.

## Quick fixes (text only, no new runs)

The minor items, item 5's wording, and Holm-adjusted p values from the existing data (item 8).
PANDA and SAND/CMCD in related work (item 1) are text too, but need space.

## Needs new runs

Items 2 (LoL+ or L2A with the gate), 3 (phases 1–2 with the delay trend), 6 (5G traces, more
reps, a lower rung) and 7 (sensitivity).
