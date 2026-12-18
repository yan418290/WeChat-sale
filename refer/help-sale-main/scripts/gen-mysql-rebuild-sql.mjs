#!/usr/bin/env node
/**
 * 生成"单店 MySQL 重建脚本":把 backend/db/mysql/schema.sql 包成
 * DROP DATABASE + CREATE DATABASE + 建表,供运维用管理员账号一次性重建。
 *
 * 用法:node scripts/gen-mysql-rebuild-sql.mjs
 * 产物:scripts/mysql-rebuild-single-tenant.sql
 */
import { readFileSync, writeFileSync } from "node:fs";
import path from "node:path";

const repoRoot = path.join(path.dirname(new URL(import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, "$1")), "..");
const schemaPath = path.join(repoRoot, "backend", "db", "mysql", "schema.sql");
const outPath = path.join(repoRoot, "scripts", "mysql-rebuild-single-tenant.sql");

const schema = readFileSync(schemaPath, "utf8").trimEnd();
const header = [
	"-- 单店部署:重建业务库(内容是 backend/db/mysql/schema.sql,由 scripts/gen-mysql-rebuild-sql.mjs 生成)",
	"--",
	"-- 什么时候用:从多租户版本升到单店版本、库里还带着 tenant_id 列/租户表时。",
	"-- 数据是假的,直接重建最省事;真库请自行导出后重建。",
	"--",
	"-- 用法(必须用有 DDL 权限的管理员账号,应用账号只有 DML):",
	"--   mysql -h <host> -P <port> -u <admin> -p < scripts/mysql-rebuild-single-tenant.sql",
	"",
	"DROP DATABASE IF EXISTS `help_sale`;",
	"CREATE DATABASE `help_sale` DEFAULT CHARSET utf8mb4 COLLATE utf8mb4_general_ci;",
	"USE `help_sale`;",
	"",
].join("\n");
writeFileSync(outPath, header + schema + "\n", "utf8");
console.log(`已生成 ${outPath}(${schema.split("\n").length + header.split("\n").length} 行)`);