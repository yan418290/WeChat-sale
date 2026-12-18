/**
 * 登录身份装配(拆分自 app.ts)。
 *
 * 只负责回答"这个请求是谁":
 *   · 免登录路径清单;
 *   · 首次启动时补一个初始管理员,避免开了登录却把系统锁死;
 *   · 每个请求解析令牌、回查账号、把 role/userId 挂到 request 上,失败直接 401。
 *
 * FastifyRequest 的 authRole / authUserId 字段声明仍在
 * services/routes/helpers.ts(路由层公共文件,全局 module augmentation)。
 */
import type { DatabaseSync } from "node:sqlite";
import type { FastifyInstance, FastifyReply, FastifyRequest } from "fastify";
import { config } from "../env.js";
import { resolveIdentity } from "../services/auth.js";
import { countAdmins, createUser } from "../integrations_pi/tables/agents/users.js";
import { appendRuntimeLog } from "../services/runtime-log.js";

/** 免登录路径:登录入口、健康检查与静态页(其余业务接口在 auth.enabled=true 时必须带令牌或 API Key)。 */
export function isAuthExemptPath(url: string): boolean {
	const path = String(url ?? "").split("?")[0];
	if (path === "/api/v1/auth/login") return true;
	if (path === "/api/v1/health" || path === "/api/v1/ready") return true;
	if (path === "/" || path === "/console") return true;
	if (path.startsWith("/vendor/")) return true;
	return false;
}

/**
 * 开了登录却一个管理员都没有时,用密钥文件里的初始账号建一个。
 * 否则没人能登录、也没人能再建账号,系统会被自己锁死。
 */
export function bootstrapInitialAdmin(db: DatabaseSync): void {
	if (!config.authEnabled || countAdmins(db) !== 0) return;
	createUser(db, { username: config.authBootstrapUsername, password: config.authBootstrapPassword, role: "admin" });
	console.log(`[auth] 已创建初始管理员:${config.authBootstrapUsername}(密码取自密钥文件,登录后请立即修改)`);
}

/**
 * 注册请求上的身份字段,并返回每个 preHandler 都要执行的身份守卫。
 *
 * 守卫返回 true 表示已经回过 401,调用方必须立刻停止后续钩子 ——
 * 认证失败的请求不应该消耗请求令牌桶额度。
 */
export function createIdentityGuard(app: FastifyInstance, db: DatabaseSync, logDir: string) {
	app.decorateRequest("authRole", undefined);
	app.decorateRequest("authUserId", undefined);

	return async function identityGuard(request: FastifyRequest, reply: FastifyReply): Promise<boolean> {
		const authExempt = isAuthExemptPath(request.url);
		const headers = request.headers as Record<string, string | string[] | undefined>;
		if (config.authEnabled) {
			const identity = resolveIdentity(db, headers, { enabled: true, tokenTtlHours: config.authTokenTtlHours, tokenSecret: config.authTokenSecret });
			if (identity.identity) {
				request.authRole = identity.identity.role;
				request.authUserId = identity.identity.userId;
			} else {
				if (identity.error) {
					appendRuntimeLog(logDir, { level: "error", type: "auth_rejected", message: `${request.method} ${request.url} 令牌校验失败: ${identity.error}` }, { fileName: config.logRuntimeFile, level: config.logLevel, maxBytes: config.logMaxBytes });
					reply.code(401).send({ error: "unauthenticated", message: identity.error });
					return true;
				}
				if (!authExempt) {
					reply.code(401).send({ error: "unauthenticated", message: "请先登录(Authorization: Bearer <token>)。" });
					return true;
				}
			}
		}
		return false;
	};
}
