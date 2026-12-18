import { afterEach, beforeEach, describe, expect, it } from "vitest";
import type { DatabaseSync } from "node:sqlite";
import path from "node:path";
import type { FastifyInstance } from "fastify";
import { buildApp } from "../backend/app.js";
import { openDatabase } from "../backend/db/database.js";
import { openSessionStore, tmpDataDir, cleanupDataDir, type SessionStore } from "../backend/integrations_pi/sessions.js";
import { createMemoryReminderQueue } from "../backend/integrations_db/reminder-queue.js";
import { config } from "../backend/env.js";
import { upsertStore, upsertSalesperson, createDeal } from "../backend/integrations_pi/tables/sales/stores.js";
import { upsertCustomer } from "../backend/integrations_pi/tables/crm/customers.js";
import { upsertConversation } from "../backend/integrations_pi/tables/crm/conversations.js";
import { createThread } from "../backend/integrations_pi/tables/agents/threads.js";
import { canDeliverThreadEvent } from "../backend/services/routes/threads.js";
import { runWeixinCommand } from "../3party/weixin/commands.js";
import type { DataScope } from "../backend/services/routes/helpers.js";

/**
 * 「按登录账号隔离」在端点层的回归:
 *   - A 类:sales 域端点身份来源必须是登录态,member 仍能看自己的、admin 看全店;
 *   - B 类:SSE 事件按 thread owner 过滤;
 *   - C 类:无归属语义的全局产物对 member 返回空集,部署级写操作 403。
 *
 * 实配 data.mode=mysql(共享库),隔离必须生效;buildApp 传 dataDir 时业务库落临时 SQLite,不碰生产库。
 */

let app: FastifyInstance;
let store: SessionStore;
let db: DatabaseSync;
let dir: string;
let adminToken: string;
let memberToken: string;
let denyToken: string;
let storeAId: string;
let storeBId: string;
let salesAId: string;
let salesA2Id: string;
let salesBId: string;
let memberUserId: string;

const originalAuth = config.authEnabled;
const originalMode = config.dataMode;

const auth = (token: string) => ({ authorization: `Bearer ${token}` });
const memberScope = (ownerId: string): DataScope => ({ all: false, ownerId, salesId: salesAId, denySales: false });

beforeEach(async () => {
	(config as { authEnabled: boolean }).authEnabled = true;
	(config as { dataMode: string }).dataMode = "mysql";
	dir = tmpDataDir("sales-scope");
	store = openSessionStore(dir);
	app = buildApp({ dataDir: dir, reminders: createMemoryReminderQueue() });
	db = openDatabase(path.join(dir, "business.db"));

	adminToken = (await app.inject({
		method: "POST", url: "/api/v1/auth/login",
		payload: { username: config.authBootstrapUsername, password: config.authBootstrapPassword },
	})).json().token as string;

	const storeA = upsertStore(db, { name: "甲店" });
	const storeB = upsertStore(db, { name: "乙店" });
	storeAId = storeA.id;
	storeBId = storeB.id;
	const salesA = upsertSalesperson(db, { storeId: storeA.id, name: "销售甲" });
	const salesA2 = upsertSalesperson(db, { storeId: storeA.id, name: "销售丙" });
	const salesB = upsertSalesperson(db, { storeId: storeB.id, name: "销售乙" });
	salesAId = salesA.id;
	salesA2Id = salesA2.id;
	salesBId = salesB.id;

	const customerA = upsertCustomer(db, { key: "cust-a", name: "客户甲" });
	const customerA2 = upsertCustomer(db, { key: "cust-a2", name: "客户丙" });
	const customerB = upsertCustomer(db, { key: "cust-b", name: "客户乙" });
	upsertConversation(db, { id: "conv-a", customerId: customerA.id, salesId: salesA.id, storeId: storeA.id });
	upsertConversation(db, { id: "conv-a2", customerId: customerA2.id, salesId: salesA2.id, storeId: storeA.id });
	upsertConversation(db, { id: "conv-b", customerId: customerB.id, salesId: salesB.id, storeId: storeB.id });
	createDeal(db, { storeId: storeA.id, salesId: salesA.id, customerId: customerA.id, amount: 100 });
	createDeal(db, { storeId: storeA.id, salesId: salesA2.id, customerId: customerA2.id, amount: 200 });
	createDeal(db, { storeId: storeB.id, salesId: salesB.id, customerId: customerB.id, amount: 300 });

	const created = await app.inject({
		method: "POST", url: "/api/v1/auth/users",
		payload: { username: "memberA", password: "memberA_pw_123", salesId: salesA.id },
		headers: auth(adminToken),
	});
	memberUserId = created.json().id as string;
	memberToken = (await app.inject({
		method: "POST", url: "/api/v1/auth/login",
		payload: { username: "memberA", password: "memberA_pw_123" },
	})).json().token as string;

	await app.inject({
		method: "POST", url: "/api/v1/auth/users",
		payload: { username: "memberNoSales", password: "memberNo_pw_123" },
		headers: auth(adminToken),
	});
	denyToken = (await app.inject({
		method: "POST", url: "/api/v1/auth/login",
		payload: { username: "memberNoSales", password: "memberNo_pw_123" },
	})).json().token as string;
});

