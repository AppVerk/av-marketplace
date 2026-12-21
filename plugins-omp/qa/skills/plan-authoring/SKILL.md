---
name: "qa:plan-authoring"
description: Shared QA plan authoring and bounded review for /qa:create-plan and /qa:run — detect tools, dispatch the planner and reviewer with safe config metadata, and return the plan, review outcome and open findings.
---

# QA Plan Authoring

Use this same workflow from `/qa:create-plan` and from `/qa:run` when `plan resolve` requests generation or regeneration. The `qa:test-planner` writes/revises the plan; the `qa:test-plan-reviewer` only reads it. Never write or edit the plan yourself. Running either command is the request to author the plan: do not add a confirmation question before drafting. `/qa:run` also uses the **Resume review** entry below for an existing plan whose `Review:` is `draft`, `blocked` or `unreviewed`.

## Input

The caller supplies:

- `Arguments:` — the change source verbatim, or `(empty)`. For `/qa:run`, use the source returned by `plan resolve` rather than a selected plan path.
- The JSON object from `qa.py config`, including its `state`. Load `qa:engine` for installed-script resolution and CLI handling.
- The three progress tasks (detect tools, draft, review), if the harness supports them. In the steps below, tasks 1-3 mean those subjects; `/qa:run` can map them to its own progress tasks. A subagent with no progress tool skips task updates, not the work.
- Optionally, a `Desktop drivers:` block the caller already produced with qa:engine's Desktop drivers procedure.

Build one **Config block** for every planner dispatch (draft, revise and decide) and every reviewer dispatch. When `config.state` is `ok`, use exactly this projection of the engine's returned metadata:

```text
Config:
{"targets": <config.targets>, "desktop": <config.desktop>, "defaults": <config.defaults>, "users": <config.users>, "values": <config.values>, "stores": <config.stores>}
```

Render it as valid JSON, with the actual metadata in place of the angle-bracket descriptions. `desktop` maps app names to driver/package/args/screen metadata, `users` maps configured names to descriptions, `values` contains names only, and `stores` maps names to kind/engine metadata only. Never pass resolved values, source outputs, tokens, passwords, cookies, `[env.secrets]`, cleanup recipes or the full config/trust subset to either agent. Reuse this exact block, unchanged, in every round so both agents plan and review against the same configuration.

When `config.state` is not `ok`, the entire block is:

```text
Config:
none
```

Do not bootstrap, extend or repair config here. With `none`, the planner writes `$QA_…` names, target names and desktop app names grounded in repository evidence, never literal credentials or guesses at their values. `/qa:run` checks the plan and fills missing configuration through its own `plan check` flow. Plan authoring does not require config trust because it executes no config recipe or value source.

**Plan identity checkpoints.** After a draft or revision, run `plan identity <plan>`. After recording the review, use `plan review`'s own result. At each checkpoint your **next assistant text, before any more tool calls**, must be the engine's `marker` verbatim on a line by itself, starting with `QA plan:`. No Markdown, quotes or abbreviated hash. Tool output and the skill's JSON return are not visible assistant text. Automation needs this line even if the session is interrupted. Keep the returned `sha256`; on failure show the error, discard the previous identity and continue authoring.

## Workflow

### Step 2: Detect Available Tools

**Task Update:** Mark task 1 as `in_progress`.

Check which testing tools are available in the environment:

**Playwright MCP:**
```
Try: browser_navigate(url: "about:blank")
```
If it works → Playwright available. If it fails → Playwright unavailable.

In OMP, use the command preamble's built-in-browser mapping for this same probe: read `help://eval/browser`, then open the QA tab at `about:blank` through `browser` in `eval`. A missing browser tool or an exception means unavailable; never install a browser to make the probe pass.

**CLI tools:**

