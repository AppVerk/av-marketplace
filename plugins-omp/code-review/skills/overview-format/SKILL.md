---
name: "code-review:overview-format"
description: "Use when /code-review:overview writes a change overview: plain-language writing for a reader without context, finding rules (invariants) and settings (policies), the HTML sections, Tern look and SVG technique, the PR description section, the overview.py helper, the outside reader and the render check."
---

# Overview Format

## Purpose

Write two files: a self-contained HTML overview for the reviewer and a Markdown section for the PR description. The reviewer knows only the task title and a short description of the feature. Answer three questions: What changes for people? Which rules must always hold, and how does the change affect them? Which settings alter those rules?

Ask no questions and commit nothing. Write only the two artifacts, at the git-ignored paths the helper allocates under `docs/reviews/overviews/`. The helper creates the directory and its `.gitignore` if needed.

## Evidence

Base every claim on the diff, the plan, the review report, the QA report, the lines supplied by Delivery, or command output observed in this run. Do not invent counts, rules, risks or safeguards. Say what is unknown. The command does not run project tests or builds. A test found in the diff is evidence of what it checks, not that it passed.

## Writing for a reader without context

The reader does not know the code, the plan or the project's internal names.

1. Start each content section with a question heading and a `<p class="answer">` that answers it in one or two sentences. Use the rest of the section to explain that answer. The summary, contents and sources have their own format below.
2. Use at most 25 words per sentence. The helper warns about prose sentences longer than 30 words.
3. Put the effect on people first: customers, administrators, operators or PR authors. Explain the mechanism afterwards. Name functions, files, keys and commands in prose only where the reader needs them, and always wrap them in `<code>`.
4. Explain every technical term used in prose outside `<code>` and `<details>` with an inline definition the reader sees on hover or keyboard focus, as described in [Inline terms](#inline-terms). There is no separate glossary section.
5. Put technical details (files, diffs, code before and after, raw command output) in `<details>`, not in the prose.
6. Avoid generalities. Give each claim a source in the diff, plan, report or command output. State what is unknown.
7. Use the same names throughout. For example, rule R2 stays R2 and a setting always has the same key.

Poor answer: “Refactors `LoginGuard` to use a sliding-window counter backed by Redis.”

Better answer: “An account now locks for 15 minutes after 5 wrong passwords in a row.”

## Language

If the description comes from Delivery (it has a line beginning with `Plan: `), write the HTML prose in the language of the plan's prose. Otherwise use the language the user writes in during this session. Use English when there is no plan language or user language to follow. Set `lang` accordingly and translate the question headings, chip labels and fact tile labels. Keep identifiers, paths, commands and error messages verbatim. Use the `miodkuj` skill for Polish prose when available. Write the PR section in English regardless of the HTML language.

## Credential literals are never written

Follow the rule from `/code-review:review`: before writing either file, replace every occurrence of a secret value, including in snippets, tables and prose, with its first four characters followed by `…[REDACTED]`. For example, write `API_TOKEN = "ghp_…[REDACTED]"`. Apply the same rule to the raw Delivery lines and other quoted evidence. `check` scans both files for known candidate values; its coverage does not replace masking before the first write.

## Rules and settings

A **rule** (invariant) must be true regardless of input and settings. Examples: “A password never appears in logs” and “`/fix-all` always selects a review report from `docs/reviews/`.” A **setting** (policy) is something a person can change without changing code: a config key, environment variable, feature flag, command-line flag, role or permission, or a default. Named code constants that set a limit, duration or threshold also count as settings.

Find rules as follows:

1. Gather candidates from the plan and docs (`never`, `always`, `only`, `must`, `at most`, `at least`, or their equivalents in the prose language); new and changed tests (`scope.tests_added` and test names in the diff); guards in touched code (validation, `raise`/`throw`/`abort`, early `return`, permission checks, assertions); and rules in `CLAUDE.md` or `AGENTS.md` that apply to changed files.
2. Keep rules the diff adds or changes, and rules it could break. Read callers of changed functions to establish that last group.
3. Assign one status per rule: `new` (introduced), `changed` (the rule itself changed), `weakened` (holds in fewer cases), `removed` (no longer applies) or `kept` (unchanged, but its code was touched).
4. Give each rule a `data-verdict`. Use the first verdict that fits, in this order:
   - `violated`: evidence shows the rule fails after the change. Use this verdict only with one of these kinds of evidence:
     - A failing test or QA scenario that checks the rule, or a relevant QA FAIL.
     - An open review or QA finding that concerns the rule, marked `[verified]` in the report's finding heading.
     - A concrete counterexample from the code: give the input, expected result, what the code does and `path:line`.
   - `at-risk`: nothing guards the rule, or the diff removes or loosens its guard, such as deleting a test, relaxing an assertion or removing a check. This also applies if a default or repository-configured setting turns the rule `off` or `unknown`. Use it for an unverified open finding, or if the rule is weakened or removed without the plan stating that intent.
   - `unverified`: a guard exists, but no output from it is available in the evidence.
   - `holds`: a guard exists and you cite its passing output: a Delivery `Verification:` or `QA:` line, a QA report PASS, or a test result line.

   On a `violated` card, set `data-origin` to `change` if the diff added or changed the failing behavior. Use `pre-existing` if the failing behavior is unchanged since the base and the failing lines are not in the diff. Use `unknown` if the evidence does not say. `data-origin` is ignored for other verdicts.
5. Identify the code that enforces each rule and the test that checks it. If nothing enforces it, say “nothing” and add a separate risk in `#risks`.
6. Include 2–8 rules in `full` and 1–3 in `short`. If the change touches no rule (for example, it fixes a typo in the docs), use `<p class="none">` in `#rules`, with one sentence explaining why. Never invent a rule to fill a card.

Find settings by checking changed code and its callers for config reads (`os.environ`, `getenv`, `settings.`, `config[`, `process.env`, `import.meta.env`, `$_ENV`, `%env(`, Symfony parameters and `.av/config.toml`), feature flags, arguments (`argparse`, `commander`), role and permission checks (including `allowed-tools`), and named limit constants. For each value and rule, assign one effect:

| Effect | Meaning |
|---|---|
| `holds` | The rule still holds. |
| `weaker` | The rule holds in fewer cases or offers less protection. |
| `off` | The rule stops applying. |
| `changes` | The rule behaves differently; explain how in a note. |
| `unknown` | The code does not establish the effect; add a separate risk. |
| `—` | The setting has no bearing on the rule. |

Base each effect on code you read. Put the evidence in `<details>` beneath the matrix.

## Modes

Use `scope.mode` without overriding it. `short` means `totals.files <= 3` and `totals.added + totals.deleted <= 50` (`SHORT_MAX_FILES = 3`, `SHORT_MAX_LINES = 50`); otherwise the mode is `full`. Only scoped files count, not the excluded review artifacts.

| Mode | Required IDs, in document order |
|---|---|
| `full` | `summary`, `toc`, `why`, `what`, `rules`, `policies`, `changes`, `evidence`, `risks`, `undo`, `before-merge`, `sources` |
| `short` | `summary`, `rules`, `policies`, `changes`, `evidence`, `risks`, `undo`, `sources` |

In `short`, omit `toc`, `why`, `what` and `before-merge`. Both modes explain terms with inline definitions. Figures are allowed but not required in `short`.

## Role of the change

Classify the change as **fix**, **part of a fix**, **enabler**, **follow-up or cleanup**, or **unrelated maintenance**. Use the plan, commit subjects and trailers, and the branch name. A `fix:` prefix is not enough by itself. If the evidence does not settle the role, the role tile says “not established” and explains why. Do not ask the user.

## Sections

Use `<html lang="<prose language code>" data-overview-mode="short|full">`. Put `summary` on `<header>`, `toc` on `<nav>`, `sources` on `<footer>` and the other IDs on `<section>`. Each ID belongs on its opening tag; do not nest any of these elements in another of them. Every section except `summary`, `toc` and `sources` needs a `p.answer`. Use the default headings below or translate them to the HTML language. Use `example.html` as a guide to tone, length and density, not as a source of facts or copy.

- **`#summary`**: `h1` and `p.lead` with at most 60 words covering the problem, what the change does and what is different after merge. Add `.facts` with exactly four `.fact` tiles in order: role, rules, risk and verification (tests, QA, open review findings).
  - The Rules value shows verdict counts, with violated and at-risk first, as in “1 violated · 1 at risk”. With neither, it can read “3 hold” or “2 hold · 1 unverified”. Use `<span class="dot bad">` when any rule is violated, or `<span class="dot warn">` when the worst verdict is `at-risk`. The note shows status counts.
  - Include `p.callout.bad` if and only if a rule is violated. Give each violated rule's ID and what fails, up to three, then add “and N more” if needed. Point to the rules section number. Place it before any `.callout.warn`. Include `.callout.warn` when `scope.uncommitted` is nonempty or review fixes are uncommitted.
  - The Risk tile shows the highest level in `#risks`. Any violated rule makes it High.
- **`#toc`**: In `full`, link to the numbered sections in order using their IDs and localized headings.
- **`#why` — “Why this change?”** Explain the problem and why the change addresses it.
- **`#what` — “What changes for people?”** In `full`, add the figure that [Choosing the figure](#choosing-the-figure) picks, or none when only values change. Add a `table.cmp` for situation / before / after, with at most six body rows.
- **`#rules` — “Which rules must always hold?”** Use `article.rule` cards or a `p.none`. After `p.answer`, you may add `div.verdicts` with a chip and count for each verdict present, in verdict order.
  - Each card has `data-status="new|changed|weakened|removed|kept"` and `data-verdict="violated|at-risk|unverified|holds"`. Violated cards also need `data-origin="change|pre-existing|unknown"`.
  - Sort by verdict (`violated`, `at-risk`, `unverified`, `holds`), then by status (`removed`, `weakened`, `changed`, `new`, `kept`). Number IDs (`R1`, `R2`, …) in card order. Use the same IDs in all languages and in `#policies`, `#evidence` and `#risks`.
  - In `.rule-head`, put the verdict chip first, then the status chip, the origin chip for `pre-existing` violations, and `<span class="rule-id">R1</span>` last. Each card has a `p.rule-text` of at most 25 words.
  - Start `dl.rule-facts` with `<dt>Evidence</dt><dd class="evidence">…</dd>`. For `violated`, cite the failing check or finding ID and `path:line`. For a code counterexample, give its details and `path:line`. For `at-risk`, say why. For `unverified`, name the guard and say no result is available. For `holds`, cite the passing result.
  - Then include “Before” for `changed`, `weakened` or `removed`; “Why it's here” for `kept`; and “Guarded by” and “Depends on” for every card. “Depends on” lists settings or says “no setting”. Use optional `<details>` for before/after code.
- **`#policies` — “Which settings change these rules?”** Use `table.policy-matrix` or `p.none`. Give each `setting = value` a row: the default first, then each value that changes any rule's outcome. In the first cell, use `<code>` for the key and value and `<span class="where">` for where to set it and the default. Label each rule column with its ID and a short name. Use an effect chip or `<span class="na">—</span>` in each cell. Follow the table with `ul.notes`, one sentence per cell other than `holds` or `—`, then `<details>` with the code evidence.
- **`#changes` — “What exactly was modified?”** Use one `article.change` per behavior, not per file. Give it a plain-language `h3`, a before-to-now paragraph, a `.who` paragraph naming who notices, and `<details>` with a `table.files` (path, status, +, −) and code excerpts. End the section with `<details>` titled “All changed files (n)” containing the `scope.areas` table, a sum matching `scope.totals`, and the number of excluded review artifacts.
- **`#evidence` — “How do we know it works?”** Use `table.evidence` with check / what it proves (rule IDs) / result (chip). Include review finding counts by status, QA report results, Delivery's `QA:`, `Verification:` and `Review fixes:` lines, and tests that guard the rules, wherever supplied by the evidence. Use a “Not checked” paragraph for what no check covered. Put raw lines in `<details>` with `pre.raw`.
  Cite any review or QA finding that concerns a rule by ID in both the rule's `.evidence` and the `#evidence` table row naming the rule. Keep findings that concern no rule in `#evidence` and `#risks` as before.
- **`#risks` — “What can go wrong?”** Use `article.risk` with a level chip (high → `bad`, medium → `warn`, low → `muted`), the risk and a paragraph `.action` that says what to do. Include all applicable risks from uncommitted review fixes, rejected inputs in `inputs.errors`, rules without guards, and `off` or `unknown` matrix cells. Do not invent a risk when the evidence only establishes an unknown.
  Give each violated rule a High risk with `span.chip.bad`. Name the rule ID in the risk's text. In `.action`, say what to change so the rule holds again. Give each at-risk rule a risk of any level that names the rule ID.
- **`#undo` — “How do we undo it?”** Use `ol.steps` for concrete steps, such as reverting the merge commit with `git revert` and undoing any affected data or settings. Do not run these steps.
- **`#before-merge` — “What to do before merging?”** Use `ul.checklist` for actions the evidence supports.
- **`#sources`**: List the commits, plan, reports, main files and rejected inputs that apply.

### Inline terms

Mark a technical term where it appears in prose. Do not collect terms in a separate section:

```html
<span class="term" tabindex="0">lock<span class="def" role="tooltip">A temporary block on signing in.</span></span>
```

- `.term` wraps the word or phrase exactly as the sentence uses it, inflected forms included. Its single child `.def` holds the definition: plain language, one sentence of at most 20 words, with no nested `.term`. A `.term` may wrap a `<code>` identifier the reader needs, such as a branch name. Two words the prose always pairs, such as “review and QA”, may share one mark.
- Mark the first use of a term in each section; `#summary` counts as a section. Skip the mark when the same or the next sentence already explains the term.
- Leave terms unmarked inside `code`, `pre`, `svg`, `<details>` (its summary and body), headings, `.section-kicker`, the `.kicker` line, `#toc` and `#sources`. If a section uses a term only in those places, that section gets no mark for it.
- The definition appears on hover and on keyboard focus, and a tap focuses it on touch screens. It is plain CSS; scripts stay forbidden. In print, the definition follows the term in parentheses.

## Look and figures

Start with a copy of the `template` returned by `paths`. Replace every `{{…}}` placeholder. In `short`, remove the elements marked `<!-- full only -->` and remove `with-toc` from the layout. Set `data-overview-mode` to the chosen mode. Escape quoted evidence as text rather than copying markup into the artifact. Keep all styles in the file; do not include scripts, event handlers, remote fonts or other external resources.

Keep the template's Content-Security-Policy meta tag byte-for-byte as the first element in `<head>`. Do not add any other `http-equiv` meta tags. Use only inline, self-contained styles; keep resource URLs out of `style` attributes. Ordinary links do not load resources until a reader follows them.

The template provides the Tern palette used by Pantheon. Keep its CSS tokens in `:root` and the dark values under `@media (prefers-color-scheme: dark)`. Do not use `light-dark()` or relative color syntax.

| Token | Light | Dark |
|---|---|---|
| `--page` | `#efefec` | `#08080a` |
| `--panel` | `#fbfbfa` | `#0f0f12` |
| `--card` | `#ffffff` | `#161619` |
| `--raise` | `#f4f4f2` | `#1d1d21` |
| `--l1` | `rgba(24,26,44,.06)` | `rgba(255,255,255,.07)` |
| `--l2` | `rgba(24,26,44,.09)` | `rgba(255,255,255,.10)` |
| `--l3` | `rgba(24,26,44,.14)` | `rgba(255,255,255,.15)` |
| `--l4` | `rgba(24,26,44,.22)` | `rgba(255,255,255,.24)` |
| `--t1` | `#1b1c20` | `#ededed` |
| `--t2` | `#55575f` | `#a1a1a1` |
| `--t3` | `#6a6c74` | `#8a8a92` |
| `--t4` | `#b3b5bb` | `#55555c` |
| `--accent` / `--accent-ink` | `#3d6fff` / `#2448c4` | `#5a8cff` / `#9dbcff` |
| `--ok` / `--ok-ink` | `#2fae74` / `#15784b` | `#3ecf8e` / `#3ecf8e` |
| `--warn` / `--warn-ink` | `#d98a0b` / `#9a5a00` | `#f5a524` / `#f5a524` |
| `--bad` / `--bad-ink` | `#e5484d` / `#c4262e` | `#ff6166` / `#ff7b7f` |
| `--well` | `rgba(0,0,0,.022)` | `rgba(255,255,255,.03)` |
| `--accent-soft` | `rgba(61,111,255,.10)` | `rgba(90,140,255,.16)` |
| `--accent-well` / `--accent-ring` | `rgba(61,111,255,.05)` / `rgba(61,111,255,.16)` | `rgba(90,140,255,.05)` / `rgba(90,140,255,.16)` |
| `--ok-soft` / `--ok-faint` | `rgba(47,174,116,.12)` / `rgba(47,174,116,.06)` | `rgba(62,207,142,.16)` / `rgba(62,207,142,.07)` |
| `--warn-soft` / `--warn-well` | `rgba(217,138,11,.13)` / `rgba(217,138,11,.06)` | `rgba(245,165,36,.16)` / `rgba(245,165,36,.07)` |
| `--bad-soft` | `rgba(229,72,77,.12)` | `rgba(255,97,102,.16)` |
| `--bad-well` | `rgba(229,72,77,.06)` | `rgba(255,97,102,.07)` |

Radii: `--r-chip: 6px`, `--r-ctl: 8px`, `--r-card: 12px`, `--r-panel: 16px`. Fonts: `--sans: 'Geist', -apple-system, 'SF Pro Text', system-ui, 'Segoe UI', Roboto, sans-serif` and `--mono: 'Ioskeley Mono Term', ui-monospace, 'SF Mono', SFMono-Regular, Menlo, Consolas, monospace`. Use system fallbacks when the first font is not installed. Tern sizes: 11px captions, 12px/16px metadata, 13px/16px interface labels, and 14px/20px body text.

Use the template's components as follows:

- `body` → the page surface (`--page`, `--sans` 14px/20px, `--t1`). `main.sheet` → the report panel (`--panel`, 1px `--l2` border, `--r-panel`, max width 1180px, margin `24px auto`, padding `32px 40px`).
- `div.layout.with-toc` → the full report's grid: `minmax(0, 760px) 220px` with a 48px gap at 1100px and up, one column below. `nav#toc` → sticky at 24px, 11px uppercase title in `--t3`, numbered 13px links in `--t2` with `--t1` on hover and a 2px `--l2` left line.
- `.kicker` → task ID in a mono chip, `head → base` in mono `--t3`, and date. Use `h1` 24px/30px at 600 and `p.lead` 15px/22px in `--t1`.
- `.facts` → four tiles across, two below 720px. `.fact` → `--card` surface with `--l2` border, `--r-card` and `12px 14px` padding. `.fact-label` → 11px uppercase `--t3` label; `.fact-value` → 15px value at 600, optionally with a `.dot`; `.fact-note` → 12px `--t2` context.
- `.section-kicker` → a numbered 11px uppercase label in `--accent-ink` (e.g. “3 · RULES”). Follow with `h2` at 17px/24px and 600, then `p.answer` at 14px/20px in `--t1`. Keep 40px between sections.
- `.card` → rules, behavior changes and risks (`--card`, 1px `--l2` border, `--r-card`, `14px 16px` padding). An `article.rule` has a 3px left border by verdict: `--bad` for `violated`, `--warn` for `at-risk`, `--t4` for `unverified`, `--ok` for `holds`.
- `.chip` → a verdict, status, result or effect label, 20px high, `0 8px` padding, `--r-chip`, 12px at 600. Use `.ok`, `.warn`, `.bad` or `.accent` with their `-soft` and `-ink` tokens, or `.muted` with `--l1` and `--t2`. Never rely on color alone.
  - Use `chip bad` for “Violated”, `chip warn` for “At risk”, `chip muted` for “Unverified” and `chip ok` for “Holds”.
  - Status chips always use `chip muted`: “New”, “Changed”, “Weakened”, “Removed” and “Unchanged · code touched”. A `pre-existing` violation adds a `chip muted` that says “Already broken before this change”.
  - Use holds, weaker, off, changes and unknown for effects. Translate labels with the prose. Keep attribute values unchanged.
- `.rule-head` → keep the chips in a row with a `10px` gap. `.verdicts` → `display: flex; flex-wrap: wrap; gap: 8px; margin: 4px 0 12px;`. For example, use `<span class="chip bad">1 violated</span>` and `<span class="chip ok">2 hold</span>`.
- `.dot` → an optional 8px colored marker for a fact, using the tone token (`.muted` uses `--t4`). `.callout` → a notice with `--accent-well`, an inset 1px `--accent-ring`, `--r-card` and `12px 16px` padding. Use `.callout.warn` for a warning (`--warn-well`, `--warn` outline). Use `.callout.bad` for violations: `background: var(--bad-well); box-shadow: inset 0 0 0 1px var(--bad);`.
- `table` → Tern's Markdown table style, without a solid background. Use `th` at 12px and 600 in `--t3` with a `--l2` bottom line. Use `6px 16px 6px 0` cell padding, `--l1` between rows and tabular numbers. `table.cmp td.after` → `--ok-faint` for the after column.
- `dl.rule-facts` → a `120px 1fr` definition grid with 12px `dt` in `--t3` and 14px `dd`.
- `.term` → a dotted `--t3` underline with a help cursor; `:focus-visible` adds a 2px `--accent-ring` outline. `.term > .def` → hidden until `:hover`, `:focus` or `:focus-within`, then a box with the `--raise` surface, 1px `--l3` border, `--r-ctl`, `8px 10px` padding and 12px/16px text, which ignores the pointer. Where the browser supports `anchor-scope`, the box is fixed to the visible window: it opens under the term, at most `min(320px, 100vw − 32px)` wide, and flips above the term, to the term's right edge or to the window's left margin to stay inside the window. Elsewhere it shows centered at the bottom of the window. Keep the template's rules as they are.
- `details` → technical evidence. Its `summary` uses 13px at 600 in `--accent-ink` and a `›` that rotates 90° when open. Use the `--well` surface, `--r-ctl` and 12px padding for the details content.
- `code` → inline identifiers with `--mono` at 12.5px, `--l1` background, `0 .3em` padding and 4px radius. `pre` → multiline evidence with `--raise`, `--l2` border, `--r-ctl`, 12px padding, 12.5px/18px and `overflow: auto`.
- `ul.checklist` → before-merge actions, no bullets and `☐` at each item. `ol.steps` → ordered undo steps with numbers in `--t3`.
- `@media print` → hide `nav#toc` and remove the page background.

### Choosing the figure

A figure shows what a person sees or goes through. Pick it from what `p.answer` in `#what` says changes. Never turn a change into boxes and arrows only because the section has room for a figure.

| What changes for people | Figure |
|---|---|
| Something appears, moves or disappears on a screen, and where it sits or how it looks matters: a label, message, button, panel or layout in an app, a page, a game, an email or a terminal | The screen: a screenshot from the evidence, otherwise a mockup |
| What people or data go through: a step is added, removed or reordered, a new decision splits the path, or a message or record goes somewhere new | A before and after flow |
| Only the result of the same steps: a limit, a link, a text, a status code | None; the `table.cmp` rows with real inputs show it |
| Nothing a person notices, but parts of the system change | A map of changed parts with a new/changed/unchanged legend |

A new internal step that only changes a value, such as one that turns `http://` into `https://`, is not a new step for people. Use at most one figure in `#what`. When the answer names two kinds of change, draw the one it leads with; the other may get a figure in its `#changes` card. Add any other figure, such as a component map in `#changes`, only when it helps explain the change.

### Flows and maps

Make a flow or a map a `figure.diagram` with an `<svg>` and a `figcaption`. Show before and after in two labeled lanes, with steps as boxes and new or changed steps highlighted. Use at most seven boxes per lane and keep labels in plain language. Use code names only as secondary `.t-mono` captions.

- `.lane` and `.lane-label` → a lane surface in `--well` with a radius of 10, and an 11px uppercase label in `--t3`.
- `.box` → an unchanged step (`--card` / `--l3`). `.box.new` → a new step (`--ok-soft` / `--ok`); `.box.changed` → a changed step (`--warn-soft` / `--warn`); `.box.removed` → a removed step (`--bad-soft` / dashed `--bad`); `.box.ext` → an external step (no fill, dashed `--t4`); `.group` → a group outline (dashed `--l3`).
- `.edge` and `.arrow-head` → an ordinary connection in `--t3`, with stroke width 1.4. `.edge.hot` and `.arrow-head.hot` → an emphasized `--accent` connection with stroke width 2. Use one normal marker and one hot marker per figure, and give each marker a unique document-wide `id`.
- `.t-title` → 13px at 600 in `--t1` for the main label; `.t-sub` → 12px in `--t2` for added context; `.t-mono` → 12px mono for code captions; `.t-label` → 11px `--t3` for edge labels. Use `var(--sans)` for SVG text unless it is mono.

### Mockups

A mockup is a simplified drawing of the changed screen, not a design. Make it a `figure.mockup` with an `<svg>` and a `figcaption` that calls it a mockup.

- Draw before and after side by side, each about 360 units wide in the screen's proportions, under a `.lane-label`. Draw only after when the screen is new.
- `.screen` → the screen's frame (`--card` / `--l4`). `.blk` → content the reader need not read (`--l2`, no stroke).
- Give the element the change touches its real text. Add only the landmarks a reader needs to find it, such as a title, a form field or the console.
- Mark that element with `.box.new`, `.box.changed` or `.box.removed`, as in a flow.
- Take positions, texts and sizes from the code, the task or QA. Leave out what they do not say rather than guess.

### Screenshots

Use a screenshot only when the evidence already holds an image of the changed screen after the change, such as a file a QA report cites or one attached to the task. Do not run the project to take one. QA saves screenshots of failed checks only; such a picture is evidence for a rule, not the state after the change. Embed the file as `<figure class="shot"><img src="data:image/png;base64,…" alt="…"><figcaption>…</figcaption></figure>`. The alt text says what the picture shows; the caption names the file and says where to look. `.shot img` → a block at most 100% wide with a 1px `--l2` border and `--r-ctl`.

### SVG technique

Use a 760-unit-wide `viewBox`, `width="100%"` and class-based styles for SVG. For a rough text budget, allow 6.6 px per character at 12px, 7.6 px at 13px and 600, and 7.2 px for 12px mono. A box fits `(width − 24) / character width` characters per line; split longer labels across lines. Reserve a gap at least as wide as each arrow label. Never run one across a box edge.

## PR section

The `-pr.md` file is always English. Use exactly these five level-two headings in order, each with nonempty content. Do not use other `#` or `##` headings. Paragraphs, `- ` lists, bold, inline code and code blocks are allowed. Do not use HTML (a `<` followed by a letter, `!` or `/` outside code), fenced `mermaid` blocks, table lines starting with `|`, task lists (`- [ ]` or `- [x]`) or images (`![`).

- `## Summary`: Two to four sentences covering the role and what changes after merge.
- `## What must stay true`: If any rules are touched, start with `**<a> violated · <b> at risk · <c> unverified · <d> hold**`. Include all four counts, including zeros. Then write one bullet per rule in `#rules` order:
  `- **<Verdict> · <Status>:** <rule> — <evidence>; guarded by <test or code>; settings: <names or none>`.
  Verdict is `Violated`, `At risk`, `Unverified` or `Holds`. Status is `New`, `Changed`, `Weakened`, `Removed` or `Unchanged`. For a pre-existing violation, add ` (already broken before this change)` just after the rule text. If no rule is touched, give one sentence explaining why, with no count line or bullets.
- `## Risk`: Give at least one bullet of the form `- **High|Medium|Low:** <risk> — <action>`, with one level per bullet. State uncertainty where the evidence does not establish the risk.
- `## Verification`: Give bullets of the form ``- `<command or check>` → <exact result line>`` and include review finding counts and the QA result. Do not cite git-ignored paths. Do not present an unrun check as passing.
- `## How to revert`: Give concrete steps.

## The helper script

In Claude Code, use `python3 ${CLAUDE_PLUGIN_ROOT}/skills/overview-format/scripts/overview.py <subcommand> …` exactly in that form, without quotes around the script path. In OMP, use Bash to run `realpath skill://code-review:overview-format/scripts/overview.py`, then run `python3 '<resolved path>' <subcommand> …`. The helper requires Python 3.9+ and uses only the standard library. The helper calls Git with argument lists, not shell source. Run from the repository root; the `--repo` option defaults to the top-level directory found from the current directory.

### `scope [--repo DIR] [--range WORD] [--plan PATH]... [--review PATH|none] [--qa PATH|none]`

- **Base.** A range must match `^(?P<rev>[A-Za-z0-9._/~^@{}-]+?)(?P<dots>\.\.\.?)HEAD$`, with a `rev` that does not start with `-`. For `..`, the helper resolves `git rev-parse --verify --quiet <rev>^{commit}`. For `...`, it uses `git merge-base <rev> HEAD`. An invalid or unresolved range yields `range_note: "Range <WORD> not found; using the default scope."` The default base is the merge base with `refs/remotes/origin/HEAD^{commit}`, then `main`, then `master`. If no base can be established, exit 2 with `{"error": "no base: no default branch or merge-base failed"}`.
- **Files.** The helper pairs `git -c core.quotePath=false diff -z --numstat -M <base>` and `diff -z --name-status -M <base>` for commits since the base and uncommitted tracked changes. It adds `git ls-files -z --others --exclude-standard` as `A`, with line counts from the file. An untracked file with a NUL in the first 8 KiB or larger than 5 MiB has `added: null`. Entries whose every path (both paths for a rename or copy) is under `docs/plans/`, `docs/reviews/`, `docs/testing/` or `docs/superpowers/` are excluded from `files` and counted in `excluded_artifacts`. No diff entries and no untracked files before filtering means exit 3 with `{"empty": true, "base": "<sha>", "base_short": "<7>"}`.
- **Areas.** First match wins. `tests`: directory segment `test`, `tests`, `__tests__`, `spec`, `specs` or `e2e`, or file name `test_*`, `*_test.*`, `*.test.*`, `*.spec.*` or `*Test.php`. `docs`: extension `.md`, `.mdx`, `.rst`, `.adoc` or `.txt`; first segment `docs`, `doc` or `documentation`; or name stem `README`, `CHANGELOG`, `LICENSE`, `CONTRIBUTING` or `NOTICE` (uppercased). `config`: first segment `.github`, `.gitlab`, `.circleci` or `.av`; name `Dockerfile`, `Makefile`, `Jenkinsfile`, `.gitlab-ci.yml`, `docker-compose.yml`, `docker-compose.yaml`, `compose.yml` or `compose.yaml`; extension `.json`, `.toml`, `.yaml`, `.yml`, `.ini`, `.cfg`, `.conf` or `.lock`; or a name starting with `.`. Everything else is `code`.
- **Uncommitted changes.** `uncommitted` comes from `git status --porcelain=v1 -z --untracked-files=all`, including both paths of a rename, excluding artifact directories, sorted and deduplicated.
- **Test names.** `tests_added` lists up to 100 unique names in first-seen order. They come from additions in `git diff --no-color -U0 <base>` and from untracked files classified as tests. The patterns find Python `def test_…` and `async def test_…`, quoted `it(…)` and `test(…)` names, and PHP `public function test…` names.
- **Input validation.** An input path must be relative, have no `..` segment or symlink component, and identify a regular file in the repo. A rejected path is not used or replaced by another guess. `inputs.errors` lists `"<kind> <path> rejected: <reason>"` for each rejection.
- **Plans.** `inputs.plans` uses `--plan` arguments when supplied; otherwise it uses the distinct `Delivery-Plan:` trailer values in first-seen order, then changed Markdown files directly under `docs/plans/`, excluding deletions. Each record has `path`, `title` (first `# ` heading or null), `intro` and `tasks`. `intro` is the content under the first matching `## ` heading, case-insensitive: `Context`, `Kontekst`, `Goal`, `Cel`, `Overview`, `Summary`, `Background`, `Tło` or `Problem`. With no matching heading, use the text between the first `# ` and first `## `. Whitespace is collapsed and the intro is limited to 1200 characters at a word boundary with `…` if truncated. No intro means null. `tasks` holds headings matching `^### (Task \d+: .+)$` without the `### `.
- **Review.** `inputs.review` uses `--review PATH`, or null for `--review none`. With neither, it selects the newest by modification time directly under `docs/reviews/` matching `^\d{4}-\d{2}-\d{2}-<slug>(-\d+)?\.md$`, or null. `<slug>` is either the `/code-review:review` report slug (replace `/` and spaces with `-`, then lowercase) or the overview output slug described below. A record has `path`, `findings` and `checks` (the `- ` lines under `### Checks`).
- **QA.** `inputs.qa` uses `--qa PATH`, or null for `--qa none`. With neither, it uses the latest scoped commit with a `Delivery-QA:` trailer, then the newest changed `docs/testing/reports/*.md` by modification time, or null. A record has `path`, `summary` (the `- ` lines under `## Summary`) and `findings`.
- **Findings.** A finding begins at `^### \[(CRITICAL|HIGH|MEDIUM|LOW)\] ([A-Z]+-\d{3}): (.+)$` and ends at the next `### `, `## ` or `---` line. The record has `id`, `severity`, `title` and `status` (the text after the first `**Status:** ` in its block, or `open`).
- **Commits.** The helper reads `git log --reverse <base>..HEAD` for the short SHA, subject and `Delivery-Plan`, `Delivery-Task` and `Delivery-QA` trailers. `commits` shows up to the first 200, with the first plan trailer as `plan` and first task trailer as `task`; `commits_truncated` indicates more. Input discovery uses the trailers of all scoped commits.
- **Slug.** The current branch comes from `git branch --show-current`. Lowercase it, replace `/` and spaces with `-`, remove everything except ASCII `[a-z0-9-]`, collapse repeated hyphens, trim them at both ends and take the first 60 characters. Detached HEAD uses `detached-<7 characters of HEAD>`; an empty slug from a named branch uses `branch-<7 characters of HEAD>`.

Successful `scope` returns exit 0 and JSON with this shape (`base_source` is `range`, `origin/HEAD`, `main` or `master`):

```json
{
  "base": "<sha>", "base_short": "<7>", "base_source": "range",
  "range_note": null,
  "head": "<sha>", "head_short": "<7>", "branch": "feature/x", "slug": "feature-x",
  "date": "YYYY-MM-DD",
  "commits": [{"sha": "<7>", "subject": "...", "plan": "docs/plans/p.md", "task": "1"}],
  "commits_truncated": false,
  "files": [{"path": "src/a.py", "old_path": null, "status": "M", "added": 3, "deleted": 1, "area": "code"}],
  "excluded_artifacts": 2,
  "totals": {"files": 1, "added": 3, "deleted": 1},
  "areas": {
    "code": {"files": 1, "added": 3, "deleted": 1},
    "tests": {"files": 0, "added": 0, "deleted": 0},
    "docs": {"files": 0, "added": 0, "deleted": 0},
    "config": {"files": 0, "added": 0, "deleted": 0}
  },
  "uncommitted": ["src/a.py"],
  "tests_added": ["test_locks_after_max_attempts"],
  "mode": "short",
  "inputs": {"plans": [], "review": null, "qa": null, "errors": []}
}
```

### `paths [--repo DIR] --slug SLUG [--date YYYY-MM-DD]`

`SLUG` must match `^[a-z0-9][a-z0-9-]{0,59}$`; otherwise exit 2. The helper creates `docs/reviews/overviews/` and, only if missing, a `.gitignore` with these two lines:

```gitignore
# Created by /code-review:overview: change overviews stay local and are never committed.
*
```

It chooses the stem `<YYYY-MM-DD>-<slug>` and the names `<stem>-overview.html` and `<stem>-pr.md`. If either name exists, it uses `<YYYY-MM-DD>-<slug>-<n>` with the smallest available `n >= 2` for which neither exists. It checks both paths with `git check-ignore -q -- <path>`; if either is not ignored, exit 2 with `{"error": "docs/reviews/overviews/ is not ignored by git"}`. It never creates the artifact files. Exit 0 returns:

```json
{"dir": "docs/reviews/overviews", "html": "<relative HTML path>", "pr": "<relative PR path>", "html_abs": "<absolute HTML path>", "pr_abs": "<absolute PR path>", "template": "<absolute template.html path>", "example": "<absolute example.html path>"}
```

`template.html` and `example.html` are one directory above `scripts/`.

### `check [--repo DIR] --base SHA --mode short|full [--final] HTML PR`

The helper prints `problem: <description>` and `warning: <description>` lines. No problems means exit 0 and a final `check: ok` line. Problems mean exit 1. With `--final`, both paths must be regular files directly under the repository's `docs/reviews/overviews/`, ignored by Git and named as a matching pair from `paths`. Both paths are validated before either is read. If the check finds problems, it deletes both files and prints `deleted: <html> <pr>` with repository-relative paths. An invocation or read error prints `error: <description>` and exits 2.

- **HTML problems.** The HTML parser checks the mode, required IDs and their first-occurrence order, `h1`, `p.lead` and four `.fact` tiles in `#summary`, `p.answer` in each content section, `table.cmp` in `#what` for `full`, a rule card with a valid `data-status` and `p.rule-text` or `p.none` in `#rules`, and a `table.policy-matrix` or `p.none` in `#policies`. Every `figure` needs exactly one of the classes `diagram`, `mockup` or `shot` and a nonempty `figcaption`; `diagram` and `mockup` contain an `<svg>`, `shot` an `img` with alt text. Every `.term` needs exactly one nonempty `.def` child, every `.def` must sit directly inside a `.term`, and an element with `id="glossary"` is a problem. It rejects unfilled placeholders such as `{{TITLE}}`; literal `{{` in quoted code is allowed unless it forms a placeholder. No `script`, `link`, `iframe`, `object`, `embed` or `base`. Use only `data:` or `#` in `src`, `href` and `xlink:href` on `img`, `image`, `source` and `use`. No `@import` or `url(` with `http:`, `https:` or `//` in `<style>`. Within SVG, no `style` attributes; `fill`, `stroke`, `stop-color` and `color` may only be `none`, `currentColor`, `url(#…)` or `var(--…)`.
- **HTML verdict problems.** In `#rules`, each card needs a valid `data-verdict`, an element of class `evidence` and a nonempty `span.rule-id`. Violated cards need a valid `data-origin`. Only cards with a valid verdict and status count when checking the order by verdict, then status. In `#summary`, `.callout.bad` must appear if and only if a card is violated. In `#risks`, each violated card needs an `article.risk` with an element of both classes `chip` and `bad`. Each at-risk card needs an `article.risk` of any level. In both cases the risk's text must contain the rule ID as a whole word.
- **PR problems.** The helper checks the PR section rules and rejects the same unfilled placeholder syntax as in HTML. It skips inline code and fenced code when checking for HTML.
  In `## What must stay true`, every line starting with `- ` outside code fences must start with `- **<Verdict> · <Status>:** `, followed by a non-whitespace character. Use the labels in [PR section](#pr-section). In `print_check`, the counts per verdict must match between the HTML cards and the PR bullets. If they differ, a `PR What must stay true …` problem names both counts.
- **Credential problems.** It gets candidates from added lines of `git diff --no-color --no-ext-diff -U0 <base>` and untracked text files from `git ls-files -z --others --exclude-standard`, excluding binaries, files over 5 MiB, and the HTML and PR under check. It looks for the token formats below, quoted values of at least eight characters assigned with `:` or `=` to a credential-like name, unquoted values of at least eight characters in `.env` or YAML assignments, and URL passwords. Credential names are case-insensitive: `password`, `passwd`, `pwd`, `secret`, `token`, `api_key`, `api-key`, `apikey`, `access_key`, `private_key`, `client_secret`, `credential`.

  ```text
  ghp_[A-Za-z0-9]{36}
  gh[ousr]_[A-Za-z0-9]{36}
  github_pat_[A-Za-z0-9_]{22,}
  sk-[A-Za-z0-9_-]{20,}
  AKIA[0-9A-Z]{16}
  xox[abprs]-[A-Za-z0-9-]{10,}
  AIza[0-9A-Za-z_-]{35}
  eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}
  ```

  The unquoted-assignment pattern is `^\s*[\w.-]*(<credential name>)[\w.-]*\s*[:=]\s*([^\s"'#]{8,})\s*$`, and the URL-password pattern is `[a-z][a-z0-9+.-]*://[^/\s:@]+:([^@\s/]{4,})@`. Ignore candidates starting with `$`, `<`, `{` or `%`, or containing `REDACTED`. Deduplicate by value, using the first source path. Each candidate found literally in an artifact produces `problem: secret from <source path> appears in <file>: <first 4 characters>…[REDACTED]`. A file containing `PRIVATE KEY-----` is also a problem. The helper never prints a full secret value.
- **Warnings.** In `p`, `li`, `dd` or `td`, a sentence longer than 30 words yields `warning: long sentence in #<section>: "<first 8 words>…"`. It also warns about `p.answer` with more than two sentences, `p.lead` over 60 words, `p.rule-text` over 25 words or a `.def` over 20 words. It measures text outside `code`, `pre`, `details`, `svg`, `style`, `.def` and `#sources`, splitting sentences on `[.!?]` followed by whitespace, and words on whitespace. Warnings do not change the exit code.

Use a fresh `check` result after edits. It can reject malformed artifacts and detect known credential patterns, but it does not validate factual claims, catch all secrets or establish visual readability.

### `text HTML`

Prints the outline for the outside reader. It omits `style` and `svg` contents and replaces each `figure.diagram`, `figure.mockup` and `figure.shot` with `[diagram]`, `[mockup]` or `[screenshot]` followed by its figcaption text. Headings `h1`, `h2` and `h3` become `# `, `## ` and `### `; list items become `- `; table cells are separated by ` | `; definition pairs become `<dt>: <dd>`; an inline term becomes `<term> [<definition>]`, so the reader sees each definition where a person would hover. A `<details>` summary begins `▸ ` and is followed by the contents. Whitespace is collapsed and paragraphs are separated by blank lines. Exit 0 on success; `error: …` and exit 2 on read error.

### `serve [--repo DIR] [--ttl SECONDS]`

The helper serves only the selected Git repository's existing `docs/reviews/overviews/` directory. No part of that path below the repository root may be a symlink. The TTL defaults to 600 seconds and must be 1–3600. The helper binds `ThreadingHTTPServer` to `127.0.0.1:0` with no request logs and a 404 instead of directory listings. It forks a child that starts a session, redirects descriptors 0, 1 and 2 to `/dev/null`, signals readiness with one byte and serves until the TTL expires. The parent waits for that byte, prints `{"url": "http://127.0.0.1:<port>/", "pid": <child pid>, "browser_output": {"dir": ".playwright-mcp", "ignored": <bool>}}` and exits 0. If the server cannot start, including on systems without `os.fork`, it prints `{"error": "..."}` and exits 2.

Requests must send exactly one `Host` header set to `127.0.0.1:<port>` or `localhost:<port>`, using the actual preview port. Other requests receive a 404 before the server looks up an artifact.

Before it starts the server, the helper keeps Playwright MCP's output out of git. Playwright MCP saves screenshots and page snapshots in `.playwright-mcp/` of its working directory. When git does not already ignore that directory, the helper creates it if needed and writes a `.gitignore` with `*` into it, as `paths` does for `docs/reviews/overviews/`. Files git already tracks there stay tracked. It never writes into a `.playwright-mcp/` that already has a `.gitignore` or is a symlink. `browser_output.ignored` reports whether git ignores files written there.

## The outside reader

Use the Claude Code Task tool with `subagent_type: "code-review:overview-reader"` in the foreground. In OMP, call `task` with `agent: "code-review:overview-reader"` and use its result before you continue to rendering. Dispatch a fresh reader. Send only this prompt, without the diff, plan, report contents, or your interpretation of the change:

```text
Task title: <title>
Feature description: <description, at most 1200 characters>
--- artifact text ---
<overview.py text output>
--- end of artifact text ---
```

Use `inputs.plans[0].title` for the title if available. Otherwise use the first user description line after removing the range word and lines starting with `Plan:`, `Review report:`, `QA report:`, `QA:`, `Verification:` or `Review fixes:`. If there is no such title, use the branch name. For the feature description, use `inputs.plans[0].intro`, otherwise the remainder of the user description, otherwise the first scoped commit subject. Limit it to 1200 characters. Use the outline from `text '<html>'` without silently dropping sections. The reader reads no files and runs no tools. Expect this exact response format:

```text
## Retelling
<3–5 sentences: what changes and why, in your own words>
## Rules
- <rule in your own words> — <new|changed|weakened|removed|kept>; <violated|at risk|unverified|holds>
## Settings
- <setting = value> — <what it does to which rule>
## Unclear
- "<exact quote, at most 20 words>" — <unknown term | ambiguous | contradicts <quote> | missing step>
## Verdict
Reader verdict: clear | unclear (<n>)
```

If there are no unclear passages, `## Unclear` has only `- none`, and the verdict is `clear`. Otherwise the verdict is `unclear (<n>)`, where `<n>` counts its bullets. The reader gives advisory feedback on comprehensibility; it has no independent way to check facts. Compare its `Retelling`, `Rules` and `Settings` with the scope, diff and reports. Also compare the reader's rule verdicts with the cards. A discrepancy means the passage needs rewriting. For each bullet in `Unclear`, rewrite the passage or mark the term with an inline definition. Make one round of reader-driven edits, then run `check` again; do not send the edited file back for another reading.

If the outline cannot be read, the subagent tool is unavailable (for example, the command is itself running in a subagent), or the agent errors, use `Reader: not run (<reason>)`. If the agent replies with no `## Verdict` block, make one retry of the original request, adding exactly `Your reply had no ## Verdict section. Answer in the exact format.` If the retry still has no verdict, use `Reader: not run (no verdict)`.

## Render check

Only open the generated HTML after a successful `check`. Use the browser's layout values, screenshots and console errors to judge rendering. These observations cover the chosen viewport and themes, not other viewports or the project's behavior.

**Claude Code:** Run `serve` from the repository root and use the returned `url`. Leave `filename` unset in `browser_take_screenshot`: Playwright MCP then saves into `.playwright-mcp/`, which `serve` keeps out of git, and refuses paths outside the repository. If `browser_output.ignored` is `false`, say in the report that the render check's files in `.playwright-mcp/` are not ignored by git. Call `browser_resize(width: 1280, height: 800)` and `browser_navigate(url: <url><html filename>)`. Call `browser_emulate_media(colorScheme: "light")`, `browser_evaluate(function: LAYOUT_CHECK)` and `browser_take_screenshot()`. Repeat with `browser_emulate_media(colorScheme: "dark")`, then take a screenshot of each `figure` using `browser_take_screenshot(target: <selector>)` with a distinct selector for each, such as `#what figure`. Call `browser_console_messages(level: "error")`. At the end, reset `browser_emulate_media(colorScheme: null)` if available. The server stops on its own after the TTL.

**OMP:** Use a JavaScript cell in `eval`. Open `const tab = await browser.open({ name: "overview", url: "file://" + encodeURI("<html_abs>"), app: "own", viewport: { width: 1280, height: 800 } })`, inserting `paths.html_abs` as string data. Run `await tab.emulate({ colorScheme: "light" })`, `await tab.evaluate(LAYOUT_CHECK)` and `await tab.screenshot()`. Repeat with `await tab.emulate({ colorScheme: "dark" })`, then capture each `figure` using `await tab.screenshot({ selector: <selector> })` with a distinct selector for each, such as `"#what figure"`. Inspect `(await tab.errors()).entries`. Use `await tab.close()` when done.

Use the following function as `LAYOUT_CHECK`:

```js
() => {
  window.scrollTo(0, 0);
  const labels = [];
  document.querySelectorAll("svg").forEach((s, i) => {
    const shapes = [...s.querySelectorAll("rect, polygon")].filter(r => !r.classList.contains("group") && !r.classList.contains("lane")).map(r => r.getBBox());
    s.querySelectorAll("text").forEach(t => {
      const b = t.getBBox(), cx = b.x + 2, cy = b.y + b.height / 2;
      const box = shapes.filter(r => cx >= r.x && cx <= r.x + r.width && cy >= r.y && cy <= r.y + r.height)
                        .sort((a, c) => a.width * a.height - c.width * c.height)[0];
      if (box && (b.x + b.width > box.x + box.width - 4 || b.x < box.x + 2)) labels.push(`figure ${i + 1}: ${t.textContent}`);
    });
  });
  const summary = document.getElementById("summary");
  return {
    labels,
    summaryFits: !!summary && summary.getBoundingClientRect().bottom <= window.innerHeight,
    horizontalOverflow: document.documentElement.scrollWidth > window.innerWidth,
  };
}
```

Look for labels crossing an edge, illegible text and elements that disappear in either theme. Fix every issue found, including console errors, labels returned by `LAYOUT_CHECK`, `summaryFits: false` and `horizontalOverflow: true`, using Edit on the artifacts only. Run `check` again with the same rules as before. Reload the same page and repeat the render check once. If `check` rejects the artifacts after correction, use the command's failure result rather than reporting them as created.

- `Render: checked (light and dark)` if both themes were checked and no issue remains.
- `Render: partially checked (<reason>)` if anything remains or could not be checked. For example, use `Render: partially checked (light only: no color-scheme emulation)` when only light can be checked because the browser lacks color-scheme emulation.
- `Render: not checked (<reason>)` if the browser or server was unavailable or navigation failed.

An unavailable browser never stops the command. Do not say that an unchecked theme passed.
