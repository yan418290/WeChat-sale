import type { FastifyInstance, FastifyRequest } from "fastify";
import type { DataScope } from "../services/routes/helpers.js";
import { McpServer, type McpToolLoader, type McpToolContext } from "./protocol.js";
import type { JsonRpcRequest } from "./types.js";

/**
 * Streamable HTTP MCP Server 传输层(Fastify 插件)。
 * - POST /mcp:JSON-RPC 请求(标准 MCP HTTP 端点)
 * - GET  /mcp:SSE 长连接(Streamable HTTP 的 GET 建立事件流)
 * 客户端(如 Hermes/Claude Code)配置 url=http://host:3101/mcp 即可接入,
 * 凭证走 Authorization: Bearer <令牌> 或 x-api-key(由 preHandler 统一校验)。
 */
export function registerMcpServer(
	app: FastifyInstance,
	ctx: McpToolContext,
	loadTools: McpToolLoader,
	scopeFactory: (request: FastifyRequest) => DataScope,
): McpServer {
	const server = new McpServer(loadTools, ctx);
	app.decorate("mcpServer", server);

	const handlePost = async (request: FastifyRequest, reply: any) => {
		const body = request.body as unknown;
		const msg = (Array.isArray(body) ? body[0] : body) as JsonRpcRequest | undefined;
		if (!msg || msg.jsonrpc !== "2.0" || typeof msg.method !== "string") {
			return reply.code(400).send({ jsonrpc: "2.0", id: null, error: { code: -32600, message: "Invalid Request" } });
		}
		// 每请求现算 scope(登录身份已在 preHandler 写入 request.authRole/authUserId),
		// 传给 tools/call 的 activeCtx;缺身份由 dataScopeOf 走 denyScope 兜底。
		const resp = await server.handle(msg, scopeFactory(request));
		return reply.header("content-type", "application/json").send(resp);
	};

	app.post("/mcp", handlePost);

	app.get("/mcp", async (_request, reply) => {
		reply.hijack();
		reply.raw.setHeader("Content-Type", "text/event-stream; charset=utf-8");
		reply.raw.setHeader("Cache-Control", "no-cache");
		reply.raw.setHeader("Connection", "keep-alive");
		reply.raw.write("event: endpoint\r\ndata: /mcp\r\n\r\n");
		reply.raw.on("close", () => reply.raw.destroy());
	});

	return server;
}
