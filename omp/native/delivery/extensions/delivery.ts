/**
 * Delivery extension: plan mode → delivery.
 *
 * - Plan mode in a git repository: appends the delivery task format to OMP's plan-mode instructions, the `plan-mode-context` message OMP adds to the model's context on every plan-mode turn, `--plan-yolo` sessions included.
 * - Plan mode triage picks a task plan or a debug plan. `propose` checks debug plans, and
 *   approving a valid one starts the Debug run of skill://delivery:debugging instead of delivery.
 * - `propose` (the tool, the command in `bash`, or a `write` of the slug to `xd://propose`): rejects a plan whose `### Task` blocks the router cannot route.
 * - Plan approval (the interactive "Plan approved." prompt): when the plan has `### Task`
 *   headings, adds a message that hands it to the Delivery run of skill://delivery:orchestration.
 * - Plan approval that cannot start delivery (missing plan file, failed check, no valid task) warns instead of staying silent.
 */
import { existsSync } from "node:fs";
import * as path from "node:path";
import type { ContextEvent, ExtensionAPI, ExtensionContext } from "@oh-my-pi/pi-coding-agent";
import { resolveLocalUrlToPath } from "@oh-my-pi/pi-coding-agent/internal-urls/local-protocol";
import { normalizePlanTitle, planFileUrlForSlug } from "@oh-my-pi/pi-coding-agent/plan-mode/approved-plan";

const ROUTER = path.join(import.meta.dir, "..", "scripts", "route_task.py");
type PlanCheck = { tasks: number; problems: string[]; no_files: string[]; debug: boolean };
// The first line and the plan tag of OMP's plan approval prompt (pi-coding-agent's
// src/prompts/system/plan-mode-approved.md), inlined because the compiled omp binary serves
// extensions only the code modules of @oh-my-pi/*. tests/delivery.test.ts builds its
// prompts from that file, so a change to it fails those tests.
const APPROVED_PLAN_PREFIX = "Plan approved.";
const PLAN_TAG_START = '<plan path="';
const PLAN_TAG_END = '">';
// customType of the message that carries OMP's plan-mode instructions. OMP adds it to the model's context on every
// plan-mode turn, also in a `--plan-yolo` session, which records no `mode_change` entry. Inlined because OMP 19.0.x
// exports no constant for it; tests/delivery.test.ts builds its messages from OMP's PLAN_MODE_CONTEXT_MESSAGE_TYPE,
// so a rename fails those tests.
const PLAN_MODE_CONTEXT = "plan-mode-context";

const PLAN_FORMAT = `# Delivery plans

This session has the delivery plugin. An approved plan that changes files in this git repository is delivered task by task: each \`### Task\` goes to the developer agent that owns its files and is reviewed and committed on its own; then the plan's \`## Verification\` runs, QA tests the change when it is testable, and a full code review closes the delivery. Write such a plan's Approach as numbered tasks in exactly this shape:

### Task 1: <short title>
**Commit:** <conventional commit subject>

**Files:**
- Create: \`path/to/new_module.py\`
- Modify: \`path/to/existing.py\`
- Test: \`tests/test_new_module.py\`
- Delete: \`path/to/obsolete.py\`

<concrete steps; when behavior changes, the failing test comes first>

Rules:
- Every file change belongs to a task. Text outside tasks is context; nobody implements it.
- Number tasks 1, 2, 3… in execution order, each number once; producers before consumers.
- One stack per task: Python, React/TypeScript frontend, PHP, or everything else (docs, CI, configuration). A change that spans backend and frontend is two or more tasks.
- List every file the task creates, modifies, tests or deletes: repository-relative, in backticks. The file list picks the implementing agent.
- Each task stands alone: its agent implements only that task. Name the functions, types and signatures that later tasks rely on.
- Inside a task use no \`##\` or \`###\` headings outside fenced code blocks; the next one ends the task.
- Submitting the slug to \`propose\` checks these rules and lists every violation.
- A plan that changes no files and is not a debug plan (research, an answer) has no \`### Task\` headings and runs without delivery.

# Planning or debugging

Before you plan, decide which plan the request needs, from a short read-only look: the error, the code it points to and the recent changes to that code.

- When the request says which plan to write (a debug plan or a task plan), write that plan; the rules below apply when it does not.
- Write a debug plan when the request reports existing behavior that is wrong (an error, a crash, a failing test or CI job, wrong output, a regression or a slowdown) and the code you read does not confirm the cause, or when it asks only for an analysis of such a problem. Plan mode is read-only, so do not plan a fix for a cause that nothing has confirmed. Approving a debug plan starts Delivery's debug run: it gathers evidence, reproduces the problem, tests the hypotheses one at a time, writes a report in \`docs/debugging/\` and asks before it fixes anything.
- Write a task plan for new or changed behavior, and for a defect whose cause the code you read confirms; its fix task starts with a failing regression test.
- When the request names a debug report in \`docs/debugging/\` whose \`**Outcome:**\` is \`needs-plan\`, write a task plan for the change its \`## Handoff\` section describes. Treat the report's Evidence and Root cause as established; do not investigate them again.

A debug plan has no \`### Task\` headings and exactly this shape:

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

Use \`**Scope:** analysis\` when the request asks only for a diagnosis. After the diagnosis the debug run asks whether to fix the problem, end with the analysis or plan a broader change.`;

