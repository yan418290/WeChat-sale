import type { FastifyInstance } from "fastify";
import type { DatabaseSync } from "node:sqlite";
import type { AgentMessage, StreamFn } from "@earendil-works/pi-agent-core";
import { config } from "../../backend/env.js";
import { getUserById } from "../../backend/integrations_pi/tables/agents/users.js";
import { adminScope, denyScope } from "../../backend/services/data-scope-sql.js";
import type { DataScope } from "../../backend/services/routes/helpers.js";
import { isSharedDataStore } from "../../backend/services/routes/helpers.js";
import { runSalesAgent, stripChartsForHistory } from "../../backend/integrations_pi/agent-runtime.js";
import { appendThreadMessage } from "../../backend/integrations_pi/tables/agents/threads.js";
import { buildContextForThread } from "../../backend/services/context-compress.js";
import type { ModelRuntime } from "../../backend/integrations_pi/models.js";
import type { SessionStore } from "../../backend/integrations_pi/sessions.js";
import { getUpdates, toInbound } from "./ilink.js";
import { createLoginManager, type LoginManager, type LoginTicket } from "./login.js";
import { createWeixinDispatcher, type WeixinAgentRunner } from "./dispatch.js";
import { registerWeixinRoutes, type WeixinContext } from "./routes.js";
import { sendWeixinText, type WeixinSendOptions } from "./send.js";
import { maskId } from "./text.js";
import { WeixinDedup, clearAccount, listOwnerStateIds, readAccount, readSyncBuf, setContextToken, writeSyncBuf } from "./store.js";
import { runWeixinCommand } from "./commands.js";
import type { Quota } from "../../backend/services/quota.js";
import { publishThreadEvent } from "../../backend/services/thread-events.js";
import type { WeixinAccount, WeixinInbound, WeixinSendResult } from "./types.js";

/**
 * 微信通道装配:**每个登录账号绑自己的微信机器人**。
 *
 *   - 账号凭据、同步游标、context_token 按 owner(users.id)分槽(data/weixin/owners/<ownerId>/);
 *   - 每个 owner 一个独立的轮询循环,各自只收自己机器人的消息(多实例下按 owner 选主);
 *   - 联系人 / 消息 / 会话都带 owner_id,互相看不到;
 *   - 再登录就是换自己那个机器人:覆盖自己的凭据,不影响别人。
 *
 * 机器人数量 = 登录过的账号数,"扫码登录"只影响调用者自己的那个机器人。
 */

export interface WeixinRuntimeDeps {
	db: DatabaseSync;
	dataDir: string;
	store: SessionStore;
	runtime?: ModelRuntime;
	streamFn?: StreamFn;
	/** 额度:微信侧的 agent 轮次同样受限,超限先等一会儿再回忙话术 */
	quota?: Quota;
	/** 多实例:按 owner 选主(只有持锁实例拉该 owner 的消息) */
	isLeader?: (ownerId: string) => boolean;
}

const sleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, Math.max(0, ms)));

/** 本轮之前的会话历史:MCP/向量等上下文压缩逻辑与网页端共用同一套。 */
function weixinHistory(db: DatabaseSync) {
	return async (input: { threadId: string; goal: string }): Promise<AgentMessage[]> => {
		const built = buildContextForThread(db, input.threadId, { goal: input.goal });
		return built.messages.map((message) => ({
			role: message.role as AgentMessage["role"],
			content: stripChartsForHistory(message.content),
		})) as AgentMessage[];
	};
}

/** 微信机器人所属账号的数据可见范围:按 owner(users.id)现算,与该账号在网页端登录时一致。 */
function weixinOwnerScope(db: DatabaseSync, ownerId: string): DataScope {
	// SQLite 个人本地库:业务数据整库属于单用户,不需要按账号过滤
	if (!isSharedDataStore() || !config.authEnabled) return adminScope();
	const user = getUserById(db, ownerId);
	if (!user) return denyScope();
	if (user.role === "admin") return adminScope();
	const salesId = user.salesId ?? undefined;
	return { all: false, ownerId, salesId, denySales: !salesId };
}

/** 一条微信消息送进 agent 链路(聊天渠道走单 Agent 一次执行,不启用看板子代理)。 */
function createAgentRunner(deps: WeixinRuntimeDeps, ownerId: string): WeixinAgentRunner {
	return async ({ threadId, goal, history }) => {
		let slot = await deps.quota?.tryAcquireAgentRun();
		if (slot && !slot.allowed) {
			for (let attempt = 0; attempt < 3 && slot && !slot.allowed; attempt++) {
				await sleep(Math.min(5000, Math.max(1000, slot.retryAfterMs)));
				slot = await deps.quota!.tryAcquireAgentRun();
			}
			if (!slot.allowed) return { answer: config.weixinBusyText };
		}
		try {
			const result = await runSalesAgent(
				{ db: deps.db, store: deps.store, runtime: deps.runtime, streamFn: deps.streamFn },
				{ goal, scope: weixinOwnerScope(deps.db, ownerId), history, threadId },
			);
			const answer = result.final?.answer ?? "";
			if (answer) {
				appendThreadMessage(deps.db, threadId, "assistant", [{ type: "text", text: answer }]);
				publishThreadEvent({ type: "message", threadId, role: "assistant", text: answer });
			}
			return { runId: result.runId, answer };
		} finally {
			if (slot?.allowed) await deps.quota?.releaseAgentRun();
		}
	};
}

