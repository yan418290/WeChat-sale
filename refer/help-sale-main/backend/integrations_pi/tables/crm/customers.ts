import { randomUUID } from "node:crypto";
import type { DatabaseSync } from "node:sqlite";
import { config } from "../../../env.js";
import type { DataScope } from "../../../services/routes/helpers.js";

export interface CustomerInput {
	key: string;
	name?: string;
	company?: string;
	stage?: string;
	notes?: string;
	phone?: string;
	/** 地区来源(如 "苏州"/"上海") */
	region?: string;
}

export interface CustomerRow {
	id: string;
	key: string;
	name: string | null;
	company: string | null;
	stage: string | null;
	notes: string | null;
	phone: string | null;
	region: string | null;
	created_at: string;
	updated_at: string;
}

export function upsertCustomer(db: DatabaseSync, input: CustomerInput): CustomerRow {
	const existing = db
		.prepare("SELECT * FROM customers WHERE key = ?")
		.get(input.key) as unknown as CustomerRow | undefined;

	if (existing) {
		db.prepare(
			`UPDATE customers
			 SET name = ?, company = ?, stage = ?, notes = ?, phone = ?, region = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now')
			 WHERE id = ?`,
		).run(
			input.name ?? existing.name,
			input.company ?? existing.company,
			input.stage ?? existing.stage,
			input.notes ?? existing.notes,
			input.phone ?? existing.phone ?? null,
			input.region !== undefined ? input.region : existing.region ?? null,
			existing.id,
		);
		return db.prepare("SELECT * FROM customers WHERE id = ?").get(existing.id) as unknown as CustomerRow;
	}

	const id = randomUUID();
	db.prepare(
		"INSERT INTO customers (id, key, name, company, stage, notes, phone, region) VALUES (?,?,?,?,?,?,?,?)",
	).run(
		id,
		input.key,
		input.name ?? null,
		input.company ?? null,
		input.stage ?? null,
		input.notes ?? null,
		input.phone ?? null,
		input.region ?? null,
	);
	return db.prepare("SELECT * FROM customers WHERE id = ?").get(id) as unknown as CustomerRow;
}

export function getCustomer(db: DatabaseSync, key: string): CustomerRow | undefined {
	return db.prepare("SELECT * FROM customers WHERE key = ?").get(key) as unknown as CustomerRow | undefined;
}

export interface CustomerBriefRow {
	id: string;
	key: string;
	name: string | null;
	phone: string | null;
	stage: string | null;
	region: string | null;
	conversationCount: number;
}

/**
 * 客户清单:key/姓名/电话/阶段 + 最近分析时间与会话数,按最近分析倒序(供表格展示)。
 * scope 缺省 / scope.all(管理员)时保持原 SQL 完全不变;denySales 显式短路返回空;
 * member 按 conversations.sales_id → customer_id → customers.id 推导归属(customers 表无 sales_id)。
 */
export function listCustomers(db: DatabaseSync, limit: number, scope?: DataScope): CustomerBriefRow[] {
	// 铁律:denySales 必须显式短路,绝不能把 salesId: undefined 下传退化成查全表
	if (scope?.denySales) return [];
	const salesId = scope && !scope.all ? scope.salesId : undefined;
	// member 视角下会话数也必须按归属收敛,否则会泄露该客户与其它销售的会话总量。
	// SQL 里 ? 的出现顺序:计数子查询 → EXISTS → LIMIT,参数顺序 [salesId, salesId, limit]。
	const rows = db
		.prepare(
			salesId
				? `SELECT cu.id, cu.key, cu.name, cu.phone, cu.stage, cu.region,
				        (SELECT COUNT(*) FROM conversations c WHERE c.customer_id = cu.id AND c.sales_id = ?) AS conversation_count
				   FROM customers cu
				   WHERE EXISTS (SELECT 1 FROM conversations c WHERE c.customer_id = cu.id AND c.sales_id = ?)
				   ORDER BY cu.updated_at DESC, cu.key ASC
				   LIMIT ?`
				: `SELECT cu.id, cu.key, cu.name, cu.phone, cu.stage, cu.region,
			        (SELECT COUNT(*) FROM conversations c WHERE c.customer_id = cu.id ) AS conversation_count
			 FROM customers cu
			 
			 ORDER BY cu.updated_at DESC, cu.key ASC
			 LIMIT ?`,
		)
		.all(...(salesId ? [salesId, salesId, limit] : [limit])) as unknown as Array<Record<string, unknown>>;
	return rows.map((r) => ({
		id: String(r.id),
		key: String(r.key),
		name: r.name != null ? String(r.name) : null,
		phone: r.phone != null ? String(r.phone) : null,
		stage: r.stage != null ? String(r.stage) : null,
		region: r.region != null ? String(r.region) : null,
		conversationCount: Number(r.conversation_count ?? 0),
	}));
}

/** 管理员放行哨兵:仅用于 getVisibleCustomer 的 truthy 判断,调用方详情仍走 resolveCustomerByKeyOrName。 */
const ADMIN_ALLOW = { id: "" } as CustomerRow;

/**
 * 只读地把 key/name 解析成客户行(与 customer-resolve.ts 的 resolveCustomerByKeyOrName 同口径,但不建档、无写副作用)。
 * 用于 member 视角的可见性校验;找不到返回 undefined(fail-closed)。
 */
function findCustomerByKeyOrName(db: DatabaseSync, keyOrName: string): CustomerRow | undefined {
	const input = String(keyOrName ?? "").trim();
	if (!input) return undefined;
	let row = getCustomer(db, input);
	if (!row) {
		const brief = listCustomers(db, config.customersLimit).find((c) => {
			if (!c.name) return false;
			return c.name === input || c.name.includes(input) || input.includes(c.name);
		});
		if (brief) {
			const hit = getCustomer(db, brief.key);
			if (hit) row = hit;
		}
	}
	return row;
}

/**
 * 按当前 DataScope 判断客户(key/name)是否可见;可见返回客户行(含 id),返回 undefined 表示不可见。
 *  - admin(scope.all):无条件放行(含无会话的孤儿客户,以及后续 resolveCustomerByKeyOrName 会新建的客户);
 *  - denySales:一律不可见(显式短路,不查库,绝不把 undefined 下传);
 *  - member:仅当该客户至少有一条属于 scope.salesId 的会话时可见。
 * 客户归属口径:customers 无 sales_id,经 conversations.sales_id → customer_id → customers.id 推导。
 */
export function getVisibleCustomer(db: DatabaseSync, keyOrName: string, scope: DataScope): CustomerRow | undefined {
	if (scope.denySales) return undefined;
	if (scope.all) return ADMIN_ALLOW;
	const row = findCustomerByKeyOrName(db, keyOrName);
	if (!row || !scope.salesId) return undefined;
	const hit = db
		.prepare("SELECT 1 FROM conversations WHERE customer_id = ? AND sales_id = ? LIMIT 1")
		.get(row.id, scope.salesId);
	return hit ? row : undefined;
}