async function gitRoot(pi: ExtensionAPI, cwd: string): Promise<string | undefined> {
	try {
		const { code, stdout } = await pi.exec("git", ["-C", cwd, "rev-parse", "--show-toplevel"], { timeout: 5_000 });
		return code === 0 ? stdout.trim() || undefined : undefined;
	} catch {
		return undefined;
	}
}

async function checkPlan(pi: ExtensionAPI, root: string, file: string): Promise<PlanCheck> {
	const { code, stdout, stderr } = await pi.exec("python3", [ROUTER, "check", root, file], { timeout: 10_000 });
	if (code !== 0) throw new Error(`${ROUTER}: ${stderr.trim() || `exit code ${code}`}`);
	return JSON.parse(stdout);
}

function localPath(url: string, ctx: ExtensionContext): string | undefined {
	try {
		return resolveLocalUrlToPath(url, {
			getArtifactsDir: ctx.localProtocolOptions?.getArtifactsDir ?? (() => ctx.sessionManager.getArtifactsDir()),
			getSessionId: ctx.localProtocolOptions?.getSessionId ?? (() => ctx.sessionManager.getSessionId()),
		});
	} catch {
		return undefined;
	}
}

function proposedPlanUrl(title: string): string | undefined {
	try {
		const { title: normalized } = normalizePlanTitle(title);
		return planFileUrlForSlug(normalized.replace(/-plan$/i, "") || normalized);
	} catch {
		return undefined;
	}
}

function approvedPlanPath(prompt: string): string | undefined {
	if (!prompt.startsWith(APPROVED_PLAN_PREFIX)) return undefined;
	const tagStart = prompt.indexOf(PLAN_TAG_START);
	if (tagStart < 0) return undefined;
	const tagEnd = prompt.indexOf("\n", tagStart);
	const tag = prompt.slice(tagStart, tagEnd < 0 ? undefined : tagEnd);
	return tag.endsWith(PLAN_TAG_END) ? tag.slice(PLAN_TAG_START.length, -PLAN_TAG_END.length) : undefined;
}

/**
 * `command` split into simple commands at unquoted `;`, `&`, `|`, `(`, `)` and newlines, each a list of its words
 * without quotes. `null` stands for a word the shell would expand: one with `$` or a backquote outside single quotes.
 */
function shellCommands(command: string): (string | null)[][] {
	const commands: (string | null)[][] = [];
	let words: (string | null)[] = [];
	let word: string | undefined;
	let expands = false;
	let quote: "'" | '"' | undefined;
	const endWord = () => {
		if (word !== undefined) words.push(expands ? null : word);
		word = undefined;
		expands = false;
	};
	for (let i = 0; i < command.length; i++) {
		const char = command[i];
		if (quote === "'") {
			if (char === "'") quote = undefined;
			else word = (word ?? "") + char;
		} else if (char === "\\") {
			const next = command[i + 1];
			// Inside double quotes a backslash escapes only these characters; before any other it stays.
			if (quote === '"' && (next === undefined || !'$`"\\\n'.includes(next))) word = (word ?? "") + char;
			else {
				i++;
				if (next !== undefined && next !== "\n") word = (word ?? "") + next;
			}
		} else if (char === "$" || char === "`") {
			expands = true;
			word = (word ?? "") + char;
		} else if (quote === '"') {
			if (char === '"') quote = undefined;
			else word = (word ?? "") + char;
		} else if (char === "'" || char === '"') {
			quote = char;
			word ??= "";
		} else if (" \t;&|()\n".includes(char)) {
			endWord();
			if (char !== " " && char !== "\t" && words.length > 0) {
				commands.push(words);
				words = [];
			}
		} else {
			word = (word ?? "") + char;
		}
	}
	endWord();
	if (words.length > 0) commands.push(words);
	return commands;
}

