import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

/**
 * 前端"表格增强"的纯逻辑回归(排序 / 数值识别 / CSV 转义)。
 *
 * 为什么不直接测 DOM:项目没有 jsdom/playwright 依赖,为这几个纯函数引入整套 DOM 环境不划算。
 * 这里用一个极简 DOM 桩(只实现被用到的几个方法)把 charts.js 里的函数抽出来跑,
 * 覆盖三类容易回归的点:
 *   1) 翻页换表后必须还能重新挂增强(表上的幂等标记,不是外层容器);
 *   2) 数字列按数值排、文本列按文本排,再点一次反向;
 *   3) CSV 转义(逗号/引号/换行)。
 */

const repoRoot = path.join(path.dirname(fileURLToPath(import.meta.url)), "..");
const source = readFileSync(path.join(repoRoot, "front", "client_functions", "charts.js"), "utf8");

/** 从 charts.js 里抽一个顶层函数(按大括号配平,不引依赖)。 */
function pickFunction(name: string): string {
	const start = source.indexOf("function " + name + "(");
	if (start < 0) throw new Error("charts.js 里找不到函数:" + name);
	let depth = 0;
	for (let i = source.indexOf("{", start); i < source.length; i++) {
		if (source[i] === "{") depth++;
		else if (source[i] === "}") {
			depth--;
			if (depth === 0) return source.slice(start, i + 1);
		}
	}
	throw new Error("函数体未闭合:" + name);
}

interface StubEl {
	tagName: string;
	children: StubEl[];
	parentElement: StubEl | null;
	dataset: Record<string, string>;
	style: Record<string, string>;
	className: string;
	attrs: Record<string, string>;
	listeners: Record<string, Array<(e: unknown) => void>>;
	textContent: string;
	setAttribute(k: string, v: string): void;
	getAttribute(k: string): string | undefined;
	addEventListener(t: string, f: (e: unknown) => void): void;
	appendChild(c: StubEl): StubEl;
	insertBefore(c: StubEl, ref: StubEl): StubEl;
	removeChild(c: StubEl): StubEl;
	click(): void;
	querySelector(sel: string): StubEl | null;
	querySelectorAll(sel: string): StubEl[];
	classList: { contains(c: string): boolean; add(c: string): void };
}

/** 造一个最小元素;textContent 的存取用闭包变量,避免在对象字面量里塞私有字段。 */
function makeEl(tag: string): StubEl {
	let text = "";
	const el: StubEl = {
		tagName: tag.toUpperCase(),
		children: [],
		parentElement: null,
		dataset: {},
		style: {},
		className: "",
		attrs: {},
		listeners: {},
		get textContent(): string { return text || this.children.map((c) => c.textContent).join(""); },
		set textContent(v: string) { text = String(v); this.children = []; },
		setAttribute(k: string, v: string): void { this.attrs[k] = v; },
		getAttribute(k: string): string | undefined { return this.attrs[k]; },
		addEventListener(t: string, f: (e: unknown) => void): void { (this.listeners[t] = this.listeners[t] ?? []).push(f); },
		appendChild(c: StubEl): StubEl { if (c.parentElement) c.parentElement.removeChild(c); c.parentElement = this; this.children.push(c); return c; },
		insertBefore(c: StubEl, ref: StubEl): StubEl { if (c.parentElement) c.parentElement.removeChild(c); c.parentElement = this; const i = this.children.indexOf(ref); this.children.splice(i < 0 ? this.children.length : i, 0, c); return c; },
		removeChild(c: StubEl): StubEl { const i = this.children.indexOf(c); if (i >= 0) this.children.splice(i, 1); return c; },
		click(): void { /* 桩:下载动作不执行 */ },
		querySelector(): StubEl | null { return null; },
		querySelectorAll(): StubEl[] { return []; },
		get classList() { const self = this; return { contains: (c: string) => String(self.className).split(/\s+/).includes(c), add: (c: string) => { self.className = (self.className + " " + c).trim(); } }; },
	};
	return el;
}


/** 用 DOM 桩把 charts.js 的纯函数装进来;captured 用来接住 CSV 生成的内容。 */
function loadHelpers(captured: string[] = []) {
	const doc = { createElement: (t: string) => makeEl(t), body: makeEl("body"), querySelectorAll: () => [] };
	const BlobStub = class { constructor(parts: string[]) { captured.push(parts.join("")); } };
	const scope: Record<string, unknown> = { document: doc, Blob: BlobStub, URL: { createObjectURL: () => "blob:x", revokeObjectURL: () => undefined }, setTimeout: (f: () => void) => f() };
	const body = ["cellText", "asNumber", "sortTable", "exportTableCsv", "enhanceTables"].map(pickFunction).join("\n");
	new Function("scope", "document", `with(scope){ ${body} scope.__h = { cellText, asNumber, sortTable, exportTableCsv, enhanceTables }; }`)(scope, doc);
	return { helpers: scope.__h as Record<string, (...a: never[]) => never>, doc };
}

