#!/usr/bin/env node
/**
 * 路线 A 批次 3(机械部分):删掉 tenantId 形参、对应的调用实参、接口/对象的 tenantId/tenant_id 成员。
 * 用法:node scripts/routeA-strip-ids.mjs [--write]
 */
import { readdirSync, readFileSync, statSync, writeFileSync } from "node:fs";
import path from "node:path";
import ts from "typescript";

const write = process.argv.includes("--write");
const ROOTS = ["backend", "3party", "tools", "tools_system"];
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

const fileList = ROOTS.flatMap((r) => walk(r)).map((f) => f.split(path.sep).join("/"));
const fileSet = new Set(fileList.map((f) => path.resolve(f).toLowerCase()));

const cfgPath = path.resolve("backend/tsconfig.json");
const cfgRaw = ts.readConfigFile(cfgPath, ts.sys.readFile);
const parsed = ts.parseJsonConfigFileContent(cfgRaw.config ?? {}, ts.sys, path.dirname(cfgPath));
const options = { ...parsed.options, noEmit: true, skipLibCheck: true, allowJs: false, incremental: false, composite: false };

const program = ts.createProgram(fileList.map((f) => path.resolve(f)), options);
const checker = program.getTypeChecker();

/** 集合:声明节点 → 需要删除的形参下标 */
const paramIdx = new Map();
const isTenantParam = (p) => ts.isIdentifier(p.name) && p.name.text === "tenantId";

function collect(sf) {
	const visit = (node) => {
		if (ts.isFunctionLike(node) && node.parameters) {
			const idx = [];
			node.parameters.forEach((p, i) => { if (isTenantParam(p)) idx.push(i); });
			if (idx.length) paramIdx.set(node, idx);
		}
		ts.forEachChild(node, visit);
	};
	visit(sf);
}

for (const sf of program.getSourceFiles()) {
	if (sf.isDeclarationFile) continue;
	if (!fileSet.has(path.resolve(sf.fileName).toLowerCase())) continue;
	collect(sf);
}

const NAME_RE = /^(tenantId|tenant_id)$/;

function listEditsFor(node, list) {
	const items = [...list];
	const i = items.indexOf(node);
	if (i < 0) return null;
	if (items.length === 1) return { start: node.getStart(), end: node.getEnd() };
	if (i < items.length - 1) return { start: node.getStart(), end: items[i + 1].getStart() };
	return { start: items[i - 1].getEnd(), end: node.getEnd() };
}

const perFile = new Map(); // file → edits[]
const skip = new Set([
	"backend/services/sql-policy.ts", "backend/services/sql-policy.test.ts",
	"backend/db/tenant-guard.ts", "backend/db/tenant-guard.test.ts",
	"backend/db/table-usage-audit.ts", "backend/db/table-usage-audit.test.ts",
	"backend/services/tenant-context.ts", "backend/services/tenant-context.test.ts",
]);
const addEdit = (sf, e) => {
	const key = path.resolve(sf.fileName).toLowerCase();
	if (!perFile.has(key)) perFile.set(key, { sf, edits: [] });
	perFile.get(key).edits.push(e);
};

for (const sf of program.getSourceFiles()) {
	if (sf.isDeclarationFile) continue;
	const rel = path.relative(process.cwd(), sf.fileName).split(path.sep).join("/");
	if (!fileSet.has(path.resolve(sf.fileName).toLowerCase())) continue;
	if (skip.has(rel)) continue;

	const visit = (node) => {
		// 形参
		if (ts.isFunctionLike(node) && node.parameters) {
			const idxs = paramIdx.get(node);
			if (idxs) {
				for (const i of idxs) {
					const e = listEditsFor(node.parameters[i], node.parameters);
					if (e) addEdit(sf, { ...e, note: "param" });
				}
			}
		}
		// 接口/类成员、对象字面量属性、解构绑定
		if ((ts.isPropertySignature(node) || ts.isPropertyDeclaration(node) || ts.isPropertyAssignment(node)) && node.name && ts.isIdentifier(node.name) && NAME_RE.test(node.name.text)) {
			const parent = node.parent;
			const list = parent && "members" in parent && parent.members ? parent.members
				: parent && "properties" in parent && parent.properties ? parent.properties : null;
			if (list) { const e = listEditsFor(node, list); if (e) addEdit(sf, { ...e, note: "member:" + node.name.text }); }
		}
		if (ts.isShorthandPropertyAssignment(node) && NAME_RE.test(node.name.text)) {
			const parent = node.parent;
			if (parent && "properties" in parent && parent.properties) {
				const e = listEditsFor(node, parent.properties);
				if (e) addEdit(sf, { ...e, note: "shorthand" });
			}
		}
		if (ts.isBindingElement(node) && ts.isIdentifier(node.name) && NAME_RE.test(node.name.text)) {
			const parent = node.parent;
			if (parent && "elements" in parent && parent.elements) {
				const e = listEditsFor(node, parent.elements);
				if (e) addEdit(sf, { ...e, note: "binding" });
			}
		}
		// 调用实参:被调函数的 tenantId 形参被删掉 → 对应实参同步删掉
		if (ts.isCallExpression(node) || ts.isNewExpression(node)) {
			const sig = checker.getResolvedSignature(node);
			const decl = sig && sig.declaration;
			const idxs = decl && paramIdx.get(decl);
			if (idxs && node.arguments) {
				const args = [...node.arguments];
				for (const i of [...idxs].sort((a, b) => b - a)) {
					if (i >= args.length) continue;
					if (args.length === 1) addEdit(sf, { start: args[0].getStart(), end: args[0].getEnd(), note: "arg-only" });
					else if (i < args.length - 1) addEdit(sf, { start: args[i].getStart(), end: args[i + 1].getStart(), note: "arg" });
					else addEdit(sf, { start: args[i - 1].getEnd(), end: args[i].getEnd(), note: "arg-last" });
				}
			}
		}
		ts.forEachChild(node, visit);
	};
	visit(sf);
}

let filesChanged = 0, total = 0;
for (const { sf, edits } of perFile.values()) {
	let out = sf.text;
	const sorted = edits.sort((a, b) => b.start - a.start || b.end - a.end);
	let cursor = Infinity;
	for (const e of sorted) {
		if (e.end > cursor) continue;
		out = out.slice(0, e.start) + out.slice(e.end);
		cursor = e.start;
	}
	if (out === sf.text) continue;
	filesChanged++; total += sorted.length;
	if (write) writeFileSync(sf.fileName, out, "utf8");
	else console.log(`[dry] ${sf.fileName}: ${sorted.length} 处`);
}
console.log(`\n文件 ${filesChanged} 个,编辑 ${total} 处${write ? "(已写入)" : "(dry-run)"}`);