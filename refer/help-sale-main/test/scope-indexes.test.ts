import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { openDatabase } from "../backend/db/database.js";

/**
 * DataScope 热路径索引回归:
 *  - SQLite:openDatabase → migrate 会执行 CREATE INDEX IF NOT EXISTS,断言索引真实存在且前缀列正确;
 *  - MySQL:不能连线上库,只静态断言 schema 定义与待执行的 DDL 维护脚本一致(DDL 本身不在这里跑)。
 */

const here = path.join(path.dirname(fileURLToPath(import.meta.url)), "..", "backend", "db");
const repoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

const EXPECTED: Array<{ table: string; name: string; firstColumn: string }> = [
	{ table: "conversations", name: "idx_conv_sales_customer", firstColumn: "sales_id" },
	{ table: "conversations", name: "idx_conv_sales_created", firstColumn: "sales_id" },
	{ table: "conversations", name: "idx_conv_customer", firstColumn: "customer_id" },
	{ table: "deals", name: "idx_deals_sales_date", firstColumn: "sales_id" },
	{ table: "next_step_tasks", name: "idx_tasks_sales_status", firstColumn: "sales_id" },
	{ table: "next_step_tasks", name: "idx_tasks_sales_customer", firstColumn: "sales_id" },
];

describe("DataScope 索引:SQLite 本地库(migrate 自动补齐)", () => {
	it("6 条索引都建出来,首列是 sales_id(会话计数索引除外)", () => {
		const db = openDatabase(":memory:");
		try {
			for (const item of EXPECTED) {
				const list = db.prepare(`PRAGMA index_list(${item.table})`).all() as Array<{ name: string }>;
				expect(list.some((r) => r.name === item.name), `${item.table}.${item.name} 缺失`).toBe(true);
				const info = db.prepare(`PRAGMA index_info(${item.name})`).all() as Array<{ name: string }>;
				expect(info.length).toBeGreaterThan(0);
				expect(info[0].name).toBe(item.firstColumn);
			}
		} finally {
			db.close();
		}
	});

	it("重复 migrate 不报错(CREATE INDEX IF NOT EXISTS 幂等)", () => {
		const db = openDatabase(":memory:");
		try {
			expect(() => db.exec(readFileSync(path.join(here, "schema.sql"), "utf8"))).not.toThrow();
		} finally {
			db.close();
		}
	});
});

describe("DataScope 索引:MySQL 新建库定义与维护脚本", () => {
	const mysqlSchema = readFileSync(path.join(here, "mysql", "schema.sql"), "utf8");
	const ddl = readFileSync(path.join(repoRoot, "scripts", "mysql-add-scope-indexes.sql"), "utf8");

	it("schema.sql 为 6 条索引都写了以 sales_id 打头的内联 KEY", () => {
		const keys = [
			"KEY idx_conv_sales_customer (sales_id, customer_id)",
			"KEY idx_conv_sales_created (sales_id, created_at)",
			"KEY idx_conv_customer (customer_id)",
			"KEY idx_deals_sales_date (sales_id, dealed_at, store_id)",
			"KEY idx_tasks_sales_status (sales_id, status, due_at)",
			"KEY idx_tasks_sales_customer (sales_id, customer_id, status)",
		];
		for (const key of keys) expect(mysqlSchema).toContain(key);
	});

	it("维护脚本含 6 条 ADD INDEX,并明确标注需管理员在维护窗口执行", () => {
		for (const item of EXPECTED) expect(ddl).toContain(`ADD INDEX \`${item.name}\``);
		expect((ddl.match(/ALTER TABLE/g) ?? []).length).toBe(6);
		expect(ddl).toMatch(/管理员账号/);
		expect(ddl).toMatch(/不会触碰线上库|不会自动跑它/);
		expect(ddl).not.toMatch(/^\s*(INSERT|UPDATE|DELETE|DROP|TRUNCATE)\b/im);
	});
});
