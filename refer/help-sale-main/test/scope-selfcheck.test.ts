import { describe, expect, it } from "vitest";
import { inspectToolSource, runScopeSelfcheck, SCOPE_MARKER_LIST } from "../backend/services/scope-selfcheck.js";

/**
 * §9 测试缺口:启动自检自身。
 * 自检做的是纯静态源码扫描,历史上因为「注释里的表名 / 返回对象键」误报过 6 条,
 * 这里把这些判定固化为单测,并对真实工具目录做一次零误报断言。
 */

describe("inspectToolSource:只认真正的业务数据访问", () => {
	it("SQL 关键字后跟业务表名 → 命中", () => {
		expect(inspectToolSource('db.prepare("SELECT * FROM customers WHERE id = ?")').touchesBusinessData).toBe(true);
		expect(inspectToolSource("UPDATE `next_step_tasks` SET status = ?").touchesBusinessData).toBe(true);
	});

	it("注释里提到表名、返回对象的同名键都不算命中", () => {
		expect(inspectToolSource("// 别把 agent_events 撑爆\nconst x = 1;").touchesBusinessData).toBe(false);
		expect(inspectToolSource("/* FROM customers */\nreturn { customers: [] };").touchesBusinessData).toBe(false);
	});

	it("业务仓储 import 命中;缓存工具与公共仓储不算", () => {
		expect(inspectToolSource('import { x } from "../../integrations_pi/tables/crm/customers.js";').touchesBusinessData).toBe(true);
		expect(inspectToolSource('import { x } from "../../integrations_pi/tables/crm/messages.js";').touchesBusinessData).toBe(false);
		expect(inspectToolSource('import { x } from "../../integrations_pi/tables/knowledge/documents.js";').touchesBusinessData).toBe(false);
	});

	it("scope 接线标记按实现原文判断", () => {
		expect(SCOPE_MARKER_LIST).toContain("ctx.scope");
		expect(inspectToolSource("const s = ctx.scope;").hasScopeMarker).toBe(true);
		expect(inspectToolSource("const s = scopeWhere(scope);").hasScopeMarker).toBe(true);
		expect(inspectToolSource('db.prepare("SELECT 1")').hasScopeMarker).toBe(false);
	});
});

describe("runScopeSelfcheck:真实工具目录", () => {
	it("声明 requiresScope 的工具全部已接线,反向扫描零误报", () => {
		const result = runScopeSelfcheck();
		expect(result.checked).toBeGreaterThanOrEqual(10);
		expect(result.missing).toEqual([]);
	});
});
