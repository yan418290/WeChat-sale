import { randomUUID } from "node:crypto";
import type { DatabaseSync } from "node:sqlite";
import { Agent, type AgentMessage, type StreamFn } from "@earendil-works/pi-agent-core";
import { requiredModel, type ModelRuntime } from "./models.js";
import { createModelRegistry } from "./models.js";
import { getSalesAgentSystemPrompt } from "../prompts/sales-agent.js";
import { getPlannerPrompt, getCoordinatorPrompt, describeScope } from "../prompts/multi-agent.js";
import { createPlanTools, createSalesAgentTools, systemPlanTool } from "./agent-tools.js";
import { config } from "../env.js";
import { createTimelineRecorder, type TimelineRecorder } from "../services/timeline.js";
import { consumeKanbanSubagents, createKanbanTask, listKanbanCards, resetKanban, updateKanbanCard } from "../services/routes/agent/index.js";
import { rewriteQueryBilingual } from "../mcp/query-rewrite.js";
import type { ToolRecallState } from "../mcp/tool-discovery.js";
import { listCapabilityStates } from "./tables/agents/capabilities.js";
import { recordAgentPlan, updateAgentPlan } from "./tables/agents/plans.js";
import { listAgentEvents } from "./tables/agents/events.js";
import { toClientEvents } from "./events-adapter.js";
import { toolLabel } from "./capabilities.js";
import type { SessionStore } from "./sessions.js";
import type { DataScope } from "../services/routes/helpers.js";
import { registerScope } from "../services/agent-scope-registry.js";

export interface SalesAgentDeps {
	db: DatabaseSync;
	store: SessionStore;
	runtime?: ModelRuntime;
	streamFn?: StreamFn;
}

export interface AgentProgressEvent {
	type: "tool_start" | "tool_end" | "tool_update" | "plan" | "verified" | "text_delta";
	toolCallId?: string;
	toolName?: string;
	label?: string;
	payload?: unknown;
}

export interface SalesAgentInput {
	goal: string;
	/** 当前请求的数据可见范围:贯穿规划/执行/协调/子代理全链路,必填。 */
	scope: DataScope;
	customerKey?: string;
	conversationId?: string;
	history?: AgentMessage[];
	onProgress?: (event: AgentProgressEvent) => void;
	plan?: PlanDetails; // 执行计划(注入【执行计划】上下文)
	collectExecutedTools?: boolean; // 收集本轮实际调用工具(用于验证)
	enablePlan?: boolean; // 新输入入口:为 true 时工具列表附加 emit_plan,由模型自主决定是否规划
	threadId?: string; // 当前会话 ID:看板按会话隔离,只展示该会话的任务
	signal?: AbortSignal; // 客户端中断信号:触发后终止 agent 循环(取消在途模型请求/工具执行)

}
export class AgentCancelledError extends Error {
	constructor(message = "agent run cancelled") {
		super(message);
		this.name = "AgentCancelledError";
	}
}

export interface PlanStep {
	step: string;
	tool: string;
	purpose: string;
}

export interface PlanDetails {
	mode?: "none" | "single" | "multi"; // 执行模式:none 无需计划直接执行;single 单代理 / multi 多代理并行
	subtasks?: Array<{ title: string; goal: string; tools?: string[]; shareOutput?: boolean }>; // multi 模式下的子任务清单(shareOutput: 子代理是否可看到其他子代理最新输出)
	summary?: string;
	steps: PlanStep[];
}

export interface PlanVerification {
	planned: number;
	executed: string[];
	coveredTools: string[];
	missingTools: string[];
	summary: string;
}

export interface AgentFinal {
	answer: string;
	summary?: string;
	nextSteps: string[];
}



/**
 * 表格保真:收集本轮工具返回的原始 Markdown 表格(details.rawTable / details.table)。
 * 模型可能转述/重排表格,最终答复生成后若未包含原文,则原样追加,只允许模型在数据基础上总结。
 */
function collectRawTables(messages: unknown[]): string[] {
	const tables: string[] = [];
	for (const message of messages) {
		const m = message as { role?: string; details?: Record<string, unknown> };
		if (m.role !== "toolResult" || !m.details) continue;
		const raw =
			typeof m.details.rawTable === "string"
				? m.details.rawTable
				: typeof m.details.table === "string"
					? m.details.table
					: undefined;
		if (raw && raw.includes("|") && !tables.includes(raw)) tables.push(raw);
	}
	return tables;
}

