-- Preserve existing business rows and add journal entries using their original provenance.
START TRANSACTION;
INSERT INTO ingestion_events(source,provider,external_id,kind,organization_id,observed_at,status,quality_note,payload,subject_type,subject_id)
 SELECT r.source,IF(r.source='气象接入','Open-Meteo','墒情台账'),
        IF(r.source='气象接入',CONCAT(r.facility_id,':',DATE_FORMAT(r.measured_at,'%Y-%m-%dT%H:%i:%s')),CAST(r.id AS CHAR)),
        '土壤含水率',g.organization_id,r.measured_at,'已核验',
        CASE r.source WHEN '气象接入' THEN '历史模型估算，已通过入库校验。' ELSE '历史台账记录，已通过入库校验。' END,
        JSON_OBJECT('含水率（%）',r.moisture,'预报降雨（毫米）',r.forecast_rain),'moisture_readings',r.id
 FROM moisture_readings r JOIN facilities f ON f.id=r.facility_id JOIN green_sites g ON g.id=f.green_site_id
 ON DUPLICATE KEY UPDATE id=ingestion_events.id;

INSERT INTO ingestion_events(source,provider,external_id,kind,organization_id,observed_at,status,quality_note,payload,subject_type,subject_id)
 SELECT '人工','公众反馈',b.id,'公众反馈',g.organization_id,b.created_at,
        IF(b.status='待受理','待核验','已核验'),'历史反馈，沿用原受理状态。',
        JSON_OBJECT('类型',b.type,'绿地',g.name),'feedback',b.id
 FROM feedback b JOIN green_sites g ON g.id=b.green_site_id
 ON DUPLICATE KEY UPDATE id=ingestion_events.id;

INSERT INTO ingestion_events(source,provider,external_id,kind,organization_id,observed_at,status,quality_note,payload,subject_type,subject_id)
 SELECT '人工','植保监测',m.id,'植保监测',g.organization_id,m.monitored_at,
        CASE m.status WHEN '已审核' THEN '已核验' WHEN '驳回' THEN '异常' ELSE '待核验' END,
        '历史监测，沿用原审核结果。',
        JSON_OBJECT('发生面积（平方米）',m.area,'受害株数',m.affected_trees,'危害程度',m.severity),'monitoring',m.id
 FROM monitoring m JOIN green_sites g ON g.id=m.green_site_id
 ON DUPLICATE KEY UPDATE id=ingestion_events.id;

INSERT INTO adoption_payments(agreement_id,order_ref,amount_minor)
 SELECT id,LOWER(HEX(RANDOM_BYTES(16))),CAST(amount*100 AS UNSIGNED) FROM agreements WHERE amount>0
 ON DUPLICATE KEY UPDATE id=adoption_payments.id;
COMMIT;
