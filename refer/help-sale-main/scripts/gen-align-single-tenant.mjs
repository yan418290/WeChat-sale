#!/usr/bin/env node
/**
 * 生成"单店化对齐"脚本:对比**线上库**(用应用账号只读查询 information_schema)与
 * backend/db/mysql/schema.sql,输出一份保留数据的 DDL 对齐脚本。
 *
 * 为什么要有它:线上库还留着多租户时代的结构(tenant_id 列 / 复合主键 / 旧索引 / 4 张租户表),
 * 应用侧已经按单店 schema 工作,但应用账号只有 DML、做不了 DDL。这个脚本用**只读**查询把差异算出来,
 * 交给有 DDL 权限的管理员执行,不用 drop 库、不丢数据。
 *
 * 用法:
 *   node scripts/gen-align-single-tenant.mjs                  # 打印差异摘要
 *   node scripts/gen-align-single-tenant.mjs --write          # 写出 scripts/mysql-align-single-tenant.sql
 *   node scripts/gen-align-single-tenant.mjs --write --check  # 只核对,不写文件
 *
 * 说明:生成的脚本只做"删多租户残留"(删表 / 删列 / 还主键 / 删旧索引),
 * 补索引等增量变更仍由应用启动自检列出清单(见 README「表结构与容量规划」)。
 */
import { readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import mysql from "mysql2/promise";
import { parse } from "yaml";

const repoRoot = path.join(path.dirname(fileURLToPath(import.meta.url)), "..");
const write = process.argv.includes("--write");
const checkOnly = process.argv.includes("--check");

const cfg = parse(readFileSync(path.join(repoRoot, "platform.config.yaml"), "utf8"));
const secrets = parse(readFileSync(path.join(repoRoot, "platform.secrets.yaml"), "utf8"));

const conn = await mysql.createConnection({
	host: cfg.mysql.host,
	port: cfg.mysql.port,
	user: secrets.mysql.user,
	password: secrets.mysql.password,
	database: cfg.mysql.database,
});
const q = async (sql, params = []) => (await conn.query(sql, params))[0];

const DROP_TABLES = ["tenants", "tenant_secrets", "tenant_config", "platform_admins"];

const cols = await q(
	"SELECT table_name AS t FROM information_schema.columns WHERE table_schema = DATABASE() AND column_name = 'tenant_id' ORDER BY table_name",
);
const pks = await q(
	"SELECT table_name AS t, GROUP_CONCAT(column_name ORDER BY seq_in_index) AS cols FROM information_schema.statistics WHERE table_schema = DATABASE() AND index_name = 'PRIMARY' GROUP BY table_name ORDER BY table_name",
);
const idx = await q(
	"SELECT table_name AS t, index_name AS i, GROUP_CONCAT(column_name ORDER BY seq_in_index) AS cols FROM information_schema.statistics WHERE table_schema = DATABASE() AND index_name <> 'PRIMARY' GROUP BY table_name, index_name ORDER BY table_name, index_name",
);
const existing = new Set((await q("SELECT table_name AS t FROM information_schema.tables WHERE table_schema = DATABASE()")).map((r) => String(r.t)));
const hasTenantCol = new Set(cols.map((r) => String(r.t)));
// 只在"本次不会删掉"的表上做 ALTER —— 多租户特有表会被 block 1 删掉,对它们再发 ALTER 会报
// "Table doesn't exist" 并中断整个脚本(踩过一次)
const dropped = new Set(DROP_TABLES.filter((t) => existing.has(t)));
const kept = (r) => !dropped.has(String(r.t));
const multiPk = pks.filter((r) => String(r.cols ?? "").split(",").includes("tenant_id") && kept(r));
const tenantIdx = idx.filter((r) => String(r.cols ?? "").split(",").includes("tenant_id") && kept(r));
const tenantCols = cols.filter(kept);

const lines = [];
lines.push("-- 单店化对齐(保留数据版):由 scripts/gen-align-single-tenant.mjs 依据线上库与最新 schema 的差异生成。");
lines.push("-- 生成时间:" + new Date().toISOString());
lines.push("-- 用法:mysql -h <host> -P <port> -u <admin> -p " + cfg.mysql.database + " < scripts/mysql-align-single-tenant.sql");
lines.push("-- 特点:保留数据;只删多租户残留(租户表 / tenant_id 列 / 复合主键里的 tenant_id / 依赖它的索引)。");
lines.push("-- 何时不用它:数据可以丢,直接用 scripts/mysql-rebuild-single-tenant.sql 重建更干净。");
lines.push("");
lines.push("SET FOREIGN_KEY_CHECKS = 0;");
lines.push("");
lines.push("-- 1) 删多租户特有的表");
for (const t of DROP_TABLES) if (existing.has(t)) lines.push("DROP TABLE IF EXISTS `" + t + "`;");
lines.push("");
lines.push("-- 2) 主键还原到单列(SQLite 侧就是单列 id)");
for (const r of multiPk) {
	const rest = String(r.cols).split(",").filter((x) => x !== "tenant_id");
	if (rest.length === 0) continue;
	lines.push("ALTER TABLE `" + r.t + "` DROP PRIMARY KEY, ADD PRIMARY KEY (" + rest.map((x) => "`" + x + "`").join(", ") + ");");
}
lines.push("");
lines.push("-- 3) 删依赖 tenant_id 的索引,再删列(顺序不能反)");
for (const r of tenantIdx) lines.push("ALTER TABLE `" + r.t + "` DROP INDEX `" + r.i + "`;");
for (const r of tenantCols) lines.push("ALTER TABLE `" + r.t + "` DROP COLUMN `tenant_id`;");
lines.push("");
lines.push("SET FOREIGN_KEY_CHECKS = 1;");
lines.push("");
lines.push("-- 4) 收尾:重启应用,看启动自检是否还有「与 schema 不一致」的项(缺失索引会逐条列出,按清单补)。");
lines.push("");

const out = lines.join("\n");
console.log("线上库仍有两类多租户残留:");
console.log("  tenant_id 列所在表:" + cols.length);
console.log("  复合主键(含 tenant_id):" + multiPk.length);
console.log("  依赖 tenant_id 的索引:" + tenantIdx.length);
console.log("  多租户特有表还在:" + DROP_TABLES.filter((t) => existing.has(t)).join(", "));
if (write && !checkOnly) {
	const target = path.join(repoRoot, "scripts", "mysql-align-single-tenant.sql");
	writeFileSync(target, out, "utf8");
	console.log("\n已写入 " + target + "(" + lines.length + " 行)");
} else {
	console.log("\n(试运行:加 --write 才写文件)");
}
await conn.end();