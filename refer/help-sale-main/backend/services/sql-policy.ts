import { appendFileSync, mkdirSync } from "node:fs";
import path from "node:path";

/**
 * SQL 工具的执行策略(语句级防线)。
 *
 *   1) 默认只读;写操作要 readOnly=false + confirmWrite=true 双确认;
 *   2) 黑名单:DDL/权限/运维类语句一律拒绝(含 config 里追加的 extraBlockedKeywords);
 *   3) 危险函数:LOAD_FILE / INTO OUTFILE / SLEEP / BENCHMARK 等直接拒绝;
 *   4) 多语句、MySQL 可执行注释(/*!..*\/)一律拒绝 —— 后者会被 MySQL 当作语句执行,是最常见的绕过手段;
 *   5) WITH ... DELETE/UPDATE 这类语句按"主语句"判定(首词是 WITH,但真正改写数据的是后面那句);
 *   6) UPDATE/DELETE 必须带 WHERE,且拒绝恒真条件(1=1 / true / 'a'='a' …);
 *   7) PRAGMA 只放行"查询型"白名单(table_info 之类),带 `=` 的赋值式 PRAGMA 一律拒绝;
 *   8) 读语句自动补 LIMIT(上限来自配置),结果再按行数截断。
 */

export interface SqlDecision {
	allowed: boolean;
	mode: "read" | "write" | "blocked";
	reason?: string;
}

/** SQL 方言:决定注释语义(尤其是 `--` 是否必须后跟空白)。 */
export type SqlDialect = "sqlite" | "mysql";

export interface SqlGuardOptions {
	readOnly?: boolean;
	confirmWrite?: boolean;
	/** 配置里追加拦截的关键字(tools.sql.extraBlockedKeywords) */
	extraBlockedKeywords?: string[];
	/** 单次最多返回多少行(tools.sql.maxRows),读语句会自动补 LIMIT */
	maxRows: number;
	/** 当前方言:MySQL 不支持 PRAGMA,且 `--` 注释规则与 SQLite 不同 */
	dialect: SqlDialect;
}

export interface SqlGuardResult extends SqlDecision {
	/** 规整后的 SQL(可能追加了 LIMIT) */
	sql: string;
	/** 规整后要绑定的参数(按 ? 出现顺序) */
	values: unknown[];
	/** 结果行数上限 */
	maxRows: number;
	/** 本句采用的方言;forceInjectScope 复扫注释时沿用同一套规则。测试里手搓的 guard 可省略,默认按最严格的 mysql 处理 */
	dialect?: SqlDialect;
}

const READ_KEYWORDS = new Set(["select", "show", "explain", "describe", "desc", "pragma"]);
/** DDL / 权限 / 运维类:一律拒绝 */
const BLOCKED_KEYWORDS = new Set([
	"drop", "truncate", "alter", "create", "rename", "grant", "revoke",
	"attach", "detach", "vacuum", "reindex", "analyze",
	"shutdown", "kill", "flush", "reset", "install", "uninstall",
	"lock", "unlock", "handler", "load", "call", "set",
]);
const WRITE_KEYWORDS = new Set(["insert", "update", "delete", "replace", "with", "merge", "upsert"]);
const DML_KEYWORDS = new Set(["select", "insert", "update", "delete", "replace"]);

/** SQLite 里只允许"只看不改"的 pragma;带 `=` 的赋值式一律拒绝 */
const PRAGMA_ALLOWLIST = new Set([
	"table_info", "table_xinfo", "index_list", "index_info", "index_xinfo",
	"foreign_key_list", "database_list", "compile_options",
]);

