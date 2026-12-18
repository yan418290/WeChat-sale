import type { DatabaseSync } from "node:sqlite";
import { config } from "../../env.js";
import { getCustomer } from "../../integrations_pi/tables/crm/customers.js";
import { getDigestByDate, listDigests, createDigest } from "../../integrations_pi/tables/analysis/digests.js";
import { getFunnelStats } from "../../integrations_pi/tables/crm/funnel.js";
import type { FastifyInstance } from "fastify";
import { artifactOwnerOf, dataScopeOf, type DataScope, type RouteDeps } from "./helpers.js";

/**
 * 把可选 scope 归一成聚合查询可用的销售 id:
 *  - 缺省 / admin(all):{ deny:false, salesId:undefined } —— 走原有全库 SQL(现有测试依赖,结果/结构完全不变);
 *  - denySales 或非 admin 但拿不到 salesId:{ deny:true } —— 调用方必须短路把聚合值归零,绝不跑全库 COUNT;
 *  - member 且绑定 salesId:{ deny:false, salesId } —— 按 sales_id / EXISTS 收敛。
 */
function resolveAggregateScope(scope?: DataScope): { salesId?: string; deny: boolean } {
	if (!scope || scope.all) return { deny: false };
	const salesId = scope.denySales ? undefined : scope.salesId;
	return { salesId, deny: !salesId };
}

// ── 以下来自 v1 services/digest.ts(功能逻辑与路由同文件) ──
export interface TaskBriefRow {
	id: string;
	action: string;
	dueAt: string | null;
	customerKey: string | null;
	customerName: string | null;
	status: string;
}

export interface DigestStats {
	/** 分析量/意图分布的数据源(analyses 表)已随"会话分析"功能删除,这里保留字段但恒为 0 / 空 */
	analyses24h: number;
	topIntents: Array<{ intent: string; count: number }>;
	date: string;
	pendingTasks: number;
	overdueTasks: number;
		vehiclePlans7d: number;
	customers: number;	priorityTasks: Array<{
		customer: string;
		action: string;
		dueAt: string | null;
		overdue: boolean;
	}>;
}

export interface DigestOutput {
	title: string;
	content: string;
	stats: DigestStats;
}

/** 采集当日统计:待办/到期/最近分析/方案/客户/意图分布/优先跟进。
 * 可选 scope:admin/缺省保持原 SQL 与返回结构;denySales 短路归零;member 按 sales_id/EXISTS 收敛。 */
export function collectDigest(db: DatabaseSync, input: { now?: Date; scope?: DataScope }): DigestOutput {
	const now = input.now ?? new Date();
	const date = now.toISOString().slice(0, 10);
	const agg = resolveAggregateScope(input.scope);

	// denySales:聚合值本身就是泄露点,结果层脱敏对 COUNT(*) 无效,必须短路归零(结构不变)
	if (agg.deny) {
		const stats: DigestStats = {
			date,
			pendingTasks: 0,
			overdueTasks: 0,
			analyses24h: 0,
			vehiclePlans7d: 0,
			customers: 0,
			topIntents: [],
			priorityTasks: [],
		};
		return { title: `助销晨报 · ${date}`, content: formatDigest(stats), stats };
	}
	const salesId = agg.salesId; // undefined = 走原全库 SQL

	// next_step_tasks:member 追加 AND t.sales_id = ?(该句仅 1 个 ?,参数 [salesId]);admin/缺省 SQL 不变
	const pendingRows = db
		.prepare(
			salesId
				? `SELECT t.id, t.action, t.due_at, t.status, c.key AS customer_key, c.name AS customer_name
				   FROM next_step_tasks t
				   LEFT JOIN customers c ON c.id = t.customer_id 
				   WHERE t.status = 'pending' AND t.sales_id = ?
				   ORDER BY (t.due_at IS NULL), t.due_at ASC`
				: `SELECT t.id, t.action, t.due_at, t.status, c.key AS customer_key, c.name AS customer_name
			 FROM next_step_tasks t
			 LEFT JOIN customers c ON c.id = t.customer_id 
			 WHERE t.status = 'pending'
			 ORDER BY (t.due_at IS NULL), t.due_at ASC`,
		)
		.all(...(salesId ? [salesId] : [])) as Array<{
		id: string;
		action: string;
		due_at: string | null;
		status: string;
		customer_key: string | null;
		customer_name: string | null;
	}>;

	const tasks: Array<TaskBriefRow & { overdue: boolean }> = pendingRows.map((row) => {
		const dueMs = row.due_at ? Date.parse(row.due_at) : Number.NaN;
		const overdue = Number.isFinite(dueMs) && dueMs <= now.getTime();
		return {
			id: row.id,
			action: row.action,
			dueAt: row.due_at,
			customerKey: row.customer_key,
			customerName: row.customer_name,
			status: row.status,
			overdue,
		};
	});

	// customers:member 用 EXISTS 计数(? 仅在 EXISTS 内,参数 [salesId]);admin/缺省保持原 SQL 完全不变
	const customers = db
		.prepare(
			salesId
				? "SELECT COUNT(*) AS n FROM customers cu WHERE EXISTS (SELECT 1 FROM conversations c WHERE c.customer_id = cu.id AND c.sales_id = ?)"
				: "SELECT COUNT(*) AS n FROM customers ",
		)
		.get(...(salesId ? [salesId] : [])) as { n: number };

	const stats: DigestStats = {
		date,
		pendingTasks: pendingRows.length,
		overdueTasks: tasks.filter((t) => t.overdue).length,
		analyses24h: 0,
		vehiclePlans7d: 0,
		customers: customers.n,
		topIntents: [],
		priorityTasks: tasks.slice(0, 8).map((t) => ({
			customer: t.customerName ?? t.customerKey ?? "未知客户",
			action: t.action,
			dueAt: t.dueAt,
			overdue: t.overdue,
		})),
	};

	return { title: `助销晨报 · ${date}`, content: formatDigest(stats), stats };
}

