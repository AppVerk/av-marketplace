import { afterEach, beforeEach, expect, test, vi } from "bun:test";
import { createHash } from "node:crypto";
import { chmodSync, existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, realpathSync, rmSync, statSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import * as zod from "@oh-my-pi/omptype/zod";
import type { ExtensionAPI, ExtensionContext } from "@oh-my-pi/pi-coding-agent";
import approvedPlanPrompt from "@oh-my-pi/pi-coding-agent/prompts/system/plan-mode-approved" with { type: "text" };
import { PLAN_MODE_CONTEXT_MESSAGE_TYPE, USER_INTERRUPT_LABEL } from "@oh-my-pi/pi-coding-agent/session/messages";
import planReviewExtension, { MAX_ROUNDS } from "../extensions/plan-review";

type Hook = (event: { toolName?: string; input?: unknown; messages?: unknown[] }, ctx: ExtensionContext) => Promise<unknown>;
type ToolResult = { content: { type: string; text: string }[] };
type Tool = {
	execute: (id: string, params: { title: string }, signal: AbortSignal | undefined, onUpdate: ((update: ToolResult) => void) | undefined, ctx: ExtensionContext) => Promise<ToolResult>;
};
type Blocked = { block: boolean; reason: string };
type SavedRecord = {
	version: string | null;
	title: string;
	url: string | null;
	round: number | null;
	startedAt: string;
	endedAt: string;
	outcome: "approve" | "approve-with-concerns" | "revise" | "unavailable" | "skipped" | "cancelled" | "exhausted" | "error";
	reason: string | null;
	reviewer: string | null;
	plan: { text: string; sha256: string } | null;
	answer: string | null;
	findings: { severity: "blocker" | "concern" | "nit"; location: string; issue: string; fix: string }[] | null;
	usage: unknown[] | null;
	proposeSha256: string | null;
};

const CONCERN = '```json\n{"findings": [{"severity": "concern", "location": "Task 1", "issue": "No test covers the change.", "fix": "Add a test."}]}\n```';
const BLOCKER = '{"findings": [{"severity": "blocker", "location": "Task 2", "issue": "The script it runs does not exist.", "fix": "Name the existing script."}, {"severity": "concern", "location": "Task 1", "issue": "No test covers the change.", "fix": "Add a test."}, {"severity": "nit", "location": "Summary", "issue": "Wording.", "fix": ""}]}';
const CONCERN_AND_NIT = '{"findings": [{"severity": "concern", "location": "Task 1", "issue": "No test covers\\nthe change.", "fix": "Add a test."}, {"severity": "nit", "location": "Summary", "issue": "Wording.", "fix": ""}]}';
const NIT_ONLY = 'Done.\n{"findings": [{"severity": "nit", "location": "Summary", "issue": "Wording.", "fix": ""}]}';
const USAGE = [
	{ input: 900, output: 40, cacheRead: 0, cacheWrite: 0, totalTokens: 940 },
	{ input: 300, output: 150, cacheRead: 900, cacheWrite: 0, totalTokens: 1350 },
];
const ASTRA = { provider: "openai-codex", model: "gpt-6-astra" };
const FALLBACK = { provider: "anthropic", model: "claude-opus-5-5" };
const SAVED_USAGE = USAGE.map(usage => ({ ...usage, ...ASTRA }));
const sha = (text: string) => createHash("sha256").update(text).digest("hex");
const VERSION = JSON.parse(readFileSync(join(import.meta.dir, "..", "package.json"), "utf8")).version;
const RECORDS_ON = "[plan-review]\nrecords = true\n";
// The interpreter behind `python3`, resolved once: version-manager shims add a long start-up to every call.
const PYTHON = Bun.spawnSync(["python3", "-c", "import sys; print(sys.executable)"]).stdout.toString().trim();

let root: string;
let planPath: string;
let ctx: ExtensionContext;
let hooks: Map<string, Hook>;
let tool: Tool;
let notifications: { message: string; level: string }[];
let answers: { text: string; stdout?: string; stderr?: string; code?: number; killed?: boolean }[];
let reviewerCalls: number;
let reviewerPrompts: string[];
let duringReview: (() => void | Promise<void>) | undefined;
let abortedStdout: string;
let seenRecords: Set<string>;
let configHome: string;
let python: "real" | "missing";

function assistantMessage(content: unknown[], usage: unknown, identity = ASTRA) {
	return { role: "assistant", ...identity, content, usage };
}

function reviewerStdout(text: string): string {
	const toolTurn = assistantMessage([{ type: "toolCall", id: "read-1", name: "read", arguments: { path: "README.md" } }], USAGE[0]);
	const toolResult = { role: "toolResult", toolCallId: "read-1", content: [] };
	const finalTurn = assistantMessage([{ type: "thinking", thinking: "Checking the plan." }, { type: "text", text }], USAGE[1]);
	return [
		{ type: "agent_start" },
		{ type: "message_end", message: toolTurn },
		{ type: "message_end", message: toolResult },
		{ type: "message_end", message: finalTurn },
		{ type: "agent_end", messages: [{ role: "user", content: [] }, toolTurn, toolResult, finalTurn] },
	].map(event => JSON.stringify(event)).join("\n");
}

function continuedStdout(text: string): string {
	const toolTurn = assistantMessage([{ type: "toolCall", id: "read-1", name: "read", arguments: { path: "README.md" } }], USAGE[0]);
	const toolResult = { role: "toolResult", toolCallId: "read-1", content: [] };
	const finalTurn = assistantMessage([{ type: "thinking", thinking: "Checking the plan." }, { type: "text", text }], USAGE[1], FALLBACK);
	return [
		{ type: "agent_start" },
		{ type: "message_end", message: toolTurn },
		{ type: "message_end", message: toolResult },
		{ type: "agent_end", messages: [{ role: "user", content: [] }, toolTurn, toolResult] },
		{ type: "agent_start" },
		{ type: "message_end", message: finalTurn },
		{ type: "agent_end", messages: [finalTurn] },
	].map(event => JSON.stringify(event)).join("\n");
}

beforeEach(() => {
	root = mkdtempSync(join(tmpdir(), "plan-review-"));
	mkdirSync(join(root, "artifacts", "local"), { recursive: true });
	planPath = join(root, "artifacts", "local", "feature-plan.md");
	writeFileSync(planPath, "# Feature plan\n\nChange the code.\n");
	notifications = [];
	answers = [];
	reviewerCalls = 0;
	reviewerPrompts = [];
	duringReview = undefined;
	abortedStdout = "";
	seenRecords = new Set();
	configHome = join(root, "config-home");
	mkdirSync(configHome);
	python = "real";
	ctx = {
		cwd: root,
		sessionManager: {
			getBranch: () => [{ type: "mode_change", mode: "plan" }],
			getSessionId: () => "test-session",
			getArtifactsDir: () => join(root, "artifacts"),
		},
		ui: { notify: (message: string, level: string) => notifications.push({ message, level }) },
	} as unknown as ExtensionContext;
	hooks = new Map();
	planReviewExtension({
		zod,
		on: (name: string, handler: Hook) => hooks.set(name, handler),
		registerTool: (definition: Tool) => {
			tool = definition;
		},
		exec: async (command: string, args: string[], options?: { cwd?: string; signal?: AbortSignal }) => {
			if (command === "python3") return runPython(args, options?.cwd);
			reviewerCalls++;
			reviewerPrompts.push(args.at(-1) ?? "");
			await duringReview?.();
			if (options?.signal?.aborted) return { stdout: abortedStdout, stderr: "", code: -1, killed: true };
			const answer = answers.shift();
			if (!answer) throw new Error("Unexpected reviewer call");
			if (answer.killed) return { stdout: answer.stdout ?? "", stderr: "", code: -1, killed: true };
			return { stdout: answer.stdout ?? reviewerStdout(answer.text), stderr: answer.stderr ?? "reviewer failed", code: answer.code ?? 0, killed: false };
		},
	} as unknown as ExtensionAPI);
});

afterEach(() => {
	vi.useRealTimers();
	rmSync(root, { recursive: true, force: true });
});

/** The records setting runs on the real python3 and reads only this test's user config home and repository. */
function runPython(args: string[], cwd: string | undefined) {
	if (python === "missing") throw new Error('Executable not found in $PATH: "python3"');
	const run = Bun.spawnSync([PYTHON, ...args], { cwd, env: { ...process.env, XDG_CONFIG_HOME: configHome } });
	return { stdout: run.stdout.toString(), stderr: run.stderr.toString(), code: run.exitCode ?? -1, killed: false };
}

function userConfig(table: string): void {
	mkdirSync(join(configHome, "av"), { recursive: true });
	writeFileSync(join(configHome, "av", "config.toml"), `version = 1\n\n${table}`);
}

function repositoryConfig(content: string): void {
	mkdirSync(join(root, ".av"), { recursive: true });
	writeFileSync(join(root, ".av", "config.toml"), content);
}

function propose(title = "feature"): Promise<unknown> {
	return proposeCall({ toolName: "propose", input: { title } });
}

function proposeCall(event: Parameters<Hook>[0]): Promise<unknown> {
	const hook = hooks.get("tool_call");
	if (!hook) throw new Error("Missing tool_call hook");
	return hook(event, ctx);
}

function contextHook(messages: unknown[]): Promise<unknown> {
	const hook = hooks.get("context");
	if (!hook) throw new Error("Missing context hook");
	return hook({ messages }, ctx);
}

async function review(title = "feature"): Promise<string> {
	const result = await tool.execute("call", { title }, undefined, undefined, ctx);
	return result.content[0].text;
}

function useCwdPlan(content: string): string {
	rmSync(planPath);
	const path = join(root, "PLAN.md");
	writeFileSync(path, content);
	const sessionManager = ctx.sessionManager as unknown as { getBranch: () => unknown[] };
	sessionManager.getBranch = () => [{ type: "mode_change", mode: "plan", data: { planFilePath: "PLAN.md" } }];
	return path;
}

function newRecord(): SavedRecord {
	const dir = join(root, "artifacts", "plan-review");
	const names = (existsSync(dir) ? readdirSync(dir) : []).filter(name => !seenRecords.has(name));
	for (const name of names) seenRecords.add(name);
	expect(names).toHaveLength(1);
	return JSON.parse(readFileSync(join(dir, names[0]), "utf8"));
}

test("with records turned on, every review saves a record with the text sent to the reviewer, its raw answer, findings, usage and the hash the gate accepts", async () => {
	userConfig(RECORDS_ON);
	writeFileSync(planPath, "# Feature plan\n\nChange the code.\n\n## Open review findings\n\n- [concern] Old: stale.\n");
	answers.push({ text: BLOCKER });
	await review();
	const record = newRecord();
	const text = "# Feature plan\n\nChange the code.\n";
	expect(record).toMatchObject({
		version: VERSION,
		title: "feature",
		url: "local://feature-plan.md",
		round: 1,
		outcome: "revise",
		reason: null,
		reviewer: "openai-codex/gpt-6-astra",
		plan: { text, sha256: sha(text) },
		answer: BLOCKER,
		findings: [
			{ severity: "blocker", location: "Task 2", issue: "The script it runs does not exist.", fix: "Name the existing script." },
			{ severity: "concern", location: "Task 1", issue: "No test covers the change.", fix: "Add a test." },
			{ severity: "nit", location: "Summary", issue: "Wording.", fix: "" },
		],
		usage: SAVED_USAGE,
		proposeSha256: sha(text),
	});
	expect(new Date(record.startedAt).toISOString()).toBe(record.startedAt);
	expect(new Date(record.endedAt).toISOString()).toBe(record.endedAt);
	expect(record.startedAt <= record.endedAt).toBe(true);
	expect(reviewerPrompts[0]).toContain(`<plan>\n${record.plan!.text}\n</plan>`);

	writeFileSync(planPath, "# Feature plan\n\nRevised.\n");
	answers.push({ text: CONCERN });
	await review();
	const revised = newRecord();
	expect(revised).toMatchObject({
		round: 2,
		outcome: "approve-with-concerns",
		answer: CONCERN,
		findings: [{ severity: "concern", location: "Task 1", issue: "No test covers the change.", fix: "Add a test." }],
		proposeSha256: sha(readFileSync(planPath, "utf8")),
	});
	expect(revised.proposeSha256).not.toBe(revised.plan!.sha256);
	expect(await propose()).toBeUndefined();
});

test("a record attributes reviewer turns to their own models across a fallback and continuation", async () => {
	userConfig(RECORDS_ON);
	answers.push({ text: "", stdout: continuedStdout('{"findings": []}') });
	expect(await review()).toContain(`round 1 of ${MAX_ROUNDS}: approved.`);
	expect(newRecord()).toMatchObject({
		outcome: "approve",
		usage: [SAVED_USAGE[0], { ...USAGE[1], ...FALLBACK }],
		answer: '{"findings": []}',
		reviewer: `${FALLBACK.provider}/${FALLBACK.model}`,
	});
});

test("with records turned on, calls that end without a review still save one record each", async () => {
	userConfig(RECORDS_ON);
	const records: SavedRecord[] = [];
	answers.push({ text: "", code: 1 });
	await review();
	const failed = newRecord();
	records.push(failed);
	expect(failed).toMatchObject({
		outcome: "unavailable",
		round: 1,
		reason: expect.stringContaining("exited with code 1: reviewer failed"),
		reviewer: "openai-codex/gpt-6-astra",
		answer: "",
		usage: SAVED_USAGE,
		findings: null,
		proposeSha256: failed.plan!.sha256,
	});

	writeFileSync(planPath, "# Feature plan\n\nRevision 2.\n");
	const partial = JSON.stringify({ type: "message_end", message: assistantMessage([], USAGE[0]) });
	answers.push({ text: "", killed: true, stdout: `${partial}\n{"type":"message_` });
	await review();
	const timedOut = newRecord();
	records.push(timedOut);
	expect(timedOut).toMatchObject({
		outcome: "unavailable",
		round: 2,
		reason: expect.stringContaining("did not finish within 15 minutes"),
		reviewer: null,
		answer: null,
		usage: [SAVED_USAGE[0]],
	});

	const text = "# Feature plan\n\nRevision 3.\n";
	writeFileSync(planPath, text);
	abortedStdout = reviewerStdout("partial");
	let controller = new AbortController();
	duringReview = () => controller.abort(USER_INTERRUPT_LABEL);
	await expect(tool.execute("call", { title: "feature" }, controller.signal, undefined, ctx)).rejects.toThrow(
		"Plan review cancelled by the user",
	);
	const skipped = newRecord();
	records.push(skipped);
	expect(skipped).toMatchObject({
		outcome: "skipped",
		round: 3,
		plan: { text },
		proposeSha256: skipped.plan!.sha256,
		reviewer: "openai-codex/gpt-6-astra",
		answer: "partial",
		usage: SAVED_USAGE,
		findings: null,
	});

	abortedStdout = "";
	controller = new AbortController();
	duringReview = () => controller.abort();
	await expect(tool.execute("call", { title: "feature" }, controller.signal, undefined, ctx)).rejects.toThrow(
		/^Plan review cancelled\.$/,
	);
	const cancelled = newRecord();
	records.push(cancelled);
	expect(cancelled).toMatchObject({
		outcome: "cancelled",
		round: 3,
		proposeSha256: null,
		answer: null,
		usage: null,
	});

	duringReview = undefined;
	answers.push({ text: "I think the plan is fine." });
	await review();
	const malformed = newRecord();
	records.push(malformed);
	expect(malformed).toMatchObject({
		outcome: "unavailable",
		round: 3,
		reason: expect.stringContaining("not the expected JSON"),
		answer: "I think the plan is fine.",
		findings: null,
	});

	expect(await review()).toContain(`All ${MAX_ROUNDS} plan review rounds`);
	const exhausted = newRecord();
	records.push(exhausted);
	expect(exhausted).toMatchObject({
		outcome: "exhausted",
		url: "local://feature-plan.md",
		round: null,
		plan: null,
	});

	rmSync(planPath);
	await expect(review()).rejects.toThrow("No plan file found");
	const missing = newRecord();
	records.push(missing);
	expect(missing).toMatchObject({
		outcome: "error",
		url: null,
	});
	expect(missing.reason).toStartWith('No plan file found for "feature".');
	for (const record of records) expect(record).toMatchObject({ title: "feature", version: VERSION });
});

test.each([
	"a file in place of the records directory",
	"a session without an artifacts directory",
])("a record that cannot be saved (%s) only warns: the review result and the gate stay the same", async (failure: string) => {
	userConfig(RECORDS_ON);
	if (failure === "a file in place of the records directory") {
		writeFileSync(join(root, "artifacts", "plan-review"), "");
	} else {
		const context = ctx as unknown as { localProtocolOptions: { getArtifactsDir: () => string; getSessionId: () => string } };
		context.localProtocolOptions = { getArtifactsDir: () => join(root, "artifacts"), getSessionId: () => "test-session" };
		const sessionManager = ctx.sessionManager as unknown as { getArtifactsDir: () => string | null };
		sessionManager.getArtifactsDir = () => null;
	}
	answers.push({ text: CONCERN });
	expect(await review()).toContain(`round 1 of ${MAX_ROUNDS}: approved with open concerns.`);
	expect(notifications).toEqual([
		expect.objectContaining({ level: "warning", message: expect.stringContaining("could not save its record") }),
	]);
	expect(await propose()).toBeUndefined();
});

test.each([
	"no configuration",
	"records = false in the user file",
	"a repository configuration without a [plan-review] table",
	"records = true but no python3 to read it",
])("records stay off with %s: a review saves none and warns about nothing", async (setup: string) => {
	if (setup === "records = false in the user file") userConfig("[plan-review]\nrecords = false\n");
	if (setup === "a repository configuration without a [plan-review] table") repositoryConfig('version = 1\n\n[code-review]\nafter_review = "none"\n');
	if (setup === "records = true but no python3 to read it") {
		userConfig(RECORDS_ON);
		python = "missing";
	}
	answers.push({ text: CONCERN });
	expect(await review()).toContain(`round 1 of ${MAX_ROUNDS}: approved with open concerns.`);
	expect(notifications).toEqual([]);
	expect(existsSync(join(root, "artifacts", "plan-review"))).toBe(false);
	expect(await propose()).toBeUndefined();
});

test("records = true in the repository's .av/config.toml turns records on too", async () => {
	repositoryConfig(`version = 1\n\n${RECORDS_ON}`);
	answers.push({ text: CONCERN });
	await review();
	expect(newRecord()).toMatchObject({ outcome: "approve-with-concerns", answer: CONCERN });
	expect(notifications).toEqual([]);
});

test.each([
	["a value that is not a boolean", '[plan-review]\nrecords = "yes"\n', "plan-review.records: expected true or false"],
	["a key the user file does not allow", "[plan-review]\nrecords = true\nrecord = true\n", "plan-review.record: not allowed in the user config"],
])("an invalid [plan-review] table (%s) turns records off with a warning; the review result and the gate stay the same", async (_case: string, table: string, problem: string) => {
	userConfig(table);
	answers.push({ text: CONCERN });
	expect(await review()).toContain(`round 1 of ${MAX_ROUNDS}: approved with open concerns.`);
	expect(notifications).toEqual([expect.objectContaining({ level: "warning", message: expect.stringContaining(problem) })]);
	expect(existsSync(join(root, "artifacts", "plan-review"))).toBe(false);
	expect(await propose()).toBeUndefined();
});

test("propose blocks an unreviewed plan and leaves other tool calls alone", async () => {
	const blocked = (await propose()) as Blocked;
	expect(blocked.block).toBe(true);
	expect(blocked.reason).toContain("run `plan_review feature`");

	expect(await proposeCall({ toolName: "write", input: { path: "README.md", content: "feature" } })).toBeUndefined();
	expect(await proposeCall({ toolName: "write", input: { path: "local://feature-plan.md", content: "# Feature plan\n" } })).toBeUndefined();
	expect(await proposeCall({ toolName: "write", input: { path: "xd://plan_review", content: '{"title": "feature"}' } })).toBeUndefined();
	expect(await proposeCall({ toolName: "bash", input: { command: "echo 'propose feature'" } })).toBeUndefined();
	expect(await proposeCall({ toolName: "bash", input: { command: "git log --grep propose" } })).toBeUndefined();
});

test("propose in a bash command passes the same gate, and a propose call it cannot read is blocked", async () => {
	const commands = ["propose feature", "cd repo && propose 'feature'", "propose --title=feature", 'propose --title "feature"'];
	for (const command of commands) expect(((await proposeCall({ toolName: "bash", input: { command } })) as Blocked).block).toBe(true);

	answers.push({ text: '{"findings": []}' });
	await review();
	for (const command of commands) expect(await proposeCall({ toolName: "bash", input: { command } })).toBeUndefined();
	const unreadable = ["propose feature; propose other", `propose -j '{"title": "feature"}'`, "propose @title.txt", "propose", "propose $SLUG", 'propose "$(cat title.txt)"', "propose `cat title.txt`", 'propose --title="$SLUG"'];
	for (const command of unreadable) {
		const blocked = (await proposeCall({ toolName: "bash", input: { command } })) as Blocked;
		expect(blocked.block).toBe(true);
		expect(blocked.reason).toContain("run `propose <slug>` as a command of its own");
	}
});

test("a proposal write without text cannot pass the review gate", async () => {
	expect(await proposeCall({ toolName: "write", input: { path: "xd://propose" } })).toMatchObject({
		block: true,
		reason: expect.stringContaining("run `propose <slug>` as a command of its own"),
	});
});

test.each([
	["xd://propose", "feature\n"],
	["[xd://propose#1A2B]", "feature"],
	["XD://propose", " feature "],
])("a write to %s needs a review of the submitted plan's current text", async (path: string, content: string) => {
	vi.spyOn(ctx.sessionManager, "getBranch").mockReturnValue([]);
	const proposal = { toolName: "write", input: { path, content } };
	expect(await proposeCall(proposal)).toMatchObject({ block: true, reason: expect.stringContaining("run `plan_review feature`") });
	answers.push({ text: NIT_ONLY });
	expect(await review()).toContain(`round 1 of ${MAX_ROUNDS}: approved`);
	expect(await proposeCall(proposal)).toBeUndefined();
	writeFileSync(planPath, "# Feature plan\n\nDo something else.\n");
	expect(await proposeCall(proposal)).toMatchObject({ block: true, reason: expect.stringContaining("The plan changed") });
});

test("plan-mode instructions include the review procedure without a mode_change entry (--plan-yolo)", async () => {
	vi.spyOn(ctx.sessionManager, "getBranch").mockReturnValue([]);
	const planMode = { role: "custom", customType: PLAN_MODE_CONTEXT_MESSAGE_TYPE, content: "Plan mode active." };
	const user = { role: "user", content: "Plan the change." };
	const expected = { ...planMode, content: expect.stringMatching(/^Plan mode active\.\n\n# Plan review\n/) };
	expect(await contextHook([planMode, user])).toEqual({ messages: [expected, user] });
	const part = { type: "text", text: planMode.content };
	expect(await contextHook([{ ...planMode, content: [part] }])).toEqual({
		messages: [{ ...planMode, content: [part, { type: "text", text: expect.stringMatching(/^# Plan review\n/) }] }],
	});
	expect(await contextHook([user])).toBeUndefined();
});

test("approval ends the review instructions for that plan, not for the next one", async () => {
	const planMode = { role: "custom", customType: PLAN_MODE_CONTEXT_MESSAGE_TYPE, content: "Plan mode active." };
	const prompt = approvedPlanPrompt.replaceAll("{{planFilePath}}", "local://feature-plan.md").replace("{{planContent}}", "# Feature plan");
	const approval = { role: "user", content: [{ type: "text", text: prompt }] };
	expect(await contextHook([planMode, approval])).toBeUndefined();
	expect(await contextHook([planMode, { ...approval, role: "developer", synthetic: true }])).toBeUndefined();
	const approved = { role: "user", content: prompt };
	expect(await contextHook([planMode, approved, planMode])).toEqual({
		messages: [planMode, approved, { ...planMode, content: expect.stringContaining("# Plan review") }],
	});
});

test("a title that names no plan file is checked against the plan `propose` falls back to", async () => {
	// OMP resolves an unusable title to the newest *plan.md; the gate must judge that same file.
	expect(((await propose("feature/Rename the script")) as Blocked).block).toBe(true);

	answers.push({ text: '{"findings": []}' });
	expect(await review("unrelated title")).toContain("Plan review of local://feature-plan.md");
	expect(await propose("feature/Rename the script")).toBeUndefined();
});

test("requested changes keep the plan blocked until a review approves its revised text", async () => {
	answers.push({ text: BLOCKER }, { text: NIT_ONLY });

	const first = await review();
	expect(first).toContain("by openai-codex/gpt-6-astra, round 1 of 3: changes requested");
	expect(first).toContain("- [blocker] Task 2: The script it runs does not exist. Fix: Name the existing script.");
	expect(readFileSync(planPath, "utf8")).not.toContain("## Open review findings");
	expect(first).toContain("- [concern] Task 1: No test covers the change. Fix: Add a test.");
	expect(((await propose()) as Blocked).reason).toContain("has not changed since");

	writeFileSync(planPath, "# Feature plan\n\nChange the code and add a test.\n");
	expect(((await propose()) as Blocked).reason).toContain("changed since its last review");

	const second = await review();
	expect(second).toContain("round 2 of 3: approved");
	expect(second).toContain("- [nit] Summary: Wording.");
	expect(await propose()).toBeUndefined();

	writeFileSync(planPath, "# Feature plan\n\nSomething else entirely.\n");
	expect(((await propose()) as Blocked).block).toBe(true);
});

test("a review with concerns and no blockers approves the plan and lists the concerns in the plan file", async () => {
	answers.push({ text: CONCERN_AND_NIT });
	const result = await review();
	expect(result).toContain(`round 1 of ${MAX_ROUNDS}: approved with open concerns.`);
	expect(result).toContain("- [nit] Summary: Wording.");
	expect(result).toContain('"## Open review findings" section');
	const plan = readFileSync(planPath, "utf8");
	expect(plan).toStartWith("# Feature plan\n\nChange the code.\n\n## Open review findings\n\nPlan Review (openai-codex/gpt-6-astra, round 1 of 3) found no blockers.");
	expect(plan).toEndWith("\n\n- [concern] Task 1: No test covers the change. Fix: Add a test.\n");
	expect(plan).not.toContain("[nit]");
	expect(await propose()).toBeUndefined();

	// An edit of the plugin's section is an edit of the plan: it needs a new review.
	writeFileSync(planPath, `${plan}Edited.\n`);
	expect(((await propose()) as Blocked).reason).toContain("changed since its last review");
});

test("findings fold every JavaScript line terminator into one line in tool results and the plan", async () => {
	answers.push({
		text: JSON.stringify({
			findings: [{
				severity: "concern",
				location: "Task\r 1",
				issue: "No test\r\ncovers \n\t \n the\u2028change.",
				fix: "Add \u2029 \t a test.",
			}],
		}),
	});
	const expected = "- [concern] Task 1: No test covers the change. Fix: Add a test.";
	expect(await review()).toContain(expected);
	expect(readFileSync(planPath, "utf8")).toEndWith(`${expected}\n`);
});

test("findings preserve long interior whitespace runs without a line break", async () => {
	const issue = `No${" ".repeat(100_000)}test covers the change.`;
	answers.push({
		text: JSON.stringify({
			findings: [{ severity: "concern", location: "Task 1", issue, fix: "Add a test." }],
		}),
	});
	const expected = `- [concern] Task 1: ${issue} Fix: Add a test.`;
	expect(await review()).toContain(expected);
	expect(readFileSync(planPath, "utf8")).toEndWith(`${expected}\n`);
});

test("every review removes the previous open findings section before the reviewer reads the plan, and keeps fenced headings", async () => {
	const fenced = "```markdown\n## Open review findings\n```\n";
	writeFileSync(planPath, `# Feature plan\n\nChange the code.\n\n${fenced}`);
	answers.push({ text: CONCERN }, { text: NIT_ONLY });
	await review();
	expect(readFileSync(planPath, "utf8")).toContain("- [concern] Task 1: No test covers the change.");

	writeFileSync(planPath, readFileSync(planPath, "utf8").replace("Change the code.", "Change the code and add a test."));
	expect(await review()).toContain(`round 2 of ${MAX_ROUNDS}: approved.`);
	expect(reviewerPrompts[1]).toContain(fenced);
	expect(reviewerPrompts[1]).not.toContain("- [concern]");
	expect(readFileSync(planPath, "utf8")).toBe(`# Feature plan\n\nChange the code and add a test.\n\n${fenced}`);
	expect(await propose()).toBeUndefined();
});

test.each(["```", "~~~"])("CRLF %s fences preserve example findings headings while real sections are removed", async (fence: string): Promise<void> => {
	const body = `# Feature plan\r\n\r\n${fence}markdown\r\n## Open review findings\r\nKeep this example.\r\n${fence}\r\n\r\n## Next step\r\nKeep this step.`;
	const original = `${body}\r\n`;
	writeFileSync(planPath, original);
	answers.push({ text: NIT_ONLY }, { text: NIT_ONLY });

	await review();
	expect(reviewerPrompts[0]).toContain(original);
	expect(readFileSync(planPath, "utf8")).toBe(original);

	writeFileSync(planPath, `${body}\r\n\r\n## Open review findings\r\n\r\n- [concern] Stale review.\r\n`);
	await review();
	expect(reviewerPrompts[1]).toContain(`${body}\n`);
	expect(reviewerPrompts[1]).not.toContain("Stale review.");
	expect(readFileSync(planPath, "utf8")).toBe(`${body}\n`);
	expect(await propose()).toBeUndefined();
});

test.each(["```", "````", "~~~", "~~~~"])("an unclosed %s fence is closed before findings so later reviews replace them", async (fence: string): Promise<void> => {
	const body = `# Feature plan\n\n${fence}markdown\n## Open review findings\nKeep this example.`;
	const closed = `${body}\n${fence}\n`;
	writeFileSync(planPath, body);
	answers.push(
		{ text: CONCERN },
		{ text: CONCERN.replace("No test covers the change.", "The rollout needs a check.") },
		{ text: NIT_ONLY },
	);

	await review();
	expect(readFileSync(planPath, "utf8")).toStartWith(`${closed}\n## Open review findings\n`);
	expect(await propose()).toBeUndefined();

	await review();
	expect(reviewerPrompts[1]).toContain(closed);
	expect(reviewerPrompts[1]).not.toContain("- [concern]");
	const replaced = readFileSync(planPath, "utf8");
	expect(replaced).toStartWith(`${closed}\n## Open review findings\n`);
	expect(replaced).toContain("- [concern] Task 1: The rollout needs a check.");
	expect(replaced).not.toContain("No test covers the change.");
	expect(replaced).not.toContain("round 1 of");
	expect(await propose()).toBeUndefined();

	await review();
	expect(reviewerPrompts[2]).toContain(closed);
	expect(reviewerPrompts[2]).not.toContain("- [concern]");
	expect(readFileSync(planPath, "utf8")).toBe(closed);
	expect(await propose()).toBeUndefined();
});

test("a plan edited while the review runs keeps the edit and needs a new review", async () => {
	duringReview = () => writeFileSync(planPath, "# Feature plan\n\nEdited during the review.\n");
	answers.push({ text: CONCERN });
	expect(await review()).toContain("changed while the review ran");
	expect(readFileSync(planPath, "utf8")).toBe("# Feature plan\n\nEdited during the review.\n");
	expect(((await propose()) as Blocked).reason).toContain("changed since its last review");
});

test("a plan outside the session's local:// directory is reviewed as it is and never written", async () => {
	const content = "# Feature plan\n\nChange the code.\n\n## Open review findings\n\nWritten by hand.\n";
	const path = useCwdPlan(content);
	answers.push({ text: CONCERN });
	const result = await review();
	expect(result).toContain("Plan review of PLAN.md by openai-codex/gpt-6-astra, round 1 of 3: approved with open concerns.");
	expect(result).toContain("only into plan files stored in this session's local:// directory. Tell the user about them");
	expect(reviewerPrompts[0]).toContain("Written by hand.");
	expect(readFileSync(path, "utf8")).toBe(content);
	expect(await propose()).toBeUndefined();
});

test("after the last round, the agent hands the findings of a plan outside the session's local:// directory to the user", async () => {
	const path = useCwdPlan("# Feature plan\n\nRevision 0.\n");
	let last = "";
	for (let round = 1; round <= MAX_ROUNDS; round++) {
		writeFileSync(path, `# Feature plan\n\nRevision ${round}.\n`);
		answers.push({ text: BLOCKER });
		last = await review();
	}
	expect(last).toContain(`round ${MAX_ROUNDS} of ${MAX_ROUNDS}: changes requested`);
	expect(last).toContain("does not list these findings");
	expect(last).toContain("Tell the user about the blockers and concerns above");
	expect(readFileSync(path, "utf8")).toBe(`# Feature plan\n\nRevision ${MAX_ROUNDS}.\n`);
});

test("a session-local plan that links outside the session's local:// directory is never written", async () => {
	const outside = join(root, "outside-plan.md");
	writeFileSync(outside, "# Feature plan\n\nChange the code.\n");
	rmSync(planPath);
	symlinkSync(outside, planPath);
	answers.push({ text: CONCERN });
	expect(await review()).toContain("only into plan files stored in this session's local:// directory");
	expect(readFileSync(outside, "utf8")).toBe("# Feature plan\n\nChange the code.\n");
	expect(await propose()).toBeUndefined();
});

test("a plan swapped for a symlink while the review runs is never written through it", async () => {
	const outside = join(root, "outside-plan.md");
	writeFileSync(outside, "# Feature plan\n\nChange the code.\n");
	duringReview = () => {
		rmSync(planPath);
		symlinkSync(outside, planPath);
	};
	answers.push({ text: CONCERN });
	expect(await review()).toContain("changed while the review ran");
	expect(readFileSync(outside, "utf8")).toBe("# Feature plan\n\nChange the code.\n");
	expect(((await propose()) as Blocked).reason).toContain("changed since its last review");
});

test("a review whose findings cannot be written still uses its round and hands the concerns to the agent", async () => {
	chmodSync(planPath, 0o444);
	answers.push({ text: CONCERN });
	const result = await review();
	expect(result).toContain(`round 1 of ${MAX_ROUNDS}: approved with open concerns.`);
	expect(result).toContain("the plugin could not write them");
	expect(readFileSync(planPath, "utf8")).toBe("# Feature plan\n\nChange the code.\n");
	expect(await propose()).toBeUndefined();

	chmodSync(planPath, 0o644);
	writeFileSync(planPath, "# Feature plan\n\nRevised.\n");
	answers.push({ text: NIT_ONLY });
	expect(await review()).toContain(`round 2 of ${MAX_ROUNDS}: approved.`);
});

test("review progress updates immediately and every 15 seconds, then stops when the review ends", async () => {
	vi.useFakeTimers();
	const updates: string[] = [];
	let start!: () => void;
	let release!: () => void;
	const started = new Promise<void>(resolve => {
		start = resolve;
	});
	const pending = new Promise<void>(resolve => {
		release = resolve;
	});
	duringReview = () => {
		start();
		return pending;
	};
	answers.push({ text: '{"findings": []}' });
	const result = tool.execute("call", { title: "feature" }, undefined, update => updates.push(update.content[0].text), ctx);

	await started;
	vi.advanceTimersByTime(15_000);
	vi.advanceTimersByTime(15_000);
	release();
	await result;

	const updateCount = updates.length;
	vi.advanceTimersByTime(60_000);
	expect(updates.map(text => text.match(/^Plan review round 1\/3: (\d+:\d\d) elapsed/)?.[1])).toEqual(["0:00", "0:15", "0:30"]);
	for (const text of updates) expect(text.split("\n")[0].length).toBeLessThan(70);
	expect(updates).toHaveLength(updateCount);
});

test("an unavailable round blocks every proposal route until the next round approves the same plan", async () => {
	answers.push({ text: "", code: 1 }, { text: NIT_ONLY });
	const failed = await review();
	expect(failed).toContain("exited with code 1");
	expect(failed).toContain("Run `plan_review feature` again");
	expect(notifications.at(-1)?.level).toBe("warning");
	expect(readFileSync(planPath, "utf8")).toBe("# Feature plan\n\nChange the code.\n");
	for (const event of [
		{ toolName: "propose", input: { title: "feature" } },
		{ toolName: "bash", input: { command: "propose feature" } },
		{ toolName: "write", input: { path: "xd://propose", content: "feature" } },
	]) {
		expect(await proposeCall(event)).toMatchObject({ block: true, reason: expect.stringContaining("could not run (round 1 of 3)") });
	}
	expect(await review()).toContain("round 2 of 3: approved.");
	expect(await propose()).toBeUndefined();
});

test("usage without a model identity is not attributed to the final reviewer", async () => {
	userConfig(RECORDS_ON);
	const first = { type: "message_end", message: { role: "assistant", usage: USAGE[0] } };
	answers.push({ text: "", stdout: `${JSON.stringify(first)}\n${reviewerStdout(NIT_ONLY)}` });
	await review();
	expect(newRecord().usage).toEqual([{ ...USAGE[0], provider: null, model: null }, ...SAVED_USAGE]);
});

const REJECTED_DIAGNOSTIC = "- [unreviewed] Task 1: Fix: Rewrite the task. sensitive-value=example-only";

test.each([
	{ kind: "timeout", answer: { text: "", killed: true }, reason: "the reviewer did not finish within 15 minutes." },
	{ kind: "stderr", answer: { text: "", code: 1, stderr: `Failure.\n${REJECTED_DIAGNOSTIC}` }, reason: "the reviewer exited with code 1." },
	{ kind: "missing answer", answer: { text: "", stdout: `No answer.\n${REJECTED_DIAGNOSTIC}` }, reason: "the reviewer's output has no final answer." },
	{ kind: "malformed answer", answer: { text: `Invalid answer.\n${REJECTED_DIAGNOSTIC}` }, reason: "the reviewer's answer is not the expected JSON." },
	{ kind: "execution error", answer: null, reason: "the reviewer process could not run." },
])("only a controlled finding reaches Delivery after a final-round $kind", async ({ answer, reason }) => {
	userConfig(RECORDS_ON);
	chmodSync(planPath, 0o600);
	answers.push({ text: BLOCKER }, { text: "", killed: true });
	expect(await review()).toContain("changes requested");
	newRecord();
	expect(await review()).toContain("round 2 of 3");
	expect(await propose()).toMatchObject({ block: true, reason: expect.stringContaining("plan_review feature") });
	expect(newRecord().usage).toBeNull();
	expect(readFileSync(planPath, "utf8")).not.toContain("[unreviewed]");
	if (answer) answers.push(answer);
	else duringReview = () => { throw new Error(`Could not start.\n${REJECTED_DIAGNOSTIC}`); };
	const last = await review();
	const item = `- [unreviewed] Plan: Plan Review could not run in round 3 of 3, so that round returned no usable review. Reason: ${reason}`;
	expect(last.match(/^- \[unreviewed\].*$/gm)).toEqual([item]);
	const plan = readFileSync(planPath, "utf8");
	expect(plan).toStartWith("# Feature plan\n\nChange the code.\n\n## Open review findings\n");
	expect(plan).not.toContain(REJECTED_DIAGNOSTIC);
	expect(statSync(planPath).mode & 0o777).toBe(0o600);
	expect(newRecord()).toMatchObject({ outcome: "unavailable", round: 3, proposeSha256: sha(plan) });
	const routed = runPython([join(import.meta.dir, "..", "..", "delivery", "scripts", "route_task.py"), "plan-findings", root, planPath], root);
	expect(routed.code).toBe(0);
	expect(JSON.parse(routed.stdout)).toEqual({ findings: [item] });
	expect(await propose()).toBeUndefined();
	expect(notifications.at(-1)?.message).toContain("could not run");
	expect(await review()).toContain("All 3 plan review rounds");
	expect(reviewerCalls).toBe(3);
	writeFileSync(planPath, "# Feature plan\n\nRevision 4.\n");
	expect(await propose()).toBeUndefined();
	expect(notifications.at(-1)?.level).toBe("warning");
});

test("a last-round failure never writes to a plan outside this session", async () => {
	const text = "# Feature plan\n\nOutside the session.\n";
	const path = useCwdPlan(text);
	answers.push({ text: BLOCKER }, { text: BLOCKER }, { text: "", code: 1 });
	await review();
	await review();
	expect(await review()).toContain("Tell the user that the last round returned no usable review");
	expect(readFileSync(path, "utf8")).toBe(text);
	expect(await propose()).toBeUndefined();
});

test("a last-round failure preserves an edit made after the first annotation check", async () => {
	answers.push({ text: BLOCKER }, { text: BLOCKER }, { text: "", killed: true });
	await review();
	await review();
	userConfig(RECORDS_ON);
	const edited = "# Feature plan\n\nEdited as annotation began.\n";
	const realPlanPath = realpathSync(planPath);
	const originalFile = Bun.file;
	let checking = false;
	duringReview = () => { checking = true; };
	const spy = vi.spyOn(Bun, "file").mockImplementation((...args) => {
		const file = originalFile(...args);
		if (checking && args[0] === realPlanPath) {
			checking = false;
			const read = file.text.bind(file);
			file.text = async (): Promise<string> => {
				const snapshot = await read();
				writeFileSync(planPath, edited);
				return snapshot;
			};
		}
		return file;
	});
	try {
		const result = await review();
		expect(result).toContain("changed while the review ran");
		expect(result).toContain("Tell the user that the last round returned no usable review");
	} finally {
		spy.mockRestore();
	}
	expect(newRecord().proposeSha256).toBeNull();
	expect(readFileSync(planPath, "utf8")).toBe(edited);
	expect(readdirSync(join(root, "artifacts", "local"))).toEqual(["feature-plan.md"]);
	expect(await propose()).toBeUndefined();
});

test("an abort with the user-interrupt reason lets that plan text through until the plan changes", async () => {
	const controller = new AbortController();
	duringReview = () => controller.abort(USER_INTERRUPT_LABEL);
	await expect(tool.execute("call", { title: "feature" }, controller.signal, undefined, ctx)).rejects.toThrow(
		"Plan review cancelled by the user",
	);
	expect(notifications.at(-1)?.level).toBe("warning");
	expect(await propose()).toBeUndefined();

	duringReview = undefined;
	writeFileSync(planPath, "# Feature plan\n\nRevised after cancelling.\n");
	expect(((await propose()) as Blocked).reason).toContain("changed since its last review");
	answers.push({ text: '{"findings": []}' });
	expect(await review()).toContain(`round 1 of ${MAX_ROUNDS}: approved`);
});

test("an abort without the user-interrupt reason keeps the plan blocked", async () => {
	const controller = new AbortController();
	duringReview = () => controller.abort();
	await expect(tool.execute("call", { title: "feature" }, controller.signal, undefined, ctx)).rejects.toThrow(
		/^Plan review cancelled\.$/,
	);
	expect(notifications).toEqual([]);
	expect(((await propose()) as Blocked).reason).toContain("This plan has not been reviewed");
});

test("after the last round its open blockers and concerns go to approval in the plan file, with a warning and no further review", async () => {
	for (let round = 1; round <= MAX_ROUNDS; round++) {
		writeFileSync(planPath, `# Feature plan\n\nRevision ${round}.\n`);
		answers.push({ text: BLOCKER });
		const result = await review();
		expect(result).toContain(`round ${round} of ${MAX_ROUNDS}: changes requested`);
		if (round === MAX_ROUNDS) expect(result).toContain('"## Open review findings" section');
	}
	const plan = readFileSync(planPath, "utf8");
	expect(plan).toContain("still found blockers in its last round");
	expect(plan).toContain("- [blocker] Task 2: The script it runs does not exist. Fix: Name the existing script.");
	expect(plan).toContain("- [concern] Task 1: No test covers the change. Fix: Add a test.");
	expect(plan).not.toContain("[nit]");
	expect(await review()).toContain(`All ${MAX_ROUNDS} plan review rounds`);
	expect(reviewerCalls).toBe(MAX_ROUNDS);

	expect(await propose()).toBeUndefined();
	expect(notifications.at(-1)).toEqual(expect.objectContaining({ level: "warning" }));
});

test("a plan edited during the last blocking round keeps the edit and hands its findings to the user", async (): Promise<void> => {
	const edited = "# Feature plan\n\nEdited during the last review.\n";
	let last = "";
	for (let round = 1; round <= MAX_ROUNDS; round++) {
		writeFileSync(planPath, `# Feature plan\n\nRevision ${round}.\n`);
		if (round === MAX_ROUNDS) duringReview = (): void => writeFileSync(planPath, edited);
		answers.push({ text: BLOCKER });
		last = await review();
	}
	expect(last).toContain(`round ${MAX_ROUNDS} of ${MAX_ROUNDS}: changes requested`);
	expect(last).toContain("- [blocker] Task 2: The script it runs does not exist. Fix: Name the existing script.");
	expect(last).toContain("- [concern] Task 1: No test covers the change. Fix: Add a test.");
	expect(last).toContain(`changed while the review ran, so the plugin did not list the open findings in it, and all ${MAX_ROUNDS} review rounds are used.`);
	expect(last).toContain("Tell the user about the findings above, then run `propose feature`; the user decides on them.");
	expect(last).not.toContain("plan_review");
	expect(readFileSync(planPath, "utf8")).toBe(edited);
	expect(reviewerCalls).toBe(MAX_ROUNDS);
	expect(await propose()).toBeUndefined();
	expect(notifications.at(-1)).toEqual(expect.objectContaining({ level: "warning" }));
});

test("a session switch clears used rounds and reviews, so the next plan is reviewed again", async () => {
	for (let round = 1; round <= MAX_ROUNDS; round++) {
		writeFileSync(planPath, `# Feature plan\n\nRevision ${round}.\n`);
		answers.push({ text: BLOCKER });
		expect(await review()).toContain(`round ${round} of ${MAX_ROUNDS}: changes requested`);
	}

	const hook = hooks.get("session_switch");
	if (!hook) throw new Error("Missing session_switch hook");
	await hook({}, ctx);

	expect(await propose()).toEqual(expect.objectContaining({ block: true }));
	answers.push({ text: NIT_ONLY });
	expect(await review()).toContain(`round 1 of ${MAX_ROUNDS}: approved`);
	expect(reviewerCalls).toBe(MAX_ROUNDS + 1);
});
