/**
 * 请求限流装配(按项目约定与身份模块一起放在 authentication/ 下,拆分自 app.ts)。
 *
 * 两层保护,共用同一份配额对象:
 *   · 请求令牌桶:拦住高频刷请求(守卫在此模块);
 *   · agent 并发槽:由路由层 tryAcquireAgentRun / releaseAgentRun 使用。
 * Redis 可用时额度跨实例共享,不可用时降级为进程内计数。
 */
import type { FastifyReply, FastifyRequest } from "fastify";
import { config } from "../env.js";
import { createQuota, type Quota } from "../services/quota.js";
import { appendRuntimeLog } from "../services/runtime-log.js";

/** 装配请求令牌桶 + agent 并发槽;具体算法在 services/quota.ts。 */
export function createRateLimitQuota(): Quota {
	return createQuota({
		enabled: config.rateLimitEnabled,
		requestPerMinute: config.rateLimitRequestPerMinute,
		requestBurst: config.rateLimitRequestBurst,
		agentConcurrency: config.rateLimitAgentConcurrency,
		retryAfterSeconds: config.rateLimitRetryAfterSeconds,
		redis: { enabled: config.redisEnabled, host: config.redisHost, port: config.redisPort, password: config.redisPassword },
	});
}

/**
 * 每个 preHandler 在身份守卫放行之后执行。
 * 返回 true 表示已经回过 429(日志与 Retry-After 头一并写好)。
 */
export function createRateLimitGuard(quota: Quota, logDir: string) {
	return async function rateLimitGuard(request: FastifyRequest, reply: FastifyReply): Promise<boolean> {
		const gate = await quota.tryAcquireRequest();
		if (gate.allowed) return false;
		const retryAfterSeconds = Math.ceil(gate.retryAfterMs / 1000);
		appendRuntimeLog(logDir, {
			level: "error",
			type: "throttled",
			message: `${request.method} ${request.url} 触发限流(建议 ${retryAfterSeconds}s 后重试)`,
		}, { fileName: config.logRuntimeFile, level: config.logLevel, maxBytes: config.logMaxBytes });
		reply.header("Retry-After", String(retryAfterSeconds));
		reply.code(429).send({ error: "rate_limited", message: `请求过于频繁,请 ${retryAfterSeconds} 秒后重试`, retryAfterMs: gate.retryAfterMs });
		return true;
	};
}
