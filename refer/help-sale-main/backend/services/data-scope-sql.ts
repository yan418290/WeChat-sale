/**
 * DataScope → SQL 归属条件的唯一翻译层。
 *
 * 路由层的 `DataScope`(helpers.ts)是身份语义的唯一来源;业务工具与 sql 工具
 * 都通过本模块把「当前账号能看谁的数据」翻译成 WHERE 条件,避免各处各写一套。
 *
 * 设计要点:
 *  - all=true(管理员 / 未开登录 / SQLite 个人本地库):不加任何条件;
 *  - denySales(店员未绑销售):一律拒绝,绝不把 undefined 当成「不过滤」下传;
 *  - 无法按归属字段收敛、或无法识别的表:fail-closed,整句拒绝;
 *  - sql 工具的改写发生在 guardSql 之后:那时语句已被收窄为「单条、线性、
 *    无 OR/UNION/子查询」,追加 AND 谓词不会被布尔优先级绕开。
 */
import type { DataScope } from "./routes/helpers.js";
import { maskSql, stripCte, type SqlGuardResult } from "./sql-policy.js";

/** 归属路径类型。表不在映射里 = 无法收敛,对非管理员一律拒绝。 */
export type OwnershipKind = "sales" | "customer" | "conversation" | "customerTag";

export interface OwnershipRule {
	kind: OwnershipKind;
}

/**
 * 表 → 归属路径。
 * customers 本身没有 sales_id/owner_id,按 conversations.sales_id → customer_id 推导;
 * 子表通过 conversation_id / customer_id 关联回 conversations。
 */
export const OWNERSHIP_RULES: Record<string, OwnershipRule> = {
	conversations: { kind: "sales" },
	deals: { kind: "sales" },
	next_step_tasks: { kind: "sales" },
	customers: { kind: "customer" },
	conversation_messages: { kind: "conversation" },
	customer_tags: { kind: "customerTag" },
};

/** 管理员视角(仅供工具预热等装配场景,不代表任何真实用户权限)。 */
export function adminScope(): DataScope {
	return { all: true, denySales: false };
}

/** 取不到身份时的安全兜底:一律看不到销售类数据。 */
export function denyScope(): DataScope {
	return { all: false, denySales: true };
}

/** 销售维度的行级可见性判断(owner 维度请用 helpers.ts 的 canSeeOwner)。 */
export function canSeeSalesRow(scope: DataScope, rowSalesId: string | null | undefined): boolean {
	if (scope.all) return true;
	if (scope.denySales || !rowSalesId || !scope.salesId) return false;
	return rowSalesId === scope.salesId;
}

export interface ScopeWhere {
	/** 不含 WHERE 关键字的条件;空串表示不过滤(管理员) */
	clause: string;
	params: unknown[];
	/** true = 当前账号看不到这张表,调用方必须短路,不得把条件留空 */
	deny: boolean;
}

const SAFE_IDENT = /^[A-Za-z_][A-Za-z0-9_]*$/;
/** EXISTS 子查询专用别名,用户自定义同名别名会遮蔽外层引用,必须保留。 */
const SUB_ALIAS = "__sc";

const trimIdent = (raw: string): string => raw.replace(/^`(.+)`$/, "$1");

/**
 * 生成某张表在当前 scope 下的归属条件。
 * alias 必须是从 SQL/调用方传入的合法标识符,这里是拼接进 SQL 的唯一外部输入。
 */
export function scopeWhere(scope: DataScope, table: string, alias: string): ScopeWhere {
	if (scope.all) return { clause: "", params: [], deny: false };
	if (scope.denySales) return { clause: "", params: [], deny: true };
	const rule = OWNERSHIP_RULES[String(table).toLowerCase()];
	const a = trimIdent(String(alias));
	if (!rule || !SAFE_IDENT.test(a) || !scope.salesId) return { clause: "", params: [], deny: true };
	// 用户写出 `FROM customers __sc` 时,内层 EXISTS 的同名别名会遮蔽外层主表,
	// 注入条件退化成与行无关的常量表达式 —— 直接拒绝,不做不可靠改写。
	if (a.toLowerCase().startsWith(SUB_ALIAS)) return { clause: "", params: [], deny: true };
	const p = scope.salesId;
	switch (rule.kind) {
		case "sales":
			return { clause: `${a}.sales_id = ?`, params: [p], deny: false };
		case "customer":
			return {
				clause: `EXISTS (SELECT 1 FROM conversations ${SUB_ALIAS} WHERE ${SUB_ALIAS}.customer_id = ${a}.id AND ${SUB_ALIAS}.sales_id = ?)`,
				params: [p],
				deny: false,
			};
		case "conversation":
			return {
				clause: `EXISTS (SELECT 1 FROM conversations ${SUB_ALIAS} WHERE ${SUB_ALIAS}.id = ${a}.conversation_id AND ${SUB_ALIAS}.sales_id = ?)`,
				params: [p],
				deny: false,
			};
		case "customerTag":
			return {
				clause: `EXISTS (SELECT 1 FROM conversations ${SUB_ALIAS} WHERE ${SUB_ALIAS}.customer_id = ${a}.customer_id AND ${SUB_ALIAS}.sales_id = ?)`,
				params: [p],
				deny: false,
			};
	}
}