export interface WeixinBotStatus {
	/** 这个机器人属于哪个登录账号 */
	ownerId: string;
	enabled: boolean;
	loggedIn: boolean;
	accountId: string | null;
	polling: boolean;
	leader: boolean;
	lastPollAt: string | null;
	lastError: string | null;
	handled: number;
	allowFromCount: number;
}

export interface WeixinBotRuntime {
	start(): void;
	stop(): void;
	status(): WeixinBotStatus;
	startLogin(): Promise<LoginTicket>;
	pollLogin(id: string): Promise<LoginTicket>;
	sendText(to: string, text: string): Promise<WeixinSendResult>;
	logout(): void;
}

export function registerWeixin(app: FastifyInstance, deps: WeixinRuntimeDeps): () => void {
	const log = (line: string) => {
		if (config.logEnabled) console.log(line);
	};
	const agentRunnerByOwner = (ownerId: string) => createAgentRunner(deps, ownerId);
	/** 每个 owner 一个运行时(各自一个机器人 + 一条轮询循环)。 */
	const runtimes = new Map<string, WeixinBotRuntime>();

	const createRuntime = (ownerId: string): WeixinBotRuntime => {
		// 每个 owner 的 agent 链路都用该账号自己的数据可见范围,不能共用一份全局 runner
		const agentRunner = agentRunnerByOwner(ownerId);
		// 配置里给的账号只当作 default owner 的初始凭据(单用户/不登录场景);
		// 其余 owner 一律读自己槽位里的扫码结果,互不干扰。
		let account: WeixinAccount | undefined =
			ownerId === "default" && config.weixinAccountId && config.weixinToken
				? { accountId: config.weixinAccountId, token: config.weixinToken, baseUrl: config.weixinBaseUrl, userId: "", savedAt: "" }
				: readAccount(deps.dataDir, ownerId);

		const sendOptions = (): WeixinSendOptions | undefined =>
			account
				? {
						dataDir: deps.dataDir,
						ownerId,
						baseUrl: account.baseUrl || config.weixinBaseUrl,
						accountId: account.accountId,
						token: account.token,
						maxLength: config.weixinMaxMessageLength,
						retries: config.weixinSendRetries,
						retryDelayMs: config.weixinSendRetryDelayMs,
					}
				: undefined;

		const state = { running: false, lastPollAt: 0, lastError: "", handled: 0, stopRequested: false };
		const login: LoginManager = createLoginManager({
			dataDir: deps.dataDir,
			ownerId,
			baseUrl: config.weixinBaseUrl,
			botType: config.weixinBotType,
			timeoutMs: config.weixinPollTimeoutMs,
			ticketTtlMs: 10 * 60 * 1000,
		});
		const dedup = new WeixinDedup(config.weixinDedupTtlSeconds * 1000);

		const dispatchInbound = async (inbound: WeixinInbound): Promise<void> => {
			if (inbound.contextToken && account) setContextToken(deps.dataDir, ownerId, account.accountId, inbound.fromUserId, inbound.contextToken);
			const options = sendOptions();
			if (!options) return;
			const dispatcher = createWeixinDispatcher({
				db: deps.db,
				ownerId,
				autoReply: config.weixinAutoReply,
				agentTimeoutMs: config.weixinAgentTimeoutMs,
				allowFrom: config.weixinAllowFrom,
				unsupportedText: config.weixinUnsupportedText,
				ackText: config.weixinAckText,
				send: options,
				runAgent: agentRunner,
				buildHistory: weixinHistory(deps.db),
				handleCommand: config.weixinCommandsEnabled
					? (input) => runWeixinCommand({ db: deps.db, ownerId, openid: input.openid, sessionsLimit: config.weixinSessionsLimit, status: () => ({}) }, input.text)
					: undefined,
				onLog: log,
			});
			await dispatcher(inbound);
			state.handled += 1;
		};

		const start = (): void => {
			if (!account || state.running) return;
			state.running = true;
			state.stopRequested = false;
			let syncBuf = readSyncBuf(deps.dataDir, ownerId, account.accountId);
			void (async () => {
				let failures = 0;
				while (!state.stopRequested) {
					// 多实例:该 owner 的非主实例不拉消息(等待接管),避免两个进程抢同一条游标
					if (deps.isLeader && !deps.isLeader(ownerId)) {
						await sleep(2000);
						continue;
					}
					const current = account;
					if (!current) break;
					try {
						const response = await getUpdates({
							baseUrl: current.baseUrl || config.weixinBaseUrl,
							token: current.token,
							timeoutMs: config.weixinPollTimeoutMs,
							syncBuf,
						});
						const ret = Number(response.ret ?? 0);
						const errcode = Number(response.errcode ?? 0);
						if (ret !== 0 || errcode !== 0) {
							const expired = ret === -14 || errcode === -14;
							state.lastError = `getupdates ret=${ret} errcode=${errcode} ${String(response.errmsg ?? "")}`.trim();
							log(`[weixin] ${state.lastError}`);
							await sleep(expired ? 600_000 : Math.min(30_000, 2_000 * Math.max(1, ++failures)));
							continue;
						}
						failures = 0;
						state.lastError = "";
						state.lastPollAt = Date.now();
						const nextBuf = String(response.get_updates_buf ?? "");
						if (nextBuf && nextBuf !== syncBuf) {
							syncBuf = nextBuf;
							writeSyncBuf(deps.dataDir, ownerId, current.accountId, syncBuf);
						}
						const messages = Array.isArray(response.msgs) ? response.msgs : [];
						for (const raw of messages) {
							if (!raw || typeof raw !== "object") continue;
							const inbound = toInbound(raw as Record<string, unknown>);
							if (!inbound.fromUserId || inbound.fromUserId === current.accountId) continue;
							const key = inbound.messageId ? `id:${inbound.messageId}` : `text:${inbound.fromUserId}:${JSON.stringify(inbound.items).slice(0, 200)}`;
							if (dedup.isDuplicate(key)) continue;
							try {
								await dispatchInbound(inbound);
							} catch (error) {
								log(`[weixin] 入站处理失败: ${error instanceof Error ? error.message : String(error)}`);
							}
						}
					} catch (error) {
						failures += 1;
						state.lastError = error instanceof Error ? error.message : String(error);
						log(`[weixin] 轮询失败(${failures}): ${state.lastError}`);
						await sleep(Math.min(30_000, 2_000 * failures));
					}
				}
				state.running = false;
			})();
		};

		const status = (): WeixinBotStatus => ({
			ownerId,
			enabled: config.weixinEnabled,
			loggedIn: Boolean(account),
			accountId: account ? maskId(account.accountId) : null,
			polling: state.running,
			leader: deps.isLeader ? deps.isLeader(ownerId) : true,
			lastPollAt: state.lastPollAt ? new Date(state.lastPollAt).toISOString() : null,
			lastError: state.lastError || null,
			handled: state.handled,
			allowFromCount: config.weixinAllowFrom.length,
		});

		return {
			start,
			stop: () => {
				state.stopRequested = true;
			},
			status,
			startLogin: async () => login.start(),
			pollLogin: async (id: string) => {
				const ticket = await login.poll(id);
				if (ticket.status === "confirmed") {
					// 只覆盖"自己这个 owner"的凭据,不影响别人的机器人
					account = readAccount(deps.dataDir, ownerId);
					start();
				}
				return ticket;
			},
			sendText: async (to: string, text: string) => {
				const options = sendOptions();
				if (!options) return { ok: false, chunks: 0, error: "尚未登录微信,请先在控制台扫码登录。" };
				return sendWeixinText(options, to, text);
			},
			logout: () => {
				state.stopRequested = true;
				account = undefined;
				clearAccount(deps.dataDir, ownerId);
				log(`[weixin] owner=${ownerId} 已退出登录(需要重新扫码)`);
			},
		};
	};

	/** 取(或建)某个 owner 的运行时。 */
	const runtimeFor = (ownerId: string): WeixinBotRuntime => {
		const id = String(ownerId || "default");
		let rt = runtimes.get(id);
		if (!rt) {
			rt = createRuntime(id);
			runtimes.set(id, rt);
		}
		return rt;
	};

	if (!config.weixinEnabled) {
		log("[weixin] 通道未启用(weixin.enabled=false):只挂状态接口");
	} else {
		// 磁盘上已有登录状态的 owner 各自拉起轮询;之后扫码登录成功会在 pollLogin 里启动
		for (const ownerId of listOwnerStateIds(deps.dataDir)) {
			if (readAccount(deps.dataDir, ownerId)) runtimeFor(ownerId).start();
		}
		if (runtimes.size === 0) log("[weixin] 还没有账号登录微信:在控制台「微信」页扫码,每个账号绑自己的机器人");
	}

	const ctx: WeixinContext = {
		enabled: config.weixinEnabled,
		db: deps.db,
		runtime: runtimeFor,
		statusAll: () => [...runtimes.values()].map((rt) => rt.status()),
		stop: (ownerId?: string) => {
			if (ownerId) {
				runtimes.get(ownerId)?.stop();
				return;
			}
			for (const rt of runtimes.values()) rt.stop();
		},
	};

	registerWeixinRoutes(app, ctx);
	return () => ctx.stop();
}