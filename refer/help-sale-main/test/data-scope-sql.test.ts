import { describe, expect, it } from "vitest";
import type { SqlGuardResult } from "../backend/services/sql-policy.js";
import {
	OWNERSHIP_RULES,
	adminScope,
	canSeeSalesRow,
	denyScope,
	forceInjectScope,
	scopeWhere,
} from "../backend/services/data-scope-sql.js";
import type { DataScope } from "../backend/services/routes/helpers.js";

const member = (salesId = "S1"): DataScope => ({ all: false, ownerId: "U1", salesId, denySales: false });
const guard = (sql: string, values: unknown[] = [], mode: "read" | "write" = "read"): SqlGuardResult => ({
	allowed: true,
	mode,
	sql,
	values,
	maxRows: 200,
});

describe("DataScope 语义翻译", () => {
	it("canSeeSalesRow:管理员看全部,店员只看自己销售的行", () => {
		expect(canSeeSalesRow(adminScope(), "S2")).toBe(true);
		expect(canSeeSalesRow(member("S1"), "S1")).toBe(true);
		expect(canSeeSalesRow(member("S1"), "S2")).toBe(false);
		expect(canSeeSalesRow(member("S1"), null)).toBe(false);
		expect(canSeeSalesRow(denyScope(), "S1")).toBe(false);
	});

	it("scopeWhere:管理员不过滤,denySales 与非法标识符一律拒绝", () => {
		expect(scopeWhere(adminScope(), "customers", "cu")).toEqual({ clause: "", params: [], deny: false });
		expect(scopeWhere(denyScope(), "customers", "cu").deny).toBe(true);
		expect(scopeWhere(member(), "unknown_table", "x").deny).toBe(true);
		expect(scopeWhere(member(), "customers", "a-b").deny).toBe(true);
	});

	it("scopeWhere:客户走会话关联,其余表走 sales_id 或关联链", () => {
		expect(OWNERSHIP_RULES.customers.kind).toBe("customer");
		const customer = scopeWhere(member(), "customers", "cu");
		expect(customer.clause).toContain("EXISTS");
		expect(customer.clause).toContain("conversations");
		expect(customer.clause).toContain("cu.id");
		expect(customer.params).toEqual(["S1"]);
		expect(scopeWhere(member(), "conversations", "c").clause).toBe("c.sales_id = ?");
		expect(scopeWhere(member(), "deals", "d").clause).toBe("d.sales_id = ?");
		expect(scopeWhere(member(), "next_step_tasks", "t").clause).toBe("t.sales_id = ?");
		expect(scopeWhere(member(), "conversation_messages", "m").clause).toContain("m.conversation_id");
		expect(scopeWhere(member(), "customer_tags", "ct").clause).toContain("ct.customer_id");
	});
});

describe("forceInjectScope:SQL 执行前的强制归属注入", () => {
	it("管理员原样放行,不改写 SQL 与参数", () => {
		const g = guard("SELECT * FROM customers\nLIMIT 200", ["x"]);
		expect(forceInjectScope(g, adminScope())).toMatchObject({ ok: true, sql: g.sql, values: ["x"] });
	});

	it("未绑销售身份直接拒绝执行", () => {
		const r = forceInjectScope(guard("SELECT * FROM customers\nLIMIT 200"), denyScope());
		expect(r.ok).toBe(false);
		expect(r.reason).toContain("未绑定销售身份");
	});

	it("非管理员的写操作直接拒绝", () => {
		const r = forceInjectScope(guard("UPDATE customers SET name = ? WHERE id = ?", ["a", "1"], "write"), member());
		expect(r.ok).toBe(false);
		expect(r.reason).toContain("只读查询");
	});

	it("无 WHERE + guardSql 补的 LIMIT:条件必须插在 LIMIT 之前", () => {
		const r = forceInjectScope(guard("SELECT * FROM customers\nLIMIT 200"), member());
		expect(r.ok).toBe(true);
		expect(r.sql).toContain("WHERE (EXISTS");
		expect(r.sql.indexOf("WHERE")).toBeLessThan(r.sql.indexOf("LIMIT 200"));
		expect(r.values).toEqual(["S1"]);
		expect(r.tables).toEqual(["customers"]);
	});

	it("已有 WHERE 时前置 AND 谓词,并把参数插到正确下标", () => {
		const r = forceInjectScope(guard("SELECT * FROM conversations c WHERE c.stage = ?\nLIMIT 200", ["new"]), member());
		expect(r.ok).toBe(true);
		expect(r.sql).toContain("(c.sales_id = ?) AND c.stage = ?");
		expect(r.values).toEqual(["S1", "new"]);
	});

	it("LIMIT ? 的占位符不会与新参数错位", () => {
		const r = forceInjectScope(guard("SELECT * FROM customers WHERE name = ? LIMIT ?", ["x", 10]), member());
		expect(r.ok).toBe(true);
		expect(r.values).toEqual(["S1", "x", 10]);
		expect(r.sql).toContain("AND name = ? LIMIT ?");
	});

	it("多表 JOIN 时每张表各自注入,参数按出现顺序排列", () => {
		const r = forceInjectScope(
			guard("SELECT cu.key, c.id FROM customers cu JOIN conversations c ON c.customer_id = cu.id\nLIMIT 200"),
			member(),
		);
		expect(r.ok).toBe(true);
		expect(r.values).toEqual(["S1", "S1"]);
		expect(r.sql).toContain("cu.id");
		expect(r.sql).toContain("c.sales_id = ?");
		expect(r.tables).toEqual(["customers", "conversations"]);
	});

	it("无法收敛或未登记的表整句拒绝(fail-closed)", () => {
		for (const sql of ["SELECT * FROM agent_events\nLIMIT 200", "SELECT * FROM digests\nLIMIT 200", "SELECT * FROM information_schema.tables\nLIMIT 200"]) {
			const r = forceInjectScope(guard(sql), member());
			expect(r.ok).toBe(false);
		}
	});

	it("CTE 与子查询里的表一律拒绝,不做不可靠改写", () => {
		expect(forceInjectScope(guard("WITH x AS (SELECT * FROM customers) SELECT * FROM x"), member()).ok).toBe(false);
		expect(forceInjectScope(guard("SELECT * FROM (SELECT * FROM customers) t"), member()).ok).toBe(false);
	});

	it("注释里的 ? 与关键字不参与计数/表名识别", () => {
		const r = forceInjectScope(guard("SELECT * FROM customers /* ? FROM users */\nLIMIT 200"), member());
		expect(r.ok).toBe(true);
		expect(r.values).toEqual(["S1"]);
		expect(r.tables).toEqual(["customers"]);
	});

	it("反引号标识符、大小写、无别名、关键字别名都能正确提取", () => {
		const cases = [
			"SELECT * FROM `customers` `cu`\nLIMIT 200",
			"FrOm customers Cu WhErE cu.stage = 'x'\nLIMIT 200",
			"SELECT * FROM customers\nLIMIT 200",
			"SELECT * FROM customers LIMIT 200",
		];
		for (const sql of cases) {
			const r = forceInjectScope(guard(sql), member());
			expect(r.ok, sql).toBe(true);
			expect(r.sql.toLowerCase(), sql).toContain("where (exists");
		}
	});

	it("聚合查询的过滤发生在 WHERE,COUNT 只统计可见行", () => {
		const r = forceInjectScope(guard("SELECT COUNT(*) AS n FROM customers\nLIMIT 200"), member());
		expect(r.ok).toBe(true);
		expect(r.sql.indexOf("WHERE")).toBeLessThan(r.sql.indexOf("LIMIT 200"));
		expect(r.values).toEqual(["S1"]);
	});

	it("注入后占位符与参数数量必须一致", () => {
		const r = forceInjectScope(guard("SELECT * FROM customers WHERE name = ?\nLIMIT 200", ["x"]), member());
		expect(r.ok).toBe(true);
		expect((r.sql.match(/\?/g) ?? []).length).toBe(r.values.length);
	});
});

