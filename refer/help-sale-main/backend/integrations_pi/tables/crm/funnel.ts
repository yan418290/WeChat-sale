import type { DatabaseSync } from "node:sqlite";
import { getCustomer } from "./customers.js";

/** 销售漏斗标准阶段:新进店→已联系→试驾→报价→成交/战败 */
export const FUNNEL_STAGES = ["new", "contacted", "test_drive", "quote", "closed_won", "closed_lost"] as const;
export type FunnelStage = (typeof FUNNEL_STAGES)[number];

export const LOST_REASONS = ["price", "competitor", "waiting", "disappeared", "other"] as const;
export type LostReason = (typeof LOST_REASONS)[number];

export interface FunnelStageStats {
	stage: FunnelStage | string;
	count: number;
	share: number; // 占全部客户比例
	avgStayDays: number | null; // 当前阶段平均停留天数
}

export interface FunnelStats {
	total: number;
	stages: FunnelStageStats[];
	conversions: Array<{ from: string; to: string; rate: number }>;
	lostReasons: Array<{ reason: string; count: number }>;
}

export interface FunnelCustomer {
	id: string;
	key: string;
	name: string | null;
	phone: string | null;
	funnelStage: string | null;
	lostReason: string | null;
	lastActiveAt: string | null;
}

/** 阶段流转:设置客户漏斗阶段(可选战败原因),记录进入阶段时间。 */
export function setFunnelStage(
	db: DatabaseSync,
	customerKey: string,
	stage: string,
	lostReason?: string,
): FunnelCustomer | undefined {
	const row = getCustomer(db, customerKey);
	if (!row) return undefined;
	if (!FUNNEL_STAGES.includes(stage as FunnelStage)) throw new Error(`阶段不合法:${stage}(可选 ${FUNNEL_STAGES.join("/")})`);
	db.prepare(
		`UPDATE customers
		 SET funnel_stage = ?, lost_reason = CASE WHEN ? = 'closed_lost' THEN ? ELSE lost_reason END,
		     funnel_stage_changed_at = strftime('%Y-%m-%dT%H:%M:%fZ','now'),
		     updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now')
		 WHERE id = ?`,
	).run(stage, stage, lostReason ?? null, row.id);
	return funnelCustomerRow(db, row.id);
}

/** 把客户行映射为漏斗视图行(兼容 mysql 同步桥的行命名)。 */
export function funnelCustomerRow(db: DatabaseSync, customerId: string): FunnelCustomer {
	const r = db.prepare("SELECT * FROM customers WHERE id = ?").get(customerId) as Record<string, unknown>;
	return {
		id: String(r.id),
		key: String(r.key),
		name: r.name ? String(r.name) : null,
		phone: r.phone ? String(r.phone) : null,
		funnelStage: r.funnel_stage ? String(r.funnel_stage) : null,
		lostReason: r.lost_reason ? String(r.lost_reason) : null,
		lastActiveAt: r.funnel_stage_changed_at ? String(r.funnel_stage_changed_at) : null,
	};
}

/**
 * 客户子集过滤:门店(storeId)与销售(salesId)双重归属,两者为空时分别不限。
 * 返回的 clause 以 " AND ..." 开头,调用方必须保证 SQL 里已有 WHERE(无其它条件时用 WHERE 1=1)。
 * 客户本身没有 sales_id,归属一律通过 conversations.sales_id 关联推导。
 */
function storeCustomerFilter(db: DatabaseSync, storeId?: string, salesId?: string): { clause: string; params: Array<string | number> } {
	let clause = "";
	const params: Array<string | number> = [];
	if (storeId) {
		clause += " AND c.id IN (SELECT DISTINCT customer_id FROM conversations WHERE store_id = ? AND customer_id IS NOT NULL)";
		params.push(storeId);
	}
	if (salesId) {
		clause += " AND c.id IN (SELECT DISTINCT customer_id FROM conversations WHERE sales_id = ? AND customer_id IS NOT NULL)";
		params.push(salesId);
	}
	void db;
	return { clause, params };
}

/** 漏斗统计:各阶段数量/占比/平均停留、关键转化率、战败原因分布。
 *  salesId 非空时只统计该销售名下会话关联的客户(成员视角);为空时保持门店/全店口径。 */
