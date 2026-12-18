// threads.ts(由 v1 routes/threads.ts 迁移)
import type { FastifyInstance } from "fastify";
import type { AgentMessage } from "@earendil-works/pi-agent-core";
import { appendThreadMessage, createThread, deleteAllThreads, deleteThread, getThread, listThreadMessages, listThreads, setThreadTitle, type ThreadVisibility } from "../../integrations_pi/tables/agents/threads.js";
import { runSalesAgent, runSalesAgentWithPlan, collectMultiAgentFlow, stripChartsForHistory } from "../../integrations_pi/agent-runtime.js";
import { getAgentPlanByRun } from "../../integrations_pi/tables/agents/plans.js";
import { listAgentEvents } from "../../integrations_pi/tables/agents/events.js";
import { setStopSignal, clearStopSignal } from "../stop-signal.js";
import { listKanbanCards, removeKanbanByThread } from "./agent/kanban.js";
import { buildContextForThread, ensureThreadSummary } from "../context-compress.js";
import { getThreadSummary } from "../../integrations_pi/tables/agents/summaries.js";
import { createReflectionCase } from "../../integrations_pi/tables/analysis/reflections.js";
import { executeToolPage } from "../tool-pagination.js";
import { subscribeThreadEvents } from "../thread-events.js";
import { config } from "../../env.js";
import { canSeeOwner, dataScopeOf, type DataScope, type RouteDeps } from "./helpers.js";
import type { DatabaseSync } from "node:sqlite";

/**
 * SSE 事件是否可推给当前连接:会话按 ownerId 收敛,管理员(scope.all)全推。
 * 抽成纯函数便于单测;非管理员下「查不到会话 / 会话无归属 / 不是本人」一律不推(fail-closed)。
 */
export function canDeliverThreadEvent(db: DatabaseSync, scope: DataScope, event: { threadId: string }): boolean {
	if (scope.all) return true;
	const thread = event.threadId ? getThread(db, event.threadId) : undefined;
	if (!thread) return false;
	return canSeeOwner(scope, thread.ownerId);
}

/**
 * 登录态 → 会话可见范围。返回 undefined 表示「一条会话都不该看到」(fail-closed)。
 *
 * 只认 ownerId,不判 denySales:未绑销售身份的成员依然有权看/清**自己账号**的会话,
 * denySales 限制的是客户/任务/成交等销售类业务数据(与 canSeeOwner 口径一致)。
 * 真正要拒绝的是共享库里登录态残缺(有 role 但没有 authUserId)——此时 ownerId 为空,
 * 旧实现会把 undefined 传给仓储并解释成「看全部 / 清全部」,这一层必须显式挡住。
 */
export function threadVisibilityOf(scope: DataScope): ThreadVisibility | undefined {
	if (scope.all) return { all: true };
	if (scope.ownerId) return { all: false, ownerId: scope.ownerId };
	return undefined;
}

