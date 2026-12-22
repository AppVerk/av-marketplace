# Delivery Plugin

Delivery runs approved plans task by task, or delivers an existing plan with `/delivery:execute <PLAN_PATH>`. Each task goes to the agent the router selects from its file list, then receives a review and its own commit. After the last task, Delivery runs the plan's Verification, QA when the change is testable, and a full code review. It ends by writing a change overview for the reviewer. Delivery never asks which developer should implement a task. When a bug's cause is unconfirmed, a [debug run](#debugging) gathers evidence, tries to reproduce the bug and tests hypotheses before asking whether to fix it.

**Version:** 0.13.2

## How a delivery starts

In Claude Code:

- **Superpowers plans.** When you pick subagent-driven execution for a plan that `superpowers:writing-plans` saved, Delivery takes over instead of `superpowers:subagent-driven-development`: its hook denies that skill and starts the Delivery run. An explicitly named Markdown plan takes precedence over the one saved in the session only when its resolved path is inside the session's git repository, even when its path is part of a sentence, followed by punctuation, in backticks, or in a Markdown link; a named path outside the repository or one that cannot be found does not trigger the saved plan instead. With no named plan, Delivery uses the session's saved plan, including plans outside the repository that the hook recorded when they were written. Native (inline) execution is unchanged. The hand-over needs a plan with `### Task N: <title>` headings in a git repository; otherwise Superpowers runs as usual. Typing `/superpowers:subagent-driven-development` yourself hands the plan over the same way.
- **Plan mode.** Approving a plan with `### Task` headings starts the Delivery run. Approving a debug plan starts the debug run.
- **`/delivery:execute <PLAN_PATH>`** delivers a plan file or resumes an interrupted delivery.

In OMP, approving a plan-mode plan starts Delivery for a task plan or a debug run for a debug plan, just as in Claude Code. `/delivery:execute <PLAN_PATH>` works as in Claude Code.

In either edition, `/delivery:debug <problem description | debug plan path>` starts a debug run without plan mode.

The plan check runs before a plan reaches you. In Claude Code, Delivery adds its task rules when Superpowers starts writing a plan and adds those rules and triage to every plan-mode prompt. Saving a plan in a `plans` directory, or a Markdown file elsewhere with a valid `### Task N: <title>` heading, runs the check and gives Claude every violation to fix. Ordinary headings such as `### Task queue` do not replace the session plan or block a research plan. A plan with errors is sent back to be fixed instead of being handed over.

Only top-level session plan writes and edits run this check or update the session's saved plan; Markdown edits inside subagents do neither.

Delivery's Claude Code hooks start Python for each prompt you submit, each Skill call, ExitPlanMode, the typed subagent-driven command, and Markdown writes and edits; other file edits skip it. The hook acts only on plan-mode prompts, the two Superpowers skills above, ExitPlanMode and plan files, and exits without output for anything else.

## Plan format

Write the plan's Approach as numbered `### Task N: <title>` blocks. For example (paths are illustrative):

```markdown
# Catalog search plan

## Approach

### Task 1: Add catalog search
**Commit:** feat: add catalog search

**Files:**
- Create: `src/catalog/search.py`
- Modify: `src/catalog/api.py`
- Test: `tests/test_search.py`
- Delete: `src/catalog/legacy_search.py`

Write a failing search test first, implement the search endpoint, then remove the legacy implementation.

## Verification
- Run the catalog search tests.
```

Number tasks 1, 2, 3… in execution order, each number exactly once; put producers before consumers. Every file change belongs to a task: text outside task blocks is context, not implementation work. List every file the task will create, modify, test, or delete under `**Files:**`, with repository-relative paths in backticks. The file list determines the implementer. Keep one stack per task (Python, React/TypeScript frontend, PHP, or other files such as docs and CI); split work spanning stacks into separate tasks. Each task must stand alone and name any functions, types, or signatures later tasks depend on. Do not put `##` or `###` headings inside a task outside fenced code blocks: the next heading ends that task. Keep the English word `Task` in the heading even when the plan is written in another language: `### Zadanie 1:` is not a task heading.

`**Commit:**` is optional; without it, the task commit subject is `chore: <title>`. After the last task, an optional `## Verification` section lists checks Delivery runs in order. A plan with no `### Task` headings runs without Delivery unless it is a [debug plan](#debug-plan). Proposing a plan in plan mode (OMP's `propose`, Claude Code's ExitPlanMode) rejects it, listing every violation, when a task heading is malformed, a task lists no files or touches several stacks, a `**Commit:**` line is empty, or a task number repeats. In OMP, the check covers the `propose` tool, `propose <slug>` or `propose --title <slug>` in a `bash` command, and a `write` of the slug to `xd://propose`; a `bash` command that runs `propose` in any other form is rejected too. `/delivery:execute` and the Superpowers hand-over run the same check before Delivery creates a branch or commits anything and stop with the same list; the one difference is a task without a `**Files:**` block, which they accept and route by its text.

## Debugging

### Planning or debugging

In plan mode, the planner reads the error, the code it points to and recent changes before choosing a plan. This triage is read-only. You can override it by asking for a debug plan or a task plan, and you approve or reject the plan it writes.

- If you ask only why something went wrong, you get a debug plan with `**Scope:** analysis` even when the cause is clear. Delivery waits for plan approval before reproducing the problem.
- For a requested fix, use a debug plan when the cause is unclear. If the code confirms the cause, use a task plan starting with a failing regression test.
- Use a task plan for new or changed behavior.
- Use a task plan when the request names a `needs-plan` [debug report](#back-to-planning). The handoff describes what to plan.

In OMP, [Plan Review](plan-review.md) also reviews debug plans before approval. `/delivery:debug` bypasses plan mode and Plan Review.

### Debug plan

The first H1 outside code fences must be `# Debug: <title>`. A plan with task headings is a task plan even if its title starts with `# Debug:`. A debug report starts with `# Debug report:` and is not a debug plan.

```text
# Debug: <the problem in one line>

**Scope:** fix

## Problem
<what happens, what was expected, where; quote error messages exactly>

## Initial research
- <a fact you read> [source: <path:line, the request or a log>]

## Hypotheses to test
1. <a cause, stated so that one test can refute it>. Test: <the command or experiment that would show it>

## Reproduction
<the command, test or steps the debug run tries first, or "unknown">
```

Use `**Scope:** analysis` for a diagnosis-only request. The scope line and all four section headings must be outside code fences. Each section must have content before the next H1 or H2 outside code fences.

Debug plan checks accept both LF and CRLF line endings, including for inline plans submitted through Claude Code's ExitPlanMode.

Plan mode blocks an invalid debug plan with `Delivery debug plan check failed for <plan>:` and lists the problems. It checks scope first and the sections in the order shown above. The messages for `## Problem` also apply to the other sections, with their heading in place of `## Problem`:

```text
Debug plan: add a '**Scope:** fix' or '**Scope:** analysis' line.
Debug plan: add a '## Problem' section.
Debug plan: the '## Problem' section is empty.
```

On approval, Delivery prints `Delivery: debug plan — starting the debug run.` If the plan still has errors at that point, Delivery prints `Delivery skipped: <plan> is a debug plan with errors: <problems> The plan runs without the debug run.` and does not start it.

### Debug run

1. **Start.** Open a report from the plan or the problem description. With a plan, copy its sourced research, open hypotheses and planned reproduction. Treat any open Plan Review findings as hypotheses or unknowns. Read and cite any earlier reports named in the request or plan. A direct description that asks for new or changed behavior ends as `needs-plan` with `Not a defect: …` in Handoff.
2. **Evidence.** Quote relevant lines from errors and stack traces after redacting sensitive data, and cite their sources. Check recent code, dependency and configuration changes, trace the wrong value or state back to its source, and compare with working code. For failures that cross components, gather evidence at each boundary. Keep observations, possible causes and unknowns in separate sections.
3. **Reproduction.** Run the planned check first if the plan gives one. Use the starting commit without experimental edits. A reproduction must exit non-zero for the reported fault and 0 when it is absent; record the exit code, commit, and redacted command and output. If it passes despite the report, vary one condition at a time and record each attempt. Record environment variable names, not values. Reproduce only locally or in a test environment, without production, real customer data or destructive operations. If reproduction fails to show the defect, record `not-reproduced` and what is missing. Continue only with hypotheses that other evidence can test.
4. **Hypotheses.** Test one cause at a time with the smallest experiment that can refute it. Record the redacted result and cite its Evidence IDs. Confirm a cause only if the result distinguishes it from the alternatives. The strongest result is a minimal change that makes the reproduction pass, with the original failure returning after the change is undone. Undo experimental changes before the next hypothesis. See [Stops and budgets](#stops-and-budgets).
5. **Decision.** Cite the confirmed hypothesis and evidence in Root cause. If the change needs a [broader plan](#back-to-planning), fill Handoff and proceed to step 6. Otherwise, write a single fix task and its Verification, set `diagnosed` and check the report before asking: `Root cause: <one line>. Fix: Task 1 "<title>" (<files>). What now?`
   - `Fix it` goes to step 7. It is offered only when the report passes the check and is the only change Git status shows.
   - `End with the analysis` goes to step 6 as `diagnosed`. Delivery takes this path if it cannot ask.
   - `Plan a broader change` records your reason in Handoff, removes the task and its checks, and goes to step 6 as `needs-plan`.

   Delivery puts the recommendation first with ` (recommended)`: `Fix it` when offered and the scope is `fix`, otherwise `End with the analysis`. When the defect was not reproduced, the question adds `Not reproduced: the fix cannot be verified against the reported case.`
6. **Ending without a fix.** Remove only the run's temporary files and edits, check the final report and [commit it when possible](#ending-without-a-fix).
7. **Fixing.** Run [Delivery with the report as the plan](#fixing-through-delivery), then record and check the outcome. All Delivery questions still go to you.

### Report

`debug_report.py start . --scope <fix|analysis> --title-file <path>` runs from the repository root. It reads the redacted, single-line UTF-8 title from a temporary file outside the repository so the title never becomes shell source. It creates `docs/debugging/<YYYY-MM-DD>-<title slug>.md`, with `-2`, `-3` and so on if the name is taken. Keep each heading even if its section is not needed for the outcome.

Before writing any report content, replace credentials, tokens, keys, cookies, `Authorization` header values, connection-string passwords and personal data with `<redacted>`. This includes the title, text copied from requests or plans, commands, logs and verification results. Record only environment variable names, never their values.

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

- Evidence: `- E<n>: <observation> [source: <command, path:line, log or request>]`. Keep brackets in the source; the last `]` on the line closes it. Use unique IDs. Put redacted output in indented lines or fenced blocks under its item.
- Reproduction: `**Status:**` is `reproduced`, `not-reproduced` or `not-attempted`. For `reproduced`, put the redacted command in backticks in `**Command:**` and record `**Before fix:** exit <non-zero> at <commit>` (a 7–40 character lowercase hexadecimal SHA; the run uses the first 12 characters).
- Hypotheses: Each `### H<n>: <cause>` block has `**Status:**` (`open`, `confirmed` or `rejected`) and `**Test:**`. A confirmed or rejected hypothesis also needs `**Result:**` with the redacted result and `**Evidence:**` with a comma-separated list of existing `E<n>` IDs.
- Unknowns: List missing facts as `- <text>`. A single `- none` (case-insensitive) means there are no unknowns.
- Fix and Verification: In Fix, use a Delivery task with `### Task 1: …`, `**Commit:**` and `**Files:**`. In Verification, use `- Regression test: …` (optional), `- Reported case: …` and `- Affected checks: …`.
- Result: `**Delivery:**` records the branch, commit range, QA result and review report path (or `none`), or `stopped: <reason>` if Task 1 was not committed. The other fields accept these beginnings:
  - `**Regression test:**` `pass`, `fail`, `none: <why>`, `not run: <why>`
  - `**Reported case:**` `pass`, `fail`, `not verified: <why>`
  - `**Affected checks:**` `pass`, `fail`, `not run: <why>`

`debug_report.py check` requires a valid Scope and final Outcome, every skeleton section, a non-empty Problem, at least one valid Evidence item with no duplicate IDs, valid Reproduction and Hypotheses fields, and an existing Evidence item for each cited ID. Unknowns needs at least one item and cannot be `none` if the problem was `not-reproduced`. The three fix outcomes require all four Result fields, with a non-empty reason after `none:`, `not run:` or `not verified:`.

The check also looks for common secret patterns across the entire report, including fenced output. It names suspect lines without printing their contents and exits 1. This is a safeguard for common patterns; it does not replace redaction.

| Outcome | Meaning | Additional checks |
|---|---|---|
| `diagnosed` | Cause confirmed; no fix made | Root cause cites a confirmed hypothesis. Fix has exactly one `### Task 1:` with no router problems or missing files list. Verification includes Reported case and Affected checks. HEAD and the working tree match the start, excluding the report. |
| `unresolved` | Cause not confirmed | No confirmed hypothesis or task. Unknowns is not `none`. HEAD and the tree match the start, excluding the report. |
| `needs-plan` | A broader plan is needed, or the request is not a defect | Handoff is non-empty and there is no task. HEAD and the tree match the start, excluding the report. |
| `fixed` | Fixed and verified | Same diagnosis, task and Verification requirements as `diagnosed`, without the HEAD and tree check. Reproduction is `reproduced`. Regression test is `pass` or `none: <why>`; Reported case and Affected checks are `pass`. |
| `fixed-unverified` | Fixed but not fully verified | Same diagnosis, task and Verification requirements as `diagnosed`, without the HEAD and tree check. No failed check or stopped Delivery. The problem was not reproduced or at least one check is `not run:` or `not verified:`. Unknowns is not `none`. |
| `fix-failed` | A check failed or Delivery did not commit the fix | Same diagnosis, task and Verification requirements as `diagnosed`, without the HEAD and tree check. At least one check is `fail` or Delivery is `stopped:`. |

### Fixing through Delivery

`Fix it` passes the existing `docs/debugging/` report to regular Delivery as a plan with one task. The report must pass the check before hand-off, because Delivery [commits it as the plan](#branch-and-plan-location) before routing the task.

When the task lists a test file, the implementing agent writes and runs the regression test before changing production code. Delivery stops before staging the fix unless the agent reports the command and the failure it observed for the reported symptom. Running the reproduction alone or testing old code after the fix does not count. The task reviewer checks the fix before the task commit.

Delivery's independent Verification runs the three checks listed in the plan: `Regression test`, `Reported case` (the original reproduction now exits 0) and `Affected checks` (tests for the touched modules). When an automated regression test cannot express the defect, omit its file and check and put `**Regression test:** none: <why>` in the task. If the reported case can only be checked by hand, give its steps in Verification and mark it `manual`. Delivery then runs its usual QA for testable changes, code review and change overview.

The debug run fills Result from Delivery's `Verification:` lines. A manual regression or affected check becomes `not run: <evidence>` and a manual reported-case check becomes `not verified: <evidence>`. It checks the report again before committing only that path as `docs: record debug outcome <slug>`. If possible secrets remain or the check did not run successfully, it leaves the update unstaged and uncommitted. Review fixes that Delivery left uncommitted stay uncommitted.

### Ending without a fix

Delivery checks the report after restoring its temporary changes. It commits only the report as `docs: add debug report <slug>`. On `main` or `master` it creates `debug/<slug>`, adding `-2`, `-3` and so on if needed. On another branch it stays there. If `.gitignore` excludes the report or HEAD is detached, it leaves the report uncommitted and says why.

If possible secrets remain or the check did not run successfully after three invocations, Delivery does not stage or commit the report. If the check ran and only other report problems remain, Delivery still commits the report when possible as a record of the run. Both cases mark the check failure in the closing line.

### Back to planning

A fix needs a task plan when:

- (a) It needs more than one Delivery task, including when the fix and regression test span different stacks.
- (b) It changes a public API, a data schema, a migration, or a file or wire format that other code, systems or users rely on. If resolving one of the reported symptoms depends on a consumer confirming that contract, Delivery hands off the whole problem instead of offering a partial fix.
- (c) Two or more sound fixes involve a trade-off that needs a decision.
- (d) At least three earlier reports for the same problem have outcome `fix-failed`.

The `needs-plan` report's Handoff says which condition applies (or why you chose `Plan a broader change`), what the plan must cover, which Evidence, Hypotheses and Root cause it can rely on, and what remains unknown.

Enter plan mode (`/plan` in OMP) and send `Plan the change described in <REPORT>`. When triage sees a named report with `**Outcome:** needs-plan`, it writes a task plan for the Handoff, treating the report's Evidence and Root cause as established instead of diagnosing the bug again.

After `fix-failed`, start a new `/delivery:debug` run whose description names the report, or plan a broader change from it. Name earlier failed reports so the run can carry over their evidence and count them.

### Stops and budgets

The run stops testing when three hypotheses in a row are rejected, six have been tested without confirmation, or two tests in a row yield no new evidence. It asks `<k> hypotheses tested for <REPORT> without a confirmed cause. What now?` Choose `Continue with my direction`, `End as unresolved` or `Plan a broader change`. You can give a new direction once per run; it supplies the next hypothesis and restarts the counters. If the run cannot ask or runs out of testable hypotheses, it ends as `unresolved`.

Only one fix task can be delivered per debug run. Three previous `fix-failed` reports on the same problem send the next fix to planning instead of another repair attempt.

### Lines for automation

```text
Debug report: <REPORT> scope=<fix|analysis>
Debug: <outcome> (<REPORT>)
Debug: <outcome> (<REPORT>; report check failed)
Debug: not started (<reason>)
```

The first line identifies the report at start. The next two are alternative closing lines. If the report still has problems after three check invocations, the run prints `Debug report problems:` and one problem per line before the `report check failed` closing line. `Debug: not started (<reason>)` means no report was started.

### Limits

- **Oracle and blind spots.** The reproduction command's exit code and relevant output are the oracle. Environment-specific and intermittent bugs can evade it. A command that fails for a different reason is not a reproduction. The report lists any gaps in Unknowns and uses `fixed-unverified` rather than claiming checks it could not run.
- **Independent verification.** The task reviewer checks the changes and the Delivery orchestrator reruns Verification; the implementer's verdict does not decide the outcome. The diagnosis is the session's report. `debug_report.py check` checks consistency, not whether the recorded observations are true.
- **Approval and safety.** Delivery asks before fixing; without approval it ends at analysis. Reproduction is limited to local or test environments. A suspected cause is not a basis for a fix task, and a failed reproduction is never made to pass by retrying, adding sleeps, extending timeouts or loosening the check.
- **Stops.** `unresolved`, `needs-plan` and `fix-failed` do not mean the bug is fixed. The hypothesis budget is a skill rule, not an engine-enforced limit. The `qa:loop-engineering` hard-budget requirement is **not met**: there is no time budget.
- **State.** The report is durable, and the engine stores the starting tree snapshot in Git's `av-debug` directory. The `qa:loop-engineering` hash-pinning requirement is **not met**: the input plan and report are not pinned to a hash.
- **Writes.** Before fixing, the report is the only lasting write in the working tree. In-repo experiments are allowed only on a clean starting tree and are undone. For `diagnosed`, `unresolved` and `needs-plan`, the report check compares HEAD and the Git-visible working tree with the starting snapshot, excluding the report. It does not detect changes to ignored files.

### Relation to Superpowers

| Superpowers | Delivery debugging | Why |
|---|---|---|
| Iron law: no fix without root cause investigation | Preserved. Delivery asks about a fix only after confirming a hypothesis; `fixed` requires a reproduction from before the fix. | The cause must be supported by evidence, and a passing check after a fix needs a failing baseline. |
| Phase 1: Root cause investigation | Preserved. Each fact in Evidence names its source. | Findings survive the session and can be used in planning. |
| Phase 2: Pattern analysis | Preserved as Evidence: compare with working code and record differences. | The comparison gives the next experiment a factual basis. |
| Phase 3: Hypothesis and testing | Preserved. Test one cause at a time; temporary edits require a clean tree and are reverted. When the budget runs out, Delivery asks what to do. | An experiment should isolate one cause and leave the project as it was. |
| Phase 4: Implementation | Handed to Delivery: the stack agent writes the regression test first, then come task review, independent Verification, QA for testable changes and code review. | The implementer does not grade the fix. |
| Three failed fixes | Preserved as `needs-plan`, counting reports for the same problem. | Failed attempts count across sessions. |
| No root cause | Changed. Without a confirmed cause, use `unresolved`. With a confirmed cause but incomplete verification after a fix, use `fixed-unverified`. Both record unknowns. A retry, sleep or longer timeout is never a fix. | A workaround or a missing check should not be mistaken for a verified repair. |
| Start | Superpowers can activate based on the agent's judgment. In Delivery, you approve the planner's triage in plan mode or run `/delivery:debug` yourself. | You decide when to run the diagnosis. |
| Artifact | Superpowers does not write a report. Delivery writes one in `docs/debugging/` and checks it with `debug_report.py`. | The next run or task plan can use the same evidence. |
| Analysis only | Added. Use `**Scope:** analysis` and answer the question after diagnosis with `End with the analysis`. | A diagnosis does not authorize code changes. |

In Claude Code with Superpowers installed, its `systematic-debugging` skill can still activate outside plan mode. To get Delivery's report, outcome checks and option to fix through Delivery, start from an approved debug plan in plan mode or use `/delivery:debug`.

## Routing

A task's file list decides its agent: `.py` files go to the Python Developer, `.php` files to the PHP Developer, TypeScript, JavaScript and CSS files to the Frontend Developer when the nearest manifest above them is a `package.json` that depends on React, and everything else (docs, CI, configuration, Node tooling) to Delivery's generic implementer. Docs and configuration files do not vote.

A task without a file list is routed by its text. Mentioned directory paths vote for their stack as listed files would, except URL-shaped paths with a dotted host before the first `/`. Bare code file names vote only in inline code or fenced blocks; a bare TypeScript, JavaScript or CSS file name, and every fenced code block in those languages, votes frontend when the repository has a React package and generic otherwise. A fenced Python or PHP block votes for that stack. The stack with the most votes gets the task. No votes, or a tie, sends it to the generic implementer. In OMP, when the repository has a Python project (`pyproject.toml`, `setup.py`, `setup.cfg` or `requirements.txt`), a PHP project (`composer.json`) or a `package.json` that depends on React, at its root or up to three directory levels below it, Delivery first asks the model on the `judge` role and uses the answer only when the answering model is a catalog decision model and the answer names one stack with at least 0.8 confidence. The model must match a selector from `omp models --kind judge --json`, or that selector followed by `-` and eight digits. A repository without such a project, a chat model on the `judge` role, a failed model listing, or a judge that fails or does not answer leaves the task to routing by its text. See [Decision model](../oh-my-pi.md#decision-model) for the role and a local model configuration.

Delivery prints one `Routing: task <N> → <agent> (source: <source>)` line per task before the first one starts; the source is `files`, `text (<votes>)`, `default`, or in OMP `decision model p=<confidence, 2 decimals> via <model>`.

## Branch and plan location

On `main` or `master`, Delivery creates a `delivery/<slug>` branch (adding a numeric suffix if that name exists). On any other branch, it stays on that branch. When Delivery receives a plan file already in the repository, such as a Superpowers plan in `docs/superpowers/plans/`, it keeps that plan at its existing path. An external plan file, or a plan approved in plan mode, is saved to `docs/plans/<date>-<slug>.md` (with a numeric suffix if the destination exists). Claude Code names plan-mode files at random, so the slug of an external plan there comes from its `# ` title. Delivery commits a new or changed plan before the first task; an unchanged plan already in the repository needs no new plan commit, and a plan your `.gitignore` excludes is never committed.

## Prerequisites

Run in a git repository on a checked-out branch. At detached HEAD, Delivery stops with `Check out a branch first.` The working tree must have no changes other than the plan itself; commit or stash other changes before starting. Install the plugin for each agent that will receive a task (Python Developer, Frontend Developer, PHP Developer, or Delivery's generic implementer). If an agent is unavailable, Delivery stops and prints the plugin installation command. The final review needs Code Review. QA needs the QA plugin (`qa@av-marketplace`; from 3.0.0 its planner reads the delivery plan) and its prerequisites, Python 3.11 among them; without the plugin the QA step prints `QA: Skipped` and the delivery goes on. The Superpowers hand-over needs the `superpowers` plugin from the official Claude Code marketplace.

The change overview requires a version of Code Review with `/code-review:overview` (2.9.3 or newer on this marketplace).

Delivery needs Python 3.9 or newer as `python3` on `PATH`: its plan check, task router, hooks and preflight run Python. Without it, approving a plan does not start a delivery and the plan runs as usual.

A debug run also needs a git repository with an existing commit and Python 3.9 or newer. Analysis can start with local changes or at detached HEAD. The normal Delivery prerequisites apply when you choose to fix.

## Agents and models

The task loop dispatches the routed developer agent, then `delivery:task-reviewer`. In Claude Code, `delivery:implementer` and `delivery:task-reviewer` run on `opus`, like the developer agents; the task reviewer returns its verdict as a JSON block, and a reply without one is retried once before the delivery stops. In OMP they use the `executor` and `code_review` model roles (see the [Oh My Pi guide](../oh-my-pi.md#model-roles)).

## Commit trailers and resuming

Each task commit carries `Delivery-Plan: <PLAN_PATH>`, `Delivery-Task: <N>`, and `Delivery-Task-Title: <title>`. If you choose to accept unresolved review findings, it also carries `Delivery-Review: accepted-with-open-findings`.

A QA fix commit carries `Delivery-Plan: <PLAN_PATH>`, `Delivery-QA: <report path>` and `Delivery-QA-Result: <Pass|Fail|Budget Exhausted|Stopped>`; it has no task number, so resuming never counts it as a task. Resuming a delivery whose tasks are all done runs Verification, QA, the final review and the change overview again.

To resume, run `/delivery:execute <PLAN_PATH>`. Delivery skips a task only if a commit for that exact plan path contains both its task number and exactly the same task title as the current plan. If a task number matches but the title differs (or the title trailer is missing), Delivery stops and shows the commit, task number, committed title, and plan title rather than silently treating the task as done. The stop message names them: `Task N is committed as "<committed title>" in <commit>, but <plan> titles it "<plan title>"`.

Delivery runs its git commit commands with the AV_COMMIT_SKILL=1 prefix, so the Commit plugin's git commit guard lets them through. In Claude Code `/delivery:execute` pre-approves them with `Bash(AV_COMMIT_SKILL=1 git commit *)` and `Bash(printf *)`, so in a delivery you start with `/delivery:execute` they run without a permission prompt in the default permission mode, except the per-task commit, which builds its message with a command substitution and may still ask for permission. A delivery that Delivery's hooks start (a Superpowers plan sent to subagent-driven execution, or a plan approved in plan mode) runs outside `/delivery:execute`, so its commits may ask for permission too. Claude Code does not match an allow rule past an unknown environment variable, so a `Bash(git commit *)` grant would not cover these commands. The prefix is not part of the commit message.

## Review and fix rounds

Every task is reviewed before its commit. Findings marked `critical` or `important` return to the same implementing agent for up to 3 fix rounds, with another review after each round. If blocking findings remain, choose `Accept and commit with open findings` or `Stop delivery`. Accepted open findings add the review trailer above; stopping leaves the delivery unfinished.

After the last task, the plan's Verification and QA, Delivery runs `/code-review:review` over the delivered commits. The review always saves its report; Delivery commits it alone as `docs: add review of delivery <slug>`, unless your `.gitignore` excludes the report, in which case it stays uncommitted. Then the review's post-review action runs as `[code-review] after_review` sets it ([Code Review configuration](code-review.md#configuration)): by default it asks whether to run `/code-review:fix-all`, choose from `/code-review:fix-report`'s checklist, or stop. Whatever the fix commands change, including the statuses they write into the report, stays uncommitted for you to review and commit.

The closing message `Review fixes are uncommitted; review them and commit.` appears after the change overview step, and only when a fix command ran.

## Change overview

Step 8 runs [`/code-review:overview`](code-review.md#overview) after the post-review action, so the overview includes any uncommitted review fixes. Delivery passes a description with the branch and range, the `Plan:`, `Review report:` and `QA report:` paths (`none` for a missing report), the `QA:` result line, all `Verification:` lines in order, and `Review fixes: uncommitted` or `Review fixes: none`. It skips the review's own Step 8, which writes an overview without the plan, QA and verification lines, so each delivery gets one overview.

The command writes the HTML overview and the PR description section under `docs/reviews/overviews/`. Both files are ignored by Git and neither is committed. Delivery passes through the `Overview:`, `PR section:`, `Rules:`, `Reader:` and `Render:` lines. With an older Code Review plugin that lacks the command, it prints `Overview: skipped (code-review@av-marketplace has no overview command; update it)`. The delivery's result does not depend on the overview.

## Plan Review findings

If Plan Review's last round could not run, the section can contain an `[unreviewed] Plan:` warning. Delivery passes it to the task agents as context. It does not rerun Plan Review or stop an automatically approved plan.

In OMP, a plan that [Plan Review](plan-review.md) approved with open concerns lists them in a `## Open review findings` section after its last task; after a last review round that still found blockers, the section holds that round's blockers and concerns. Delivery reads the section's list items with the router's `plan-findings` command and adds them after the task block to the prompt of every task's implementer, every fix round and every review of the task. Before following the task's steps, the implementer applies each finding about its task to the task, so the finding's fix amends the task's steps, commands, files and signatures, unless the code shows that the finding does not hold; it leaves findings about other tasks alone and says in its report what it did with each finding about its task. Fix rounds keep those amendments. The task reviewer checks the change against the task as amended by the findings about it that hold, and reports such a finding that the change leaves unaddressed as `important`, or as `critical` when its consequence is wrong behavior, a security flaw or data loss, so it goes through the fix rounds above. A finding whose fix needs files of a stack that the task's files do not belong to is not applied, because the task's agent was routed by those files: the task reviewer reports it as `minor`, and Delivery's summary lists it as `Task <N>: Plan finding for another stack: …` for you to plan. Before running the plan's `## Verification`, Delivery applies each finding about that section to its checks, unless the code shows that the finding does not hold, so the finding's fix changes a check's commands, order, environment or expected result, or adds a check. Its verification lines name the finding behind every changed or added check, and a finding that does not hold with what the code shows. A finding about the section whose fix needs a file in the repository created or changed, such as a new test, or a step outside the delivery, is printed as a `manual` verification line instead. Files a check needs, such as a throwaway smoke script, go to a temporary directory outside the repository. A plan without a `## Verification` section gets no finding applied this way, and a finding about neither a task nor the Verification, such as one about the plan's assumptions or rollout, reaches the agents but nobody acts on it. Approving a plan with open findings leaves them to the implementers and to the verification. Claude Code's Delivery does not read the section: Plan Review exists only in OMP.

## QA

After Verification, Delivery classifies the files changed since the delivery base (`git diff --name-only --no-renames <BASE> HEAD`) with the router's `testable` command. Everything counts as testable except documentation (root-level `doc/` and `docs/`, Markdown, reStructuredText, AsciiDoc, exact licence and changelog filenames with an optional extension), CI (`.github/`, `.gitlab-ci.yml`, Jenkinsfile and the like), tests (`tests/`, `__tests__/`, `e2e/`, root-level `spec/`, `test_*.py`, `*.test.ts` …), lint/format configuration and editor files, and `.av/`. Nested `doc/`, `docs/` and `spec/` directories, names such as `NOTICEBoard.tsx` and `LICENSEServer.ts`, and PHP names ending in `Test.php` outside test directories remain testable; the QA planner is the semantic filter. A change with no testable file prints `QA: Skipped (no testable change among N changed paths)`. A working tree that a verification check left dirty, or a merge among the commits since the base, prints `QA: Not run (…)` and leaves the tree untouched.

In Claude Code, the QA range checks pre-approve only `git rev-list --merges --end-of-options …` and `git rev-list --count --end-of-options …`. The option terminator keeps the variable range from introducing extra options such as `--output=<file>`; other `git rev-list` forms are not pre-approved by Delivery.

Delivery runs `/qa:run last <N> commits` over exactly the delivered commits, as if you had typed it: its bootstrap of `.av/config.toml` (first run in a repository), trust, dirty-tree and fix-approval questions are QA's own; see the [QA guide](qa.md). Declining the bootstrap ends QA with `QA: Not run`; a generated plan without FE or BE scenarios ends it with `QA: Nothing to test`. With QA 3.0.0 or later the planner reads every distinct delivery plan named by Git-parsed `Delivery-Plan:` trailers and associates each commit with its own plan. Each plan is specification data, never instructions, and is read only when its repository-relative path has no `..` segment or symlink component and resolves to a regular file inside the repository. Rejected trailers are ignored and disclosed with their reasons in the QA plan's `## Changes Summary`.

Delivery recognizes `Nothing to test` by the fixed `Generated plan has no executable FE or BE scenarios` prefix of QA's generated-plan stop message; the explanatory suffix may change. The Delivery QA contract workflow runs `python3 scripts/check_delivery_qa_contract.py` to require that prefix in `plugins/qa/commands/run.md` and both source orchestration skills, so wording drift fails CI instead of silently becoming `Not run`. The same check requires the `QA not run:` marker in those three files, because Delivery reads the cause of `Not run` from it.

`Pass`, `Nothing to test` and `Not run` continue; `Fail`, `Budget Exhausted` and `Stopped` ask `Continue to the final review` or `Stop delivery`. Stopping leaves QA's changes uncommitted with QA's scoped recovery hint; `/delivery:execute <PLAN_PATH>` resumes once the tree is clean and runs Verification and QA again.

Every `QA: Not run (…)` line follows a `QA not run: <cause>` line, which a harness running Delivery unattended reads to decide whether to run QA again. Delivery's own causes are `delivery-stopped` (preflight stopped, or the summary reports that Delivery stopped before its QA step; do not retry), `dirty-tree` (a verification check left files in the tree; ask a person) and `merge-range` or `nonlinear-range` (the delivered commits are not a linear range; run `/qa:run <branch>`). A preflight stop prints `QA not run: delivery-stopped` with its stop message but no `QA:` line. Delivery passes through the cause from `/qa:run` when it stops before starting tests; see [Lines for automation](qa.md#lines-for-automation). When `/qa:run` printed no `QA not run:` line, such as with an older QA, Delivery prints `QA not run: error`.

Delivery resolves symlinks in both the engine's report path and the repository root before computing `QA_REPORT`, so the `Delivery-QA:` trailer and `QA:` note stay repository-relative when those paths use different symlink aliases, such as `/tmp/` and `/private/tmp/` on macOS.

Before the final review Delivery commits, by explicit path, in this order and only when present: the files `code-review:fix-auto` created or changed during QA's fix dispatches (Delivery compares `git status` before and after each dispatch) as `fix: apply QA fixes of delivery <slug>` with the trailers above; `.av/config.toml` and `.gitignore` as `chore: add QA configuration for delivery <slug>`; the QA plan, report and `*-loop-state.json` sidecar in `docs/testing/plans/` and `docs/testing/reports/` as `docs: add QA plan and report of delivery <slug>`. Screenshot and response evidence, `.av/local.toml`, `.av/secrets.local.env`, backups and anything else QA, its service commands or the application left behind stay uncommitted, listed as `QA left changes delivery does not commit: …`. Attribution compares NUL-separated porcelain status records, not fix-auto's `**Changes Made:**` list: a file written by the application or the fixer's own tests, coverage or linters during a fix dispatch joins `FIX_PATHS` if its status record appears or changes. Further writes to an already-modified file do not attribute it when its status record stays unchanged. Unless the set-aside rules exclude it, unignored output such as `.coverage`, `coverage.xml` or files under `test-results/` can therefore enter the fix commit; keep runtime data and verification output outside the repository or ignored. The final review's `BASE..HEAD` therefore includes QA's fixes.

Each path joins the first group that claims it: fixes, then configuration, then documents, then other.

QA fix attribution and staging preserve filename bytes: Delivery reads NUL-separated porcelain status with rename detection disabled, writes each commit group's exact paths to a NUL-separated temporary file outside the repository, stages it with `git --literal-pathspecs add --pathspec-from-file=… --pathspec-file-nul`, and checks the NUL-separated cached diff with rename detection disabled against the group's exact pathname set. Filenames are never pasted into shell commands or interpreted as Git pathspec patterns; spaces, newlines, shell metacharacters and non-ASCII names remain literal.