export function formatDigest(stats: DigestStats): string {
	const lines: string[] = [];
	lines.push(`# 助销晨报 · ${stats.date}`);
	lines.push("");
	lines.push("## 关键数字");
	lines.push(`- 进行中跟进任务:${stats.pendingTasks}(其中已到期 ${stats.overdueTasks})`);
	lines.push(`- 客户总数:${stats.customers}`);
	lines.push("");
	lines.push("## 优先跟进(按到期时间)");
	if (stats.priorityTasks.length === 0) {
		lines.push("- 暂无待跟进任务,保持节奏。");
	} else {
		for (const task of stats.priorityTasks) {
			const flag = task.overdue ? "⚠️ 已到期" : task.dueAt ? `到期 ${task.dueAt}` : "无期限";
			lines.push(`- [${task.customer}] ${task.action}(${flag})`);
		}
	}
	lines.push("");
	lines.push("## 意图分布(近 7 天)");
	if (stats.topIntents.length === 0) {
		lines.push("- 暂无分析数据。");
	} else {
		for (const item of stats.topIntents) {
			lines.push(`- ${item.intent}: ${item.count} 次`);
		}
	}
	lines.push("");
	lines.push("## 今日建议");
	if (stats.overdueTasks > 0) {
		lines.push(`- 优先处理 ${stats.overdueTasks} 个已到期跟进,避免客户流失。`);
	} else if (stats.pendingTasks > 0) {
		lines.push("- 按到期顺序完成今日跟进,并在完成后及时标记。");
	} else {
		lines.push("- 暂无到期任务,可用于新客户触达与名单清洗。");
	}
	return lines.join("\n");
}

// ── 以下来自 v1 services/weekly-report.ts(功能逻辑与路由同文件) ──
export interface WeeklyReport {
	title: string;
	content: string;
	stats: {
		from: string;
		to: string;
				deals: number;
		dealAmount: number;
		taskRate: number;
		newCustomers: number;
		analyses: number;
		topIntents: Array<{ intent: string; count: number }>;
		topVehicles: Array<{ name: string; count: number }>;
		funnel: Array<{ stage: string; count: number }>;
	};
}

/** 周报:近 7 天经营汇总(分析/成交/任务/意图/车型/漏斗),供每周自动生成与手动触发。
 * 第三个可选参数 scope 用于按登录账号收敛聚合值;automation.ts 的 (db, now) 调用不受影响(等价 admin)。 */