export function registerThreadRoutes(app: FastifyInstance, deps: RouteDeps): void {
	/** 取当前请求的数据可见范围(会话按登录账号,客户/任务按绑定的销售)。 */
	const scopeOf = (request: Parameters<typeof dataScopeOf>[1]): DataScope => dataScopeOf(deps.db, request);
	/** 会话归属校验:不是自己的(且不是管理员)直接 404,不暴露"存在但没权限"。 */
	const loadOwnedThread = (request: Parameters<typeof dataScopeOf>[1], id: string) => {
		const thread = getThread(deps.db, id);
		if (!thread) return undefined;
		return canSeeOwner(scopeOf(request), thread.ownerId) ? thread : undefined;
	};
	/** runId → 执行计划 → 所属会话 → 归属校验:管理员(scope.all)放行;成员任一步缺失都按不可见(fail-closed),不暴露该 runId 是否存在。 */
	const canSeeRunEvents = (request: Parameters<typeof dataScopeOf>[1], runId: string): boolean => {
		const scope = scopeOf(request);
		if (scope.all) return true;
		const plan = getAgentPlanByRun(deps.db, runId);
		if (!plan?.threadId) return false;
		const thread = getThread(deps.db, plan.threadId);
		if (!thread) return false;
		return canSeeOwner(scope, thread.ownerId);
	};
	app.post<{ Body: { goal?: string; customerKey?: string; conversationId?: string; history?: AgentMessage[] } }>("/api/v1/agent/run", async (request, reply) => {
		const { goal, customerKey, conversationId, history } = request.body ?? {};
		if (!goal || !goal.trim()) return reply.code(400).send({ error: "goal is required" });
		// agent 并发额度:超出的请求直接拒,避免把执行资源吃满
		const slot = await deps.quota.tryAcquireAgentRun();
		if (!slot.allowed) {
			reply.header("Retry-After", String(Math.ceil(slot.retryAfterMs / 1000)));
			return reply.code(429).send({ error: "too_many_runs", message: `同时执行的任务已达上限(${slot.retryAfterMs}ms 后重试)`, retryAfterMs: slot.retryAfterMs });
		}
		let result;
		try {
			result = await runSalesAgent(
				{ db: deps.db, store: deps.store, runtime: deps.runtime, streamFn: deps.streamFn },
				{ goal, scope: scopeOf(request), customerKey, conversationId, history },
			);
		} catch (error) {
			createReflectionCase(deps.db, {
				caseType: "run_failed",
				detail: { error: error instanceof Error ? error.message : String(error), goal: goal.slice(0, 200) },
			});
			return reply.code(500).send({ error: "agent_run_failed", message: error instanceof Error ? error.message : String(error) });
		}
		finally {
			await deps.quota.releaseAgentRun();
		}
		return { runId: result.runId, final: result.final, hasResponse: Boolean(result.final) };
	});

	// 会话事件流(SSE):微信等外部渠道写入消息或改标题时,网页端同步更新,不用手动刷新
	app.get("/api/v1/agent/threads/stream", async (request, reply) => {
		reply.hijack();
		const raw = reply.raw;
		raw.writeHead(200, {
			"Content-Type": "text/event-stream; charset=utf-8",
			"Cache-Control": "no-cache, no-transform",
			Connection: "keep-alive",
			"X-Accel-Buffering": "no",
		});
		raw.write(": connected\n\n");
		const scope = scopeOf(request);
		const unsubscribe = subscribeThreadEvents((event) => {
			if (!canDeliverThreadEvent(deps.db, scope, event)) return;
			try {
				raw.write(`data: ${JSON.stringify(event)}\n\n`);
			} catch {
				// 客户端已断开:由 close 事件负责清理
			}
		});
		const heartbeat = setInterval(() => {
			try {
				raw.write(": ping\n\n");
			} catch {
				// 同上
			}
		}, 15000);
		request.raw.on("close", () => {
			clearInterval(heartbeat);
			unsubscribe();
		});
		return reply;
	});
	app.post("/api/v1/agent/threads", async (request, reply) => {
		const visibility = threadVisibilityOf(scopeOf(request));
		// 登录态残缺时不创建「无主会话」:它谁都看不到,只会变成库里的黑洞数据。
		if (!visibility) return reply.code(403).send({ error: "forbidden", message: "当前登录态缺少账号归属,无法创建会话" });
		return createThread(deps.db, "", visibility.all ? null : visibility.ownerId);
	});

	app.delete("/api/v1/agent/threads", async (request) => {
		const visibility = threadVisibilityOf(scopeOf(request));
		// 关键:可见范围为 undefined 时一条 DELETE 都不能发。旧实现在这里把
		// scope.ownerId(undefined) 传给 deleteAllThreads,被解释成「清全部」。
		if (!visibility) return { removed: 0 };
		// 先按归属清理运行记录(执行计划/事件时间线),再删线程:member 分支的子查询依赖 agent_threads 行,
		// 必须在 deleteAllThreads 删除这些行之前执行,否则查不到 id 会漏删。
		if (visibility.all) {
			// 管理员:沿用原语义,全清
			deps.db.prepare("DELETE FROM agent_events WHERE thread_id IS NOT NULL").run();
			deps.db.prepare("DELETE FROM agent_plans WHERE thread_id IS NOT NULL").run();
		} else {
			// 成员:只清自己账号名下线程的运行记录,避免删光/污染其他账号(SQLite/MySQL 均支持该子查询写法)
			deps.db.prepare("DELETE FROM agent_events WHERE thread_id IN (SELECT id FROM agent_threads WHERE owner_id = ?)").run(visibility.ownerId);
			deps.db.prepare("DELETE FROM agent_plans WHERE thread_id IN (SELECT id FROM agent_threads WHERE owner_id = ?)").run(visibility.ownerId);
		}
		const removed = deleteAllThreads(deps.db, visibility);
		return { removed };
	});

	app.get("/api/v1/agent/threads", async (request) => {
		const visibility = threadVisibilityOf(scopeOf(request));
		if (!visibility) return { threads: [] };
		const threads = listThreads(deps.db, config.agentThreadsLimit, visibility);
		return { threads };
	});

	app.get<{ Params: { id: string } }>("/api/v1/agent/threads/:id", async (request, reply) => {
		const thread = loadOwnedThread(request, request.params.id);
		if (!thread) return reply.code(404).send({ error: "thread_not_found", message: "会话不存在" });
		const messages = listThreadMessages(deps.db, thread.id).map((m) => ({
			id: m.id,
			seq: m.seq,
			role: m.role,
			content: m.content,
			createdAt: m.createdAt,
		}));
		return { thread, messages };
	});

	app.get<{ Params: { id: string } }>("/api/v1/agent/threads/:id/export", async (request, reply) => {
		const thread = loadOwnedThread(request, request.params.id);
		if (!thread) return reply.code(404).send({ error: "thread_not_found", message: "会话不存在" });
		const messages = listThreadMessages(deps.db, thread.id).map((m) => ({
			id: m.id,
			seq: m.seq,
			role: m.role,
			content: m.content,
			createdAt: m.createdAt,
		}));
		return { thread, messages };
	});

	app.delete<{ Params: { id: string } }>("/api/v1/agent/threads/:id", async (request, reply) => {
		const owned = loadOwnedThread(request, request.params.id);
		const removed = owned ? deleteThread(deps.db, request.params.id) : false;
		if (!removed) return reply.code(404).send({ error: "thread_not_found", message: "会话不存在" });
		if (removed) {
			removeKanbanByThread(deps.db, request.params.id);
			// 任务删除后不再保留该会话的任何运行记录(看板/执行计划/事件时间线/停止键)
			deps.db.prepare("DELETE FROM agent_events WHERE thread_id = ?").run(request.params.id);
			deps.db.prepare("DELETE FROM agent_plans WHERE thread_id = ?").run(request.params.id);
			clearStopSignal(request.params.id).catch(() => undefined);
		}
		return { removed: true };
	});

	app.post<{ Params: { id: string } }>("/api/v1/agent/threads/:id/stop", async (request, reply) => {
		const thread = loadOwnedThread(request, request.params.id);
		if (!thread) return reply.code(404).send({ error: "thread_not_found", message: "会话不存在" });
		await setStopSignal(thread.id);
		return { stopped: true };
	});

	app.get<{ Params: { id: string } }>("/api/v1/agent/threads/:id/summary", async (request, reply) => {
		const thread = loadOwnedThread(request, request.params.id);
		if (!thread) return reply.code(404).send({ error: "thread_not_found", message: "会话不存在" });
		let summary = getThreadSummary(deps.db, thread.id);
		if (!summary) {
			try {
				const text = ensureThreadSummary(deps.db, thread.id);
				summary = { id: "", threadId: thread.id, summary: text, messageSeqUntil: 0, createdAt: "", updatedAt: "" };
			} catch {
				return { threadId: thread.id, summary: null };
			}
		}
		return { threadId: thread.id, summary: summary?.summary ?? null, messageSeqUntil: summary?.messageSeqUntil ?? 0 };
	});

	app.post<{ Params: { id: string }; Body: { goal?: string } }>("/api/v1/agent/threads/:id/run-stream", async (request, reply) => {
		const thread = loadOwnedThread(request, request.params.id);
		if (!thread) return reply.code(404).send({ error: "thread_not_found", message: "会话不存在" });
		const goal = request.body?.goal;
		if (!goal || !goal.trim()) return reply.code(400).send({ error: "goal is required" });
		// 上下文:增量游标压缩(thread_summaries.message_seq_until 只处理新消息,旧摘要注入;超 token 阈值才压缩中间)
		const built = buildContextForThread(deps.db, thread.id, { goal });
		let history = built.messages.map((m) => ({ role: m.role as AgentMessage["role"], content: stripChartsForHistory(m.content) })) as AgentMessage[];
		
		// agent 并发额度:超限就正常回 429(此时还没 hijack,能正常发响应)
		const streamSlot = await deps.quota.tryAcquireAgentRun();
		if (!streamSlot.allowed) {
			reply.header("Retry-After", String(Math.ceil(streamSlot.retryAfterMs / 1000)));
			return reply.code(429).send({ error: "too_many_runs", message: `同时执行的任务已达上限(${streamSlot.retryAfterMs}ms 后重试)`, retryAfterMs: streamSlot.retryAfterMs });
		}

		// "接管原生 HTTP 响应"、用来做流式输出
		// reply.hijack(); —— 接管响应，Fastify 别再插手
		reply.hijack();
		reply.raw.setHeader("Content-Type", "application/x-ndjson; charset=utf-8");
		reply.raw.setHeader("Cache-Control", "no-cache");
		// 告诉浏览器/中间层不要缓存这个响应。
		// 因为是实时流，缓存了就没意义（甚至有害）。
		// 注意：no-cache 不是"不缓存"，而是"每次用前都要向服务器验证"。真正的"完全不存"是 no-store。但这里意图就是避免拿到旧数据。

		reply.raw.setHeader("X-Accel-Buffering", "no");
		// reply.raw.setHeader("X-Accel-Buffering", "no") —— 关闭 Nginx 缓冲

		const write = (obj: unknown) => reply.raw.write(JSON.stringify(obj) + "\n");

		// 客户端中断:连接关闭(关页面/断网/用户取消)时触发 agent 取消,不再继续执行/落库
		const abortController = new AbortController();
		let clientGone = false;
		const onClientClose = () => { clientGone = true; abortController.abort(); setStopSignal(thread.id).catch(() => undefined); };
		request.raw.once("close", onClientClose);
		try {
			const result = await runSalesAgentWithPlan(
				{ db: deps.db, store: deps.store, runtime: deps.runtime, streamFn: deps.streamFn },
				{ goal, scope: scopeOf(request), history, threadId: thread.id, signal: abortController.signal, onProgress: (e: unknown) => write(e) },
			);
			appendThreadMessage(deps.db, thread.id, "user", [{ type: "text", text: goal }]);
			// 运行期间客户端已断开:不落库、不写流,直接收尾
			if (clientGone) { reply.raw.destroy(); return reply; }
			if (result.final?.answer) {
				appendThreadMessage(deps.db, thread.id, "assistant", [{ type: "text", text: result.final.answer }]);
			}
			if (!thread.title) {
				const t = goal.replace(/\s+/g, " ").trim();
				setThreadTitle(deps.db, thread.id, t.length > 24 ? t.slice(0, 24) + "…" : t);
			}
			try {
				ensureThreadSummary(deps.db, thread.id);
			} catch (error) {
				console.warn(`[context] 摘要落库失败: ${error instanceof Error ? error.message : String(error)}`);
			}
			clearStopSignal(thread.id).catch(() => undefined);
			write({ type: "final", threadId: thread.id, runId: result.runId, final: result.final });
			request.raw.removeListener("close", onClientClose);
			reply.raw.end();
		} catch (error) {
			request.raw.removeListener("close", onClientClose);
			if (abortController.signal.aborted) {
				// 客户端已中断:尝试通知前端(连接可能已断,写失败忽略)
				try { write({ type: "cancelled", reason: "client_disconnected" }); reply.raw.end(); } catch { reply.raw.destroy(); }
			} else {
				write({ type: "error", error: error instanceof Error ? error.message : String(error) });
				reply.raw.end();
			}
		} finally {
			await deps.quota.releaseAgentRun();
		}
		return reply;
	});

	// 多代理汇总:前端轮询看板确认子任务全部完成后调用,协调者读看板生成最终答复
	app.post<{ Params: { id: string }; Body: { runId?: string } }>("/api/v1/agent/threads/:id/multi-summary", async (request, reply) => {
		const thread = loadOwnedThread(request, request.params.id);
		if (!thread) return reply.code(404).send({ error: "thread_not_found", message: "会话不存在" });
		const runId = request.body?.runId;
		const plan = runId ? getAgentPlanByRun(deps.db, runId) : undefined;
		if (!plan) return reply.code(400).send({ error: "plan_not_found", message: "未找到该会话的执行计划" });
		// runId 必须属于当前会话:否则会拿别的会话的执行计划在本会话生成汇总(越权且口径错乱)
		if (plan.threadId !== thread.id) return reply.code(400).send({ error: "plan_thread_mismatch", message: "执行计划不属于该会话" });
		const goal = plan.goal;
		const result = await collectMultiAgentFlow(
			{ db: deps.db, store: deps.store, runtime: deps.runtime, streamFn: deps.streamFn },
			{ goal, scope: scopeOf(request), threadId: thread.id },
			JSON.parse(plan.planJson),
		);
		return { final: result.final ?? null };
	});

	app.post<{ Params: { name: string }; Body: { params?: Record<string, unknown> } }>("/api/v1/agent/tools/:name/page", async (request, reply) => {
		try {
			return await executeToolPage({ db: deps.db, scope: scopeOf(request) }, request.params.name, request.body?.params ?? {});
		} catch (error) {
			return reply.code(400).send({ error: "tool_page_failed", message: error instanceof Error ? error.message : String(error) });
		}
	});

	app.get<{ Params: { runId: string } }>("/api/v1/agent/:runId/timeline", async (request) => {
		// 越权返回空事件(fail-closed),不暴露该 runId 是否存在
		if (!canSeeRunEvents(request, request.params.runId)) return { runId: request.params.runId, events: [] };
		const events = listAgentEvents(deps.db, request.params.runId);
		return { runId: request.params.runId, events };
	});

	app.get<{ Params: { runId: string } }>("/api/v1/agent/:runId/steps", async (request) => {
		// 越权返回空 steps(连 tool_end 完整 payload 也不再吐出),不暴露该 runId 是否存在
		if (!canSeeRunEvents(request, request.params.runId)) return { runId: request.params.runId, steps: [] };
		const rows = listAgentEvents(deps.db, request.params.runId);
		const steps = [];
		for (const e of rows) {
			if (e.eventType !== "tool_start" && e.eventType !== "tool_end") continue;
			let summary = "";
			if (e.payloadJson) {
				try {
					const p = JSON.parse(e.payloadJson);
					if (e.eventType === "tool_start") {
						summary = JSON.stringify(p);
					} else {
						const txt = Array.isArray(p?.content) ? p.content.map((c: any) => c?.text ?? "").join(" ").trim() : "";
						summary = txt || JSON.stringify(p);
					}
				} catch {
					summary = e.payloadJson;
				}
			}
			let details: unknown;
			if (e.eventType === "tool_end" && e.payloadJson) {
				try {
					details = JSON.parse(e.payloadJson);
				} catch {
					details = undefined;
				}
			}
			steps.push({ seq: e.seq, eventType: e.eventType, toolName: e.toolName, summary, details });
		}
		return { runId: request.params.runId, steps };
	});
}