afterEach(async () => {
	db.close();
	await app.close();
	await store.close();
	cleanupDataDir(dir);
	(config as { authEnabled: boolean }).authEnabled = originalAuth;
	(config as { dataMode: string }).dataMode = originalMode;
});

describe("A 类:sales 域身份来源必须是登录态", () => {
	it("admin 看全店成交,member 只看自己的", async () => {
		const all = await app.inject({ method: "GET", url: "/api/v1/deals", headers: auth(adminToken) });
		expect(all.statusCode).toBe(200);
		expect(all.json().deals).toHaveLength(3);
		const mine = await app.inject({ method: "GET", url: "/api/v1/deals", headers: auth(memberToken) });
		expect(mine.json().deals).toHaveLength(1);
		expect(mine.json().deals[0].sales_id).toBe(salesAId);
	});

	it("伪造 x-sales-id 请求头不能看到别人的成交", async () => {
		const res = await app.inject({
			method: "GET", url: `/api/v1/deals?storeId=${storeBId}`,
			headers: { ...auth(memberToken), "x-sales-id": salesBId },
		});
		expect(res.statusCode).toBe(200);
		expect(res.json().deals).toHaveLength(1);
		expect(res.json().deals[0].sales_id).toBe(salesAId);
	});

	it("门店汇总:member 只统计自己的成交,admin 统计全店", async () => {
		const mine = await app.inject({ method: "GET", url: `/api/v1/stores/${storeAId}/overview`, headers: auth(memberToken) });
		expect(mine.json().deals).toBe(1);
		expect(mine.json().amount).toBe(100);
		expect(mine.json().orders).toHaveLength(1);
		const all = await app.inject({ method: "GET", url: `/api/v1/stores/${storeAId}/overview`, headers: auth(adminToken) });
		expect(all.json().deals).toBe(2);
		expect(all.json().orders).toHaveLength(2);
	});

	it("跨门店汇总返回同结构空概览,聚合值不能泄露", async () => {
		const res = await app.inject({ method: "GET", url: `/api/v1/stores/${storeBId}/overview`, headers: auth(memberToken) });
		expect(res.statusCode).toBe(200);
		expect(res.json().deals).toBe(0);
		expect(res.json().visits).toBe(0);
		expect(res.json().orders).toEqual([]);
		expect(res.json().daily).toEqual([]);
	});

	it("绩效与漏斗:member 只看自己那份", async () => {
		const perf = await app.inject({ method: "GET", url: `/api/v1/stores/${storeAId}/performance`, headers: auth(memberToken) });
		expect(perf.json().performance).toHaveLength(1);
		expect(perf.json().performance[0].salesId).toBe(salesAId);
		const funnel = await app.inject({ method: "GET", url: `/api/v1/stores/${storeAId}/funnel`, headers: auth(memberToken) });
		expect(funnel.json().stats.total).toBe(1);
		const adminFunnel = await app.inject({ method: "GET", url: `/api/v1/stores/${storeAId}/funnel`, headers: auth(adminToken) });
		expect(adminFunnel.json().stats.total).toBe(2);
	});

	it("工作台与销售名单:不能按任意 id 查别人", async () => {
		const other = await app.inject({ method: "GET", url: `/api/v1/sales/${salesBId}/workbench`, headers: auth(memberToken) });
		expect(other.json().error).toBe("sales_not_found");
		const own = await app.inject({ method: "GET", url: `/api/v1/sales/${salesAId}/workbench`, headers: auth(memberToken) });
		expect(own.json().salesId).toBe(salesAId);
		const list = await app.inject({ method: "GET", url: "/api/v1/sales", headers: auth(memberToken) });
		expect(list.json().sales).toHaveLength(1);
		expect(list.json().sales[0].id).toBe(salesAId);
	});

	it("门店组织详情不泄露同事姓名电话", async () => {
		const res = await app.inject({ method: "GET", url: `/api/v1/stores/${storeAId}`, headers: auth(memberToken) });
		expect(res.json().sales).toHaveLength(1);
		expect(res.json().manager).toBeNull();
	});

	it("写操作:部署级端点 admin only,成员改别人客户 404", async () => {
		expect((await app.inject({ method: "POST", url: "/api/v1/stores", payload: { name: "新店" }, headers: auth(memberToken) })).statusCode).toBe(403);
		expect((await app.inject({ method: "POST", url: "/api/v1/sales", payload: { name: "新销售" }, headers: auth(memberToken) })).statusCode).toBe(403);
		const crossDeal = await app.inject({
			method: "POST", url: "/api/v1/deals",
			payload: { customerKey: "cust-b", salesId: salesBId, amount: 999 },
			headers: auth(memberToken),
		});
		expect(crossDeal.statusCode).toBe(403);
		const crossFunnel = await app.inject({
			method: "POST", url: "/api/v1/customers/cust-b/funnel",
			payload: { stage: "contacted" }, headers: auth(memberToken),
		});
		expect(crossFunnel.statusCode).toBe(404);
		const ownFunnel = await app.inject({
			method: "POST", url: "/api/v1/customers/cust-a/funnel",
			payload: { stage: "contacted" }, headers: auth(memberToken),
		});
		expect(ownFunnel.statusCode).toBe(200);
	});

	it("未绑销售身份(denySales)显式短路,不退化成查全表", async () => {
		const deals = await app.inject({ method: "GET", url: "/api/v1/deals", headers: auth(denyToken) });
		expect(deals.json().deals).toEqual([]);
		const overview = await app.inject({ method: "GET", url: `/api/v1/stores/${storeAId}/overview`, headers: auth(denyToken) });
		expect(overview.json().deals).toBe(0);
		expect(overview.json().orders).toEqual([]);
		const funnel = await app.inject({ method: "GET", url: `/api/v1/stores/${storeAId}/funnel`, headers: auth(denyToken) });
		expect(funnel.json().stats.total).toBe(0);
		const perf = await app.inject({ method: "GET", url: `/api/v1/stores/${storeAId}/performance`, headers: auth(denyToken) });
		expect(perf.json().performance).toEqual([]);
	});
});

