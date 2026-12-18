import { randomUUID } from "node:crypto";
import type { DatabaseSync } from "node:sqlite";

export type ReflectionCaseType = "evaluation_low" | "run_failed";

export interface ReflectionCase {
	id: string;
	caseType: ReflectionCaseType;
	refId: string | null;
	detailJson: string | null;
	createdAt: string;
}

export function createReflectionCase(
	db: DatabaseSync,
	input: { caseType: ReflectionCaseType; refId?: string; detail?: unknown },
): ReflectionCase {
	const id = randomUUID();
	db.prepare(
		"INSERT INTO reflection_cases (id, case_type, ref_id, detail_json) VALUES (?,?,?,?)",
	).run(id, input.caseType, input.refId ?? null, input.detail !== undefined ? JSON.stringify(input.detail) : null);
	return db.prepare("SELECT * FROM reflection_cases WHERE id = ?").get(id) as unknown as ReflectionCase;
}

export function listReflectionCases(
	db: DatabaseSync,
	input: { caseType?: ReflectionCaseType; days?: number; limit?: number } = {},
): ReflectionCase[] {
	const clauses: string[] = [];
	const params: Array<string | number> = [];
	if (input.caseType) {
		clauses.push("case_type = ?");
		params.push(input.caseType);
	}
	if (input.days) {
		clauses.push("created_at >= ?");
    // 时间边界在 JS 里算:datetime('now',?) 是 SQLite 语法,MySQL 不认;ISO 字符串两边都能比较
		params.push(new Date(Date.now() - input.days * 86400000).toISOString());
	}
	params.push(input.limit ?? 200);
	const rows = db
		.prepare(`SELECT * FROM reflection_cases WHERE ${clauses.length > 0 ? clauses.join(" AND ") : "1 = 1"} ORDER BY created_at DESC LIMIT ?`)
		.all(...params) as Record<string, unknown>[];
	return rows.map(mapRow);
}

export function countReflectionCases(db: DatabaseSync, days: number): Array<{ case_type: string; count: number }> {
	const rows = db
		.prepare(
			`SELECT case_type, COUNT(*) AS count FROM reflection_cases
			 WHERE created_at >= ? GROUP BY case_type`,
		)
		.all(new Date(Date.now() - days * 86400000).toISOString()) as Array<{ case_type: string; count: number }>;
	return rows;
}

function mapRow(row: Record<string, unknown>): ReflectionCase {
	return {
		id: String(row.id),
		caseType: String(row.case_type) as ReflectionCaseType,
		refId: row.ref_id ? String(row.ref_id) : null,
		detailJson: row.detail_json ? String(row.detail_json) : null,
		createdAt: String(row.created_at),
	};
}