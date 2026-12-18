import { randomUUID } from "node:crypto";
import type { DatabaseSync } from "node:sqlite";

export type TaskStatus = "pending" | "done" | "cancelled";

export interface TaskRecord {
	id: string;
	customerId: string;
	analysisId: string | null;
	action: string;
	dueAt: string | null;
	status: TaskStatus;
	createdAt: string;
	completedAt: string | null;
	customerKey?: string;
	customerName?: string | null;
}

export interface CreateTaskInput {
	customerId: string;
	analysisId?: string;
	salesId?: string | null;
	action: string;
	dueAt?: string;
}

export interface ListTasksQuery {
	status?: TaskStatus;
	customerId?: string;
	dueBefore?: string;
	salesId?: string;
	limit?: number;
}

export function createTask(db: DatabaseSync, input: CreateTaskInput): TaskRecord {
	const id = randomUUID();
	db.prepare(
		"INSERT INTO next_step_tasks (id, customer_id, analysis_id, sales_id, action, due_at) VALUES (?,?,?,?,?,?)",
	).run(id, input.customerId, input.analysisId ?? null, input.salesId ?? null, input.action, input.dueAt ?? null);
	return getTask(db, id)!;
}

export function getTask(db: DatabaseSync, id: string): TaskRecord | undefined {
	const row = db
		.prepare(
			`SELECT t.*, c.key AS customer_key, c.name AS customer_name
			 FROM next_step_tasks t
			 LEFT JOIN customers c ON c.id = t.customer_id 
			 WHERE t.id = ?`,
		)
		.get(id) as Record<string, unknown> | undefined;
	return row ? mapRow(row) : undefined;
}

/** 只读取任务的销售归属(供按 DataScope 做行级归属校验);拿到原始 sales_id。 */
export function getTaskById(db: DatabaseSync, id: string): { salesId: string | null } | undefined {
	const row = db
		.prepare("SELECT sales_id FROM next_step_tasks WHERE id = ?")
		.get(id) as { sales_id: string | null } | undefined;
	return row ? { salesId: row.sales_id ?? null } : undefined;
}

export function listTasks(db: DatabaseSync, query: ListTasksQuery): TaskRecord[] {
	const clauses: string[] = [];
	const params: (string | number)[] = [];
	if (query.status) {
		clauses.push("t.status = ?");
		params.push(query.status);
	}
	if (query.customerId) {
		clauses.push("t.customer_id = ?");
		params.push(query.customerId);
	}
	if (query.dueBefore) {
		clauses.push("(t.due_at IS NULL OR t.due_at <= ?)");
		params.push(query.dueBefore);
	}
	if (query.salesId) {
		clauses.push("t.sales_id = ?");
		params.push(query.salesId);
	}
	const limit = Math.min(query.limit ?? 50, 200);
	// 注意:query.salesId 为空(undefined)时不会追加归属条件,clauses 为空则拼出 WHERE 1 = 1 = 查全表(管理员语义)。
	// 调用方必须显式判 scope.denySales 并短路,绝不能把未绑销售身份账号的 undefined salesId 传进来,
	// 否则 if(query.salesId) 不成立会退化成查全店任务(见 data-scope-sql.ts 的 fail-closed 约定)。
	const rows = db
		.prepare(
			`SELECT t.*, c.key AS customer_key, c.name AS customer_name
			 FROM next_step_tasks t
			 LEFT JOIN customers c ON c.id = t.customer_id 
			 WHERE ${clauses.length > 0 ? clauses.join(" AND ") : "1 = 1"}
			 ORDER BY CASE WHEN t.due_at IS NULL THEN 1 ELSE 0 END, t.due_at ASC, t.created_at DESC
			 LIMIT ?`,
		)
		.all(...params, limit) as Record<string, unknown>[];
	return rows.map(mapRow);
}

export function setTaskStatus(db: DatabaseSync, taskId: string, status: TaskStatus): TaskRecord | undefined {
	const existing = getTask(db, taskId);
	if (!existing) return undefined;
	const completedAt = status === "done" ? new Date().toISOString().replace("T", " ").slice(0, 19) + "Z" : null;
	db.prepare("UPDATE next_step_tasks SET status = ?, completed_at = ? WHERE id = ?").run(status, completedAt, taskId);
	return getTask(db, taskId);
}

function mapRow(row: Record<string, unknown>): TaskRecord {
	return {
		id: String(row.id),
		customerId: String(row.customer_id),
		analysisId: row.analysis_id ? String(row.analysis_id) : null,
		action: String(row.action),
		dueAt: row.due_at ? String(row.due_at) : null,
		status: String(row.status) as TaskStatus,
		createdAt: String(row.created_at),
		completedAt: row.completed_at ? String(row.completed_at) : null,
		customerKey: row.customer_key ? String(row.customer_key) : undefined,
		customerName: row.customer_name != null ? String(row.customer_name) : undefined,
	};
}