type ContextMessage = ContextEvent["messages"][number];

/** True for OMP's plan approval prompt: the user prompt of a run after approval, or the synthetic developer message of an interactive approval. */
function isPlanApproval(message: ContextMessage): boolean {
	if (message.role !== "user" && message.role !== "developer") return false;
	const { content } = message;
	const text = typeof content === "string" ? content : content.find(part => part.type === "text")?.text;
	return text?.startsWith(APPROVED_PLAN_PREFIX) ?? false;
}

/**
 * `messages` with `text` appended to each of OMP's plan-mode instruction messages that no plan approval follows;
 * undefined when they hold none. OMP before 19.2.0 keeps the instructions of an approved plan in the context.
 */
function withPlanModeText(messages: ContextMessage[], text: string): ContextMessage[] | undefined {
	const approval = messages.findLastIndex(isPlanApproval);
	let found = false;
	const result = messages.map((message, index) => {
		if (index < approval || message.role !== "custom" || message.customType !== PLAN_MODE_CONTEXT) return message;
		found = true;
		const { content } = message;
		return { ...message, content: typeof content === "string" ? `${content}\n\n${text}` : [...content, { type: "text" as const, text }] };
	});
	return found ? result : undefined;
}

/** True when a `write` path names OMP's `xd://propose` device, also inside the hashline `[path#TAG]` header OMP's `write` unwraps. */
function isProposeDevice(path: string): boolean {
	const target = /^\[(.+?)(?:#[0-9A-Fa-f]{4})?\]$/.exec(path.trimEnd())?.[1] ?? path;
	return /^xd:\/\/propose$/i.test(target.trim());
}

/**
 * The title a tool call submits to OMP's `propose`: a direct `propose` call's `title`, the trimmed content of a `write`
 * to `xd://propose`, or the argument of `propose <slug>` (or `--title <slug>`) in a `bash` command. `null` when the call
 * proposes in a form this cannot read (a `write` without text content; in `bash`: twice, other arguments, a slug the
 * shell would expand, input from JSON, a file or stdin); `undefined` when it does not propose.
 */
function proposedTitle(toolName: string, input: unknown): string | null | undefined {
	const fields = (typeof input === "object" && input !== null ? input : {}) as Record<string, unknown>;
	if (toolName === "propose") return typeof fields.title === "string" ? fields.title : null;
	if (toolName === "write") {
		const path = fields.path ?? fields.file_path;
		if (typeof path !== "string" || !isProposeDevice(path)) return undefined;
		return typeof fields.content === "string" ? fields.content.trim() : null;
	}
	if (toolName !== "bash" || typeof fields.command !== "string") return undefined;
	const proposals = shellCommands(fields.command).filter(words => words[0] === "propose");
	if (proposals.length === 0) return undefined;
	const args = proposals.length === 1 ? proposals[0].slice(1) : [];
	const [first, second] = args;
	if (args.length === 1 && first != null && !/^[-@]/.test(first)) return first;
	if (args.length === 1 && first?.startsWith("--title=")) return first.slice("--title=".length);
	if (args.length === 2 && first === "--title" && second != null) return second;
	return null;
}

export default function deliveryExtension(pi: ExtensionAPI): void {
	pi.on("before_agent_start", async (event, ctx) => {
		const url = approvedPlanPath(event.prompt);
		if (!url) return undefined;
		const root = await gitRoot(pi, ctx.cwd);
		if (!root) {
			ctx.ui.notify("Delivery skipped: not a git repository. The plan runs without delivery.", "warning");
			return undefined;
		}
		const file = url.startsWith("local:") ? localPath(url, ctx) : path.resolve(ctx.cwd, url);
		if (!file || !existsSync(file)) {
			ctx.ui.notify(`Delivery skipped: plan file not found for ${url}. The plan runs without delivery.`, "warning");
			return undefined;
		}
		let tasks: number;
		let problems: string[];
		let debug: boolean;
		try {
			({ tasks, problems, debug } = await checkPlan(pi, root, file));
		} catch (error) {
			ctx.ui.notify(`Delivery skipped: plan check failed for ${url}: ${String(error)}. The plan runs without delivery.`, "warning");
			return undefined;
		}
		if (tasks === 0 && debug) {
			if (problems.length > 0) {
				ctx.ui.notify(`Delivery skipped: ${url} is a debug plan with errors: ${problems.join(" ")} The plan runs without the debug run.`, "warning");
				return undefined;
			}
			ctx.ui.notify("Delivery: debug plan — starting the debug run.", "info");
			return {
				message: {
					customType: "delivery-debug-run",
					content: [
						"<critical>",
						"This approved plan is a debug plan: Delivery starts its debug run. This replaces the instruction above to execute the plan step by step yourself. Do not change project files yourself: the run reproduces the problem, tests the hypotheses and asks before any fix.",
						"",
						"`read skill://delivery:debugging` and run its **Debug run** section with:",
						`- DEBUG_SOURCE: ${url}`,
						`- PLAN_FILE: ${file}`,
						"</critical>",
					].join("\n"),
					display: true,
					attribution: "agent",
				},
			};
		}
		if (tasks === 0) {
			if (problems.length > 0)
				ctx.ui.notify(`Delivery skipped: ${url} has no valid task heading. ${problems.join(" ")} The plan runs without delivery.`, "warning");
			return undefined;
		}
		ctx.ui.notify(`Delivery: ${tasks} task(s) — starting the delivery run.`, "info");
		return {
			message: {
				customType: "delivery-run",
				content: [
					"<critical>",
					`Delivery takes over this approved plan: it has ${tasks} task(s) under \`### Task\` headings. This replaces the instruction above to execute the plan step by step yourself. Implementing this plan means running the delivery: each task goes to the developer agent that owns its files, is reviewed and committed; then the plan's Verification, QA when the change is testable, and the full code review run. Do not edit project files yourself.`,
					"",
					"`read skill://delivery:orchestration` and run its **Delivery run** section with:",
					`- PLAN_SOURCE: ${url}`,
					`- PLAN_FILE: ${file}`,
					"</critical>",
				].join("\n"),
				display: true,
				attribution: "agent",
			},
		};
	});

	// Triage and the task format ride on OMP's plan-mode instructions, including in `--plan-yolo` sessions.
	pi.on("context", async (event, ctx) => {
		const messages = withPlanModeText(event.messages, PLAN_FORMAT);
		if (!messages || !(await gitRoot(pi, ctx.cwd))) return undefined;
		return { messages };
	});

	pi.on("tool_call", async (event, ctx) => {
		const title = proposedTitle(event.toolName, event.input);
		if (title === undefined) return undefined;
		if (title === null)
			return {
				block: true,
				reason: "Delivery checks the plan before approval: run `propose <slug>` as a command of its own, with the slug as its only argument.",
			};
		const url = proposedPlanUrl(title);
		const file = url ? localPath(url, ctx) : undefined;
		if (!url) return undefined;
		if (!file || !existsSync(file)) {
			ctx.ui.notify(`Delivery plan check skipped: plan file not found for ${url}.`, "warning");
			return undefined;
		}
		const root = await gitRoot(pi, ctx.cwd);
		if (!root) return undefined;
		let result: PlanCheck;
		try {
			result = await checkPlan(pi, root, file);
		} catch (error) {
			ctx.ui.notify(`Delivery plan check skipped: router failed for ${url}: ${String(error)}`, "warning");
			return undefined;
		}
		const violations = [...result.problems, ...result.no_files];
		if (violations.length === 0) return undefined;
		return {
			block: true,
			reason: [
				result.debug ? `Delivery debug plan check failed for ${url}:` : `Delivery plan check failed for ${url}:`,
				...violations.map(problem => `- ${problem}`),
				result.debug
					? "Fix these sections in the plan file, then submit the slug to `propose` again."
					: "Fix these tasks in the plan file, then submit the slug to `propose` again.",
			].join("\n"),
		};
	});
}
