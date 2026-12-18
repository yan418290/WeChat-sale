// tasks.ts(由 v1 routes/new_task.ts 迁移)
import type { FastifyInstance } from "fastify";
import { createTask, getTask, getTaskById, listTasks, setTaskStatus } from "../../integrations_pi/tables/sales/tasks.js";
import { dataScopeOf } from "./helpers.js";
import { canSeeSalesRow } from "../data-scope-sql.js";
import { config } from "../../env.js";
import type { RouteDeps } from "./helpers.js";

export function registerTaskRoutes(app: FastifyInstance, deps: RouteDeps): void {
	app.get<{ Querystring: { status?: string; due_before?: string; limit?: string } }>("/api/v1/tasks", async (request) => {
		const status = request.query.status as import("../../integrations_pi/tables/sales/tasks.js").TaskStatus | undefined;
		// 成员只看自己(按绑定的销售身份)的任务;管理员看全部
		const scope = dataScopeOf(deps.db, request);
		if (scope.denySales) return { tasks: [] };
		const tasks = listTasks(deps.db, {
			status,
			dueBefore: request.query.due_before,
			limit: Number(request.query.limit ?? 50),
			salesId: scope.salesId,
		});
		return { tasks };
	});

	app.patch<{ Params: { id: string } }>("/api/v1/tasks/:id/done", async (request, reply) => {
		const scope = dataScopeOf(deps.db, request);
		// denySales 一律拒绝(铁律:显式短路,绝不把 salesId: undefined 下传当成不过滤)
		if (scope.denySales) return reply.code(403).send({ error: "forbidden", message: "当前账号无权操作任务" });
		// 先取任务归属销售并做行级校验,通过才允许改状态,避免任意 id 越权改
		const owned = getTaskById(deps.db, request.params.id);
		if (!owned || !canSeeSalesRow(scope, owned.salesId)) return reply.code(404).send({ error: "task_not_found", message: "任务不存在" });
		const task = setTaskStatus(deps.db, request.params.id, "done");
		if (!task) return reply.code(404).send({ error: "task_not_found", message: "任务不存在" });
		void deps.reminders.remove(task.id);
		return { task };
	});

	app.get("/api/v1/reminders/overdue", async (request) => {
		const scope = dataScopeOf(deps.db, request);
		// denySales 一律返回空数组(铁律:显式短路)
		if (scope.denySales) return { overdue: [], generatedAt: new Date().toISOString() };
		const entries = await deps.reminders.due(Date.now(), config.remindersTakeLimit);
		const ids = entries.map((entry) => entry.taskId);
		// 非管理员:按销售归属过滤到期任务,避免把全库任务(含客户名)吐给店员;管理员保持原语义看全部
		const visibleIds = scope.all
			? ids
			: ids.filter((id) => {
					const owned = getTaskById(deps.db, id);
					return owned ? canSeeSalesRow(scope, owned.salesId) : false;
				});
		const overdue = visibleIds
			.map((id) => getTask(deps.db, id))
			.filter((task): task is NonNullable<typeof task> => !!task && task.status === "pending");
		return { overdue, generatedAt: new Date().toISOString() };
	});
}
