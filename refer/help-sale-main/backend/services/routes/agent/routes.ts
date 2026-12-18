// Agent 协作域 HTTP 路由(由 v1 routes/list_for_view.ts 拆分而来)
import type { FastifyInstance } from "fastify";
import { dataScopeOf, type RouteDeps } from "../helpers.js";
import { listKanbanCards, type KanbanCard } from "./kanban.js";
import { consumeKanbanSubagents } from "./runner.js";

export function registerAgentRoutes(app: FastifyInstance, deps: RouteDeps): void {
app.get<{ Querystring: { threadId?: string } }>("/api/v1/kanban", async (request) => {
		const threadId = request.query.threadId ? String(request.query.threadId) : undefined;
		return { cards: listKanbanCards(deps.db, { threadId }) };
	});

app.get<{ Querystring: { status?: string } }>("/api/v1/subagents", async (request) => {
		const status = request.query.status === "pending" || request.query.status === "inprogress" || request.query.status === "done" || request.query.status === "error" ? request.query.status : undefined;
		return { tasks: listKanbanCards(deps.db, { status }) };
	});

app.post("/api/v1/subagents/run", async (request, reply) => {
		const scope = dataScopeOf(deps.db, request);
		if (scope.all) {
			// 管理员:沿用原语义(可指定 threadId,不带则消费全部待执行卡)
			const requestedThread = String((request.body as { threadId?: string } | undefined)?.threadId ?? (request.query as { threadId?: string } | undefined)?.threadId ?? "").trim();
			const executed = await consumeKanbanSubagents({ db: deps.db }, { limit: 2, ...(requestedThread ? { threadId: requestedThread } : {}) });
			return { executed };
		}
		// 成员:denySales/无身份一律拒绝
		if (scope.denySales || !scope.ownerId) {
			return reply.code(403).send({ error: "forbidden", message: "当前账号无权触发子代理任务" });
		}
		// 忽略客户端传入的 threadId,按 ownerId 从 agent_threads 解析允许的 threadId 集合,
		// 消费范围严格限定在这些会话内:既挡住"传入他人 threadId 触发他人子代理",也挡住"不带 threadId 消费全库"。
		const owned = deps.db
			.prepare("SELECT id FROM agent_threads WHERE owner_id = ?")
			.all(scope.ownerId) as unknown as Array<{ id: string }>;
		const executed: KanbanCard[] = [];
		for (const row of owned) {
			const batch = await consumeKanbanSubagents({ db: deps.db }, { limit: 2, threadId: row.id });
			executed.push(...batch);
		}
		return { executed };
	});
}
