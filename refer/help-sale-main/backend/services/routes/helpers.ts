// 路由层公共辅助(deps 类型、角色/门店范围解析)
import type { DatabaseSync } from "node:sqlite";
import type { StreamFn } from "@earendil-works/pi-agent-core";
import type { FastifyInstance, FastifyReply, FastifyRequest } from "fastify";
import { config } from "../../env.js";
import type { ModelRuntime } from "../../integrations_pi/models.js";
import type { ReminderQueue } from "../../integrations_db/reminder-queue.js";
import type { SessionStore } from "../../integrations_pi/sessions.js";
import type { Quota } from "../../services/quota.js";
import { getSalespersonById, upsertSalesperson } from "../../integrations_pi/tables/sales/stores.js";
import { getUserById } from "../../integrations_pi/tables/agents/users.js";
/** 销售上下文(原 v1 pi/business/analysis.ts 的类型,现归路由层) */
export interface SalesContext {
	salesName?: string;
	salesId?: string;
	salesPhone?: string;
	storeId?: string;
}


// 给 Fastify 的 FastifyRequest 声明登录身份字段(供各路由模块共用)
declare module "fastify" {
	interface FastifyRequest {
		authRole?: "admin" | "member";
		/** 登录账号 id(令牌登录时才有) */
		authUserId?: string;
	}
}

/**
 * 管理员专属操作的守卫:开启登录(auth.enabled=true)后,只有 admin 角色能过。
 * 未开启登录时沿用旧行为(不拦),返回 true。
 */
export function requireAdmin(request: FastifyRequest, reply: FastifyReply): boolean {
	if (!config.authEnabled) return true;
	if (request.authRole === "admin") return true;
	reply.code(403).send({ error: "forbidden", message: "该操作需要管理员权限(auth.enabled=true)。" });
	return false;
}

export interface RouteDeps {
	db: DatabaseSync;
	/** 请求限流与并发额度 */
	quota: Quota;
	store: SessionStore;
	dataDir: string;
	/** 运行日志目录(logging.dir 解析后的绝对路径) */
	logDir: string;
	runtime?: ModelRuntime;
	streamFn?: StreamFn;
	reminders: ReminderQueue;
}

/**
 * 当前请求的「数据可见范围」——按部署形态 + 登录身份决定能看到谁的数据。
 *
 * 存储形态是前置条件(见 `isSharedDataStore`):
 *   - data.mode=local:SQLite 本机个人库,业务数据/会话原文/记忆都在本机单人数据区,
 *     天然不存在跨账号越权,一律返回 personalScope()(全可见),不做账号过滤;
 *   - data.mode=mysql:全店共用一个远程业务库,必须按登录账号强制隔离:
 *       * 管理员(role=admin):全部数据(ownerId / salesId 都不限);
 *       * 成员(role=member):只看自己 —— 会话按 ownerId(登录账号),
 *         客户/任务/成交按 salesId(账号绑定的销售身份,见 users.sales_id);
 *       * 未开启登录(auth.enabled=false):等同管理员(单机自用)。
 *
 * salesId 为 null 表示"这个成员账号没绑销售身份":那他看得到自己的会话,但看不到任何客户/任务/成交
 * ——这是刻意的(宁可看不到,也不能越权看到别人的)。
 */
export interface DataScope {
	/** 是否为管理员视角(看全部) */
	all: boolean;
	/** 会话归属:登录账号 id;all=true 时为 undefined(不过滤) */
	ownerId?: string;
	/** 销售归属:users.sales_id;all=true 或未绑定时为 undefined */
	salesId?: string;
	/**
	 * 成员但没绑销售身份:销售类数据(客户/会话/任务/成交)一律看不到。
	 * 必须显式判它 —— 否则 salesId 为 undefined 会被当成"不过滤",反而看到全部。
	 */
	denySales: boolean;
}

/**
 * 是否「多人共享一个业务库」——数据隔离是否必要的唯一判据。
 *
 * data.mode 是二选一开关(见 backend/configs/data.ts),不是双库并存:
 * mysql 时 35 张业务表整体落在远程共享库,local 时整体落在本机 SQLite。
 * 后者是单用户本地个人数据(含 conversation_messages / agent_thread_messages /
 * pi-sessions.db / memory.md),按账号过滤既无意义又会让未绑销售的账号看不到自己的数据。
 */