describe("SQL 改写绕过回归(fail-closed)", () => {
	it("逗号隐式 JOIN 整句拒绝:第二张表不能被漏掉归属条件", () => {
		const cases = [
			"SELECT cu.name FROM conversations c, customers cu WHERE c.updated_at >= ?\nLIMIT 200",
			"SELECT COUNT(*) FROM conversations c, deals d\nLIMIT 200",
		];
		for (const sql of cases) {
			const values = sql.includes("?") ? ["2026-01-01"] : [];
			const r = forceInjectScope(guard(sql, values), member());
			expect(r.ok, sql).toBe(false);
			expect(r.reason, sql).toContain("逗号隐式连接");
		}
	});

	it("保留别名 __sc 一律拒绝,避免 EXISTS 内层遮蔽外层主表", () => {
		for (const sql of [
			"SELECT * FROM customers __sc\nLIMIT 200",
			"SELECT * FROM conversations AS __sc_x\nLIMIT 200",
		]) {
			const r = forceInjectScope(guard(sql), member());
			expect(r.ok, sql).toBe(false);
		}
	});

	it("窗口函数 OVER (ORDER BY …) 不会把 WHERE 插进 SELECT 列表", () => {
		const sql = "SELECT c.sales_id, COUNT(*) OVER (ORDER BY c.created_at) AS n FROM conversations c\nLIMIT 200";
		const r = forceInjectScope(guard(sql), member());
		expect(r.ok).toBe(true);
		expect(r.sql).toMatch(/FROM conversations c\s+WHERE \(c\.sales_id = \?\)/);
		expect(r.sql.indexOf("WHERE")).toBeGreaterThan(r.sql.indexOf("FROM"));
		expect(r.values).toEqual(["S1"]);
	});

	it("NATURAL / LATERAL 等连接关键字不会被误当成表别名", () => {
		const r = forceInjectScope(guard("SELECT * FROM conversations NATURAL JOIN deals\nLIMIT 200"), member());
		expect(r.ok).toBe(true);
		expect(r.tables).toEqual(["conversations", "deals"]);
		expect(r.values).toEqual(["S1", "S1"]);
		expect(r.sql).toContain("conversations.sales_id = ?");
		expect(r.sql).toContain("deals.sales_id = ?");
	});

	it("纵深防御:改写后仍有 OR/UNION 就拒绝(防 `WHERE (scope) AND … OR 1=1` 短路)", () => {
		// MySQL 伪注释 `--1 OR 1=1` 不是注释;即便 guardSql 层有漏网,改写阶段也必须挡住
		const r = forceInjectScope(guard("SELECT * FROM conversations WHERE sales_id = ?--1 OR 1=1", ["S1"]), member());
		expect(r.ok).toBe(false);
		expect(r.reason).toContain("短路");
		const u = forceInjectScope(guard("SELECT * FROM conversations UNION SELECT * FROM deals"), member());
		expect(u.ok).toBe(false);
	});

	it("合法注释 + 归属注入仍正常:注释里的 ? 不参与参数对齐", () => {
		const g = guard("SELECT * FROM conversations -- 备注 ?\nWHERE stage = ?", ["new"]);
		g.dialect = "mysql";
		const r = forceInjectScope(g, member());
		expect(r.ok).toBe(true);
		expect(r.values).toEqual(["S1", "new"]);
		expect(r.sql).toContain("conversations.sales_id = ?");
	});
});
