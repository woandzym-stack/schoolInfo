-- 地区学段周报：只新增三张表，不修改 schools、admission_changes、admission_links 或其他抓取表。
-- 执行前请核对目标 MySQL 实例与数据库，并备份数据。
-- 旧版混合学段测试表请先自行备份、清空并重建；本脚本不自动删除或迁移旧数据。

CREATE TABLE IF NOT EXISTS weekly_reports (
  id INT UNSIGNED NOT NULL AUTO_INCREMENT,
  week_start DATE NOT NULL COMMENT '香港自然周周一，稳定期次身份',
  source_district VARCHAR(50) NOT NULL COMMENT '生成时来源地区，稳定期次身份',
  stage VARCHAR(10) NOT NULL COMMENT 'secondary/primary，稳定期次身份',
  source_run_id INT NOT NULL COMMENT '最近一次生成对应的 weekly_run_log.id',
  generated_at DATETIME(6) NOT NULL,
  title VARCHAR(160) NOT NULL DEFAULT '',
  period_label VARCHAR(80) NOT NULL DEFAULT '',
  district_name VARCHAR(50) NOT NULL DEFAULT '',
  status VARCHAR(20) NOT NULL DEFAULT 'draft' COMMENT 'draft/published',
  first_published_at DATETIME(6) NULL,
  content_modified_at DATETIME(6) NULL,
  created_by INT NOT NULL,
  updated_by INT NOT NULL,
  created_at DATETIME(6) NOT NULL,
  updated_at DATETIME(6) NOT NULL COMMENT '乐观并发版本',
  PRIMARY KEY (id),
  UNIQUE KEY uq_weekly_report_identity (week_start, source_district, stage),
  KEY idx_weekly_reports_status_week (status, week_start, id),
  KEY idx_weekly_reports_status_first (status, first_published_at, id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='插班申请地区周报';

-- 校正已创建新版表的字段定义；旧版无 stage 的表必须按上方说明重建，重复执行不会改变数据。
ALTER TABLE weekly_reports
  MODIFY generated_at DATETIME(6) NOT NULL,
  MODIFY first_published_at DATETIME(6) NULL,
  MODIFY content_modified_at DATETIME(6) NULL,
  MODIFY created_at DATETIME(6) NOT NULL,
  MODIFY updated_at DATETIME(6) NOT NULL COMMENT '乐观并发版本';

CREATE TABLE IF NOT EXISTS weekly_report_schools (
  id INT UNSIGNED NOT NULL AUTO_INCREMENT,
  report_id INT UNSIGNED NOT NULL,
  school_id INT NOT NULL,
  school_name VARCHAR(255) NOT NULL DEFAULT '' COMMENT '当期可编辑校名快照',
  stage VARCHAR(10) NOT NULL COMMENT 'secondary/primary',
  sort_order INT NOT NULL DEFAULT 0,
  created_at DATETIME NOT NULL,
  updated_at DATETIME NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uq_weekly_report_school (report_id, school_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='地区周报学校快照';

CREATE TABLE IF NOT EXISTS weekly_report_links (
  id INT UNSIGNED NOT NULL AUTO_INCREMENT,
  report_school_id INT UNSIGNED NOT NULL,
  school_id INT NOT NULL,
  change_id INT NOT NULL COMMENT '全历史首次 added 的 admission_changes.id',
  url VARCHAR(500) NOT NULL COMMENT '生成时当前公开入口',
  normalized_url VARBINARY(2000) NOT NULL COMMENT '规范化 URL 的 UTF-8 字节，按字节判等',
  link_name VARCHAR(200) NOT NULL DEFAULT '',
  detected_at DATETIME NOT NULL COMMENT '首次检测时间，东八区',
  is_excluded TINYINT(1) NOT NULL DEFAULT 0 COMMENT '编辑本期剔除',
  source_present TINYINT(1) NOT NULL DEFAULT 1 COMMENT '重新生成时是否仍在当前链接表',
  created_at DATETIME NOT NULL,
  updated_at DATETIME NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uq_weekly_link_identity (school_id, normalized_url),
  KEY idx_weekly_links_report_school (report_school_id, id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='地区周报链接快照与永久去重身份';
