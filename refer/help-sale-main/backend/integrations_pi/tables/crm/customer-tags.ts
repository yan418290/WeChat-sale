import { randomUUID } from "node:crypto";
import type { DatabaseSync } from "node:sqlite";

export interface CustomerTagRecord {
	id: string;
	customerId: string;
	tag: string;
	kind: string;
	source: string | null;
	weight: number;
	createdAt: string;
	updatedAt: string | null;
}

export interface CustomerTagInput {
	customerId: string;
	tag: string;
	kind?: string;
	source?: string;
}

/** 断言递增地累加标签权重(客户/标签/来源唯一)。 */
export function upsertCustomerTag(db: DatabaseSync, input: CustomerTagInput): void {
	const { customerId, tag } = input;
	const existing = db
		.prepare("SELECT id FROM customer_tags WHERE customer_id = ? AND tag = ?")
		.get(customerId, tag) as { id: string } | undefined;
	if (existing) {
		db.prepare(
			`UPDATE customer_tags
			 SET weight = weight + 1, source = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now')
			 WHERE id = ?`,
		).run(input.source ?? null, existing.id);
		return;
	}
	db.prepare(
		"INSERT INTO customer_tags (id, customer_id, tag, kind, source) VALUES (?,?,?,?,?)",
	).run(randomUUID(), customerId, tag, input.kind ?? "auto", input.source ?? null);
}

export function listCustomerTags(db: DatabaseSync, customerId: string, limit = 20): CustomerTagRecord[] {
	const rows = db
		.prepare(
			"SELECT * FROM customer_tags WHERE customer_id = ? ORDER BY weight DESC, created_at ASC LIMIT ?",
		)
		.all(customerId, limit) as Record<string, unknown>[];
	return rows.map((row) => ({
		id: String(row.id),
		customerId: String(row.customer_id),
		tag: String(row.tag),
		kind: String(row.kind),
		source: row.source ? String(row.source) : null,
		weight: Number(row.weight),
		createdAt: String(row.created_at),
		updatedAt: row.updated_at ? String(row.updated_at) : null,
	}));
}