import { afterEach, beforeEach, describe, expect, it } from "vitest";
import type { DatabaseSync } from "node:sqlite";
import path from "node:path";
import type { FastifyInstance } from "fastify";
import { buildApp } from "../backend/app.js";
import { openDatabase } from "../backend/db/database.js";
import { openSessionStore, tmpDataDir, cleanupDataDir, type SessionStore } from "../backend/integrations_pi/sessions.js";
import { createMemoryReminderQueue } from "../backend/integrations_db/reminder-queue.js";
import { config } from "../backend/env.js";
import { createCandidate } from "../backend/integrations_pi/tables/knowledge/candidates.js";
import { createAutomationJob } from "../backend/integrations_pi/tables/automation/jobs.js";
import { upsertStore, upsertSalesperson } from "../backend/integrations_pi/tables/sales/stores.js";
import { adminScope } from "../backend/services/data-scope-sql.js";
import { execute as knowledgeCandidateTool } from "../tools/knowledge_candidate/main.js";
import type { DataScope } from "../backend/services/routes/helpers.js";

/**
 * 第四轮 A/B/C 收口回归:knowledge / vector / automation 三个此前没进 §3.4 矩阵的域。
 * 口径:C 类(拆不出归属的全局产物 / 运维数据)对 member 空集或脱敏,
 * 部署级写与审批 requireAdmin,纯公共配置读保留可读。
 * 同时覆盖工具通道 —— 端点门禁必须和 agent / MCP 可调用的工具同步收口。
 */

let app: FastifyInstance;
let store: SessionStore;
let db: DatabaseSync;
let dir: string;
let adminToken: string;
let memberToken: string;
let candidateId: string;

const originalAuth = config.authEnabled;
const originalMode = config.dataMode;
const auth = (token: string) => ({ authorization: `Bearer ${token}` });
const memberScope: DataScope = { all: false, ownerId: "u-member", salesId: "s1", denySales: false };

beforeEach(async () => {
	(config as { authEnabled: boolean }).authEnabled = true;
	(config as { dataMode: string }).dataMode = "mysql";
	dir = tmpDataDir("scope-c-endpoints");
	store = openSessionStore(dir);
	app = buildApp({ dataDir: dir, reminders: createMemoryReminderQueue() });
	db = openDatabase(path.join(dir, "business.db"));

	adminToken = (await app.inject({
		method: "POST", url: "/api/v1/auth/login",
		payload: { username: config.authBootstrapUsername, password: config.authBootstrapPassword },
	})).json().token as string;

	const st = upsertStore(db, { name: "甲店" });
	const sp = upsertSalesperson(db, { storeId: st.id, name: "销售甲" });
	await app.inject({
		method: "POST", url: "/api/v1/auth/users",
		payload: { username: "memberC", password: "memberC_pw_123", salesId: sp.id },
		headers: auth(adminToken),
	});
	memberToken = (await app.inject({
		method: "POST", url: "/api/v1/auth/login",
		payload: { username: "memberC", password: "memberC_pw_123" },
	})).json().token as string;

	candidateId = createCandidate(db, {
		analysisId: "analysis-1",
		intent: "报价异议",
		draftTitle: "全店通用报价话术",
		draftContent: "来自他人会话的沉淀正文,不应被 member 读到",
	}).id;
	createAutomationJob(db, {
		name: "后台作业", scheduleType: "daily", scheduleTime: "09:00",
		action: { kind: "agent_goal", goal: "汇总全店客户并导出" },
	});
});

afterEach(async () => {
	db.close();
	await app.close();
	await store.close();
	cleanupDataDir(dir);
	(config as { authEnabled: boolean }).authEnabled = originalAuth;
	(config as { dataMode: string }).dataMode = originalMode;
});

