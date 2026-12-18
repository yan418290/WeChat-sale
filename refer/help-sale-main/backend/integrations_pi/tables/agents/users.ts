/**
 * 登录账号(users):用户名 → 角色,密码只存 scrypt 摘要。
 *
 * sales_id 把登录账号绑到销售台账(sales.id):member 账号据此只看到自己的数据;
 * admin 账号留空即可看全部。
 */
import { randomUUID, randomBytes, scryptSync, timingSafeEqual } from "node:crypto";
import type { DatabaseSync } from "node:sqlite";

export type UserRole = "admin" | "member";

export interface UserRecord {
	id: string;
	username: string;
	role: UserRole;
	/** 绑定的销售 id(sales.id);为空表示没有销售身份,只看得到自己的会话 */
	salesId: string | null;
	enabled: boolean;
	createdAt: string;
	updatedAt: string;
}

const SCRYPT_KEYLEN = 32;

/** 生成密码摘要:scrypt$<salt 十六进制>$<摘要十六进制>,salt 每个账号独立。 */
export function hashPassword(password: string): string {
	const salt = randomBytes(16);
	const derived = scryptSync(String(password), salt, SCRYPT_KEYLEN);
	return `scrypt$${salt.toString("hex")}$${derived.toString("hex")}`;
}

/** 校验密码:用 timingSafeEqual 比摘要,格式不合法一律当失败。 */
export function verifyPassword(password: string, stored: string): boolean {
	// scrypt $ salt $ expected_hash
	const parts = String(stored ?? "").split("$");
	if (parts.length !== 3 || parts[0] !== "scrypt") return false;
	const salt = Buffer.from(parts[1], "hex");
	const expected = Buffer.from(parts[2], "hex");
	if (salt.length === 0 || expected.length !== SCRYPT_KEYLEN) return false;
	const derived = scryptSync(String(password), salt, SCRYPT_KEYLEN);
	return timingSafeEqual(derived, expected);
}

function toRecord(row: Record<string, unknown>): UserRecord {
	return {
		id: String(row.id),
		username: String(row.username),
		role: String(row.role) === "admin" ? "admin" : "member",
		salesId: row.sales_id === null || row.sales_id === undefined || row.sales_id === "" ? null : String(row.sales_id),
		enabled: Number(row.enabled ?? 0) !== 0,
		createdAt: row.created_at ? String(row.created_at) : "",
		updatedAt: row.updated_at ? String(row.updated_at) : "",
	};
}

export function listUsers(db: DatabaseSync): UserRecord[] {
	const rows = db.prepare("SELECT * FROM users ORDER BY username").all() as Array<Record<string, unknown>>;
	return rows.map(toRecord);
}

export function getUserById(db: DatabaseSync, id: string): UserRecord | undefined {
	const row = db.prepare("SELECT * FROM users WHERE id = ?").get(id) as Record<string, unknown> | undefined;
	return row ? toRecord(row) : undefined;
}

export function getUserByUsername(db: DatabaseSync, username: string): (UserRecord & { passwordHash: string }) | undefined {
	const row = db.prepare("SELECT * FROM users WHERE username = ?").get(username) as Record<string, unknown> | undefined;
	if (!row) return undefined;
	return { ...toRecord(row), passwordHash: String(row.password_hash ?? "") };
}

export function createUser(db: DatabaseSync, input: { username: string; password: string; role: UserRole; salesId?: string | null }): UserRecord {
	const id = randomUUID();
	db.prepare(
		`INSERT INTO users (id, username, password_hash, role, sales_id, enabled, created_at, updated_at)
		 VALUES (?,?,?,?,?,1,strftime('%Y-%m-%dT%H:%M:%fZ','now'),strftime('%Y-%m-%dT%H:%M:%fZ','now'))`,
	).run(id, input.username, hashPassword(input.password), input.role, input.salesId ?? null);
	return getUserById(db, id)!;
}

export function updateUser(db: DatabaseSync, id: string, patch: { password?: string; role?: UserRole; enabled?: boolean; salesId?: string | null }): boolean {
	const current = getUserById(db, id);
	if (!current) return false;
	db.prepare(
		`UPDATE users SET password_hash = ?, role = ?, enabled = ?, sales_id = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now')
		 WHERE id = ?`,
	).run(
		patch.password ? hashPassword(patch.password) : getUserByUsername(db, current.username)!.passwordHash,
		patch.role ?? current.role,
		(patch.enabled ?? current.enabled) ? 1 : 0,
		// salesId 显式传时改;未传保持原值(注意 null 是"清空绑定",undefined 才是"不动")
		patch.salesId === undefined ? current.salesId : patch.salesId,
		id,
	);
	return true;
}

export function deleteUser(db: DatabaseSync, id: string): boolean {
	return db.prepare("DELETE FROM users WHERE id = ?").run(id).changes > 0;
}

export function countAdmins(db: DatabaseSync): number {
	const row = db.prepare("SELECT COUNT(*) AS n FROM users WHERE role = 'admin' AND enabled = 1").get() as { n: number };
	return Number(row?.n ?? 0);
}