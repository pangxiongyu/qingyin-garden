DROP FUNCTION IF EXISTS rule_value;
DROP EVENT IF EXISTS scheduled_notice_refresh;
DROP PROCEDURE IF EXISTS refresh_notices;
DROP TRIGGER IF EXISTS restoration_completed;
DROP TRIGGER IF EXISTS order_transition;
DROP TRIGGER IF EXISTS material_stock;
DROP TRIGGER IF EXISTS pest_alert;
DROP TRIGGER IF EXISTS treatment_stock;
DROP TRIGGER IF EXISTS inspection_opened;
DROP TRIGGER IF EXISTS inspection_completed;
DROP TRIGGER IF EXISTS facility_normal;
DROP TRIGGER IF EXISTS agreement_approved;
DROP TRIGGER IF EXISTS feedback_closed;
DROP TRIGGER IF EXISTS irrigation_suggestion;
DROP TRIGGER IF EXISTS treatment_plan_executed;
DROP TRIGGER IF EXISTS irrigation_advice_executed;
DROP TRIGGER IF EXISTS fulfillment_notice_resolved;

DELIMITER //
CREATE FUNCTION rule_value(org INT, rule_kind VARCHAR(30), fallback DECIMAL(10,3))
RETURNS DECIMAL(10,3) READS SQL DATA
RETURN COALESCE((SELECT threshold FROM rules WHERE organization_id=org AND kind=rule_kind
  AND effective_date<=CURRENT_DATE ORDER BY effective_date DESC LIMIT 1),fallback)//

CREATE TRIGGER restoration_completed AFTER UPDATE ON restorations FOR EACH ROW
BEGIN
 IF NEW.status='已实施' AND OLD.status<>'已实施' THEN
   IF OLD.status<>'已批准' THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='复壮方案须先批准'; END IF;
   UPDATE ancient_trees SET health=NEW.result_health WHERE id=NEW.ancient_tree_id;
 END IF;
END//

CREATE TRIGGER order_transition BEFORE UPDATE ON work_orders FOR EACH ROW
BEGIN
 IF OLD.status<>NEW.status AND NOT (
   (OLD.status='待派单' AND NEW.status IN ('已派单','已作废')) OR
   (OLD.status='已派单' AND NEW.status IN ('作业中','已作废')) OR
   (OLD.status='作业中' AND NEW.status='已完工') OR
   (OLD.status='已完工' AND NEW.status IN ('已验收','已作废'))
 ) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='工单状态不可跳转或回退'; END IF;
 IF NEW.status IN ('已派单','作业中','已完工','已验收') AND NEW.dispatched_at IS NULL
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='工单缺少派发时间'; END IF;
 IF NEW.status IN ('已完工','已验收') AND (NEW.completed_at IS NULL OR
   NOT EXISTS(SELECT 1 FROM work_logs WHERE work_order_id=NEW.id))
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='完工必须有作业记录'; END IF;
 IF NEW.status='已验收' AND (NEW.inspector_id IS NULL OR NEW.inspected_at IS NULL OR COALESCE(TRIM(NEW.result),'')='')
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='请填写验收人员、时间与结论'; END IF;
END//

CREATE TRIGGER material_stock BEFORE INSERT ON material_usage FOR EACH ROW
BEGIN
 DECLARE unit_name VARCHAR(20);
 DECLARE price DECIMAL(10,2);
 UPDATE materials SET stock=stock-NEW.quantity WHERE id=NEW.material_id AND stock>=NEW.quantity AND NEW.quantity>0;
 IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='物料库存不足或数量无效'; END IF;
 SELECT unit,unit_price INTO unit_name,price FROM materials WHERE id=NEW.material_id;
 SET NEW.unit=unit_name, NEW.unit_price=price;
END//

CREATE TRIGGER pest_alert AFTER INSERT ON monitoring FOR EACH ROW
BEGIN
 DECLARE org INT;
 SELECT organization_id INTO org FROM green_sites WHERE id=NEW.green_site_id;
 IF NEW.severity='重' OR COALESCE(NEW.area,0)>=rule_value(org,'发病面积',100)
   OR COALESCE(NEW.affected_trees,0)>=rule_value(org,'受害株数',30)
 THEN INSERT INTO notices(organization_id,kind,source_id,title)
   VALUES(org,'植保预警',NEW.id,CONCAT('监测 #',NEW.id,' 达到植保预警阈值'));
 END IF;
END//

