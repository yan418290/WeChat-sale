-- =============================================================================
-- DataScope 热路径补索引(保留数据 / 纯 DDL / 不执行任何 DML)
-- 对应改动:2026-11-09「共享库按 sales_id 过滤 + EXISTS 关联长期全表扫描」修复
-- 目标库:data.mode=mysql 的远程共享业务库(help_sale)
-- -----------------------------------------------------------------------------
-- 背景
--   member 视角下,客户 / 会话 / 任务 / 成交 / 漏斗 / 周报几乎每条热路径都要按
--   sales_id 收敛;customers / conversation_messages / customer_tags 表本身没有
--   sales_id,归属通过 conversations 的 EXISTS 子查询推导。原表只有
--   (updated_at) / (store_id, dealed_at) / (status, due_at) 等索引,
--   没有一条以 sales_id 打头,共享库数据量上来后会持续全表扫描。
--
--   本脚本只 ADD INDEX,不改列、不删数据、不需停机;大表建议用
--   ALGORITHM=INPLACE, LOCK=NONE(MySQL 8 InnoDB 支持),由管理员自行决定是否添加。
--
-- 前置条件(务必遵守项目既有 DDL/DML 权限边界)
--   1) 应用账号 help_sale_rw 只有 DML、help_sale_ro 只读,**不能执行本脚本**;
--   2) 必须用管理员账号在维护窗口执行,执行前先备份;
--   3) 本文件由管理员在维护窗口手工执行,应用程序不会自动执行。
--      当前线上共享库已按本脚本补齐全部 6 条索引(2026-11-09 维护窗口)。
--
-- 用法
--   mysql -h <host> -P <port> -u <admin> -p help_sale < scripts/mysql-add-scope-indexes.sql
--
-- 幂等性
--   MySQL 原生不支持 ADD INDEX IF NOT EXISTS(那是 MariaDB 语法)。重复执行会报
--   ERROR 1061 (42000): Duplicate key name '...',可安全忽略。执行前可先查:
--     SELECT TABLE_NAME, INDEX_NAME FROM information_schema.STATISTICS
--      WHERE TABLE_SCHEMA = DATABASE()
--        AND INDEX_NAME IN ('idx_conv_sales_customer','idx_conv_sales_created',
--                           'idx_conv_customer','idx_deals_sales_date',
--                           'idx_tasks_sales_status','idx_tasks_sales_customer');
--
-- 生效验证(替换 ? 为任一销售 id)
--   EXPLAIN SELECT cu.id FROM customers cu
--    WHERE EXISTS (SELECT 1 FROM conversations c
--                   WHERE c.customer_id = cu.id AND c.sales_id = ?);
--   -- conversations 应命中 idx_conv_sales_customer
-- =============================================================================

-- conversations:归属推导的中枢,3 条
ALTER TABLE `conversations` ADD INDEX `idx_conv_sales_customer` (`sales_id`, `customer_id`);
ALTER TABLE `conversations` ADD INDEX `idx_conv_sales_created` (`sales_id`, `created_at`);
ALTER TABLE `conversations` ADD INDEX `idx_conv_customer` (`customer_id`);

-- deals:成交列表 / 门店概览 / 周报按销售 + 时间收敛
ALTER TABLE `deals` ADD INDEX `idx_deals_sales_date` (`sales_id`, `dealed_at`, `store_id`);

-- next_step_tasks:任务列表 + 沉默客户唤醒的 NOT EXISTS
ALTER TABLE `next_step_tasks` ADD INDEX `idx_tasks_sales_status` (`sales_id`, `status`, `due_at`);
ALTER TABLE `next_step_tasks` ADD INDEX `idx_tasks_sales_customer` (`sales_id`, `customer_id`, `status`);

-- 说明:backend/db/mysql/schema.sql(新建库)与 backend/db/schema.sql(SQLite 本地库)
-- 已同步加入同名索引定义;SQLite 用 CREATE INDEX IF NOT EXISTS,下次启动 migrate 自动补齐。
-- 线上库执行完成后,这 6 条索引差异告警应消失;重复执行前请先按上面的 SQL 查重,
-- 避免 MySQL 报 ERROR 1061 Duplicate key name。