/** 剔除 Markdown 表格:移除代码块外所有以 | 开头的行(模型自造/转述的表格一律不允许出现在答复里)。 */
/** 给模型构造历史时清理图表代码块:把 ```echarts ... ``` 替换为 [图表] 占位,避免模型复述/转义历史图表 JSON。 */
export function stripChartsForHistory(content: unknown): unknown {
	const strip = (t: string) => t.replace(/```echarts\s*\n?[\s\S]*?```/g, "[图表]");
	if (typeof content === "string") return strip(content);
	if (Array.isArray(content)) {
		return content.map((item) => {
			const c0 = item as { type?: string; text?: string };
			return c0 && typeof c0.text === "string" ? { ...c0, text: strip(c0.text) } : item;
		});
	}
	return content;
}

export function stripMarkdownTables(text: string): string {
	const lines = text.split("\n");
	const out: string[] = [];
	let inFence = false;
	for (const line of lines) {
		if (/^\s*```/.test(line)) {
			inFence = !inFence;
			out.push(line);
			continue;
		}
		if (!inFence && line.trim().startsWith("|")) continue;
		out.push(line);
	}
	return out.join("\n").replace(/\n{3,}/g, "\n\n").trim();
}

/** 一条工具结果里可保真的原文:Markdown 表格 + ECharts 块。 */
interface ToolArtifacts {
	table?: string;
	chart?: string;
}

/** 本轮工具返回的原始呈现件(按工具调用顺序,已去重)。 */
interface RawArtifacts {
	tables: string[];
	charts: string[];
}

/**
 * 从一条工具结果里取出原文:
 *   - 表格:details.rawTable / details.table(含 "|" 才认,避免把普通文本当表格);
 *   - 图表:正文里的 ```echarts 代码块。
 */
function artifactsOf(payload: { content?: unknown; details?: unknown } | undefined): ToolArtifacts {
	if (!payload) return {};
	const details = (payload.details ?? {}) as Record<string, unknown>;
	const raw = typeof details.rawTable === "string" ? details.rawTable : typeof details.table === "string" ? details.table : undefined;
	const table = raw && raw.includes("|") ? raw.trim() : undefined;
	const text = assistantText(payload.content);
	const blocks: string[] = [];
	const re = /```echarts\s*\n?([\s\S]*?)```/g;
	let mm: RegExpExecArray | null;
	while ((mm = re.exec(text)) !== null) blocks.push("```echarts\n" + mm[1].trim() + "\n```");
	return { table, chart: blocks.length ? blocks.join("\n\n") : undefined };
}

/** 汇总多个工具结果的原文(表格/图表各自去重,保持调用顺序)。 */
function collectRawArtifacts(sources: Array<{ content?: unknown; details?: unknown } | undefined>): RawArtifacts {
	const tables: string[] = [];
	const charts: string[] = [];
	for (const src of sources) {
		const art = artifactsOf(src);
		if (art.table && !tables.includes(art.table)) tables.push(art.table);
		if (art.chart && !charts.includes(art.chart)) charts.push(art.chart);
	}
	return { tables, charts };
}

/** 单代理路径:采集源就是本轮 agent 消息里的 toolResult。 */
function messageToolSources(messages: unknown[]): Array<{ content?: unknown; details?: unknown }> {
	const out: Array<{ content?: unknown; details?: unknown }> = [];
	for (const message of messages) {
		const m = message as { role?: string; content?: unknown; details?: unknown };
		if (m.role !== "toolResult") continue;
		out.push({ content: m.content, details: m.details });
	}
	return out;
}

/**
 * 多代理路径:子代理的工具结果不在协调者的 messages 里,而在各自的运行轨迹(agent_events)里。
 * 子代理的运行标识是 sub-<卡片 id>,按卡片顺序取回它们的 tool_end 载荷即可。
 */
function subagentToolSources(db: DatabaseSync, cardIds: string[]): Array<{ content?: unknown; details?: unknown }> {
	const out: Array<{ content?: unknown; details?: unknown }> = [];
	for (const cardId of cardIds) {
		for (const event of listAgentEvents(db, `sub-${cardId}`)) {
			if (event.eventType !== "tool_end" || !event.payloadJson) continue;
			try {
				out.push(JSON.parse(event.payloadJson) as { content?: unknown; details?: unknown });
			} catch {
				// 轨迹里的坏行忽略,不影响答复
			}
		}
	}
	return out;
}

/**
 * 表格 + 图表保真:以工具原文为准补齐最终答复。
 *   - 有工具表格时:先剔除模型自己输出的 Markdown 表格(避免转述/重排/篡改),再按调用顺序追加**全部**工具表格;
 *   - 图表块同理,只补答复里还没有的那些。
 */
function appendRawArtifacts(answer: string, artifacts: RawArtifacts): string {
	let out = String(answer ?? "");
	if (artifacts.tables.length > 0) {
		out = stripMarkdownTables(out);
		for (const table of artifacts.tables) out = out.replace(table, "");
		out = out.replace(/\n{3,}/g, "\n\n").trim();
		out = (out ? out + "\n\n" : "") + artifacts.tables.join("\n\n");
	}
	const missingCharts = artifacts.charts.filter((chart) => !out.includes(chart));
	if (missingCharts.length > 0) out = (out ? out + "\n\n" : "") + missingCharts.join("\n\n");
	return out;
}
/** 从 assistant 消息 content(TextContent[] 或字符串)提取纯文本。 */
function assistantText(content: unknown): string {
	if (!content) return "";
	if (typeof content === "string") return content;
	if (Array.isArray(content)) {
		return content
			.map((c) => {
				const item = c as { type?: string; text?: string };
				return typeof item?.text === "string" ? item.text : "";
			})
			.join("");
	}
	return "";
}
export interface SalesAgentResult {
	runId: string;
	final?: AgentFinal;
	messages: unknown[];
	plan?: PlanDetails;
	verification?: PlanVerification;
	executedTools?: string[];
}

export async function runSalesAgent(deps: SalesAgentDeps, input: SalesAgentInput): Promise<SalesAgentResult> {
	const { db, store } = deps;
	if (!input.goal || !input.goal.trim()) throw new Error("goal is empty");

	const runtime = deps.runtime ?? createModelRegistry();
	const streamFn = deps.streamFn ?? runtime.streamFn;

	const model = requiredModel(runtime);

	const basePrompt = getSalesAgentSystemPrompt({
		companyName: config.companyName,
		teamName: config.teamName,
		scope: input.scope,
	});
	// 自适应规划:模型可先调用 emit_plan 输出执行计划再执行(复杂任务),也可直接执行(简单任务)
	const planHint = input.enablePlan
		? "\n\n【可选规划】如果任务需要多步骤/多数据源/并行拆解,请先调用 emit_plan 输出执行计划(模式 single 或 multi),再按计划执行;简单任务(单步查询/直接回答)直接调用业务工具完成,不需要规划。"
		: "";
	const systemPrompt = (input.plan && input.plan.steps?.length
		? `${basePrompt}\n\n【执行计划】按以下计划执行,可依据实际结果灵活调整顺序,但不要遗漏关键步骤:\n${input.plan.steps.map((s, i) => `${i + 1}. ${s.step}${s.tool ? ` (工具:${s.tool})` : ""} - ${s.purpose}`).join("\n")}`
		: basePrompt) + planHint;
	const capabilityStates = listCapabilityStates(db);
	const disabled = new Set(capabilityStates.filter((c) => !c.enabled).map((c) => c.name));
	// traceHolder:让工作流步骤事件写入当前运行的 recorder(步骤轨迹与 agent 轨迹同缓冲,seq 连续)
	const traceHolder: { recorder?: TimelineRecorder } = {};
	// recallState:工具挂载阶段写入"是否进编目、编目里有多少工具";下面据此决定要不要做双语 query 改写
	const recallState: ToolRecallState = {};
	const tools = (await createSalesAgentTools({ db, store, scope: input.scope, traceHolder, recallState, threadId: input.threadId })).filter(
		(t) => t.name === "emit_final" || !disabled.has(t.name),
	);

	// 新输入:附加 emit_plan(不中断执行),模型自主决定是否需要规划;执行中/子代理阶段不带此工具
	if (input.enablePlan) {
		tools.push(systemPlanTool({ terminate: false }));
	}

	const runId = randomUUID();
	const annotations: string[] = [];
	// 把“目标客户/目标会话”附加到用户目标上
	// 如果调用方带了 customerKey（这次任务针对哪个客户）或 conversationId（针对哪段会话），就把它们拼到用户目标后面再发给模型
	if (input.customerKey) annotations.push(`目标客户标识: ${input.customerKey}`);
	if (input.conversationId) annotations.push(`目标会话 ID: ${input.conversationId}`);
	const goalText = annotations.length ? `${input.goal}\n\n${annotations.join("\n")}` : input.goal;

	// 工具(含 MCP)数量超过阈值(即进了编目模式)才触发双语 query 改写:一次模型调用,
	// 换来"中文 query 召回中文描述的工具 + 英文 query 召回英文描述的工具"两条召回通道。
	// 开关关闭 / 超时 / 解析失败都会退回用户原话,不阻塞本轮执行。
	if (config.toolsCatalogBilingualEnabled && recallState.catalog?.active) {
		recallState.bilingual = await rewriteQueryBilingual(input.goal, {
			toolCount: recallState.catalog.toolCount,
			timeoutMs: config.toolsCatalogRewriteTimeoutMs,
		});
	}

	const stateMessages = Array.isArray(input.history) ? input.history : [];
	const agent = new Agent({
		sessionId: runId,
		streamFn,
		initialState: { systemPrompt, tools: tools as never, model, messages: stateMessages },
	});

	const onAbort = () => agent.abort();
	if (input.signal) {
		if (input.signal.aborted) onAbort();
		else input.signal.addEventListener("abort", onAbort, { once: true });
	}
	
	// 订阅事件：落库 + 收集工具 + 转发前端
	const executedTools: string[] = [];
	const recorder = createTimelineRecorder(db, { conversationId: runId, threadId: input.threadId });
	traceHolder.recorder = recorder; // 工作流步骤事件绑定到本次运行轨迹
	agent.subscribe((event) => {
		recorder.listen(event);  // 把事件写进 agent_events 表(可回放)
		// 多代理短路:模型 emit_plan 选择 multi 时,立即终止执行,由 runSalesAgentWithPlan 走多代理流程
		if (input.enablePlan) {
			for (const ce of toClientEvents(event)) {
				if (ce.type === "tool_end" && ce.toolName === "emit_plan" && (ce.payload as { mode?: string } | undefined)?.mode === "multi") {
					agent.abort();
				}
			}
		}
		if (input.collectExecutedTools) {
			for (const ce of toClientEvents(event)) {
				if (ce.type === "tool_start" && ce.toolName && !executedTools.includes(ce.toolName)) executedTools.push(ce.toolName);
			}
		}
		if (input.onProgress) {
			for (const ce of toClientEvents(event)) {
				if (ce.type === "tool_start" || ce.type === "tool_end" || ce.type === "tool_update" || ce.type === "text_delta") {
					input.onProgress({ type: ce.type, toolCallId: ce.toolCallId, toolName: ce.toolName, label: toolLabel(ce.toolName), payload: ce.payload });
				}
			}
		}
	});

	try {
		await agent.prompt(goalText);
		await recorder.flush();
	} catch (error) {
		await recorder.flush().catch(() => undefined);
		throw error;
	} finally {
		if (input.signal) input.signal.removeEventListener("abort", onAbort);
	}
	// 客户端中断:prompt 正常返回(消息 stopReason=aborted),但按取消处理,不产出最终答复
	if (input.signal?.aborted) throw new AgentCancelledError("agent run cancelled by client");

	const messages = agent.state.messages;

	// 提取模型自主调用的执行计划(enablePlan 入口;模型可能不调用,此时 plan 为空)
	let plan: PlanDetails | undefined;
	for (const message of messages) {
		if (message.role === "toolResult" && (message as { toolName?: string }).toolName === "emit_plan") {
			const d = (message as { details?: PlanDetails }).details;
			if (d && (Array.isArray(d.steps) && d.steps.length || d.mode === "multi" && Array.isArray(d.subtasks) && d.subtasks.length)) {
				plan = d;
			}
		}
	}
	let final: AgentFinal | undefined;
	for (const message of messages) {
		if (message.role === "toolResult" && (message as { toolName?: string }).toolName === "emit_final") {
			const details = (message as { details?: Partial<AgentFinal> }).details;
			if (details?.answer) {
				final = {
					answer: details.answer,
					summary: details.summary,
					nextSteps: Array.isArray(details.nextSteps) ? details.nextSteps : [],
				};
			}
		}
	}
	// 兜底:模型可能不调用 emit_final 而直接输出普通文本;此时把最后一条 assistant 文本作为最终答复
	if (!final) {
		for (let i = messages.length - 1; i >= 0; i--) {
			const message = messages[i] as { role?: string; content?: unknown };
			if (message.role !== "assistant") continue;
			const text = assistantText(message.content);
			if (text.trim()) {
				final = { answer: text.trim(), summary: undefined, nextSteps: [] };
				break;
			}
		}
	}

	// 表格 + 图表保真:模型若未原样呈现工具原文(转述/重排/丢掉),在最终答复末尾补齐
	if (final?.answer) final.answer = appendRawArtifacts(final.answer, collectRawArtifacts(messageToolSources(messages)));
	return { runId, final, messages, executedTools, plan };
}

/** 规划阶段:只用 emit_plan,输出执行计划(不执行任何工具)。 */
export async function runPlanPhase(deps: SalesAgentDeps, input: { goal: string; scope: DataScope; signal?: AbortSignal }): Promise<PlanDetails> {
	const runtime = deps.runtime ?? createModelRegistry();
	const streamFn = deps.streamFn ?? runtime.streamFn;
	const model = requiredModel(runtime);

	const salesTools = await createSalesAgentTools({ db: deps.db, store: deps.store, scope: input.scope });
	const toolNames = salesTools.map((t) => t.name);
	// 规划器能看到每个工具的用途(与执行阶段 tools 定义同源),避免只凭名字猜测
	const toolDescriptions = salesTools.map((t) => t.name + ": " + (t.description ?? ""));
	const systemPrompt = getPlannerPrompt({ goal: input.goal, toolNames, toolDescriptions, scopeText: describeScope(input.scope) });
	const agent = new Agent({
		sessionId: `plan-${randomUUID()}`,
		streamFn,
		initialState: { systemPrompt, tools: createPlanTools() as never, model, messages: [] },
	});
	const onAbort = () => agent.abort();
	if (input.signal) {
		if (input.signal.aborted) onAbort();
		else input.signal.addEventListener("abort", onAbort, { once: true });
	}
	try {
		await agent.prompt(input.goal);
	} finally {
		if (input.signal) input.signal.removeEventListener("abort", onAbort);
	}
	if (input.signal?.aborted) throw new AgentCancelledError("plan cancelled by client");

	for (const message of agent.state.messages as Array<{ role?: string; toolName?: string; details?: unknown }>) {
		if (message.role === "toolResult" && message.toolName === "emit_plan" && message.details) {
			const d = message.details as PlanDetails;
			const mode = d.mode === "none" ? "none" : d.mode === "multi" ? "multi" : "single";
			if (mode === "none") return { summary: d.summary, mode: "none", steps: [], subtasks: [] };
			if (Array.isArray(d.steps) && d.steps.length) return { summary: d.summary, mode: "single", steps: d.steps, subtasks: d.subtasks ?? [] };
			if (mode === "multi" && Array.isArray(d.subtasks) && d.subtasks.length) return { summary: d.summary, mode: "multi", steps: [], subtasks: d.subtasks };
		}
	}
	throw new Error("规划阶段未产出计划");
}

/** 验证:对照规划步骤拟用工具与实际调用工具,输出覆盖/缺失摘要。 */
export function verifyPlan(plan: PlanDetails, executedTools: string[]): PlanVerification {
	const planned = (plan.steps ?? []).map((s) => s.tool).filter(Boolean);
	const covered = planned.filter((t) => executedTools.includes(t));
	const missing = planned.filter((t) => !executedTools.includes(t));
	const summary =
		missing.length === 0
			? `计划 ${planned.length} 个工具步骤全部执行,验证通过。`
			: `计划 ${planned.length} 个工具步骤,已执行 ${covered.length} 个,未执行 ${missing.join("、")}。`;
	return { planned: planned.length, executed: [...new Set(executedTools)], coveredTools: covered, missingTools: missing, summary };
}

/** 多代理提交阶段:主代理把子任务写上看板(仅建卡,不等待执行;子代理由后台消费者异步并行执行)。 */
export async function submitMultiAgentFlow(deps: SalesAgentDeps, input: SalesAgentInput, plan: PlanDetails, runId: string): Promise<{ runId: string; threadId: string; cardIds: string[] }> {
	const subtasks = plan.subtasks ?? [];
	if (subtasks.length === 0) throw new Error("multi 模式缺少子任务清单(subtasks)");
	const threadId = input.threadId ?? "default";
	registerScope(threadId, input.scope);
	resetKanban(deps.db, threadId);
	const cardIds: string[] = [];
	for (const st of subtasks) {
		const card = createKanbanTask(deps.db, { threadId, title: st.title, goal: st.goal, tools: st.tools, shareEnabled: st.shareOutput === true });
		cardIds.push(card.id);
		if (input.onProgress) input.onProgress({ type: "tool_start", toolName: "kanban", label: "看板建卡", payload: { id: card.id, title: card.title } });
		if (input.onProgress) input.onProgress({ type: "tool_end", toolName: "kanban", label: "看板建卡", payload: { id: card.id, title: card.title } });
	}
	return { runId, threadId, cardIds };
}
/** 多代理汇总阶段:等待当前会话子代理全部完成(后台消费者驱动),协调者读看板汇总输出。 */
export async function collectMultiAgentFlow(deps: SalesAgentDeps, input: SalesAgentInput, plan: PlanDetails, opts: { threadId?: string; cardIds?: string[] } = {}): Promise<SalesAgentResult> {
	const runtime = deps.runtime ?? createModelRegistry();
	const streamFn = deps.streamFn ?? runtime.streamFn;
	const model = requiredModel(runtime);
	const threadId = opts.threadId ?? input.threadId ?? "default";
	const createdCardIds = opts.cardIds ?? listKanbanCards(deps.db, { threadId }).map((c) => c.id);

	// 等待子代理完成(后台消费者在跑;这里轮询直到全部就绪或超时)
	const deadline = Date.now() + config.subagentTimeoutMs;
	while (true) {
		const cards = listKanbanCards(deps.db, { threadId }).filter((c) => createdCardIds.includes(c.id));
		// 等待全部子任务进入终态(done/error);inprogress 卡不视为完成,否则协调者拿到的是未完成结果
		const allDone = cards.length > 0 && cards.every((c) => c.status === "done" || c.status === "error");
		if (allDone || Date.now() > deadline) break;
		// 监督:总超时之内,若某个 inprogress 卡长时间无心跳(无进展),主代理主动结束它
		const now = Date.now();
		for (const card of cards) {
			if (card.status !== "inprogress") continue;
			const last = new Date(card.updatedAt).getTime();
			if (!Number.isNaN(last) && now - last > 120_000) {
				updateKanbanCard(deps.db, card.id, { status: "error", error: "主代理判定子代理长时间无进展,主动结束" });
				console.warn(`[subagents] 主代理主动结束无进展子任务 ${card.id}`);
			}
		}
		await new Promise((r) => setTimeout(r, config.subagentPollIntervalMs));
	}
	const allCards = listKanbanCards(deps.db, { threadId }).filter((c) => createdCardIds.includes(c.id));
	const executed = allCards.map((c) => ({ id: c.id, title: c.title, status: c.status, result: c.result, error: c.error }));
	if (input.onProgress) input.onProgress({ type: "tool_end", toolName: "subagents", label: "子代理并行执行", payload: { count: executed.length, results: executed.map((c) => ({ id: c.id, title: c.title, status: c.status, result: c.result ? c.result.slice(0, 120) : null, error: c.error ?? null })) } });

	// 协调者汇总
	const coordinatorTools = (await createSalesAgentTools({ db: deps.db, store: deps.store, scope: input.scope, threadId: input.threadId })).filter(
		(t) => t.name === "kanban" || t.name === "emit_final" || t.name === "subagents",
	);
	const coordinatorPrompt = getCoordinatorPrompt({ goal: input.goal, scopeText: describeScope(input.scope) });
	const coordinator = new Agent({
		sessionId: "coord-" + randomUUID(),
		streamFn,
		initialState: { systemPrompt: coordinatorPrompt, tools: coordinatorTools as never, model, messages: [] },
	});
	coordinator.subscribe((event) => {
		if (!input.onProgress) return;
		for (const ce of toClientEvents(event)) {
			if (ce.type === "text_delta") {
				input.onProgress({ type: "text_delta", toolCallId: undefined, toolName: undefined, label: undefined, payload: ce.payload });
			}
		}
	});
	await coordinator.prompt("子代理已执行完毕,请检查看板结果并输出最终答复。");
	const messages = coordinator.state.messages;
	let final: AgentFinal | undefined;
	for (const message of messages) {
		if (message.role === "toolResult" && (message as { toolName?: string }).toolName === "emit_final") {
			const details = (message as { details?: Partial<AgentFinal> }).details;
			if (details?.answer) {
				final = { answer: details.answer, summary: details.summary, nextSteps: Array.isArray(details.nextSteps) ? details.nextSteps : [] };
			}
		}
	}
	if (!final) {
		for (let i = messages.length - 1; i >= 0; i--) {
			const m = messages[i] as { role?: string; content?: unknown };
			if (m.role !== "assistant") continue;
			const text = assistantText(m.content);
			if (text.trim()) { final = { answer: text.trim(), summary: undefined, nextSteps: [] }; break; }
		}
	}
	// 表格 + 图表保真:多代理模式下协调者看不到子代理的工具结果,从子代理运行轨迹里取原文补齐
	if (final?.answer) {
		final.answer = appendRawArtifacts(final.answer, collectRawArtifacts(subagentToolSources(deps.db, allCards.map((c) => c.id))));
	}
	return { runId: randomUUID(), final, messages, plan, executedTools: ["kanban", "subagents"] };
}

/** 多代理执行流:主代理把子任务写上看板 -> 子代理并行执行 -> 协调者读看板检查结果并 emit_final。 */
export async function runMultiAgentFlow(deps: SalesAgentDeps, input: SalesAgentInput, plan: PlanDetails): Promise<SalesAgentResult> {
	const runtime = deps.runtime ?? createModelRegistry();
	const streamFn = deps.streamFn ?? runtime.streamFn;
	const model = requiredModel(runtime);
	const subtasks = plan.subtasks ?? [];
	if (subtasks.length === 0) throw new Error("multi 模式缺少子任务清单(subtasks)");
	const threadId = input.threadId ?? "default";
	registerScope(threadId, input.scope);

	// 1) 主代理把子任务写上看板(看板按会话隔离,只展示当前会话的任务)
	resetKanban(deps.db, threadId);
	const createdCardIds: string[] = [];
	for (const st of subtasks) {
		const card = createKanbanTask(deps.db, { threadId, title: st.title, goal: st.goal, tools: st.tools, shareEnabled: st.shareOutput === true });
		createdCardIds.push(card.id);
		if (input.onProgress) input.onProgress({ type: "tool_start", toolName: "kanban", label: "看板建卡", payload: { id: card.id, title: card.title } });
		if (input.onProgress) input.onProgress({ type: "tool_end", toolName: "kanban", label: "看板建卡", payload: { id: card.id, title: card.title } });
	}

	// 2) 子代理并行执行(消费者,并发上限 2;子代理不可再派生/不可改看板)
	if (input.onProgress) input.onProgress({ type: "tool_start", toolName: "subagents", label: "子代理并行执行", payload: { count: subtasks.length } });
	const deadline = Date.now() + config.subagentTimeoutMs;
	while (true) {
		await consumeKanbanSubagents({ db: deps.db, runtime, streamFn }, { limit: 2, threadId });
		const pending = listKanbanCards(deps.db, { status: "pending", threadId }).length;
		if (pending === 0 || Date.now() > deadline) break;
		await new Promise((r) => setTimeout(r, config.subagentPollIntervalMs));
	}
	// 全部子任务就绪后,从看板读取当前会话的最终结果(后台消费者可能已代为执行部分卡片)
	const allCards = listKanbanCards(deps.db, { threadId }).filter((c) => createdCardIds.includes(c.id));
	const executed = allCards.map((c) => ({ id: c.id, title: c.title, status: c.status, result: c.result, error: c.error }));
	if (input.onProgress) input.onProgress({ type: "tool_end", toolName: "subagents", label: "子代理并行执行", payload: { count: executed.length, results: executed.map((c) => ({ id: c.id, title: c.title, status: c.status, result: c.result ? c.result.slice(0, 120) : null, error: c.error ?? null })) } });

	// 3) 协调者(主代理)读看板检查结果并汇总:只挂 kanban/subagents + emit_final,不注册业务工具
	const coordinatorTools = (await createSalesAgentTools({ db: deps.db, store: deps.store, scope: input.scope, threadId: input.threadId })).filter(
		(t) => t.name === "kanban" || t.name === "emit_final" || t.name === "subagents",
	);
	const coordinatorPrompt = getCoordinatorPrompt({ goal: input.goal, scopeText: describeScope(input.scope) });
	const coordinator = new Agent({
		sessionId: `coord-${randomUUID()}`,
		streamFn,
		initialState: { systemPrompt: coordinatorPrompt, tools: coordinatorTools as never, model, messages: [] },
	});
	coordinator.subscribe((event) => {
		if (!input.onProgress) return;
		for (const ce of toClientEvents(event)) {
			if (ce.type === "text_delta") {
				input.onProgress({ type: "text_delta", toolCallId: undefined, toolName: undefined, label: undefined, payload: ce.payload });
			}
		}
	});
	await coordinator.prompt("子代理已执行完毕,请检查看板结果并输出最终答复。");
	const messages = coordinator.state.messages;
	let final: AgentFinal | undefined;
	for (const message of messages) {
		if (message.role === "toolResult" && (message as { toolName?: string }).toolName === "emit_final") {
			const details = (message as { details?: Partial<AgentFinal> }).details;
			if (details?.answer) {
				final = { answer: details.answer, summary: details.summary, nextSteps: Array.isArray(details.nextSteps) ? details.nextSteps : [] };
			}
		}
	}
	if (!final) {
		for (let i = messages.length - 1; i >= 0; i--) {
			const m = messages[i] as { role?: string; content?: unknown };
			if (m.role !== "assistant") continue;
			const text = assistantText(m.content);
			if (text.trim()) { final = { answer: text.trim(), summary: undefined, nextSteps: [] }; break; }
		}
	}
	// 表格 + 图表保真:多代理模式下协调者看不到子代理的工具结果,从子代理运行轨迹里取原文补齐
	if (final?.answer) {
		final.answer = appendRawArtifacts(final.answer, collectRawArtifacts(subagentToolSources(deps.db, allCards.map((c) => c.id))));
	}
	return { runId: randomUUID(), final, messages, plan, executedTools: ["kanban", "subagents"] };
}

export async function runSalesAgentWithPlan(deps: SalesAgentDeps, input: SalesAgentInput): Promise<SalesAgentResult> {
	const runId = randomUUID();
	if (input.signal?.aborted) throw new AgentCancelledError("agent run cancelled by client");

	// 自适应:单 Agent 一次执行,工具列表附加 emit_plan,由模型自主决定是否规划
	// - 简单任务:模型不调用 emit_plan,直接执行业务工具并 emit_final
	// - 复杂任务:模型先 emit_plan(终止执行循环的 multi 除外),再按计划继续执行
	// - multi:模型 emit_plan(multi) 触发短路,此处改走多代理看板流程
	const result = await runSalesAgent(deps, { ...input, enablePlan: true, collectExecutedTools: true });
	const plan = result.plan;

	// 多代理:主代理把子任务提交到看板,子代理由后台消费者异步并行执行,前端轮询后调 multi-summary
	if (plan?.mode === "multi") {
		recordAgentPlan(deps.db, { runId, threadId: input.threadId, goal: input.goal, plan });
		if (input.onProgress) input.onProgress({ type: "plan", toolName: "emit_plan", label: "执行计划", payload: plan });
		const submitted = await submitMultiAgentFlow(deps, input, plan, runId);
		return { runId: submitted.runId, final: undefined, messages: [], plan, executedTools: ["kanban"] };
	}

	// 记录计划(简单任务无 plan,记 mode:none)
	const effectivePlan = plan ?? { summary: "无需计划,直接执行", mode: "none" as const, steps: [], subtasks: [] };
	recordAgentPlan(deps.db, { runId, threadId: input.threadId, goal: input.goal, plan: effectivePlan });
	if (plan && input.onProgress) input.onProgress({ type: "plan", toolName: "emit_plan", label: "执行计划", payload: plan });

	if (plan) {
		updateAgentPlan(deps.db, runId, { status: "executed", executedTools: result.executedTools });
		const verification = verifyPlan(plan, result.executedTools ?? []);
		updateAgentPlan(deps.db, runId, { status: "verified", verification });
		if (input.onProgress) input.onProgress({ type: "verified", toolName: "verify", label: "执行验证", payload: verification });
		return { ...result, runId, plan, verification };
	}

	// 无计划(简单任务):直接返回,不做验证
	updateAgentPlan(deps.db, runId, { status: "executed", executedTools: result.executedTools });
	return { ...result, runId, plan: effectivePlan, verification: { planned: 0, executed: result.executedTools ?? [], coveredTools: [], missingTools: [], summary: "简单任务,无需计划,直接执行。" } };
}
