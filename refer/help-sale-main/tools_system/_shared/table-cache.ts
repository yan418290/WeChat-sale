/**
 * 表格分页缓存(进程内,带 TTL)。
 *
 * 为什么需要:table_generate 的分页此前靠前端把**整份 rows** 再传一遍 —— 几千行时每次翻页
 * 都要重新序列化/传输/解析一遍,既慢又容易触发前端超时。现在第一次调用把 rows 存服务端,
 * 返回 tableId;翻页只传 { tableId, page }。
 *
 * 限制:进程内缓存(多实例各自一份;翻页请求由同一实例服务时命中,已足够——翻页来自同一个浏览器会话),
 * 且是**有损降级**:缓存过期/丢失时按"表格数据已过期,请重新生成"提示用户,不会静默出错。
 *
 * 安全边界(2026-11-09):tableId 只是 UUID,前端翻页白名单(tool-pagination.ts)允许任意登录账号直调
 * table_generate。若只凭 UUID 就能取回 rows,拿到别人 tableId(SSE 事件 / 日志 / DOM)即可翻出别人
 * 按自己 scope 生成的客户表格。因此每条缓存都绑定生成时的账号视角签名,取回时强制比对,
 * 不匹配与缓存过期同样处理(返回 undefined,不泄露"这个 id 存在"这一事实)。
 */
import { randomUUID } from "node:crypto";
import type { DataScope } from "../../backend/services/routes/helpers.js";

export interface CachedTable {
	title?: string;
	rows: unknown[];
	chartType?: string;
	graph?: unknown;
	pie?: unknown;
}

/**
 * 缓存归属签名:同一份表格只允许生成它的账号 / 视角翻页。
 * - all(管理员 / 本地个人库):全库视角一致,共享同一签名;
 * - member:按 ownerId + salesId 区分,不同销售看不到彼此的表格;
 * - denySales / 缺 scope:单独签名,绝不落到 all 上(缺身份必须 fail-closed)。
 */
export function tableOwnerKey(scope: DataScope | undefined): string {
	if (!scope) return "__missing_scope__";
	if (scope.all) return "__all__";
	const owner = scope.ownerId ?? "__no_owner__";
	const sales = scope.salesId ?? "__no_sales__";
	return `${scope.denySales ? "deny" : "member"}:${owner}:${sales}`;
}

interface Entry extends CachedTable {
	storedAt: number;
	ownerKey: string;
}

const TTL_MS = 30 * 60 * 1000;
const MAX_ENTRIES = 50;
const tables = new Map<string, Entry>();

/** 存一份表格数据并绑定当前账号视角,返回可复用的 tableId(超过上限时淘汰最旧的)。 */
export function putCachedTable(input: CachedTable, scope: DataScope | undefined): string {
	const id = randomUUID();
	tables.set(id, { ...input, storedAt: Date.now(), ownerKey: tableOwnerKey(scope) });
	while (tables.size > MAX_ENTRIES) {
		const oldest = [...tables.entries()].sort((a, b) => a[1].storedAt - b[1].storedAt)[0];
		if (!oldest) break;
		tables.delete(oldest[0]);
	}
	return id;
}

/** 刷新 TTL 并读回(命中即续期,连续翻页不会中途过期)。归属签名不匹配时按"不存在"处理。 */
export function touchCachedTable(id: string, scope: DataScope | undefined): CachedTable | undefined {
	const entry = tables.get(id);
	if (!entry) return undefined;
	if (entry.ownerKey !== tableOwnerKey(scope)) return undefined;
	if (Date.now() - entry.storedAt > TTL_MS) {
		tables.delete(id);
		return undefined;
	}
	entry.storedAt = Date.now();
	return { title: entry.title, rows: entry.rows, chartType: entry.chartType, graph: entry.graph, pie: entry.pie };
}

/** 测试用:清空缓存。 */
export function clearCachedTables(): void {
	tables.clear();
}