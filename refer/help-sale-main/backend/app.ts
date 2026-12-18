import type { DatabaseSync } from "node:sqlite";
import { mkdirSync, readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import Fastify, { type FastifyInstance } from "fastify";
import type { StreamFn } from "@earendil-works/pi-agent-core";
import { openDatabase } from "./db/database.js";
import { config } from "./env.js";
import { openSessionStore } from "./integrations_pi/sessions.js";
import type { ModelRuntime } from "./integrations_pi/models.js";
import { registerRoutes } from "./services/routes/index.js";
import type { RouteDeps } from "./services/routes/index.js";
import { registerMcp } from "./mcp/index.js";
import { startMcpToolWarmup } from "./mcp/warmup.js";
import { warmupAgentTools } from "./integrations_pi/agent-tools.js";
import { adminScope } from "./services/data-scope-sql.js";
import { runScopeSelfcheck } from "./services/scope-selfcheck.js";
import { registerWeixin } from "../3party/weixin/index.js";
import { bootstrapInitialAdmin, createIdentityGuard } from "./authentication/identity.js";
import { createRateLimitGuard, createRateLimitQuota } from "./authentication/rate-limit.js";
import { assertTableMappingComplete } from "./db/schema-audit.js";

import { createSyncMysqlDb } from "./db/mysql/client.js";
import { createReminderQueue, type ReminderQueue } from "./integrations_db/reminder-queue.js";
import { closeStopSignal, initStopSignal } from "./services/stop-signal.js";
import { appendRuntimeLog } from "./services/runtime-log.js";
import { startAutomationScheduler } from "./services/routes/automation.js";
import { startSubagentConsumer } from "./services/routes/agent/index.js";
import { SUBAGENT_WAKE_CHANNEL } from "./services/routes/agent/runner.js";
import { setSubagentWakePublisher } from "./services/routes/agent/subagent-signal.js";
import { createClusterCoordinator } from "./integrations_db/cluster.js";
import { attachThreadEventBus, detachThreadEventBus } from "./services/thread-events.js";
import { runOwnershipAudit } from "./services/ownership-audit.js";
import { isSharedDataStore } from "./services/routes/helpers.js";

// FastifyRequest 的登录身份字段声明在 services/routes/helpers.ts(路由层公共文件)

export interface AppOptions {
	logger?: boolean;
	dataDir?: string;
	runtime?: ModelRuntime;
	streamFn?: StreamFn;
	reminders?: ReminderQueue;
	automation?: boolean; // 是否启动定时自动任务(默认 false,生产入口 true)
	subagents?: boolean; // 是否启动子代理消费者(默认 false,生产入口 true)
}

/** 一次装配中到处要用的路径集合。 */
interface AppPaths {
	frontDir: string;
	dataDir: string;
	logDir: string;
	businessDbPath: string;
	sessionDbPath: string;
}

type ClusterCoordinator = ReturnType<typeof createClusterCoordinator>;

/** 集成模块交给关闭钩子的停止函数。 */
interface IntegrationStops {
	stopMcpWarmup: ReturnType<typeof startMcpToolWarmup>;
	stopWeixin: ReturnType<typeof registerWeixin>;
}

/** 后台常驻任务交给关闭钩子的停止函数。 */
interface BackgroundStops {
	stopSubagents: () => void;
	stopAutomation: ReturnType<typeof startAutomationScheduler>;
}

interface AppResources extends IntegrationStops, BackgroundStops {
	db: DatabaseSync;
	store: RouteDeps["store"];
	quota: RouteDeps["quota"];
	reminders: ReminderQueue;
	cluster: ClusterCoordinator;
}

/** 解析运行路径(数据目录、日志目录、静态页目录、两个库文件),并写一条启动日志。 */
function resolveAppPaths(options: AppOptions): AppPaths {
	const repoRoot = path.join(path.dirname(fileURLToPath(import.meta.url)), "..");
	const frontDir = path.join(repoRoot, "front");
	const configured = options.dataDir ?? config.dataDir;
	const dataDir = path.isAbsolute(configured) ? configured : path.join(repoRoot, configured);
	mkdirSync(dataDir, { recursive: true });

	const logDir = path.isAbsolute(config.logDir) ? config.logDir : path.join(repoRoot, config.logDir);
	appendRuntimeLog(logDir, { level: "debug", type: "startup", message: `应用启动,日志目录: ${logDir} (级别 ${config.logLevel})` }, {
		fileName: config.logRuntimeFile,
		level: config.logLevel,
		maxBytes: config.logMaxBytes,
	});

	// 数据库路径默认来自配置;测试显式指定 dataDir 时仍落在临时目录
	const resolveDbPath = (p: string) => (path.isAbsolute(p) ? p : path.join(repoRoot, p));
	const businessDbPath = options.dataDir ? path.join(dataDir, "business.db") : resolveDbPath(config.businessDbPath);
	const sessionDbPath = options.dataDir ? path.join(dataDir, "pi-sessions.db") : resolveDbPath(config.sessionDbPath);
	return { frontDir, dataDir, logDir, businessDbPath, sessionDbPath };
}

/** 表映射自检:schema 里的表必须都在 data.tables 里,漏配只会在运行时报 SQL 错。 */
function assertTableMappings(): void {
	const mappingAudit = assertTableMappingComplete(config.tables);
	console.log(`[config] 表映射自检通过:${mappingAudit.schemaTables.length} 张表${mappingAudit.extraKeys.length > 0 ? `(另有自定义表 ${mappingAudit.extraKeys.join(", ")})` : ""}`);
}

/** 业务库二选一:local = SQLite 本机库;mysql = 远程 MySQL(同步桥,仓库层零改动)。 */
function openBusinessDatabase(options: AppOptions, paths: AppPaths): DatabaseSync {
	// 显式传入 dataDir(测试/嵌入式)时一定用本地 SQLite,避免碰到生产 MySQL
	return options.dataDir || config.dataMode !== "mysql"
		? openDatabase(paths.businessDbPath)
		: (createSyncMysqlDb() as unknown as DatabaseSync);
}

/** 启动期账号与归属体检:都必须在第一个请求之前做完。 */
function runStartupChecks(db: DatabaseSync): void {
	// 首次启动且无管理员时补一个初始账号(实现见 authentication/identity.ts)
	bootstrapInitialAdmin(db);
	// 共享库需要归属体检
	if (isSharedDataStore()) runOwnershipAudit(db);
}

/** 每请求钩子:身份守卫在前、限流在后;实现在 authentication/ 下的两个模块。 */
function registerRequestHooks(app: FastifyInstance, db: DatabaseSync, logDir: string, quota: RouteDeps["quota"]): void {
	// 身份守卫回 401 后必须立刻断链,否则认证失败的请求也会扣掉一次令牌桶额度。
	const identityGuard = createIdentityGuard(app, db, logDir);
	const rateLimitGuard = createRateLimitGuard(quota, logDir);
	app.addHook("preHandler", async (request, reply) => {
		if (await identityGuard(request, reply)) return;
		await rateLimitGuard(request, reply);
	});
}

/** 多实例协调接线:子代理唤醒广播、会话事件总线、部署形态提示。 */
function setupClusterWiring(cluster: ClusterCoordinator): void {
	console.log(
		cluster.redisEnabled
			? `[cluster] Redis 可用:支持多实例部署(主实例锁选主,跨实例唤醒);本实例 ${cluster.instanceId}`
			: `[cluster] Redis 未启用:后台任务为进程内模式,仅支持单实例部署;本实例 ${cluster.instanceId}`,
	);

	// 建卡时除了唤醒本进程,还广播给其他实例
	setSubagentWakePublisher((message) => cluster.publish(SUBAGENT_WAKE_CHANNEL, message));

	// Redis 可用时把会话事件广播到其它实例;各实例收到后仍按 thread owner 过滤再推给 SSE
	if (cluster.redisEnabled) attachThreadEventBus(cluster, cluster.instanceId);
}

/** 业务路由、MCP、外部工具预热与微信通道;返回需要在关闭时停掉的东西。 */
function registerIntegrations(app: FastifyInstance, deps: RouteDeps, cluster: ClusterCoordinator): IntegrationStops {
	// 工具装配预热:后台跑,不挡启动;第一条消息就不会为"冷装配"买单
	if (!process.env.VITEST) {
		// 预热只装配工具清单,不执行任何业务工具;这里的管理员 scope 不代表任何真实用户权限
		void warmupAgentTools({ db: deps.db, store: deps.store, scope: adminScope() })
			.then((r) => console.log(`[warmup] 工具装配预热完成: ${r.toolCount} 个工具,${r.ms}ms`))
			.catch((error: unknown) => console.warn(`[warmup] 工具装配预热失败: ${error instanceof Error ? error.message : String(error)}`));
	}
	registerRoutes(app, deps);
	registerMcp(app, { db: deps.db });

	// 启动自检:声明了 requiresScope 的工具必须在实现里真正用到 scope(只告警,不阻断启动)
	runScopeSelfcheck();

	// 外部 MCP 工具列表:启动就预热,之后在缓存过期前后台续期,别让用户消息等外部握手
	const stopMcpWarmup = startMcpToolWarmup(config.mcpServers);
	// 微信通道(iLink 机器人):每个登录账号绑自己的机器人,各自扫码、各自轮询;
	// 多实例下按 owner 选主(同一个 owner 的游标不会被两个进程抢)。未启用时只挂状态接口。
	const stopWeixin = registerWeixin(app, { db: deps.db, dataDir: deps.dataDir, store: deps.store, runtime: deps.runtime, streamFn: deps.streamFn, quota: deps.quota, isLeader: (ownerId: string) => cluster.isLeader("weixin-poller:" + ownerId) });
	return { stopMcpWarmup, stopWeixin };
}

/** 通用运行日志:每个 API 请求一条,异常一条。 */
function registerLogHooks(app: FastifyInstance, logDir: string): void {
	app.addHook("onResponse", async (request, reply) => {
		if (!request.url.startsWith("/api/")) return;
		appendRuntimeLog(logDir, {
			level: "info",
			type: "request",
			message: `${request.method} ${request.url} -> ${reply.statusCode}`,
			meta: { elapsedMs: reply.elapsedTime },
		}, { fileName: config.logRuntimeFile, level: config.logLevel, maxBytes: config.logMaxBytes });
	});
	app.addHook("onError", async (request, reply, error) => {
		appendRuntimeLog(logDir, {
			level: "error",
			type: "error",
			message: `${request.method} ${request.url} -> ${reply.statusCode}: ${error.message}`,
			meta: { stack: error.stack },
		}, { fileName: config.logRuntimeFile, level: config.logLevel, maxBytes: config.logMaxBytes });
	});
}

/** 静态页(front/):client.html 外壳 + client_functions 内联拼接 + vendor 原样返回。 */
function registerStaticPages(app: FastifyInstance, frontDir: string): void {
	const injectClientConfig = (html: string) =>
		html.split("__CLIENT_CONFIG__").join(JSON.stringify({ workflowMineTimeoutMs: config.workflowMineTimeoutMs, authEnabled: config.authEnabled }));

	// 顺序有依赖:auth.js 用到 base.js 的 escapeHtml,所以必须排在 base.js 之后
	const CLIENT_FUNC_FILES = ["base.js", "auth.js", "charts.js", "origin_dialog.js", "subagents_record.js", "current_turn_record.js", "function_supports.js", "history_dialogs.js", "keywords_manager.js", "ontime_tasks.js", "workflow.js", "live_updates.js", "init.js"];
	const clientFuncsHtml = () =>
		CLIENT_FUNC_FILES.map((f) => "<script>\n" + readFileSync(path.join(frontDir, "client_functions", f), "utf8") + "\n</script>").join("\n");
	const renderClient = () =>
		injectClientConfig(readFileSync(path.join(frontDir, "client.html"), "utf8").replace("<!--CLIENT_FUNCTIONS-->", clientFuncsHtml()));

	app.get("/", async (_request, reply) => {
		reply.header("Cache-Control", "no-store").type("text/html; charset=utf-8").send(renderClient());
	});
	app.get("/console", async (_request, reply) => {
		// 编排端与业务端共用 base.js + auth.js:以前 console 自己写了一份不带令牌的 api(),
		// 登录后进编排端满屏 401
		const shared = ["base.js", "auth.js"].map((f) => "<script>\n" + readFileSync(path.join(frontDir, "client_functions", f), "utf8") + "\n</script>").join("\n");
		const html = readFileSync(path.join(frontDir, "console.html"), "utf8").replace("<!--SHARED_FUNCTIONS-->", shared);
		reply.header("Cache-Control", "no-store").type("text/html; charset=utf-8").send(injectClientConfig(html));
	});
	app.get<{ Params: { file: string } }>("/vendor/:file", async (request, reply) => {
		const name = request.params.file;
		if (!/^[\w.-]+\.js$/.test(name)) return reply.code(404).send({ error: "not_found" });
		try {
			return reply.type("text/javascript; charset=utf-8").send(readFileSync(path.join(frontDir, "vendor", name), "utf8"));
		} catch {
			return reply.code(404).send({ error: "not_found" });
		}
	});
	app.get<{ Params: { file: string } }>("/client_functions/:file", async (request, reply) => {
		const name = request.params.file;
		if (!/^[\w-]+\.js$/.test(name)) return reply.code(404).send({ error: "not_found" });
		try {
			return reply.type("text/javascript; charset=utf-8").send(readFileSync(path.join(frontDir, "client_functions", name), "utf8"));
		} catch {
			return reply.code(404).send({ error: "not_found" });
		}
	});
}

/** 后台常驻任务:定时自动化 + 子代理消费者(按配置与调用方开关)。 */
function startBackgroundTasks(options: AppOptions, deps: RouteDeps, cluster: ClusterCoordinator): BackgroundStops {
	// 申请"单例任务"的主实例锁(拿不到就等待别人释放;拿到后定时任务与微信长轮询才开始工作)
	cluster.watchLeadership("automation", () => undefined);
	cluster.watchLeadership("weixin-poller", () => undefined);

	const stopSubagents = options.subagents === true ? startSubagentConsumer({ db: deps.db, cluster }) : () => undefined;
	const stopAutomation = startAutomationScheduler({
		db: deps.db,
		store: deps.store,
		runtime: deps.runtime,
		streamFn: deps.streamFn,
		isLeader: () => cluster.isLeader("automation"),
		config: {
			enabled: options.automation === true && config.automationEnabled,
			morningDigestTime: config.morningDigestTime,
			weeklyReportWeekday: config.weeklyReportWeekday,
			weeklyReportTime: config.weeklyReportTime,
			silentCustomerDays: config.silentCustomerDays,
			silentWakeupEnabled: config.silentWakeupEnabled,
			wakeupTaskTime: config.wakeupTaskTime,
		},
	});
	return { stopSubagents, stopAutomation };
}

/** 关闭钩子:先停后台任务与外部轮询,再关连接池/队列,最后关业务库。 */
function registerCloseHook(app: FastifyInstance, resources: AppResources): void {
	const { db, store, quota, reminders, cluster, stopMcpWarmup, stopWeixin, stopSubagents, stopAutomation } = resources;
	app.addHook("onClose", async () => {
		detachThreadEventBus();
		stopWeixin();
		stopMcpWarmup();
		stopSubagents();
		stopAutomation();
		await cluster.close();
		await quota.close();
		await Promise.allSettled([store.close(), reminders.close(), closeStopSignal()]);
		db.close();
	});
}

/**
 * 应用装配:路径/数据库 → 身份与限流 → 路由/MCP/静态页 → 后台任务 → 关闭钩子。
 * 各阶段的实现都在本文件上面的同名函数里,这里只规定先后顺序;
 * 登录身份与请求限流的细节分别在 authentication/identity.ts 与 authentication/rate-limit.ts。
 */
export function buildApp(options: AppOptions = {}): FastifyInstance {
	const app = Fastify({ logger: options.logger ?? false });

	// ① 路径、日志、业务库与会话库
	const paths = resolveAppPaths(options);
	assertTableMappings();
	const db = openBusinessDatabase(options, paths);
	const store = openSessionStore(paths.dataDir, paths.sessionDbPath);
	runStartupChecks(db);

	// ② 跨请求共享状态:配额、停止信号、提醒队列、多实例协调
	// 配额在注册钩子前就装配好,避免钩子闭包引用一个还没赋值的变量。
	const quota = createRateLimitQuota();
	registerRequestHooks(app, db, paths.logDir, quota);
	initStopSignal({
		enabled: config.redisEnabled,
		host: config.redisHost,
		port: config.redisPort,
		password: config.redisPassword,
	});
	const reminders = options.reminders ?? createReminderQueue({
		enabled: config.redisEnabled,
		host: config.redisHost,
		port: config.redisPort,
		password: config.redisPassword,
	});
	const deps: RouteDeps = { db, store, dataDir: paths.dataDir, logDir: paths.logDir, runtime: options.runtime, streamFn: options.streamFn, reminders, quota };

	// ── 多实例协调(Redis 可用才支持多实例) ──
	const cluster = createClusterCoordinator({
		enabled: config.redisEnabled,
		host: config.redisHost,
		port: config.redisPort,
		password: config.redisPassword,
		leaderLeaseMs: config.redisLeaderLeaseMs,
	});
	setupClusterWiring(cluster);

	// ③ 路由、MCP、微信通道、日志钩子与静态页
	const { stopMcpWarmup, stopWeixin } = registerIntegrations(app, deps, cluster);
	registerLogHooks(app, paths.logDir);
	registerStaticPages(app, paths.frontDir);

	// ④ 后台常驻任务
	const { stopSubagents, stopAutomation } = startBackgroundTasks(options, deps, cluster);

	// ⑤ 关闭时按依赖顺序回收资源
	registerCloseHook(app, { db, store, quota, reminders, cluster, stopMcpWarmup, stopWeixin, stopSubagents, stopAutomation });
	return app;
}
