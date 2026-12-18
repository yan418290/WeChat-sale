import path from "node:path";
import { fileURLToPath } from "node:url";
import { config } from "../../backend/env.js";
import { appendSqlAudit, guardSql, sanitizeRows, type SqlGuardResult } from "../../backend/services/sql-policy.js";
import { forceInjectScope, denyScope } from "../../backend/services/data-scope-sql.js";
import type { DataScope } from "../../backend/services/routes/helpers.js";
import { runSqliteStatement } from "../../backend/db/sqlite-query.js";

/**
 * 业务库查询/写入工具。安全策略全在 backend/services/sql-policy.ts:
 * 默认只读、写操作双确认、DDL/权限/运维语句黑名单、危险函数、多语句、PRAGMA 白名单、
 * WITH 主语句判定、恒真条件、OR/UNION/SHOW/敏感表收紧、读语句自动补 LIMIT。
 * 这里只负责:执行、结果截断、审计、超时。
 */

interface ToolContext { db: unknown; scope: DataScope; }

const repoRoot = path.join(path.dirname(fileURLToPath(import.meta.url)), "..", "..");
const resolveDbPath = (p: string) => (path.isAbsolute(p) ? p : path.join(repoRoot, p));
const AUDIT_DIR = path.join(repoRoot, "data");
const TEXT_LIMIT = 8000;

/** MySQL 服务端超时:客户端超时之外再加一层优化器提示(只对 SELECT 生效) */
const withHint = (text: string): string => {
	const m = /^(\s*select\s+)/i.exec(text);
	if (!m) return text;
	return m[1] + "/*+ MAX_EXECUTION_TIME(" + Math.max(1000, Math.trunc(config.sqlTimeoutMs)) + ") */ " + text.slice(m[0].length);
};

function reply(text: string, details?: Record<string, unknown>) {
	return { content: [{ type: "text" as const, text }], details: details ?? null };
}

async function runMysql(guard: SqlGuardResult): Promise<{ rows?: unknown[]; changes?: number }> {
	// 读语句优先走只读账号(只有 SELECT 权限):策略层之外的第二道边界
	if (guard.mode === "read" || guard.mode === "blocked") {
		const { readOnlySqlBridge } = await import("../../backend/db/mysql/read-only.js");
		const ro = readOnlySqlBridge();
		if (ro) {
			const roStmt = ro.prepare(guard.mode === "read" && /^\s*select\b/i.test(guard.sql) ? withHint(guard.sql) : guard.sql);
			return { rows: roStmt.all(...guard.values) };
		}
	}
	const { createSyncMysqlDb } = await import("../../backend/db/mysql/client.js");
	const db = createSyncMysqlDb();
	try {
		const stmt = db.prepare(guard.mode === "read" && /^\s*select\b/i.test(guard.sql) ? withHint(guard.sql) : guard.sql);
		if (guard.mode === "write") return { changes: stmt.run(...guard.values).changes };
		return { rows: stmt.all(...guard.values) };
	} finally {
		db.close();
	}
}

async function runLocal(guard: SqlGuardResult): Promise<{ rows?: unknown[]; changes?: number }> {
	return runSqliteStatement({
		dbPath: resolveDbPath(config.businessDbPath),
		sql: guard.sql,
		values: guard.values,
		stmtKind: guard.mode === "write" ? "run" : "all",
		timeoutMs: config.sqlTimeoutMs,
	});
}

export async function execute(ctx: ToolContext, params: any) {
	const sql = String(params?.sql ?? "").trim();
	if (!sql) return reply("请提供 sql 语句。");
	const readOnly = params?.readOnly !== false;
	const confirmWrite = params?.confirmWrite === true;
	const guard = guardSql(sql, Array.isArray(params?.values) ? (params.values as unknown[]) : [], {
		readOnly,
		confirmWrite,
		extraBlockedKeywords: config.sqlExtraBlockedKeywords,
		maxRows: config.sqlMaxRows,
		dialect: config.dataMode === "mysql" ? "mysql" : "sqlite",
	});
	if (!guard.allowed) {
		appendSqlAudit(AUDIT_DIR, { sql, mode: "blocked", readOnly, confirmWrite, ok: false, error: guard.reason, reason: guard.reason });
		return reply(`[拦截] ${guard.reason}`, { decision: guard, blocked: true });
	}
	// mode 只有 read / write 两种能走到这里;写操作内部用 stmt.run
	const mode: "read" | "write" = guard.mode === "read" ? "read" : "write";
	// 权限边界:在语句守卫之后、真正执行之前强制注入当前账号的归属条件。
	// 必须在 guardSql 之后注入 —— 归属谓词里的 EXISTS 若先注入会被"禁子查询"规则拦掉。
	const scope = ctx.scope ?? denyScope();
	const scoped = forceInjectScope(guard, scope);
	if (!scoped.ok) {
		appendSqlAudit(AUDIT_DIR, { sql, mode: "blocked", readOnly, confirmWrite, ok: false, error: scoped.reason, reason: scoped.reason });
		return reply(`[拦截] ${scoped.reason}`, { decision: guard, blocked: true, scopeTables: scoped.tables });
	}
	const guardForRun: SqlGuardResult = { ...guard, mode, allowed: true, sql: scoped.sql, values: scoped.values };
	try {
		const result = config.dataMode === "mysql" ? await runMysql(guardForRun) : await runLocal(guardForRun);
		if (mode === "write") {
			appendSqlAudit(AUDIT_DIR, { sql: scoped.sql, mode, readOnly, confirmWrite, ok: true, rows: result.changes ?? 0 });
			return reply(`[已写] 执行完成,影响 ${result.changes ?? 0} 行`, { decision: guard, affectedRows: result.changes ?? 0 });
		}
		// 结果层第二道防线:敏感列不出(策略层管能不能执行,这里管返回了什么)
		const sanitized = sanitizeRows(result.rows ?? []);
		const rows = sanitized.rows;
		const truncated = rows.length > guard.maxRows;
		const kept = truncated ? rows.slice(0, guard.maxRows) : rows;
		appendSqlAudit(AUDIT_DIR, { sql: scoped.sql, mode, readOnly, confirmWrite, ok: true, rows: rows.length, strippedColumns: sanitized.strippedColumns });
		const note = truncated ? `\n(结果共 ${rows.length} 行,已按 tools.sql.maxRows=${guard.maxRows} 截断)` : "";
		const warnings: string[] = [];
		if (sanitized.strippedColumns.length > 0) warnings.push(`已剔除敏感列:${sanitized.strippedColumns.join(", ")}`);
		const warnNote = warnings.length > 0 ? `\n(注意:${warnings.join(";")})` : "";
		return reply(`[只读] 共 ${rows.length} 行${note}${warnNote}\n${JSON.stringify(kept).slice(0, TEXT_LIMIT)}`, {
			decision: guard,
			rows: kept,
			rowCount: rows.length,
			truncated,
			strippedColumns: sanitized.strippedColumns,
		});
	} catch (error) {
		const message = error instanceof Error ? error.message : String(error);
		appendSqlAudit(AUDIT_DIR, { sql: scoped.sql, mode, readOnly, confirmWrite, ok: false, error: message });
		return reply(`sql 执行失败:${message}`, { decision: guard, failed: true });
	}
}
