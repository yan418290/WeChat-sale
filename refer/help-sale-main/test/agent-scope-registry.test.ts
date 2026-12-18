import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { config } from "../backend/env.js";
import { registerScope, scopeForThread } from "../backend/services/agent-scope-registry.js";
import { adminScope, denyScope } from "../backend/services/data-scope-sql.js";
import { describeScope, getSubagentPrompt } from "../backend/prompts/multi-agent.js";
import type { DataScope } from "../backend/services/routes/helpers.js";

/**
 * §9 测试缺口:子代理 scope 传递。
 * 子代理在后台消费者里执行、拿不到 FastifyRequest,靠 threadId 登记表取回主代理那次请求的
 * DataScope;漏登记必须按存储形态兜底(mysql → denyScope,local → adminScope),绝不回退全库视角。
 */

const originalMode = config.dataMode;
const member: DataScope = { all: false, ownerId: "U1", salesId: "S1", denySales: false };
let seq = 0;
const freshId = () => `th-scope-test-${Date.now()}-${seq++}`;

beforeEach(() => {
	seq = 0;
});
afterEach(() => {
	(config as { dataMode: string }).dataMode = originalMode;
});

describe("scopeForThread:按会话取回主代理的 DataScope", () => {
	it("登记后原样取回,线程之间不串", () => {
		(config as { dataMode: string }).dataMode = "mysql";
		const a = freshId();
		const b = freshId();
		registerScope(a, member);
		registerScope(b, denyScope());
		expect(scopeForThread(a)).toEqual(member);
		expect(scopeForThread(b)).toEqual(denyScope());
	});

	it("mysql 共享库:漏登记一律 fail-closed 成 denyScope", () => {
		(config as { dataMode: string }).dataMode = "mysql";
		const s = scopeForThread(freshId());
		expect(s).toEqual(denyScope());
		expect(s.all).toBe(false);
		expect(s.denySales).toBe(true);
	});

	it("local 个人本地库:漏登记放行(整库属于单用户,不存在跨账号越权)", () => {
		(config as { dataMode: string }).dataMode = "local";
		expect(scopeForThread(freshId())).toEqual(adminScope());
	});
});

describe("describeScope:全项目唯一文案实现", () => {
	it("admin / member / denySales 三种视角都有明确边界说明", () => {
		expect(describeScope(adminScope())).toContain("可查看全部数据");
		expect(describeScope(member)).toContain("S1");
		expect(describeScope(denyScope())).toContain("一律不可见");
	});

	it("子代理系统提示词确实带上了同一份可见范围说明", () => {
		const prompt = getSubagentPrompt({ goal: "查客户", tools: ["customer_query"], scopeText: describeScope(denyScope()) });
		expect(prompt).toContain("【数据可见范围】");
		expect(prompt).toContain(describeScope(denyScope()));
	});

	it("runner.ts 不再内嵌第二份 describeScope 实现", () => {
		const src = readFileSync(path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "backend", "services", "routes", "agent", "runner.ts"), "utf8");
		expect(src).not.toContain("function describeScope(");
		expect(src).toContain("describeScope");
	});
});
