import { afterEach, beforeEach, expect, test } from "bun:test";
import { execFileSync } from "node:child_process";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import type { ExtensionAPI, ExtensionContext } from "@oh-my-pi/pi-coding-agent";
import approvedPlanPrompt from "@oh-my-pi/pi-coding-agent/prompts/system/plan-mode-approved" with { type: "text" };
import { PLAN_MODE_CONTEXT_MESSAGE_TYPE } from "@oh-my-pi/pi-coding-agent/session/messages";
import deliveryExtension from "../extensions/delivery";

type Hook = (event: { toolName?: string; input?: unknown; prompt?: string; systemPrompt?: string[]; messages?: unknown[] }, ctx: ExtensionContext) => Promise<unknown>;

const invalidPlan = `# Plan

### Task 1: Missing files
Do the work without listing files.
`;
const validPlan = `# Plan

### Task 1: Update docs
**Commit:** docs: update guide
**Files:**
- Modify: \`README.md\`

Update the guide.
`;
const debugPlan = `# Debug: Invoice total is a cent low

**Scope:** fix

## Problem
The invoice total is one cent below the expected amount.

## Initial research
- The total is low only for invoices with fractional-cent line amounts. [source: request]

## Hypotheses to test
1. Rounding each line before summing loses a cent. Test: compare the total from rounding before and after the sum.

## Reproduction
Run the invoice totals regression test.
`;
const incompleteDebugPlan = debugPlan.slice(0, debugPlan.indexOf("## Reproduction\n"));

let root: string;
let artifacts: string;
let ctx: ExtensionContext;
let hooks: Map<string, Hook>;
let notifications: string[];
let execute: ExtensionAPI["exec"];
let notificationLevels: string[];

beforeEach(() => {
	root = mkdtempSync(join(tmpdir(), "delivery-hooks-"));
	artifacts = join(root, "artifacts");
	mkdirSync(join(artifacts, "local"), { recursive: true });
	execFileSync("git", ["init", "-q", root]);
	writeFileSync(join(root, "README.md"), "# Guide\n");
	notifications = [];
	notificationLevels = [];
	ctx = {
		cwd: root,
		sessionManager: {
			getBranch: () => [],
			getSessionId: () => "test-session",
			getArtifactsDir: () => artifacts,
		},
		ui: { notify: (message: string, level: string) => { notifications.push(message); notificationLevels.push(level); } },
	} as unknown as ExtensionContext;
	execute = async (command, args, options) => {
		const process = Bun.spawn([command, ...args], {
			cwd: options?.cwd ?? root,
			stdout: "pipe",
			stderr: "pipe",
		});
		const [stdout, stderr, code] = await Promise.all([
			new Response(process.stdout).text(),
			new Response(process.stderr).text(),
			process.exited,
		]);
		return { stdout, stderr, code, killed: false };
	};
	hooks = new Map();
	deliveryExtension({ on: (name: string, handler: Hook) => hooks.set(name, handler), exec: (...args) => execute(...args) } as unknown as ExtensionAPI);
});

afterEach(() => rmSync(root, { recursive: true, force: true }));

async function callHook(name: string, event: Parameters<Hook>[0]): Promise<unknown> {
	const hook = hooks.get(name);
	if (!hook) throw new Error(`Missing ${name} hook`);
	return hook(event, ctx);
}

