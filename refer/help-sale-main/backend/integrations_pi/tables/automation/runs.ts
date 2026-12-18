import { randomUUID } from "node:crypto";
import type { DatabaseSync } from "node:sqlite";

export type AutomationJobType = "morning_digest" | "weekly_report" | "silent_wakeup" | "reflection" | (string & {});

export interface AutomationRun {
	id: string;
	jobType: AutomationJobType;
	runDate: string;
	status: "running" | "success" | "error" | "skipped";
	summary: string | null;
	detailJson: string | null;
	createdAt: string;
}

export interface AutomationRunInput {
	jobType: AutomationJobType;
	runDate: string;
	status: AutomationRun["status"];
	summary?: string;
	detail?: unknown;
}

export function recordAutomationRun(db: DatabaseSync, input: AutomationRunInput): AutomationRun {
	const id = randomUUID();
	db.prepare(
		"INSERT INTO automation_runs (id, job_type, run_date, status, summary, detail_json) VALUES (?,?,?,?,?,?)",
	).run(id, input.jobType, input.runDate, input.status, input.summary ?? null, input.detail !== undefined ? JSON.stringify(input.detail) : null);
	return getAutomationRun(db, id)!;
}

export function getAutomationRun(db: DatabaseSync, id: string): AutomationRun | undefined {
	const row = db.prepare("SELECT * FROM automation_runs WHERE id = ?").get(id) as Record<string, unknown> | undefined;
	return row ? mapRow(row) : undefined;
}

/** 当天该任务是否已执行(用于幂等:同一天不重复跑)。 */
export function hasAutomationRunOn(db: DatabaseSync, jobType: string, runDate: string): boolean {
	const row = db
		.prepare("SELECT id FROM automation_runs WHERE job_type = ? AND run_date = ? LIMIT 1")
		.get(jobType, runDate);
	return Boolean(row);
}

export function listAutomationRuns(db: DatabaseSync, limit = 50): AutomationRun[] {
	const rows = db
		.prepare("SELECT * FROM automation_runs ORDER BY created_at DESC LIMIT ?")
		.all(limit) as Record<string, unknown>[];
	return rows.map(mapRow);
}

function mapRow(row: Record<string, unknown>): AutomationRun {
	return {
		id: String(row.id),
		jobType: String(row.job_type) as AutomationJobType,
		runDate: String(row.run_date),
		status: String(row.status) as AutomationRun["status"],
		summary: row.summary ? String(row.summary) : null,
		detailJson: row.detail_json ? String(row.detail_json) : null,
		createdAt: String(row.created_at),
	};
}
/** 更新执行状态(agent 类任务先记 running,完成后回填 success/error);可选写入结构化结果 detail_json。 */
export function updateAutomationRunStatus(db: DatabaseSync, runId: string, status: AutomationRun["status"], summary?: string, detail?: unknown): void {
	if (detail !== undefined) {
		db.prepare("UPDATE automation_runs SET status = ?, summary = ?, detail_json = ? WHERE id = ?").run(status, summary ?? null, JSON.stringify(detail), runId);
	} else {
		db.prepare("UPDATE automation_runs SET status = ?, summary = ? WHERE id = ?").run(status, summary ?? null, runId);
	}
}
