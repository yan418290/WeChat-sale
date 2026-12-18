import { describe, expect, it } from "vitest";
import { openDatabase } from "../backend/db/database.js";
import { adminScope } from "../backend/services/data-scope-sql.js";
import { listKanbanCards } from "../backend/services/routes/agent/kanban.js";
import { execute as subagentsTool } from "../tools_system/subagents/main.js";

/**
 * 子代理建卡按会话落位:只认宿主注入的 ctx.threadId,不再回退 default、也不接受 params.threadId。
 * ctx.scope 是必填契约(生产由 external-tools wrapper 注入),测试显式给管理员视角。
 */
const ctx = (db: unknown, threadId?: string) =>
	({ db, scope: adminScope(), ...(threadId ? { threadId } : {}) }) as any;

describe("subagents 工具:卡按会话落位与越权防护", () => {
	it("传入 ctx.threadId 时卡落在该会话,default 里没有", () => {
		const db = openDatabase(":memory:");
		subagentsTool(ctx(db, "th-9"), { op: "create", title: "查成交", goal: "统计上周成交" });
		expect(listKanbanCards(db, { threadId: "th-9" })).toHaveLength(1);
		expect(listKanbanCards(db, { threadId: "default" })).toHaveLength(0);
		db.close();
	});

	it("拿不到会话上下文时短路不建卡(不再回退 default)", () => {
		const db = openDatabase(":memory:");
		subagentsTool(ctx(db), { op: "create", title: "查客户", goal: "列出客户" });
		expect(listKanbanCards(db, { threadId: "default" })).toHaveLength(0);
		expect(listKanbanCards(db)).toHaveLength(0);
		db.close();
	});

	it("params.threadId 不能覆盖 ctx.threadId(防跨会话越权)", () => {
		const db = openDatabase(":memory:");
		subagentsTool(ctx(db, "th-9"), { op: "create", threadId: "th-other", title: "查客户", goal: "列出客户" });
		expect(listKanbanCards(db, { threadId: "th-9" })).toHaveLength(1);
		expect(listKanbanCards(db, { threadId: "th-other" })).toHaveLength(0);
		db.close();
	});

	it("denySales 身份一律短路,不产生任何卡片", () => {
		const db = openDatabase(":memory:");
		subagentsTool(
			{ db, scope: { all: false, denySales: true }, threadId: "th-9" } as any,
			{ op: "create", title: "查客户", goal: "列出客户" },
		);
		expect(listKanbanCards(db)).toHaveLength(0);
		db.close();
	});
});
