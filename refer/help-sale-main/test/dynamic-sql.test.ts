import { afterEach, beforeEach, describe, expect, it } from "vitest";
import type { DatabaseSync } from "node:sqlite";
import { openDatabase } from "../backend/db/database.js";
import { createAutomationJob, listAutomationJobs } from "../backend/integrations_pi/tables/automation/jobs.js";
import { listKeywords } from "../backend/integrations_pi/tables/knowledge/keywords.js";
import { listReflectionCases } from "../backend/integrations_pi/tables/analysis/reflections.js";
import { listDeals, getStoreOverview } from "../backend/integrations_pi/tables/sales/stores.js";
import { listTasks } from "../backend/integrations_pi/tables/sales/tasks.js";
import { queryConsoleLogs } from "../backend/services/console-logs.js";

/**
 * 动态 WHERE 的仓库方法:过滤条件为空时 SQL 仍然必须合法。
 *
 * 为什么单独测:这些方法把条件拼进模板串(`WHERE ${conds.join(" AND ")}`),
 * 过滤条件为空时很容易拼出 `WHERE  ORDER BY` 这种残句(过去的租户条件恰好掩盖了这类问题)。
 * 这里对每个方法都跑一次"不带任何过滤"的调用 —— 正是最容易出问题的形态。
 */

let db: DatabaseSync;
beforeEach(() => { db = openDatabase(":memory:"); });
afterEach(() => db.close());

describe("动态 WHERE:空过滤条件也必须合法", () => {
	it("listAutomationJobs(enabledOnly) 带/不带过滤都能查", () => {
		createAutomationJob(db, { name: "任务A", scheduleType: "daily", scheduleTime: "09:00", action: { kind: "notify" } });
		expect(listAutomationJobs(db)).toHaveLength(1);
		expect(listAutomationJobs(db, true)).toHaveLength(1);
	});

	it("listKeywords / listReflectionCases / listTasks / listDeals 空过滤可用", () => {
		expect(listKeywords(db, {}).items).toEqual([]);
		expect(listReflectionCases(db, {})).toEqual([]);
		expect(listTasks(db, {})).toEqual([]);
		expect(listDeals(db, {})).toEqual([]);
	});

	it("getStoreOverview 无门店/无数据也返回零值", () => {
		const ov = getStoreOverview(db, {});
		expect(ov.visits).toBe(0);
		expect(ov.deals).toBe(0);
		expect(ov.store).toBeNull();
	});

	it("queryConsoleLogs 两个类别的动态条件都能跑", () => {
		expect(queryConsoleLogs(db, ".", { category: "agent" })).toEqual([]);
		expect(queryConsoleLogs(db, ".", { category: "notification" })).toEqual([]);
	});
});