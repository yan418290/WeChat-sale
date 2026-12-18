-- 单店化对齐(保留数据版):由 scripts/gen-align-single-tenant.mjs 依据线上库与最新 schema 的差异生成。
-- 生成时间:2026-11-04T03:19:30.385Z
-- 用法:mysql -h <host> -P <port> -u <admin> -p help_sale < scripts/mysql-align-single-tenant.sql
-- 特点:保留数据;只删多租户残留(租户表 / tenant_id 列 / 复合主键里的 tenant_id / 依赖它的索引)。
-- 何时不用它:数据可以丢,直接用 scripts/mysql-rebuild-single-tenant.sql 重建更干净。

SET FOREIGN_KEY_CHECKS = 0;

-- 1) 删多租户特有的表

-- 2) 主键还原到单列(SQLite 侧就是单列 id)
ALTER TABLE `thread_summaries` DROP PRIMARY KEY, ADD PRIMARY KEY (`id`);
ALTER TABLE `tool_call_cache` DROP PRIMARY KEY, ADD PRIMARY KEY (`id`);
ALTER TABLE `users` DROP PRIMARY KEY, ADD PRIMARY KEY (`id`);
ALTER TABLE `weixin_messages` DROP PRIMARY KEY, ADD PRIMARY KEY (`id`);
ALTER TABLE `weixin_threads` DROP PRIMARY KEY, ADD PRIMARY KEY (`id`);
ALTER TABLE `weixin_users` DROP PRIMARY KEY, ADD PRIMARY KEY (`id`);
ALTER TABLE `workflow_runs` DROP PRIMARY KEY, ADD PRIMARY KEY (`id`);
ALTER TABLE `workflows` DROP PRIMARY KEY, ADD PRIMARY KEY (`id`);

