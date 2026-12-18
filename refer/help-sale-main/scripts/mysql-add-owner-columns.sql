-- =============================================================================
-- 晨报 / 通知产物的账号归属列(纯增量 DDL,不删数据)
-- 目标库:data.mode=mysql 的远程共享业务库(help_sale)
-- -----------------------------------------------------------------------------
-- 背景
--   digests 与 notification_logs 原本是全局表,没有账号归属,成员只能整体拿不到
--   或拿到全店快照。加 owner_id 后,定时任务按账号分别生成,成员只读自己的产物。
--   digests 原唯一键 (digest_date) 会让同一天不同账号互相覆盖,因此改成
--   (owner_id, digest_date) 复合唯一键。
--
-- 前置条件(项目既有 DDL/DML 权限边界)
--   1) 应用账号 help_sale_rw 只有 DML,不能执行本脚本
--   2) 必须用管理员账号在维护窗口执行,执行前先备份
--   3) 本文件是留档,由管理员在维护窗口手工执行,应用程序不会自动执行。
--      当前线上共享库已完成本脚本的全部 DDL(2026-11-09 维护窗口)。
--
-- 幂等性
--   MySQL 不支持 ADD COLUMN IF NOT EXISTS / ADD INDEX IF NOT EXISTS。
--   重复执行前请先查 information_schema.COLUMNS / STATISTICS 判断列与索引是否已存在,
--   重复添加会报 ERROR 1060 / 1061,可安全忽略。
-- =============================================================================

ALTER TABLE `digests` ADD COLUMN `owner_id` VARCHAR(64) NOT NULL DEFAULT '' AFTER `id`;
ALTER TABLE `notification_logs` ADD COLUMN `owner_id` VARCHAR(64) NOT NULL DEFAULT '' AFTER `id`;

ALTER TABLE `digests`
  DROP INDEX `uq_digests_date`,
  ADD UNIQUE KEY `uq_digests_owner_date` (`owner_id`, `digest_date`),
  ADD INDEX `idx_digests_owner_created` (`owner_id`, `created_at`);

ALTER TABLE `notification_logs` ADD INDEX `idx_nl_owner_created` (`owner_id`, `created_at`);

-- 说明:backend/db/mysql/schema.sql(新建库)与 backend/db/schema.sql(SQLite 本地库)
-- 已同步加入列、复合唯一键与索引;SQLite 由 migrate v48 自动补齐,老数据 owner_id 回填为 ''。
