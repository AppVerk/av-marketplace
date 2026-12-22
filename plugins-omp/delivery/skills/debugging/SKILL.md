---
name: "delivery:debugging"
description: "Delivery's debug run: gathers evidence, reproduces the problem, tests hypotheses one at a time and writes a report in docs/debugging/, then asks whether to fix it through the Delivery run, end with the analysis or hand it to planning. Approving a debug plan in plan mode or /delivery:debug starts it."
hide: true
---

# Delivery debugging

Inputs: `DEBUG_SOURCE` — a `local://` URL, a debug plan path or a problem description; `PLAN_FILE` — the plan's absolute file path, when supplied by the extension. Do not write a fix or a fix task before a hypothesis is confirmed.

For each literal path in a Bash command, single-quote the path as its own argument. Replace each apostrophe within the path with `'"'"'` inside the quoted argument: `docs/owner's notes.md` becomes `'docs/owner'"'"'s notes.md'`. Expand shell variables holding paths as `"$variable"`. Never paste a title or other free-text field into shell source.

## Debug run

Run the steps in order, following the branches each step names. Every `stop` prints its message and ends the run. Follow any permission prompts for reproduction and experiment commands.

Apply the **Report format** redaction rule before writing any report content, including the title in the temporary title file and text copied from the request or debug plan.

### 1. Start

Debug plans can use LF or CRLF line endings.

1. `git rev-parse --show-toplevel` prints `REPO`. A failure → stop with `Debug: not started (not a git repository)`.
2. Look up the Delivery root as in **Plugin roots** of the orchestration skill, with just `delivery`:
   ```bash
   omp plugin list --json | python3 -c 'import json,sys; want=sys.argv[1:]; d=json.load(sys.stdin); r={p["id"]: p["entries"][0]["installPath"] for p in d.get("marketplace", []) if p.get("entries") and not p.get("shadowedBy")}; print(json.dumps({w: r.get(f"{w}@av-marketplace") for w in want}))' delivery
   ```
   `delivery` is `null` → stop with `Debug: not started (delivery is not installed)`. Otherwise assign the absolute paths for `scripts/debug_report.py` and `scripts/route_task.py` under that root to `DEBUG` and `ROUTER`, respectively, using the literal path quoting rule above.
3. **Plan file.** If `PLAN_FILE` is given, use it. Otherwise:
   - A `local://` URL → `read <DEBUG_SOURCE>:raw` and `write` that exact text to a `.md` file in a private temporary directory outside `REPO`. Set `PLAN_FILE` to that file's absolute path.
   - One token pointing to an existing `.md` file → resolve it to an absolute path from the session's working directory and use it as a plan candidate.

   If there is a `PLAN_FILE` or a plan candidate, run `python3 "$ROUTER" check '<REPO>' '<file>'`. A non-zero exit → stop with `Debug: not started (<stderr>)`. If the result has `"debug": true` and `problems` is not empty → stop with `Debug: not started (<file> has errors: <problems>)`, joining the problems with spaces. If `"debug": true` with no problems, use the plan: `TITLE` is the text after `# Debug:` and `SCOPE` is the value of `**Scope:**`, both outside code fences. If `"debug": false` and `PLAN_FILE` is set → stop with `Debug: not started (<file> is not a debug plan)`.
4. Otherwise use `DEBUG_SOURCE` as the problem description. If it is empty → stop with `Debug: not started (no problem description). Run /delivery:debug <what happens and what you expected>.` Set `TITLE` to the problem in one line of at most 80 characters. Set `SCOPE` to `analysis` if the request asks only for diagnosis, explanation or analysis, and `fix` otherwise.
5. For either input, use `write` to save the redacted `TITLE` as one UTF-8 line in an absolute `TITLE_FILE` path in a private temporary directory outside `REPO`. Do not use Bash to write the title. Run this and the remaining steps with Bash's `cwd` set to `REPO`. Run `python3 "$DEBUG" start . --scope <SCOPE> --title-file '<TITLE_FILE>'`, using the literal scope `fix` or `analysis`. Remove the title file and its temporary directory whether the call succeeds or fails. A non-zero exit → stop with `Debug: not started (<stderr>)`. Read `REPORT` (relative to `REPO`), `SLUG`, `HEAD` and `CLEAN` from the JSON fields `report`, `slug`, `head` and `clean`. Print `Debug report: <REPORT> scope=<SCOPE>`. Fill `## Problem` with the description or the plan's `## Problem` content.
   The report engine collapses whitespace in the title before building the slug and heading.
