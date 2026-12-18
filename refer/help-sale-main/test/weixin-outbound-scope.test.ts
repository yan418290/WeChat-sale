import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { mkdtempSync, mkdirSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import type { DatabaseSync } from "node:sqlite";
import { openDatabase } from "../backend/db/database.js";
import { config } from "../backend/env.js";
import { listCustomers } from "../backend/integrations_pi/tables/crm/customers.js";
import { upsertConversation } from "../backend/integrations_pi/tables/crm/conversations.js";
import { upsertCustomer } from "../backend/integrations_pi/tables/crm/customers.js";
import { upsertSalesperson, upsertStore } from "../backend/integrations_pi/tables/sales/stores.js";
import { adminScope } from "../backend/services/data-scope-sql.js";
import type { DataScope } from "../backend/services/routes/helpers.js";
import { resolveWeixinOwner } from "../tools_system/weixin_send/main.js";

/** 微信出站身份口径 + 客户会话数按归属收敛。 */

const originalAccountId = config.weixinAccountId;
const originalToken = config.weixinToken;
const member = (ownerId: string, salesId: string): DataScope => ({ all: false, ownerId, salesId, denySales: false });

describe("微信出站身份按账号选机器人", () => {
	let dir: string;

	beforeEach(() => {
		(config as { weixinAccountId: string }).weixinAccountId = "";
		(config as { weixinToken: string }).weixinToken = "";
		dir = mkdtempSync(path.join(tmpdir(), "wx-owner-"));
	});

	afterEach(() => {
		rmSync(dir, { recursive: true, force: true });
		(config as { weixinAccountId: string }).weixinAccountId = originalAccountId;
		(config as { weixinToken: string }).weixinToken = originalToken;
	});

	const slots = (...ids: string[]) => {
		for (const id of ids) mkdirSync(path.join(dir, "weixin", "owners", id), { recursive: true });
	};

	it("成员固定用自己的机器人,参数里指定别人会被拒绝", () => {
		slots("u1", "u2");
		expect(resolveWeixinOwner(dir, member("u1", "s1"))).toEqual({ ownerId: "u1" });
		expect(resolveWeixinOwner(dir, member("u1", "s1"), "u2")).toHaveProperty("error");
	});

	it("未开登录/管理员:只有一个已登录机器人时自动选中", () => {
		slots("u-admin");
		expect(resolveWeixinOwner(dir, adminScope())).toEqual({ ownerId: "u-admin" });
	});

	it("多个机器人且无账号归属时必须显式指定,不静默用 default", () => {
		slots("u1", "u2");
		const result = resolveWeixinOwner(dir, adminScope());
		expect(result).toHaveProperty("error");
		expect((result as { error: string }).error).toContain("ownerId");
		expect(resolveWeixinOwner(dir, adminScope(), "u2")).toEqual({ ownerId: "u2" });
	});

	it("没有任何已登录机器人时提示先扫码", () => {
		expect((resolveWeixinOwner(dir, adminScope()) as { error: string }).error).toContain("扫码登录");
	});

	it("部署级单一机器人时共用配置账号,但成员仍不能伪造他人身份", () => {
		(config as { weixinAccountId: string }).weixinAccountId = "bot-global";
		(config as { weixinToken: string }).weixinToken = "token-global";
		expect(resolveWeixinOwner(dir, adminScope())).toEqual({ ownerId: "default" });
		expect(resolveWeixinOwner(dir, member("u1", "s1"), "u2")).toHaveProperty("error");
	});
});

describe("客户列表的会话数按归属收敛", () => {
	let db: DatabaseSync;
	let salesA: string;
	let salesB: string;
	let customerId: string;

	beforeEach(() => {
		db = openDatabase(":memory:");
		const store = upsertStore(db, { name: "甲店" });
		salesA = upsertSalesperson(db, { storeId: store.id, name: "销售甲" }).id;
		salesB = upsertSalesperson(db, { storeId: store.id, name: "销售乙" }).id;
		customerId = upsertCustomer(db, { key: "cust-shared", name: "共享客户" }).id;
		// 同一客户:A 有 2 条会话、B 有 1 条
		for (const [i, sid] of [["1", salesA], ["2", salesA], ["3", salesB]] as const) {
			upsertConversation(db, { id: `conv-${i}`, customerId, salesId: sid, storeId: store.id });
		}
	});

	afterEach(() => db.close());

	it("成员只数自己的会话,不会看到其它销售的会话总量", () => {
		const rows = listCustomers(db, 100, member("u1", salesA));
		expect(rows).toHaveLength(1);
		expect(rows[0].conversationCount).toBe(2);
		const other = listCustomers(db, 100, member("u2", salesB));
		expect(other[0].conversationCount).toBe(1);
	});

	it("管理员仍是全量口径;未绑销售身份 fail-closed 返回空", () => {
		expect(listCustomers(db, 100, adminScope())[0].conversationCount).toBe(3);
		expect(listCustomers(db, 100, { all: false, ownerId: "u3", denySales: true })).toEqual([]);
	});
});
