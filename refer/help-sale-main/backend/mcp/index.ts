/**
 * MCP Server 入口:把目录契约的 tools/tools_system 工具暴露为标准 MCP(Streamable HTTP)。
 * 挂载方式:在 app.ts 中调用 registerMcp(app, deps) 后,GET/POST /mcp 即对外提供 MCP 服务。
 */
import type { FastifyInstance, FastifyRequest } from "fastify";
import type { DatabaseSync } from "node:sqlite";
import { loadExternalAgentTools, externalToolPaths } from "../services/external-tools.js";
import { config } from "../env.js";
import { registerMcpServer } from "./server.js";
import { applyToolPolicy } from "../integrations_pi/agent-tools.js";
import { listCapabilityStates } from "../integrations_pi/tables/agents/capabilities.js";
import { dataScopeOf } from "../services/routes/helpers.js";
import { denyScope } from "../services/data-scope-sql.js";
import type { McpToolContext } from "./protocol.js";

export interface McpDeps {
	db: DatabaseSync;
}

/** 注册 MCP HTTP 端点(/mcp),工具来自 tools + tools_system 目录契约。 */
export function registerMcp(app: FastifyInstance, deps: McpDeps): void {
	// baseCtx 只在注册期装配/缓存工具描述用:denyScope 不代表任何真实用户权限,
	// 真正的 tools/call 由 scopeFactory 按每请求登录身份覆盖 activeCtx.scope。
	const baseCtx: McpToolContext = { db: deps.db, scope: denyScope(), webSearchApiKey: config.webSearchApiKey };
	registerMcpServer(app, baseCtx, async (activeCtx) => {
		const roots = externalToolPaths();
		const tools = await loadExternalAgentTools(roots, { db: activeCtx.db, scope: activeCtx.scope, webSearchApiKey: activeCtx.webSearchApiKey });
		// 与 agent 侧同一套策略:MCP 不能绕过高危工具开关(terminal/file_write/sql 默认不挂载,需显式开启)
		return applyToolPolicy(tools, listCapabilityStates(activeCtx.db as never), "mcp");
	}, (request: FastifyRequest) => dataScopeOf(deps.db, request));
}
