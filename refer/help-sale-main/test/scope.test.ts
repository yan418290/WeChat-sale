import { describe, expect, it } from "vitest";
import Fastify from "fastify";
import { McpServer } from "../backend/mcp/protocol.js";
import { registerMcpServer } from "../backend/mcp/server.js";
import { adminScope, denyScope } from "../backend/services/data-scope-sql.js";
import type { DataScope } from "../backend/services/routes/helpers.js";

/**
 * MCP 通道的账号隔离回归(§9 测试缺口):
 * baseCtx 只在注册期用 denyScope 装配工具描述;每次 tools/call 必须由 HTTP 层
 * 按登录身份现算 scope 并覆盖 activeCtx,缺身份时回落 denyScope 而不是管理员视角。
 */

const probeTool = {
	name: "probe",
	label: "探针",
	description: "记录本次调用拿到的 DataScope",
	parameters: { type: "object", properties: {} },
	execute: async () => ({ content: [{ type: "text", text: "ok" }], details: null }),
} as any;

const member: DataScope = { all: false, ownerId: "U1", salesId: "S1", denySales: false };
const callProbe = (id: number) => ({
	jsonrpc: "2.0" as const,
	id,
	method: "tools/call",
	params: { name: "mcp_help_sale_probe", arguments: {} },
});

function recorder(): { seen: DataScope[]; load: (ctx: { scope: DataScope }) => Promise<typeof probeTool[]> } {
	const seen: DataScope[] = [];
	return {
		seen,
		load: async (ctx: { scope: DataScope }) => {
			seen.push(ctx.scope);
			return [probeTool];
		},
	};
}

describe("MCP tools/call 的请求级 scope 注入", () => {
	it("member 身份原样下传,不被 baseCtx 的 denyScope 覆盖", async () => {
		const r = recorder();
		const server = new McpServer(r.load as never, { db: {}, scope: denyScope() });
		const resp = await server.handle(callProbe(1), member);
		expect(resp.result).toMatchObject({ isError: false });
		expect(r.seen).toEqual([member]);
	});

	it("denySales 身份显式下传,不退化成管理员视角", async () => {
		const r = recorder();
		const server = new McpServer(r.load as never, { db: {}, scope: denyScope() });
		await server.handle(callProbe(2), denyScope());
		expect(r.seen.at(-1)).toEqual(denyScope());
		expect(r.seen.at(-1)!.all).toBe(false);
		expect(r.seen.at(-1)!.denySales).toBe(true);
	});

	it("未传 requestScope 时 fail-closed 回落到 baseCtx 的 denyScope", async () => {
		const r = recorder();
		const server = new McpServer(r.load as never, { db: {}, scope: denyScope() });
		await server.handle(callProbe(3));
		expect(r.seen).toEqual([denyScope()]);
	});

	it("tools/list 只用 baseCtx 装配描述,不复用上一次 tools/call 的身份", async () => {
		const r = recorder();
		const server = new McpServer(r.load as never, { db: {}, scope: denyScope() });
		await server.handle(callProbe(4), adminScope());
		await server.handle({ jsonrpc: "2.0", id: 5, method: "tools/list" });
		expect(r.seen).toEqual([adminScope(), denyScope()]);
	});
});

describe("MCP HTTP 传输层:每请求现算 scope", () => {
	it("同一 server 上不同身份的两次调用拿到各自的 DataScope", async () => {
		const app = Fastify();
		const r = recorder();
		registerMcpServer(
			app,
			{ db: {}, scope: denyScope() },
			r.load as never,
			(request) => (request.headers["x-role"] === "admin" ? adminScope() : member),
		);
		const post = (role: string, id: number) => app.inject({
			method: "POST", url: "/mcp", payload: callProbe(id), headers: { "x-role": role },
		});
		const a = await post("member", 1);
		const b = await post("admin", 2);
		expect(a.statusCode).toBe(200);
		expect(b.statusCode).toBe(200);
		expect(r.seen).toEqual([member, adminScope()]);
		await app.close();
	});

	it("缺身份的请求由 scopeFactory 兜成 denyScope,不会看到全库", async () => {
		const app = Fastify();
		const r = recorder();
		registerMcpServer(app, { db: {}, scope: denyScope() }, r.load as never, () => denyScope());
		await app.inject({ method: "POST", url: "/mcp", payload: callProbe(9) });
		expect(r.seen).toEqual([denyScope()]);
		await app.close();
	});
});