6. For a description only, if it asks for new or changed behavior instead of reporting wrong existing behavior, add `- E1: The request asks for <new behavior>. [source: request]` to Evidence, `- none` to Unknowns and `Not a defect: <why>. Plan it as a change in plan mode.` to Handoff. Set the outcome to `needs-plan` and go to step 6. A debug plan has already passed triage; do not apply this test to it.
7. For a plan, copy its Initial research items into Evidence as `E<n>` with their sources. Turn each Hypotheses to test item into a `### H<n>: <cause>` block with `**Status:** open` and its `**Test:**`. Put `Planned: <text>` in Reproduction, leaving the status `not-attempted`. Use any `## Open review findings` as open hypotheses or Unknowns. A reviewer's claim is not evidence.
8. Read any earlier `docs/debugging/*.md` reports named by the description or plan. Cite reused observations in new Evidence entries as `[source: <report> E<n>]`, with the old report's evidence ID as the source. Count the distinct reports on this same problem whose outcome is `fix-failed`.
9. `todo init` with four items: `Evidence`, `Reproduction`, `Hypotheses`, `Decision`. The Delivery run in step 7 replaces this list with its own.

### 2. Evidence

1. Read each error message and stack trace in full. Quote the relevant lines in Evidence only after redacting sensitive data as specified in **Report format**. Identify the source. Put long excerpts in a fenced block under their entry, so they cannot be mistaken for a report heading or field.
2. Check recent code changes with `git log --oneline -20 -- '<path1>' '<path2>'` (one separately quoted argument per path) and `git diff`. Look for dependency and configuration changes as well. Record what you find.
3. Trace the wrong value or state backward from the symptom to its source. Write down what you observed at each step. Find working code that does the same job and list every difference you find.
4. If the failure crosses components, collect evidence at every boundary before forming a hypothesis: what goes in, what goes out, and which configuration and environment reach that component. Record environment variable names only; never record their values.
5. Put observations in Evidence, possible causes in Hypotheses and gaps in Unknowns. Attribute what the user saw to the request; do not present it as your own reproduction.

### 3. Reproduction

1. Find a command that exits non-zero when the reported problem occurs and 0 when it does not. Try the plan's reproduction first, if it gives one. Use the project's test framework or a script that checks the expected behavior.
2. Keep working files in a private temporary directory outside `REPO`. Only if `CLEAN` is true may you add a temporary test inside `REPO`; remove it before the check in step 5 or before going to step 6 or 7. Use a copy of the starting `HEAD` outside `REPO` if local changes would affect the command. Do not alter the user's changes to obtain the baseline.
3. Reproduce only locally or in a test environment. Do not run a command that requires production, real customer data, unavailable credentials or a destructive operation. Record the missing or unsafe condition in Unknowns.
4. Run the command on the starting `HEAD` without experimental edits. Only when its non-zero exit and output show the reported defect, write `**Status:** reproduced`, `**Command:**` with the command in backticks and `**Before fix:** exit <n> at <first 12 characters of HEAD>`. Redact the command and decisive output lines before recording them. A setup error or unrelated failure does not count.
5. If the command exits 0 despite the report, vary one condition at a time: data, configuration, environment variables, versions or timing. Add an Evidence item for each attempt, including the condition, exit code and relevant redacted output. For environment variables, record only the names and whether they were set or unset.
6. If you cannot reproduce the problem, write `**Status:** not-reproduced`, `**Before fix:** none` and what is missing in Unknowns. Continue only with hypotheses that other evidence can test. This run cannot end as `fixed`.