test("propose blocks an unroutable plan, as a tool, a bash command or a write to xd://propose", async () => {
	writeFileSync(join(artifacts, "local", "feature-plan.md"), invalidPlan);
	const result = await callHook("tool_call", { toolName: "propose", input: { title: "feature" } }) as { block: boolean; reason: string };
	expect(result.block).toBe(true);
	expect(result.reason).toContain("Task 1");
	expect(result.reason).toContain("local://feature-plan.md");
	const command = await callHook("tool_call", { toolName: "bash", input: { command: "cd repo && propose 'feature'" } }) as { block: boolean; reason: string };
	expect(command.block).toBe(true);
	expect(command.reason).toContain("Task 1");
	const writes = [{ path: "xd://propose", content: "feature\n" }, { path: "[xd://propose#1A2B]", content: "feature" }];
	for (const input of writes) {
		const result = await callHook("tool_call", { toolName: "write", input }) as { block: boolean; reason: string };
		expect(result.block).toBe(true);
		expect(result.reason).toContain("Task 1");
	}

	writeFileSync(join(artifacts, "local", "feature-plan.md"), validPlan);
	expect(await callHook("tool_call", { toolName: "propose", input: { title: "feature.md" } })).toBeUndefined();
	expect(await callHook("tool_call", { toolName: "bash", input: { command: "propose --title=feature" } })).toBeUndefined();
	expect(await callHook("tool_call", { toolName: "bash", input: { command: "propose --title feature" } })).toBeUndefined();
	for (const input of writes)
		expect(await callHook("tool_call", { toolName: "write", input })).toBeUndefined();
});

test("propose blocks a debug plan without a required section", async () => {
	writeFileSync(join(artifacts, "local", "bug-plan.md"), incompleteDebugPlan);
	const result = await callHook("tool_call", { toolName: "propose", input: { title: "bug" } });
	expect(result).toEqual({
		block: true,
		reason: [
			"Delivery debug plan check failed for local://bug-plan.md:",
			"- Debug plan: add a '## Reproduction' section.",
			"Fix these sections in the plan file, then submit the slug to `propose` again.",
		].join("\n"),
	});
});

test("a bash command that runs propose in a form the check cannot read is blocked; other commands pass", async () => {
	writeFileSync(join(artifacts, "local", "feature-plan.md"), validPlan);
	const unreadable = ["propose feature; propose other", `propose -j '{"title": "feature"}'`, "propose @title.txt", "propose", "propose $SLUG", 'propose "$(cat title.txt)"', "propose `cat title.txt`", 'propose --title="$SLUG"'];
	for (const command of unreadable) {
		const result = await callHook("tool_call", { toolName: "bash", input: { command } }) as { block: boolean; reason: string };
		expect(result.block).toBe(true);
		expect(result.reason).toContain("run `propose <slug>` as a command of its own");
	}
	for (const command of ["echo 'propose feature'", "git log --grep propose", "ls"])
		expect(await callHook("tool_call", { toolName: "bash", input: { command } })).toBeUndefined();
	const write = await callHook("tool_call", { toolName: "write", input: { path: "xd://propose" } }) as { block: boolean; reason: string };
	expect(write.block).toBe(true);
	expect(write.reason).toContain("run `propose <slug>` as a command of its own");
	expect(await callHook("tool_call", { toolName: "write", input: { path: "README.md", content: "feature" } })).toBeUndefined();
	expect(await callHook("tool_call", { toolName: "write", input: { path: "xd://plan_review", content: '{"title": "feature"}' } })).toBeUndefined();
	expect(notifications).toEqual([]);
});

test("in a git repository the task format joins OMP's plan-mode instructions, also without a mode_change entry", async () => {
	const planMode = { role: "custom", customType: PLAN_MODE_CONTEXT_MESSAGE_TYPE, content: "Plan mode active.", display: false, timestamp: 1 };
	const user = { role: "user", content: "Plan the change.", timestamp: 2 };
	const result = (await callHook("context", { messages: [planMode, user] })) as { messages: { content: unknown }[] };
	expect(result.messages[0].content).toStartWith("Plan mode active.\n\n# Delivery plans\n");
	expect(result.messages[0].content).toContain("# Planning or debugging");
	expect(result.messages[0].content).toContain("When the request says which plan to write");
	expect(result.messages[1]).toEqual(user);
	expect(await callHook("context", { messages: [user] })).toBeUndefined();
	rmSync(join(root, ".git"), { recursive: true });
	expect(await callHook("context", { messages: [planMode, user] })).toBeUndefined();
});