CREATE TRIGGER treatment_stock BEFORE INSERT ON treatments FOR EACH ROW
BEGIN
 DECLARE price DECIMAL(10,2);
 DECLARE measured DATETIME;
 DECLARE checked_status VARCHAR(20);
 SELECT monitored_at,status INTO measured,checked_status FROM monitoring WHERE id=NEW.monitoring_id;
 IF checked_status<>'已审核' OR NEW.treated_at<measured
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='防治必须基于已审核监测且晚于监测时间'; END IF;
 IF NEW.plan_id IS NOT NULL AND NOT EXISTS (
   SELECT 1 FROM treatment_plans p WHERE p.id=NEW.plan_id AND p.status='已批准'
   AND p.monitoring_id=NEW.monitoring_id AND p.method=NEW.method AND p.reviewed_at<=NEW.treated_at
 ) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='执行记录须匹配已批准方案、监测和防治方式，且作业时间须在审批后'; END IF;
 IF NEW.pesticide_id IS NOT NULL THEN
   UPDATE pesticides SET stock=stock-NEW.amount WHERE id=NEW.pesticide_id AND stock>=NEW.amount AND NEW.amount>0;
   IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='药剂库存不足或用药量无效'; END IF;
   SELECT unit_price INTO price FROM pesticides WHERE id=NEW.pesticide_id;
   SET NEW.unit_price=price;
 END IF;
END//

CREATE TRIGGER treatment_plan_executed AFTER INSERT ON treatments FOR EACH ROW
BEGIN
 IF NEW.plan_id IS NOT NULL THEN
   UPDATE treatment_plans SET status='已执行' WHERE id=NEW.plan_id;
 END IF;
END//

CREATE TRIGGER inspection_opened AFTER INSERT ON inspections FOR EACH ROW
BEGIN
 IF NEW.handling='转维修' AND NEW.completed_at IS NULL THEN
   UPDATE facilities SET status='故障' WHERE id=NEW.facility_id AND status<>'停用';
 END IF;
END//

CREATE TRIGGER inspection_completed AFTER UPDATE ON inspections FOR EACH ROW
BEGIN
 IF OLD.completed_at IS NULL AND NEW.completed_at IS NOT NULL AND NEW.handling='转维修'
 AND NOT EXISTS (SELECT 1 FROM inspections i WHERE i.facility_id=NEW.facility_id AND i.handling='转维修' AND i.completed_at IS NULL)
 THEN UPDATE facilities SET status='正常' WHERE id=NEW.facility_id AND status='故障';
 END IF;
END//

CREATE TRIGGER facility_normal BEFORE UPDATE ON facilities FOR EACH ROW
BEGIN
 IF NEW.status='正常' AND EXISTS (SELECT 1 FROM inspections i WHERE i.facility_id=NEW.id AND i.handling='转维修' AND i.completed_at IS NULL)
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='仍有未闭环的维修记录'; END IF;
END//

CREATE TRIGGER irrigation_suggestion AFTER INSERT ON moisture_readings FOR EACH ROW
BEGIN
 DECLARE org INT;
 DECLARE covered DECIMAL(13,2);
 DECLARE suggested DECIMAL(12,3) DEFAULT 0;
 DECLARE reason_text VARCHAR(220);
 SELECT g.organization_id,f.coverage INTO org,covered FROM facilities f JOIN green_sites g ON g.id=f.green_site_id WHERE f.id=NEW.facility_id;
 IF NEW.forecast_rain>=rule_value(org,'降雨暂停',5) THEN SET reason_text='预报降雨达到暂停阈值';
 ELSEIF NEW.moisture>=rule_value(org,'墒情下限',30) THEN SET reason_text='墒情达到下限，无需灌溉';
 ELSE SET suggested=covered*rule_value(org,'单位灌水',0.003), reason_text='墒情偏低且降雨不足，按覆盖面积估算';
 END IF;
 INSERT INTO irrigation_advice(moisture_reading_id,volume,reason) VALUES(NEW.id,suggested,reason_text);
END//

CREATE TRIGGER irrigation_advice_executed AFTER INSERT ON irrigation FOR EACH ROW
BEGIN
 IF NEW.advice_id IS NOT NULL THEN
   UPDATE irrigation_advice SET status='已执行' WHERE id=NEW.advice_id;
 END IF;
END//

CREATE TRIGGER fulfillment_notice_resolved AFTER INSERT ON fulfillments FOR EACH ROW
BEGIN
 UPDATE notices SET resolved_at=NOW() WHERE kind='履约提醒'
 AND source_id=NEW.agreement_id AND stage=NEW.period AND resolved_at IS NULL;
END//

CREATE TRIGGER agreement_approved BEFORE INSERT ON agreements FOR EACH ROW
BEGIN
 IF NOT EXISTS (SELECT 1 FROM applications WHERE id=NEW.application_id AND status='通过' AND amount=NEW.amount AND applied_at<=NEW.signed_at)
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='协议须对应已通过申请，且金额一致'; END IF;
END//

