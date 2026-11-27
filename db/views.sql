-- 资源。分别按绿地建成与古树认定年份汇总，合并后不放大面积。
CREATE OR REPLACE VIEW v_resource_annual AS
SELECT organization_id,built_year,grade,SUM(sites) AS sites,SUM(area) AS area,SUM(ancient_count) AS ancient_count
FROM (
 SELECT organization_id,built_year,grade,COUNT(*) AS sites,SUM(area) AS area,0 AS ancient_count
 FROM green_sites GROUP BY organization_id,built_year,grade
 UNION ALL
 SELECT t.organization_id,YEAR(t.designation_date),COALESCE(g.grade,'独立古树'),0,0,COUNT(*)
 FROM ancient_trees t LEFT JOIN green_sites g ON g.id=t.green_site_id
 GROUP BY t.organization_id,YEAR(t.designation_date),COALESCE(g.grade,'独立古树')
) annual GROUP BY organization_id,built_year,grade;
CREATE OR REPLACE VIEW v_ancient_health AS
SELECT t.id,t.organization_id,t.code,p.name AS species,t.age,t.protection,t.health,g.name AS site,t.location,
 (SELECT COUNT(*) FROM restorations r WHERE r.ancient_tree_id=t.id AND r.status='已实施') AS restorations
FROM ancient_trees t JOIN plants p ON p.id=t.plant_id LEFT JOIN green_sites g ON g.id=t.green_site_id;
CREATE OR REPLACE VIEW v_plant_inventory AS
SELECT c.id,g.organization_id,g.name AS site,p.name AS species,c.quantity,c.area,c.planted_date,c.growth,c.updated_at
FROM plantings c JOIN green_sites g ON g.id=c.green_site_id JOIN plants p ON p.id=c.plant_id;
-- 工单。先按订单预聚合作业量，避免物料连接放大工时。
CREATE OR REPLACE VIEW v_order_performance AS
SELECT w.id,g.organization_id,w.team_id,t.name AS team,g.name AS site,w.project,w.status,w.due_at,w.completed_at,w.inspected_at,
 COALESCE(l.hours,0) AS actual_hours
FROM work_orders w JOIN green_sites g ON g.id=w.green_site_id JOIN teams t ON t.id=w.team_id
LEFT JOIN (SELECT work_order_id,SUM(hours) AS hours FROM work_logs GROUP BY work_order_id) l ON l.work_order_id=w.id;
CREATE OR REPLACE VIEW v_team_performance AS
SELECT organization_id,team_id,team,DATE_FORMAT(due_at,'%Y-%m') AS month,
 COUNT(*) AS orders,SUM(status IN ('已完工','已验收')) AS finished,SUM(status='已验收') AS accepted,
 ROUND(100*SUM(status IN ('已完工','已验收'))/COUNT(*),1) AS completion_rate,
 ROUND(AVG(CASE WHEN status IN ('已完工','已验收') THEN actual_hours END),2) AS avg_hours
FROM v_order_performance WHERE status<>'已作废' GROUP BY organization_id,team_id,team,DATE_FORMAT(due_at,'%Y-%m');
CREATE OR REPLACE VIEW v_material_cost AS
SELECT w.id AS work_order_id,g.organization_id,w.team_id,m.name AS material,SUM(u.quantity) AS quantity,
 SUM(u.quantity*u.unit_price) AS cost
FROM material_usage u JOIN materials m ON m.id=u.material_id JOIN work_logs l ON l.id=u.work_log_id
JOIN work_orders w ON w.id=l.work_order_id JOIN green_sites g ON g.id=w.green_site_id
GROUP BY w.id,g.organization_id,w.team_id,m.id,m.name;
-- 植保。按监测去重后计算发生量，药剂支出单独预聚合。
CREATE OR REPLACE VIEW v_pest_trend AS
SELECT g.organization_id,g.name AS site,p.name AS pest,DATE_FORMAT(m.monitored_at,'%Y-%m') AS month,
 COUNT(*) AS observations,SUM(COALESCE(m.area,0)) AS affected_area,SUM(COALESCE(m.affected_trees,0)) AS affected_trees
FROM monitoring m JOIN green_sites g ON g.id=m.green_site_id JOIN pests p ON p.id=m.pest_id
WHERE m.status<>'驳回' GROUP BY g.organization_id,g.id,g.name,p.id,p.name,DATE_FORMAT(m.monitored_at,'%Y-%m');
CREATE OR REPLACE VIEW v_treatment_effect AS
SELECT t.id,g.organization_id,g.name AS site,p.name AS pest,t.method,t.treated_at,t.effect,t.reviewed_at,
 t.treated_at+INTERVAL 7 DAY AS earliest_review,t.treated_at+INTERVAL 15 DAY AS latest_review,
 ROUND(COALESCE(t.amount*t.unit_price,0),2) AS cost
FROM treatments t JOIN monitoring m ON m.id=t.monitoring_id JOIN pests p ON p.id=m.pest_id
JOIN green_sites g ON g.id=m.green_site_id;
CREATE OR REPLACE VIEW v_pest_annual AS
SELECT g.organization_id,YEAR(m.monitored_at) AS report_year,g.name AS site,p.name AS pest,
 COUNT(*) AS observations,SUM(COALESCE(m.area,0)) AS affected_area,SUM(COALESCE(m.affected_trees,0)) AS affected_trees,
 SUM(COALESCE(t.treatment_count,0)) AS treatment_count,SUM(COALESCE(t.cost,0)) AS cost
