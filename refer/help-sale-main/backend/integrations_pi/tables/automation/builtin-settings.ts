import { randomUUID } from "node:crypto";
import type { DatabaseSync } from "node:sqlite";

export interface BuiltinJobSetting {
	id: string;
	jobKey: string;
	enabled: boolean;
	updatedAt: string;
}

/** 内置任务开关:无记录 = 默认启用;有记录则按记录启停。 */
export function getBuiltinJobEnabled(db: DatabaseSync, jobKey: string): boolean {
	const row = db
		.prepare("SELECT enabled FROM builtin_job_settings WHERE job_key = ?")
		.get(jobKey) as { enabled: number } | undefined;
	return row ? Number(row.enabled) === 1 : true;
}

export function setBuiltinJobEnabled(db: DatabaseSync, jobKey: string, enabled: boolean): BuiltinJobSetting {
	const existing = db
		.prepare("SELECT id FROM builtin_job_settings WHERE job_key = ?")
		.get(jobKey) as { id: string } | undefined;
	if (existing) {
		db.prepare("UPDATE builtin_job_settings SET enabled = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id = ?").run(enabled ? 1 : 0, existing.id);
	} else {
		db.prepare("INSERT INTO builtin_job_settings (id, job_key, enabled) VALUES (?,?,?)").run(randomUUID(), jobKey, enabled ? 1 : 0);
	}
	const row = db
		.prepare("SELECT * FROM builtin_job_settings WHERE job_key = ?")
		.get(jobKey) as Record<string, unknown>;
	return {
		id: String(row.id),
		jobKey: String(row.job_key),
		enabled: Number(row.enabled) === 1,
		updatedAt: String(row.updated_at),
	};
}