Run the installed engine's `tools` subcommand using the path resolved by `qa:engine`:

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/skills/engine/scripts/qa.py tools
```

In OMP substitute the absolute path returned by `realpath skill://qa:engine/scripts/qa.py`. Its JSON booleans cover `curl`, `httpie`, `jq`, `perl_json_pp`, `psql`, `sqlite3`, `mysql` and `redis_cli` (`redis-cli`); use these results instead of independent shell detection snippets. An engine failure is a generation error, not evidence that all tools are unavailable.

Write the results as a `Detected tools:` block: one `<tool>: available` or `<tool>: unavailable` line per tool above. The planner copies it into the plan's `## Detected Tools`.

**Desktop drivers:** run qa:engine's Desktop drivers procedure, or reuse the `Desktop drivers:` block the caller supplied. Pass that block right after `Detected tools:` in the Step 3 draft dispatch and, unchanged, in every revise, decide and reviewer dispatch of Step 4. The planner writes `- Desktop drivers: <comma-separated driver names, or none>` into `## Detected Tools`. Return the block to the caller with the plan.

**Task Update:** Mark task 1 as `completed`, task 2 as `in_progress`.

### Step 3: Draft the Plan

```
Task(
  subagent_type: "qa:test-planner",
  run_in_background: false,
  description: "Draft QA test plan",
  prompt: "Mode: draft
Arguments: <$ARGUMENTS verbatim, or (empty)>
Detected tools:
<the Step 2 block>
Desktop drivers:
<the Desktop drivers block's lines, without repeating its Desktop drivers: label>
Config:
<the Config block from Input, without repeating its Config: label>"
)
```

The planner answers with one JSON object. On `{"error": ...}`, a failed dispatch, an answer that is not the expected JSON, or no file at its `plan` path, stop:

> Test plan generation failed: <reason>

Keep `plan`, `source` and `changed_files` for the review. Print the plan identity.

**Task Update:** Mark task 2 as `completed`, task 3 as `in_progress`.

### Step 4: Review the Plan

Run at most 3 review rounds; only a blocker starts another round. In round `n`:

1. **Send the user the plan receipt, then dispatch the reviewer.** The assistant message that calls the reviewer must begin with a text block containing just the current `QA plan:` line (copy `marker` from the draft, revision or Resume review input). Skip that block only if you already sent the same line for this checkpoint or the identity call failed. This is required output even in headless mode, not a progress update. Do not put it inside the agent prompt.

   Then call:

   ```
   Task(
     subagent_type: "qa:test-plan-reviewer",
     run_in_background: false,
     description: "Review QA test plan (round <n>)",
     prompt: "Plan: <plan>
   Diff source: <source>
   Changed files:
   <changed_files, one path per line>
   Desktop drivers:
   <the Desktop drivers block's lines, without repeating its Desktop drivers: label>
   Config:
   <the Config block from Input, without repeating its Config: label>
   Round: <n> of 3
   Previous findings:
   <none, or every earlier finding with the number it was sent under, followed by the planner's disposition and note>"
   )
   ```

2. The reviewer's answer must be one JSON object `{"findings": [...]}` whose findings each carry a `severity` of `blocker`, `concern` or `nit`. On a failed dispatch or any other answer, the review could not run: end the review and keep the plan unreviewed, with the reason.
3. No `blocker` or `concern` → the plan is approved; end the review.
4. No `blocker` → end the review; this round's concerns stay open. Number them, continuing after the last number of earlier rounds, and run **Decide open concerns** below.
5. `n` is 3 → end the review; this round's blockers and concerns stay open for the user.
6. Otherwise number this round's findings, continuing after the last number of earlier rounds, and dispatch the planner:

   ```
   Task(
     subagent_type: "qa:test-planner",
     run_in_background: false,
     description: "Revise QA test plan (round <n>)",
     prompt: "Mode: revise
   Plan: <plan>
   Diff source: <source>
   Desktop drivers:
   <the Desktop drivers block's lines, without repeating its Desktop drivers: label>
   Config:
   <the Config block from Input, without repeating its Config: label>
   Round: <n> of 3
   Findings:
   <this round's findings, one per line: number, [severity] location: issue Fix: fix>"
   )
   ```

   The planner answers `{"plan": ..., "dispositions": [...]}`. On `{"error": ...}`, a failed dispatch or any other answer, end the review; this round's blockers and concerns stay open. Otherwise print the plan identity, record each disposition with its finding and start round `n + 1`.

