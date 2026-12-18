import { randomUUID } from "node:crypto";
import type { DatabaseSync } from "node:sqlite";
import { config } from "../../../env.js";

export interface StoreRow {
	id: string; name: string; address: string | null; created_at: string;
}
export interface SalesRow {
	id: string; store_id: string | null; name: string; phone: string | null; role: string; created_at: string;
}
export interface DealRow {
	id: string; store_id: string | null; sales_id: string | null; customer_id: string | null;
	conversation_id: string | null; amount: number; status: string; dealed_at: string; created_at: string;
}

export function createStore(db: DatabaseSync, input: { name: string; address?: string }): StoreRow {
	const id = randomUUID();
	db.prepare("INSERT INTO stores (id, name, address) VALUES (?,?,?)").run(id, input.name, input.address ?? null);
	return db.prepare("SELECT * FROM stores WHERE id = ?").get(id) as unknown as StoreRow;
}

/** 按名称幂等创建/更新门店,用于种子与 API。 */
export function upsertStore(db: DatabaseSync, input: { name: string; address?: string }): StoreRow {
	const existing = db.prepare("SELECT * FROM stores WHERE name = ?").get(input.name) as unknown as StoreRow | undefined;
	if (existing) {
		if (input.address !== undefined) {
			db.prepare("UPDATE stores SET address = ? WHERE id = ?").run(input.address ?? null, existing.id);
			return db.prepare("SELECT * FROM stores WHERE id = ?").get(existing.id) as unknown as StoreRow;
		}
		return existing;
	}
	return createStore(db, input);
}

export function getStore(db: DatabaseSync, storeId: string): StoreRow | undefined {
	return db.prepare("SELECT * FROM stores WHERE id = ?").get(storeId) as unknown as StoreRow | undefined;
}

export function listStores(db: DatabaseSync): StoreRow[] {
	return db.prepare("SELECT * FROM stores ORDER BY name").all() as unknown as StoreRow[];
}
export function listSales(db: DatabaseSync, storeId?: string): SalesRow[] {
	return storeId
		? db.prepare("SELECT * FROM sales WHERE store_id = ? ORDER BY role DESC, name").all(storeId) as unknown as SalesRow[]
		: db.prepare("SELECT * FROM sales ORDER BY store_id, role DESC, name").all() as unknown as SalesRow[];
}

export interface SalespersonInput {
	storeId?: string | null;
	name: string;
	phone?: string | null;
	role?: string;
}

/** 按(门店, 姓名)幂等创建/更新销售或店长。 */
export function upsertSalesperson(db: DatabaseSync, input: SalespersonInput): SalesRow {
	const existing = input.storeId
		? db.prepare("SELECT * FROM sales WHERE name = ? AND store_id = ?").get(input.name, input.storeId) as unknown as SalesRow | undefined
		: db.prepare("SELECT * FROM sales WHERE name = ? AND store_id IS NULL").get(input.name) as unknown as SalesRow | undefined;
	if (existing) {
		db.prepare("UPDATE sales SET store_id = ?, phone = ?, role = ? WHERE id = ?").run(
			input.storeId ?? null,
			input.phone ?? existing.phone ?? null,
			input.role ?? existing.role,
			existing.id,
		);
		return db.prepare("SELECT * FROM sales WHERE id = ?").get(existing.id) as unknown as SalesRow;
	}
	const id = randomUUID();
	db.prepare("INSERT INTO sales (id, store_id, name, phone, role) VALUES (?,?,?,?,?)").run(
		id,
		input.storeId ?? null,
		input.name,
		input.phone ?? null,
		input.role ?? "sales",
	);
	return db.prepare("SELECT * FROM sales WHERE id = ?").get(id) as unknown as SalesRow;
}

export function getSalespersonById(db: DatabaseSync, id: string): SalesRow | undefined {
	return db.prepare("SELECT * FROM sales WHERE id = ?").get(id) as unknown as SalesRow | undefined;
}

export function getStoreManager(db: DatabaseSync, storeId: string): { manager: SalesRow | null; sales: SalesRow[] } {
	const sales = listSales(db, storeId);
	return { manager: sales.find((s) => s.role === "manager") ?? null, sales };
}

export interface CreateDealInput {
	storeId?: string | null;
	salesId?: string | null;
	customerId?: string | null;
	conversationId?: string | null;
	amount: number;
	status?: string;
	dealedAt?: string;
	/** 指定 id 时幂等(重复插入返回已有行,用于种子)。 */
	id?: string;
}

export function createDeal(db: DatabaseSync, input: CreateDealInput): DealRow {
	const id = input.id ?? randomUUID();
	const dealedAt = input.dealedAt ?? new Date().toISOString();
	db.prepare(
		`INSERT OR IGNORE INTO deals (id, store_id, sales_id, customer_id, conversation_id, amount, status, dealed_at)
		 VALUES (?,?,?,?,?,?,?,?)`,
	).run(id, input.storeId ?? null, input.salesId ?? null, input.customerId ?? null, input.conversationId ?? null, input.amount, input.status ?? "closed", dealedAt);
	return db.prepare("SELECT * FROM deals WHERE id = ?").get(id) as unknown as DealRow;
}

export type DealWithParties = DealRow & {
	customerName: string | null;
	customerKey: string | null;
	customerPhone: string | null;
	salesName: string | null;
	salesPhone: string | null;
	storeName: string | null;
};

export interface DealListQuery {
	storeId?: string;
	salesId?: string;
	from?: string;
	to?: string;
	limit?: number;
}

