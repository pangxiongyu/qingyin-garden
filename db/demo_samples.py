"""Add a named, self-contained set of classroom scenarios to a Qingyin demo database."""
from argparse import ArgumentParser
from datetime import date, timedelta
from decimal import Decimal, ROUND_CEILING
from secrets import token_hex

from .core import ROOT, transaction
from .ingestion import document, event_key, record_event, record_moisture, telemetry

SITE_CODE = "GD-QX-01"
SITE_NAME = "清溪青禾园"
TREE_CODE = "GS-QX-01"
DRIP_CODE = "SS-QX-01"
SPRINKLER_CODE = "SS-QX-02"
IMPORT_ACTION = "导入台账"


def rename_legacy_samples(cur):
    cur.execute("""SELECT g.id,g.organization_id,a.id AS audit_id FROM green_sites g
                   JOIN audit_log a ON a.entity='green_sites' AND a.row_id=g.id
                   WHERE g.code='GD-DEMO-001' AND a.operation='导入课程样例'
                     AND JSON_UNQUOTE(JSON_EXTRACT(a.changes,'$.sample'))='course-v1' FOR UPDATE""")
    legacy = cur.fetchone()
    if not legacy:
        return False
    site = legacy["id"]
    cur.execute("UPDATE green_sites SET code=%s,name=IF(name='【演示】清溪教学绿地',%s,name) WHERE id=%s",
                (SITE_CODE, SITE_NAME, site))
    cur.execute("""UPDATE ancient_trees SET code=%s,location=IF(location='教学绿地北侧树池','北侧步道树池',location)
                   WHERE green_site_id=%s AND code='GS-DEMO-001'""", (TREE_CODE, site))
    for old, new in (("SS-DEMO-001", DRIP_CODE), ("SS-DEMO-002", SPRINKLER_CODE)):
        cur.execute("UPDATE facilities SET code=%s WHERE green_site_id=%s AND code=%s", (new, site, old))

    for table, field, scope in (
        ("restorations", "plan", "t.ancient_tree_id IN (SELECT id FROM ancient_trees WHERE green_site_id=%s)"),
        ("work_logs", "content", "t.work_order_id IN (SELECT id FROM work_orders WHERE green_site_id=%s)"),
        ("treatment_plans", "title", "t.monitoring_id IN (SELECT id FROM monitoring WHERE green_site_id=%s)"),
        ("inspections", "problem", "t.facility_id IN (SELECT id FROM facilities WHERE green_site_id=%s)"),
        ("irrigation", "method", "t.facility_id IN (SELECT id FROM facilities WHERE green_site_id=%s)"),
        ("fulfillments", "content", "t.agreement_id IN (SELECT a.id FROM agreements a JOIN applications p ON p.id=a.application_id "
                                   "JOIN adoption_targets o ON o.id=p.adoption_target_id WHERE o.green_site_id=%s)"),
        ("feedback", "description", "t.green_site_id=%s"),
    ):
        cur.execute(f"UPDATE {table} t SET t.{field}=SUBSTRING(t.{field},5) WHERE {scope} AND LEFT(t.{field},4)='【演示】'",
                    (site,))
    cur.execute("""UPDATE materials m JOIN material_usage u ON u.material_id=m.id
                   JOIN work_logs l ON l.id=u.work_log_id JOIN work_orders w ON w.id=l.work_order_id
                   SET m.name='树木支撑带' WHERE w.green_site_id=%s AND m.name='【演示】树木支撑带'""", (site,))
    cur.execute("""UPDATE applications a JOIN adoption_targets o ON o.id=a.adoption_target_id
                   SET a.applicant_name=CASE a.applicant_name WHEN '【演示】待审核认养人' THEN '梁雨晴'
                       WHEN '【演示】待签约认养人' THEN '周嘉宁' ELSE '志愿养护小组' END,
                       a.contact=IF(a.contact='课程演示','站内联系',a.contact)
                   WHERE o.green_site_id=%s AND a.applicant_name IN ('【演示】待审核认养人','【演示】待签约认养人','【演示】志愿养护小组')""", (site,))
    cur.execute("""UPDATE feedback SET name=IF(name='【演示】社区居民','社区居民',name),
                     contact=CASE contact WHEN '课程演示' THEN '站内联系' WHEN '课程演示·城管' THEN '本地模拟·城管' ELSE contact END,
                     location=IF(location='教学绿地南入口','绿地南入口',location) WHERE green_site_id=%s""", (site,))

    cur.execute("""UPDATE ingestion_events e JOIN monitoring m ON m.id=e.subject_id
                   SET e.quality_note=SUBSTRING(e.quality_note,8)
                   WHERE e.subject_type='monitoring' AND m.green_site_id=%s AND e.source='人工'
                     AND LEFT(e.quality_note,7)='课程演示 · '""", (site,))
    cur.execute("""UPDATE ingestion_events e JOIN feedback f ON f.id=e.subject_id JOIN green_sites g ON g.id=f.green_site_id
                   SET e.payload=JSON_SET(e.payload,'$."绿地"',g.name),
                       e.quality_note=IF(e.quality_note='课程演示 · 待受理','待受理',e.quality_note)
                   WHERE e.subject_type='feedback' AND f.green_site_id=%s AND e.source='人工'
                     AND JSON_UNQUOTE(JSON_EXTRACT(e.payload,'$."绿地"'))='【演示】清溪教学绿地'""", (site,))
    cur.execute("""UPDATE ingestion_events e JOIN moisture_readings m ON m.id=e.subject_id
                   JOIN facilities f ON f.id=m.facility_id
                   SET e.quality_note='模拟气象模型估值。'
                   WHERE e.subject_type='moisture_readings' AND f.green_site_id=%s AND e.source='气象接入'
                     AND e.quality_note='课程演示 · 模拟气象模型估值。'""", (site,))
    cur.execute("""UPDATE ingestion_events SET provider=CONCAT('本地模拟·',SUBSTRING(provider,6)),
                     payload=CASE WHEN source='设备' THEN JSON_SET(payload,'$."设施编号"',%s)
                         WHEN source='城管平台' THEN JSON_SET(payload,'$.green_site_code',%s,'$.description','巡查发现落叶遮挡盲道。')
                         WHEN source='AI识别' THEN JSON_SET(payload,'$."可见现象"','配图为公园全景，缺少叶片近照。') ELSE payload END
                   WHERE organization_id=%s AND (
                     (provider='课程演示·遥测' AND external_id IN ('telemetry-air_temperature','telemetry-rainfall','telemetry-water_flow','telemetry-air_humidity'))
                     OR (provider='课程演示·城管' AND external_id='ticket-review-v1')
                     OR (provider='课程演示·DeepSeek' AND external_id='photo-review-v1'))""", (DRIP_CODE, SITE_CODE, legacy["organization_id"]))
    cur.execute("UPDATE audit_log SET operation=%s,changes=JSON_SET(changes,'$.code',%s) WHERE id=%s",
                (IMPORT_ACTION, SITE_CODE, legacy["audit_id"]))
    return True


