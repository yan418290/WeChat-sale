import { afterEach, beforeEach, describe, expect, it } from "vitest";
import type { DatabaseSync } from "node:sqlite";
import { openDatabase } from "../backend/db/database.js";
import { getCustomer, listCustomers, upsertCustomer } from "../backend/integrations_pi/tables/crm/customers.js";

let db: DatabaseSync;

beforeEach(() => {
	db = openDatabase(":memory:");
});

afterEach(() => db.close());

describe("customers", () => {
	it("upsert 新建客户", () => {
		const row = upsertCustomer(db, { key: "c_001", name: "王经理", company: "苏州智造" });
		expect(row.id).toBeTruthy();
		expect(getCustomer(db, "c_001")?.company).toBe("苏州智造");
	});

	it("同 key 重复 upsert 不产生新行", () => {
		upsertCustomer(db, { key: "c_001", stage: "A" });
		const again = upsertCustomer(db, { key: "c_001", stage: "B" });
		const rows = db.prepare("SELECT COUNT(*) AS n FROM customers").get() as { n: number };
		expect(rows.n).toBe(1);
		expect(again.stage).toBe("B");
	});

	it("同 key 的 upsert 只有一条记录", () => {
		upsertCustomer(db, { key: "c_001" });
		upsertCustomer(db, { key: "c_001" });
		expect(db.prepare("SELECT COUNT(*) AS n FROM customers").get()).toEqual({ n: 1 });
	});

	it("upsert 支持客户联系方式(phone)更新", () => {
		const first = upsertCustomer(db, { key: "c_ph", name: "王经理", phone: "13700000000" });
		expect(getCustomer(db, "c_ph")?.phone).toBe("13700000000");
		const again = upsertCustomer(db, { key: "c_ph", name: "王经理", phone: "13800000000" });
		expect(again.phone).toBe("13800000000");
	});


	it("listCustomers 返回客户清单(电话/阶段/会话数,按最近更新时间排序)", () => {
		const a = upsertCustomer(db, { key: "c_a", name: "王总", phone: "13700000001", stage: "洽谈中" });
		const b = upsertCustomer(db, { key: "c_b", name: "李总", phone: "13700000002", stage: "成交" });
		// 排序口径是"最近更新在前":把 c_a 的 updated_at 明确写晚一点,避免同毫秒导致顺序不稳定
		db.prepare("UPDATE customers SET updated_at = ? WHERE key = 'c_a'").run(new Date(Date.now() + 1000).toISOString());
		db.prepare("INSERT INTO conversations (id, customer_id, sales_name, channel, message_count) VALUES (?,?,?,?,?)")
			.run("conv-a", a.id, "李销售", "chat", 3);
		const rows = listCustomers(db, 50);
		expect(rows).toHaveLength(2);
		expect(rows[0].key).toBe("c_a");
		expect(rows[0].name).toBe("王总");
		expect(rows[0].phone).toBe("13700000001");
		expect(rows[0].conversationCount).toBe(1);
	});

	it("upsert 支持地区来源与备注字段", () => {
		const row = upsertCustomer(db, { key: "c_region", name: "李雷", region: "苏州", notes: "高意向" });
		expect(row.region).toBe("苏州");
		expect(row.notes).toBe("高意向");
		const again = upsertCustomer(db, { key: "c_region", region: "上海" });
		expect(again.region).toBe("上海");
		expect(again.notes).toBe("高意向");
		const brief = listCustomers(db, 50).find((c) => c.key === "c_region");
		expect(brief?.region).toBe("上海");
	});
});
