/**
 * Plan review extension: a second model reviews every plan before it reaches the approval dialog.
 *
 * - Plan mode: appends the review procedure to OMP's plan-mode instructions, including in `--plan-yolo` sessions.
 * - `plan_review <slug>` (a tool OMP runs as a `bash` command while tool commands are on): runs a headless `omp -p` on the `advisor` model role
 *   with read-only tools over the plan file, and returns its findings to the agent.
 * - While the reviewer runs, the tool reports its round and elapsed time every PROGRESS_INTERVAL_MS.
 * - `propose` (the tool, the command in `bash`, or a `write` to `xd://propose`): blocked until a review found no
 *   blockers in the current plan text, its run was aborted with OMP's
 *   user-interrupt reason (Esc, leaving plan mode, an RPC or ACP
 *   cancel, or an extension's ctx.abort()), or MAX_ROUNDS reviewer runs of the plan file were used;
 *   a run that fails or times out counts as one of them.
 * - Open findings: the approval dialog shows `## Open review findings` at the end of the plan. A review without
 *   blockers writes its concerns there. A last round with blockers writes its blockers and concerns; a last round
 *   that could not run writes an `[unreviewed]` item.
 *   Every review attempt first removes that section; the recorded hash covers the file with the new section. Only a
 *   plan file whose real path lies in the session's `local://` directory is written, and never one edited while the
 *   reviewer ran.
 * - Records: with `[plan-review] records = true` in the av configuration (off by default; a contributor's tool for
 *   Plan Review's eval and cost measurement), every plan_review call, whatever its result, saves one JSON record in the
 *   session's artifacts directory (`plan-review/<start>-<id>.json`): the plan text sent to the reviewer, its raw
 *   answer, findings, outcome and token usage. A record that cannot be saved only warns; it never changes the result
 *   or the gate.
 */
import { createHash, randomUUID } from "node:crypto";
import { constants, readFileSync, realpathSync } from "node:fs";
import { access, mkdir, open, rename, rm, stat } from "node:fs/promises";
import { dirname, join, sep } from "node:path";
import type { ContextEvent, ExtensionAPI, ExtensionContext } from "@oh-my-pi/pi-coding-agent";
import type { ExecResult } from "@oh-my-pi/pi-coding-agent/exec/exec";
import { type LocalProtocolOptions, resolveLocalRoot } from "@oh-my-pi/pi-coding-agent/internal-urls/local-protocol";
import { resolveApprovedPlan } from "@oh-my-pi/pi-coding-agent/plan-mode/approved-plan";
import { listPlanFiles, readPlanFile, resolvePlanFilePath } from "@oh-my-pi/pi-coding-agent/plan-mode/plan-files";
import { USER_INTERRUPT_LABEL } from "@oh-my-pi/pi-coding-agent/session/messages";

export const MAX_ROUNDS = 3;
/** Plan path OMP's plan mode starts with when none was chosen. */
const DEFAULT_PLAN_URL = "local://PLAN.md";
// OMP 19.0.x does not export PLAN_MODE_CONTEXT_MESSAGE_TYPE. The tests use the exported value from newer OMP.
const PLAN_MODE_CONTEXT = "plan-mode-context";
const OPEN_FINDINGS_HEADING = "## Open review findings";
const REVIEW_TIMEOUT_MS = 15 * 60_000;
const PROGRESS_INTERVAL_MS = 15_000;
const REVIEWER_ARGS = [
	"-p",
	"--no-session",
	"--no-extensions",
	"--no-skills",
	"--no-title",
	"--no-lsp",
	"--mode",
	"json",
	"--model",
	"@advisor",
	"--tools",
	"read,grep,glob",
];

type Severity = "blocker" | "concern" | "nit";
const SEVERITIES: Record<Severity, true> = { blocker: true, concern: true, nit: true };

type Finding = { severity: Severity; location: string; issue: string; fix: string };
type Review = { hash: string; outcome: "approve" | "approve-with-concerns" | "revise" | "unavailable" | "skipped"; rounds: number };

const RECORDS_DIR = "plan-review";
/** Reads `[plan-review] records` through the shared av_config loader, which is Python. */
const RECORDS_SETTING = join(import.meta.dir, "..", "scripts", "records_setting.py");
const RECORDS_SETTING_TIMEOUT_MS = 30_000;