**Decide open concerns.** The review is over: the planner records a decision on each open concern and leaves the plan unchanged. Before dispatching, pin the `sha256` of the last plan identity from the draft, latest revision or Resume review input. If that hash is unavailable, skip the dispatch and handle the failed identity check below. Otherwise dispatch the planner:

```
Task(
  subagent_type: "qa:test-planner",
  run_in_background: false,
  description: "Decide open concerns (round <n>)",
  prompt: "Mode: decide
Plan: <plan>
Diff source: <source>
Desktop drivers:
<the Desktop drivers block's lines, without repeating its Desktop drivers: label>
Config:
<the Config block from Input, without repeating its Config: label>
Round: <n> of 3
Concerns:
<this round's concerns, one per line: number, [concern] location: issue Fix: fix>"
)
```

After the dispatch, even if it failed or returned a malformed answer, run `plan identity <plan>` on the original path, not the planner's returned path. Compare its `sha256` to the pinned hash before using any decisions. If the hashes differ, set `review.reason` to `the planner edited the plan while deciding open concerns`. If either hash is unavailable, report the identity error and set `review.reason` to `could not verify that the plan was unchanged while deciding open concerns`. In either case, set every concern to `undecided` with an empty note, set `review.outcome` to `unreviewed` and `review.decide_identity_failed` to `true`, and proceed to Step 5 without accepting any decisions.

Only when the hashes match, read the planner's `{"plan": ..., "decisions": [...]}` with one `{"finding": <number>, "outcome": "accepted|declined", "note": "<reason>"}` per concern. Give each concern the outcome and note of its number. A concern without a valid decision — after `{"error": ...}`, a failed dispatch, any other answer, a missing number or another outcome — is `undecided` with an empty note; explain a failed or malformed answer in `reason`. No decision closes a concern: `accepted` means the plan leaves that gap uncovered, `declined` that the planner found it does not hold, and both stay open.

**Task Update:** Mark task 3 as `completed`.

### Step 5: Record the review outcome

Run `plan review <plan> --state <state>`. If `review.decide_identity_failed` is `true`, record `unreviewed` without `--open-items`, including when the review resumed from `blocked`: the reviewer found no blockers on the checked copy, but the current copy needs a new review. Otherwise record `blocked` when `open_findings` contains a `blocker`, or when resuming a `blocked` plan whose `review.outcome` is `unreviewed`: a failed review cannot clear a recorded blocker. In all other cases record `review.outcome` (`approved`, `open` or `unreviewed`).

Pass `--open-items <file>` only when recording `open` after Step 4 item 4. Use Write to save the open concerns to a temporary file outside the repository, as a JSON array in finding-number order with one `{"location": "<location>", "issue": "<issue>", "fix": "<fix>", "decision": "accepted|declined|undecided", "note": "<note, or empty>"}` object per concern. The engine writes them to the plan's `## Open coverage items` section, which the QA report repeats; a call without `--open-items` removes that section.

**Final checkpoint, including Resume review:** print `plan review`'s `marker` now and return it as `plan_marker`. Never reuse a draft or Decide hash: recording the state and open items changes the file. The saved state can be `blocked` even when `review.outcome` is `open` or `unreviewed`. If recording fails, show the error, return `plan_marker: null` and still return the review outcome. A later `/qa:run <plan>` resumes review if the saved state is `draft`, `blocked` or `unreviewed`.

## Resume review