export function listDeals(db: DatabaseSync, query: DealListQuery = {}): DealWithParties[] {
	const where: string[] = [];
	const params: Array<string | number | null> = [];
	if (query.storeId) {
		where.push("d.store_id = ?");
		params.push(query.storeId);
	}
	if (query.salesId) {
		where.push("d.sales_id = ?");
		params.push(query.salesId);
	}
	if (query.from) {
		where.push("d.dealed_at >= ?");
		params.push(query.from);
	}
	if (query.to) {
		where.push("d.dealed_at <= ?");
		params.push(query.to);
	}
	const limit = Math.min(query.limit ?? 100, 200);
	return db.prepare(
		`SELECT d.*, cu.name AS customerName, cu.key AS customerKey, cu.phone AS customerPhone,
		        s.name AS salesName, s.phone AS salesPhone, st.name AS storeName
		 FROM deals d
		 LEFT JOIN customers cu ON cu.id = d.customer_id 
		 LEFT JOIN sales s ON s.id = d.sales_id 
		 LEFT JOIN stores st ON st.id = d.store_id 
		 WHERE ${where.length > 0 ? where.join(" AND ") : "1 = 1"}
		 ORDER BY d.dealed_at DESC
		 LIMIT ${limit}`,
	).all(...params) as unknown as DealWithParties[];
}

export interface StoreOverviewQuery { storeId?: string; from?: string; to?: string; /** 成员视角:只统计该销售名下数据;为空时保持门店/全店口径 */ salesId?: string; }
export interface StoreOverview {
	store: StoreRow | null;
	from: string; to: string;
	visits: number;
	deals: number;
	amount: number;
	conversionRate: number;
	orders: Array<DealRow & { customerName: string | null; salesName: string | null }>;
	daily: Array<{ date: string; visits: number; deals: number; amount: number }>;
}

export function getStoreOverview(db: DatabaseSync, query: StoreOverviewQuery): StoreOverview {
	const to = query.to ?? new Date().toISOString();
	const from = query.from ?? new Date(Date.now() - config.storeOverviewDays * 24 * 3600 * 1000).toISOString();
	// 默认取第一个门店(用于无 storeId 时的整体口径)
	const stores = listStores(db);
	const store = query.storeId ? (db.prepare("SELECT * FROM stores WHERE id = ?").get(query.storeId) as unknown as StoreRow | undefined) ?? null : (stores[0] ?? null);

	const convWhere = store ? ["store_id = ?", "created_at >= ?", "created_at <= ?"] : ["created_at >= ?", "created_at <= ?"];
	const convParams: Array<string> = store ? [store.id, from, to] : [from, to];

	const dealWhere = store ? ["store_id = ?", "dealed_at >= ?", "dealed_at <= ?"] : ["dealed_at >= ?", "dealed_at <= ?"];
	const dealParams: Array<string> = store ? [store.id, from, to] : [from, to];
	// 成员视角:会话与成交都按销售归属收敛,聚合值本身也是泄露点,必须在 SQL 层收敛(结果层脱敏对 COUNT 无效)。
	if (query.salesId) {
		convWhere.push("sales_id = ?");
		convParams.push(query.salesId);
		dealWhere.push("sales_id = ?");
		dealParams.push(query.salesId);
	}

	const visits = (db.prepare(`SELECT COUNT(*) c FROM conversations WHERE ${convWhere.join(" AND ")}`).get(...convParams) as { c: number }).c;
	const deals = (db.prepare(`SELECT COUNT(*) c FROM deals WHERE ${dealWhere.join(" AND ")}`).get(...dealParams) as { c: number }).c;
	const amount = (db.prepare(`SELECT COALESCE(SUM(amount),0) s FROM deals WHERE ${dealWhere.join(" AND ")}`).get(...dealParams) as { s: number }).s;

	const ordersWhere = dealWhere.map((x) => x.replace(/^(store_id|dealed_at|sales_id)(\s|=)/, "d.$1$2"));
	const orders = db.prepare(
		`SELECT d.*, c.name AS customerName, s.name AS salesName
		 FROM deals d
		 LEFT JOIN customers c ON c.id = d.customer_id 
		 LEFT JOIN sales s ON s.id = d.sales_id 
		 WHERE ${ordersWhere.join(" AND ")}
		 ORDER BY d.dealed_at DESC`
	).all(...dealParams) as unknown as Array<DealRow & { customerName: string | null; salesName: string | null }>;

	const daily = db.prepare(
		`SELECT substr(d.dealed_at,1,10) AS date, COUNT(d.id) AS deals, COALESCE(SUM(d.amount),0) AS amount
		 FROM deals d WHERE ${dealWhere.join(" AND ")} GROUP BY substr(d.dealed_at,1,10) ORDER BY date`
	).all(...dealParams) as unknown as Array<{ date: string; deals: number; amount: number }>;
	const visitDaily = db.prepare(
		`SELECT substr(c.created_at,1,10) AS date, COUNT(c.id) AS visits
		 FROM conversations c WHERE ${convWhere.join(" AND ")} GROUP BY substr(c.created_at,1,10)`
	).all(...convParams) as unknown as Array<{ date: string; visits: number }>;
	const dayMap = new Map<string, { date: string; visits: number; deals: number; amount: number }>();
	for (const r of daily) dayMap.set(r.date, { date: r.date, visits: 0, deals: r.deals, amount: r.amount });
	for (const r of visitDaily) {
		const d = dayMap.get(r.date) ?? { date: r.date, visits: 0, deals: 0, amount: 0 };
		d.visits = r.visits;
		dayMap.set(r.date, d);
	}

	return {
		store,
		from,
		to,
		visits,
		deals,
		amount,
		conversionRate: visits > 0 ? Number(((deals / visits) * 100).toFixed(1)) : 0,
		orders,
		daily: [...dayMap.values()].sort((a, b) => a.date.localeCompare(b.date)),
	};
}