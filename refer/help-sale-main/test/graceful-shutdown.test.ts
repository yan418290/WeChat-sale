import { describe, expect, it, vi } from "vitest";
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { createGracefulShutdown, DEFAULT_SHUTDOWN_SIGNALS, type ShutdownLogLevel } from "../backend/services/graceful-shutdown.js";

/** 优雅关闭:信号 → app.close() → onClose 清理钩子 → 退出,以及重复信号 / 失败 / 超时兜底。 */

const here = path.join(path.dirname(fileURLToPath(import.meta.url)), "..", "backend");

function harness(close: () => Promise<void>, timeoutMs = 5000) {
	const exit = vi.fn<(code: number) => void>();
	const logs: Array<{ level: ShutdownLogLevel; message: string }> = [];
	const handlers = new Map<string, () => void>();
	const registered: string[] = [];
	const removed: string[] = [];
	const controller = createGracefulShutdown(
		{ close },
		{
			timeoutMs,
			exit,
			log: (level, message) => logs.push({ level, message }),
			onSignal: (signal, handler) => { registered.push(signal); handlers.set(signal, handler); },
			offSignal: (signal) => { removed.push(signal); handlers.delete(signal); },
		},
	);
	return { controller, exit, logs, handlers, registered, removed };
}

describe("优雅关闭:正常路径", () => {
	it("收到信号后调用 app.close(),清理成功以 0 退出", async () => {
		const close = vi.fn(async () => undefined);
		const h = harness(close);
		await h.controller.shutdown("SIGTERM");
		expect(close).toHaveBeenCalledTimes(1);
		expect(h.exit).toHaveBeenCalledTimes(1);
		expect(h.exit).toHaveBeenCalledWith(0);
		expect(h.controller.isClosing()).toBe(true);
		expect(h.logs.some((l) => l.message.includes("onClose 清理钩子执行完毕"))).toBe(true);
		h.controller.dispose();
	});

	it("默认监听 SIGTERM / SIGINT / SIGBREAK,dispose 会注销", () => {
		const h = harness(async () => undefined);
		expect(DEFAULT_SHUTDOWN_SIGNALS).toEqual(["SIGTERM", "SIGINT", "SIGBREAK"]);
		expect(h.registered).toEqual([...DEFAULT_SHUTDOWN_SIGNALS]);
		expect(h.handlers.size).toBe(3);
		h.controller.dispose();
		expect(h.removed).toEqual([...DEFAULT_SHUTDOWN_SIGNALS]);
		expect(h.handlers.size).toBe(0);
	});

	it("信号处理器与手动 shutdown 走同一条路径", async () => {
		const close = vi.fn(async () => undefined);
		const h = harness(close);
		h.handlers.get("SIGINT")!();
		await vi.waitFor(() => expect(h.exit).toHaveBeenCalledWith(0));
		expect(close).toHaveBeenCalledTimes(1);
		h.controller.dispose();
	});
});

describe("优雅关闭:异常与兜底", () => {
	it("第二次信号立即强制退出(不等卡住的清理钩子)", async () => {
		let release!: () => void;
		const pending = new Promise<void>((resolve) => { release = resolve; });
		const h = harness(() => pending);
		const first = h.controller.shutdown("SIGTERM");
		await h.controller.shutdown("SIGINT");
		expect(h.exit).toHaveBeenCalledTimes(1);
		expect(h.exit).toHaveBeenCalledWith(1);
		expect(h.logs.some((l) => l.level === "warn" && l.message.includes("已在关闭中"))).toBe(true);
		release();
		await first;
		expect(h.exit).toHaveBeenCalledTimes(1); // 迟到的 close 成功不会二次退出
		h.controller.dispose();
	});

	it("app.close() 抛错时记录错误并以 1 退出", async () => {
		const h = harness(async () => { throw new Error("redis close failed"); });
		await h.controller.shutdown("SIGTERM");
		expect(h.exit).toHaveBeenCalledWith(1);
		expect(h.logs.some((l) => l.level === "error" && l.message.includes("redis close failed"))).toBe(true);
		h.controller.dispose();
	});

	it("清理钩子卡住时按超时强制退出", async () => {
		const h = harness(() => new Promise<void>(() => undefined), 20);
		void h.controller.shutdown("SIGTERM");
		await vi.waitFor(() => expect(h.exit).toHaveBeenCalledWith(1), { timeout: 1000 });
		expect(h.logs.some((l) => l.message.includes("强制退出"))).toBe(true);
		h.controller.dispose();
	});
});

describe("server.ts 接线", () => {
	it("入口注册了优雅关闭,不再只有 listen", () => {
		const src = readFileSync(path.join(here, "server.ts"), "utf8");
		expect(src).toContain("createGracefulShutdown(app");
		expect(src).toMatch(/app\s*\.listen\(/);
	});

	it("app.ts 的 onClose 清理钩子确实存在(否则修了也没东西可执行)", () => {
		const src = readFileSync(path.join(here, "app.ts"), "utf8");
		expect(src).toContain('app.addHook("onClose"');
		expect(src).toContain("db.close()");
		expect(src).toContain("stopWeixin()");
	});
});
