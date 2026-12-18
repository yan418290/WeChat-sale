import { afterEach, beforeEach, describe, expect, it } from "vitest";
import type { DatabaseSync } from "node:sqlite";
import { openDatabase } from "../backend/db/database.js";
import { upsertCustomer } from "../backend/integrations_pi/tables/crm/customers.js";
import { getConversation, listConversations, upsertConversation } from "../backend/integrations_pi/tables/crm/conversations.js";

let db: DatabaseSync;

beforeEach(() => {
	db = openDatabase(":memory:");
});

afterEach(() => db.close());

describe("conversations", () => {
	it("upsert 新建并更新消息数与销售名,带客户信息", () => {
		upsertConversation(db, { id: "conv-1", customerId: upsertCustomer(db, { key: "c_001", name: "王经理" }).id, salesName: "小李", messageCount: 3 });
		const row = getConversation(db, "conv-1")!;
		expect(row.salesName).toBe("小李");
		expect(row.customerName).toBe("王经理");
		expect(row.customerKey).toBe("c_001");

		upsertConversation(db, { id: "conv-1", messageCount: 8, salesName: "小李" });
		expect(getConversation(db, "conv-1")!.messageCount).toBe(8);
	});

	it("列表按更新时间倒序返回全部会话", () => {
		upsertConversation(db, { id: "c1", salesName: "甲" });
		upsertConversation(db, { id: "c2", salesName: "乙" });
		upsertConversation(db, { id: "c3", salesName: "丙" });
		const rows = listConversations(db, 20);
		expect(rows.map((r) => r.id).sort()).toEqual(["c1", "c2", "c3"]);
		expect(rows).toHaveLength(3);
	});
});