test("plan-mode instructions a plan approval follows get no task format and no git call; a later planning cycle's get it", async () => {
	const commands: string[][] = [];
	const realExec = execute;
	execute = async (command, args, options) => {
		commands.push([command, ...args]);
		return realExec(command, args, options);
	};
	// OMP before 19.2.0 keeps plan-mode instructions in the context after approval.
	const planMode = { role: "custom", customType: PLAN_MODE_CONTEXT_MESSAGE_TYPE, content: "Plan mode active.", display: false, timestamp: 1 };
	const user = { role: "user", content: "Plan the change.", timestamp: 2 };
	const prompt = approvedPlanPrompt.replaceAll("{{planFilePath}}", "local://feature-plan.md").replace("{{planContent}}", validPlan);
	const approval = { role: "user", content: [{ type: "text", text: prompt }], timestamp: 3 };
	expect(await callHook("context", { messages: [planMode, user, approval] })).toBeUndefined();
	// OMP's interactive approval sends the same prompt as a synthetic developer message.
	expect(await callHook("context", { messages: [planMode, user, { ...approval, role: "developer", synthetic: true }] })).toBeUndefined();
	expect(commands).toEqual([]);
	const replan = { ...planMode, timestamp: 4 };
	const next = { role: "user", content: "Plan the next request.", timestamp: 5 };
	const result = (await callHook("context", { messages: [planMode, user, { ...approval, content: prompt }, replan, next] })) as { messages: { content: unknown }[] };
	expect(result.messages.slice(0, 3)).toEqual([planMode, user, { ...approval, content: prompt }]);
	expect(result.messages[3].content).toStartWith("Plan mode active.\n\n# Delivery plans\n");
	expect(result.messages[4]).toEqual(next);
});

test("propose warns when the plan file is missing or the router fails, but allows the proposal", async () => {
	const event = { toolName: "propose", input: { title: "feature" } };
	expect(await callHook("tool_call", event)).toBeUndefined();
	expect(notifications[0]).toContain("Delivery plan check skipped: plan file not found");
	expect(notificationLevels[0]).toBe("warning");

	writeFileSync(join(artifacts, "local", "feature-plan.md"), Buffer.from([0xff]));
	expect(await callHook("tool_call", event)).toBeUndefined();
	expect(notifications[1]).toContain("Delivery plan check skipped:");
	expect(notifications[1]).toContain("route_task.py");
	expect(notificationLevels[1]).toBe("warning");
});

test("nonzero process codes do not accept a repository or a router result", async () => {
	const event = { toolName: "propose", input: { title: "feature" } };
	writeFileSync(join(artifacts, "local", "feature-plan.md"), invalidPlan);
	const realExec = execute;
	execute = async (command, args, options) => {
		const result = await realExec(command, args, options);
		return command === "python3" ? { ...result, code: 1 } : result;
	};
	expect(await callHook("tool_call", event)).toBeUndefined();
	expect(notifications[0]).toContain("Delivery plan check skipped: router failed");

	execute = async () => ({ stdout: root, stderr: "", code: 1, killed: false });
	expect(await callHook("tool_call", event)).toBeUndefined();
	expect(notifications).toHaveLength(1);
});

test("approved OMP prompt hands an existing task plan to delivery", async () => {
	const url = "local://feature-plan.md";
	writeFileSync(join(artifacts, "local", "feature-plan.md"), validPlan);
	const prompt = approvedPlanPrompt.replaceAll("{{planFilePath}}", url).replace("{{planContent}}", validPlan);
	const result = await callHook("before_agent_start", { prompt, systemPrompt: [] }) as { message: { customType: string; content: string } };
	expect(result.message.customType).toBe("delivery-run");
	expect(result.message.content).toContain(`PLAN_SOURCE: ${url}`);
	expect(result.message.content).toContain(`PLAN_FILE: ${join(artifacts, "local", "feature-plan.md")}`);
	expect(notifications).toContain("Delivery: 1 task(s) — starting the delivery run.");
});