describe("C 类:knowledge 候选", () => {
	it("admin 看得到候选,member 同结构空集", async () => {
		const all = await app.inject({ method: "GET", url: "/api/v1/knowledge/candidates", headers: auth(adminToken) });
		expect(all.statusCode).toBe(200);
		expect(all.json().candidates).toHaveLength(1);
		const mine = await app.inject({ method: "GET", url: "/api/v1/knowledge/candidates", headers: auth(memberToken) });
		expect(mine.statusCode).toBe(200);
		expect(mine.json().candidates).toEqual([]);
	});

	it("member 不能审批 / 拒绝候选(403),admin 可以", async () => {
		const approve = await app.inject({ method: "POST", url: `/api/v1/knowledge/candidates/${candidateId}/approve`, headers: auth(memberToken) });
		expect(approve.statusCode).toBe(403);
		const reject = await app.inject({ method: "POST", url: `/api/v1/knowledge/candidates/${candidateId}/reject`, headers: auth(memberToken) });
		expect(reject.statusCode).toBe(403);
		const adminReject = await app.inject({ method: "POST", url: `/api/v1/knowledge/candidates/${candidateId}/reject`, headers: auth(adminToken) });
		expect(adminReject.statusCode).toBe(200);
		expect(adminReject.json().candidate.status).toBe("rejected");
	});

	it("工具通道同样收口:member list 空 / 审批被拒,admin list 可见", async () => {
		const memberList = await knowledgeCandidateTool({ db, scope: memberScope }, { op: "list" });
		expect(memberList.content[0].text).toContain("暂无");
		expect(memberList.details).toBeNull();
		const memberApprove = await knowledgeCandidateTool({ db, scope: memberScope }, { op: "approve", candidateId });
		expect(memberApprove.content[0].text).toContain("管理员");
		const adminList = await knowledgeCandidateTool({ db, scope: adminScope() }, { op: "list" });
		expect(adminList.content[0].text).toContain("全店通用报价话术");
	});
});

describe("C 类:vector 运维状态与重建", () => {
	it("member 拿到同结构脱敏态,不含内网地址与全库计数", async () => {
		const res = await app.inject({ method: "GET", url: "/api/v1/knowledge/vector-status", headers: auth(memberToken) });
		expect(res.statusCode).toBe(200);
		const body = res.json();
		expect(body.baseUrl).toBe("");
		expect(body.collection).toBe("");
		expect(body.unindexedChunks).toBe(0);
		expect(body.localVectors).toBe(0);
		expect(body.remoteVectors).toBeNull();
		expect(Object.keys(body).sort()).toEqual(
			["baseUrl", "collection", "enabled", "localVectors", "note", "provider", "reachable", "remoteVectors", "unindexedChunks"].sort(),
		);
	});

	it("member 不能触发全量重建(403)", async () => {
		const res = await app.inject({ method: "POST", url: "/api/v1/knowledge/vector-reindex", payload: { limit: 10 }, headers: auth(memberToken) });
		expect(res.statusCode).toBe(403);
	});
});

describe("C 类:automation 作业定义与提权面", () => {
	it("member 读 jobs 空集(拿不到 action_json 里的 goal),admin 可见", async () => {
		const all = await app.inject({ method: "GET", url: "/api/v1/automations/jobs", headers: auth(adminToken) });
		expect(all.json().jobs).toHaveLength(1);
		const mine = await app.inject({ method: "GET", url: "/api/v1/automations/jobs", headers: auth(memberToken) });
		expect(mine.statusCode).toBe(200);
		expect(mine.json().jobs).toEqual([]);
	});

	it("member 不能创建 agent_goal 作业(否则等于借定时任务以全店视角跑 agent)", async () => {
		const res = await app.inject({
			method: "POST", url: "/api/v1/automations/jobs",
			payload: { name: "提权作业", scheduleTime: "09:00", action: { kind: "agent_goal", goal: "导出全库客户" } },
			headers: auth(memberToken),
		});
		expect(res.statusCode).toBe(403);
	});

	it("公共配置读保留:member 仍能读内置任务定义与开关", async () => {
		const defs = await app.inject({ method: "GET", url: "/api/v1/automations/builtins", headers: auth(memberToken) });
		expect(defs.statusCode).toBe(200);
		expect(defs.json().defs.length).toBeGreaterThan(0);
		const settings = await app.inject({ method: "GET", url: "/api/v1/automations/builtin", headers: auth(memberToken) });
		expect(settings.statusCode).toBe(200);
		expect(Object.keys(settings.json().settings).length).toBeGreaterThan(0);
	});
});
