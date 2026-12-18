/**
 * 部署级系统接口(管理员):数据导出 + 系统信息。
 * 导出就是这个部署的全部业务表(账号表除外)。
 */
import type { FastifyInstance } from "fastify";
import { config } from "../../env.js";
import { requireAdmin, type RouteDeps } from "./helpers.js";
import { countLocalVectors, milvusReachable } from "../vector-store.js";
import { milvusEnabled } from "../milvus.js";
import { countAdmins, listUsers } from "../../integrations_pi/tables/agents/users.js";

const EXPORT_SKIP = new Set(["users"]);

/** 轻量容错取值:表不存在 / 探测失败都返回 null,不把系统信息接口带崩。 */
function safeCount(fn: () => number): number | null {
	try {
		return fn();
	} catch {
		return null;
	}
}

export function registerSystemRoutes(app: FastifyInstance, deps: RouteDeps): void {
	/** 全量导出:每张业务表一行 JSON(备份/迁移/给总部做汇总都可用)。 */
	app.get<{ Querystring: { limit?: string } }>("/api/v1/export", async (request, reply) => {
		if (!requireAdmin(request, reply)) return;
		const limit = Math.min(Math.max(Number(request.query?.limit ?? 5000) || 5000, 1), 50000);
		const tables: Record<string, Array<Record<string, unknown>>> = {};
		for (const [key, name] of Object.entries(config.tables)) {
			if (EXPORT_SKIP.has(key) || !name) continue;
			try {
				tables[name] = deps.db.prepare(`SELECT * FROM ${name} LIMIT ?`).all(limit) as Array<Record<string, unknown>>;
			} catch (error) {
				tables[name] = [];
				console.warn(`[export] 导出 ${name} 失败:${error instanceof Error ? error.message : String(error)}`);
			}
		}
		return { exportedAt: new Date().toISOString(), limit, tables };
	});

	/**
	 * 系统信息(部署自检 / 值班用):表数与各表行数 + 运行期可观测项。
	 * 运行期项都取自"现在就能拿到的东西"(配置开关 + 轻量探测),不做重查询。
	 */
	app.get("/api/v1/system", async (request, reply) => {
		if (!requireAdmin(request, reply)) return;
		const counts: Record<string, number> = {};
		for (const [key, name] of Object.entries(config.tables)) {
			if (!name) continue;
			try {
				const row = deps.db.prepare(`/* system */ SELECT COUNT(*) AS n FROM ${name}`).get() as { n: number };
				counts[key] = Number(row?.n ?? 0);
			} catch {
				counts[key] = -1;
			}
		}
		const vector = {
			enabled: config.vectorEnabled,
			provider: config.vectorProvider,
			collection: config.vectorCollection,
			localVectors: safeCount(() => countLocalVectors(deps.db)),
			remote: milvusEnabled() ? await milvusReachable() : false,
		};
		return {
			dataMode: config.dataMode,
			authEnabled: config.authEnabled,
			redisEnabled: config.redisEnabled,
			rateLimit: {
				enabled: config.rateLimitEnabled,
				requestPerMinute: config.rateLimitRequestPerMinute,
				agentConcurrency: config.rateLimitAgentConcurrency,
			},
			autoMigrate: config.mysqlAutoMigrate,
			vector,
			accounts: { total: safeCount(() => listUsers(deps.db).length), admins: safeCount(() => countAdmins(deps.db)) },
			tables: Object.keys(counts).length,
			counts,
		};
	});
}