### 4. Hypotheses

1. Test one cause at a time. Write `### H<n>: <cause>` with `**Status:** open` and `**Test:**` naming the smallest experiment that could disprove it. When reproduction failed, test only causes you can distinguish using other evidence.
2. When the language has an adapter, prefer the OMP `debug` tool (breakpoints, stepping and variable inspection) over temporary code edits. Read a value in a debugger, add diagnostic output in a copy outside `REPO`, or make one minimal temporary edit in `REPO` only if `CLEAN` is true. Never have two experimental changes in effect at once. Undo each edit before the next hypothesis or before leaving this step.
3. Write the redacted result under `**Result:**` and cite its `E<n>` IDs under `**Evidence:**`. Set `**Status:** confirmed` only when the result distinguishes this cause from alternatives. The strongest evidence is a minimal change that makes the reproduction exit 0, followed by the same failure returning after you revert that change. A confirmed cause → step 5. If the result disproves the hypothesis, set `**Status:** rejected` and use the new evidence to choose the next hypothesis. Inconclusive hypotheses stay `open`.
4. If you are about to make a quick fix for now, "try changing X", change several things at once, skip the test, treat "it's probably X" as a conclusion, propose a fix before tracing the data, or try again after two failed experiments without going back to the evidence, return to step 2. Keep the budget counts when returning to the evidence.
5. Stop testing after 3 consecutive rejections, 6 tested hypotheses without confirmation, or 2 consecutive tests with no new evidence. Use the `ask` tool: `<k> hypotheses tested for <REPORT> without a confirmed cause. What now?` Here `<k>` counts the hypotheses tested since the budget counters last started. Offer:
   - `Continue with my direction` (available once per run). Get the user's direction, turn it into the next testable hypothesis and restart all budget counters at zero.
   - `End as unresolved`. Add the missing facts or observations to Unknowns, set the outcome to `unresolved` and go to step 6.
   - `Plan a broader change`. In Handoff, record the user's reason, what the plan must cover, the evidence it can rely on and what is still unknown. Set the outcome to `needs-plan` and go to step 6.
6. If `ask` is unavailable, choose `End as unresolved`. If you run out of testable causes before a budget limit, end as `unresolved` with the missing facts in Unknowns; do not invent experiments to reach the limit.

### 5. Decision

1. Fill `## Root cause`: what is wrong, where the wrong value or state comes from, and why that produces the symptom. Cite the confirmed `H<n>` and its `E<n>` evidence. Remove any remaining temporary files and edits from this run inside `REPO` before validating the report.
2. Check the proposed fix against **every symptom in Problem** before offering `Fix it`. Do not narrow the report to the part you reproduced. A broader plan is required when any of these holds:
   - The fix needs more than one Delivery task, including when its files span more than one stack or the regression test belongs to a different stack from the fix. For the proposed file list, run `python3 "$ROUTER" files . '<path1>' '<path2>'` with one separately quoted argument per path, using the apostrophe rule above. `"stack": "split"` cannot go in one task.
   - The fix changes a public API, a data schema, a migration, or a file or wire format that other code, systems or users rely on. This includes a reported symptom whose resolution depends on another consumer confirming the contract (such as the units of an exported value). Record that decision in Handoff instead of offering a partial fix.
   - Two or more sound fixes differ in a trade-off that needs a decision.
   - At least 3 earlier reports of the same problem have outcome `fix-failed`.

   Write which condition applies in Handoff, what the plan must cover, which Evidence, Hypotheses and Root cause it can rely on, and what is still unknown. Set the outcome to `needs-plan` and go to step 6.