`/qa:run` uses this entry for an existing plan whose `plan identity` reports `review` `draft`, `blocked` or `unreviewed`. The caller supplies `Plan: <path>`, the `plan identity` result (including `review` and `sha256`), the `config` JSON and, when it has one, its `Desktop drivers:` block. Only task 3 of the progress tasks applies.

1. Run qa:engine's Desktop drivers procedure, or reuse the caller's block. Skip Step 2's tool detection and browser probe: nothing is drafted.
2. Build the Config block as in Input.
3. Read the plan's `## Source`. `Diff source` is the value of its `- Type:` line; `Changed files` are the backticked paths of its `- Changed files:` list, one per line, or the single line `(not recorded in the plan)` when the list is missing.
4. Run Step 4 from round 1 with `Plan: <path>` and those values, then Step 5, and return the contract below. Never redraft the plan: a failed revision ends the review as Step 4 says.

## Return contract

Return one JSON object to the caller; do not propose `/qa:run` from this skill. Both commands consume the same contract:

```json
{
  "plan": "<saved plan path>",
  "plan_marker": "<verbatim marker from Step 5, or null on recording failure>",
  "desktop_drivers": "<the Desktop drivers block, verbatim>",
  "review": {"outcome": "approved|open|unreviewed", "round": 1, "reason": null, "decide_identity_failed": false},
  "open_findings": [{"severity": "blocker|concern", "location": "<section or path>", "issue": "<finding>", "fix": "<requested fix>", "decision": "accepted|declined|undecided", "note": "<planner's note>"}],
  "nits": [{"severity": "nit", "location": "<section or path>", "issue": "<finding>", "fix": "<optional fix>"}],
  "declined_findings": [{"number": 1, "severity": "blocker|concern|nit", "location": "<section or path>", "issue": "<finding>", "fix": "<requested fix>", "note": "<planner's reason>"}]
}
```

The alternatives in this shape are closed vocabularies, not literal strings containing `|`. Empty lists are `[]`. `round` is the last attempted review round (1-3); `reason` is `null` unless a dispatch, malformed answer, revision failure or decision failure needs explaining. `decide_identity_failed` is `true` only when the plan's identity changed or could not be verified in **Decide open concerns**. `decision` and `note` are `null` except on the concerns of a review that ended at Step 4 item 4.

- `approved` iff a valid reviewer answer has no blocker or concern. `open_findings` is empty; keep that approving round's optional nits.
- `open` iff a valid reviewer answer has concerns and no blocker and the Decide identity check passed, or the last valid review still has blockers after round 3 (that round's concerns stay open with them), or revision fails before they are cleared. Return those findings in `open_findings`, with the planner's decisions on the concerns of a review without blockers and that round's optional nits in `nits`, and explain any revision or decision failure in `reason`. Neither open concerns nor round exhaustion is approval.
- `unreviewed` iff the reviewer dispatch/answer failed or the Decide identity check failed. Keep the reason and any unresolved findings from the last valid review; never erase them or call the plan approved.

A planner's `declined` disposition is not proof that a finding was fixed. Preserve its numbered finding and note in `declined_findings`; only subsequent review resolves whether it remains open. If drafting/tool detection fails before a usable plan exists, return `{"error": "<reason>"}` instead; the caller stops and displays `Test plan generation failed: <reason>`.

**Caller routing:** `/qa:create-plan` prints the review outcome, open findings with the planner's decisions, optional nits and declined findings, then proposes `/qa:run <plan>`. `/qa:run` uses the returned path and shows the review outcome. If `decide_identity_failed` is `true`, it stops before running testers. Otherwise it prints open concerns with the planner's decisions and continues, while an open blocker requires an interactive run-anyway/stop choice (headless stops). Approved does not waive `plan check`, trust, origin or mutation checks. The execution command, not this skill, owns those choices and the subsequent run. `/qa:run` treats the outcome of a resumed review like a generated plan's.