FROM monitoring m JOIN green_sites g ON g.id=m.green_site_id JOIN pests p ON p.id=m.pest_id
LEFT JOIN (SELECT monitoring_id,COUNT(*) AS treatment_count,SUM(amount*unit_price) AS cost
           FROM treatments GROUP BY monitoring_id) t ON t.monitoring_id=m.id
WHERE m.status<>'驳回' GROUP BY g.organization_id,YEAR(m.monitored_at),g.id,g.name,p.id,p.name;
CREATE OR REPLACE VIEW v_pest_alerts AS
SELECT n.id,n.organization_id,n.source_id,n.title,n.created_at,g.name AS site,m.severity
FROM notices n JOIN monitoring m ON m.id=n.source_id JOIN green_sites g ON g.id=m.green_site_id WHERE n.kind='植保预警';
-- 灌溉。由设施归集，再按绿地汇总。
CREATE OR REPLACE VIEW v_facility_water AS
SELECT f.id AS facility_id,g.id AS green_site_id,g.organization_id,g.name AS site,DATE_FORMAT(i.started_at,'%Y-%m') AS month,
 SUM(i.volume) AS volume,SUM(IF(i.source='再生水',i.volume,0)) AS recycled
FROM irrigation i JOIN facilities f ON f.id=i.facility_id JOIN green_sites g ON g.id=f.green_site_id
GROUP BY f.id,g.id,g.organization_id,g.name,DATE_FORMAT(i.started_at,'%Y-%m');
CREATE OR REPLACE VIEW v_site_water AS
SELECT green_site_id,organization_id,site,month,SUM(volume) AS volume,SUM(recycled) AS recycled,
 ROUND(100*SUM(recycled)/NULLIF(SUM(volume),0),1) AS recycled_rate
FROM v_facility_water GROUP BY green_site_id,organization_id,site,month;
CREATE OR REPLACE VIEW v_facility_repair AS
SELECT i.id,g.organization_id,g.name AS site,f.code,f.status,i.problem,i.handling,i.inspected_at,i.completed_at,i.cost
FROM inspections i JOIN facilities f ON f.id=i.facility_id JOIN green_sites g ON g.id=f.green_site_id;
CREATE OR REPLACE VIEW v_irrigation_execution AS
SELECT a.id AS advice_number,g.organization_id,f.code,a.status,a.confirmed_at,a.volume AS suggested_volume,
 i.volume AS volume,i.source AS water_source,i.started_at,
 (i.volume-a.volume) AS volume_difference
FROM irrigation_advice a JOIN moisture_readings r ON r.id=a.moisture_reading_id
JOIN facilities f ON f.id=r.facility_id JOIN green_sites g ON g.id=f.green_site_id
LEFT JOIN irrigation i ON i.advice_id=a.id;
-- 公众。对象类型由一组互斥外键确定。公开投影不含申请人及联系方式。
CREATE OR REPLACE VIEW v_adoption_objects AS
SELECT a.id,a.object_type,COALESCE(g.name,CONCAT(p.name,' · ',t.code),CONCAT(f.type,' · ',f.code)) AS name,
 COALESCE(g.organization_id,t.organization_id,fg.organization_id) AS organization_id
FROM adoption_targets a LEFT JOIN green_sites g ON g.id=a.green_site_id
LEFT JOIN ancient_trees t ON t.id=a.ancient_tree_id LEFT JOIN plants p ON p.id=t.plant_id
LEFT JOIN facilities f ON f.id=a.facility_id LEFT JOIN green_sites fg ON fg.id=f.green_site_id;
CREATE OR REPLACE VIEW v_public_agreements AS
SELECT a.id,o.name,o.object_type,a.signed_at,a.published_at,a.amount,a.cycle,p.years
FROM agreements a JOIN applications p ON p.id=a.application_id JOIN v_adoption_objects o ON o.id=p.adoption_target_id
WHERE a.status='已公示';
CREATE OR REPLACE VIEW v_overdue_fulfillments AS
WITH RECURSIVE periods(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM periods WHERE n<80)
SELECT a.id AS agreement_id,p.n AS period,
 TIMESTAMPADD(MONTH,p.n*IF(a.cycle='季',3,12),a.signed_at) AS due_at
FROM agreements a JOIN applications x ON x.id=a.application_id
JOIN periods p ON p.n<=x.years*IF(a.cycle='季',4,1)
WHERE TIMESTAMPADD(MONTH,p.n*IF(a.cycle='季',3,12),a.signed_at)<=CURRENT_TIMESTAMP
AND NOT EXISTS(SELECT 1 FROM fulfillments f WHERE f.agreement_id=a.id AND f.period=p.n);

CREATE OR REPLACE VIEW v_fulfillment_progress AS
SELECT a.id,o.organization_id,p.user_id,o.name,a.signed_at,a.cycle,
 p.years*IF(a.cycle='季',4,1) AS total_periods,
 (SELECT COUNT(*) FROM fulfillments f WHERE f.agreement_id=a.id) AS completed_periods,
 (SELECT COUNT(*) FROM v_overdue_fulfillments due WHERE due.agreement_id=a.id) AS overdue_periods
FROM agreements a JOIN applications p ON p.id=a.application_id JOIN v_adoption_objects o ON o.id=p.adoption_target_id
;
CREATE OR REPLACE VIEW v_feedback_progress AS
SELECT f.id,g.organization_id,f.user_id,g.name AS site,f.type,f.location,f.status,f.created_at,f.reply,
 (SELECT COUNT(*) FROM feedback_actions a WHERE a.feedback_id=f.id) AS action_count
FROM feedback f JOIN green_sites g ON g.id=f.green_site_id;