export function getFunnelStats(db: DatabaseSync, storeId?: string, now = new Date(), salesId?: string): FunnelStats {
	const { clause, params } = storeCustomerFilter(db, storeId, salesId);
	const total = (
		db.prepare(`SELECT COUNT(*) AS n FROM customers c WHERE 1=1${clause}`).get(...params) as { n: number }
	).n;

	const stageRows = db
		.prepare(
			`SELECT COALESCE(funnel_stage, 'new') AS stage_key, COUNT(*) AS count
			 FROM customers c WHERE 1=1${clause}
       GROUP BY stage_key ORDER BY CASE stage_key WHEN 'new' THEN 1 WHEN 'contacted' THEN 2 WHEN 'test_drive' THEN 3 WHEN 'quote' THEN 4 WHEN 'closed_won' THEN 5 WHEN 'closed_lost' THEN 6 ELSE 7 END`,
    )
		.all(...params) as Array<{ stage_key: string; count: number }>;

  // 阶段平均停留天数在 JS 里算:unixepoch() 是 SQLite 独有函数,MySQL 会报 FUNCTION does not exist
  const stayRows = db
		.prepare(`SELECT COALESCE(funnel_stage, 'new') AS stage_key, funnel_stage_changed_at FROM customers c WHERE funnel_stage_changed_at IS NOT NULL${clause}`)
    .all(...params) as Array<{ stage_key: string; funnel_stage_changed_at: string }>;
  const stayByStage = new Map<string, { sum: number; n: number }>();
  for (const r of stayRows) {
    const days = (now.getTime() - Date.parse(r.funnel_stage_changed_at)) / 86400000;
    if (!Number.isFinite(days)) continue;
    const agg = stayByStage.get(r.stage_key) ?? { sum: 0, n: 0 };
    agg.sum += Math.max(0, days);
    agg.n += 1;
    stayByStage.set(r.stage_key, agg);
  }

  const stages: FunnelStageStats[] = stageRows.map((r) => {
    const stay = stayByStage.get(r.stage_key);
    return {
      stage: r.stage_key,
      count: r.count,
      share: total > 0 ? r.count / total : 0,
      avgStayDays: stay && stay.n > 0 ? Math.round((stay.sum / stay.n) * 10) / 10 : null,
    };
  });

	const countOf = (stage: string) => stageRows.find((r) => r.stage_key === stage)?.count ?? 0;
	const newCount = countOf("new");
	const conversions = [
		{ from: "全部", to: "已联系", rate: total > 0 ? (total - newCount) / total : 0 },
		{ from: "全部", to: "试驾", rate: total > 0 ? countOf("test_drive") / total : 0 },
		{ from: "全部", to: "报价", rate: total > 0 ? countOf("quote") / total : 0 },
		{ from: "全部", to: "成交", rate: total > 0 ? countOf("closed_won") / total : 0 },
	];

	const lostRows = db
		.prepare(
			`SELECT COALESCE(lost_reason, 'other') AS reason, COUNT(*) AS count
			 FROM customers c WHERE c.funnel_stage = 'closed_lost'${clause}
			 GROUP BY reason ORDER BY count DESC`,
		)
		.all(...params) as Array<{ reason: string; count: number }>;

	return { total, stages, conversions, lostReasons: lostRows };
}

/** 沉默客户:N 天内既没有新会话、也没有未完成跟进任务的客户(默认 7 天);时间基准用传入 now(保证测试可注入固定时间)。 */
export function listSilentCustomers(db: DatabaseSync, days = 7, storeId?: string, now: Date = new Date(), salesId?: string): FunnelCustomer[] {
	const { clause, params } = storeCustomerFilter(db, storeId, salesId);
	const since = new Date(now.getTime() - days * 86400000).toISOString();
	const rows = db
		.prepare(
			`SELECT c.* FROM customers c
			 WHERE COALESCE(c.funnel_stage, 'new') NOT IN ('closed_won', 'closed_lost')${clause}
			   AND NOT EXISTS (SELECT 1 FROM conversations cv WHERE cv.customer_id = c.id AND cv.updated_at >= ?)
			   AND NOT EXISTS (SELECT 1 FROM next_step_tasks t WHERE t.customer_id = c.id AND t.status = 'pending' AND (t.due_at IS NULL OR t.due_at >= ?))
			 LIMIT 200`,
		)
		// 归属子句插在两个 NOT EXISTS 之前,其 ? 先出现 —— 参数必须按 SQL 里的出现顺序绑定,
		// 否则 store_id/sales_id 会被误绑成 since 时间串(此前带 storeId 时一直查不到客户)。
		.all(...params, since, since) as Record<string, unknown>[];
	return rows.map((r) => ({
		id: String(r.id),
		key: String(r.key),
		name: r.name ? String(r.name) : null,
		phone: r.phone ? String(r.phone) : null,
		funnelStage: r.funnel_stage ? String(r.funnel_stage) : null,
		lostReason: r.lost_reason ? String(r.lost_reason) : null,
		lastActiveAt: r.funnel_stage_changed_at ? String(r.funnel_stage_changed_at) : null,
	}));
}