/** 关键字不能被误当成表别名(如 FROM customers WHERE / ORDER / LIMIT / NATURAL JOIN)。 */
const NON_ALIAS_WORDS = new Set([
	"where", "order", "group", "having", "limit", "offset", "on", "left", "right",
	"inner", "outer", "full", "cross", "join", "and", "or", "set", "using", "as",
	"select", "from", "union", "intersect", "except", "by", "asc", "desc", "for",
	"values", "into", "indexed", "fetch", "window", "qualify", "returning",
	"natural", "lateral", "tablesample", "apply", "straight_join", "partition",
	"with", "distinct", "over", "when", "then", "else", "end", "on", "using",
]);

interface TableRef {
	name: string;
	alias: string;
}

/** maskSql 把注释/字符串等长抹成空格,括号计数只反映真实语法层次。 */
function parenDepth(text: string): number {
	let depth = 0;
	for (const ch of text) {
		if (ch === "(") depth++;
		else if (ch === ")") depth--;
	}
	return depth;
}

function countChar(text: string, token: string): number {
	return text.split(token).length - 1;
}

/**
 * 从等长掩码后的语句里提取 FROM/JOIN 的表名与别名。
 * 只接受括号深度 0 的表引用 —— 子查询里的表无法可靠改写,一律拒绝整句。
 */
function extractTables(masked: string): TableRef[] {
	const out: TableRef[] = [];
	const re = /\b(?:from|join)\s+(`?[A-Za-z_][A-Za-z0-9_]*`?)(?:\s+(?:as\s+)?(`?[A-Za-z_][A-Za-z0-9_]*`?))?/gi;
	let m: RegExpExecArray | null;
	while ((m = re.exec(masked))) {
		if (parenDepth(masked.slice(0, m.index)) !== 0) return [];
		const name = trimIdent(m[1]).toLowerCase();
		if (!SAFE_IDENT.test(name)) return [];
		let alias = m[2] ? trimIdent(m[2]) : "";
		if (alias && NON_ALIAS_WORDS.has(alias.toLowerCase())) alias = "";
		if (alias && !SAFE_IDENT.test(alias)) return [];
		out.push({ name, alias: alias || name });
	}
	return out;
}

/**
 * 逗号隐式连接(`FROM conversations c, customers cu`)只会让 extractTables 认出第一张表,
 * 第二张表整表参与结果/聚合却不带任何归属条件 —— 必须整句拒绝,而不是尝试改写。
 * 只检查 FROM 之后到 WHERE/GROUP/ORDER/HAVING/LIMIT/UNION 之间的顶层逗号。
 */
function hasImplicitCommaJoin(masked: string): boolean {
	const from = /\bfrom\b/i.exec(masked);
	if (!from || parenDepth(masked.slice(0, from.index)) !== 0) return false;
	const tail = masked.slice(from.index + from[0].length);
	const stops = [/\bwhere\b/i, /\bgroup\s+by\b/i, /\border\s+by\b/i, /\bhaving\b/i, /\blimit\b/i, /\bunion\b/i]
		.map((re) => re.exec(tail)?.index)
		.filter((n): n is number => typeof n === "number");
	const end = stops.length > 0 ? Math.min(...stops) : tail.length;
	let depth = 0;
	for (const ch of tail.slice(0, end)) {
		if (ch === "(") depth++;
		else if (ch === ")") depth--;
		else if (ch === "," && depth === 0) return true;
	}
	return false;
}

interface InsertPosition {
	at: number;
	hasWhere: boolean;
}

/**
 * WHERE 已存在时插在 WHERE 之后;否则插在 ORDER/GROUP/HAVING/LIMIT 之前。
 * 候选位置必须处于顶层(括号深度 0),否则窗口函数 `OVER (ORDER BY …)` 会把
 * WHERE 插进 SELECT 列表内部。只有括号内候选而无顶层候选时整句拒绝。
 */