export function isSharedDataStore(): boolean {
	return config.dataMode === "mysql";
}

/** SQLite 个人本地库的可见范围:整库都属于这一个用户,无需按账号过滤。 */
export function personalScope(): DataScope {
	return { all: true, denySales: false };
}

export function dataScopeOf(db: DatabaseSync, request: FastifyRequest): DataScope {
	// 个人本地库:天然隔离,身份只用于登录与 RBAC,不参与数据过滤
	if (!isSharedDataStore()) return personalScope();
	if (!config.authEnabled || request.authRole === "admin") return { all: true, denySales: false };
	const userId = request.authUserId;
	if (!userId) return { all: false, denySales: true };
	const user = getUserById(db, userId);
	const salesId = user?.salesId ?? undefined;
	return { all: false, ownerId: userId, salesId, denySales: !salesId };
}

/**
 * 晨报 / 通知等「产物」的账号归属键(与 DataScope 的销售归属是两套口径)。
 *
 *   - 个人本地库 / 未开登录 / admin:'' —— 系统全店视角产物;
 *   - member:登录账号 id —— 只读写自己账号生成的产物;
 *   - 返回 undefined:共享库里登录态残缺,必须 fail-closed 返回空集,
 *     绝不能退化成 '' 而读到全店快照。
 */
export function artifactOwnerOf(request: FastifyRequest): string | undefined {
	if (!isSharedDataStore() || !config.authEnabled) return "";
	if (request.authRole === "admin") return "";
	return request.authUserId || undefined;
}

/** 该 scope 是否能看到指定 owner 的会话(管理员或本人)。 */
export function canSeeOwner(scope: DataScope, ownerId: string | null | undefined): boolean {
	if (scope.all) return true;
	return Boolean(ownerId) && ownerId === scope.ownerId;
}

export function pickStr(value: unknown): string | undefined {
	return typeof value === "string" && value.trim() ? value.trim() : undefined;
}

/** 从请求体与请求头解析销售/门店上下文(body 优先,兼容 x-sales-* 头)。 */
export function salesContextFrom(body: Record<string, unknown> | undefined, headers: Record<string, string | string[] | undefined>): SalesContext {
	const b = body ?? {};
	return {
		salesName: pickStr(b.salesName ?? headers["x-sales-name"]),
		salesId: pickStr(b.salesId ?? headers["x-sales-id"]),
		salesPhone: pickStr(b.salesPhone ?? headers["x-sales-phone"]),
		storeId: pickStr(b.storeId ?? headers["x-store-id"]),
	};
}

/** 店长数据范围:带 x-sales-id 且角色为 manager 时,只能访问所属门店;越权返回 denied。 */
/**
 * 门店视图用的店长范围解析(历史实现)。
 *
 * 注意:它读的是客户端可伪造的 x-sales-id 请求头,**不是权限边界**。
 * 业务数据端点一律以 dataScopeOf(db, request) 的登录态为准(sales.ts 已全部改走登录态)。
 * 此函数现在只保留给不需要权限判定的展示型场景,不要再拿它做越权校验。
 */
export async function resolveManagerScope(
	db: DatabaseSync,
	headers: Record<string, string | string[] | undefined>,
	requestedStoreId?: string,
): Promise<{ storeId?: string; denied?: boolean }> {
	const salesId = pickStr(headers["x-sales-id"]);
	if (!salesId) return { storeId: requestedStoreId };
	const sale = getSalespersonById(db, salesId);
	if (!sale || sale.role !== "manager") return { storeId: requestedStoreId };
	if (requestedStoreId && requestedStoreId !== sale.store_id) return { denied: true };
	return { storeId: sale.store_id ?? undefined };
}

/** 有销售标识时同步 sales 台账(门店/姓名/电话),返回解析后的销售上下文。 */
export function resolveSalesperson(db: DatabaseSync, sales: SalesContext): SalesContext {
	if (!sales.salesId) return sales;
	const sp = upsertSalesperson(db, { storeId: sales.storeId, name: sales.salesName ?? "未知销售", phone: sales.salesPhone, role: "sales" });
	return { salesName: sp.name, salesId: sp.id, salesPhone: sp.phone ?? undefined, storeId: sp.store_id ?? undefined };
}

/** 统一注册入口类型:各路由模块共用。 */
export type RegisterRoutes = (app: FastifyInstance, deps: RouteDeps) => void;