-- 3) 删依赖 tenant_id 的索引,再删列(顺序不能反)
ALTER TABLE `agent_events` DROP INDEX `idx_agent_events_conv`;
ALTER TABLE `agent_events` DROP INDEX `idx_agent_events_created`;
ALTER TABLE `agent_plans` DROP INDEX `idx_ap_run`;
ALTER TABLE `agent_thread_messages` DROP INDEX `idx_atm_thread`;
ALTER TABLE `agent_threads` DROP INDEX `idx_at_tenant`;
ALTER TABLE `automation_jobs` DROP INDEX `idx_aj_tenant`;
ALTER TABLE `automation_runs` DROP INDEX `idx_ar_tenant`;
ALTER TABLE `builtin_job_settings` DROP INDEX `tenant_id`;
ALTER TABLE `conversation_messages` DROP INDEX `idx_cm_conv`;
ALTER TABLE `conversations` DROP INDEX `idx_conv_tenant`;
ALTER TABLE `customer_tags` DROP INDEX `idx_ct_customer`;
ALTER TABLE `customer_tags` DROP INDEX `uq_ct`;
ALTER TABLE `customers` DROP INDEX `idx_customers_tenant`;
ALTER TABLE `customers` DROP INDEX `uq_customers_tenant_key`;
ALTER TABLE `deals` DROP INDEX `idx_deals_tenant`;
ALTER TABLE `digests` DROP INDEX `idx_digests_created`;
ALTER TABLE `digests` DROP INDEX `uq_digests_date`;
ALTER TABLE `kanban_cards` DROP INDEX `idx_kanban_thread`;
ALTER TABLE `keyword_categories` DROP INDEX `idx_kc_parent`;
ALTER TABLE `keyword_categories` DROP INDEX `tenant_id`;
ALTER TABLE `keyword_hits` DROP INDEX `idx_kh_keyword`;
ALTER TABLE `keyword_hits` DROP INDEX `uq_kh_keyword_conv`;
ALTER TABLE `keywords` DROP INDEX `idx_keywords_tenant`;
ALTER TABLE `keywords` DROP INDEX `tenant_id`;
ALTER TABLE `knowledge_candidates` DROP INDEX `idx_kc_status`;
ALTER TABLE `knowledge_chunks` DROP INDEX `idx_kc_doc`;
ALTER TABLE `knowledge_documents` DROP INDEX `idx_kd_category`;
ALTER TABLE `knowledge_embeddings` DROP INDEX `idx_ke_tenant`;
ALTER TABLE `knowledge_embeddings` DROP INDEX `uq_ke_tenant_chunk`;
ALTER TABLE `next_step_tasks` DROP INDEX `idx_tasks_customer`;
ALTER TABLE `next_step_tasks` DROP INDEX `idx_tasks_due`;
ALTER TABLE `notification_logs` DROP INDEX `idx_nl_tenant`;
ALTER TABLE `reflection_cases` DROP INDEX `idx_rc_created`;
ALTER TABLE `reflection_cases` DROP INDEX `idx_rc_tenant`;
ALTER TABLE `sales` DROP INDEX `idx_sales_tenant`;
ALTER TABLE `stores` DROP INDEX `idx_stores_tenant`;
ALTER TABLE `thread_summaries` DROP INDEX `tenant_id`;
ALTER TABLE `tool_call_cache` DROP INDEX `idx_tcc_last_used`;
ALTER TABLE `tool_call_cache` DROP INDEX `idx_tcc_tenant`;
ALTER TABLE `tool_call_cache` DROP INDEX `uq_tcc`;
ALTER TABLE `users` DROP INDEX `idx_users_tenant_role`;
ALTER TABLE `users` DROP INDEX `uq_users_tenant_username`;
ALTER TABLE `weixin_messages` DROP INDEX `idx_wxm_msgid`;
ALTER TABLE `weixin_messages` DROP INDEX `idx_wxm_tenant`;
ALTER TABLE `weixin_threads` DROP INDEX `idx_wxt_tenant`;
ALTER TABLE `weixin_threads` DROP INDEX `uq_wxt_owner`;
ALTER TABLE `weixin_users` DROP INDEX `idx_wxu_tenant`;
ALTER TABLE `weixin_users` DROP INDEX `idx_wxu_thread`;
ALTER TABLE `weixin_users` DROP INDEX `uq_wxu_tenant_openid`;
ALTER TABLE `workflow_runs` DROP INDEX `idx_wfr_wf`;
ALTER TABLE `workflows` DROP INDEX `idx_wf_sig`;
ALTER TABLE `workflows` DROP INDEX `idx_wf_tenant`;
ALTER TABLE `agent_capabilities` DROP COLUMN `tenant_id`;
ALTER TABLE `agent_events` DROP COLUMN `tenant_id`;
ALTER TABLE `agent_plans` DROP COLUMN `tenant_id`;
ALTER TABLE `agent_thread_messages` DROP COLUMN `tenant_id`;
ALTER TABLE `agent_threads` DROP COLUMN `tenant_id`;
ALTER TABLE `automation_jobs` DROP COLUMN `tenant_id`;
ALTER TABLE `automation_runs` DROP COLUMN `tenant_id`;
ALTER TABLE `builtin_job_settings` DROP COLUMN `tenant_id`;
ALTER TABLE `conversation_messages` DROP COLUMN `tenant_id`;
ALTER TABLE `conversations` DROP COLUMN `tenant_id`;
ALTER TABLE `customer_tags` DROP COLUMN `tenant_id`;
ALTER TABLE `customers` DROP COLUMN `tenant_id`;
ALTER TABLE `deals` DROP COLUMN `tenant_id`;
ALTER TABLE `digests` DROP COLUMN `tenant_id`;
ALTER TABLE `kanban_cards` DROP COLUMN `tenant_id`;
ALTER TABLE `keyword_categories` DROP COLUMN `tenant_id`;
ALTER TABLE `keyword_hits` DROP COLUMN `tenant_id`;
ALTER TABLE `keywords` DROP COLUMN `tenant_id`;
ALTER TABLE `knowledge_candidates` DROP COLUMN `tenant_id`;
ALTER TABLE `knowledge_chunks` DROP COLUMN `tenant_id`;
ALTER TABLE `knowledge_documents` DROP COLUMN `tenant_id`;
ALTER TABLE `knowledge_embeddings` DROP COLUMN `tenant_id`;
ALTER TABLE `next_step_tasks` DROP COLUMN `tenant_id`;
ALTER TABLE `notification_logs` DROP COLUMN `tenant_id`;
ALTER TABLE `reflection_cases` DROP COLUMN `tenant_id`;
ALTER TABLE `sales` DROP COLUMN `tenant_id`;
ALTER TABLE `stores` DROP COLUMN `tenant_id`;
ALTER TABLE `thread_summaries` DROP COLUMN `tenant_id`;
ALTER TABLE `tool_call_cache` DROP COLUMN `tenant_id`;
ALTER TABLE `users` DROP COLUMN `tenant_id`;
ALTER TABLE `weixin_messages` DROP COLUMN `tenant_id`;
ALTER TABLE `weixin_threads` DROP COLUMN `tenant_id`;
ALTER TABLE `weixin_users` DROP COLUMN `tenant_id`;
ALTER TABLE `workflow_runs` DROP COLUMN `tenant_id`;
ALTER TABLE `workflows` DROP COLUMN `tenant_id`;

SET FOREIGN_KEY_CHECKS = 1;

-- 4) 收尾:重启应用,看启动自检是否还有「与 schema 不一致」的项(缺失索引会逐条列出,按清单补)。