type Outcome = Review["outcome"] | "cancelled" | "exhausted" | "error";
interface ReviewerUsage extends Record<string, unknown> {
	provider: string | null;
	model: string | null;
}
/** One plan_review call as saved in the session's artifacts directory; the field order is the file's. */
type ReviewRecord = {
	version: string | null;
	title: string;
	url: string | null;
	round: number | null;
	startedAt: string;
	endedAt: string;
	outcome: Outcome;
	reason: string | null;
	reviewer: string | null;
	plan: { text: string; sha256: string } | null;
	answer: string | null;
	findings: Finding[] | null;
	usage: ReviewerUsage[] | null;
	proposeSha256: string | null;
};

const PLAN_REVIEW_PROMPT = `# Plan review

This session has the plan-review plugin: a reviewer model checks every plan before it goes to approval. When the plan file is ready, run \`plan_review <slug>\` with the slug you will submit to \`propose\`. When a review reports a blocker, resolve every blocker and concern it reports in the plan file, or state in the plan why a finding does not apply, then run the review again. If a round cannot run, run \`plan_review <slug>\` again while rounds remain. A review without blockers approves the plan: if it reports concerns, the plugin lists them in a \`${OPEN_FINDINGS_HEADING}\` section at the end of the plan file, where the user decides on them in the approval dialog. Propose the plan without revising it for those concerns, and never write or edit that section yourself. \`propose\` is blocked until a review finds no blockers in the current plan text or ${MAX_ROUNDS} review rounds are used. The plugin lists the last round's open blockers and concerns in the same section, or marks that round \`[unreviewed]\` if it could not run. If the user cancels a running review (Esc), do not review that unchanged plan text again unless the user asks: run \`propose <slug>\` when the user wants the plan proposed, and that text goes to approval unreviewed. After any edit to the plan, review it again while rounds remain. Here \`propose\` means however your plan-mode instructions submit the slug for approval: the \`propose\` tool, a \`propose <slug>\` command, or a \`write\` of the slug to \`xd://propose\`; the plugin checks each of them.`;

const REVIEWER_PROMPT = `You review an implementation plan before a human approves it. The plan is quoted below; the repository is the current directory.

Check the plan against the repository with read, grep and glob: the files, symbols, commands and behaviour it relies on exist and work as it assumes. Look for wrong assumptions about the code, missing steps or files, steps in the wrong order, missing or unverifiable verification, risky or destructive steps without a safeguard, work beyond the plan's stated goal, and ambiguity that would stop an implementer.

Severity:
- blocker: executing the plan as written fails or causes damage.
- concern: a material gap or risk the author should fix before approval.
- nit: an optional improvement.

Report only findings you can tie to a plan section or a repository path. Do not rewrite the plan and do not edit files.

Answer with one JSON object and nothing else:
{"findings": [{"severity": "blocker" | "concern" | "nit", "location": "<plan section or repository path>", "issue": "<what is wrong>", "fix": "<what the plan should say instead>"}]}
An empty findings list approves the plan.`;

/** The branch's latest `mode_change` entry when it is plan mode. Interactive plan mode records one; `--plan-yolo` does not. */
function planModeChange(ctx: ExtensionContext): { data?: Record<string, unknown> } | undefined {
	const branch = ctx.sessionManager.getBranch();
	for (let i = branch.length - 1; i >= 0; i--) {
		const entry = branch[i];
		if (entry.type === "mode_change") return entry.mode === "plan" ? entry : undefined;
	}
	return undefined;
}

/**
 * `file` resolved through symlinks when it lies inside this session's `local://` directory, the only place the plugin
 * writes plan files (its review records go to the artifacts directory's `plan-review/`, see `saveRecord`): plan_review
 * is a read-tier tool, so it must not change repository files.
 */
function sessionFile(file: string, localProtocolOptions: LocalProtocolOptions): string | undefined {
	try {
		const root = realpathSync(resolveLocalRoot(localProtocolOptions));
		const real = realpathSync(file);
		return real.startsWith(`${root}${sep}`) ? real : undefined;
	} catch {
		return undefined;
	}
}

/** True when `file` still holds `text` at the same real path, so a write cannot follow a symlink swapped in meanwhile. */
async function stillHolds(file: string, text: string): Promise<boolean> {
	try {
		return realpathSync(file) === file && (await Bun.file(file).text()) === text;
	} catch {
		return false;
	}
}

