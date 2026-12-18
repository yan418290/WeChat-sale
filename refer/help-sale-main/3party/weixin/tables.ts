import { randomUUID } from "node:crypto";
import type { DatabaseSync } from "node:sqlite";

/**
 * weixin_users / weixin_messages / weixin_threads 的读写。
 *
 * **ownerId = 登录账号(users.id)**:每个店员绑自己的微信机器人,联系人、消息、会话都按 owner 隔离;
 * auth.enabled=false(不登录)时统一用 "default"。所有读写都必须带 ownerId,
 * 否则会串到别人的微信里去。
 */

export interface WeixinUserRow {
	id: string;
	ownerId: string;
	openid: string;
	nickname: string | null;
	threadId: string | null;
	lastActiveAt: string | null;
	createdAt: string;
}

function mapUser(row: Record<string, unknown>): WeixinUserRow {
	return {
		id: String(row.id),
		ownerId: String(row.owner_id ?? "default"),
		openid: String(row.openid),
		nickname: row.nickname === null || row.nickname === undefined ? null : String(row.nickname),
		threadId: row.thread_id === null || row.thread_id === undefined ? null : String(row.thread_id),
		lastActiveAt: row.last_active_at === null || row.last_active_at === undefined ? null : String(row.last_active_at),
		createdAt: String(row.created_at),
	};
}

export function getWeixinUser(db: DatabaseSync, ownerId: string, openid: string): WeixinUserRow | undefined {
	const row = db.prepare("SELECT * FROM weixin_users WHERE owner_id = ? AND openid = ?").get(ownerId, openid) as Record<string, unknown> | undefined;
	return row ? mapUser(row) : undefined;
}

/** 第一次见到这个微信联系人时建档;已存在则只刷新活跃时间。 */
export function ensureWeixinUser(db: DatabaseSync, ownerId: string, openid: string, nickname?: string): WeixinUserRow {
	const existing = getWeixinUser(db, ownerId, openid);
	if (existing) {
		db.prepare("UPDATE weixin_users SET last_active_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE owner_id = ? AND openid = ?").run(ownerId, openid);
		return { ...existing, lastActiveAt: new Date().toISOString() };
	}
	db.prepare("INSERT INTO weixin_users (id, owner_id, openid, nickname, last_active_at) VALUES (?,?,?,?, strftime('%Y-%m-%dT%H:%M:%fZ','now'))").run(
		randomUUID(),
		ownerId,
		openid,
		nickname ?? null,
	);
	return getWeixinUser(db, ownerId, openid)!;
}

export function setWeixinThread(db: DatabaseSync, ownerId: string, openid: string, threadId: string): void {
	db.prepare("UPDATE weixin_users SET thread_id = ? WHERE owner_id = ? AND openid = ?").run(threadId, ownerId, openid);
}

export function listWeixinUsers(db: DatabaseSync, ownerId: string, limit: number): WeixinUserRow[] {
	const rows = db
		.prepare("SELECT * FROM weixin_users WHERE owner_id = ? ORDER BY COALESCE(last_active_at, created_at) DESC LIMIT ?")
		.all(ownerId, Math.max(1, Math.min(limit, 200))) as Record<string, unknown>[];
	return rows.map(mapUser);
}

export interface WeixinMessageInput {
	ownerId: string;
	openid: string;
	direction: "in" | "out";
	messageId?: string;
	msgType: string;
	content: string;
	threadId?: string;
	runId?: string;
	status: string;
	error?: string;
}

export function recordWeixinMessage(db: DatabaseSync, input: WeixinMessageInput): void {
	db.prepare(
		"INSERT INTO weixin_messages (id, owner_id, openid, direction, message_id, msg_type, content, thread_id, run_id, status, error, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?, strftime('%Y-%m-%dT%H:%M:%fZ','now'))",
	).run(
		randomUUID(),
		input.ownerId,
		input.openid,
		input.direction,
		input.messageId ?? null,
		input.msgType,
		input.content.slice(0, 4000),
		input.threadId ?? null,
		input.runId ?? null,
		input.status,
		input.error ?? null,
	);
}

/** 同一条 iLink 消息只处理一次(重放/重投递时直接跳过);按 owner 判重。 */
export function isMessageRecorded(db: DatabaseSync, ownerId: string, messageId: string): boolean {
	if (!messageId) return false;
	const row = db
		.prepare("SELECT id FROM weixin_messages WHERE owner_id = ? AND direction = 'in' AND message_id = ? LIMIT 1")
		.get(ownerId, messageId) as { id?: string } | undefined;
	return Boolean(row?.id);
}

/** 消息审计:管理员不带 ownerId 时看全部,带则只看某人的。 */
export function listWeixinMessages(db: DatabaseSync, limit: number, ownerId?: string): Array<Record<string, unknown>> {
	const capped = Math.max(1, Math.min(limit, 200));
	if (ownerId) {
		return db
			.prepare("SELECT * FROM weixin_messages WHERE owner_id = ? ORDER BY created_at DESC LIMIT ?")
			.all(ownerId, capped) as Array<Record<string, unknown>>;
	}
	return db.prepare("SELECT * FROM weixin_messages ORDER BY created_at DESC LIMIT ?").all(capped) as Array<Record<string, unknown>>;
}

export interface WeixinThreadRow {
	threadId: string;
	title: string;
	lastActiveAt: string | null;
}

/** 会话目录:一个联系人可以有多个会话(/sessions 列出来、/switch 切过去)。 */
export function upsertWeixinThread(db: DatabaseSync, ownerId: string, openid: string, threadId: string, title?: string): void {
	const existing = db
		.prepare("SELECT id FROM weixin_threads WHERE owner_id = ? AND openid = ? AND thread_id = ?")
		.get(ownerId, openid, threadId) as { id?: string } | undefined;
	if (existing?.id) {
		if (title) db.prepare("UPDATE weixin_threads SET title = ?, last_active_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE owner_id = ? AND openid = ? AND thread_id = ?").run(title, ownerId, openid, threadId);
		else db.prepare("UPDATE weixin_threads SET last_active_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE owner_id = ? AND openid = ? AND thread_id = ?").run(ownerId, openid, threadId);
		return;
	}
	db.prepare("INSERT INTO weixin_threads (id, owner_id, openid, thread_id, title, last_active_at) VALUES (?,?,?,?,?, strftime('%Y-%m-%dT%H:%M:%fZ','now'))").run(
		randomUUID(),
		ownerId,
		openid,
		threadId,
		title ?? null,
	);
}

export function listWeixinThreads(db: DatabaseSync, ownerId: string, openid: string, limit: number): WeixinThreadRow[] {
	const rows = db
		.prepare("SELECT thread_id, title, last_active_at FROM weixin_threads WHERE owner_id = ? AND openid = ? ORDER BY COALESCE(last_active_at, created_at) DESC LIMIT ?")
		.all(ownerId, openid, Math.max(1, Math.min(limit, 50))) as Array<Record<string, unknown>>;
	return rows.map((row) => ({
		threadId: String(row.thread_id),
		title: row.title === null || row.title === undefined ? "" : String(row.title),
		lastActiveAt: row.last_active_at === null || row.last_active_at === undefined ? null : String(row.last_active_at),
	}));
}