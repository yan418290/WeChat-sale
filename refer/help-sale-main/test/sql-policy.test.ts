import { describe, expect, it } from "vitest";
import { guardSql, mainKeywordOf, maskSql, sanitizeRows } from "../backend/services/sql-policy.js";

/**
 * SQL 守卫的行为约定(对应 README「SQL 执行策略」一节)。
 * 只测策略层:不连数据库。
 */

const base = {
	maxRows: 200,
	dialect: "sqlite" as "sqlite" | "mysql",
};

const guard = (sql: string, opts: Partial<typeof base> & { readOnly?: boolean; confirmWrite?: boolean; extraBlockedKeywords?: string[]; values?: unknown[] } = {}) =>
	guardSql(sql, opts.values ?? [], { ...base, ...opts });

describe("SQL 守卫:主语句判定(WITH)", () => {
	it("WITH ... SELECT 仍是只读,并补 LIMIT", () => {
		const r = guard("WITH x AS (SELECT id FROM customers) SELECT * FROM x");
		expect(r.allowed).toBe(true);
		expect(r.mode).toBe("read");
		expect(r.sql).toContain("LIMIT 200");
		expect(mainKeywordOf("WITH x AS (SELECT 1) SELECT 2")).toBe("select");
	});

	it("WITH ... DELETE 没有 WHERE 也要拦住(不能只看首词 WITH)", () => {
		const r = guard("WITH x AS (SELECT id FROM customers) DELETE FROM customers", { readOnly: false, confirmWrite: true });
		expect(r.allowed).toBe(false);
		expect(r.reason).toContain("必须带 WHERE");
		expect(mainKeywordOf("WITH x AS (SELECT 1) DELETE FROM customers")).toBe("delete");
	});
});

describe("SQL 守卫:PRAGMA", () => {
	it("查询型 pragma 放行,赋值式与不在白名单的拒绝", () => {
		expect(guard("PRAGMA table_info(customers)").allowed).toBe(true);
		const assignment = guard("PRAGMA writable_schema=ON");
		expect(assignment.allowed).toBe(false);
		expect(assignment.reason).toContain("赋值式 PRAGMA");
		expect(guard("PRAGMA foreign_keys").allowed).toBe(false);
	});

	it("MySQL 方言下 PRAGMA 直接拒绝", () => {
		expect(guard("PRAGMA table_info(customers)", { dialect: "mysql" }).allowed).toBe(false);
	});
});

describe("SQL 守卫:读写与确认", () => {
	it("默认只读:写语句必须 readOnly=false + confirmWrite=true", () => {
		expect(guard("UPDATE customers SET name = ? WHERE id = ?", { values: ["x", "c1"] }).allowed).toBe(false);
		expect(guard("UPDATE customers SET name = ? WHERE id = ?", { readOnly: false, values: ["x", "c1"] }).allowed).toBe(false);
		expect(guard("UPDATE customers SET name = ? WHERE id = ?", { readOnly: false, confirmWrite: true, values: ["x", "c1"] }).allowed).toBe(true);
	});

	it("UPDATE/DELETE 必须带 WHERE", () => {
		const r = guard("DELETE FROM customers", { readOnly: false, confirmWrite: true });
		expect(r.allowed).toBe(false);
		expect(r.reason).toContain("必须带 WHERE");
	});

	it("读语句自动补 LIMIT,写语句不补", () => {
		const read = guard("SELECT id FROM customers");
		expect(read.sql).toContain("LIMIT 200");
		const write = guard("UPDATE customers SET name = 'x' WHERE id = 'c1'", { readOnly: false, confirmWrite: true });
		expect(write.allowed).toBe(true);
		expect(write.sql).not.toContain("LIMIT 200");
	});
});

describe("SQL 守卫:黑名单与绕过手段", () => {
	it("DDL / 权限 / 运维类语句一律拒绝", () => {
		for (const sql of ["DROP TABLE customers", "ALTER TABLE customers ADD COLUMN x TEXT", "CREATE TABLE t (id INT)", "GRANT ALL ON x TO y", "VACUUM"]) {
			expect(guard(sql, { readOnly: false, confirmWrite: true }).allowed).toBe(false);
		}
	});

	it("危险函数与写文件写法拒绝", () => {
		expect(guard("SELECT LOAD_FILE('/etc/passwd')").allowed).toBe(false);
		expect(guard("SELECT 1 INTO OUTFILE '/tmp/x'").allowed).toBe(false);
		expect(guard("SELECT SLEEP(10)").allowed).toBe(false);
	});

	it("多语句与 MySQL 可执行注释拒绝", () => {
		expect(guard("SELECT 1; DROP TABLE customers").allowed).toBe(false);
		expect(guard("SELECT /*!50000 1 */ 1").allowed).toBe(false);
	});

	it("配置追加关键字命中即拒(如 union)", () => {
		const r = guard("SELECT id FROM customers UNION SELECT id FROM customers", { extraBlockedKeywords: ["union"] });
		expect(r.allowed).toBe(false);
		expect(r.reason).toContain("union");
	});
});

