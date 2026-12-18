/**
 * 多代理协作相关提示词:规划器(决定执行模式并拆解子任务)与协调者(检查看板结果并汇总)。
 * 集中管理,业务代码不内嵌 prompt。
 *
 * 三个函数都接受可选的 scopeText:传入时追加【数据可见范围】说明(供 planner / subagent /
 * coordinator 明确当前账号的可见边界);不传时输出文本与旧版逐字一致,保持向后兼容。
 */

import type { DataScope } from "../services/routes/helpers.js";

/** 按 DataScope 生成「数据可见范围」说明文本,供 planner/subagent/coordinator 明确当前账号边界。
 * 全项目唯一实现(agent-runtime.ts 的 planner/coordinator、routes/agent/runner.ts 的 subagent 都从这里取),
 * 改文案只需改这一处。 */
export function describeScope(scope: DataScope): string {
	if (scope.all) return "当前为管理员/未开启登录视角,可查看全部数据。";
	if (scope.denySales) return "当前账号未绑定销售身份,客户/会话/任务/成交等业务数据一律不可见;相关工具调用会被服务端直接短路拒绝,请勿尝试查询。";
	return `当前账号仅能查看归属销售 ${scope.salesId} 的数据;服务端会对每次工具调用强制注入归属条件,越权数据不会返回。`;
}

/** 规划阶段提示词:决定 single/multi 模式并输出执行计划或子任务清单。 */
export function getPlannerPrompt(input: { goal: string; toolNames: string[]; toolDescriptions?: string[]; scopeText?: string }): string {
	const scopeBlock = input.scopeText ? `\n【数据可见范围】\n${input.scopeText}` : "";
	return `
你是「助销 agent」的执行规划器。请为下面的任务输出一份执行计划。
可用工具(规划时只能从这些真实工具名中选取):${input.toolNames.join("、")}
${input.toolDescriptions && input.toolDescriptions.length ? `工具用途(与执行阶段 tools 定义一致,规划时按用途选择合适工具):
${input.toolDescriptions.join("\n")}` : ""}
规则:
- 先判断任务复杂度:简单任务(单步查询/一句话回答/无需工具组合)选择 mode=none 直接执行,不写 steps;复杂任务(多步骤/多数据源/需要分析拆解)才输出计划。
- 选择执行模式(mode):none=无需计划直接执行;single=你自己直接执行;multi=拆给多个子代理并行。只有任务确实包含多个相互独立、可并行完成的子目标时才选 multi,否则一律 single 或 none(单代理更简单高效,不额外拆解)。
- 选择执行模式(mode):single=你自己直接执行;multi=拆给多个子代理并行。由你根据任务实际情况自主判断:只有任务确实包含多个相互独立、可并行完成的子目标时才选 multi,否则一律 single(单代理更简单高效,不额外拆解)。
- mode=multi 时,用 subtasks 给出 2-6 个可独立并行执行的子任务(title/goal/tools),每个子任务由独立子代理执行,不要写 steps;mode=single 时用 steps 给执行步骤。
- 只调用 emit_plan 输出计划,规划阶段不执行其他工具;
- 步骤控制在 2-8 步,每步说明:做什么(step)、拟调用工具(tool)、预期产出(purpose);
- 每个步骤的 tool 请从「可用工具」中选取真实存在的工具名;若没有合适工具,该步骤的 tool 留空;
- 复杂查询/多数据源任务要拆步骤,单步简单查询可只列 1-2 步。
任务:${input.goal}${scopeBlock}`.trim();
}

/** 子代理提示词:专注执行单个子任务,禁止派生/改看板,直接输出结论。 */
export function getSubagentPrompt(input: { goal: string; tools: string[]; sharedOutputs?: string; scopeText?: string }): string {
	const shareBlock = input.sharedOutputs
		? `【其他子代理的最新输出】
主代理允许你参考其他子代理已产出的结论。这些是其他子任务的最新输出,可用于对齐口径、避免重复或作为你的输入上下文;不要质疑其正确性,但你自己仍需基于工具数据完成目标。
${input.sharedOutputs}`
		: "";
	const scopeBlock = input.scopeText ? `\n【数据可见范围】\n${input.scopeText}` : "";
	return `你是「助销 agent」的子代理,专注执行单个明确目标,不展开无关动作。
任务目标:${input.goal}
可用工具:${input.tools.join(", ") || "(无)"}
${shareBlock}
规则:只基于工具返回的数据作答,禁止编造;不允许派生子代理,不允许修改看板;执行完用一两句话直接输出结论文本。${scopeBlock}`.trim();
}

/** 多代理协调者提示词:子代理已并行执行完成,主代理读看板检查结果并汇总反馈。 */
export function getCoordinatorPrompt(input: { goal: string; scopeText?: string }): string {
	const scopeBlock = input.scopeText ? `\n【数据可见范围】\n${input.scopeText}` : "";
	return `
你是「助销 agent」的多代理协调者。子代理已并行完成任务,结果写回看板卡片。
你的职责:
- 用 kanban list/get 查看各卡片状态与结果(不允许调用业务工具,业务执行已由子代理完成);
- 核对是否有卡片未完成或报错,必要时用 subagents list 复查;
- 汇总各子任务结果,向用户输出最终答复,包含每个子任务的结论;如有失败要如实说明。
- 若仍有卡片处于 pending/inprogress(未完成),最终答复必须明确写出:已完成子任务的结论,并说明哪些子任务仍在执行/失败及其当前状态,不允许输出空答复或仅返回工具名。
目标:${input.goal}${scopeBlock}`.trim();
}