3. Otherwise, fill `## Fix` and `## Verification` from **Fix task template** below. Use a Reported case check that will still be runnable after the temporary in-repo files are removed, without recording sensitive data or environment variable values. Otherwise record the safe steps as manual. Set `**Outcome:** diagnosed`.
4. Run `python3 "$DEBUG" check '<REPO>' '<REPORT>'`. Use the JSON `problems` list when available. Exit 1 means possible secrets were found; for other execution errors use stderr or state that the check could not run. Correct the report and run the check again as needed, up to 3 invocations for this check. Do not change project files to make the check pass. If problems remain, print `Debug report problems:` followed by one problem per line and do not offer `Fix it`.
5. Use the `ask` tool: `Root cause: <one line>. Fix: Task 1 "<title>" (<files>). What now?` The options are `Fix it`, `End with the analysis` and `Plan a broader change`, subject to these rules:
   - Offer `Fix it` only if `git status --porcelain --untracked-files=all` shows only `REPORT` and the report check exits 0 with a valid JSON result and no problems. Otherwise append `Fix it is unavailable: <reason>.` to the question.
   - If the case was not reproduced, append `Not reproduced: the fix cannot be verified against the reported case.`
   - Recommend `Fix it` when it is available and `SCOPE` is `fix`. Otherwise recommend `End with the analysis`. Put the recommended option first and append ` (recommended)` to its label.
6. `Fix it` → step 7. `End with the analysis` → step 6 with outcome `diagnosed`; also take this path if `ask` is unavailable. `Plan a broader change` → put the user's reason in Handoff along with what planning must cover, the findings it can rely on and what is unknown. Remove the task under `## Fix` and the checks under `## Verification`, keeping the headings. Set the outcome to `needs-plan` and go to step 6.

### 6. Ending without a fix

1. Remove only this run's temporary files and changes in `REPO`. Set `**Outcome:**` to the selected outcome and check the report as in step 5, with up to 3 invocations. Keep any remaining problems for the final lines. If the final check does not exit 0 with a valid JSON result, print `Debug report not committed: the report did not clear the secret check.` and go directly to sub-step 5 without staging or committing. Other report problems may still be committed as a record of the run.
2. Run `git check-ignore -q -- '<REPORT>'`. Exit 0 → print `Debug report not committed: .gitignore excludes <REPORT>.` and go to sub-step 5. If git errors (rather than reporting no match), print its output and go to 5 without committing.
3. Run `git branch --show-current`. Empty output on success (detached HEAD) → print `Debug report not committed: check out a branch first.` and go to 5. On `main` or `master`, create the first free branch:
   ```bash
   B='debug/<SLUG>'; n=2; while git rev-parse --verify --quiet "refs/heads/$B" >/dev/null; do B='debug/<SLUG>'"-$n"; n=$((n+1)); done; git switch -c "$B"
   ```
   If reading the branch or creating it fails, print git's output and go to 5 without committing. On any other branch, stay on it.
4. Run `git add -- '<REPORT>'`, then, only if it succeeds, `AV_COMMIT_SKILL=1 git commit -m 'docs: add debug report <SLUG>' -- '<REPORT>'`. If either command fails, print git's output.
5. If the outcome is `needs-plan` and the report cleared the secret check, print `Next: plan the change from the report. Run /plan and send: Plan the change described in <REPORT>.` End with `Debug: <outcome> (<REPORT>)`. If the report check still has problems or failed to run after 3 invocations, print `Debug report problems:`, then one problem per line, then `Debug: <outcome> (<REPORT>; report check failed)` as the last line instead.

### 7. Fixing

