interface ToolContext { db: any; }

/** 图表规模上限:option 是模型给的任意对象,不设限时能把浏览器拖死(也把 agent_events 撑爆)。 */
const MAX_OPTION_BYTES = 200_000;
const MAX_SERIES = 20;
const MAX_SERIES_POINTS = 2000;
const MAX_DATASET_ROWS = 5000;

function seriesOf(option: Record<string, unknown>): Array<Record<string, unknown>> {
	return Array.isArray(option.series) ? (option.series as Array<Record<string, unknown>>) : [];
}

/** 校验图表配置的规模;返回非空表示应当拒绝(附原因)。 */
export function chartOptionViolation(option: Record<string, unknown>): string | undefined {
	const series = seriesOf(option);
	if (series.length > MAX_SERIES) return `图表系列过多(${series.length} > ${MAX_SERIES}),请合并或拆分后再出图。`;
	for (const s of series) {
		if (Array.isArray(s.data) && s.data.length > MAX_SERIES_POINTS) {
			return `单个系列的数据点过多(${s.data.length} > ${MAX_SERIES_POINTS}),请先聚合或只画要点。`;
		}
	}
	const dataset = option.dataset as { source?: unknown } | undefined;
	if (dataset && Array.isArray(dataset.source) && dataset.source.length > MAX_DATASET_ROWS) {
		return `dataset 行数过多(${dataset.source.length} > ${MAX_DATASET_ROWS}),请先聚合再出图。`;
	}
	let json = "";
	try {
		json = JSON.stringify(option);
	} catch {
		return "图表配置无法序列化(可能包含循环引用或非 JSON 值)。";
	}
	if (json.length > MAX_OPTION_BYTES) return `图表配置过大(${Math.round(json.length / 1024)}KB > ${Math.round(MAX_OPTION_BYTES / 1024)}KB),请精简 series/dataset。`;
	return undefined;
}

/**
 * 生成 ECharts 配置,供前端 ECharts 组件原样渲染(任意图表类型)。
 * - 推荐:直接传 option(完整 ECharts 配置),模型想画什么图就画什么图(柱状/折线/饼图/漏斗/散点/雷达/桑基等);
 * - 兼容:传 type/title/categories/series 由工具按常见形态组装。
 * details 只回摘要(类型/系列数/数据点数),不再回整份 option:前端只解析正文里的围栏文本,
 * 回一份完整 option 只会让流式载荷与 agent_events 各多存一份。
 */
export function execute(_ctx: ToolContext, params: any) {
	const title = String(params?.title ?? "").trim();
	let option: Record<string, unknown>;

	if (params?.option && typeof params.option === "object" && !Array.isArray(params.option)) {
		// 透传模型给出的完整 ECharts 配置:不限制图表类型
		option = params.option as Record<string, unknown>;
		if (title && !option.title) option.title = { text: title };
	} else {
		const type = String(params?.type ?? "bar");
		const categories = Array.isArray(params?.categories) ? params.categories.map((c: unknown) => String(c)) : [];
		const rawSeries = Array.isArray(params?.series) ? params.series : [];
		if (rawSeries.length === 0) {
			return { content: [{ type: "text", text: "需要 series(一个或多个 {name, data}),或直接传 option 提供完整图表配置。" }] };
		}
		option = {
			title: title ? { text: title } : undefined,
			tooltip: { trigger: type === "pie" || type === "funnel" ? "item" : "axis" },
			legend: rawSeries.length > 1 ? {} : undefined,
		};
		if (type === "funnel") {
			const names = categories.length ? categories : rawSeries[0].data.map((_: unknown, i: number) => `阶段${i + 1}`);
			const data = names.map((name: string, i: number) => ({ name, value: Number(rawSeries[0].data[i] ?? 0) }));
			option.tooltip = { trigger: "item", formatter: "{b}: {c} ({d}%)" };
			option.series = [{
				type: "funnel",
				left: "12%",
				top: 30,
				bottom: 20,
				width: "76%",
				minSize: "18%",
				sort: "descending",
				gap: 4,
				label: { show: true, position: "inside", formatter: "{b}: {c}" },
				data,
			}];
		} else if (type === "pie") {
			const names = categories.length ? categories : rawSeries[0].data.map((_: unknown, i: number) => `项${i + 1}`);
			const data = names.map((name: string, i: number) => ({ name, value: Number(rawSeries[0].data[i] ?? 0) }));
			option.series = [{ type: "pie", radius: "60%", data }];
		} else {
			// 直角坐标系类(bar/line/scatter 等):分类轴 + 数值轴 + 系列
			option.xAxis = { type: "category", data: categories };
			option.yAxis = { type: "value" };
			option.series = rawSeries.map((s: any) => ({
				name: String(s.name ?? "系列"),
				type,
				data: (Array.isArray(s.data) ? s.data : []).map((v: unknown) => Number(v ?? 0)),
			}));
		}
	}

	const violation = chartOptionViolation(option);
	if (violation) return { content: [{ type: "text", text: violation }] };

	const json = JSON.stringify(option);
	const text = `${title ? `### ${title}\n` : ""}` + "```echarts\n" + json + "\n```";
	const series = seriesOf(option);
	const chartType = (series[0]?.type as string | undefined) ?? "custom";
	const points = series.reduce((sum, s) => sum + (Array.isArray(s.data) ? s.data.length : 0), 0);
	return { content: [{ type: "text", text }], details: { type: chartType, seriesCount: series.length, points } };
}