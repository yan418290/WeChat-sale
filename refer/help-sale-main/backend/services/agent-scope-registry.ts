/**
 * 子代理 scope 注册表:把「线程 → 数据可见范围」在进程内暂存。
 *
 * 子代理由后台消费者(consumeKanbanSubagents)异步执行,不在原 HTTP 请求生命周期内,
 * 拿不到 FastifyRequest,因此主代理建卡时把该次请求的 DataScope 按 threadId 登记,
 * 消费者执行子任务时再按 threadId 取回,下传给 loadExternalAgentTools。
 *
 * 取不到登记时按存储形态兜底:mysql 共享库返回 denyScope()(fail-closed),
 * 绝不回退管理员视角 —— 否则「漏注册」会退化成查全库;local 个人本地库
 * 整库属于单用户,返回 adminScope() 不会造成跨账号越权。
 */
import type { DataScope } from "./routes/helpers.js";
import { isSharedDataStore } from "./routes/helpers.js";
import { adminScope, denyScope } from "./data-scope-sql.js";

const scopes = new Map<string, DataScope>();

/** 主代理创建看板卡片时登记:该线程的子代理只能看到这份 scope 内的数据。 */
export function registerScope(threadId: string, scope: DataScope): void {
	scopes.set(threadId, scope);
}

/** 消费者执行子任务时取回;未登记的兜底按存储形态决定。 */
export function scopeForThread(threadId: string): DataScope {
	const registered = scopes.get(threadId);
	if (registered) return registered;
	// mysql 共享库:漏注册一律 fail-closed,绝不回退管理员视角(否则会退化成查全库);
	// local 个人本地库:整库属于单用户,天然隔离,放行不会造成跨账号越权。
	return isSharedDataStore() ? denyScope() : adminScope();
}