CREATE TRIGGER feedback_closed BEFORE UPDATE ON feedback FOR EACH ROW
BEGIN
 IF NEW.status='已办结' AND (OLD.status<>'处理中' OR NOT EXISTS
    (SELECT 1 FROM feedback_actions WHERE feedback_id=NEW.id))
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='反馈办结须先受理并登记处理记录'; END IF;
END//

CREATE PROCEDURE refresh_notices()
BEGIN
 INSERT INTO notices(organization_id,kind,source_id,stage,title)
 SELECT g.organization_id,'工单超期',w.id,0,CONCAT('工单 #',w.id,' 超过要求完成时间')
 FROM work_orders w JOIN green_sites g ON g.id=w.green_site_id
 WHERE w.status IN ('待派单','已派单','作业中') AND w.due_at<NOW()
   AND TIMESTAMPDIFF(HOUR,w.due_at,NOW())>=rule_value(g.organization_id,'超期提醒',0)
 ON DUPLICATE KEY UPDATE stage=notices.stage;
 INSERT INTO notices(organization_id,kind,source_id,stage,title)
 SELECT g.organization_id,'履约提醒',d.agreement_id,d.period,
        CONCAT('认养协议 #',d.agreement_id,' 第 ',d.period,' 期尚未履约（截止 ',DATE(d.due_at),'）')
 FROM v_overdue_fulfillments d JOIN agreements a ON a.id=d.agreement_id
 JOIN applications p ON p.id=a.application_id JOIN v_adoption_objects g ON g.id=p.adoption_target_id
 ON DUPLICATE KEY UPDATE resolved_at=NULL;
 UPDATE notices n JOIN fulfillments f ON f.agreement_id=n.source_id AND f.period=n.stage
 SET n.resolved_at=NOW() WHERE n.kind='履约提醒' AND n.resolved_at IS NULL;
END//

CREATE EVENT scheduled_notice_refresh ON SCHEDULE EVERY 5 MINUTE
STARTS CURRENT_TIMESTAMP + INTERVAL 5 MINUTE DO CALL refresh_notices()//
DELIMITER ;

-- BEGIN IRRIGATION V6 GUARDS
DELIMITER //
CREATE PROCEDURE check_irrigation_window(
 IN facility INT, IN begin_at DATETIME, IN finish_at DATETIME, IN existing_id INT)
BEGIN
 DECLARE facility_status VARCHAR(10);
 DECLARE conflicting_id INT;
 -- The facility row serializes inserts even when the interval query finds no rows.
 SELECT status INTO facility_status FROM facilities WHERE id=facility FOR UPDATE;
 IF facility_status IS NULL OR facility_status<>'正常'
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='设施故障或停用期间不可登记灌溉'; END IF;
 -- A locking read sees the most recently committed intervals under REPEATABLE READ.
 SELECT id INTO conflicting_id FROM irrigation
 WHERE facility_id=facility AND started_at<finish_at AND ended_at>begin_at
 AND (existing_id IS NULL OR id<>existing_id)
 LIMIT 1 FOR SHARE;
 IF conflicting_id IS NOT NULL
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='该设施的灌溉时段已有记录'; END IF;
END//

CREATE TRIGGER irrigation_window_insert_v6 BEFORE INSERT ON irrigation FOR EACH ROW
BEGIN
 CALL check_irrigation_window(NEW.facility_id,NEW.started_at,NEW.ended_at,NULL);
 IF NEW.advice_id IS NOT NULL AND NOT EXISTS(
   SELECT 1 FROM irrigation_advice a JOIN moisture_readings m ON m.id=a.moisture_reading_id
   WHERE a.id=NEW.advice_id AND a.status='已确认' AND a.volume>0 AND m.facility_id=NEW.facility_id
   AND a.reviewer_id IS NOT NULL AND NEW.started_at>=a.confirmed_at
 ) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='灌溉须匹配同一设施的已确认建议，且开始时间须在确认之后'; END IF;
END//

CREATE TRIGGER irrigation_window_update BEFORE UPDATE ON irrigation FOR EACH ROW
BEGIN
 IF NOT (NEW.advice_id <=> OLD.advice_id)
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='实际灌溉的建议关联不可在原记录上更换'; END IF;
 IF NEW.facility_id<>OLD.facility_id OR NEW.started_at<>OLD.started_at OR NEW.ended_at<>OLD.ended_at THEN
   CALL check_irrigation_window(NEW.facility_id,NEW.started_at,NEW.ended_at,OLD.id);
   IF NEW.advice_id IS NOT NULL AND NOT EXISTS(
     SELECT 1 FROM irrigation_advice a JOIN moisture_readings m ON m.id=a.moisture_reading_id
     WHERE a.id=NEW.advice_id AND m.facility_id=NEW.facility_id
       AND NEW.started_at>=a.confirmed_at
   ) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='修改后须匹配原建议的设施和确认时间'; END IF;
 END IF;
END//

DELIMITER ;
