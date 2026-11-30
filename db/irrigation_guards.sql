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