test("approved OMP prompt hands a debug plan to the debug run", async () => {
	const url = "local://bug-plan.md";
	const file = join(artifacts, "local", "bug-plan.md");
	writeFileSync(file, debugPlan);
	const prompt = approvedPlanPrompt.replaceAll("{{planFilePath}}", url).replace("{{planContent}}", debugPlan);
	const result = await callHook("before_agent_start", { prompt, systemPrompt: [] }) as { message: { customType: string; content: string; display: boolean; attribution: string } };
	expect(result?.message.customType).toBe("delivery-debug-run");
	expect(result.message.content).toContain("`read skill://delivery:debugging`");
	expect(result.message.content).toContain(`- DEBUG_SOURCE: ${url}\n`);
	expect(result.message.content).toContain(`- PLAN_FILE: ${file}\n`);
	expect(result.message.display).toBe(true);
	expect(result.message.attribution).toBe("agent");
	expect(notifications).toEqual(["Delivery: debug plan — starting the debug run."]);
	expect(notificationLevels).toEqual(["info"]);
});

test("approval warns and skips a debug plan with errors", async () => {
	const url = "local://bug-plan.md";
	writeFileSync(join(artifacts, "local", "bug-plan.md"), incompleteDebugPlan);
	const prompt = approvedPlanPrompt.replaceAll("{{planFilePath}}", url).replace("{{planContent}}", incompleteDebugPlan);
	expect(await callHook("before_agent_start", { prompt, systemPrompt: [] })).toBeUndefined();
	expect(notifications).toEqual([
		`Delivery skipped: ${url} is a debug plan with errors: Debug plan: add a '## Reproduction' section. The plan runs without the debug run.`,
	]);
	expect(notificationLevels).toEqual(["warning"]);
});

test("approved task-free plan does not start delivery", async () => {
	const url = "local://research-plan.md";
	writeFileSync(join(artifacts, "local", "research-plan.md"), "# Research\nNo files change.\n");
	const prompt = approvedPlanPrompt.replaceAll("{{planFilePath}}", url).replace("{{planContent}}", "# Research");
	expect(await callHook("before_agent_start", { prompt, systemPrompt: [] })).toBeUndefined();
	expect(notifications).toEqual([]);
});

test("approval warns when the plan file is missing", async () => {
	const url = "local://gone-plan.md";
	const prompt = approvedPlanPrompt.replaceAll("{{planFilePath}}", url).replace("{{planContent}}", validPlan);
	expect(await callHook("before_agent_start", { prompt, systemPrompt: [] })).toBeUndefined();
	expect(notifications[0]).toContain("Delivery skipped: plan file not found for local://gone-plan.md");
	expect(notificationLevels[0]).toBe("warning");
});

test("approval warns when the router fails", async () => {
	const url = "local://feature-plan.md";
	writeFileSync(join(artifacts, "local", "feature-plan.md"), validPlan);
	const prompt = approvedPlanPrompt.replaceAll("{{planFilePath}}", url).replace("{{planContent}}", validPlan);
	const realExec = execute;
	execute = async (command, args, options) => {
		const result = await realExec(command, args, options);
		return command === "python3" ? { ...result, code: 1 } : result;
	};
	expect(await callHook("before_agent_start", { prompt, systemPrompt: [] })).toBeUndefined();
	expect(notifications[0]).toContain("Delivery skipped: plan check failed for local://feature-plan.md");
});

test("propose blocks a plan whose only task heading is malformed", async () => {
	const badPlan = "# Plan\n\n### Task 1 - Docs\n**Files:**\n- Modify: `README.md`\n";
	writeFileSync(join(artifacts, "local", "bad-plan.md"), badPlan);
	const result = await callHook("tool_call", { toolName: "propose", input: { title: "bad" } }) as { block: boolean; reason: string };
	expect(result.block).toBe(true);
	expect(result.reason).toContain("Invalid task heading");
});

test("approval warns and skips a plan whose only task heading is malformed", async () => {
	const url = "local://bad-plan.md";
	const badPlan = "# Plan\n\n### Task 1 - Docs\n**Files:**\n- Modify: `README.md`\n";
	writeFileSync(join(artifacts, "local", "bad-plan.md"), badPlan);
	const prompt = approvedPlanPrompt.replaceAll("{{planFilePath}}", url).replace("{{planContent}}", badPlan);
	expect(await callHook("before_agent_start", { prompt, systemPrompt: [] })).toBeUndefined();
	expect(notifications[0]).toContain("has no valid task heading");
	expect(notifications[0]).toContain("Invalid task heading");
	expect(notificationLevels[0]).toBe("warning");
});
