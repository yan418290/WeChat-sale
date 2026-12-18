import { randomUUID } from "node:crypto";
import type { DatabaseSync } from "node:sqlite";

/** 产物的账号归属键:'' = 系统全店视角,users.id = 该成员账号的个人视角。 */
export const SYSTEM_ARTIFACT_OWNER = "";

export interface NotificationLogRecord {
	id: string;
	ownerId: string;
	channel: string;
	title: string;
	contentJson: string;
	status: string;
	createdAt: string;
}

export function createNotificationLog(
	db: DatabaseSync,
	input: { channel?: string; title: string; contentJson: string; status?: string; ownerId?: string },
): NotificationLogRecord {
	const id = randomUUID();
	const ownerId = input.ownerId ?? SYSTEM_ARTIFACT_OWNER;
	db.prepare(
		"INSERT INTO notification_logs (id, owner_id, channel, title, content_json, status) VALUES (?,?,?,?,?,?)",
	).run(id, ownerId, input.channel ?? "webhook", input.title, input.contentJson, input.status ?? "sent");
	return mapRow(db.prepare("SELECT * FROM notification_logs WHERE id = ?").get(id) as Record<string, unknown>);
}

/** 只返回该账号名下的通知;不传 ownerId 时是系统全店视角,不会串到其它账号。 */
export function listNotificationLogs(
	db: DatabaseSync,
	limit = 20,
	ownerId: string = SYSTEM_ARTIFACT_OWNER,
): NotificationLogRecord[] {
	const rows = db
		.prepare("SELECT * FROM notification_logs WHERE owner_id = ? ORDER BY created_at DESC LIMIT ?")
		.all(ownerId, limit) as Record<string, unknown>[];
	return rows.map(mapRow);
}

function mapRow(row: Record<string, unknown>): NotificationLogRecord {
	return {
		id: String(row.id),
		ownerId: String(row.owner_id ?? SYSTEM_ARTIFACT_OWNER),
		channel: String(row.channel),
		title: String(row.title),
		contentJson: String(row.content_json),
		status: String(row.status),
		createdAt: String(row.created_at),
	};
}
