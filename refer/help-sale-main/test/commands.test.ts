import { afterEach, describe, expect, it } from "vitest";
import { mkdtempSync, rmSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { openDatabase } from "../backend/db/database.js";
import { commandHelp, parseCommand, runWeixinCommand } from "../3party/weixin/commands.js";
import { getWeixinUser, listWeixinThreads } from "../3party/weixin/tables.js";

const dirs: string[] = [];
function tempDir(): string {
	const dir = mkdtempSync(path.join(os.tmpdir(), "weixin-cmd-"));
	dirs.push(dir);
	return dir;
}
afterEach(() => {
	for (const dir of dirs.splice(0)) rmSync(dir, { recursive: true, force: true });
});

function fixture() {
	tempDir();
	const db = openDatabase(":memory:");
	return { db, openid: "wxid_cmd" };
}

/** 测试里统一用这个 owner(相当于某个登录账号的 userId)。 */
const OWNER_T = "owner-test";

/** 命令上下文。 */
function ctx(db: ReturnType<typeof openDatabase>, openid: string, ownerId = OWNER_T) {
	return { db, ownerId, openid, sessionsLimit: 10, status: () => ({ loggedIn: true, polling: true, lastError: null }) };
}

describe("命令解析", () => {
	it("识别英文与中文命令,普通消息原样放行", () => {
		expect(parseCommand("/new")).toEqual({ name: "new", args: "" });
		expect(parseCommand("/switch 2")).toEqual({ name: "switch", args: "2" });
		expect(parseCommand("/帮助")).toEqual({ name: "help", args: "" });
		expect(parseCommand("/我是谁")).toEqual({ name: "whoami", args: "" });
		expect(parseCommand("今天有哪些待跟进")).toBeUndefined();
		expect(parseCommand("看下 /sessions 怎么写")).toBeUndefined();
	});

	it("帮助清单覆盖核心命令", () => {
		const help = commandHelp();
		for (const name of ["/help", "/new", "/sessions", "/switch", "/compact", "/clear", "/stop", "/status", "/whoami", "/title"]) {
			expect(help).toContain(name);
		}
		// 联系人绑定已下线:/bind 不再出现在命令清单里
		expect(help).not.toContain("/bind");
	});
});

describe("命令行为", () => {
	it("/new 建新会话并登记会话目录", async () => {
		const { db, openid } = fixture();
		const first = await runWeixinCommand(ctx(db, openid), "/new");
		expect(first).toContain("已新建会话");
		const user = getWeixinUser(db, OWNER_T, openid);
		expect(user?.threadId).toBeTruthy();
		const rows = db.prepare("SELECT COUNT(*) AS c FROM weixin_threads WHERE openid = ?").get(openid) as { c: number };
		expect(Number(rows.c)).toBe(1);

		await runWeixinCommand(ctx(db, openid), "/new");
		const threads = listWeixinThreads(db, OWNER_T, openid, 10);
		expect(threads).toHaveLength(2);
		expect(getWeixinUser(db, OWNER_T, openid)?.threadId).toBe(threads[0].threadId);
		db.close();
	});

	it("/sessions 列出会话并标出当前,/switch 切过去", async () => {
		const { db, openid } = fixture();
		await runWeixinCommand(ctx(db, openid), "/new");
		const firstId = getWeixinUser(db, OWNER_T, openid)!.threadId!;
		await runWeixinCommand(ctx(db, openid), "/new");

		const list = await runWeixinCommand(ctx(db, openid), "/sessions");
		expect(list).toContain("1. ");
		expect(list).toContain("← 当前");
		expect(list).toContain("/switch");

		// 两个会话在同一毫秒建立,列表顺序可能是任一边 —— 按序号定位"不是当前"的那条
		const currentId = getWeixinUser(db, OWNER_T, openid)!.threadId!;
		const rows = listWeixinThreads(db, OWNER_T, openid, 10);
		const otherIndex = rows.findIndex((row) => row.threadId !== currentId);
		expect(otherIndex).toBeGreaterThanOrEqual(0);
		const switched = await runWeixinCommand(ctx(db, openid), `/switch ${otherIndex + 1}`);
		expect(switched).toContain("已切到会话");
		const nowCurrent = getWeixinUser(db, OWNER_T, openid)!.threadId!;
		expect(nowCurrent).toBe(rows[otherIndex].threadId);
		expect(nowCurrent).not.toBe(currentId);
		expect(firstId).toContain("-");
		db.close();
	});

	it("/compact /clear /stop /status /whoami 都有回应", async () => {
		const { db, openid } = fixture();
		await runWeixinCommand(ctx(db, openid), "/new");
		expect(await runWeixinCommand(ctx(db, openid), "/compact")).toContain("已压缩");
		expect(await runWeixinCommand(ctx(db, openid), "/stop")).toContain("已请求中止");
		expect(await runWeixinCommand(ctx(db, openid), "/status")).toContain("通道：");
		expect(await runWeixinCommand(ctx(db, openid), "/whoami")).toContain("微信标识：");
		const cleared = await runWeixinCommand(ctx(db, openid), "/clear");
		expect(cleared).toContain("已清空");
		db.close();
	});

	it("未知命令回清单,非法参数给用法", async () => {
		const { db, openid } = fixture();
		const unknown = await runWeixinCommand(ctx(db, openid), "/whatever");
		expect(unknown).toContain("没有这个命令");
		expect(unknown).toContain("/help");
		// /bind 已下线:当未知命令处理
		expect(await runWeixinCommand(ctx(db, openid), "/bind sales:S01")).toContain("没有这个命令");
		expect(await runWeixinCommand(ctx(db, openid), "/switch")).toContain("用法");
		db.close();
	});
});