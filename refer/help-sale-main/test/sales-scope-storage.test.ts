import { afterEach, beforeEach, describe, expect, it } from "vitest";
import type { DatabaseSync } from "node:sqlite";
import { openDatabase } from "../backend/db/database.js";
import { upsertCustomer } from "../backend/integrations_pi/tables/crm/customers.js";
import { upsertConversation } from "../backend/integrations_pi/tables/crm/conversations.js";
import { getFunnelStats, listSilentCustomers } from "../backend/integrations_pi/tables/crm/funnel.js";
import { getStoreOverview, upsertStore, upsertSalesperson, createDeal } from "../backend/integrations_pi/tables/sales/stores.js";
import { getStorePerformance } from "../backend/services/routes/sales.js";

/**
 * 仓储层「按 salesId 收敛」回归:聚合值(COUNT/SUM)、明细(orders)、
 * 客户子集(漏斗/沉默客户)都必须在 SQL 层带上归属条件 —— 结果层脱敏对 COUNT(*) 无效。
 * 不传 salesId 时保持门店/全店原口径,保证 admin 行为不变。
 */

let db: DatabaseSync;
let storeId: string;
let salesA: string;
let salesB: string;
const now = new Date();

beforeEach(() => {
	db = openDatabase(":memory:");
	const store = upsertStore(db, { name: "甲店" });
	storeId = store.id;
	salesA = upsertSalesperson(db, { storeId: store.id, name: "销售甲" }).id;
	salesB = upsertSalesperson(db, { storeId: store.id, name: "销售乙" }).id;
	for (const [key, sid] of [["cust-a", salesA], ["cust-b", salesB]] as const) {
		const customer = upsertCustomer(db, { key, name: key });
		upsertConversation(db, { id: `conv-${key}`, customerId: customer.id, salesId: sid, storeId: store.id });
		createDeal(db, { storeId: store.id, salesId: sid, customerId: customer.id, amount: sid === salesA ? 100 : 200 });
	}
	// 让两条会话都足够"沉默",便于检验沉默客户列表的归属过滤
	db.prepare("UPDATE conversations SET updated_at = ?").run("2020-01-01T00:00:00.000Z");
});

afterEach(() => db.close());

describe("getStoreOverview:成员视角的聚合与明细同步收敛", () => {
	it("不传 salesId 保持门店口径(2 笔成交 / 2 个订单)", () => {
		const ov = getStoreOverview(db, { storeId });
		expect(ov.deals).toBe(2);
		expect(ov.amount).toBe(300);
		expect(ov.orders).toHaveLength(2);
	});

	it("传 salesId 时 COUNT/SUM/orders/daily 都只算自己的", () => {
		const ov = getStoreOverview(db, { storeId, salesId: salesA });
		expect(ov.deals).toBe(1);
		expect(ov.amount).toBe(100);
		expect(ov.orders).toHaveLength(1);
		expect(ov.orders[0].sales_id).toBe(salesA);
		expect(ov.daily).toHaveLength(1);
		expect(ov.daily[0].deals).toBe(1);
		expect(ov.daily[0].amount).toBe(100);
		// 会话 visits 也要同步收敛,否则转化率仍是全店口径
		expect(ov.visits).toBe(1);
	});
});

describe("getFunnelStats / listSilentCustomers:客户子集按会话归属推导", () => {
	it("带 storeId + salesId 时不再出现无 WHERE 的 AND 语法错误,且只统计自己的客户", () => {
		expect(getFunnelStats(db, storeId, now).total).toBe(2);
		const mine = getFunnelStats(db, storeId, now, salesA);
		expect(mine.total).toBe(1);
		expect(mine.stages.reduce((n, s) => n + s.count, 0)).toBe(1);
	});

	it("沉默客户只返回自己名下会话关联的客户", () => {
		expect(listSilentCustomers(db, 7, storeId, now)).toHaveLength(2);
		const mine = listSilentCustomers(db, 7, storeId, now, salesA);
		expect(mine).toHaveLength(1);
		expect(mine[0].key).toBe("cust-a");
	});
});

describe("getStorePerformance:成员只看到自己一行", () => {
	it("不传 salesId 是门店排名,传了只返回本人", () => {
		expect(getStorePerformance(db, storeId)).toHaveLength(2);
		const mine = getStorePerformance(db, storeId, undefined, undefined, salesA);
		expect(mine).toHaveLength(1);
		expect(mine[0].salesId).toBe(salesA);
		expect(mine[0].deals).toBe(1);
	});
});
