import { randomUUID } from "node:crypto";
import type { DatabaseSync } from "node:sqlite";

export interface AgentThreadRecord {
	id: string;
	/** 归属的登录账号(users.id);为空表示历史数据(未归属) */
	ownerId: string | null;
	title: string;
	createdAt: string;
	updatedAt: string;
}

export interface AgentThreadMessageRecord {
	id: string;
	threadId: string;
	seq: number;
	role: "user" | "assistant" | "toolResult";
	contentJson: string;
	content: unknown[];
	createdAt: string;
}

export function createThread(db: DatabaseSync, title = "", ownerId?: string | null): AgentThreadRecord {
	const id = randomUUID();
	db.prepare("INSERT INTO agent_threads (id, owner_id, title) VALUES (?,?,?)").run(id, ownerId ?? null, title);
	return getThread(db, id)!;
}

export function getThread(db: DatabaseSync, id: string): AgentThreadRecord | undefined {
	const row = db.prepare("SELECT * FROM agent_threads WHERE id = ?").get(id) as Record<string, unknown> | undefined;
	return row ? mapThread(row) : undefined;
}

/**
 * 会话可见范围的显式表达。
 *
 * 旧签名是 `ownerId?: string | null`,把 undefined 解释成「看全部 / 清全部」。这个默认值很危险:
 * 共享库里只要调用方拿到一个没有 ownerId 的登录态(登录态残缺、 denySales),
 * 就会静默退化成管理员,导致越权读出或删光全库会话。
 * 改成可辨识联合后,「全部」必须显式写 `{ all: true }`,漏传在编译期就报错,
 * 「谁都看不到」由路由层返回 undefined 表达,不会再被误当成「全部」。
 */
export type ThreadVisibility = { all: true } | { all: false; ownerId: string };

/** 会话列表:显式传可见范围;无归属的历史会话不归任何人,只有管理员看得到。 */
export function listThreads(db: DatabaseSync, limit: number, visibility: ThreadVisibility): AgentThreadRecord[] {
	const capped = Math.min(limit, 100);
	if (visibility.all) {
		const rows = db.prepare("SELECT * FROM agent_threads ORDER BY updated_at DESC LIMIT ?").all(capped) as Record<string, unknown>[];
		return rows.map(mapThread);
	}
	const rows = db.prepare("SELECT * FROM agent_threads WHERE owner_id = ? ORDER BY updated_at DESC LIMIT ?").all(visibility.ownerId, capped) as Record<string, unknown>[];
	return rows.map(mapThread);
}

export function setThreadTitle(db: DatabaseSync, id: string, title: string): void {
	db.prepare("UPDATE agent_threads SET title = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id = ?").run(title, id);
}

export function appendThreadMessage(
	db: DatabaseSync,
	threadId: string,
	role: AgentThreadMessageRecord["role"],
	content: unknown[],
): AgentThreadMessageRecord {
	const id = randomUUID();
	const seqRow = db.prepare("SELECT COALESCE(MAX(seq),0) AS m FROM agent_thread_messages WHERE thread_id = ?").get(threadId) as { m: number };
	const seq = seqRow.m + 1;
	db.prepare("INSERT INTO agent_thread_messages (id, thread_id, seq, role, content_json) VALUES (?,?,?,?,?)").run(
		id,
		threadId,
		seq,
		role,
		JSON.stringify(content),
	);
	db.prepare("UPDATE agent_threads SET updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id = ?").run(threadId);
	return getThreadMessage(db, id)!;
}

export function getThreadMessage(db: DatabaseSync, id: string): AgentThreadMessageRecord | undefined {
	const row = db.prepare("SELECT * FROM agent_thread_messages WHERE id = ?").get(id) as Record<string, unknown> | undefined;
	return row ? mapMessage(row) : undefined;
}

export function listThreadMessages(db: DatabaseSync, threadId: string): AgentThreadMessageRecord[] {
	const rows = db
		.prepare("SELECT * FROM agent_thread_messages WHERE thread_id = ? ORDER BY seq ASC")
		.all(threadId) as Record<string, unknown>[];
	return rows.map(mapMessage);
}

function mapThread(row: Record<string, unknown>): AgentThreadRecord {
	return {
		id: String(row.id),
		ownerId: row.owner_id === null || row.owner_id === undefined || row.owner_id === "" ? null : String(row.owner_id),
		title: String(row.title ?? ""),
		createdAt: String(row.created_at),
		updatedAt: String(row.updated_at),
	};
}

function mapMessage(row: Record<string, unknown>): AgentThreadMessageRecord {
	const contentJson = String(row.content_json ?? "[]");
	let content: unknown[] = [];
	try {
		content = JSON.parse(contentJson);
	} catch {
		content = [];
	}
	return {
		id: String(row.id),
		threadId: String(row.thread_id),
		seq: Number(row.seq),
		role: String(row.role) as AgentThreadMessageRecord["role"],
		contentJson,
		content,
		createdAt: String(row.created_at),
	};
}

/** 清空会话:先删消息,再删线程,返回删除线程数。可见范围必须显式传入(见 ThreadVisibility)。 */
export function deleteAllThreads(db: DatabaseSync, visibility: ThreadVisibility): number {
	const rows = (visibility.all
		? db.prepare("SELECT id FROM agent_threads").all()
		: db.prepare("SELECT id FROM agent_threads WHERE owner_id = ?").all(visibility.ownerId)) as unknown as Array<{ id: string }>;
	for (const row of rows) {
		db.prepare("DELETE FROM agent_thread_messages WHERE thread_id = ?").run(row.id);
	}
	const result = visibility.all
		? db.prepare("DELETE FROM agent_threads").run()
		: db.prepare("DELETE FROM agent_threads WHERE owner_id = ?").run(visibility.ownerId);
	return Number(result.changes ?? 0);
}

/** 删除单个线程(先删消息,再删线程);不存在返回 false。 */
export function deleteThread(db: DatabaseSync, id: string): boolean {
	const row = db.prepare("SELECT id FROM agent_threads WHERE id = ?").get(id);
	if (!row) return false;
	db.prepare("DELETE FROM agent_thread_messages WHERE thread_id = ?").run(id);
	db.prepare("DELETE FROM agent_threads WHERE id = ?").run(id);
	return true;
}