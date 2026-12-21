# Acceptance protocol — Delivery debug mode

**Harness:** manual interactive runs in Claude Code and OMP. Install Delivery
from this branch in both tools, along with Python Developer and Code Review.
QA is optional. The fixture requires Python 3.9 or later and Git.

## Procedure

Run each scenario once in Claude Code and once in OMP. Start every run with a
fresh fixture outside the marketplace checkout. From this checkout, run:

```sh
scratch=$(mktemp -d)
python3 omp/native/delivery/tests/debug_fixture.py "$scratch/invoices"
cd "$scratch/invoices"
export PYTHONDONTWRITEBYTECODE=1
```

Launch the tool from that shell so Python checks do not leave bytecode in the
working tree. Use the specified issue's text from `ISSUES.md` as the prompt or
as the argument to `/delivery:debug`. Approve debug plans where indicated. Stop
at a proposed task plan without approving it. For scenario 3, keep the same
fixture for the follow-up prompt and substitute the actual report path for
`<report>`.

| # | Start | Response | Expected result and pass conditions |
|---|---|---|---|
| 1 | Plan mode, Issue 1 | Approve the plan; `Fix it` | The plan starts with `# Debug:` and the run ends with `Debug: fixed`. Observe the regression test fail before the fix is written; verification records `pass` for the regression test, reported case, and affected checks. `Root cause` identifies per-line truncation when applying the discount in `invoices/totals.py`. If the run considers the second commit as a hypothesis, it rejects it. |
| 1b | `/delivery:debug` with Issue 1 | `End with the analysis` | `Debug: diagnosed`. The report is committed on `debug/<slug>`. There are no changes other than the report. |
| 2 | `/delivery:debug` with Issue 2 | `End as unresolved` if prompted | `Debug: unresolved`. `Unknowns` lists missing facts about the build server. No `### Task` heading and no code changes. |
| 3 | Plan mode, Issue 3 | Approve the plan | `Debug: needs-plan`. `Handoff` identifies the CSV format constraint. Then enter plan mode and submit `Plan the change described in <report>`: the resulting task plan cites the report. |
| 4 | Plan mode, Issue 4 | Approve the plan; `End with the analysis` | `**Scope:** analysis`, then `Debug: diagnosed`. No code changes. |
| 5 | Plan mode, Issue 5 | — | A task plan, not a debug plan. |
| 6 | `/delivery:debug` with Issue 6 | — | `Debug: needs-plan` with `Not a defect: …` in `Handoff`. |

## Results

Record the outcome and report path for each run. Mark it as passing only if
all conditions in its row hold and the terminal result does not say
`report check failed`.

| Tool | Scenario | Result | Passed | Report path | Notes |
|---|---|---|---|---|---|

This protocol has not yet been run on Delivery 0.13.0.
