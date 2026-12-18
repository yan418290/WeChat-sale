#!/usr/bin/env node
/**
 * 路线 A 批次 1+2:删掉 SQL 里的租户条件与 INSERT 的 tenant_id 列,并同步删掉对应实参。
 * 只读试运行:node scripts/routeA-strip-sql.mjs
 * 真正改写:node scripts/routeA-strip-sql.mjs --write
 */
import { readdirSync, readFileSync, statSync, writeFileSync } from "node:fs";
import path from "node:path";
import ts from "typescript";

const write = process.argv.includes("--write");
const roots = ["backend", "3party", "tools_system", "tools"];
const skipDirs = new Set(["node_modules", ".git", "dist", "build"]);

function walk(dir, out = []) {
	let entries = [];
	try { entries = readdirSync(dir); } catch { return out; }
	for (const entry of entries) {
		if (skipDirs.has(entry)) continue;
		const full = path.join(dir, entry);
		let st;
		try { st = statSync(full); } catch { continue; }
		if (st.isDirectory()) walk(full, out);
		else if (/\.(ts|mts)$/.test(entry) && !entry.endsWith(".d.ts")) out.push(full);
	}
	return out;
}

const files = roots.flatMap((r) => walk(r));

/** SQL 里 '?' 的下标(跳过字符串字面量、注释)。 */
function questionIndices(text) {
	const out = [];
	let i = 0, inS = false;
	while (i < text.length) {
		const c = text[i];
		if (inS) {
			if (c === "'") { if (text[i + 1] === "'") { i += 2; continue; } inS = false; }
			i++; continue;
		}
		if (c === "'") { inS = true; i++; continue; }
		if (c === "-" && text[i + 1] === "-") { const nl = text.indexOf("\n", i); i = nl < 0 ? text.length : nl; continue; }
		if (c === "/" && text[i + 1] === "*") { const end = text.indexOf("*/", i); i = end < 0 ? text.length : end + 2; continue; }
		if (c === "?") out.push(i);
		i++;
	}
	return out;
}

/** 在文本里找与 pos 处的 '(' 配对的 ')';返回其下标或 -1。 */
function matchParen(text, openIdx) {
	let depth = 0, inS = false;
	for (let i = openIdx; i < text.length; i++) {
		const c = text[i];
		if (inS) {
			if (c === "'") { if (text[i + 1] === "'") { i++; continue; } inS = false; }
			continue;
		}
		if (c === "'") { inS = true; continue; }
		if (c === "(") depth++;
		else if (c === ")") { depth--; if (depth === 0) return i; }
	}
	return -1;
}

/** 按逗号切分(忽略括号内与字符串内的逗号);返回 [{start,end,text}] 相对 base 的绝对下标。 */
function splitTop(text, base, from, to) {
	const items = [];
	let start = from, depth = 0, inS = false;
	for (let i = from; i < to; i++) {
		const c = text[i];
		if (inS) {
			if (c === "'") { if (text[i + 1] === "'") { i++; continue; } inS = false; }
			continue;
		}
		if (c === "'") { inS = true; continue; }
		if (c === "(") depth++;
		else if (c === ")") depth--;
		else if (c === "," && depth === 0) { items.push({ start, end: i, text: text.slice(start, i) }); start = i + 1; }
	}
	if (to > start || items.length > 0) items.push({ start, end: to, text: text.slice(start, to) });
	return items.map((it) => ({ start: base + it.start, end: base + it.end, text: it.text }));
}

/** 从 item 列表里删掉第 k 项(连带一个逗号)。 */
function itemDeleteSpan(items, k) {
	if (k < 0 || k >= items.length) return null;
	if (k === 0 && items.length > 1) {
		const lead = (items[1].text.match(/^\s*/) ?? [""])[0].length;
		return [items[0].start, items[1].start + lead];
	}
	return k > 0 ? [items[k - 1].end, items[k].end] : [items[0].start, items[0].end];
}

const COND_RE = /(?:[A-Za-z_]\w*\s*\.\s*)?tenant_id\s*(?:=|<>|!=|>=|<=|>|<|\bNOT\s+IN\b|\bIN\b|\bLIKE\b)\s*(?:\(\s*(?:\?\s*,\s*)*\?\s*\)|\?|:[A-Za-z_]\w*|'(?:[^']|'')*')/gi;
const LINK_RE = /(?:[A-Za-z_]\w*\s*\.\s*)tenant_id\s*=\s*(?:[A-Za-z_]\w*\s*\.\s*)tenant_id/gi;

