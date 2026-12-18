import { afterEach, beforeEach, describe, expect, it } from "vitest";
import type { DatabaseSync } from "node:sqlite";
import { openDatabase } from "../backend/db/database.js";
import { clearCachedTables, putCachedTable, tableOwnerKey, touchCachedTable } from "../tools_system/_shared/table-cache.js";
import { execute as tableGenerate } from "../tools_system/table_generate/main.js";
import { chartOptionViolation } from "../tools_system/chart_generate/main.js";
import { PAGINATED_TOOLS, executeToolPage } from "../backend/services/tool-pagination.js";
import { setCapabilityEnabled } from "../backend/integrations_pi/tables/agents/capabilities.js";
import { adminScope } from "../backend/services/data-scope-sql.js";

/** 表格分页 / 图表规模上限 / 翻页入口的工具级授权。 */

let db: DatabaseSync;
beforeEach(() => { db = openDatabase(":memory:"); });
afterEach(() => { db.close(); clearCachedTables(); });

describe("表格分页:服务端缓存", () => {
	const rows = Array.from({ length: 25 }, (_, i) => ({ name: `车型${i + 1}`, price: `${20 + i}万` }));

	it("首次生成返回 tableId,翻页只传 tableId 也能拿到同一份数据", () => {
		const first = tableGenerate({ db: null, scope: adminScope() },{ title: "车型", rows, chartType: "table", page: 1 });
		const det1 = first.details as { tableId: string; page: number; totalPages: number; totalRows: number };
		expect(det1.totalRows).toBe(25);
		expect(det1.totalPages).toBe(3);
		expect(typeof det1.tableId).toBe("string");

		// 模拟前端翻页:只回传 tableId + page(不再带 rows)
		const second = tableGenerate({ db: null, scope: adminScope() },{ tableId: det1.tableId, page: 3 });
		const det2 = second.details as { tableId: string; page: number; totalRows: number };
		expect(det2.page).toBe(3);
		expect(det2.totalRows).toBe(25);
		expect(det2.tableId).toBe(det1.tableId);
		const text = (second.content[0] as { text: string }).text;
		expect(text).toContain("车型25");
		expect(text).toContain("第 3/3 页");
	});

	it("缓存里没有的 tableId 明确报过期,不静默返回空表", () => {
		const out = tableGenerate({ db: null, scope: adminScope() },{ tableId: "not-exist", page: 2 });
		expect((out.details as { expired?: boolean }).expired).toBe(true);
		expect((out.content[0] as { text: string }).text).toContain("已过期");
	});

	it("缓存命中会续期(连续翻页不会中途过期)", () => {
		const id = putCachedTable({ rows }, adminScope());
		expect(touchCachedTable(id, adminScope())?.rows).toHaveLength(25);
		expect(touchCachedTable(id, adminScope())?.rows).toHaveLength(25);
	});
});

describe("表格分页:缓存归属校验(越权回归)", () => {
	const rows = [{ name: "张三", phone: "13800000001" }];
	const member = (ownerId: string, salesId: string | undefined = "s1") =>
		({ all: false, ownerId, salesId, denySales: !salesId } as const);

	it("不同账号的 tableId 互相取不到(返回 undefined,不泄露 id 是否存在)", () => {
		const id = putCachedTable({ rows }, member("u1"));
		expect(touchCachedTable(id, member("u1"))?.rows).toEqual(rows);
		expect(touchCachedTable(id, member("u2"))).toBeUndefined();
		expect(touchCachedTable(id, adminScope())).toBeUndefined();
	});

	it("同账号但销售身份变化 / denySales / 缺 scope 都取不到旧表格", () => {
		const id = putCachedTable({ rows }, member("u1", "s1"));
		expect(touchCachedTable(id, member("u1", "s2"))).toBeUndefined();
		// 显式构造未绑销售身份的 scope(helper 的默认参数会把 undefined 回填成 "s1")
		expect(touchCachedTable(id, { all: false, ownerId: "u1", denySales: true })).toBeUndefined();
		expect(touchCachedTable(id, undefined)).toBeUndefined();
		expect(touchCachedTable(id, member("u1", "s1"))?.rows).toEqual(rows);
	});

	it("管理员 / 本地个人库共享 all 签名,但缺 scope 绝不退化成 all", () => {
		expect(tableOwnerKey(adminScope())).toBe("__all__");
		expect(tableOwnerKey(undefined)).not.toBe(tableOwnerKey(adminScope()));
		const id = putCachedTable({ rows }, adminScope());
		expect(touchCachedTable(id, undefined)).toBeUndefined();
		expect(touchCachedTable(id, adminScope())?.rows).toEqual(rows);
	});

	it("翻页工具拿别人的 tableId 只得到过期提示,不返回任何行", () => {
		const victimId = putCachedTable({ rows }, member("u1"));
		const out = tableGenerate({ db: null, scope: member("u2") }, { tableId: victimId, page: 1 });
		expect((out.details as { expired?: boolean }).expired).toBe(true);
		expect((out.details as { totalRows?: number }).totalRows).toBeUndefined();
		const text = (out.content[0] as { text: string }).text;
		expect(text).not.toContain("13800000001");
		expect(text).toContain("已过期");
	});
});

describe("图表规模上限", () => {
	it("系列数与数据点数超限被拒", () => {
		expect(chartOptionViolation({ series: Array.from({ length: 21 }, () => ({ type: "bar", data: [1] })) })).toContain("系列过多");
		expect(chartOptionViolation({ series: [{ type: "bar", data: Array.from({ length: 2001 }, () => 1) }] })).toContain("数据点过多");
		expect(chartOptionViolation({ dataset: { source: Array.from({ length: 5001 }, () => [1]) } })).toContain("dataset 行数过多");
	});

	it("配置过大被拒;正常配置放行", () => {
		expect(chartOptionViolation({ series: [{ type: "bar", data: [1, 2] }], graphic: "x".repeat(200_001) })).toContain("过大");
		expect(chartOptionViolation({ series: [{ type: "bar", data: [1, 2] }] })).toBeUndefined();
	});
});

describe("翻页入口的授权与白名单", () => {
	it("白名单与前端一致(含 playbook_check)", () => {
		expect([...PAGINATED_TOOLS].sort()).toEqual(["conversation_query", "customer_query", "excel", "playbook_check", "table_generate", "vehicle_query"]);
	});

	it("非白名单工具直接拒绝", async () => {
		await expect(executeToolPage({ db, scope: adminScope() }, "terminal", { page: 1 })).rejects.toThrow(/不支持手动翻页/);
	});

	it("被能力开关停用的工具不能借翻页执行(与 agent 侧同一套策略)", async () => {
		setCapabilityEnabled(db, "table_generate", false);
		await expect(executeToolPage({ db, scope: adminScope() }, "table_generate", { tableId: "x", page: 1 })).rejects.toThrow(/未启用/);
	});
});