describe("B 类:SSE 事件按 thread owner 过滤", () => {
	it("admin 全推,member 只推自己会话", () => {
		const mine = createThread(db, "我的会话", memberUserId);
		const other = createThread(db, "别人的会话", "someone-else");
		const orphan = createThread(db, "无归属会话", null);
		const scope = memberScope(memberUserId);
		expect(canDeliverThreadEvent(db, scope, { threadId: mine.id })).toBe(true);
		expect(canDeliverThreadEvent(db, scope, { threadId: other.id })).toBe(false);
		expect(canDeliverThreadEvent(db, scope, { threadId: orphan.id })).toBe(false);
		expect(canDeliverThreadEvent(db, scope, { threadId: "not-exist" })).toBe(false);
		expect(canDeliverThreadEvent(db, { all: true, denySales: false }, { threadId: other.id })).toBe(true);
	});

	it("微信侧新建会话必须绑定 owner,否则 member 收不到自己的推送", async () => {
		const owner = "weixin-owner-1";
		const out = await runWeixinCommand({ db, ownerId: owner, openid: "openid-1", sessionsLimit: 10 }, "/new");
		expect(out).toContain("已新建会话");
		const row = db.prepare("SELECT owner_id FROM agent_threads LIMIT 1").get() as { owner_id: string | null };
		expect(row.owner_id).toBe(owner);
		expect(canDeliverThreadEvent(db, { all: false, ownerId: owner, denySales: true }, { threadId: (db.prepare("SELECT id FROM agent_threads LIMIT 1").get() as { id: string }).id })).toBe(true);
	});
});

describe("C 类:无归属语义的全局产物与部署级写操作", () => {
	it("全局运行产物对 member 返回同结构空集,admin 保持原样", async () => {
		const mine = await app.inject({ method: "GET", url: "/api/v1/automations/results", headers: auth(memberToken) });
		expect(mine.statusCode).toBe(200);
		expect(mine.json().results).toEqual([]);
		const admin = await app.inject({ method: "GET", url: "/api/v1/automations/results", headers: auth(adminToken) });
		expect(admin.statusCode).toBe(200);
		expect(Array.isArray(admin.json().results)).toBe(true);
		const logs = await app.inject({ method: "GET", url: "/api/v1/console/logs", headers: auth(memberToken) });
		expect(logs.json().logs).toEqual([]);
		const hits = await app.inject({ method: "GET", url: "/api/v1/keywords/kw-1/hits", headers: auth(memberToken) });
		expect(hits.json().hits).toEqual([]);
	});

	it("部署级写/执行操作 member 403", async () => {
		expect((await app.inject({ method: "POST", url: "/api/v1/automations/run", payload: { job: "morning_digest" }, headers: auth(memberToken) })).statusCode).toBe(403);
		expect((await app.inject({ method: "POST", url: "/api/v1/keywords", payload: { keyword: "测试" }, headers: auth(memberToken) })).statusCode).toBe(403);
		expect((await app.inject({ method: "POST", url: "/api/v1/notifications/trigger", payload: {}, headers: auth(memberToken) })).statusCode).toBe(403);
	});

	it("部署级公共配置读保留,不把店员客户端页打挂", async () => {
		expect((await app.inject({ method: "GET", url: "/api/v1/keywords", headers: auth(memberToken) })).statusCode).toBe(200);
		expect((await app.inject({ method: "GET", url: "/api/v1/automations/jobs", headers: auth(memberToken) })).statusCode).toBe(200);
		expect((await app.inject({ method: "GET", url: "/api/v1/knowledge/search?q=test", headers: auth(memberToken) })).statusCode).toBe(200);
	});
});
