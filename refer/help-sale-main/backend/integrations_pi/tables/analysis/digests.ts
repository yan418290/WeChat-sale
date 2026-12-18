import { randomUUID } from "node:crypto";
import type { DatabaseSync } from "node:sqlite";

/** 产物的账号归属键:'' = 系统全店视角,users.id = 该成员账号的个人视角。 */
export const SYSTEM_ARTIFACT_OWNER = "";

export interface DigestRecord {
	id: string;
	ownerId: string;
	digestDate: string;
	title: string;
	content: string;
	statsJson: string;
	createdAt: string;
}

export function createDigest(
	db: DatabaseSync,
	input: { digestDate: string; title: string; content: string; statsJson: string; ownerId?: string },
): DigestRecord {
	const id = randomUUID();
	const ownerId = input.ownerId ?? SYSTEM_ARTIFACT_OWNER;
	db.prepare(
		"INSERT INTO digests (id, owner_id, digest_date, title, content, stats_json) VALUES (?,?,?,?,?,?)",
	).run(id, ownerId, input.digestDate, input.title, input.content, input.statsJson);
	return mapRow(db.prepare("SELECT * FROM digests WHERE id = ?").get(id) as Record<string, unknown>);
}

/** 同一天不同账号各有一份,唯一键是 (owner_id, digest_date)。 */
export function getDigestByDate(
	db: DatabaseSync,
	digestDate: string,
	ownerId: string = SYSTEM_ARTIFACT_OWNER,
): DigestRecord | undefined {
	const row = db
		.prepare("SELECT * FROM digests WHERE owner_id = ? AND digest_date = ?")
		.get(ownerId, digestDate) as Record<string, unknown> | undefined;
	return row ? mapRow(row) : undefined;
}

/** 只返回该账号名下的产物;不传 ownerId 时是系统全店视角,不会串到其它账号。 */
export function listDigests(
	db: DatabaseSync,
	limit = 10,
	ownerId: string = SYSTEM_ARTIFACT_OWNER,
): DigestRecord[] {
	const rows = db
		.prepare("SELECT * FROM digests WHERE owner_id = ? ORDER BY digest_date DESC LIMIT ?")
		.all(ownerId, limit) as Record<string, unknown>[];
	return rows.map(mapRow);
}

function mapRow(row: Record<string, unknown>): DigestRecord {
	return {
		id: String(row.id),
		ownerId: String(row.owner_id ?? SYSTEM_ARTIFACT_OWNER),
		digestDate: String(row.digest_date),
		title: String(row.title),
		content: String(row.content),
		statsJson: String(row.stats_json),
		createdAt: String(row.created_at),
	};
}