function findInsertPosition(masked: string): InsertPosition | undefined {
	const where = /\bwhere\b/i.exec(masked);
	if (where && parenDepth(masked.slice(0, where.index)) === 0) {
		return { at: where.index + where[0].length, hasWhere: true };
	}
	const patterns = [/\border\s+by\b/i, /\bgroup\s+by\b/i, /\bhaving\b/i, /\blimit\b/i, /\boffset\b/i, /\bwhere\b/i];
	const hits = patterns
		.map((re) => re.exec(masked)?.index)
		.filter((n): n is number => typeof n === "number");
	const top = hits.filter((n) => parenDepth(masked.slice(0, n)) === 0);
	if (hits.length > 0 && top.length === 0) return undefined;
	if (top.length > 0) return { at: Math.min(...top), hasWhere: false };
	const end = masked.replace(/;\s*$/, "").trimEnd().length;
	return end >= 0 ? { at: end, hasWhere: false } : undefined;
}

export interface ScopeInjectionResult {
	ok: boolean;
	sql: string;
	values: unknown[];
	tables: string[];
	reason?: string;
}

/**
 * 在 guardSql 之后、真正执行之前,按当前账号强制注入归属条件。
 *
 * 关键约束:注入的谓词带 ?,必须按它在最终 SQL 文本中的出现位置插进 values。
 * 不能尾部 push(若原句有 `LIMIT ?`,注入点在它之前,尾部追加必然错位)。
 */
export function forceInjectScope(guard: SqlGuardResult, scope: DataScope): ScopeInjectionResult {
	const base: ScopeInjectionResult = { ok: true, sql: guard.sql, values: guard.values, tables: [] };
	if (scope.all) return base;
	if (scope.denySales) {
		return { ...base, ok: false, reason: "当前账号未绑定销售身份,业务数据不可见,请联系管理员绑定销售" };
	}
	if (guard.mode !== "read") {
		return { ...base, ok: false, reason: "当前账号只允许只读查询,写操作需要管理员权限" };
	}
	const sql = guard.sql;
	if (stripCte(sql) !== sql) {
		return { ...base, ok: false, reason: "当前账号不支持 WITH/CTE 查询,请改用直接查询或业务工具" };
	}
	// 注释/字符串掩码必须与 guardSql 用同一套方言规则,否则 MySQL 下 `--1 OR 1=1`
	// 这类"看起来像注释其实会执行"的写法会在改写阶段被重新洗白。
	const dialect = guard.dialect ?? "mysql";
	const masked = maskSql(sql, dialect);
	if (hasImplicitCommaJoin(masked)) {
		return { ...base, ok: false, reason: "不允许逗号隐式连接(FROM a, b):无法为每张表可靠注入归属条件,请改用显式 JOIN" };
	}
	const tables = extractTables(masked);
	if (tables.length === 0) {
		return { ...base, ok: false, reason: "无法识别查询涉及的表,已按最小权限拒绝执行" };
	}
	const parts: Array<{ clause: string; params: unknown[] }> = [];
	for (const t of tables) {
		const p = scopeWhere(scope, t.name, t.alias);
		if (p.deny) {
			return { ...base, ok: false, reason: `表 ${t.name} 不在当前账号的可见范围(或无法按归属收敛 / 使用了保留别名),已拒绝执行`, tables: tables.map((x) => x.name) };
		}
		if (p.clause) parts.push({ clause: p.clause, params: p.params });
	}
	if (parts.length === 0) {
		return { ...base, ok: false, reason: "查询未命中任何可收敛的业务表,已拒绝执行" };
	}
	const combined = parts.map((p) => `(${p.clause})`).join(" AND ");
	const params = parts.flatMap((p) => p.params);
	const pos = findInsertPosition(masked);
	if (pos === undefined) {
		return { ...base, ok: false, reason: "无法定位 WHERE 插入点(语句形态无法可靠改写),已拒绝执行" };
	}

	const insertAt = pos.at;
	const insertText = pos.hasWhere ? ` ${combined} AND` : ` WHERE ${combined} `;
	const newSql = sql.slice(0, insertAt) + insertText + sql.slice(insertAt);

	// 注入点之前的真实 ? 个数决定新增参数的插入下标
	const before = countChar(masked.slice(0, insertAt), "?");
	const scopedValues = [...guard.values];
	scopedValues.splice(before, 0, ...params);
	const finalMasked = maskSql(newSql, dialect);
	// 纵深防御:归属谓词以 `WHERE (scope) AND …` 追加,一旦最终语句里还有 OR/UNION,
	// 布尔优先级可以短路掉整个归属条件。guardSql 已禁这些形态,这里对改写后的文本再兜一次底。
	if (/\bor\b|\b(union|intersect|except)\b/i.test(finalMasked)) {
		return { ...base, ok: false, reason: "查询含 OR/UNION,会短路归属条件,已拒绝执行", tables: tables.map((t) => t.name) };
	}
	if (countChar(finalMasked, "?") !== scopedValues.length) {
		return { ...base, ok: false, reason: "注入归属条件后占位符与参数数量不一致,已拒绝执行" };
	}
	return { ok: true, sql: newSql, values: scopedValues, tables: tables.map((t) => t.name) };
}