export function collectWeeklyReport(db: DatabaseSync, now = new Date(), scope?: DataScope): WeeklyReport {
	const to = now.toISOString().slice(0, 10);
	const from = new Date(now.getTime() - 6 * DAY_MS).toISOString().slice(0, 10);
	const agg = resolveAggregateScope(scope);

	// denySales:短路归零,deals/金额/任务/漏斗等全库聚合一律不跑(结构不变,数值 0、数组空)
	if (agg.deny) {
		const stats: WeeklyReport["stats"] = {
			from, to, analyses: 0, deals: 0, dealAmount: 0, taskRate: 0, newCustomers: 0,
			topIntents: [], topVehicles: [], funnel: [],
		};
		const lines = [
			`本周(${from} ~ ${to})经营周报:`,
			`- 新增客户 ${stats.newCustomers} 位`,
			`- 成交 ${stats.deals} 单,成交额 ¥${stats.dealAmount.toLocaleString()},任务完成率 ${Math.round(stats.taskRate * 100)}%`,
			`- 漏斗:`,
		];
		return { title: `经营周报(${from} ~ ${to})`, content: lines.join("\n"), stats };
	}
	const salesId = agg.salesId; // undefined = 走原全库 SQL
	const since = `${from}T00:00:00Z`;

	// deals:member 追加 AND d.sales_id = ?(? 顺序:dealed_at >= ? 在前、sales_id = ? 在后,参数 [since, salesId])
	const deal = db
		.prepare(
			salesId
				? "SELECT COUNT(*) AS n, COALESCE(SUM(d.amount), 0) AS amount FROM deals d WHERE d.status = 'closed' AND d.dealed_at >= ? AND d.sales_id = ?"
				: "SELECT COUNT(*) AS n, COALESCE(SUM(amount), 0) AS amount FROM deals WHERE status = 'closed' AND dealed_at >= ?",
		)
		.get(...(salesId ? [since, salesId] : [since])) as { n: number; amount: number };

	// next_step_tasks:member 追加 AND t.sales_id = ?(? 顺序:created_at >= ? 在前,参数 [since, salesId])
	const task = db
		.prepare(
			salesId
				? "SELECT COUNT(*) AS total, SUM(CASE WHEN t.status = 'done' THEN 1 ELSE 0 END) AS done FROM next_step_tasks t WHERE t.created_at >= ? AND t.sales_id = ?"
				: "SELECT COUNT(*) AS total, SUM(CASE WHEN status = 'done' THEN 1 ELSE 0 END) AS done FROM next_step_tasks WHERE created_at >= ?",
		)
		.get(...(salesId ? [since, salesId] : [since])) as { total: number; done: number };

	// customers:member 用 EXISTS 收敛(? 顺序:created_at >= ? 在前、EXISTS 内 sales_id = ? 在后,参数 [since, salesId])
	const newCustomersSql = salesId
		? "SELECT COUNT(*) AS n FROM customers cu WHERE cu.created_at >= ? AND EXISTS (SELECT 1 FROM conversations c WHERE c.customer_id = cu.id AND c.sales_id = ?)"
		: "SELECT COUNT(*) AS n FROM customers WHERE created_at >= ?";
	const newCustomers = (db.prepare(newCustomersSql).get(...(salesId ? [since, salesId] : [since])) as { n: number }).n;

	// 漏斗:getFunnelStats 无 scope 参数且按 customers 全表聚合,直接调会泄露全店阶段分布。
	// member 改走带 EXISTS 的收敛统计(? 仅 1 个,参数 [salesId]);admin/缺省保持原调用不变。
	const funnel = salesId
		? (db
			.prepare(
				"SELECT COALESCE(cu.funnel_stage, 'new') AS stage, COUNT(*) AS count FROM customers cu WHERE EXISTS (SELECT 1 FROM conversations c WHERE c.customer_id = cu.id AND c.sales_id = ?) GROUP BY stage ORDER BY stage",
			)
			.all(salesId) as Array<{ stage: string; count: number }>)
			.map((s) => ({ stage: s.stage, count: s.count }))
		: getFunnelStats(db, undefined, now).stages.map((s) => ({ stage: s.stage, count: s.count }));

	const taskRate = task.total > 0 ? (task.done ?? 0) / task.total : 0;
	const stats: WeeklyReport["stats"] = { from, to, analyses: 0, deals: deal.n, dealAmount: deal.amount, taskRate, newCustomers, topIntents: [], topVehicles: [], funnel };

	const lines = [
		`本周(${from} ~ ${to})经营周报:`,
		`- 新增客户 ${newCustomers} 位`,
		`- 成交 ${deal.n} 单,成交额 ¥${deal.amount.toLocaleString()},任务完成率 ${Math.round(taskRate * 100)}%`,
		`- 漏斗:${funnel.map((f) => `${f.stage}:${f.count}`).join(" / ")}`,
	];
	return { title: `经营周报(${from} ~ ${to})`, content: lines.join("\n"), stats };
}

// ── 以下来自 v1 services/insights.ts(功能逻辑与路由同文件) ──
export interface Insights {
	days: number;
	analyses: number;
	analysesByDay: Array<{ date: string; count: number }>;
	topIntents: Array<{ intent: string; count: number }>;
	pendingTasks: number;
	overdueTasks: number;
	taskCompletionRate: number;
	vehiclePlans: number;
	topBrands: Array<{ brand: string; count: number }>;
}

const DAY_MS = 24 * 60 * 60 * 1000;

/** 经营洞察:近 N 天的分析量/意图分布/任务完成率/车型偏好。
 * 可选 scope:admin/缺省保持原 SQL 与返回结构;denySales 短路归零;member 按 sales_id 收敛。 */
