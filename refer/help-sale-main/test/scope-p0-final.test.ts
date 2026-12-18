import { afterEach, beforeEach, describe, expect, it } from "vitest";
import type { DatabaseSync } from "node:sqlite";
import path from "node:path";
import type { FastifyInstance } from "fastify";
import { buildApp } from "../backend/app.js";
import { openDatabase } from "../backend/db/database.js";
import { openSessionStore, tmpDataDir, cleanupDataDir, type SessionStore } from "../backend/integrations_pi/sessions.js";
import { createMemoryReminderQueue } from "../backend/integrations_db/reminder-queue.js";
import { config } from "../backend/env.js";
import { createThread, deleteAllThreads, listThreads } from "../backend/integrations_pi/tables/agents/threads.js";
import { createWorkflow } from "../backend/integrations_pi/tables/agents/capabilities.js";
import { adminScope, denyScope } from "../backend/services/data-scope-sql.js";
import { threadVisibilityOf } from "../backend/services/routes/threads.js";
import { mineToolChains } from "../backend/services/routes/workflows.js";
import { upsertSalesperson, upsertStore } from "../backend/integrations_pi/tables/sales/stores.js";
import type { DataScope } from "../backend/services/routes/helpers.js";

/**
 * 技术债 §9 P0 剩余两处的回归:
 *  1) 会话可见范围不再用「ownerId === undefined = 看全部/清全部」的危险默认值;
 *     登录态残缺时 GET/DELETE 会话必须 fail-closed,未绑销售身份的成员仍看得到自己的会话;
 *  2) GET /api/v1/workflows 与 /api/v1/console/workflows 统一口径,不再把 steps[].params 吐给 member。
 *
 * 另外覆盖 mineToolChains 的 scope 强制短路(全库轨迹不能被非管理员挖到)。
 */

let app: FastifyInstance;
let store: SessionStore;
let db: DatabaseSync;
let dir: string;
let adminToken: string;
let memberToken: string;
let denyToken: string;
let memberUserId: string;
let denyUserId: string;
let wfId: string;

const originalAuth = config.authEnabled;
const originalMode = config.dataMode;
const auth = (token: string) => ({ authorization: `Bearer ${token}` });

beforeEach(async () => {
	(config as { authEnabled: boolean }).authEnabled = true;
	(config as { dataMode: string }).dataMode = "mysql";
	dir = tmpDataDir("scope-p0-final");
	store = openSessionStore(dir);
	app = buildApp({ dataDir: dir, reminders: createMemoryReminderQueue() });
	db = openDatabase(path.join(dir, "business.db"));

	adminToken = (await app.inject({
		method: "POST", url: "/api/v1/auth/login",
		payload: { username: config.authBootstrapUsername, password: config.authBootstrapPassword },
	})).json().token as string;

	const mkUser = async (username: string, password: string, salesId?: string) => {
		const created = await app.inject({
			method: "POST", url: "/api/v1/auth/users",
			payload: { username, password, ...(salesId ? { salesId } : {}) },
			headers: auth(adminToken),
		});
		const id = created.json().id as string;
		const token = (await app.inject({
			method: "POST", url: "/api/v1/auth/login",
			payload: { username, password },
		})).json().token as string;
		return { id, token };
	};

	// 账号绑定销售身份时服务端会校验台账存在,这里必须用真实销售 id
	const st = upsertStore(db, { name: "P0 店" });
	const sp = upsertSalesperson(db, { storeId: st.id, name: "P0 销售" });
	const member = await mkUser("p0Member", "p0Member_vq_951", sp.id);
	memberUserId = member.id;
	memberToken = member.token;
	const noSales = await mkUser("p0NoSales", "p0NoSales_lx_268");
	denyUserId = noSales.id;
	denyToken = noSales.token;

	// 三类会话:本人 / 同事(另一个账号) / 无归属历史数据(只有管理员看得到)
	createThread(db, "我的会话", memberUserId);
	createThread(db, "同事的会话", denyUserId);
	createThread(db, "历史无主会话", null);

	wfId = createWorkflow(db, {
		name: "全局工作流",
		description: "含 steps[].params 的全店共享定义",
		steps: [{ name: "查客户", tool: "customer_query", params: { view: "list", customerKey: "{{param.key}}" } }],
		status: "draft",
		origin: "manual",
	}).id;
});

