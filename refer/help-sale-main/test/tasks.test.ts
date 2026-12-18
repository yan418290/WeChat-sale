import { afterEach, beforeEach, describe, expect, it } from "vitest";
import type { DatabaseSync } from "node:sqlite";
import { openDatabase } from "../backend/db/database.js";
import { upsertCustomer } from "../backend/integrations_pi/tables/crm/customers.js";
import { createTask, listTasks, setTaskStatus, type TaskRecord } from "../backend/integrations_pi/tables/sales/tasks.js";

let db: DatabaseSync;
let customerId: string;

beforeEach(() => {
	db = openDatabase(":memory:");
	customerId = upsertCustomer(db, { key: "c_001", name: "王经理" }).id;
});

afterEach(() => db.close());

describe("tasks", () => {
	it("创建后读回字段完整", () => {
		const task = createTask(db, {
			customerId,
			analysisId: "an-1",
			action: "发送价格方案",
			dueAt: "2026-09-01T08:00:00Z",
		});
		expect(task.id).toBeTruthy();
		expect(task.status).toBe("pending");
		expect(task.dueAt).toBe("2026-09-01T08:00:00Z");
	});

	it("按 due_before 过滤到期任务", () => {
		createTask(db, { customerId, action: "早任务", dueAt: "2026-08-01T08:00:00Z" });
		createTask(db, { customerId, action: "晚任务", dueAt: "2026-12-01T08:00:00Z" });
		createTask(db, { customerId, action: "无期限任务" });
		const due = listTasks(db, { status: "pending", dueBefore: "2026-09-01T00:00:00Z" });
		expect(due.map((t: TaskRecord) => t.action).slice().sort()).toEqual(["无期限任务", "早任务"]);
	});

	it("完成状态变更并记录时间", () => {
		const task = createTask(db, { customerId, action: "发案例" });
		const done = setTaskStatus(db, task.id, "done");
		expect(done?.status).toBe("done");
		expect(done?.completedAt).toBeTruthy();
	});

	it("列表返回全部任务", () => {
		const other = upsertCustomer(db, { key: "c_999" });
		createTask(db, { customerId, action: "任务一" });
		createTask(db, { customerId: other.id, action: "任务二" });
		expect(listTasks(db, {})).toHaveLength(2);
	});

	it("列表返回客户标识", () => {
		createTask(db, { customerId, action: "回访" });
		const rows = listTasks(db, {  });
		expect(rows[0].customerKey).toBe("c_001");
		expect(rows[0].customerName).toBe("王经理");
	});
});