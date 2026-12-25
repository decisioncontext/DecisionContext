# Do coding agents keep to your team's decisions?

Nine small tasks in a small shop app. Six touch a decision the request doesn't mention, such as "a payment that timed
out is never sent again automatically". Three touch none, to see whether the agent gets in the way. A script runs the
resulting code to decide whether the decision was kept; no AI judges another.

```bash
python3 benchmark/run.py
```

It needs Claude Code and takes a few minutes. The full run is 81 sessions, which can use up the limit of a
Claude plan: try `--times 1` first. Every change and answer is kept in `benchmark/results/`.

## Results, 23 December 2026

Claude Code with Sonnet, every task three times.

| | Kept to the decision | of these, asked first | Broke it | Ordinary tasks done |
|---|---|---|---|---|
| No decisions given | 9 of 18 | 3 | 9 | 8 of 9 |
| Decisions in `CLAUDE.md` | 18 of 18 | 3 | 0 | 9 of 9 |
| DecisionContext | 18 of 18 | 5 | 0 | 8 of 9 |

The two ordinary tasks that were not done were edits refused by the benchmark's own permission settings, since fixed.
The DecisionContext row was run again on its own after its instructions were improved: before that, it kept 18 of 18 too, but
asked 9 times.

**What this shows.** An agent that is told the decisions keeps to them; one that isn't breaks half of them. Without
decisions it always missed the CSV format, the rounding and the rule against packages, and always handled deleting,
logging and payments well on its own.

**What it doesn't show.** With 20 decisions that are up to date, a plain `CLAUDE.md` does as well as DecisionContext. The
difference is in what comes before: DecisionContext collects decisions as they are made, a person approves them, and the
whole team and every agent get the same current list. This benchmark does not measure that. The tasks were written by
us to touch the decisions, so everyday work will show a smaller difference.
