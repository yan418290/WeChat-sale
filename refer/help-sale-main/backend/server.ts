import { config } from "./env.js";
import { buildApp } from "./app.js";
import { createGracefulShutdown } from "./services/graceful-shutdown.js";

const app = buildApp({ logger: true, automation: true, subagents: true });

// 优雅关闭:让 app.ts 的 onClose 清理钩子在退出前执行(微信轮询 / 定时调度器 /
// 子代理消费者 / Redis 与配额连接 / 会话库 / 业务库)。重复信号强制退出、清理卡住有超时兜底。
createGracefulShutdown(app, {
	log: (level, message) => {
		if (level === "info") app.log.info(message);
		else if (level === "warn") app.log.warn(message);
		else app.log.error(message);
	},
});

app
	.listen({ port: config.port, host: config.host })
	.then(() => {
		app.log.info(`help-sale api listening on ${config.host}:${config.port}`);
	})
	.catch((error: unknown) => {
		const detail = error instanceof Error ? error.message : String(error);
		console.error(`[server] 启动失败(${config.host}:${config.port}): ${detail}`);
		if (detail.includes("EADDRINUSE")) {
			console.error("[server] 提示:端口已被占用,请修改 platform.config.yaml 的 server.port 后重试");
		}
		process.exit(1);
	});
