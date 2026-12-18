import { afterEach, beforeEach, describe, expect, it } from "vitest";
import type { FastifyRequest } from "fastify";
import type { DatabaseSync } from "node:sqlite";
import { openDatabase } from "../backend/db/database.js";
import { config } from "../backend/env.js";
import { createUser } from "../backend/integrations_pi/tables/agents/users.js";
import { canSeeOwner, dataScopeOf, isSharedDataStore, personalScope, requireAdmin } from "../backend/services/routes/helpers.js";
import type { DataScope } from "../backend/services/routes/helpers.js";

const req = (role?: "admin" | "member", userId?: string): FastifyRequest =>
	({ authRole: role, authUserId: userId }) as unknown as FastifyRequest;

let db: DatabaseSync;
const originalAuth = config.authEnabled;
const originalMode = config.dataMode;

beforeEach(() => {
	db = openDatabase(":memory:");
	(config as { authEnabled: boolean }).authEnabled = true;
	// 测试不依赖部署配置:显式固定成共享库,本地库用例再单独切
	(config as { dataMode: "local" | "mysql" }).dataMode = "mysql";
});
afterEach(() => {
	db.close();
	(config as { authEnabled: boolean }).authEnabled = originalAuth;
	(config as { dataMode: "local" | "mysql" }).dataMode = originalMode;
});

describe("DataScope:按登录账号决定可见范围", () => {
	it("管理员看全部", () => {
		expect(dataScopeOf(db, req("admin", "u_admin"))).toEqual({ all: true, denySales: false });
	});

	it("店员已绑销售:会话按账号,业务数据按销售", () => {
		const user = createUser(db, { username: "s1", password: "pwd", role: "member", salesId: "S1" });
		expect(dataScopeOf(db, req("member", user.id))).toEqual({
			all: false,
			ownerId: user.id,
			salesId: "S1",
			denySales: false,
		});
	});

	it("店员未绑销售:denySales 必须显式为 true,不能下传 undefined", () => {
		const user = createUser(db, { username: "s2", password: "pwd", role: "member" });
		const scope = dataScopeOf(db, req("member", user.id));
		expect(scope.denySales).toBe(true);
		expect(scope.salesId).toBeUndefined();
		expect(scope.all).toBe(false);
	});

	it("取不到身份时 fail-closed", () => {
		expect(dataScopeOf(db, req("member")).denySales).toBe(true);
	});

	it("未开启登录时等同管理员视角", () => {
		(config as { authEnabled: boolean }).authEnabled = false;
		expect(dataScopeOf(db, req())).toEqual({ all: true, denySales: false });
	});

	it("canSeeOwner:管理员看全部,店员只看自己建的会话,null 归属对店员不可见", () => {
		const admin: DataScope = { all: true, denySales: false };
		const member: DataScope = { all: false, ownerId: "U1", salesId: "S1", denySales: false };
		expect(canSeeOwner(admin, "U2")).toBe(true);
		expect(canSeeOwner(admin, null)).toBe(true);
		expect(canSeeOwner(member, "U1")).toBe(true);
		expect(canSeeOwner(member, "U2")).toBe(false);
		expect(canSeeOwner(member, null)).toBe(false);
	});

	it("requireAdmin:非管理员返回 false 并回 403", () => {
		const sent: Array<{ code: number; body: unknown }> = [];
		const reply = {
			code: (code: number) => ({ send: (body: unknown) => { sent.push({ code, body }); } }),
		} as never;
		expect(requireAdmin(req("admin", "u"), reply)).toBe(true);
		expect(requireAdmin(req("member", "u"), reply)).toBe(false);
		expect(sent[0].code).toBe(403);
	});
});

describe("存储形态决定是否需要按账号隔离(data.mode 二选一)", () => {
	it("isSharedDataStore 跟随 data.mode,mysql 才是共享库", () => {
		expect(isSharedDataStore()).toBe(true);
		(config as { dataMode: "local" | "mysql" }).dataMode = "local";
		expect(isSharedDataStore()).toBe(false);
	});

	it("SQLite 个人本地库:天然隔离,任何身份都全可见(含未绑销售 / 无身份)", () => {
		(config as { dataMode: "local" | "mysql" }).dataMode = "local";
		const user = createUser(db, { username: "solo", password: "pwd", role: "member" });
		expect(personalScope()).toEqual({ all: true, denySales: false });
		expect(dataScopeOf(db, req("member", user.id))).toEqual({ all: true, denySales: false });
		expect(dataScopeOf(db, req())).toEqual({ all: true, denySales: false });
		expect(dataScopeOf(db, req("admin", "u_admin"))).toEqual({ all: true, denySales: false });
	});

	it("MySQL 共享库:仍是服务端强隔离,未绑销售必须 denySales", () => {
		const user = createUser(db, { username: "clerk", password: "pwd", role: "member" });
		expect(dataScopeOf(db, req("member", user.id)).denySales).toBe(true);
		expect(dataScopeOf(db, req("admin", "u_admin"))).toEqual({ all: true, denySales: false });
	});
});