/**
 * The plan `propose` takes for this title. It runs OMP's own lookup (the title's slug, the plan-mode plan path,
 * then the newest `*plan.md`), so a title that names no file cannot slip an unreviewed plan past the gate. `slug` is
 * the clean title that names the resolved file, for the agent's next call.
 */
async function resolvePlan(
	title: string,
	ctx: ExtensionContext,
): Promise<{ url: string; slug: string; content: string; writable: string | undefined } | undefined> {
	const localProtocolOptions = ctx.localProtocolOptions ?? {
		getArtifactsDir: () => ctx.sessionManager.getArtifactsDir(),
		getSessionId: () => ctx.sessionManager.getSessionId(),
	};
	const statePath = planModeChange(ctx)?.data?.planFilePath;
	try {
		const { planFilePath, planContent } = await resolveApprovedPlan({
			suppliedTitle: title,
			statePlanFilePath: typeof statePath === "string" ? statePath : DEFAULT_PLAN_URL,
			readPlan: url => readPlanFile(url, { localProtocolOptions, cwd: ctx.cwd }),
			listPlanFiles: () => listPlanFiles({ localProtocolOptions }),
		});
		const slug = planFilePath.replace(/^.*\//, "").replace(/\.md$/i, "").replace(/-plan$/i, "");
		const file = resolvePlanFilePath(planFilePath, { localProtocolOptions, cwd: ctx.cwd });
		return { url: planFilePath, slug, content: planContent, writable: sessionFile(file, localProtocolOptions) };
	} catch {
		return undefined;
	}
}

function asFinding(value: unknown): Finding | undefined {
	if (typeof value !== "object" || value === null) return undefined;
	const { severity, location, issue, fix } = value as Record<string, unknown>;
	if (typeof severity !== "string" || !Object.hasOwn(SEVERITIES, severity) || typeof issue !== "string" || !issue.trim())
		return undefined;
	return {
		severity: severity as Severity,
		location: typeof location === "string" ? location.trim() : "",
		issue: issue.trim(),
		fix: typeof fix === "string" ? fix.trim() : "",
	};
}

/** Findings from the reviewer's answer: a bare JSON object, a fenced one, or one embedded in prose. */
function parseFindings(output: string): Finding[] | undefined {
	const text = output.trim();
	const candidates = [text, text.match(/```(?:json)?\s*([\s\S]*?)```/)?.[1], text.slice(text.indexOf("{"), text.lastIndexOf("}") + 1)];
	for (const candidate of candidates) {
		if (!candidate) continue;
		let parsed: unknown;
		try {
			parsed = JSON.parse(candidate);
		} catch {
			continue;
		}
		const findings = (parsed as { findings?: unknown } | null)?.findings;
		if (!Array.isArray(findings)) continue;
		const valid = findings.map(asFinding);
		if (valid.every(finding => finding !== undefined)) return valid as Finding[];
	}
	return undefined;
}

type ReviewerMessage = { role?: string; provider?: string; model?: string; content?: { type?: string; text?: string }[]; usage?: unknown };

/**
 * The reviewer's stdout from `omp -p --mode json`: the model that answered and its final text, from the last
 * `agent_end` event, and the usage and model identity from every assistant `message_end`. The last loop may use
 * a different model, or a timed-out run may not emit `agent_end` at all.
 */
function reviewerOutput(stdout: string): { answer: { reviewer: string; text: string } | undefined; usage: ReviewerUsage[] | null } {
	let end: { messages?: ReviewerMessage[] } | undefined;
	let usage: ReviewerUsage[] | null = null;
	for (const line of stdout.split("\n")) {
		let event: { type?: string; message?: ReviewerMessage; messages?: ReviewerMessage[] } | null;
		try {
			event = JSON.parse(line);
		} catch {
			continue;
		}
		if (event?.type === "agent_end") end = event;
		else if (event?.type === "message_end" && event.message?.role === "assistant") {
			usage ??= [];
			const { usage: turnUsage, provider, model } = event.message;
			if (typeof turnUsage === "object" && turnUsage !== null && !Array.isArray(turnUsage)) {
				usage.push({ ...turnUsage, provider: provider ?? null, model: model ?? null });
			}
		}
	}
	const message = end?.messages?.findLast(entry => entry.role === "assistant");
	if (!message) return { answer: undefined, usage };
	const text = (message.content ?? []).flatMap(part => (part.type === "text" && part.text ? [part.text] : [])).join("\n");
	return { answer: { reviewer: `${message.provider}/${message.model}`, text }, usage };
}

function sha256(text: string): string {
	return createHash("sha256").update(text).digest("hex");
}

/** One finding as a list item; line breaks inside the reviewer's text are folded so the item stays one line. */
function formatFinding({ severity, location, issue, fix }: Finding): string {
	const item = `- [${severity}]${location ? ` ${location}:` : ""} ${issue}${fix ? ` Fix: ${fix}` : ""}`;
	return item.split(/[\r\n\u2028\u2029]/).map(line => line.trim()).filter(Boolean).join(" ");
}

/** Track the fence enclosing a line, using the same rules when removing and appending findings. */
function fenceAfterLine(line: string, fence: string | undefined): string | undefined {
	const marker = /^ {0,3}(`{3,}|~{3,})(.*)$/.exec(line.trimEnd());
	if (fence !== undefined) {
		return marker && marker[1][0] === fence[0] && marker[1].length >= fence.length && !marker[2].trim() ? undefined : fence;
	}
	return marker?.[1];
}

/**
 * The plan without its `## Open review findings` sections. A section runs from its heading to the next `#` or `##`
 * heading or the end of the file; lines inside fenced code blocks are content. Returns the input itself when it has
 * no such section, so an unchanged plan keeps its hash.
 */
function withoutOpenFindings(content: string): string {
	const kept: string[] = [];
	let fence: string | undefined;
	let inSection = false;
	let removed = false;
	for (const line of content.split("\n")) {
		fence = fenceAfterLine(line, fence);
		if (fence === undefined) {
			if (line.trimEnd() === OPEN_FINDINGS_HEADING) {
				inSection = true;
				removed = true;
				continue;
			} else if (inSection && /^#{1,2}\s/.test(line)) {
				inSection = false;
			}
		}
		if (!inSection) kept.push(line);
	}
	return removed ? `${kept.join("\n").trimEnd()}\n` : content;
}

type Annotation = { status: "written"; text: string } | { status: "changed" } | { status: "unlisted"; reason: string };

/**
 * Stage the section outside any open fence and recheck the plan before replacing it. An edit between the final
 * check and rename can still be lost. Never write through a swapped-in symlink.
 */
async function annotate(writable: string | undefined, body: string, block: string): Promise<Annotation> {
	if (!writable) return { status: "unlisted", reason: "the plugin writes open findings only into plan files stored in this session's local:// directory" };
	if (!(await stillHolds(writable, body))) return { status: "changed" };
	let fence: string | undefined;
	for (const line of body.split("\n")) fence = fenceAfterLine(line, fence);
	const closed = `${body.trimEnd()}${fence ? `\n${fence}` : ""}`;
	const text = `${closed}\n\n${OPEN_FINDINGS_HEADING}\n\n${block}\n`;
	const temp = join(dirname(writable), `.plan-review-${randomUUID()}.tmp`);
	let staged = false;
	try {
		// A rename alone would bypass the plan's write permissions.
		await access(writable, constants.W_OK);
		const { mode } = await stat(writable);
		const file = await open(temp, "wx", 0o600);
		staged = true;
		try {
			await file.writeFile(text);
			await file.chmod(mode & 0o777);
		} finally {
			await file.close();
		}
		if (!(await stillHolds(writable, body))) return { status: "changed" };
		await rename(temp, writable);
		staged = false;
		return { status: "written", text };
	} catch (error) {
		return { status: "unlisted", reason: `the plugin could not write them (${String(error)})` };
	} finally {
		if (staged) await rm(temp, { force: true }).catch(() => {});
	}
}

/** No hash when the plan changed. A failed write leaves the original body in place. */
function proposalHash(hash: string, annotation: Annotation | undefined): string {
	if (annotation?.status === "changed") return "";
	if (annotation?.status === "written") return sha256(annotation.text);
	return hash;
}

function textResult(text: string, details: Record<string, unknown>) {
	return { content: [{ type: "text" as const, text }], details };
}

/** Elapsed time as m:ss for the progress line. */
function formatElapsed(ms: number): string {
	const seconds = Math.floor(ms / 1000);
	return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

/** The plugin version from its package.json, for the review records; null when it cannot be read. */
function pluginVersion(): string | null {
	try {
		const { version } = JSON.parse(readFileSync(join(import.meta.dir, "..", "package.json"), "utf8")) as { version?: unknown };
		return typeof version === "string" ? version : null;
	} catch {
		return null;
	}
}

type RecordsSetting = { records: boolean; warning: string | null };

/**
 * `[plan-review] records` from the av configuration (docs/configuration.md), read by `records_setting.py`. Records stay
 * off without python3, since nothing else can read the setting; a setting that cannot be read otherwise warns.
 */
async function recordsSetting(pi: ExtensionAPI, cwd: string): Promise<RecordsSetting> {
	let result: ExecResult;
	try {
		result = await pi.exec("python3", ["-B", RECORDS_SETTING, "--cwd", cwd], { cwd, timeout: RECORDS_SETTING_TIMEOUT_MS });
	} catch {
		return { records: false, warning: null };
	}
	try {
		const setting = JSON.parse(result.stdout) as { records?: unknown; warning?: unknown };
		if (result.code === 0 && typeof setting.records === "boolean") {
			return { records: setting.records, warning: typeof setting.warning === "string" ? setting.warning : null };
		}
	} catch {
		// Reported below with the script's stderr.
	}
	return {
		records: false,
		warning: `Plan review could not read its [plan-review] records setting, so it saves no record of this call.\n${result.stderr.trim().slice(-500)}`,
	};
}

/** Save the record of one plan_review call in the session's artifacts directory, never the repository; a failure only warns. */
async function saveRecord(record: ReviewRecord, ctx: ExtensionContext): Promise<void> {
	try {
		const artifactsDir = ctx.sessionManager.getArtifactsDir();
		if (!artifactsDir) throw new Error("this session has no artifacts directory");
		const dir = join(artifactsDir, RECORDS_DIR);
		await mkdir(dir, { recursive: true });
		const name = `${record.startedAt.replaceAll(":", "-")}-${randomUUID().slice(0, 8)}.json`;
		await Bun.write(join(dir, name), `${JSON.stringify(record, null, 2)}\n`);
	} catch (error) {
		ctx.ui.notify(`Plan review could not save its record of this call; the review result stands.\n${String(error)}`, "warning");
	}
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

function isPlanApproval(message: ContextMessage): boolean {
	if (message.role !== "user" && message.role !== "developer") return false;
	const { content } = message;
	const text = typeof content === "string" ? content : content.find(part => part.type === "text")?.text;
	return text?.startsWith("Plan approved.") ?? false;
}

/** Older OMP versions keep a previous plan's instructions in the context after approval. */
function withPlanReview(messages: ContextMessage[]): ContextMessage[] | undefined {
	let result: ContextMessage[] | undefined;
	for (let i = messages.length - 1; i >= 0; i--) {
		const message = messages[i];
		if (isPlanApproval(message)) break;
		if (message.role !== "custom" || message.customType !== PLAN_MODE_CONTEXT) continue;
		const { content } = message;
		result ??= messages.slice();
		result[i] = {
			...message,
			content: typeof content === "string" ? `${content}\n\n${PLAN_REVIEW_PROMPT}` : [...content, { type: "text", text: PLAN_REVIEW_PROMPT }],
		};
	}
	return result;
}

/** `write` also accepts a hashline header `[path#TAG]` in place of the path. */
function isProposeDevice(path: string): boolean {
	const target = /^\[(.+?)(?:#[0-9A-Fa-f]{4})?\]$/.exec(path.trimEnd())?.[1] ?? path;
	return /^xd:\/\/propose$/i.test(target.trim());
}

/**
 * The title submitted by the `propose` tool, a `write` to `xd://propose`, or `propose <slug>` (or `--title <slug>`)
 * in a `bash` command. `null` for an unreadable proposal (missing text, multiple commands, shell expansion or
 * indirect input); `undefined` for other tool calls.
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

export default function planReviewExtension(pi: ExtensionAPI): void {
	const version = pluginVersion();
	/** Latest review per plan file path, for the current session: `local://` plan files belong to one session. */
	const reviews = new Map<string, Review>();
	// `/new`, `/resume`, a fork and a session reload keep this extension loaded; their plan files need fresh reviews.
	pi.on("session_switch", () => {
		reviews.clear();
	});

	// `--plan-yolo` sessions receive the plan-mode instructions but record no `mode_change` entry.
	pi.on("context", event => {
		const messages = withPlanReview(event.messages);
		return messages ? { messages } : undefined;
	});

	pi.registerTool({
		name: "plan_review",
		label: "Plan Review",
		description:
			"Review a plan-mode plan with the advisor-role model before proposing it. Pass the slug you will submit to `propose`; returns blockers, concerns and nits. Blockers or an unavailable reviewer require another round while rounds remain. Open concerns go to approval in the plan file.",
		parameters: pi.zod.object({
			title: pi.zod.string().describe("Plan slug, the same text you submit to `propose`"),
		}),
		approval: "read",
		async execute(_toolCallId, params, signal, onUpdate, ctx) {
			const started = Date.now();
			const record: ReviewRecord = {
				version,
				title: params.title,
				url: null,
				round: null,
				startedAt: new Date(started).toISOString(),
				endedAt: "",
				outcome: "error",
				reason: null,
				reviewer: null,
				plan: null,
				answer: null,
				findings: null,
				usage: null,
				proposeSha256: null,
			};
			try {
				const plan = await resolvePlan(params.title, ctx);
				if (!plan) throw new Error(`No plan file found for "${params.title}". Write the plan to local://<slug>-plan.md first.`);
				record.url = plan.url;
				const rounds = reviews.get(plan.url)?.rounds ?? 0;
				if (rounds >= MAX_ROUNDS) {
					record.outcome = "exhausted";
					return textResult(
						`All ${MAX_ROUNDS} plan review rounds for ${plan.url} are used. Run \`propose ${plan.slug}\`; the user decides on the plan without another review.`,
						{ url: plan.url, rounds },
					);
				}
				const round = rounds + 1;
				// Every review attempt replaces the section an earlier review wrote: the reviewer must not read stale findings,
				// and the plan must not go to approval with them. Only a plan file inside the session's local:// directory is written.
				const { writable } = plan;
				const body = writable ? withoutOpenFindings(plan.content) : plan.content;
				if (writable && body !== plan.content) await Bun.write(writable, body);
				const hash = sha256(body);
				record.round = round;
				record.plan = { text: body, sha256: hash };
				// Only a plugin-defined reason may reach the plan and Delivery, never raw reviewer output.
				const unavailable = async (reason: string, diagnostic = reason) => {
					record.outcome = "unavailable";
					record.reason = diagnostic;
					const details = { url: plan.url, round, outcome: "unavailable" };
					const status = `Plan review could not run (round ${round} of ${MAX_ROUNDS})`;
					if (round < MAX_ROUNDS) {
						reviews.set(plan.url, { hash, outcome: "unavailable", rounds: round });
						record.proposeSha256 = hash;
						ctx.ui.notify(`${status}; the plan needs another review round.\n${diagnostic}`, "warning");
						return textResult(`${status}. Run \`plan_review ${plan.slug}\` again: \`propose\` stays blocked.\n${reason}`, details);
					}
					const intro = `Plan Review could not run in its last round (${round} of ${MAX_ROUNDS}). Decide on the plan when you approve it.`;
					const item = `- [unreviewed] Plan: Plan Review could not run in round ${round} of ${MAX_ROUNDS}, so that round returned no usable review. Reason: ${reason}`;
					const annotation = await annotate(writable, body, `${intro}\n\n${item}`);
					const gateHash = proposalHash(hash, annotation);
					reviews.set(plan.url, { hash: gateHash, outcome: "unavailable", rounds: round });
					record.proposeSha256 = gateHash || null;
					ctx.ui.notify(`${status}; the last round returned no usable review.\n${diagnostic}`, "warning");
					const next = annotation.status === "written"
						? `The "${OPEN_FINDINGS_HEADING}" section in ${plan.url} marks the last round unreviewed. Run \`propose ${plan.slug}\`.`
						: `${plan.url} does not list the warning: ${annotation.status === "changed" ? "the plan changed while the review ran" : annotation.reason}. Tell the user that the last round returned no usable review, then run \`propose ${plan.slug}\`.`;
					return textResult(`${status}, the last round; the plan goes to approval unreviewed.\n${reason}\n\n${item}\n\n${next}`, details);
				};
				const skipped = () => {
					reviews.set(plan.url, { hash, outcome: "skipped", rounds });
					record.outcome = "skipped";
					record.proposeSha256 = hash;
					ctx.ui.notify(
						`Plan review skipped: the current text of ${plan.url} goes to approval unreviewed. Any edit to the plan needs a new review.`,
						"warning",
					);
					return new Error(
						`Plan review cancelled by the user. If the user asks to propose the plan, run \`propose ${plan.slug}\`; its current text goes to approval unreviewed.`,
					);
				};
				const cancelled = () => {
					if (signal?.reason === USER_INTERRUPT_LABEL) return skipped();
					record.outcome = "cancelled";
					return new Error("Plan review cancelled.");
				};

				const progress = () =>
					onUpdate?.(
						textResult(
							`Plan review round ${round}/${MAX_ROUNDS}: ${formatElapsed(Date.now() - started)} elapsed (stops at ${REVIEW_TIMEOUT_MS / 60_000}:00). Esc skips it.\nReviewing ${plan.url} with the advisor model role.`,
							{ url: plan.url, round },
						),
					);
				progress();
				const heartbeat = setInterval(progress, PROGRESS_INTERVAL_MS);

				let result: ExecResult;
				try {
					result = await pi.exec("omp", [...REVIEWER_ARGS, `${REVIEWER_PROMPT}\n\nPlan (${plan.url}):\n\n<plan>\n${body}\n</plan>`], {
						cwd: ctx.cwd,
						signal,
						timeout: REVIEW_TIMEOUT_MS,
					});
				} catch (error) {
					if (signal?.aborted) throw cancelled();
					return await unavailable("the reviewer process could not run.", `${String(error)}.`);
				} finally {
					clearInterval(heartbeat);
				}
				const { answer, usage } = reviewerOutput(result.stdout);
				record.usage = usage;
				if (answer) {
					record.reviewer = answer.reviewer;
					record.answer = answer.text;
				}
				if (signal?.aborted) throw cancelled();
				if (result.killed) return await unavailable(`the reviewer did not finish within ${REVIEW_TIMEOUT_MS / 60_000} minutes.`);
				if (result.code !== 0) {
					const exit = `the reviewer exited with code ${result.code}`;
					return await unavailable(`${exit}.`, `${exit}: ${result.stderr.trim().slice(-500)}`);
				}
				if (!answer) return await unavailable("the reviewer's output has no final answer.", `the reviewer's output has no final answer: ${result.stdout.trim().slice(-500)}`);
				const { reviewer, text } = answer;
				const findings = parseFindings(text);
				if (!findings) return await unavailable("the reviewer's answer is not the expected JSON.", `${reviewer}'s answer is not the expected JSON: ${text.trim().slice(0, 500)}`);
				record.findings = findings;

				const blocked = findings.some(finding => finding.severity === "blocker");
				const concerns = findings.filter(finding => finding.severity === "concern");
				const outcome = blocked ? "revise" : concerns.length > 0 ? "approve-with-concerns" : "approve";
				const lastRound = blocked && round >= MAX_ROUNDS;
				const open = lastRound ? findings.filter(finding => finding.severity !== "nit") : outcome === "approve-with-concerns" ? concerns : [];
				let annotation: Annotation | undefined;
				if (open.length > 0) {
					const by = `Plan Review (${reviewer}, round ${round} of ${MAX_ROUNDS})`;
					const intro = lastRound
						? `${by} still found blockers in its last round. These findings remain open: decide on them when you approve the plan. The plan-review plugin wrote this section; any later review of the plan replaces it.`
						: `${by} found no blockers. These concerns remain open and do not block approval: decide on them when you approve the plan. The plan-review plugin wrote this section; any later review of the plan replaces it.`;
					annotation = await annotate(writable, body, `${intro}\n\n${open.map(formatFinding).join("\n")}`);
				}
				const listed = annotation?.status === "written";
				const changed = annotation?.status === "changed";
				const unlisted = annotation?.status === "unlisted" ? annotation.reason : undefined;
				const gateHash = proposalHash(hash, annotation);
				reviews.set(plan.url, { hash: gateHash, outcome, rounds: round });
				record.outcome = outcome;
				record.proposeSha256 = gateHash || null;
				const status = { approve: "approved", "approve-with-concerns": "approved with open concerns", revise: "changes requested" }[outcome];
				const lines = [
					`Plan review of ${plan.url} by ${reviewer}, round ${round} of ${MAX_ROUNDS}: ${status}.`,
					...(findings.length > 0 ? ["", ...findings.map(formatFinding)] : []),
					"",
				];
				if (changed && round >= MAX_ROUNDS)
					lines.push(
						`${plan.url} changed while the review ran, so the plugin did not list the open findings in it, and all ${MAX_ROUNDS} review rounds are used. Tell the user about the findings above, then run \`propose ${plan.slug}\`; the user decides on them.`,
					);
				else if (changed)
					lines.push(
						`${plan.url} changed while the review ran, so the plugin did not list the open findings in it and this review does not cover its current text. Run \`plan_review ${plan.slug}\` again.`,
					);
				else if (outcome === "approve") lines.push(`Run \`propose ${plan.slug}\` to request approval.`);
				else if (outcome === "approve-with-concerns" && listed)
					lines.push(
						`The concerns are listed in the "${OPEN_FINDINGS_HEADING}" section at the end of ${plan.url}, where the user decides on them in the approval dialog. Do not revise the plan for them and do not edit that section: any edit to the plan needs a new review. Run \`propose ${plan.slug}\` to request approval.`,
					);
				else if (outcome === "approve-with-concerns")
					lines.push(
						`${plan.url} does not list these concerns: ${unlisted}. Tell the user about them, then run \`propose ${plan.slug}\` to request approval.`,
					);
				else if (lastRound && listed)
					lines.push(
						`All ${MAX_ROUNDS} review rounds are used. The blockers and concerns are listed in the "${OPEN_FINDINGS_HEADING}" section at the end of ${plan.url}. Run \`propose ${plan.slug}\`; the user decides on these findings.`,
					);
				else if (lastRound)
					lines.push(
						`All ${MAX_ROUNDS} review rounds are used. ${plan.url} does not list these findings: ${unlisted}. Tell the user about the blockers and concerns above, then run \`propose ${plan.slug}\`; the user decides on them.`,
					);
				else
					lines.push(
						`Resolve every blocker and concern in the plan file, or state in the plan why one does not apply. Then run \`plan_review ${plan.slug}\` again; \`propose\` stays blocked until a review finds no blockers in the current plan.`,
					);
				return textResult(lines.join("\n"), { url: plan.url, reviewer, round, outcome, findings });
			} catch (error) {
				if (record.outcome === "error") record.reason = error instanceof Error ? error.message : String(error);
				throw error;
			} finally {
				record.endedAt = new Date().toISOString();
				const setting = await recordsSetting(pi, ctx.cwd);
				if (setting.warning) ctx.ui.notify(setting.warning, "warning");
				if (setting.records) await saveRecord(record, ctx);
			}
		},
	});

	pi.on("tool_call", async (event, ctx) => {
		const title = proposedTitle(event.toolName, event.input);
		if (title === undefined) return undefined;
		if (title === null)
			return {
				block: true,
				reason: "Plan review checks the plan before approval: run `propose <slug>` as a command of its own, with the slug as its only argument.",
			};
		const plan = await resolvePlan(title, ctx);
		// OMP's own proposal handler reports a missing plan file.
		if (!plan) return undefined;
		const hash = sha256(plan.content);
		const review = reviews.get(plan.url);
		if (review?.hash === hash && review.outcome !== "revise" && review.outcome !== "unavailable") return undefined;
		if (review && review.rounds >= MAX_ROUNDS) {
			ctx.ui.notify(
				review.outcome === "unavailable"
					? `Plan review: the last of the ${MAX_ROUNDS} review rounds could not run; the plan goes to approval unreviewed.`
					: `Plan review: all ${MAX_ROUNDS} rounds are used and the current plan text has no approving review; it goes to approval without another review.`,
				"warning",
			);
			return undefined;
		}
		const next = `run \`plan_review ${plan.slug}\``;
		if (review?.outcome === "unavailable")
			return { block: true, reason: `Plan review could not run (round ${review.rounds} of ${MAX_ROUNDS}) and returned no usable review: ${next} again before proposing the plan.` };
		return {
			block: true,
			reason:
				review?.hash === hash
					? `Plan review requested changes (round ${review.rounds} of ${MAX_ROUNDS}) and the plan has not changed since. Resolve every blocker and concern in the plan file, or state in the plan why one does not apply, then ${next} again.`
					: `${review ? "The plan changed since its last review." : "This plan has not been reviewed."} Before proposing it, ${next} and follow its result, then run \`propose ${plan.slug}\` again.`,
		};
	});
}
