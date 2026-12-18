#!/usr/bin/env node
/**
 * 把多租户 schema 改写成单店 schema(私有化部署用)。
 *
 * 用法:
 *   node scripts/gen-single-tenant-schema.mjs            # 试运行:只报告会改什么
 *   node scripts/gen-single-tenant-schema.mjs --write    # 真的改写(原文件备份为 *.multi-tenant.bak)
 *
 * 改写规则(纯机械,可重复执行):
 *   1) 删掉这些表:tenants / tenant_secrets / tenant_config / platform_admins
 *   2) 删掉所有 tenant_id 列(含 SQLite 的 REFERENCES tenants(id) 外键片段)
 *   3) 主键还原:(tenant_id, id) → (id);(tenant_id, capability_name) → (capability_name)
 *   4) 唯一键/索引去掉 tenant_id 前缀;索引名里的 tenant_ 去掉(纯命名清理)
 *   5) 空掉的索引定义整行删除
 */
import { readFileSync, writeFileSync, copyFileSync, existsSync } from "node:fs";
import path from "node:path";

const DROP_TABLES = new Set(["tenants", "tenant_secrets", "tenant_config", "platform_admins"]);
const files = ["backend/db/schema.sql", "backend/db/mysql/schema.sql"];
const write = process.argv.includes("--write");
const outDirArg = process.argv.indexOf("--out");
const outDir = outDirArg > 0 ? process.argv[outDirArg + 1] : null;

/** 按 "CREATE TABLE IF NOT EXISTS x (" 到匹配的结束行切块。 */
function splitTables(sql) {
	const blocks = [];
	const re = /CREATE TABLE IF NOT EXISTS\s+`?([A-Za-z_][A-Za-z0-9_]*)`?\s*\(/gi;
	let m;
	while ((m = re.exec(sql))) {
		const name = m[1];
		const start = m.index;
		const endMarker = sql.indexOf("\n)", m.index);
		const end = endMarker < 0 ? sql.length : sql.indexOf(";", endMarker) + 1;
		blocks.push({ name, start, end, text: sql.slice(start, end) });
	}
	return blocks;
}

/** FTS5 虚拟表与触发器也带 tenant_id:统一去掉(内容列与触发器里的 new.tenant_id / old.tenant_id)。 */
function rewriteVirtualAndTriggers(sql) {
	let out = sql;
	out = out.replace(/^\s*tenant_id\s+UNINDEXED\s*,?\s*$/gim, "");
	out = out.replace(/\b(new|old)\.tenant_id\s*,?/gi, (m) => (m.trim().endsWith(",") && !m.trim().startsWith("(") ? "" : ""));
	out = out.replace(/tenant_id\s*,\s*(?=[a-z_])/gi, "");
	return out;
}
/** MySQL 的 INDEX/UNIQUE KEY 行与 SQLite 的索引语句都要处理列组合。 */
function rewriteColsInParens(text, transform) {
	return text.replace(/\(([^()]*)\)/g, (whole, inner) => {
		const cols = inner.split(",").map((c) => c.trim());
		if (!cols.some((c) => c.replace(/`/g, "").split(/\s+/)[0].toLowerCase() === "tenant_id")) return whole;
		const kept = cols.filter((c) => c.replace(/`/g, "").split(/\s+/)[0].toLowerCase() !== "tenant_id");
		if (kept.length === 0) return "";
		return "(" + transform(kept) + ")";
	});
}

function rewriteTable(block) {
	let text = block.text;
	const notes = { cols: 0, keys: 0, droppedKeys: 0 };

	// 2) 删 tenant_id 列(整行),并清掉 SQLite 外键片段
	text = text
		.split("\n")
		.filter((line) => {
			const isCol = /^\s*`?tenant_id`?\s+/i.test(line);
			if (isCol) notes.cols++;
			return !isCol;
		})
		.map((line) => line.replace(/REFERENCES\s+tenants\s*\([^)]*\)\s*(ON\s+DELETE\s+CASCADE)?/gi, "").replace(/,\s*$/, (m) => (line.trim().endsWith(",") ? "," : m)))
		.join("\n");

	// 3) 主键
	text = text.replace(/PRIMARY\s+KEY\s*\(\s*`?tenant_id`?\s*,\s*`?([A-Za-z_][A-Za-z0-9_]*)`?\s*\)/gi, (_m, col) => { notes.keys++; return `PRIMARY KEY (\`${col}\`)`; });

	// 4) 唯一键/索引:去掉 tenant_id 前缀 + 名字里的 tenant_
	text = text
		.split("\n")
		.map((line) => {
			if (!/^\s*(UNIQUE\s+)?(KEY|INDEX)\b/i.test(line) && !/^\s*UNIQUE\s*\(/i.test(line) && !/CREATE\s+(UNIQUE\s+)?INDEX/i.test(line)) return line;
			if (!/tenant_id/i.test(line) && !/tenant_/i.test(line)) return line;
			const before = line;
			let next = rewriteColsInParens(line, (cols) => cols.join(", "));
			if (next === "") { notes.droppedKeys++; return null; }
			next = next.replace(/uq_([a-z0-9_]*?)tenant_/gi, "uq_$1").replace(/idx_([a-z0-9_]*?)tenant_/gi, "idx_$1").replace(/_tenant\b/gi, "").replace(/tenant_/gi, "");
			if (next !== before) notes.keys++;
			return next;
		})
		.filter((line) => line !== null)
		.join("\n");
	return { text, notes };
}

function convert(sql) {
	const blocks = splitTables(sql);
	let out = sql;
	const dropped = [];
	const summary = { cols: 0, keys: 0, droppedKeys: 0 };
	for (const block of blocks) {
		if (DROP_TABLES.has(block.name)) {
			dropped.push(block.name);
			out = out.split(block.text).join("");
			continue;
		}
		const { text, notes } = rewriteTable(block);
		out = out.split(block.text).join(text);
		summary.cols += notes.cols;
		summary.keys += notes.keys;
		summary.droppedKeys += notes.droppedKeys;
	}
	// 表外的索引语句(SQLite 的 CREATE INDEX ... ON t (tenant_id, ...))
	out = out
		.split("\n")
		.map((line) => (line.includes("tenant_id") && /CREATE\s+(UNIQUE\s+)?INDEX/i.test(line) ? rewriteColsInParens(line, (cols) => cols.join(", ")).replace(/tenant_/gi, "") : line))
		.filter((line) => line.trim() !== "")
		.join("\n");
	return { out, dropped, summary };
}

for (const file of files) {
	if (!existsSync(file)) continue;
	const sql = readFileSync(file, "utf8");
	const converted = convert(sql);
	const out = rewriteVirtualAndTriggers(converted.out);
	const dropped = converted.dropped;
	const summary = converted.summary;
	const before = sql.split("\n").length;
	const after = out.split("\n").length;
	console.log(`${file}: 行数 ${before} → ${after};删表 ${dropped.join("/") || "(无)"};删列 ${summary.cols};改键 ${summary.keys};删空索引 ${summary.droppedKeys}`);
	if (outDir) {
		// 两个 schema 同名,输出时按方言区分,避免互相覆盖
		const target = path.join(outDir, file.includes("mysql") ? "mysql-schema.sql" : "sqlite-schema.sql");
		writeFileSync(target, out, "utf8");
		console.log(`  已写入 ${target}`);
	} else if (write) {
		copyFileSync(file, file + ".multi-tenant.bak");
		writeFileSync(file, out, "utf8");
		console.log(`  已写入(原文件备份为 ${file}.multi-tenant.bak)`);
	}
}
if (!write) console.log("(试运行:加 --write 才会真正改写)");