afterEach(async () => {
	db.close();
	await app.close();
	await store.close();
	cleanupDataDir(dir);
	(config as { authEnabled: boolean }).authEnabled = originalAuth;
	(config as { dataMode: string }).dataMode = originalMode;
});

describe("threadVisibilityOf:登录态 → 显式会话可见范围", () => {
	it("管理员 = 全量;成员 = 只按 ownerId", () => {
		expect(threadVisibilityOf(adminScope())).toEqual({ all: true });
		const member: DataScope = { all: false, ownerId: "U1", salesId: "S1", denySales: false };
		expect(threadVisibilityOf(member)).toEqual({ all: false, ownerId: "U1" });
	});

	it("未绑销售身份(denySales)仍看得到自己的会话 —— 不误拒", () => {
		const noSales: DataScope = { all: false, ownerId: "U1", denySales: true };
		expect(threadVisibilityOf(noSales)).toEqual({ all: false, ownerId: "U1" });
	});

	it("登录态残缺(无 ownerId)返回 undefined,绝不退化成「看全部」", () => {
		expect(threadVisibilityOf(denyScope())).toBeUndefined();
		expect(threadVisibilityOf({ all: false, denySales: true })).toBeUndefined();
	});
});

describe("仓储层:可见范围必须显式传入", () => {
	it("listThreads 按 ownerId 过滤;管理员走显式 {all:true} 才看全量", () => {
		const mine = listThreads(db, 100, { all: false, ownerId: memberUserId });
		expect(mine.map((t) => t.title)).toEqual(["我的会话"]);
		expect(listThreads(db, 100, { all: true }).map((t) => t.title).sort()).toEqual(["同事的会话", "历史无主会话", "我的会话"].sort());
	});

	it("deleteAllThreads 按 ownerId 删除,其它账号与无主会话不受影响", () => {
		expect(deleteAllThreads(db, { all: false, ownerId: memberUserId })).toBe(1);
		expect(listThreads(db, 100, { all: true }).map((t) => t.title).sort()).toEqual(["同事的会话", "历史无主会话"].sort());
	});
});

