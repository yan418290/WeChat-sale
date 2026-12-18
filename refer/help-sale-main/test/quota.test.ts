import { describe, expect, it } from "vitest";
import { createQuota } from "../backend/services/quota.js";

const base = {
	enabled: true,
	requestPerMinute: 60,
	requestBurst: 3,
	agentConcurrency: 2,
	retryAfterSeconds: 5,
};

describe("限流额度:进程内实现", () => {
	it("请求令牌桶:突发容量用尽即拒,时间流逝后补充", async () => {
		let stamp = 1_000;
		const quota = createQuota({ ...base, now: () => stamp });
		expect(quota.backend).toBe("memory");

		expect((await quota.tryAcquireRequest()).allowed).toBe(true);
		expect((await quota.tryAcquireRequest()).allowed).toBe(true);
		expect((await quota.tryAcquireRequest()).allowed).toBe(true);
		const denied = await quota.tryAcquireRequest();
		expect(denied.allowed).toBe(false);
		expect(denied.retryAfterMs).toBeGreaterThan(0);

		// 1 秒后按 60/分钟 的速率补回 1 个令牌
		stamp += 1_000;
		expect((await quota.tryAcquireRequest()).allowed).toBe(true);
		await quota.close();
	});

	it("agent 并发:超过上限拒绝,释放后可再进", async () => {
		const quota = createQuota(base);
		expect((await quota.tryAcquireAgentRun()).allowed).toBe(true);
		expect((await quota.tryAcquireAgentRun()).allowed).toBe(true);
		expect((await quota.tryAcquireAgentRun()).allowed).toBe(false);
		expect((await quota.inspect()).agentRuns).toBe(2);

		await quota.releaseAgentRun();
		expect((await quota.inspect()).agentRuns).toBe(1);
		expect((await quota.tryAcquireAgentRun()).allowed).toBe(true);
		await quota.releaseAgentRun();
		await quota.releaseAgentRun();
		expect((await quota.inspect()).agentRuns).toBe(0);
		await quota.close();
	});

	it("关闭时全部放行,不产生额外状态", async () => {
		const quota = createQuota({ ...base, enabled: false });
		expect(quota.backend).toBe("disabled");
		for (let i = 0; i < 10; i++) expect((await quota.tryAcquireRequest()).allowed).toBe(true);
		expect((await quota.tryAcquireAgentRun()).allowed).toBe(true);
		await quota.close();
	});

	it("Redis 未启用时使用进程内后端", async () => {
		const quota = createQuota({ ...base, redis: { enabled: false, host: "127.0.0.1", port: 6379 } });
		expect(quota.backend).toBe("memory");
		await quota.close();
	});
});