-- 补索引(保留数据版):由 scripts/gen-missing-indexes.mjs 依据 schema 与线上库差异生成。
-- 生成时间:2026-11-04T03:21:46.117Z
-- 用法:mysql -h <host> -P <port> -u <admin> -p help_sale < scripts/mysql-add-missing-indexes.sql
-- 说明:纯增量(ADD INDEX/UNIQUE),不改列、不删数据;重复执行会报索引已存在,可忽略。

ALTER TABLE `customers` ADD UNIQUE INDEX `uq_customers_key` (`key`);
ALTER TABLE `customers` ADD INDEX `idx_customers` (`updated_at`);
ALTER TABLE `knowledge_documents` ADD INDEX `idx_kd_category` (`category`);
ALTER TABLE `knowledge_chunks` ADD INDEX `idx_kc_doc` (`document_id`);
ALTER TABLE `next_step_tasks` ADD INDEX `idx_tasks_due` (`status`, `due_at`);
ALTER TABLE `next_step_tasks` ADD INDEX `idx_tasks_customer` (`customer_id`, `created_at`);
ALTER TABLE `digests` ADD UNIQUE INDEX `uq_digests_date` (`digest_date`);
ALTER TABLE `digests` ADD INDEX `idx_digests_created` (`created_at`);
ALTER TABLE `knowledge_candidates` ADD INDEX `idx_kc_status` (`status`, `created_at`);
ALTER TABLE `agent_events` ADD INDEX `idx_agent_events_conv` (`conversation_id`, `seq`);
ALTER TABLE `agent_events` ADD INDEX `idx_agent_events_created` (`created_at`);
ALTER TABLE `customer_tags` ADD UNIQUE INDEX `uq_ct` (`customer_id`, `tag`);
ALTER TABLE `customer_tags` ADD INDEX `idx_ct_customer` (`customer_id`, `weight`);
ALTER TABLE `notification_logs` ADD INDEX `idx_nl` (`created_at`);
ALTER TABLE `conversations` ADD INDEX `idx_conv` (`updated_at`);
ALTER TABLE `agent_threads` ADD INDEX `idx_at` (`updated_at`);
ALTER TABLE `agent_thread_messages` ADD INDEX `idx_atm_thread` (`thread_id`, `seq`);
ALTER TABLE `workflows` ADD INDEX `idx_wf` (`updated_at`);
ALTER TABLE `workflows` ADD INDEX `idx_wf_sig` (`source_signature`);
ALTER TABLE `workflow_runs` ADD INDEX `idx_wfr_wf` (`workflow_id`, `created_at`);
ALTER TABLE `knowledge_embeddings` ADD UNIQUE INDEX `uq_ke_chunk` (`chunk_id`);
ALTER TABLE `knowledge_embeddings` ADD INDEX `idx_ke` (`document_id`);
ALTER TABLE `stores` ADD INDEX `idx_stores` (`name`);
ALTER TABLE `sales` ADD INDEX `idx_sales` (`store_id`, `role`);
ALTER TABLE `conversation_messages` ADD INDEX `idx_cm_conv` (`conversation_id`, `seq`);
ALTER TABLE `deals` ADD INDEX `idx_deals` (`store_id`, `dealed_at`);
ALTER TABLE `tool_call_cache` ADD UNIQUE INDEX `uq_tcc` (`tool_name`, `cache_key`);
ALTER TABLE `tool_call_cache` ADD INDEX `idx_tcc` (`tool_name`);
ALTER TABLE `tool_call_cache` ADD INDEX `idx_tcc_last_used` (`last_used_at`);
ALTER TABLE `agent_plans` ADD INDEX `idx_ap_run` (`run_id`);
ALTER TABLE `automation_jobs` ADD INDEX `idx_aj` (`enabled`, `schedule_type`);
ALTER TABLE `automation_runs` ADD INDEX `idx_ar` (`job_type`, `run_date`);
ALTER TABLE `builtin_job_settings` ADD UNIQUE INDEX `uq_builtin_job_settings_job_key` (`job_key`);
ALTER TABLE `kanban_cards` ADD INDEX `idx_kanban_thread` (`thread_id`, `status`);
ALTER TABLE `keyword_categories` ADD UNIQUE INDEX `uq_keyword_categories_parent_id_name` (`parent_id`, `name`);
ALTER TABLE `keyword_categories` ADD INDEX `idx_kc_parent` (`parent_id`);
ALTER TABLE `keyword_hits` ADD UNIQUE INDEX `uq_kh_keyword_conv` (`keyword_id`, `conversation_id`);
ALTER TABLE `keyword_hits` ADD INDEX `idx_kh_keyword` (`keyword_id`, `created_at`);
ALTER TABLE `keywords` ADD UNIQUE INDEX `uq_keywords_keyword` (`keyword`);
ALTER TABLE `keywords` ADD INDEX `idx_keywords` (`keyword`);
ALTER TABLE `reflection_cases` ADD INDEX `idx_rc` (`case_type`, `created_at`);
ALTER TABLE `reflection_cases` ADD INDEX `idx_rc_created` (`created_at`);
ALTER TABLE `thread_summaries` ADD UNIQUE INDEX `uq_thread_summaries_thread_id` (`thread_id`);
ALTER TABLE `weixin_users` ADD UNIQUE INDEX `uq_wxu_openid` (`openid`);
ALTER TABLE `weixin_users` ADD INDEX `idx_wxu` (`last_active_at`);
ALTER TABLE `weixin_users` ADD INDEX `idx_wxu_thread` (`thread_id`);
ALTER TABLE `weixin_messages` ADD INDEX `idx_wxm` (`created_at`);
ALTER TABLE `weixin_messages` ADD INDEX `idx_wxm_msgid` (`direction`, `message_id`);
ALTER TABLE `weixin_threads` ADD UNIQUE INDEX `uq_wxt_owner` (`openid`, `thread_id`);
ALTER TABLE `weixin_threads` ADD INDEX `idx_wxt` (`openid`, `last_active_at`);
ALTER TABLE `users` ADD UNIQUE INDEX `uq_users_username` (`username`);
ALTER TABLE `users` ADD INDEX `idx_users_role` (`role`);