def add_demo_samples(cur, batch: date | None = None):
    cur.execute("SELECT id FROM users WHERE username='admin' AND role='admin' FOR UPDATE")
    admin = cur.fetchone()
    if not admin:
        raise RuntimeError("缺少青荫初始化管理员账号。")

    if batch is None and rename_legacy_samples(cur):
        return False
    suffix = batch.strftime("%Y%m%d") if batch else ""
    site_code = f"GD-QX-{suffix}" if batch else SITE_CODE
    site_name = f"{SITE_NAME}·{suffix}" if batch else SITE_NAME
    tree_code = f"GS-QX-{suffix}" if batch else TREE_CODE
    drip_code = f"SS-QX-{suffix}-01" if batch else DRIP_CODE
    sprinkler_code = f"SS-QX-{suffix}-02" if batch else SPRINKLER_CODE
    sample_key = f"course-{suffix}" if batch else "course-v1"

    cur.execute("SELECT id FROM green_sites WHERE code=%s", (site_code,))
    existing = cur.fetchone()
    if existing:
        cur.execute("""SELECT id FROM audit_log WHERE entity='green_sites' AND row_id=%s AND operation=%s
                          AND JSON_UNQUOTE(JSON_EXTRACT(changes,'$.sample'))=%s""",
                    (existing["id"], IMPORT_ACTION, sample_key))
        if not cur.fetchone():
            raise RuntimeError(f"绿地编号 {site_code} 已被其他记录使用。")
        return False

    cur.execute("""SELECT g.organization_id AS org,g.district,g.longitude,g.latitude,p.host_plant_id AS plant,p.id AS pest,
                          c.id AS crew,c.team_id AS team,r.id AS resource,m.id AS manager,b.id AS pest_user,
                          f.id AS facility_user,u.id AS public_user,v.id AS public_other,NOW() AS now
                   FROM green_sites g JOIN pests p ON p.name='槐蚜'
                   JOIN users c ON c.username='crew' AND c.role='crew' AND c.organization_id=g.organization_id
                   JOIN teams t ON t.id=c.team_id AND t.organization_id=g.organization_id
                   JOIN organizations o ON o.id=g.organization_id
                   JOIN users r ON r.username='resource' AND r.role='resource' AND r.organization_id=o.parent_id
                   JOIN users m ON m.username='manager' AND m.role='manager' AND m.organization_id=o.parent_id
                   JOIN users b ON b.username='pest' AND b.role='pest' AND b.organization_id=o.parent_id
                   JOIN users f ON f.username='facility' AND f.role='facility' AND f.organization_id=o.parent_id
                   JOIN users u ON u.username='public' AND u.role='public'
                   JOIN users v ON v.username='public2' AND v.role='public'
                   WHERE g.code='GD-001' AND g.name='清溪公园'""")
    actors = cur.fetchone()
    if not actors:
        raise RuntimeError("找不到完整的清溪公园初始化账号与档案，无法补录样例。")
    now = actors["now"]
    org = actors["org"]
    coords = {key: actors[key] for key in ("longitude", "latitude")}

    def add(table, **fields):
        placeholders = ",".join(["%s"] * len(fields))
        cur.execute(f"INSERT INTO {table} ({','.join(fields)}) VALUES ({placeholders})", tuple(fields.values()))
        return cur.lastrowid

    site = add("green_sites", code=site_code, name=site_name, type="公园绿地", area=1800,
               district=actors["district"], grade="二级", built_year=now.year - 1, organization_id=org, **coords)

    def journal(source, provider, external_id, kind, data, status, note, *, subject=(None, None), observed=None):
        record_event(cur, event_key(source, provider, external_id), kind=kind, org=org,
                     at=observed or now, payload=data, status=status, note=note, subject=subject)

    add("site_changes", green_site_id=site, actor_id=actors["resource"], proposed=document({"area": 1860}))
    tree = add("ancient_trees", code=tree_code, plant_id=actors["plant"], age=146, protection="二级", health="衰弱",
               green_site_id=site, location="北侧步道树池", organization_id=org,
               designation_date=now.date() - timedelta(days=365), **coords)
    add("restorations", ancient_tree_id=tree, plan="检查树池排水与根区板结，确定复壮范围。", actor_id=actors["resource"])
    if batch:
        add("site_changes", green_site_id=site, actor_id=actors["manager"], proposed=document({"grade": "一级"}))
        add("restorations", ancient_tree_id=tree, plan="分区疏松根区土壤，改善透气性并复查树势。", actor_id=actors["manager"])
    add("plantings", green_site_id=site, plant_id=actors["plant"], quantity=27, area=330,
        planted_date=now.date() - timedelta(days=700), growth="壮龄")

    plan = add("plans", green_site_id=site, project="修剪", cycle="月", hours=3, team_id=actors["team"], status="有效")
    add("plans", green_site_id=site, project="补植", cycle="季", hours=5, team_id=actors["team"])
    material_name = f"树木支撑带·{suffix}" if batch else "树木支撑带"
    material = add("materials", name=material_name, unit="件", stock=25, unit_price="12.50")
    illustration = (ROOT / "web/assets/park.webp").read_bytes()
    photo_id = token_hex(16)
    add("photos", id=photo_id, user_id=actors["crew"], mime="image/webp", content=illustration)

    def order(days, status, *, rework_of=None, temporary=False):
        created, dispatched = now - timedelta(days=5), now - timedelta(days=4)
        due = now + timedelta(days=days) if days else now.replace(hour=23, minute=59, second=59)
        row = add("work_orders", plan_id=None if temporary else plan, green_site_id=site,
                  team_id=actors["team"], project="保洁" if temporary else "修剪", rework_of_id=rework_of,
                  created_at=created, due_at=due)
        if status == "待派单":
            return row
        cur.execute("UPDATE work_orders SET status='已派单',dispatched_at=%s WHERE id=%s", (dispatched, row))
        if status == "已派单":
            return row
        cur.execute("UPDATE work_orders SET status='作业中' WHERE id=%s", (row,))
        ended = now - timedelta(days=3)
        log = add("work_logs", work_order_id=row, user_id=actors["crew"], started_at=ended - timedelta(hours=2),
                  ended_at=ended, content="修剪遮挡步道的低垂枝条，记录现场作业。", hours="1.50",
                  weather="晴", photo=f"/api/photos/{photo_id}")
        add("material_usage", work_log_id=log, material_id=material, quantity=2, unit="件", unit_price=0)
        if status == "作业中":
            return row
        cur.execute("UPDATE work_orders SET status='已完工',completed_at=%s WHERE id=%s", (ended, row))
        if status != "已完工":
            result = "修剪结果通过现场验收。" if status == "已验收" else "步道入口仍有低垂枝条，需重新修剪。"
            cur.execute("""UPDATE work_orders SET status=%s,inspector_id=%s,inspected_at=%s,result=%s WHERE id=%s""",
                        (status, actors["manager"], now - timedelta(days=2), result, row))
        return row

    order(0, "待派单", temporary=True)
    order(-2, "待派单")
    order(2, "已派单")
    order(3, "作业中")
    order(1, "已完工")
    order(-1, "已验收")
    rejected = order(-1, "已作废")
    order(3, "待派单", rework_of=rejected)

    monitoring_photo = token_hex(16)
    add("photos", id=monitoring_photo, user_id=actors["pest_user"], mime="image/webp", content=illustration)
    pest_user = actors["pest_user"]
    if batch:
        cur.execute("SELECT rule_value(%s,'发病面积',100) AS area_limit", (org,))
        area_limit = cur.fetchone()["area_limit"]
        cent = Decimal("0.01")
        threshold = area_limit.quantize(cent, rounding=ROUND_CEILING)
        margin = Decimal("1") if threshold > 1 else cent
        measured_at = now - timedelta(hours=2)
        for area in (threshold - margin, threshold, threshold + margin):
            if area <= 0:
                continue
            monitoring = add("monitoring", green_site_id=site, plant_id=actors["plant"], pest_id=actors["pest"],
                             area=area, severity="中", monitored_at=measured_at, user_id=pest_user)
            journal("人工", "植保监测", monitoring, "植保监测",
                    {"发生面积（平方米）": area, "危害程度": "中"}, "待核验", "待审核监测面积",
                    subject=("monitoring", monitoring), observed=measured_at)
    for stage, age, area in (("监测审核", 1, 124), ("方案审核", 3, 46), ("执行防治", 2, 68), ("效果复核", 12, 81)):
        monitored_at = now - timedelta(days=age)
        pending = stage == "监测审核"
        monitoring = add("monitoring", green_site_id=site, plant_id=actors["plant"], pest_id=actors["pest"],
                         area=area, severity="中", monitored_at=monitored_at, user_id=pest_user,
                         status="待审核" if pending else "已审核", image=f"/api/photos/{monitoring_photo}" if pending else None)
        journal("人工", "植保监测", monitoring, "植保监测", {"发生面积（平方米）": area, "危害程度": "中"},
                "待核验" if pending else "已核验", stage,
                subject=("monitoring", monitoring), observed=monitored_at)
        if pending:
            journal("AI识别", "本地模拟·DeepSeek", f"photo-review-{sample_key}" if batch else "photo-review-v1", "植保照片识别",
                    {"类别": "无法判断", "可见现象": "配图为公园全景，缺少叶片近照。", "模型自报置信度": None},
                    "待核验", "模拟识别结果，用于核验流程。", subject=("monitoring", monitoring))
            continue
        approved = stage != "方案审核"
        treatment_plan = add("treatment_plans", monitoring_id=monitoring, title=f"槐蚜防治 · {stage}", method="物理",
                             details="现场复核后清理受害枝叶，记录前后变化。", scheduled_at=monitored_at + timedelta(days=1),
                             actor_id=pest_user, status="已批准" if approved else "待审核", created_at=monitored_at,
                             reviewer_id=actors["manager"] if approved else None, reviewed_at=monitored_at if approved else None)
        if stage == "效果复核":
            add("treatments", monitoring_id=monitoring, method="物理", treated_at=monitored_at + timedelta(days=2),
                organization_id=org, plan_id=treatment_plan)

    facility_user = actors["facility_user"]
    watering_station = add("facilities", green_site_id=site, code=drip_code, type="滴灌", coverage=450,
                           launched_date=now.date() - timedelta(days=100))
    repair_station = add("facilities", green_site_id=site, code=sprinkler_code, type="喷灌", coverage=300,
                         launched_date=now.date() - timedelta(days=120))
    add("inspections", facility_id=repair_station, inspector_id=facility_user, inspected_at=now - timedelta(hours=2),
        problem="末端喷头堵塞，需更换滤网。", handling="转维修")
    add("inspections", facility_id=watering_station, inspector_id=facility_user, inspected_at=now - timedelta(hours=3),
        problem="过滤网积沙，已清洗。", handling="现场处理", completed_at=now - timedelta(hours=3))

    for hours, moisture, rain, source, stage in (
        (32, 23, 1, "人工", "已执行"), (20, 25, 0, "人工", "已确认"),
        (12, 24, 0, "设备", "待确认"), (8, 30, 0, "人工", "不执行"),
        (4, 22, 5, "气象接入", "待确认"),
    ):
        measured_at = now - timedelta(hours=hours)
        reading = add("moisture_readings", facility_id=watering_station, moisture=moisture, forecast_rain=rain,
                      measured_at=measured_at, source=source)
        if source == "气象接入":
            # Match the backfill identity so this labeled sample cannot produce a second provenance entry.
            journal(source, "Open-Meteo", f"{watering_station}:{measured_at.isoformat(timespec='seconds')}",
                    "土壤含水率", {"含水率（%）": moisture, "预报降雨（毫米）": rain}, "已核验", "模拟气象模型估值。",
                    subject=("moisture_readings", reading), observed=measured_at)
        else:
            record_moisture(cur, reading, watering_station, moisture, rain, measured_at, source)
        if stage != "待确认":
            confirmed = measured_at + timedelta(minutes=10) if stage != "不执行" else None
            cur.execute("UPDATE irrigation_advice SET status=%s,reviewer_id=%s,confirmed_at=%s WHERE moisture_reading_id=%s",
                        ("已确认" if stage == "已执行" else stage, facility_user, confirmed, reading))
            if stage == "已执行":
                cur.execute("SELECT id FROM irrigation_advice WHERE moisture_reading_id=%s", (reading,))
                add("irrigation", facility_id=watering_station, started_at=confirmed + timedelta(minutes=5),
                    ended_at=confirmed + timedelta(minutes=35), method="分区滴灌", volume="1.20", source="再生水",
                    user_id=facility_user, advice_id=cur.fetchone()["id"])

    device_provider = f"本地模拟·遥测·{suffix}" if batch else "本地模拟·遥测"
    for metric, unit, value in (("air_temperature", "°C", 22.5), ("rainfall", "mm", 2),
                                ("water_flow", "m³/h", 3.2), ("air_humidity", "%", 105)):
        kind, normalized, status, note = telemetry(value, unit, metric)
        journal("设备", device_provider, "telemetry-" + metric, kind,
                {"指标": metric, "读数": normalized, "单位": unit, "设施编号": drip_code},
                status, "模拟设备上报。" + note, subject=("facilities", watering_station))

    target = add("adoption_targets", object_type="绿地", green_site_id=site)
    public_user = actors["public_user"]
    add("applications", user_id=public_user, applicant_type="个人", applicant_name="梁雨晴",
        contact="站内联系", adoption_target_id=target, applied_at=now - timedelta(hours=2), years=2, amount=260)
    add("applications", user_id=actors["public_other"], applicant_type="个人", applicant_name="周嘉宁",
        contact="站内联系", adoption_target_id=target, applied_at=now - timedelta(days=2), years=1,
        amount=0, status="通过", reviewer_id=actors["manager"])
    application = add("applications", user_id=public_user, applicant_type="单位", applicant_name="志愿养护小组",
                      contact="站内联系", adoption_target_id=target, years=3, amount=400,
                      applied_at=now - timedelta(days=555), status="通过", reviewer_id=actors["manager"])
    agreement = add("agreements", application_id=application, signed_at=now - timedelta(days=540), amount=400,
                    cycle="季", status="已公示", published_at=now - timedelta(days=538))
    add("fulfillments", agreement_id=agreement, period=1, fulfilled_at=now - timedelta(days=460),
        method="志愿服务", content="志愿小组完成第一期树池清理。", reviewer_id=actors["manager"])

    feedback = add("feedback", user_id=public_user, name="社区居民", contact="站内联系", type="设施损坏",
                   location="绿地南入口", green_site_id=site, description="入口座椅有松动，待受理与现场核实。", **coords)
    journal("人工", "公众反馈", feedback, "公众反馈", {"类型": "设施损坏", "绿地": site_name},
            "待核验", "待受理", subject=("feedback", feedback))
    journal("城管平台", "本地模拟·城管", f"ticket-review-{sample_key}" if batch else "ticket-review-v1", "城管转办",
            {"site_id": site, "green_site_code": site_code, "type": "环境卫生", "location": "北侧步道",
             "description": "巡查发现落叶遮挡盲道。"}, "待核验", "模拟城管来件，核验后可转入公众反馈。")

    add("audit_log", user_id=admin["id"], entity="green_sites", row_id=site, operation=IMPORT_ACTION,
        changes=document({"code": site_code, "sample": sample_key}))
    cur.execute("CALL refresh_notices()")
    return True


def main():
    parser = ArgumentParser(description="向当前青荫数据库导入一批课程测试记录。")
    parser.add_argument("--batch", type=date.fromisoformat, required=True, metavar="YYYY-MM-DD",
                        help="批次日期。同一批次重复运行时保留已有记录。")
    args = parser.parse_args()
    with transaction() as connection, connection.cursor() as cursor:
        added = add_demo_samples(cursor, args.batch)
    print(f"GD-QX-{args.batch:%Y%m%d}：{'记录已导入' if added else '该批次已存在'}。")


if __name__ == "__main__":
    main()
