import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { mkdtempSync, rmSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { listOwnerStateIds, readAccount, readContextToken, readSyncBuf, setContextToken, weixinStateDir, writeAccount, writeSyncBuf } from "../3party/weixin/store.js";

/** 微信状态:按登录账号(owner)分槽 —— 每人一份凭据 / 同步游标 / context_token。 */

let dir: string;
const account = (id: string) => ({ accountId: id, token: `token-${id}`, baseUrl: "https://example.invalid", userId: "", savedAt: "" });

beforeEach(() => {
	dir = mkdtempSync(path.join(os.tmpdir(), "weixin-store-"));
});

afterEach(() => {
	rmSync(dir, { recursive: true, force: true });
});

describe("微信状态(按 owner 分槽)", () => {
	it("每个 owner 一个目录:<dataDir>/weixin/owners/<owner>", () => {
		expect(weixinStateDir(dir, "u1")).toBe(path.join(dir, "weixin", "owners", "u1"));
		// 缺省 owner 也落到 owners/default(不再是 <dataDir>/weixin 根)
		expect(weixinStateDir(dir)).toBe(path.join(dir, "weixin", "owners", "default"));
	});

	it("账号凭据按 owner 隔离:各写各的,互不覆盖", () => {
		expect(readAccount(dir, "u1")).toBeUndefined();
		writeAccount(dir, account("wx-u1"), "u1");
		writeAccount(dir, account("wx-u2"), "u2");
		expect(readAccount(dir, "u1")?.accountId).toBe("wx-u1");
		expect(readAccount(dir, "u2")?.accountId).toBe("wx-u2");
		// 同一个人再登录 = 覆盖自己的
		writeAccount(dir, account("wx-u1-new"), "u1");
		expect(readAccount(dir, "u1")?.accountId).toBe("wx-u1-new");
		expect(readAccount(dir, "u2")?.accountId).toBe("wx-u2");
	});

	it("同步游标与 context_token 也按 owner 隔离", () => {
		writeSyncBuf(dir, "u1", "wx-1", "cursor-1");
		expect(readSyncBuf(dir, "u1", "wx-1")).toBe("cursor-1");
		expect(readSyncBuf(dir, "u2", "wx-1")).toBe("");

		setContextToken(dir, "u1", "wx-1", "user-1", "ctx-1");
		expect(readContextToken(dir, "u1", "wx-1", "user-1")).toBe("ctx-1");
		expect(readContextToken(dir, "u2", "wx-1", "user-1")).toBeUndefined();
	});
});