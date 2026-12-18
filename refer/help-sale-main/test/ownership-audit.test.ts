import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import type { DatabaseSync } from "node:sqlite";
import type { FastifyInstance } from "fastify";
import { buildApp } from "../backend/app.js";
import { openDatabase } from "../backend/db/database.js";
import { openSessionStore, tmpDataDir, cleanupDataDir, type SessionStore } from "../backend/integrations_pi/sessions.js";
import { createMemoryReminderQueue } from "../backend/integrations_db/reminder-queue.js";
import { config } from "../backend/env.js";
import { upsertSalesperson, upsertStore } from "../backend/integrations_pi/tables/sales/stores.js";
import { inspectOwnership, runOwnershipAudit } from "../backend/services/ownership-audit.js";

/** 数据归属体检与销售绑定校验:不让「绑错 / 没绑」静默变成成员看不到数据。 */

describe("启动期数据归属体检", () => {
	let db: DatabaseSync;

	beforeEach(() => { db = openDatabase(":memory:"); });
	afterEach(() => db.close());

	it("干净库不产生任何告警", () => {
		const audit = inspectOwnership(db);
		expect(audit).toMatchObject({ orphanConversations: 0, unboundMembers: 0, staleBindingMembers: 0 });
		expect(audit.warnings).toEqual([]);
	});

	it("统计缺销售的会话、未绑定成员、绑定了不存在销售的成员", () => {
		db.prepare("INSERT INTO conversations (id, customer_id, sales_id) VALUES ('c1', NULL, NULL)").run();
		db.prepare("INSERT INTO users (id, username, password_hash, role, enabled, sales_id) VALUES ('u1', 'a', 'x', 'member', 1, NULL)").run();
		db.prepare("INSERT INTO users (id, username, password_hash, role, enabled, sales_id) VALUES ('u2', 'b', 'x', 'member', 1, 'ghost-sales')").run();
		db.prepare("INSERT INTO users (id, username, password_hash, role, enabled, sales_id) VALUES ('u3', 'c', 'x', 'admin', 1, NULL)").run();
		const audit = inspectOwnership(db);
		expect(audit.orphanConversations).toBe(1);
		expect(audit.unboundMembers).toBe(1);
		expect(audit.staleBindingMembers).toBe(1);
		expect(audit.warnings).toHaveLength(3);
	});

	it("已停用账号与真实存在的销售不计入异常", () => {
		const store = upsertStore(db, { name: "甲店" });
		const sales = upsertSalesperson(db, { storeId: store.id, name: "销售甲" });
		db.prepare("INSERT INTO users (id, username, password_hash, role, enabled, sales_id) VALUES ('u1', 'a', 'x', 'member', 0, NULL)").run();
		db.prepare("INSERT INTO users (id, username, password_hash, role, enabled, sales_id) VALUES ('u2', 'b', 'x', 'member', 1, ?)").run(sales.id);
		expect(inspectOwnership(db).warnings).toEqual([]);
	});

	it("runOwnershipAudit 只告警不抛错,库结构异常时静默跳过", () => {
		const spy = vi.spyOn(console, "warn").mockImplementation(() => undefined);
		db.prepare("INSERT INTO conversations (id, customer_id, sales_id) VALUES ('c1', NULL, NULL)").run();
		expect(() => runOwnershipAudit(db)).not.toThrow();
		expect(spy).toHaveBeenCalledWith(expect.stringContaining("[ownership]"));
		spy.mockRestore();
	});

	it("app.ts 只在共享库形态下执行体检", () => {
		const src = fs.readFileSync(path.join(path.dirname(fileURLToPath(import.meta.url)), "..", "backend", "app.ts"), "utf8");
		expect(src).toContain("if (isSharedDataStore()) runOwnershipAudit(db)");
	});
});

describe("账号绑定销售身份时校验台账", () => {
	let app: FastifyInstance;
	let store: SessionStore;
	let db: DatabaseSync;
	let dir: string;
	let adminToken: string;
	let realSalesId: string;
	const originalAuth = config.authEnabled;
	const originalMode = config.dataMode;
	const auth = (token: string) => ({ authorization: `Bearer ${token}` });

	beforeEach(async () => {
		(config as { authEnabled: boolean }).authEnabled = true;
		(config as { dataMode: string }).dataMode = "mysql";
		dir = tmpDataDir("ownership-binding");
		store = openSessionStore(dir);
		app = buildApp({ dataDir: dir, reminders: createMemoryReminderQueue() });
		db = openDatabase(path.join(dir, "business.db"));
		adminToken = (await app.inject({
			method: "POST", url: "/api/v1/auth/login",
			payload: { username: config.authBootstrapUsername, password: config.authBootstrapPassword },
		})).json().token as string;
		const st = upsertStore(db, { name: "甲店" });
		realSalesId = upsertSalesperson(db, { storeId: st.id, name: "销售甲" }).id;
	});

	afterEach(async () => {
		await app.close();
		await store.close();
		db.close();
		cleanupDataDir(dir);
		(config as { authEnabled: boolean }).authEnabled = originalAuth;
		(config as { dataMode: string }).dataMode = originalMode;
	});

	it("新建账号绑定不存在的销售 id 被拒绝", async () => {
		const res = await app.inject({
			method: "POST", url: "/api/v1/auth/users",
			payload: { username: "newMember", password: "newMember_pw_123", salesId: "ghost" },
			headers: auth(adminToken),
		});
		expect(res.statusCode).toBe(400);
		expect(res.json().error).toBe("unknown_sales_id");
	});

	it("绑定台账里真实存在的销售可以创建", async () => {
		const res = await app.inject({
			method: "POST", url: "/api/v1/auth/users",
			payload: { username: "newMember", password: "newMember_pw_123", salesId: realSalesId },
			headers: auth(adminToken),
		});
		expect(res.statusCode).toBe(200);
		expect(res.json().salesId).toBe(realSalesId);
	});

	it("改绑不存在的销售被拒绝,解绑(null)允许", async () => {
		const created = await app.inject({
			method: "POST", url: "/api/v1/auth/users",
			payload: { username: "newMember", password: "newMember_pw_123", salesId: realSalesId },
			headers: auth(adminToken),
		});
		const userId = created.json().id as string;
		const bad = await app.inject({
			method: "PATCH", url: `/api/v1/auth/users/${userId}`,
			payload: { salesId: "ghost" }, headers: auth(adminToken),
		});
		expect(bad.statusCode).toBe(400);
		expect(bad.json().error).toBe("unknown_sales_id");
		const unbind = await app.inject({
			method: "PATCH", url: `/api/v1/auth/users/${userId}`,
			payload: { salesId: null }, headers: auth(adminToken),
		});
		expect(unbind.statusCode).toBe(200);
	});
});
