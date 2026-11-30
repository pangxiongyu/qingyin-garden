CREATE TABLE IF NOT EXISTS organizations (
 id INT AUTO_INCREMENT PRIMARY KEY, parent_id INT NULL, name VARCHAR(80) NOT NULL UNIQUE, district VARCHAR(40) NOT NULL,
 level ENUM('市','区','养护单位') NOT NULL, FOREIGN KEY(parent_id) REFERENCES organizations(id), INDEX(parent_id)
);
CREATE TABLE IF NOT EXISTS teams (
 id INT AUTO_INCREMENT PRIMARY KEY, organization_id INT NOT NULL, name VARCHAR(80) NOT NULL,
 UNIQUE(organization_id,name), FOREIGN KEY(organization_id) REFERENCES organizations(id)
);
CREATE TABLE IF NOT EXISTS users (
 id INT AUTO_INCREMENT PRIMARY KEY, username VARCHAR(60) NOT NULL UNIQUE, password_hash VARCHAR(150) NOT NULL, name VARCHAR(60) NOT NULL,
 role ENUM('admin','resource','crew','pest','facility','manager','public') NOT NULL, organization_id INT NULL, team_id INT NULL,
 is_active BOOLEAN NOT NULL DEFAULT TRUE, failures INT NOT NULL DEFAULT 0, locked_until DATETIME NULL,
 FOREIGN KEY(organization_id) REFERENCES organizations(id), FOREIGN KEY(team_id) REFERENCES teams(id)
);
CREATE TABLE IF NOT EXISTS plants (
 id INT AUTO_INCREMENT PRIMARY KEY, name VARCHAR(60) NOT NULL UNIQUE, latin_name VARCHAR(120) NOT NULL, category VARCHAR(30) NOT NULL
);
CREATE TABLE IF NOT EXISTS materials (
 id INT AUTO_INCREMENT PRIMARY KEY, name VARCHAR(80) NOT NULL UNIQUE, unit VARCHAR(20) NOT NULL,
 stock DECIMAL(12,2) NOT NULL CHECK(stock>=0), unit_price DECIMAL(10,2) NOT NULL CHECK(unit_price>=0)
);
CREATE TABLE IF NOT EXISTS pesticides (
 id INT AUTO_INCREMENT PRIMARY KEY, name VARCHAR(80) NOT NULL UNIQUE, unit VARCHAR(20) NOT NULL,
 stock DECIMAL(12,3) NOT NULL CHECK(stock>=0), unit_price DECIMAL(10,2) NOT NULL CHECK(unit_price>=0)
);
CREATE TABLE IF NOT EXISTS green_sites (
 id INT AUTO_INCREMENT PRIMARY KEY, code VARCHAR(24) NOT NULL UNIQUE, name VARCHAR(100) NOT NULL,
 type ENUM('公园绿地','防护绿地','附属绿地','生产绿地') NOT NULL, area DECIMAL(14,2) NOT NULL CHECK(area>0),
 district VARCHAR(40) NOT NULL, grade ENUM('特级','一级','二级') NOT NULL, longitude DECIMAL(9,6) NOT NULL CHECK(longitude BETWEEN -180 AND 180),
 latitude DECIMAL(8,6) NOT NULL CHECK(latitude BETWEEN -90 AND 90), built_year SMALLINT NOT NULL CHECK(built_year BETWEEN 1850 AND 2100),
 organization_id INT NOT NULL, boundary JSON NULL, FOREIGN KEY(organization_id) REFERENCES organizations(id),
 INDEX ix_site_scope(organization_id,district,grade)
);
CREATE TABLE IF NOT EXISTS site_changes (
 id INT AUTO_INCREMENT PRIMARY KEY, green_site_id INT NOT NULL, actor_id INT NOT NULL, proposed JSON NOT NULL,
 status ENUM('待审核','通过','驳回') NOT NULL DEFAULT '待审核', reviewer_id INT NULL, reviewed_at DATETIME NULL, created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
 FOREIGN KEY(green_site_id) REFERENCES green_sites(id), FOREIGN KEY(actor_id) REFERENCES users(id), FOREIGN KEY(reviewer_id) REFERENCES users(id)
);
CREATE TABLE IF NOT EXISTS ancient_trees (
 id INT AUTO_INCREMENT PRIMARY KEY, code VARCHAR(24) NOT NULL UNIQUE, plant_id INT NOT NULL, age INT NOT NULL CHECK(age>0),
 protection ENUM('一级','二级','三级','名木') NOT NULL, health ENUM('良好','一般','衰弱','濒危') NOT NULL, green_site_id INT NULL,
 location VARCHAR(160) NOT NULL, organization_id INT NOT NULL, designation_date DATE NOT NULL,
 longitude DECIMAL(9,6) NOT NULL CHECK(longitude BETWEEN -180 AND 180), latitude DECIMAL(8,6) NOT NULL CHECK(latitude BETWEEN -90 AND 90),
 FOREIGN KEY(green_site_id) REFERENCES green_sites(id), FOREIGN KEY(plant_id) REFERENCES plants(id), FOREIGN KEY(organization_id) REFERENCES organizations(id)
);
CREATE TABLE IF NOT EXISTS restorations (
 id INT AUTO_INCREMENT PRIMARY KEY, ancient_tree_id INT NOT NULL, plan TEXT NOT NULL, implementation TEXT NULL, actor_id INT NOT NULL,
 reviewer_id INT NULL, status ENUM('待审核','已批准','已实施','驳回') NOT NULL DEFAULT '待审核',
 result_health ENUM('良好','一般','衰弱','濒危') NULL, completed_at DATETIME NULL, created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
 FOREIGN KEY(ancient_tree_id) REFERENCES ancient_trees(id), FOREIGN KEY(actor_id) REFERENCES users(id), FOREIGN KEY(reviewer_id) REFERENCES users(id),
 CHECK(status <> '已实施' OR (result_health IS NOT NULL AND completed_at IS NOT NULL AND implementation IS NOT NULL))
);
CREATE TABLE IF NOT EXISTS plantings (
 id INT AUTO_INCREMENT PRIMARY KEY, green_site_id INT NOT NULL, plant_id INT NOT NULL,
 quantity INT NOT NULL CHECK(quantity>0), area DECIMAL(13,2) NOT NULL CHECK(area>0), planted_date DATE NOT NULL,
 growth ENUM('幼苗','壮龄','衰老') NOT NULL, updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
 UNIQUE(green_site_id,plant_id), FOREIGN KEY(green_site_id) REFERENCES green_sites(id), FOREIGN KEY(plant_id) REFERENCES plants(id)
);
CREATE TABLE IF NOT EXISTS plans (
 id INT AUTO_INCREMENT PRIMARY KEY, green_site_id INT NOT NULL, project ENUM('修剪','除草','施肥','补植','保洁','防寒') NOT NULL,
 cycle ENUM('周','月','季') NOT NULL, hours DECIMAL(8,2) NOT NULL CHECK(hours>0), team_id INT NOT NULL,
 status ENUM('待审核','有效','停用','驳回') NOT NULL DEFAULT '待审核',
 FOREIGN KEY(green_site_id) REFERENCES green_sites(id), FOREIGN KEY(team_id) REFERENCES teams(id), UNIQUE(id,green_site_id,team_id)
);
CREATE TABLE IF NOT EXISTS work_orders (
 id INT AUTO_INCREMENT PRIMARY KEY, plan_id INT NULL, green_site_id INT NOT NULL, team_id INT NOT NULL,
 project ENUM('修剪','除草','施肥','补植','保洁','防寒') NOT NULL, dispatched_at DATETIME NULL,
 due_at DATETIME NOT NULL, completed_at DATETIME NULL, inspected_at DATETIME NULL, inspector_id INT NULL,
 result VARCHAR(255) NULL, status ENUM('待派单','已派单','作业中','已完工','已验收','已作废') NOT NULL DEFAULT '待派单',
 rework_of_id INT NULL, created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
 FOREIGN KEY(plan_id,green_site_id,team_id) REFERENCES plans(id,green_site_id,team_id), FOREIGN KEY(team_id) REFERENCES teams(id),
 FOREIGN KEY(green_site_id) REFERENCES green_sites(id), FOREIGN KEY(inspector_id) REFERENCES users(id),
 FOREIGN KEY(rework_of_id) REFERENCES work_orders(id),
 CHECK(dispatched_at IS NULL OR due_at>=dispatched_at), CHECK(completed_at IS NULL OR (dispatched_at IS NOT NULL AND completed_at>=dispatched_at)),
 CHECK(inspected_at IS NULL OR (completed_at IS NOT NULL AND inspected_at>=completed_at)),
 INDEX ix_order_team_date(team_id,due_at,id), INDEX ix_order_open(status,due_at)
);
CREATE TABLE IF NOT EXISTS work_logs (
 id INT AUTO_INCREMENT PRIMARY KEY, work_order_id INT NOT NULL, user_id INT NOT NULL, started_at DATETIME NOT NULL,
 ended_at DATETIME NOT NULL, content TEXT NOT NULL, hours DECIMAL(8,2) NOT NULL CHECK(hours>0),
 photo VARCHAR(400) NULL, weather VARCHAR(40) NOT NULL, FOREIGN KEY(work_order_id) REFERENCES work_orders(id), FOREIGN KEY(user_id) REFERENCES users(id),
 CHECK(ended_at>started_at AND hours<=TIMESTAMPDIFF(SECOND,started_at,ended_at)/3600)
);
CREATE TABLE IF NOT EXISTS material_usage (
 id INT AUTO_INCREMENT PRIMARY KEY, work_log_id INT NOT NULL, material_id INT NOT NULL,
 quantity DECIMAL(10,2) NOT NULL CHECK(quantity>0), unit VARCHAR(20) NOT NULL, unit_price DECIMAL(10,2) NOT NULL CHECK(unit_price>=0),
 FOREIGN KEY(work_log_id) REFERENCES work_logs(id), FOREIGN KEY(material_id) REFERENCES materials(id)
);
CREATE TABLE IF NOT EXISTS pests (
 id INT AUTO_INCREMENT PRIMARY KEY, name VARCHAR(80) NOT NULL UNIQUE, latin_name VARCHAR(120) NOT NULL,
 host_plant_id INT NOT NULL, pattern VARCHAR(255) NOT NULL, hazard ENUM('轻','中','重') NOT NULL,
 season ENUM('春','夏','秋','冬') NOT NULL, FOREIGN KEY(host_plant_id) REFERENCES plants(id)
);
CREATE TABLE IF NOT EXISTS monitoring (
 id INT AUTO_INCREMENT PRIMARY KEY, green_site_id INT NOT NULL, plant_id INT NOT NULL, pest_id INT NOT NULL,
 area DECIMAL(13,2) NULL CHECK(area>0), affected_trees INT NULL CHECK(affected_trees>0), severity ENUM('轻','中','重') NOT NULL,
 monitored_at DATETIME NOT NULL, user_id INT NOT NULL, image VARCHAR(400) NULL, status ENUM('待审核','已审核','驳回') NOT NULL DEFAULT '待审核',
 FOREIGN KEY(green_site_id) REFERENCES green_sites(id), FOREIGN KEY(plant_id) REFERENCES plants(id), FOREIGN KEY(pest_id) REFERENCES pests(id),
 FOREIGN KEY(user_id) REFERENCES users(id), CHECK(area IS NOT NULL OR affected_trees IS NOT NULL),
 INDEX ix_monitor_site_date(green_site_id,monitored_at,id), INDEX ix_monitor_date(monitored_at,pest_id)
);
CREATE TABLE IF NOT EXISTS treatment_plans (
 id INT AUTO_INCREMENT PRIMARY KEY, monitoring_id INT NOT NULL, title VARCHAR(160) NOT NULL,
 method ENUM('生物','化学','物理') NOT NULL, details TEXT NOT NULL, scheduled_at DATETIME NOT NULL,
 status ENUM('待审核','已批准','驳回','已执行') NOT NULL DEFAULT '待审核', actor_id INT NOT NULL,
 reviewer_id INT NULL, reviewed_at DATETIME NULL, review_note VARCHAR(255) NULL, created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
 FOREIGN KEY(monitoring_id) REFERENCES monitoring(id), FOREIGN KEY(actor_id) REFERENCES users(id),
 FOREIGN KEY(reviewer_id) REFERENCES users(id), INDEX(monitoring_id,status)
);
CREATE TABLE IF NOT EXISTS treatments (
 id INT AUTO_INCREMENT PRIMARY KEY, monitoring_id INT NOT NULL, method ENUM('生物','化学','物理') NOT NULL,
 pesticide_id INT NULL, amount DECIMAL(12,3) NULL CHECK(amount>0), dilution VARCHAR(32) NULL, treated_at DATETIME NOT NULL,
 organization_id INT NOT NULL, safety_days SMALLINT NULL CHECK(safety_days>=0), is_repeat_confirmed BOOLEAN NOT NULL DEFAULT FALSE,
 unit_price DECIMAL(10,2) NULL CHECK(unit_price>=0),
 effect ENUM('有效','部分有效','无效') NULL, reviewed_at DATETIME NULL, reviewer_id INT NULL,
 plan_id INT NULL UNIQUE, FOREIGN KEY(plan_id) REFERENCES treatment_plans(id),
 FOREIGN KEY(monitoring_id) REFERENCES monitoring(id), FOREIGN KEY(pesticide_id) REFERENCES pesticides(id),
 FOREIGN KEY(organization_id) REFERENCES organizations(id), FOREIGN KEY(reviewer_id) REFERENCES users(id),
 CHECK(method <> '化学' OR (pesticide_id IS NOT NULL AND amount IS NOT NULL AND dilution IS NOT NULL AND safety_days>0)),
 CHECK((effect IS NULL AND reviewed_at IS NULL AND reviewer_id IS NULL) OR
    (effect IS NOT NULL AND reviewer_id IS NOT NULL AND reviewed_at BETWEEN treated_at+INTERVAL 7 DAY AND treated_at+INTERVAL 15 DAY)),
 INDEX ix_treatment_product(pesticide_id,treated_at)
);
CREATE TABLE IF NOT EXISTS facilities (
 id INT AUTO_INCREMENT PRIMARY KEY, green_site_id INT NOT NULL, code VARCHAR(24) NOT NULL UNIQUE,
 type ENUM('喷灌','滴灌','取水点','蓄水池','泵站') NOT NULL, coverage DECIMAL(13,2) NOT NULL CHECK(coverage>0), launched_date DATE NOT NULL,
 status ENUM('正常','故障','停用') NOT NULL DEFAULT '正常', FOREIGN KEY(green_site_id) REFERENCES green_sites(id)
);
CREATE TABLE IF NOT EXISTS inspections (
 id INT AUTO_INCREMENT PRIMARY KEY, facility_id INT NOT NULL, inspected_at DATETIME NOT NULL, inspector_id INT NOT NULL,
 problem VARCHAR(255) NULL, handling ENUM('现场处理','转维修','无需处理') NOT NULL,
 cost DECIMAL(10,2) NULL CHECK(cost>=0), completed_at DATETIME NULL,
 FOREIGN KEY(facility_id) REFERENCES facilities(id), FOREIGN KEY(inspector_id) REFERENCES users(id),
 CHECK(handling='无需处理' OR problem IS NOT NULL),
 CONSTRAINT ck_inspection_repair_reason CHECK(
  handling<>'转维修' OR (problem IS NOT NULL AND NOT REGEXP_LIKE(problem,'^[[:space:]]*$'))),
 CHECK(completed_at IS NULL OR (completed_at>=inspected_at AND (handling<>'转维修' OR cost IS NOT NULL))),
 INDEX(facility_id,handling,completed_at)
);
CREATE TABLE IF NOT EXISTS moisture_readings (
 id INT AUTO_INCREMENT PRIMARY KEY, facility_id INT NOT NULL, moisture DECIMAL(5,2) NOT NULL CHECK(moisture BETWEEN 0 AND 100),
 forecast_rain DECIMAL(7,2) NOT NULL CHECK(forecast_rain>=0), measured_at DATETIME NOT NULL,
 source ENUM('人工','设备','气象接入') NOT NULL, UNIQUE(facility_id,measured_at), FOREIGN KEY(facility_id) REFERENCES facilities(id)
);
CREATE TABLE IF NOT EXISTS irrigation_advice (
 id INT AUTO_INCREMENT PRIMARY KEY, moisture_reading_id INT NOT NULL UNIQUE, volume DECIMAL(12,3) NOT NULL CHECK(volume>=0),
 reason VARCHAR(220) NOT NULL, status ENUM('待确认','已确认','不执行','已执行') NOT NULL DEFAULT '待确认',
 reviewer_id INT NULL, confirmed_at DATETIME NULL,
 CONSTRAINT ck_irrigation_confirmation CHECK(
  status NOT IN ('已确认','已执行') OR (reviewer_id IS NOT NULL AND confirmed_at IS NOT NULL)),
 FOREIGN KEY(moisture_reading_id) REFERENCES moisture_readings(id), FOREIGN KEY(reviewer_id) REFERENCES users(id)
);
CREATE TABLE IF NOT EXISTS irrigation (
 id INT AUTO_INCREMENT PRIMARY KEY, facility_id INT NOT NULL, started_at DATETIME NOT NULL, ended_at DATETIME NOT NULL,
 method VARCHAR(40) NOT NULL, volume DECIMAL(12,3) NOT NULL CHECK(volume>0), source ENUM('自来水','再生水','雨水') NOT NULL,
 user_id INT NOT NULL, advice_id INT NULL UNIQUE, FOREIGN KEY(advice_id) REFERENCES irrigation_advice(id),
 FOREIGN KEY(facility_id) REFERENCES facilities(id), FOREIGN KEY(user_id) REFERENCES users(id),
 CHECK(ended_at>started_at), INDEX ix_irrigation_facility_date(facility_id,started_at,ended_at)
);
CREATE TABLE IF NOT EXISTS adoption_targets (
 id INT AUTO_INCREMENT PRIMARY KEY, object_type ENUM('绿地','古树名木','设施') NOT NULL,
 green_site_id INT NULL UNIQUE, ancient_tree_id INT NULL UNIQUE, facility_id INT NULL UNIQUE,
 FOREIGN KEY(green_site_id) REFERENCES green_sites(id), FOREIGN KEY(ancient_tree_id) REFERENCES ancient_trees(id), FOREIGN KEY(facility_id) REFERENCES facilities(id),
 CHECK((green_site_id IS NOT NULL)+(ancient_tree_id IS NOT NULL)+(facility_id IS NOT NULL)=1),
 CHECK((object_type='绿地' AND green_site_id IS NOT NULL) OR (object_type='古树名木' AND ancient_tree_id IS NOT NULL)
    OR (object_type='设施' AND facility_id IS NOT NULL))
);
CREATE TABLE IF NOT EXISTS applications (
 id INT AUTO_INCREMENT PRIMARY KEY, user_id INT NOT NULL, applicant_type ENUM('单位','个人') NOT NULL, applicant_name VARCHAR(80) NOT NULL,
 contact VARCHAR(80) NOT NULL, adoption_target_id INT NOT NULL, years SMALLINT NOT NULL CHECK(years BETWEEN 1 AND 20),
 amount DECIMAL(12,2) NOT NULL CHECK(amount>=0), applied_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
 status ENUM('待审核','通过','驳回') NOT NULL DEFAULT '待审核', reviewer_id INT NULL, review_note VARCHAR(255) NULL,
 FOREIGN KEY(user_id) REFERENCES users(id), FOREIGN KEY(adoption_target_id) REFERENCES adoption_targets(id), FOREIGN KEY(reviewer_id) REFERENCES users(id),
 INDEX(user_id,applied_at)
);
CREATE TABLE IF NOT EXISTS agreements (
 id INT AUTO_INCREMENT PRIMARY KEY, application_id INT NOT NULL UNIQUE, signed_at DATETIME NOT NULL, amount DECIMAL(12,2) NOT NULL CHECK(amount>=0),
 cycle ENUM('年','季') NOT NULL, status ENUM('未公示','已公示') NOT NULL DEFAULT '未公示', published_at DATETIME NULL,
 FOREIGN KEY(application_id) REFERENCES applications(id), CHECK(status<>'已公示' OR published_at IS NOT NULL)
);
CREATE TABLE IF NOT EXISTS fulfillments (
 id INT AUTO_INCREMENT PRIMARY KEY, agreement_id INT NOT NULL, period INT NOT NULL CHECK(period>0), fulfilled_at DATETIME NOT NULL,
 method ENUM('资金','物资','志愿服务') NOT NULL, content TEXT NOT NULL, reviewer_id INT NOT NULL,
 UNIQUE(agreement_id,period), FOREIGN KEY(agreement_id) REFERENCES agreements(id), FOREIGN KEY(reviewer_id) REFERENCES users(id)
);
CREATE TABLE IF NOT EXISTS feedback (
 id INT AUTO_INCREMENT PRIMARY KEY, user_id INT NOT NULL, name VARCHAR(80) NOT NULL, contact VARCHAR(80) NOT NULL,
 type ENUM('设施损坏','病虫害','环境卫生','其他') NOT NULL, location VARCHAR(180) NOT NULL,
 longitude DECIMAL(9,6) NOT NULL CHECK(longitude BETWEEN -180 AND 180), latitude DECIMAL(8,6) NOT NULL CHECK(latitude BETWEEN -90 AND 90),
 green_site_id INT NOT NULL, description TEXT NOT NULL, created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
 status ENUM('待受理','处理中','已办结') NOT NULL DEFAULT '待受理', reply TEXT NULL,
 FOREIGN KEY(user_id) REFERENCES users(id), FOREIGN KEY(green_site_id) REFERENCES green_sites(id), CHECK(status<>'已办结' OR (reply IS NOT NULL AND CHAR_LENGTH(TRIM(reply))>0)),
 INDEX(green_site_id,status,created_at)
);
CREATE TABLE IF NOT EXISTS feedback_actions (
 id INT AUTO_INCREMENT PRIMARY KEY, feedback_id INT NOT NULL, organization_id INT NOT NULL, user_id INT NOT NULL,
 content TEXT NOT NULL, created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
 FOREIGN KEY(feedback_id) REFERENCES feedback(id), FOREIGN KEY(organization_id) REFERENCES organizations(id), FOREIGN KEY(user_id) REFERENCES users(id)
);
CREATE TABLE IF NOT EXISTS rules (
 id INT AUTO_INCREMENT PRIMARY KEY, organization_id INT NOT NULL,
 kind ENUM('超期提醒','发病面积','受害株数','重复施药','墒情下限','降雨暂停','单位灌水') NOT NULL,
 threshold DECIMAL(10,3) NOT NULL CHECK(threshold>=0), effective_date DATE NOT NULL,
 UNIQUE(organization_id,kind,effective_date), FOREIGN KEY(organization_id) REFERENCES organizations(id)
);
CREATE TABLE IF NOT EXISTS notices (
 id INT AUTO_INCREMENT PRIMARY KEY, organization_id INT NOT NULL, kind ENUM('工单超期','植保预警','履约提醒') NOT NULL,
 source_id INT NOT NULL, stage INT NOT NULL DEFAULT 0, title VARCHAR(160) NOT NULL, created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
 resolved_at DATETIME NULL,
 UNIQUE(kind,source_id,stage), FOREIGN KEY(organization_id) REFERENCES organizations(id), INDEX(organization_id,created_at)
);
CREATE TABLE IF NOT EXISTS audit_log (
 id BIGINT AUTO_INCREMENT PRIMARY KEY, user_id INT NOT NULL, entity VARCHAR(40) NOT NULL, row_id INT NOT NULL,
 operation VARCHAR(40) NOT NULL, changes JSON NOT NULL, created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
 FOREIGN KEY(user_id) REFERENCES users(id), INDEX(entity,row_id,created_at)
);
CREATE TABLE IF NOT EXISTS notice_reads (
 user_id INT NOT NULL, notice_id INT NOT NULL, read_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(user_id,notice_id), FOREIGN KEY(user_id) REFERENCES users(id), FOREIGN KEY(notice_id) REFERENCES notices(id)
);
CREATE TABLE IF NOT EXISTS photos (
 id CHAR(32) PRIMARY KEY, user_id INT NOT NULL, mime VARCHAR(30) NOT NULL,
 content MEDIUMBLOB NOT NULL, created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
 FOREIGN KEY(user_id) REFERENCES users(id)
);
CREATE TABLE IF NOT EXISTS ingestion_events (
 id INT AUTO_INCREMENT PRIMARY KEY,
 source ENUM('人工','设备','气象接入','城管平台','支付平台','AI识别') NOT NULL,
 provider VARCHAR(48) COLLATE utf8mb4_bin NOT NULL,
 external_id VARCHAR(128) COLLATE utf8mb4_bin NOT NULL,
 kind VARCHAR(40) NOT NULL, organization_id INT NULL,
 observed_at DATETIME NOT NULL, received_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
 status ENUM('待核验','异常','已核验') NOT NULL, quality_note VARCHAR(240) NOT NULL,
 payload JSON NOT NULL, fingerprint CHAR(64) NULL,
 subject_type ENUM('moisture_readings','monitoring','feedback','facilities','adoption_payments') NULL,
 subject_id INT NULL, reviewer_id INT NULL, reviewed_at DATETIME NULL,
 UNIQUE(source,provider,external_id),
 FOREIGN KEY(organization_id) REFERENCES organizations(id),
 FOREIGN KEY(reviewer_id) REFERENCES users(id),
 CHECK((subject_type IS NULL)=(subject_id IS NULL)),
 INDEX ix_ingestion_org_status(organization_id,status,received_at,id),
 INDEX ix_ingestion_subject(subject_type,subject_id,source)
);
CREATE TABLE IF NOT EXISTS adoption_payments (
 id INT AUTO_INCREMENT PRIMARY KEY, agreement_id INT NOT NULL UNIQUE,
 order_ref CHAR(32) COLLATE utf8mb4_bin NOT NULL UNIQUE,
 amount_minor BIGINT UNSIGNED NOT NULL CHECK(amount_minor>0),
 currency CHAR(3) NOT NULL DEFAULT 'cny', status ENUM('待支付','已支付') NOT NULL DEFAULT '待支付',
 checkout_session VARCHAR(128) COLLATE utf8mb4_bin NULL UNIQUE, checkout_mode ENUM('测试','正式') NULL,
 payment_intent VARCHAR(128) COLLATE utf8mb4_bin NULL UNIQUE, paid_at DATETIME NULL,
 created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
 FOREIGN KEY(agreement_id) REFERENCES agreements(id),
 CHECK((checkout_session IS NULL)=(checkout_mode IS NULL)),
 CHECK((status='已支付')=(paid_at IS NOT NULL AND payment_intent IS NOT NULL AND checkout_session IS NOT NULL))
);
