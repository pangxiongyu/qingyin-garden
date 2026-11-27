-- 1. 绿地资源、物种、复壮次数。LEFT JOIN 保留无复壮历史和独立古树。
SELECT t.code,p.name AS species,g.name AS green_site,o.name AS organization,
       COUNT(r.id) AS restored
FROM ancient_trees t JOIN plants p ON p.id=t.plant_id
JOIN organizations o ON o.id=t.organization_id LEFT JOIN green_sites g ON g.id=t.green_site_id
LEFT JOIN restorations r ON r.ancient_tree_id=t.id AND r.status='已实施'
GROUP BY t.id,t.code,p.name,g.name,o.name ORDER BY t.code;

-- 2. 班组按本自然季度统计。工时先按工单聚合，避免一单多次记录引起重复计量。
WITH per_order AS (SELECT work_order_id,SUM(hours) AS hours FROM work_logs GROUP BY work_order_id)
SELECT o.name AS organization,t.name AS team,COUNT(*) AS orders,
       ROUND(100*AVG(w.status IN ('已完工','已验收')),1) AS completion_rate,
       ROUND(AVG(IF(w.status IN ('已完工','已验收'),COALESCE(l.hours,0),NULL)),2) AS avg_hours
FROM work_orders w JOIN teams t ON t.id=w.team_id
JOIN organizations o ON o.id=t.organization_id LEFT JOIN per_order l ON l.work_order_id=w.id
WHERE YEAR(w.due_at)=YEAR(CURRENT_DATE) AND QUARTER(w.due_at)=QUARTER(CURRENT_DATE) AND w.status<>'已作废'
GROUP BY o.name,t.name ORDER BY completion_rate DESC,t.name;

-- 3. 近 30 天发生面积与防治药剂投入。药剂明细与监测记录一对多，须预聚合。
WITH inputs AS (SELECT monitoring_id,SUM(amount*unit_price) AS cost FROM treatments GROUP BY monitoring_id)
SELECT g.name,p.name AS pest,SUM(COALESCE(m.area,0)) AS affected_area,SUM(COALESCE(i.cost,0)) AS input_cost
FROM monitoring m JOIN green_sites g ON g.id=m.green_site_id JOIN pests p ON p.id=m.pest_id
LEFT JOIN inputs i ON i.monitoring_id=m.id
WHERE m.monitored_at>=CURRENT_DATE-INTERVAL 29 DAY AND m.monitored_at<CURRENT_DATE+INTERVAL 1 DAY
GROUP BY g.id,g.name,p.id,p.name ORDER BY affected_area DESC,g.name;

-- 4. 分绿地计算每月用水及累计用水，上一行是同一绿地的前一个计量月。
SELECT w.site,w.month,w.volume,w.recycled_rate,
 SUM(w.volume) OVER(PARTITION BY w.green_site_id ORDER BY w.month) AS cumulative_volume,
 LAG(w.volume) OVER(PARTITION BY w.green_site_id ORDER BY w.month) AS previous_volume
FROM v_site_water w JOIN green_sites g ON g.id=w.green_site_id
JOIN organizations o ON o.id=g.organization_id
ORDER BY w.site,w.month;

-- 5. 只查尚未生成协议的已通过申请，按时间倒序分页。
SELECT a.id,t.name,t.object_type,g.name AS organization,a.applied_at,a.amount
FROM applications a JOIN v_adoption_objects t ON t.id=a.adoption_target_id
JOIN organizations g ON g.id=t.organization_id
WHERE a.status='通过' AND NOT EXISTS(SELECT 1 FROM agreements x WHERE x.application_id=a.id)
ORDER BY a.applied_at DESC,a.id DESC LIMIT 12 OFFSET 0;

-- 6. 反馈工单闭环覆盖率，比较明细数和回复而不重复统计同一条反馈。
SELECT g.district,COUNT(*) AS feedback_count,
       SUM(f.status='已办结' AND EXISTS(SELECT 1 FROM feedback_actions h WHERE h.feedback_id=f.id)) AS closed
FROM feedback f JOIN green_sites g ON g.id=f.green_site_id JOIN organizations o ON o.id=g.organization_id
GROUP BY g.district ORDER BY g.district;