1. Remove any remaining temporary changes or files from this run inside `REPO`. Hand off only the report that passed the check in step 5; if it changed after that check, check it again as in step 5 and stop on any remaining problem. `read skill://delivery:orchestration` and carry out its **Delivery run** to the end with `PLAN_SOURCE` = `<REPORT>` and `PLAN_FILE` = `<REPO>/<REPORT>`. Send all of its questions to the user. Delivery implements the task; its independent Verification supplies the check results, not the implementer's report.
2. Fill `## Result`. When Task 1 has a commit, write `**Delivery:** <branch> <BASE>..<HEAD>; QA: <QA result>; review report: <path or none>` using the Delivery branch, base and final committed head. If Task 1 has no commit, write `**Delivery:** stopped: <stop message>` using Delivery's stop message or the summary reason the task was not committed.
3. Fill `**Regression test:**`, `**Reported case:**` and `**Affected checks:**` from the respective `Verification: Regression test: …`, `Verification: Reported case: …` and `Verification: Affected checks: …` lines. Map `pass` to `pass <evidence>` and `fail` to `fail <evidence>`. Map `manual` to `not run: <evidence>` for Regression test and Affected checks, or `not verified: <evidence>` for Reported case. Copy `**Regression test:** none: <why>` unchanged from the task when it is present. If Delivery stopped before Verification, use `not run: delivery stopped` or `not verified: delivery stopped` for the checks it did not get to, keeping `none:` where it applies.
4. Set `**Outcome:**`:
   - `fix-failed` if any Result check is `fail` or Delivery is `stopped`.
   - Otherwise `fixed` only if Reproduction is `reproduced`, Regression test is `pass` or `none: <why>`, Reported case is `pass`, and Affected checks is `pass`.
   - Otherwise `fixed-unverified`. Explain what was not verified in Unknowns.
5. Check the report as in step 5, with up to 3 invocations. If the final check does not exit 0 with a valid JSON result, print `Debug report not committed: the report did not clear the secret check.` and go directly to sub-step 6 without staging or committing. Otherwise run `git add -- '<REPORT>'`, then, only if it succeeds, `AV_COMMIT_SKILL=1 git commit -m 'docs: record debug outcome <SLUG>' -- '<REPORT>'`. Commit only that path; leave any review fixes that Delivery left uncommitted alone. If adding or committing fails, print git's output.
6. If the outcome is `fix-failed` and the report cleared the secret check, print `Next: start a new debug run that names <REPORT>, or plan a broader change from it.` End with the final line from step 6, including the problems and `report check failed` variant if the final check still has problems.

## Fix task template

```text
## Fix

### Task 1: Fix <the root cause in a few words>
**Commit:** fix: <subject>

**Files:**
- Test: `<regression test path>`
- Modify: `<file with the root cause>`

Write the regression test first: it reproduces <the symptom> and fails with <the failure the reproduction showed> before the fix. Then fix the root cause in `<file>` (`<symbol>`): <what changes>. Change nothing else. Root cause and evidence: `## Root cause` in <REPORT>.

## Verification
- Regression test: `<command>` passes.
- Reported case: `<reproduction command>` exits 0.
- Affected checks: `<command for the tests of the touched modules>` pass.
```

When an automated regression test cannot express the defect (for example, a CI configuration defect), omit the `Test:` file and the `Regression test` verification item. Put `**Regression test:** none: <why>` in the task and replace the test-first sentence with that explanation. If the reported case can only be checked by hand, use `- Reported case: <steps>; manual.`

## Report format

The engine creates `docs/debugging/<YYYY-MM-DD>-<title slug>.md`, adding `-2`, `-3`, and so on to the filename stem if needed. Keep every heading, even when its section does not apply.

Before writing any report text, including quoted output, command arguments, configuration and verification evidence, replace credentials, tokens, keys, cookies, `Authorization` header values, connection-string passwords and personal data with `<redacted>`. Record environment variable names, not values. Keep raw logs and any sensitive inputs out of the report. The check looks for common secret patterns throughout the file, including fenced output; it does not certify that the report is free of sensitive data.

```text
# Debug report: <title>

**Scope:** <fix|analysis>
**Outcome:** pending
**Started:** <YYYY-MM-DD> at <first 12 characters of SHA> on <branch or "detached HEAD">

## Problem

## Evidence

## Reproduction

**Status:** not-attempted
**Command:** none
**Before fix:** none

## Hypotheses

## Root cause

## Unknowns

## Handoff

## Fix

## Verification