describe("端点层:会话与全局工作流定义", () => {
	it("member 只列自己的会话;未绑销售的账号也只列自己的;admin 看全部", async () => {
		const mine = (await app.inject({ method: "GET", url: "/api/v1/agent/threads", headers: auth(memberToken) })).json();
		expect(mine.threads.map((t: { title: string }) => t.title)).toEqual(["我的会话"]);

		const noSales = (await app.inject({ method: "GET", url: "/api/v1/agent/threads", headers: auth(denyToken) })).json();
		expect(noSales.threads.map((t: { title: string }) => t.title)).toEqual(["同事的会话"]);

		const all = (await app.inject({ method: "GET", url: "/api/v1/agent/threads", headers: auth(adminToken) })).json();
		expect(all.threads).toHaveLength(3);
	});

	it("member 清空会话只删自己的,别人的与无主会话保留", async () => {
		const res = await app.inject({ method: "DELETE", url: "/api/v1/agent/threads", headers: auth(memberToken) });
		expect(res.json().removed).toBe(1);
		expect(listThreads(db, 100, { all: true }).map((t) => t.title).sort()).toEqual(["同事的会话", "历史无主会话"].sort());
	});

	it("未绑销售身份的成员仍可创建/清空自己的会话", async () => {
		const created = await app.inject({ method: "POST", url: "/api/v1/agent/threads", headers: auth(denyToken) });
		expect(created.statusCode).toBe(200);
		expect(created.json().ownerId).toBe(denyUserId);
		const removed = await app.inject({ method: "DELETE", url: "/api/v1/agent/threads", headers: auth(denyToken) });
		expect(removed.json().removed).toBe(2);
		// 只清掉自己那 2 条;同事与无主会话都还在(不能误删别人的)
		expect(listThreads(db, 100, { all: true }).map((t) => t.title).sort()).toEqual(["历史无主会话", "我的会话"].sort());
	});

	it("GET /api/v1/workflows 对 member 返回空集(与 /api/v1/console/workflows 一致),admin 看全量", async () => {
		const memberRes = await app.inject({ method: "GET", url: "/api/v1/workflows", headers: auth(memberToken) });
		expect(memberRes.json()).toEqual({ workflows: [] });
		const consoleRes = await app.inject({ method: "GET", url: "/api/v1/console/workflows", headers: auth(memberToken) });
		expect(consoleRes.json()).toEqual({ workflows: [] });

		const adminRes = await app.inject({ method: "GET", url: "/api/v1/workflows", headers: auth(adminToken) });
		expect(adminRes.json().workflows).toHaveLength(1);
		expect(adminRes.json().workflows[0].steps[0].params).toEqual({ view: "list", customerKey: "{{param.key}}" });
	});

	it("工作流定义的写/审批端点 member 403,读衍生端点不泄露", async () => {
		const cases: Array<{ method: "POST" | "PUT" | "DELETE"; url: string; payload?: Record<string, unknown> }> = [
			{ method: "POST", url: "/api/v1/workflows", payload: { name: "x", steps: [] } },
			{ method: "POST", url: `/api/v1/workflows/${wfId}/approve`, payload: {} },
			{ method: "POST", url: `/api/v1/workflows/${wfId}/reject`, payload: {} },
			{ method: "POST", url: `/api/v1/workflows/${wfId}/check`, payload: {} },
			{ method: "PUT", url: `/api/v1/workflows/${wfId}`, payload: { name: "x", steps: [] } },
			{ method: "DELETE", url: `/api/v1/workflows/${wfId}` },
		];
		const codes: number[] = [];
		for (const c of cases) {
			// method 是动态联合,Fastify 的 inject 重载会推成 Chain 交叉类型,这里只取 statusCode
			const res = (await app.inject({ method: c.method, url: c.url, payload: c.payload, headers: auth(memberToken) })) as unknown as { statusCode: number };
			codes.push(res.statusCode);
		}
		// check 是读端点,按 404 不暴露存在;其余写操作统一 403
		expect(codes).toEqual([403, 403, 403, 404, 403, 403]);

		const runs = await app.inject({ method: "GET", url: `/api/v1/workflows/${wfId}/runs`, headers: auth(memberToken) });
		expect(runs.json()).toEqual({ runs: [] });
		// 定义未被 member 改动
		const adminRes = await app.inject({ method: "GET", url: "/api/v1/workflows", headers: auth(adminToken) });
		expect(adminRes.json().workflows[0].name).toBe("全局工作流");
	});

	it("/:id/run 不设 admin 门禁(执行公共能力,步骤工具仍受 DataScope 约束)", async () => {
		// 不存在的 id 返回 404 而不是 403,即证明没有被全局写门禁拦下
		const res = await app.inject({ method: "POST", url: "/api/v1/workflows/not-exist/run", payload: {}, headers: auth(memberToken) });
		expect(res.statusCode).toBe(404);
	});
});

describe("mineToolChains:函数自身 fail-closed", () => {
	it("denySales / member 一律返回空,连库都不查", () => {
		const trap = { prepare: () => { throw new Error("非管理员不应查询 agent_events"); } } as unknown as DatabaseSync;
		expect(mineToolChains(trap, denyScope(), {})).toEqual([]);
		expect(mineToolChains(trap, { all: false, ownerId: "U1", salesId: "S1", denySales: false }, {})).toEqual([]);
	});

	it("管理员仍可正常挖掘(返回数组)", () => {
		expect(Array.isArray(mineToolChains(db, adminScope(), {}))).toBe(true);
	});
});
