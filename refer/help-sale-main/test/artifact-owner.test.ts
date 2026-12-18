import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { DatabaseSync } from "node:sqlite";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import type { FastifyInstance } from "fastify";
import { buildApp } from "../backend/app.js";
import { openDatabase } from "../backend/db/database.js";
import { migrateArtifactOwner } from "../backend/db/migrate.js";
import { openSessionStore, tmpDataDir, cleanupDataDir, type SessionStore } from "../backend/integrations_pi/sessions.js";
import { createMemoryReminderQueue } from "../backend/integrations_db/reminder-queue.js";
import { config } from "../backend/env.js";
import { createDigest, getDigestByDate, listDigests } from "../backend/integrations_pi/tables/analysis/digests.js";
import { createNotificationLog, listNotificationLogs } from "../backend/integrations_pi/tables/automation/notifications.js";
import { upsertStore, upsertSalesperson } from "../backend/integrations_pi/tables/sales/stores.js";
import { artifactOwnerOf } from "../backend/services/routes/helpers.js";
import { artifactAudience } from "../backend/services/routes/automation.js";

/** 产物归属回归:晨报/通知按账号分槽,成员只能看到自己的,登录态残缺 fail-closed。 */

const schemaPath = path.join(path.dirname(fileURLToPath(import.meta.url)), "..", "backend", "db", "schema.sql");

describe("SQLite v48 产物归属迁移", () => {
	it("老库升级后保留数据、补 owner_id、唯一键变成 (owner_id, digest_date)", () => {
		const db = new DatabaseSync(":memory:");
		db.exec(`
			CREATE TABLE digests (id TEXT PRIMARY KEY, digest_date TEXT NOT NULL, title TEXT NOT NULL,
				content TEXT NOT NULL, stats_json TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL DEFAULT '', UNIQUE (digest_date));
			CREATE TABLE notification_logs (id TEXT PRIMARY KEY, channel TEXT NOT NULL, title TEXT NOT NULL,
				content_json TEXT NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT '');
			INSERT INTO digests (id, digest_date, title, content, stats_json, created_at)
				VALUES ('d1', '2026-11-09', '历史晨报', '全店内容', '{}', '2026-11-09T08:00:00Z');
			INSERT INTO notification_logs (id, channel, title, content_json, status, created_at)
				VALUES ('n1', 'automation', '历史通知', '{}', 'sent', '2026-11-09T08:00:00Z');
			PRAGMA user_version = 47;
		`);
		migrateArtifactOwner(db);
		const digestCols = (db.prepare("PRAGMA table_info(digests)").all() as Array<{ name: string }>).map((c) => c.name);
		const logCols = (db.prepare("PRAGMA table_info(notification_logs)").all() as Array<{ name: string }>).map((c) => c.name);
		expect(digestCols).toContain("owner_id");
		expect(logCols).toContain("owner_id");
		expect(getDigestByDate(db, "2026-11-09")?.title).toBe("历史晨报");
		expect(listNotificationLogs(db, 20).map((l) => l.title)).toEqual(["历史通知"]);
		// 同一天不同账号各有一份,不再互相覆盖
		createDigest(db, { digestDate: "2026-11-09", title: "成员晨报", content: "", statsJson: "{}", ownerId: "u1" });
		expect(listDigests(db, 10, "u1").map((d) => d.title)).toEqual(["成员晨报"]);
		expect(listDigests(db, 10).map((d) => d.title)).toEqual(["历史晨报"]);
		db.close();
	});

	it("新版 schema 定义与线上 MySQL 列/索引口径一致", () => {
		const sql = fs.readFileSync(schemaPath, "utf8");
		const mysqlSql = fs.readFileSync(path.join(path.dirname(schemaPath), "mysql", "schema.sql"), "utf8");
		for (const text of [sql, mysqlSql]) {
			expect(text).toContain("owner_id");
		}
		expect(sql).toContain("UNIQUE (owner_id, digest_date)");
		expect(mysqlSql).toContain("uq_digests_owner_date (owner_id, digest_date)");
		expect(mysqlSql).toContain("idx_digests_owner_created");
		expect(mysqlSql).toContain("idx_nl_owner_created");
		// 老库升级时 migrate() 会先执行 schema.sql,引用 owner_id 的索引必须由迁移创建
		expect(sql).not.toContain("CREATE INDEX IF NOT EXISTS idx_digests_owner_created");
		expect(sql).not.toContain("CREATE INDEX IF NOT EXISTS idx_nl_owner_created");
	});
});

