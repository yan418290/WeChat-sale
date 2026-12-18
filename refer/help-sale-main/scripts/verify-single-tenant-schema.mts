#!/usr/bin/env node
/**
 * 校验"单店 schema"是否干净:用改写后的两份 schema 在空库里建表,检查
 *   1) 没有任何表还带 tenant_id 列;
 *   2) tenants / tenant_secrets / tenant_config / platform_admins 已不存在;
 *   3) users 主键回到 id。
 *
 * 用法:
 *   node scripts/gen-single-tenant-schema.mjs --out <目录>
 *   npx tsx scripts/verify-single-tenant-schema.mts <目录>
 */
import { readFileSync, existsSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import path from "node:path";
import mysql from "mysql2/promise";
import { config } from "../backend/env.js";

const dir = process.argv[2] ?? path.join(process.env.TEMP ?? "/tmp", "hs-single-tenant-schema");
const tenantTables = ["tenants", "tenant_secrets", "tenant_config", "platform_admins"];
let failed = 0;
const check = (ok: boolean, label: string): void => {
	console.log(`${ok ? "OK  " : "FAIL"} ${label}`);
	if (!ok) failed++;
};

// SQLite
const sqliteFile = path.join(dir, "sqlite-schema.sql");
if (existsSync(sqliteFile)) {
	const db = new DatabaseSync(":memory:");
	db.exec(readFileSync(sqliteFile, "utf8"));
	const tables = (db.prepare("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").all() as Array<{ name: string }>).map((r) => r.name);
	const dirty = tables.filter((t) => (db.prepare(`PRAGMA table_info(${t})`).all() as Array<{ name: string }>).some((c) => c.name === "tenant_id"));
	check(dirty.length === 0, `SQLite 无表含 tenant_id(${tables.length} 张表)`);
	check(tenantTables.every((t) => !tables.includes(t)), "SQLite 无租户表残留");
	const usersPk = (db.prepare("PRAGMA table_info(users)").all() as Array<{ name: string; pk: number }>).filter((c) => c.pk > 0).map((c) => c.name);
	check(usersPk.join("+") === "id", `SQLite users 主键 = ${usersPk.join("+")}`);
	db.close();
} else {
	console.log(`跳过 SQLite:找不到 ${sqliteFile}`);
}

// MySQL(建临时库跑一遍再删)
const mysqlFile = path.join(dir, "mysql-schema.sql");
if (existsSync(mysqlFile)) {
	const base = { host: config.mysqlHost, port: config.mysqlPort, user: config.mysqlUser, password: config.mysqlPassword };
	const admin = await mysql.createConnection(base);
	const scratch = "help_sale_single_tenant_check";
	await admin.query(`DROP DATABASE IF EXISTS ${scratch}`);
	await admin.query(`CREATE DATABASE ${scratch} DEFAULT CHARSET utf8mb4`);
	await admin.end();
	const db = await mysql.createConnection({ ...base, database: scratch, multipleStatements: true });
	await db.query(readFileSync(mysqlFile, "utf8"));
	const [dirty] = (await db.query("SELECT table_name AS t FROM information_schema.columns WHERE table_schema = DATABASE() AND column_name = 'tenant_id'")) as [Array<{ t: string }>, unknown];
	const [tables] = (await db.query("SELECT table_name AS t FROM information_schema.tables WHERE table_schema = DATABASE()")) as [Array<{ t: string }>, unknown];
	check(dirty.length === 0, `MySQL 无表含 tenant_id(${tables.length} 张表)`);
	check(tenantTables.every((t) => !tables.some((row) => row.t === t)), "MySQL 无租户表残留");
	const [pk] = (await db.query("SELECT GROUP_CONCAT(column_name ORDER BY seq_in_index) AS cols FROM information_schema.statistics WHERE table_schema = DATABASE() AND table_name = 'users' AND index_name = 'PRIMARY'")) as [Array<{ cols: string }>, unknown];
	check(pk[0]?.cols === "id", `MySQL users 主键 = ${pk[0]?.cols ?? "?"}`);
	await db.end();
	const cleanup = await mysql.createConnection(base);
	await cleanup.query(`DROP DATABASE ${scratch}`);
	await cleanup.end();
	console.log("临时库已删除");
} else {
	console.log(`跳过 MySQL:找不到 ${mysqlFile}`);
}
console.log(failed === 0 ? "全部通过" : `有 ${failed} 项未通过`);
process.exit(failed === 0 ? 0 : 1);