/** 危险函数/写法(小写匹配) */
const DANGEROUS_PATTERNS: Array<[RegExp, string]> = [
	[/\bload_file\s*\(/, "LOAD_FILE(读取服务器本地文件)"],
	[/\binto\s+(out|dump)file\b/, "INTO OUTFILE/DUMPFILE(写服务器文件)"],
	[/\bload\s+data\b/, "LOAD DATA(导入文件)"],
	[/\bbenchmark\s*\(/, "BENCHMARK(消耗 CPU)"],
	[/\bsleep\s*\(/, "SLEEP(拖住连接)"],
	[/\bpg_read_file\s*\(/, "pg_read_file(读取服务器文件)"],
];

/** 恒真条件(只用于 UPDATE/DELETE 的守卫) */
const TAUTOLOGY_PATTERNS: Array<[RegExp, string]> = [
	[/\bwhere\s+(1\s*=\s*1|0\s*=\s*0|true)\b/, "WHERE 1=1 / true 这类恒真条件"],
	[/\bwhere\s+(\d+)\s*=\s*\1\b/, "WHERE 2=2 这类自比较恒真条件"],
	[/\bwhere\s+'([^']*)'\s*=\s*'\1'/, "WHERE 'a'='a' 这类自比较恒真条件"],
	[/\bwhere\s+('\s*'\s*=\s*'\s*'|"\s*"\s*=\s*"\s*")/, "WHERE 空串比较这类恒真条件"],
	[/\bwhere\s+1\s*(;|$)/, "WHERE 1 这类恒真条件"],
	[/\bor\s+(1\s*=\s*1|0\s*=\s*0|true)\b/, "OR 1=1 这类恒真条件"],
];

/**
 * 前导注释剥离。MySQL 的 `--` 必须后跟空白 / 控制字符 / 行尾才是注释;
 * `--1 OR 1=1` 在 MySQL 里是减号表达式加真实执行的 OR,不能被当注释剥掉,
 * 否则后面基于 trimmed 的 OR/UNION 检查会完全失明。
 */
const leadingCommentRe = (dialect: SqlDialect): RegExp =>
	dialect === "mysql"
		? /^\s*(--(?=[ \t\r\n]|$)[^\n]*(\n|$)|\/\*[\s\S]*?\*\/)/
		: /^\s*(--[^\n]*(\n|$)|\/\*[\s\S]*?\*\/)/;

const stripLeadingComments = (sql: string, dialect: SqlDialect): string => {
	let text = String(sql ?? "");
	const re = leadingCommentRe(dialect);
	for (;;) {
		const next = text.replace(re, "");
		if (next === text) return text.trim();
		text = next;
	}
};

/** 去掉字符串字面量,便于做"关键字/占位符"扫描(字符串里的符号不参与判定) */
function stripLiterals(sql: string): string {
	return sql.replace(/'(?:[^']|'')*'/g, "''").replace(/"(?:[^"]|"")*"/g, '""');
}

/**
 * 找主语句关键字:首词是 WITH 时,声明部分之后的第一个 DML 关键字才是真正改数据的那句。
 * 只扫描括号深度 0 的词,CTE 内部的 SELECT 不算。
 */
export function mainKeywordOf(sql: string, dialect: SqlDialect = "mysql"): string {
	const text = stripLiterals(maskSql(sql, dialect)).toLowerCase();
	const first = text.match(/^[a-z]+/)?.[0] ?? "";
	if (first !== "with") return first;
	let depth = 0;
	const re = /[a-z_]+|[()]/g;
	let m: RegExpExecArray | null;
	let seenGroup = false;
	while ((m = re.exec(text))) {
		const token = m[0];
		if (token === "(") { depth++; continue; }
		if (token === ")") { depth--; if (depth === 0) seenGroup = true; continue; }
		if (depth === 0 && seenGroup && DML_KEYWORDS.has(token)) return token;
	}
	return "with";
}

/** 去掉 CTE 声明部分,返回主语句文本(用于 WHERE 判定等) */
export function stripCte(sql: string): string {
	const text = sql;
	if ((stripLiterals(text).toLowerCase().match(/^[a-z]+/)?.[0] ?? "") === "with") {
		const lower = stripLiterals(text).toLowerCase();
		let depth = 0;
		const re = /[a-z_]+|[()]/g;
		let m: RegExpExecArray | null;
		let seenGroup = false;
		while ((m = re.exec(lower))) {
			if (m[0] === "(") { depth++; continue; }
			if (m[0] === ")") { depth--; if (depth === 0) seenGroup = true; continue; }
			if (depth === 0 && seenGroup && DML_KEYWORDS.has(m[0])) return text.slice(m.index);
		}
	}
	return text;
}

/** 兼容旧调用:只做"允不允许"的判定 */
export function inspectSql(sql: string, opts: { readOnly?: boolean; confirmWrite?: boolean } = {}): SqlDecision {
	const result = guardSql(sql, [], {
		readOnly: opts.readOnly,
		confirmWrite: opts.confirmWrite,
		maxRows: Number.MAX_SAFE_INTEGER,
		dialect: "sqlite",
	});
	return { allowed: result.allowed, mode: result.mode, reason: result.reason };
}

/** 完整的语句守卫:返回"能不能执行 + 实际要执行的 SQL/参数/行数上限" */
export function guardSql(sql: string, values: unknown[], opts: SqlGuardOptions): SqlGuardResult {
	const blocked = (reason: string): SqlGuardResult => ({ allowed: false, mode: "blocked", reason, sql, values, maxRows: opts.maxRows, dialect: opts.dialect });
	const raw = String(sql ?? "");
	// MySQL:`--` 后必须跟空白 / 控制字符 / 行尾才是注释。`--1 OR 1=1` 不是注释,
	// 后面的 OR 会被服务端真实执行;在**原始语句**上判定,避免被前导注释剥离绕开。
	// SQLite 的 `--任意字符` 都是合法注释,不在此拦。
	if (opts.dialect === "mysql" && /--(?![ \t\r\n]|$)/.test(stripLiterals(raw))) {
		return blocked("-- 在 MySQL 下必须后跟空白才是注释(如 `-- 备注`);`--1 OR 1=1` 这类写法会真实执行后半句,拒绝执行");
	}
	const trimmed = stripLeadingComments(raw, opts.dialect);
	if (!trimmed) return blocked("空 SQL");
	// MySQL 可执行注释会被服务端当语句执行,是最常见的绕过方式
	if (/\/\*!/.test(trimmed)) return blocked("含 MySQL 可执行注释(/*! … */),拒绝执行");

	const cleaned = stripLiterals(trimmed);
	// 多语句检查改用等长注释掩码:旧写法 `--[^\n]*` 无条件抹除会把 MySQL 下并非注释的
	// `--1 OR 1=1` 一起洗白,连带放过分号后的第二条语句。
	if (/;\s*\S/.test(maskSql(trimmed, opts.dialect))) return blocked("禁止多语句:一次只允许一条 SQL");

	const main = mainKeywordOf(trimmed, opts.dialect);
	const firstWord = cleaned.toLowerCase().match(/^[a-z]+/)?.[0] ?? "";
	const extra = new Set((opts.extraBlockedKeywords ?? []).map((k) => String(k).trim().toLowerCase()).filter(Boolean));

	if (BLOCKED_KEYWORDS.has(firstWord) || BLOCKED_KEYWORDS.has(main)) {
		const word = BLOCKED_KEYWORDS.has(main) ? main : firstWord;
		return blocked(`危险语句 ${word.toUpperCase()} 已被规则拦截(tools.sql 黑名单)`);
	}
	// 配置追加的关键字:整句扫描(如 union / into / for update),命中即拒
	if (extra.size > 0) {
		const lowerAll = cleaned.toLowerCase();
		for (const keyword of extra) {
			const escaped = keyword.replace(/[.*+?^${}()|[\\]\\\\]/g, "\\\\$&");
			if (new RegExp(`(^|[^a-z0-9_])${escaped}([^a-z0-9_]|$)`).test(lowerAll)) return blocked(`语句包含被禁用的关键字 ${keyword}(tools.sql.extraBlockedKeywords)`);
		}
	}
	for (const [pattern, label] of DANGEROUS_PATTERNS) {
		if (pattern.test(cleaned.toLowerCase())) return blocked(`包含危险写法:${label}`);
	}

	// PRAGMA:只放行查询型白名单,禁止赋值式
	if (main === "pragma" || firstWord === "pragma") {
		if (opts.dialect === "mysql") return blocked("MySQL 下不支持 PRAGMA,请改查 information_schema");
		const body = cleaned.toLowerCase().replace(/^pragma\s+/, "");
		const name = body.match(/^([a-z_]+)/)?.[1] ?? "";
		if (/=/.test(body)) return blocked("禁止赋值式 PRAGMA(如 PRAGMA writable_schema=ON)");
		if (!PRAGMA_ALLOWLIST.has(name)) return blocked(`PRAGMA ${name || "(空)"} 不在白名单内(只允许 table_info/index_list 等查询型 pragma)`);
		return { allowed: true, mode: "read", sql: trimmed, values: [...values], maxRows: opts.maxRows, dialect: opts.dialect };
	}

	// 加固检查:注释/字符串绕过、敏感表列、恒真与 OR 扩范围、UNION/子查询、逐表覆盖、INSERT 取值(读写都过)
	const maskedSql = maskSql(trimmed, opts.dialect);
	const safety = sqlSafetyViolation(maskedSql, trimmed, opts);
	if (safety) return blocked(safety);

	const readOnly = opts.readOnly !== false;
	if (READ_KEYWORDS.has(main)) {
		const bound = bindPlaceholders(trimmed, values, opts.dialect);
		if ("error" in bound) return blocked(bound.error);
		// 读语句补 LIMIT(仅 SELECT;SHOW/EXPLAIN/DESCRIBE 不合法)
		let finalSql = bound.sql.replace(/;\s*$/, "");
		if (main === "select" && !/\blimit\b/i.test(cleaned) && !/\bfor\s+update\b/i.test(cleaned) && !/\binto\b/i.test(cleaned)) {
			finalSql = `${finalSql}\nLIMIT ${Math.max(1, Math.trunc(opts.maxRows))}`;
		}
		return { allowed: true, mode: "read", sql: finalSql, values: bound.values, maxRows: opts.maxRows, dialect: opts.dialect };
	}

	if (WRITE_KEYWORDS.has(main)) {
		if (readOnly) return blocked("只读模式:写操作需显式传入 readOnly=false");
		if (opts.confirmWrite !== true) return blocked("危险写操作需显式 confirmWrite=true 确认后执行");
		const body = stripCte(trimmed);
		if ((main === "update" || main === "delete") && !/\bwhere\b/i.test(maskSql(stripLiterals(body), opts.dialect))) {
			return blocked(`${main.toUpperCase()} 必须带 WHERE 条件,防止全表操作`);
		}
		if (main === "update" || main === "delete") {
			for (const [pattern, label] of TAUTOLOGY_PATTERNS) {
				if (pattern.test(maskSql(stripLiterals(body), opts.dialect).toLowerCase())) return blocked(`拒绝恒真条件:${label}`);
			}
		}
		const bound = bindPlaceholders(trimmed, values, opts.dialect);
		if ("error" in bound) return blocked(bound.error);
		return { allowed: true, mode: "write", sql: bound.sql, values: bound.values, maxRows: opts.maxRows, dialect: opts.dialect };
	}

	return blocked("无法识别的语句,请使用标准 SQL");
}

export interface SqlAuditEntry {
	ts: string;
	sql: string;
	mode: "read" | "write";
	readOnly: boolean;
	confirmWrite: boolean;
	ok: boolean;
	rows?: number;
	error?: string;
}

/** 审计:读/写、成功/失败都追加 JSONL 到 <dir>/sql-audit.log(不抛错) */
export function appendSqlAudit(dir: string, entry: Omit<SqlAuditEntry, "ts">): void {
	try {
		mkdirSync(dir, { recursive: true });
		const line = JSON.stringify({ ts: new Date().toISOString(), ...entry });
		appendFileSync(path.join(dir, "sql-audit.log"), line + "\n", "utf8");
	} catch {
		// 审计失败不影响执行
	}
}
/* ===== 加固:注释/字符串绕过、读语句恒真、逐表覆盖、敏感表列、INSERT 取值 ===== */

/** 永远不许被 SQL 工具读到的表(账号表)。 */
const DENY_TABLES = ["users"];
/** 永远不许出现的列(口令摘要)。 */
const DENY_COLUMNS = ["password_hash"];

/** 恒真比较:读语句同样要拦(OR 1=1 / OR true)。 */
const READ_TAUTOLOGY_PATTERNS: Array<[RegExp, string]> = [
	[/\bor\s+(1\s*=\s*1|0\s*=\s*0|\btrue\b)/i, "OR 1=1 / OR true 这类恒真条件"],
	[/\bwhere\s+(1\s*=\s*1|0\s*=\s*0|\btrue\b)\s*(or|;|$)/i, "WHERE 1=1 / true 这类恒真条件"],
	[/\bwhere\s+(\d+)\s*=\s*\1\b/i, "WHERE 2=2 这类自比较恒真条件"],
];

/**
 * 把注释与字符串字面量的内容替换成空格(反引号标识符保留),**长度不变**,便于按位置对齐。
 * 这样"藏在注释/字符串里的 WHERE"不会被当成真的条件。
 */
export function maskSql(sql: string, dialect: SqlDialect = "mysql"): string {
	const text = String(sql ?? "");
	const out = text.split("");
	const blank = (from: number, to: number): void => {
		for (let i = from; i < to; i++) if (out[i] !== "\n") out[i] = " ";
	};
	let i = 0;
	while (i < text.length) {
		const ch = text[i];
		const next = text[i + 1];
		if (ch === "/" && next === "*") {
			const end = text.indexOf("*/", i + 2);
			const stop = end < 0 ? text.length : end + 2;
			blank(i, stop);
			i = stop;
			continue;
		}
		if (ch === "-" && next === "-") {
			const after = text[i + 2];
			// MySQL:`--` 后必须是空白 / 控制字符 / 行尾才构成注释。
			// `--1 OR 1=1` 里 `--1` 是减号表达式、后面的 OR 会真实执行 —— 绝不能抹掉,
			// 否则 sqlSafetyViolation 的 OR/UNION 检查会基于"洗白"后的文本放行,
			// 再被 forceInjectScope 拼成 `WHERE (sales_id=?) AND … OR 1=1` 直接短路归属谓词。
			// SQLite 的 `--` 后任意字符都是注释,维持原语义。
			const isComment = dialect === "sqlite" || after === undefined || /[\s\u0000-\u001f]/.test(after);
			if (isComment) {
				const end = text.indexOf("\n", i + 2);
				const stop = end < 0 ? text.length : end;
				blank(i, stop);
				i = stop;
				continue;
			}
			// 不是注释:只前进一个字符,后面的内容原样参与关键字/占位符扫描
			i++;
			continue;
		}
		if (ch === "#") {
			const end = text.indexOf("\n", i + 1);
			const stop = end < 0 ? text.length : end;
			blank(i, stop);
			i = stop;
			continue;
		}
		if (ch === "'" || ch === '"') {
			const quote = ch;
			let j = i + 1;
			while (j < text.length) {
				if (text[j] === "\\") { j += 2; continue; }
				if (text[j] === quote) {
					if (text[j + 1] === quote) { j += 2; continue; }
					break;
				}
				j++;
			}
			blank(i, Math.min(j + 1, text.length));
			i = j + 1;
			continue;
		}
		i++;
	}
	return out.join("");
}

/** 统计记号出现次数:用于"注释/字符串里的占位符不作数"。 */
function countOf(text: string, token: string): number {
	return text.split(token).length - 1;
}

/**
 * 加固后的统一检查。raw 是原句,masked 是把注释/字符串抹掉后的等长句子。
 * 返回非空 = 拒绝执行(附原因)。
 */
export function sqlSafetyViolation(masked: string, raw: string, opts: SqlGuardOptions): string | undefined {
	const lower = masked.toLowerCase();

	// 1) 敏感表 / 敏感列一律拒绝
	for (const table of DENY_TABLES) {
		if (new RegExp("(^|[^a-z0-9_])" + table + "([^a-z0-9_]|$)").test(lower)) {
			return "SQL 工具不允许访问 " + table + "(账号/密钥/平台数据不在业务查询范围)";
		}
	}
	for (const column of DENY_COLUMNS) {
		if (new RegExp("(^|[^a-z0-9_])" + column + "([^a-z0-9_]|$)").test(lower)) {
			return "SQL 工具不允许访问 " + column + " 列";
		}
	}

	// 3) 恒真/越权比较:读语句同样拦
	for (const [pattern, label] of READ_TAUTOLOGY_PATTERNS) {
		if (pattern.test(lower)) return "拒绝执行:" + label;
	}

	// 2) SHOW 一律拒绝:会暴露库结构、连接与其它会话正在执行的语句
	if (/^\s*show\b/i.test(masked.trim())) {
		return "SQL 工具不允许 SHOW(需要表结构请查 information_schema 白名单)";
	}

	// 3) SQLite 下双引号是标识符,被 maskSql 当字符串抹掉会漏掉表名检查:直接拒绝这种写法
	if (opts.dialect === "sqlite" && /"[A-Za-z_][A-Za-z0-9_]*"/.test(String(raw))) {
		return "SQLite 下请不要用双引号包表名/列名(会绕过表名检查),用裸名字或反引号";
	}
	// 4) 结构收窄:禁止 OR 扩范围 / UNION / 子查询 —— 正则在布尔表达式上判不完整,直接收窄形态
	if (/\bor\b/.test(lower)) return "不允许 OR:条件必须写成并列的 AND";
	if (/\b(union|intersect|except)\b/.test(lower)) return "不允许 UNION/INTERSECT/EXCEPT";
	if (/\bfrom\s*\(/.test(lower) || /\bin\s*\(\s*select\b/.test(lower)) return "不允许子查询(FROM (SELECT …) / IN (SELECT …))";
	return undefined;
}

/**
 * 绑定占位符(P0-1 修复):字符串/注释里的 ? 不算占位符,
 * 并且要求 values 数量与真正的 ? 数量一致,避免参数与占位符错位。
 */
export function bindPlaceholders(sql: string, values: unknown[], dialect: SqlDialect = "mysql"): { sql: string; values: unknown[] } | { error: string } {
	const text = String(sql ?? "");
	const masked = maskSql(text, dialect);
	const realQuestions = countOf(masked, "?");
	const bound = Array.isArray(values) ? [...values] : [];
	if (realQuestions !== bound.length) {
		return { error: `参数个数与占位符不匹配:SQL 里真正有 ${realQuestions} 个 ?,传了 ${bound.length} 个值(字符串/注释里的 ? 不算占位符)` };
	}
	return { sql: text, values: bound };
}

/**
 * 结果层第二道防线:密钥类列一律不出。
 * (策略层管"能不能执行",这里管"返回了什么")
 */
const SENSITIVE_COLUMN_NAMES = new Set(["password_hash", "password", "api_key", "apikey", "secret", "token", "pat", "value"]);

export interface SanitizeResult {
	rows: unknown[];
	/** 被剔除的敏感列名 */
	strippedColumns: string[];
}

export function sanitizeRows(rows: unknown[]): SanitizeResult {
	const stripped = new Set<string>();
	const kept: unknown[] = [];
	for (const row of rows) {
		if (!row || typeof row !== "object") { kept.push(row); continue; }
		const record = row as Record<string, unknown>;
		const out: Record<string, unknown> = {};
		for (const [key, value] of Object.entries(record)) {
			if (SENSITIVE_COLUMN_NAMES.has(key.toLowerCase())) { stripped.add(key); continue; }
			out[key] = value;
		}
		kept.push(out);
	}
	return { rows: kept, strippedColumns: [...stripped] };
}