describe("SQL 守卫:加固(读语句同样生效)", () => {
	it("OR / UNION / 子查询 / SHOW 一律拒绝", () => {
		expect(guard("SELECT * FROM customers WHERE name = 'a' OR name = 'b'").allowed).toBe(false);
		expect(guard("SELECT * FROM customers UNION SELECT * FROM customers").allowed).toBe(false);
		expect(guard("SELECT * FROM (SELECT * FROM customers) t").allowed).toBe(false);
		expect(guard("SELECT * FROM customers WHERE id IN (SELECT id FROM customers)").allowed).toBe(false);
		expect(guard("SHOW PROCESSLIST").allowed).toBe(false);
	});

	it("OR 1=1 / WHERE 1=1 / OR true 这类恒真条件拒绝", () => {
		expect(guard("SELECT * FROM customers WHERE 1=1").allowed).toBe(false);
		expect(guard("SELECT * FROM customers WHERE name = 'a' OR 1=1").allowed).toBe(false);
		expect(guard("SELECT * FROM customers WHERE name = 'a' OR true").allowed).toBe(false);
		expect(guard("DELETE FROM customers WHERE 2=2", { readOnly: false, confirmWrite: true }).allowed).toBe(false);
	});

	it("敏感表与敏感列拒绝", () => {
		expect(guard("SELECT * FROM users").allowed).toBe(false);
		expect(guard("SELECT password_hash FROM customers").allowed).toBe(false);
	});

	it("SQLite 下双引号包表名/列名拒绝", () => {
		const r = guard('SELECT * FROM "customers"');
		expect(r.allowed).toBe(false);
		expect(r.reason).toContain("双引号");
	});
});

describe("SQL 守卫:占位符绑定", () => {
	it("参数个数必须与真正的 ? 一致(字符串里的 ? 不算)", () => {
		const ok = guard("SELECT * FROM customers WHERE name = ?", { values: ["张三"] });
		expect(ok.allowed).toBe(true);
		expect(ok.values).toEqual(["张三"]);

		const missing = guard("SELECT * FROM customers WHERE name = ?", { values: [] });
		expect(missing.allowed).toBe(false);
		expect(missing.reason).toContain("参数个数与占位符不匹配");

		const fake = guard("SELECT * FROM customers WHERE name <> '?' AND id = ?", { values: ["c1"] });
		expect(fake.allowed).toBe(true);
	});
});

describe("SQL 守卫:结果脱敏", () => {
	it("敏感列被剔除,其余列保留", () => {
		const out = sanitizeRows([{ id: "u1", password_hash: "x", API_KEY: "k", token: "t", name: "张三" }]);
		expect(out.rows).toEqual([{ id: "u1", name: "张三" }]);
		expect(out.strippedColumns.sort()).toEqual(["API_KEY", "password_hash", "token"]);
	});

	it("没有敏感列时原样返回", () => {
		expect(sanitizeRows([{ n: 3 }]).rows).toEqual([{ n: 3 }]);
	});
});

/**
 * 回归:MySQL 的 `--` 后必须跟空白才是注释。`--1 OR 1=1` 不是注释,
 * 旧版 maskSql 无条件把它抹到行尾,导致 OR/UNION 黑名单检查失明;
 * 再经 forceInjectScope 拼成 `WHERE (sales_id=?) AND … OR 1=1` 会短路归属谓词,等于全库可读。
 */
describe("SQL 守卫:-- 注释方言(DataScope 谓词短路回归)", () => {
	it("maskSql 按方言区分:MySQL 保留伪注释里的 OR,SQLite 抹掉", () => {
		expect(maskSql("SELECT 1--1 OR 1=1", "mysql")).toContain("OR 1=1");
		expect(maskSql("SELECT 1--1 OR 1=1", "sqlite")).not.toContain("OR 1=1");
		expect(maskSql("SELECT 1 -- 真注释 OR 1=1", "mysql")).not.toContain("OR 1=1");
		// 等长掩码:位置对齐是 bindPlaceholders / findInsertPosition 的前提
		expect(maskSql("SELECT 1--1 OR 1=1").length).toBe("SELECT 1--1 OR 1=1".length);
	});

	it("MySQL 下 `--1 OR 1=1` 整句拒绝,不给改写/执行机会", () => {
		const r = guard("SELECT * FROM conversations WHERE sales_id = ?--1 OR 1=1", { dialect: "mysql", values: ["S1"] });
		expect(r.allowed).toBe(false);
		expect(r.reason).toContain("--");
	});

	it("伪注释放在前导位置 / 换行后续 / 分号多语句,同样拦住", () => {
		const cases = [
			"--1 OR 1=1\nSELECT * FROM conversations",
			"SELECT * FROM conversations WHERE sales_id = ?\n--1 OR 1=1",
			"SELECT * FROM conversations--1; SELECT * FROM deals",
		];
		for (const sql of cases) {
			const r = guard(sql, { dialect: "mysql", values: [] });
			expect(r.allowed).toBe(false);
		}
	});

	it("MySQL 合法 `-- 备注` 与 SQLite 的 `--备注` 都不误拒", () => {
		const mysql = guard("SELECT id FROM conversations -- 备注\nWHERE sales_id = ?", { dialect: "mysql", values: ["S1"] });
		expect(mysql.allowed).toBe(true);
		expect(mysql.values).toEqual(["S1"]);
		const sqlite = guard("SELECT id FROM conversations --备注含 OR 1=1\nWHERE sales_id = ?", { dialect: "sqlite", values: ["S1"] });
		expect(sqlite.allowed).toBe(true);
		expect(sqlite.sql).toContain("LIMIT 200");
	});

	it("注释里的 ? 不计入占位符,合法注释仍按真实 ? 数绑定", () => {
		const r = guard("SELECT id FROM conversations -- 备注里有 ? 不算\nWHERE sales_id = ?", { dialect: "mysql", values: ["S1"] });
		expect(r.allowed).toBe(true);
		expect(r.values).toEqual(["S1"]);
	});
});