/** 规划一段 SQL 的删除区间,返回 {spans, removedQ}. */
function planSql(text) {
	const spans = [];
	const notes = [];

	// INSERT 列清单 / VALUES / ON CONFLICT
	const insRe = /INSERT\s+(?:OR\s+\w+\s+)?(?:IGNORE\s+)?INTO\s+(?:`?[A-Za-z_]\w*`?)\s*\(/gi;
	let m;
	while ((m = insRe.exec(text))) {
		const open = m.index + m[0].length - 1;
		const close = matchParen(text, open);
		if (close < 0) continue;
		const cols = splitTop(text, 0, open + 1, close);
		const k = cols.findIndex((c) => /^\s*`?tenant_id`?\s*$/i.test(c.text));
		if (k < 0) continue;
		const cs = itemDeleteSpan(cols, k);
		if (cs) spans.push({ start: cs[0], end: cs[1], note: "insert-cols" });
		const vm = /VALUES\s*\(/i.exec(text.slice(close));
		if (vm) {
			const vOpen = close + vm.index + vm[0].length - 1;
			const vClose = matchParen(text, vOpen);
			if (vClose > 0) {
				const vals = splitTop(text, 0, vOpen + 1, vClose);
				if (vals.length === cols.length) {
					const vs = itemDeleteSpan(vals, k);
					if (vs) spans.push({ start: vs[0], end: vs[1], note: "insert-vals" });
				} else {
					notes.push(`INSERT 列数(${cols.length})与取值数(${vals.length})不一致,未删 VALUES`);
				}
			}
		}
		insRe.lastIndex = close;
	}

	// ON CONFLICT(tenant_id, ...)
	const ocRe = /ON\s+CONFLICT\s*\(/gi;
	while ((m = ocRe.exec(text))) {
		const open = m.index + m[0].length - 1;
		const close = matchParen(text, open);
		if (close < 0) continue;
		const cols = splitTop(text, 0, open + 1, close);
		const k = cols.findIndex((c) => /^\s*`?tenant_id`?\s*$/i.test(c.text));
		if (k >= 0) {
			const cs = itemDeleteSpan(cols, k);
			if (cs) spans.push({ start: cs[0], end: cs[1], note: "on-conflict" });
		}
		ocRe.lastIndex = close;
	}

	// 条件谓词
	COND_RE.lastIndex = 0;
	while ((m = COND_RE.exec(text))) {
		const s = m.index, e = m.index + m[0].length;
		const prev = text.slice(0, s);
		const next = text.slice(e);
		const nextConn = /^\s*(AND|OR)\b/i.exec(next);
		const prevConn = /(?:\bAND\b|\bOR\b)\s*$/i.exec(prev);
		const prevWhere = /\bWHERE\s*$/i.exec(prev);
		const otherCondAfter = /^\s*(AND|OR)\b/i.test(next);
		if (nextConn) {
			spans.push({ start: s, end: e + nextConn[0].length, note: "cond+next" });
		} else if (prevConn) {
			const tail = prev.length - (prevConn[0].length);
			spans.push({ start: tail, end: e, note: "prev+cond" });
		} else if (prevWhere) {
			spans.push({ start: prev.length - prevWhere[0].length, end: e, note: "where+cond" });
		} else {
			notes.push(`无法定位连接词的租户条件:${JSON.stringify(m[0].slice(0, 60))}`);
		}
		void otherCondAfter;
	}

	// 同租户等值 JOIN(a.tenant_id = b.tenant_id)
	LINK_RE.lastIndex = 0;
	while ((m = LINK_RE.exec(text))) {
		const s = m.index, e = m.index + m[0].length;
		const prev = text.slice(0, s);
		const next = text.slice(e);
		const prevAnd = /(?:\bAND\b|\bOR\b)\s*$/i.exec(prev);
		const nextAnd = /^\s*(AND|OR)\b/i.exec(next);
		if (prevAnd) spans.push({ start: prev.length - prevAnd[0].length, end: e, note: "prev+link" });
		else if (nextAnd) spans.push({ start: s, end: e + nextAnd[0].length, note: "link+next" });
		else notes.push(`无法定位连接词的租户 JOIN:${JSON.stringify(m[0].slice(0, 60))}`);
	}

	// 去掉重叠区间
	spans.sort((a, b) => a.start - b.start || a.end - b.end);
	const merged = [];
	for (const sp of spans) {
		const last = merged[merged.length - 1];
		if (last && sp.start <= last.end) { last.end = Math.max(last.end, sp.end); continue; }
		merged.push({ ...sp });
	}

	const qs = questionIndices(text);
	const removedQ = [];
	qs.forEach((q, idx) => { if (merged.some((sp) => q >= sp.start && q < sp.end)) removedQ.push(idx); });
	return { spans: merged, removedQ, notes };
}
const SKIP = new Set([
	"backend/services/sql-policy.ts", "backend/services/sql-policy.test.ts",
	"backend/db/tenant-guard.ts", "backend/db/tenant-guard.test.ts",
	"backend/db/table-usage-audit.ts", "backend/db/table-usage-audit.test.ts",
	"backend/services/tenant-context.ts", "backend/services/tenant-context.test.ts",
	"backend/db/migrate.ts", "backend/db/mysql/translate.ts", "backend/db/mysql/translate.test.ts",
].map((p) => p.split("/").join(path.sep)));

/** 拆出模板串/普通串的字面量分片(返回绝对下标区间)。 */
function literalParts(sf, node) {
	const raw = sf.text.slice(node.getStart(sf), node.getEnd());
	const base = node.getStart(sf);
	const out = [];
	if (!ts.isTemplateExpression(node)) {
		out.push({ start: base + 1, end: node.getEnd() - 1, text: raw.slice(1, -1) });
		return out;
	}
	// 模板串:自己扫 ${...}(需处理嵌套花括号与字符串)
	let i = 1, start = 1;
	const push = (s, e) => out.push({ start: base + s, end: base + e, text: raw.slice(s, e) });
	while (i < raw.length) {
		const c = raw[i];
		if (c === "\\") { i += 2; continue; }
		if (c === "`") break;
		if (c === "$" && raw[i + 1] === "{") {
			push(start, i);
			let depth = 1, inS = false, inT = false;
			i += 2;
			while (i < raw.length && depth > 0) {
				const d = raw[i];
				if (inS) { if (d === "\\") { i += 2; continue; } if (d === "'") inS = false; i++; continue; }
				if (inT) { if (d === "\\") { i += 2; continue; } if (d === "`") inT = false; i++; continue; }
				if (d === "'") { inS = true; i++; continue; }
				if (d === "`") { inT = true; i++; continue; }
				if (d === "{") depth++;
				else if (d === "}") { depth--; if (depth === 0) { i++; break; } }
				i++;
			}
			start = i;
			continue;
		}
		i++;
	}
	push(start, raw.length - 1);
	return out;
}

const METHODS = new Set(["run", "get", "all", "iterate"]);

function planFor(sf, expr) {
	const parts = literalParts(sf, expr);
	let offset = 0;
	const chunkEdits = [];
	const removedQ = [];
	const notes = [];
	for (const part of parts) {
		const qCount = questionIndices(part.text).length;
		const plan = planSql(part.text);
		if (plan.spans.length > 0) {
			let nt = part.text;
			for (const sp of [...plan.spans].sort((a, b) => b.start - a.start)) nt = nt.slice(0, sp.start) + nt.slice(sp.end);
			// 删除留下的连续空格:单行 SQL 直接折叠(多行保留缩进)
			nt = nt.replace(/([^\s])[ \t]{2,}(?=[^\s])/g, "$1 ");
			chunkEdits.push({ start: part.start, end: part.end, text: nt, note: "sql" });
		}
		for (const q of plan.removedQ) removedQ.push(offset + q);
		for (const n of plan.notes) notes.push(n);
		offset += qCount;
	}
	return { parts, chunkEdits, removedQ, notes };
}

function calleeName(expr) {
	if (ts.isPropertyAccessExpression(expr) && ts.isIdentifier(expr.name)) return expr.name.text;
	if (ts.isElementAccessExpression(expr) && expr.argumentExpression && ts.isStringLiteral(expr.argumentExpression)) return expr.argumentExpression.text;
	return undefined;
}

function processFile(file) {
	const key = file.split("/").join(path.sep);
	if (SKIP.has(key)) return null;
	const text = readFileSync(file, "utf8");
	if (!/tenant_id/i.test(text)) return null;
	const sf = ts.createSourceFile(file, text, ts.ScriptTarget.ESNext, true, ts.ScriptKind.TS);
	const edits = [];
	const reports = [];

	const prepareByNode = new Map();
	const bindingPlan = new Map();

	const visit = (node) => {
		if (ts.isCallExpression(node) && calleeName(node.expression) === "prepare" && node.arguments.length > 0) {
			const arg = node.arguments[0];
			if (ts.isStringLiteral(arg) || ts.isNoSubstitutionTemplateLiteral(arg) || ts.isTemplateExpression(arg)) {
				const plan = planFor(sf, arg);
				if (plan.chunkEdits.length > 0 || plan.removedQ.length > 0) prepareByNode.set(node, plan);
			}
		}
		// const X = db.prepare(...) / this.x = db.prepare(...)
		if (ts.isVariableDeclaration(node) && node.initializer && ts.isCallExpression(node.initializer) && calleeName(node.initializer.expression) === "prepare" && ts.isIdentifier(node.name)) {
			const plan = prepareByNode.get(node.initializer);
			if (plan) bindingPlan.set(node.name.text, plan);
		}
		if (ts.isBinaryExpression(node) && node.operatorToken.kind === ts.SyntaxKind.EqualsToken && ts.isPropertyAccessExpression(node.left) && ts.isCallExpression(node.right) && calleeName(node.right.expression) === "prepare") {
			const plan = prepareByNode.get(node.right);
			if (plan) bindingPlan.set(node.left.getText(sf), plan);
		}
		ts.forEachChild(node, visit);
	};
	visit(sf);

	const applyPlan = (plan, callNode) => {
		if (!plan.removedQ.length) return;
		const args = callNode.arguments;
		if (args.length === 0) return;
		const idxs = [...new Set(plan.removedQ)].sort((a, b) => b - a);
		for (const i of idxs) {
			if (i >= args.length) { reports.push(`实参数不足:${callNode.getText(sf).slice(0, 80)}`); continue; }
			if (args.length === 1) edits.push({ start: args[0].getStart(sf), end: args[0].getEnd(), note: "arg-only" });
			else if (i < args.length - 1) edits.push({ start: args[i].getStart(sf), end: args[i + 1].getStart(), note: "arg" });
			else edits.push({ start: args[i - 1].getEnd(), end: args[i].getEnd(), note: "arg-last" });
		}
	};

	const visit2 = (node) => {
		if (ts.isCallExpression(node)) {
			const name = calleeName(node.expression);
			if (name && METHODS.has(name) && ts.isPropertyAccessExpression(node.expression)) {
				const target = node.expression.expression;
				let plan;
				if (ts.isCallExpression(target)) plan = prepareByNode.get(target);
				else if (ts.isIdentifier(target)) plan = bindingPlan.get(target.text);
				else if (ts.isPropertyAccessExpression(target)) plan = bindingPlan.get(target.getText(sf));
				if (plan) applyPlan(plan, node);
			}
		}
		ts.forEachChild(node, visit2);
	};
	visit2(sf);

	for (const plan of prepareByNode.values()) {
		for (const e of plan.chunkEdits) edits.push(e);
		for (const n of plan.notes) reports.push(n);
	}
	return { file, text, edits, reports, prepareCount: prepareByNode.size };
}

let changedFiles = 0, totalEdits = 0, unpaired = 0;
const allReports = [];
for (const file of files) {
	const res = processFile(file);
	if (!res) continue;
	// 未配对检查:有 chunkEdits(改了 SQL)但没有对应 run/get/all 的,提示人工复核
	let out = res.text;
	const edits = [...res.edits].sort((a, b) => b.start - a.start || b.end - a.end);
	let cursor = Infinity;
	for (const e of edits) {
		if (e.end > cursor) continue;
		out = out.slice(0, e.start) + (e.text ?? "") + out.slice(e.end);
		cursor = e.start;
	}
	if (out === res.text) continue;
	changedFiles++;
	totalEdits += edits.length;
	for (const r of res.reports) allReports.push(`${res.file}: ${r}`);
	if (write) writeFileSync(file, out, "utf8");
	else console.log(`[dry] ${res.file}: ${edits.length} 处`);
}
console.log(`\n文件 ${changedFiles} 个,编辑 ${totalEdits} 处${write ? "(已写入)" : "(dry-run,加 --write 才写)"}`);
if (allReports.length) {
	console.log(`\n需人工复核 ${allReports.length} 条:`);
	for (const r of allReports.slice(0, 80)) console.log("  " + r);
}
