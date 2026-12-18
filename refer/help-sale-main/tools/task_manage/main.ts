import { createTask, getTaskById, listTasks, setTaskStatus } from "../../backend/integrations_pi/tables/sales/tasks.js";
import { getVisibleCustomer } from "../../backend/integrations_pi/tables/crm/customers.js";
import { resolveCustomerByKeyOrName } from "../../backend/services/customer-resolve.js";
import { canSeeSalesRow } from "../../backend/services/data-scope-sql.js";
import type { DataScope } from "../../backend/services/routes/helpers.js";
import { config } from "../../backend/env.js";

interface ToolContext { db: any; scope: DataScope; }

export function execute(ctx: ToolContext, params: any) {
	const op = params?.op ?? "list";
	if (op === "create") {
		const customerKey = String(params.customerKey ?? params.customerName ?? "").trim();
		const action = String(params.action ?? "").trim();
		if (!customerKey || !action) return { content: [{ type: "text", text: "创建任务需要 customerKey(或客户姓名)与 action。" }] };
		if (params.dueAt != null && !Number.isFinite(Date.parse(String(params.dueAt)))) {
			return { content: [{ type: "text", text: `dueAt 不是有效日期:${params.dueAt}` }] };
		}
		// 先按当前 scope 校验客户可见性(denySales 一律不可见,member 客户须有属于本销售的会话)
		if (!getVisibleCustomer(ctx.db, customerKey, ctx.scope)) {
			return { content: [{ type: "text", text: "未找到该客户。" }] };
		}
		const row = resolveCustomerByKeyOrName(ctx.db, customerKey);
		const task = createTask(ctx.db, {
			customerId: row.id,
			action,
			dueAt: params.dueAt ? String(params.dueAt) : undefined,
			// createTask 支持 salesId;非 admin 时把新任务绑定到当前销售身份(admin 不强制)
			salesId: ctx.scope.all ? undefined : ctx.scope.salesId,
		});
		return { content: [{ type: "text", text: `已创建任务:${task.action}` }], details: task };
	}
	if (op === "complete") {
		const taskId = String(params.taskId ?? "");
		// 先取归属再校验,不可见统一返回「未找到该任务」,不暴露"存在但无权限"
		const owned = getTaskById(ctx.db, taskId);
		if (!owned || !canSeeSalesRow(ctx.scope, owned.salesId)) {
			return { content: [{ type: "text", text: "未找到该任务。" }] };
		}
		const task = setTaskStatus(ctx.db, taskId, "done");
		return { content: [{ type: "text", text: task ? `已完成任务:${task.action}` : "未找到该任务。" }], details: task };
	}
	// 铁律:denySales 显式短路,绝不把 undefined salesId 传给仓储(会退化成 WHERE 1=1 查全表)
	if (ctx.scope.denySales) {
		return { content: [{ type: "text", text: "暂无任务。" }], details: { tasks: [] } };
	}
	const rows = listTasks(ctx.db, {
		status: params.status === "done" ? "done" : "pending",
		limit: params.limit ?? config.agentListLimit,
		salesId: ctx.scope.all ? undefined : ctx.scope.salesId,
	});
	return {
		content: [{ type: "text", text: rows.length ? rows.map((t: any) => `${t.customerName ?? t.customerKey ?? "未知"} | ${t.action} | ${t.dueAt ?? "无期限"} | ${t.status}`).join("\n") : "暂无任务。" }],
		details: { tasks: rows },
	};
}
