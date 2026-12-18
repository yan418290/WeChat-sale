import { beforeEach, describe, expect, it, vi } from "vitest";
import { openDatabase } from "../backend/db/database.js";
import { adminScope, denyScope } from "../backend/services/data-scope-sql.js";
import type { DataScope } from "../backend/services/routes/helpers.js";

/**
 * §9 测试缺口:工作流引擎 scope。
 * runWorkflowEngine 必须通过 loadExternalAgentTools 把当前登录态的 DataScope 注入所有步骤工具
 * —— 工作流是「一次请求内连续调用多个工具」的旁路,漏传就会绕开主链路的强制归属改写。
 * 这里拦截工具加载器,只验证注入的 scope(dryRun 不落库、不执行步骤)。
 */

vi.mock("../backend/services/external-tools.js", () => ({
	externalToolPaths: () => [],
	loadExternalAgentTools: async (_roots: unknown, ctx: { scope: DataScope }) => {
		const g = globalThis as unknown as { __wfScopeCapture?: DataScope[] };
		(g.__wfScopeCapture ??= []).push(ctx.scope);
		return [];
	},
}));

import { runWorkflowEngine } from "../backend/services/routes/workflows.js";

const captured = (): DataScope[] => (globalThis as unknown as { __wfScopeCapture: DataScope[] }).__wfScopeCapture;

const workflow = {
	id: "wf-scope-1",
	name: "探针工作流",
	steps: [{ name: "查客户", tool: "customer_query", params: { view: "list" } }],
} as never;

const member: DataScope = { all: false, ownerId: "U1", salesId: "S1", denySales: false };

beforeEach(() => {
	(globalThis as unknown as { __wfScopeCapture: DataScope[] }).__wfScopeCapture = [];
});

describe("runWorkflowEngine 把 scope 注入步骤工具", () => {
	it("member 视角原样下传", async () => {
		const db = openDatabase(":memory:");
		await runWorkflowEngine({ db, workflow, scope: member, dryRun: true });
		expect(captured()).toEqual([member]);
		db.close();
	});

	it("denySales 不退化成管理员视角", async () => {
		const db = openDatabase(":memory:");
		await runWorkflowEngine({ db, workflow, scope: denyScope(), dryRun: true });
		expect(captured().at(-1)).toEqual(denyScope());
		expect(captured().at(-1)!.all).toBe(false);
		db.close();
	});

	it("管理员视角放行,且 dryRun 不写执行记录", async () => {
		const db = openDatabase(":memory:");
		await runWorkflowEngine({ db, workflow, scope: adminScope(), dryRun: true });
		expect(captured()).toEqual([adminScope()]);
		const row = db.prepare("SELECT COUNT(*) AS n FROM workflow_runs").get() as { n: number };
		expect(row.n).toBe(0);
		db.close();
	});
});