describe("产物按账号读写", () => {
	let app: FastifyInstance;
	let store: SessionStore;
	let db: DatabaseSync;
	let dir: string;
	let adminToken: string;
	let memberAToken: string;
	let memberBToken: string;
	const originalAuth = config.authEnabled;
	const originalMode = config.dataMode;
	const auth = (token: string) => ({ authorization: `Bearer ${token}` });

	beforeEach(async () => {
		(config as { authEnabled: boolean }).authEnabled = true;
		(config as { dataMode: string }).dataMode = "mysql";
		dir = tmpDataDir("artifact-owner");
		store = openSessionStore(dir);
		app = buildApp({ dataDir: dir, reminders: createMemoryReminderQueue() });
		db = openDatabase(path.join(dir, "business.db"));
		adminToken = (await app.inject({
			method: "POST", url: "/api/v1/auth/login",
			payload: { username: config.authBootstrapUsername, password: config.authBootstrapPassword },
		})).json().token as string;
		const st = upsertStore(db, { name: "甲店" });
		const sp = upsertSalesperson(db, { storeId: st.id, name: "销售甲" });
		for (const name of ["memberA", "memberB"]) {
			await app.inject({
				method: "POST", url: "/api/v1/auth/users",
				payload: { username: name, password: `${name}_pw_123`, salesId: sp.id },
				headers: auth(adminToken),
			});
		}
		memberAToken = (await app.inject({
			method: "POST", url: "/api/v1/auth/login", payload: { username: "memberA", password: "memberA_pw_123" },
		})).json().token as string;
		memberBToken = (await app.inject({
			method: "POST", url: "/api/v1/auth/login", payload: { username: "memberB", password: "memberB_pw_123" },
		})).json().token as string;
	});

	afterEach(async () => {
		await app.close();
		await store.close();
		db.close();
		cleanupDataDir(dir);
		(config as { authEnabled: boolean }).authEnabled = originalAuth;
		(config as { dataMode: string }).dataMode = originalMode;
	});

	it("artifactOwnerOf:admin 归系统全店,member 归自己,登录态残缺返回 undefined", () => {
		expect(artifactOwnerOf({ authRole: "admin", authUserId: "u-admin" } as never)).toBe("");
		expect(artifactOwnerOf({ authRole: "member", authUserId: "u-a" } as never)).toBe("u-a");
		expect(artifactOwnerOf({ authRole: "member" } as never)).toBeUndefined();
	});

	it("仓储:同一天不同账号各存一份,列表互不串", () => {
		createDigest(db, { digestDate: "2026-11-09", title: "全店", content: "全店口径", statsJson: "{}" });
		createDigest(db, { digestDate: "2026-11-09", title: "A 的", content: "A 口径", statsJson: "{}", ownerId: "u-a" });
		createDigest(db, { digestDate: "2026-11-09", title: "B 的", content: "B 口径", statsJson: "{}", ownerId: "u-b" });
		createNotificationLog(db, { title: "全店通知", contentJson: "{}" });
		createNotificationLog(db, { title: "A 通知", contentJson: "{}", ownerId: "u-a" });
		expect(listDigests(db, 10, "u-a").map((d) => d.title)).toEqual(["A 的"]);
		expect(listDigests(db, 10, "u-b").map((d) => d.title)).toEqual(["B 的"]);
		expect(listDigests(db, 10).map((d) => d.title)).toEqual(["全店"]);
		expect(getDigestByDate(db, "2026-11-09", "u-a")?.content).toBe("A 口径");
		expect(listNotificationLogs(db, 20, "u-a").map((l) => l.title)).toEqual(["A 通知"]);
		expect(listNotificationLogs(db, 20, "u-b")).toEqual([]);
	});

	it("端点:成员只读写自己的晨报,看不见 admin 与其它成员的产物", async () => {
		const adminDigest = (await app.inject({
			method: "POST", url: "/api/v1/assistant/digest", headers: auth(adminToken),
		})).json();
		const aDigest = (await app.inject({
			method: "POST", url: "/api/v1/assistant/digest", headers: auth(memberAToken),
		})).json();
		expect(adminDigest.digestId).toBeTruthy();
		expect(aDigest.digestId).toBeTruthy();
		expect(aDigest.digestId).not.toBe(adminDigest.digestId);

		const adminList = (await app.inject({ method: "GET", url: "/api/v1/assistant/digests", headers: auth(adminToken) })).json();
		const aList = (await app.inject({ method: "GET", url: "/api/v1/assistant/digests", headers: auth(memberAToken) })).json();
		const bList = (await app.inject({ method: "GET", url: "/api/v1/assistant/digests", headers: auth(memberBToken) })).json();
		expect(adminList.digests).toHaveLength(1);
		expect(aList.digests).toHaveLength(1);
		expect(aList.digests[0].id).toBe(aDigest.digestId);
		expect(bList.digests).toEqual([]);

		// 重复生成命中自己的缓存,不会误复用全店那份
		const again = (await app.inject({ method: "POST", url: "/api/v1/assistant/digest", headers: auth(memberAToken) })).json();
		expect(again.reused).toBe(true);
		expect(again.digestId).toBe(aDigest.digestId);
	});

	it("通知列表按归属返回,成员不会读到全店通知", async () => {
		createNotificationLog(db, { title: "系统全店通知", contentJson: "{}" });
		const me = (await app.inject({ method: "GET", url: "/api/v1/auth/me", headers: auth(memberAToken) })).json();
		createNotificationLog(db, { title: "A 的通知", contentJson: "{}", ownerId: me.userId });
		const admin = (await app.inject({ method: "GET", url: "/api/v1/notifications", headers: auth(adminToken) })).json();
		const a = (await app.inject({ method: "GET", url: "/api/v1/notifications", headers: auth(memberAToken) })).json();
		const b = (await app.inject({ method: "GET", url: "/api/v1/notifications", headers: auth(memberBToken) })).json();
		expect(admin.logs.map((l: { title: string }) => l.title)).toEqual(["系统全店通知"]);
		expect(a.logs.map((l: { title: string }) => l.title)).toEqual(["A 的通知"]);
		expect(b.logs).toEqual([]);
	});

	it("定时任务按账号分受众:系统全店 + 每个成员各一份,成员 scope 按 sales_id 收敛", () => {
		const audience = artifactAudience(db);
		expect(audience).toHaveLength(3);
		expect(audience[0].ownerId).toBe("");
		expect(audience[0].scope.all).toBe(true);
		for (const item of audience.slice(1)) {
			expect(item.ownerId).toBeTruthy();
			expect(item.scope.all).toBe(false);
			expect(item.scope.ownerId).toBe(item.ownerId);
			expect(item.scope.salesId).toBeTruthy();
			expect(item.scope.denySales).toBe(false);
		}
	});
});
