import { parseTables, storageMode, str, num, bool } from "./primitives.js";
import type { FileConfig } from "./file.js";
import type { DataConfig } from "./types.js";

/**
 * 对应 platform.config.yaml 的 `data` 与 `platform` 两段:数据存储模式、业务表名映射、各类路径与请求限流。
 * 全部必填:data.tables 是表名的唯一事实源,data.mode 只允许 local / mysql。
 */
export function loadDataConfig(file: FileConfig): DataConfig {
	return {
		dataMode: storageMode(file.data?.mode, "data.mode"),
		databaseId: str(file.data?.databaseId, "data.databaseId"),
		tables: parseTables(file.data?.tables, "data.tables"),
		dataDir: str(file.data?.dataDir, "data.dataDir"),
		memoryFile: str(file.data?.memoryFile, "data.memoryFile"),
		businessDbPath: str(file.data?.businessDbPath, "data.businessDbPath"),
		sessionDbPath: str(file.data?.sessionDbPath, "data.sessionDbPath"),
		rateLimitEnabled: bool(file.platform?.rateLimit?.enabled, "platform.rateLimit.enabled"),
		rateLimitRequestPerMinute: num(file.platform?.rateLimit?.requestPerMinute, "platform.rateLimit.requestPerMinute"),
		rateLimitRequestBurst: num(file.platform?.rateLimit?.requestBurst, "platform.rateLimit.requestBurst"),
		rateLimitAgentConcurrency: num(file.platform?.rateLimit?.agentConcurrency, "platform.rateLimit.agentConcurrency"),
		rateLimitRetryAfterSeconds: num(file.platform?.rateLimit?.retryAfterSeconds, "platform.rateLimit.retryAfterSeconds"),
	};
}
