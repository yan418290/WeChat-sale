/**
 * 优雅关闭:把 SIGTERM / SIGINT / SIGBREAK 接到 Fastify 的 app.close(),
 * 让 app.ts 里注册的 onClose 清理钩子(微信轮询、MCP 预热、子代理消费者、
 * 定时调度器、Redis/配额连接、会话库、业务库)在进程退出前真正执行。
 *
 * 此前 backend/server.ts 只有 app.listen(),重启脚本用 Stop-Process -Force 硬杀,
 * 这些清理钩子从来没跑过:Redis 租约、微信轮询游标、SQLite WAL 都靠进程死亡被动回收。
 *
 * 设计:
 *  - 重复信号 = 用户明确要求立刻停,第二次直接强制退出,不再等清理钩子;
 *  - 清理钩子卡住时有兜底超时,不能让进程永远挂着;
 *  - 信号注册 / 退出 / 日志都可注入,便于单测,不依赖真实进程。
 */
export type ShutdownLogLevel = "info" | "warn" | "error";

export interface ShutdownOptions {
	/** 清理钩子卡住时的兜底超时(ms),默认 10s */
	timeoutMs?: number;
	/** 退出进程;测试里可替换成记录调用 */
	exit?: (code: number) => void;
	log?: (level: ShutdownLogLevel, message: string) => void;
	/** 要监听的信号;Windows 控制台常用 SIGBREAK(Ctrl+Break),一并接上 */
	signals?: readonly string[];
	onSignal?: (signal: string, handler: () => void) => void;
	offSignal?: (signal: string, handler: () => void) => void;
}

export interface ShutdownController {
	/** 手动触发一次关闭(与信号处理器共用同一条路径) */
	shutdown: (signal: string) => Promise<void>;
	isClosing: () => boolean;
	/** 注销信号监听(测试 / 嵌入式场景) */
	dispose: () => void;
}

export const DEFAULT_SHUTDOWN_SIGNALS: readonly string[] = ["SIGTERM", "SIGINT", "SIGBREAK"];

export function createGracefulShutdown(
	app: { close: () => Promise<void> },
	options: ShutdownOptions = {},
): ShutdownController {
	const timeoutMs = options.timeoutMs ?? 10_000;
	const exit = options.exit ?? ((code: number) => process.exit(code));
	const log = options.log ?? ((level: ShutdownLogLevel, message: string) => {
		if (level === "error") console.error(message);
		else if (level === "warn") console.warn(message);
		else console.log(message);
	});
	const signals = options.signals ?? DEFAULT_SHUTDOWN_SIGNALS;
	const onSignal = options.onSignal ?? ((signal, handler) => process.on(signal as NodeJS.Signals, handler));
	const offSignal = options.offSignal ?? ((signal, handler) => process.off(signal as NodeJS.Signals, handler));

	let closing = false;
	let finished = false;

	const shutdown = async (signal: string): Promise<void> => {
		if (closing) {
			log("warn", `[server] 收到 ${signal},已在关闭中,按用户意图立即强制退出`);
			if (!finished) {
				finished = true;
				exit(1);
			}
			return;
		}
		closing = true;
		log("info", `[server] 收到 ${signal},开始优雅关闭(触发 app.onClose 清理钩子)`);
		const timer = setTimeout(() => {
			if (finished) return;
			finished = true;
			log("error", `[server] 优雅关闭超过 ${timeoutMs}ms,清理钩子未返回,强制退出`);
			exit(1);
		}, timeoutMs);
		timer.unref?.();
		try {
			await app.close();
			clearTimeout(timer);
			if (!finished) {
				finished = true;
				log("info", "[server] 已关闭:onClose 清理钩子执行完毕");
				exit(0);
			}
		} catch (error) {
			clearTimeout(timer);
			if (!finished) {
				finished = true;
				log("error", `[server] 关闭失败: ${error instanceof Error ? error.message : String(error)}`);
				exit(1);
			}
		}
	};

	const handlers = new Map<string, () => void>();
	for (const signal of signals) {
		const handler = () => { void shutdown(signal); };
		handlers.set(signal, handler);
		onSignal(signal, handler);
	}

	return {
		shutdown,
		isClosing: () => closing,
		dispose: () => {
			for (const [signal, handler] of handlers) offSignal(signal, handler);
			handlers.clear();
		},
	};
}