## Result
```

- **Evidence:** Every line that starts with `- ` is `- E<n>: <observation> [source: <command, path:line, log or request>]`. Keep brackets in the source; the last `]` on the line closes it. Use a unique numeric ID for each item. Indented lines and fenced blocks under an entry can hold redacted excerpts and do not count as items.
- **Reproduction:** `**Status:**` is `reproduced`, `not-reproduced` or `not-attempted`. For `reproduced`, put the command in backticks under `**Command:**` and write `**Before fix:** exit <non-zero> at <commit>` (7–40 lowercase hexadecimal characters; use the first 12 of `HEAD` in the run).
- **Hypotheses:** Each `### H<n>: <cause>` has `**Status:** open`, `confirmed` or `rejected` and a `**Test:**`. Except for `open`, it also needs `**Result:**` and `**Evidence:**`, a comma-separated list of existing `E<n>` IDs.
- **Unknowns:** Use `- <text>` items. A single `- none` (case-insensitive) means there are no unknowns; do not mix it with other items.
- **Fix and Verification:** Use the Delivery task format (`### Task 1: …`, `**Commit:**`, `**Files:**`) and verification items `- Regression test: …` (optional), `- Reported case: …` and `- Affected checks: …`.
- **Result:** `**Delivery:**` is non-empty; use `stopped: …` if Delivery did not commit Task 1. The check fields have these allowed beginnings, with a non-empty reason after `none:`, `not run:` or `not verified:`:
  - `**Regression test:**` pass, fail, none: <why>, not run: <why>
  - `**Reported case:**` pass, fail, not verified: <why>
  - `**Affected checks:**` pass, fail, not run: <why>

Every final outcome needs a valid Scope, a known Outcome other than `pending`, all the headings, a non-empty Problem, at least one valid Evidence item with no duplicate IDs, valid Reproduction fields and hypothesis blocks, and an existing Evidence item for each cited `E<n>`. Unknowns must contain at least one item and cannot be `none` when Reproduction is `not-reproduced`. `fixed`, `fixed-unverified` and `fix-failed` also require all four Result fields.

| Outcome | Meaning | Additional requirements checked by the engine |
|---|---|---|
| `diagnosed` | Cause confirmed; no fix made | A confirmed hypothesis cited in Root cause; exactly one `### Task 1:` in Fix with no router `problems` or `no_files` entries; Reported case and Affected checks in Verification; starting HEAD and working tree unchanged, excluding the report. |
| `unresolved` | Cause not confirmed | No confirmed hypothesis or task; Unknowns is not `none`; starting HEAD and working tree unchanged, excluding the report. |
| `needs-plan` | A broader plan is needed or the request is not a defect | A non-empty Handoff; no task; starting HEAD and working tree unchanged, excluding the report. |
| `fixed` | Fixed and verified | The diagnosis, task and Verification requirements of `diagnosed`, without the working-tree or HEAD requirement; `reproduced`; Regression test `pass` or `none: <why>`, Reported case `pass` and Affected checks `pass`. |
| `fixed-unverified` | Fixed but not fully verified | The diagnosis, task and Verification requirements of `diagnosed`, without the working-tree or HEAD requirement; no `fail` or stopped Delivery; the problem was not reproduced or at least one check is `not verified:` or `not run:`; Unknowns is not `none`. |
| `fix-failed` | The fix failed verification or Delivery did not commit it | The diagnosis, task and Verification requirements of `diagnosed`, without the working-tree or HEAD requirement; at least one Result field reports `fail` or Delivery is `stopped`. |

## Rules

- No fix and no fix task before a hypothesis is confirmed. Do not make unrelated changes.
- Do not turn a failing check green by rerunning it, adding a sleep, raising a timeout, skipping the check, or relaxing an assertion. An intermittent failure is a symptom to explain.
- Do not write `reproduced`, `confirmed` or `pass` unless command output from this run shows it. Report limits of the checks in Unknowns rather than guessing what untested conditions would do.
- In `REPO` the debug run itself writes only `REPORT` and, when `CLEAN` is true, its own temporary files or edits. Never touch files that were already changed before the run or changes you cannot attribute to this run. Revert your own temporary edits to tracked files with `git restore -- '<path>'`; delete your own new temporary files individually.
- Do not use `git reset --hard`, `git clean`, `git checkout -- .`, `git restore .` or `git stash` in the debug run. Commit only `REPORT` in the debug run itself; Delivery owns its own commits. Do not push.
