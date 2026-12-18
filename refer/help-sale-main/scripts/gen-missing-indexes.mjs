#!/usr/bin/env node
/**
 * 生成"补索引"脚本:解析 backend/db/mysql/schema.sql 里的 KEY / UNIQUE KEY 定义,
 * 与线上库 information_schema.statistics 比对(按列组合,不看索引名),输出缺失索引的 ADD 语句。
 *
 * 与启动自检(backend/db/mysql/worker.ts 的 ensureIndexes)同一套判定口径 —— 自检只报不改,
 * 这个脚本把"要改什么"落成可执行的 DDL,交给有权限的账号执行。
 *
 * 用法:
 *   node scripts/gen-missing-indexes.mjs            # 只打印差异
 *   node scripts/gen-missing-indexes.mjs --write    # 写到 scripts/mysql-add-missing-indexes.sql
 */
import { readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import mysql from "mysql2/promise";
import { parse } from "yaml";

const repoRoot = path.join(path.dirname(fileURLToPath(import.meta.url)), "..");
const write = process.argv.includes("--write");
const cfg = parse(readFileSync(path.join(repoRoot, "platform.config.yaml"), "utf8"));
const secrets = parse(readFileSync(path.join(repoRoot, "platform.secrets.yaml"), "utf8"));
const schema = readFileSync(path.join(repoRoot, "backend/db/mysql/schema.sql"), "utf8");

const conn = await mysql.createConnection({
	host: cfg.mysql.host, port: cfg.mysql.port,
	user: secrets.mysql.user, password: secrets.mysql.password, database: cfg.mysql.database,
});
const q = async (sql, params = []) => (await conn.query(sql, params))[0];
const existing = new Set((await q("SELECT table_name AS t FROM information_schema.tables WHERE table_schema = DATABASE()")).map((r) => String(r.t).toLowerCase()));

const missing = [];
for (const m of schema.matchAll(/CREATE TABLE IF NOT EXISTS\s+`?(\w+)`?\s*\(([\s\S]*?)\n\)\s*ENGINE/gi)) {
	const table = m[1];
	if (!existing.has(table.toLowerCase())) continue;
	const rows = await q("SELECT index_name AS i, column_name AS c, seq_in_index AS s FROM information_schema.statistics WHERE table_schema = DATABASE() AND table_name = ? ORDER BY index_name, seq_in_index", [table]);
	const have = new Set();
	for (const r of rows) {
		if (r.s === 1) have.add(String(r.i));
	}
	const haveSig = new Set();
	const grouped = new Map();
	for (const r of rows) {
		const key = String(r.i);
		if (!grouped.has(key)) grouped.set(key, []);
		grouped.get(key).push(String(r.c).toLowerCase());
	}
	for (const cols of grouped.values()) haveSig.add(cols.join(","));

	for (const rawLine of m[2].split("\n")) {
		const line = rawLine.trim().replace(/,$/, "");
		const named = /^(UNIQUE\s+)?(?:KEY|INDEX)\s+`?(\w+)`?\s*\(([^)]*)\)/i.exec(line);
		const unnamed = /^UNIQUE\s*\(([^)]*)\)/i.exec(line);
		if (!named && !unnamed) continue;
		const unique = Boolean(named?.[1] ?? unnamed);
		const colsRaw = named?.[3] ?? unnamed?.[1];
		const cols = colsRaw.split(",").map((c) => c.trim().replace(/`/g, "").replace(/\s+(ASC|DESC)$/i, "").split(/\s+/)[0].toLowerCase()).filter(Boolean);
		if (cols.length === 0) continue;
		if (cols.join(",") === "id" && !unique) continue; // 主键另算
		if (haveSig.has(cols.join(","))) continue;         // 列组合一致即视为已有
		const name = named?.[2] ?? `uq_${table}_${cols.join("_")}`;
		missing.push({ table, unique, name, cols });
	}
}

const lines = [
	"-- 补索引(保留数据版):由 scripts/gen-missing-indexes.mjs 依据 schema 与线上库差异生成。",
	"-- 生成时间:" + new Date().toISOString(),
	"-- 用法:mysql -h <host> -P <port> -u <admin> -p " + cfg.mysql.database + " < scripts/mysql-add-missing-indexes.sql",
	"-- 说明:纯增量(ADD INDEX/UNIQUE),不改列、不删数据;重复执行会报索引已存在,可忽略。",
	"",
];
for (const x of missing) {
	const cols = x.cols.map((c) => "`" + c + "`").join(", ");
	lines.push(`ALTER TABLE \`${x.table}\` ADD ${x.unique ? "UNIQUE " : ""}INDEX \`${x.name.substring(0, 60)}\` (${cols});`);
}
lines.push("");

console.log("线上库缺失索引:" + missing.length + " 个");
const byTable = new Map();
for (const x of missing) byTable.set(x.table, (byTable.get(x.table) ?? 0) + 1);
for (const [t, n] of [...byTable.entries()].sort()) console.log(`  ${t}: ${n}`);
if (write) {
	const target = path.join(repoRoot, "scripts", "mysql-add-missing-indexes.sql");
	writeFileSync(target, lines.join("\n"), "utf8");
	console.log("\n已写入 " + target + "(" + missing.length + " 条 DDL)");
}
await conn.end();