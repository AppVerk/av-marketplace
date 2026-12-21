---
description: "Debug a problem before fixing it: gather evidence, reproduce it, test hypotheses one at a time and write a report in docs/debugging/; then choose to fix it through the Delivery run, end with the analysis, or plan a broader change. Approving a debug plan in plan mode starts the same run."
argument-hint: "<problem description | debug plan path>"
allowed-tools:
  - Bash(git rev-parse *)
  - Bash(git status *)
  - Bash(git branch --show-current)
  - Bash(git switch -c *)
  - Bash(git check-ignore *)
  - Bash(git add *)
  - Bash(AV_COMMIT_SKILL=1 git commit *)
  - Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/debug_report.py *)
  - Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/route_task.py *)
---

# Delivery: debug

Invoke the Skill tool with skill `delivery:debugging` and args `$ARGUMENTS`, then carry out its Debug run.