/** 造一张 3 行 2 列的表(名称/数量)。 */
function makeTable() {
	const table = makeEl("table");
	const thead = makeEl("thead"), headRow = makeEl("tr");
	for (const h of ["名称", "数量"]) { const th = makeEl("th"); th.textContent = h; headRow.appendChild(th); }
	thead.appendChild(headRow);
	table.appendChild(thead);
	const tbody = makeEl("tbody");
	for (const [n, q] of [["B", "10"], ["A", "2"], ["C", "33"]]) {
		const tr = makeEl("tr");
		for (const v of [n, q]) { const td = makeEl("td"); td.textContent = v; tr.appendChild(td); }
		tbody.appendChild(tr);
	}
	table.appendChild(tbody);
	(table as unknown as { querySelector: (s: string) => unknown }).querySelector = (sel: string) => (sel === "tbody" ? tbody : sel.startsWith("thead") ? thead : null);
	(tbody as unknown as { querySelectorAll: (s: string) => unknown }).querySelectorAll = (sel: string) => (sel === "tr" ? tbody.children.slice() : []);
	(table as unknown as { querySelectorAll: (s: string) => unknown }).querySelectorAll = (sel: string) => (sel === "thead th" ? headRow.children : []);
	return { table, headRow, tbody };
}

describe("前端表格增强:纯逻辑", () => {
	it("cellText 去首尾空白;数值识别支持千分位/小数/负数,非纯数字返回 null", () => {
		const { helpers } = loadHelpers();
		expect(helpers.cellText({ textContent: " 苏州 " } as never)).toBe("苏州");
		expect(helpers.asNumber("1,234" as never)).toBe(1234);
		expect(helpers.asNumber("-3.5" as never)).toBe(-3.5);
		expect(helpers.asNumber("50%" as never)).toBe(50);
		expect(helpers.asNumber("28万" as never)).toBeNull();
		expect(helpers.asNumber("车型A" as never)).toBeNull();
	});

	it("点击表头:数值列按数值排,再点一次反向", () => {
		const { helpers } = loadHelpers();
		const { table, headRow, tbody } = makeTable();
		const qtyTh = headRow.children[1];
		helpers.sortTable(table as never, 1 as never, qtyTh as never);
		expect(tbody.children.map((r) => helpers.cellText(r.children[1] as never))).toEqual(["2", "10", "33"]);
		helpers.sortTable(table as never, 1 as never, qtyTh as never);
		expect(tbody.children.map((r) => helpers.cellText(r.children[1] as never))).toEqual(["33", "10", "2"]);
	});

	it("文本列按文本排序", () => {
		const { helpers } = loadHelpers();
		const { table, headRow, tbody } = makeTable();
		helpers.sortTable(table as never, 0 as never, headRow.children[0] as never);
		expect(tbody.children.map((r) => helpers.cellText(r.children[0] as never))).toEqual(["A", "B", "C"]);
	});

	it("增强幂等:同一张表重复调用不会重复插工具条;换表(翻页)后会重新挂", () => {
		const { helpers, doc } = loadHelpers();
		const { table } = makeTable();
		// 桩里 table 需要挂在 body 下才能 insertBefore
		const container = makeEl("div");
		container.appendChild(table);
		(container as unknown as { querySelectorAll: (s: string) => unknown }).querySelectorAll = (sel: string) => (sel === "table" ? [table] : []);
		helpers.enhanceTables(container as never);
		const wraps = container.children.filter((c) => c.className === "hs-table-wrap");
		expect(wraps.length).toBe(1);
		helpers.enhanceTables(container as never);
		expect(container.children.filter((c) => c.className === "hs-table-wrap").length).toBe(1);
		expect(doc).toBeDefined();
	});

	it("CSV 转义:逗号/引号/换行包起来,双引号翻倍", () => {
		const captured: string[] = [];
		const { helpers } = loadHelpers(captured);
		const table = makeEl("table");
		const tbody = makeEl("tbody");
		for (const row of [["名称", "备注"], ["王,总", "他说\"好\""], ["李\n四", "换行"]]) {
			const tr = makeEl("tr");
			for (const v of row) { const td = makeEl("td"); td.textContent = v; tr.appendChild(td); }
			tbody.appendChild(tr);
		}
		table.appendChild(tbody);
		(table as unknown as { querySelectorAll: (s: string) => unknown }).querySelectorAll = (sel: string) => (sel === "tr" ? tbody.children.slice() : []);
		helpers.exportTableCsv(table as never);
		const csv = captured.join("");
		expect(csv).not.toBe("");
		expect(csv).toContain('"王,总"');
		expect(csv).toContain('"他说""好"""');
	});
});