export function collectInsights(db: DatabaseSync, input: { days?: number; now?: Date; scope?: DataScope }): Insights {
	const days = Math.min(Math.max(input.days ?? config.insightsDays, 1), 90);
	const now = input.now ?? new Date();
	const since = new Date(now.getTime() - days * DAY_MS);
	const agg = resolveAggregateScope(input.scope);

	// denySales:聚合值本身就是泄露点,短路归零(结构不变;days 为查询窗口参数、非数据库聚合值,保留)
	if (agg.deny) {
		return {
			days,
			analyses: 0,
			analysesByDay: [],
			topIntents: [],
			pendingTasks: 0,
			overdueTasks: 0,
			taskCompletionRate: 0,
			vehiclePlans: 0,
			topBrands: [],
		};
	}
	const salesId = agg.salesId; // undefined = 走原全库 SQL

	// next_step_tasks:member 追加 AND t.sales_id = ?(每句仅 1 个 ?,参数 [salesId]);admin/缺省 SQL 不变
	const pending = db
		.prepare(
			salesId
				? "SELECT COUNT(*) AS n FROM next_step_tasks t WHERE t.status = 'pending' AND t.sales_id = ?"
				: "SELECT COUNT(*) AS n FROM next_step_tasks WHERE status = 'pending'",
		)
		.get(...(salesId ? [salesId] : [])) as { n: number };
	const done = db
		.prepare(
			salesId
				? "SELECT COUNT(*) AS n FROM next_step_tasks t WHERE t.status = 'done' AND t.sales_id = ?"
				: "SELECT COUNT(*) AS n FROM next_step_tasks WHERE status = 'done'",
		)
		.get(...(salesId ? [salesId] : [])) as { n: number };
	const overdueRows = db
		.prepare(
			salesId
				? `SELECT t.id, t.due_at FROM next_step_tasks t WHERE t.status = 'pending' AND t.due_at IS NOT NULL AND t.sales_id = ?`
				: `SELECT id, due_at FROM next_step_tasks WHERE status = 'pending' AND due_at IS NOT NULL`,
		)
		.all(...(salesId ? [salesId] : [])) as Array<{ due_at: string }>;
	const overdue = overdueRows.filter((row) => Number.isFinite(Date.parse(row.due_at)) && Date.parse(row.due_at) <= now.getTime()).length;

	// 热门品牌原取自车型优选方案(vehicle_match_plans),该功能已删,这里恒为空
	const topBrands: Array<{ brand: string; count: number }> = [];

	const totalTasks = pending.n + done.n;
	return {
		days,
		analyses: 0,
		analysesByDay: [],
		topIntents: [],
		pendingTasks: pending.n,
		overdueTasks: overdue,
		taskCompletionRate: totalTasks === 0 ? 0 : Math.round((done.n / totalTasks) * 100) / 100,
		vehiclePlans: 0,
		topBrands,
	};
}

export function registerAssistantRoutes(app: FastifyInstance, deps: RouteDeps): void {
	app.get<{ Querystring: { days?: string } }>("/api/v1/assistant/insights", async (request) => {
		const days = Number(request.query.days ?? config.insightsDays) || config.insightsDays;
		return collectInsights(deps.db, { days, scope: dataScopeOf(deps.db, request) });
	});

	app.post("/api/v1/assistant/digest", async (request, reply) => {
		const scope = dataScopeOf(deps.db, request);
		const ownerId = artifactOwnerOf(request);
		const output = collectDigest(deps.db, { scope });
		// 共享库登录态残缺:既不落库也不读缓存,只返回本次按 scope 收敛的结果(fail-closed)
		if (ownerId === undefined) {
			return {
				digestId: "",
				reused: false,
				title: output.title,
				content: output.content,
				stats: output.stats,
				createdAt: new Date().toISOString(),
			};
		}
		// 产物按账号分槽:member 生成/复用的是自己账号的晨报,不会串到全店快照
		const existing = getDigestByDate(deps.db, output.stats.date, ownerId);
		if (existing) {
			return {
				digestId: existing.id,
				reused: true,
				title: existing.title,
				content: existing.content,
				stats: JSON.parse(existing.statsJson) as unknown,
				createdAt: existing.createdAt,
			};
		}
		const record = createDigest(deps.db, {
			digestDate: output.stats.date,
			title: output.title,
			content: output.content,
			statsJson: JSON.stringify(output.stats),
			ownerId,
		});
		return { digestId: record.id, reused: false, title: output.title, content: output.content, stats: output.stats, createdAt: record.createdAt };
	});

	app.get("/api/v1/assistant/digests", async (request) => {
		const ownerId = artifactOwnerOf(request);
		if (ownerId === undefined) return { digests: [] };
		const rows = listDigests(deps.db, 10, ownerId);
		return {
			digests: rows.map((r) => ({
				id: r.id,
				digestDate: r.digestDate,
				title: r.title,
				content: r.content,
				stats: JSON.parse(r.statsJson) as unknown,
				createdAt: r.createdAt,
			})),
		};
	});
}
