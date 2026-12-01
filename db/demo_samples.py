"""Add a named, self-contained set of classroom scenarios to a Qingyin demo database."""
from datetime import timedelta
from secrets import token_hex

from .core import ROOT
from .ingestion import document, event_key, record_event, record_moisture, telemetry

SITE_CODE = "GD-DEMO-001"
SITE_NAME = "【演示】清溪教学绿地"
IMPORT_ACTION = "导入课程样例"


def add_demo_samples(cur):
    cur.execute("SELECT id FROM users WHERE username='admin' AND role='admin' FOR UPDATE")
    admin = cur.fetchone()
    if not admin:
        raise RuntimeError("缺少青荫演示管理员账号。")

    cur.execute("SELECT id FROM green_sites WHERE code=%s", (SITE_CODE,))
    existing = cur.fetchone()
    if existing:
        cur.execute("SELECT id FROM audit_log WHERE entity='green_sites' AND row_id=%s AND operation=%s",
                    (existing["id"], IMPORT_ACTION))
        if not cur.fetchone():
            raise RuntimeError(f"绿地编号 {SITE_CODE} 已被其他记录使用。")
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
        raise RuntimeError("找不到完整的清溪公园演示账号与档案，无法安全添加课程样例。")
    now = actors["now"]
    org = actors["org"]
    coords = {key: actors[key] for key in ("longitude", "latitude")}

    def add(table, **fields):
        placeholders = ",".join(["%s"] * len(fields))
        cur.execute(f"INSERT INTO {table} ({','.join(fields)}) VALUES ({placeholders})", tuple(fields.values()))
        return cur.lastrowid

    site = add("green_sites", code=SITE_CODE, name=SITE_NAME, type="公园绿地", area=1800,
               district=actors["district"], grade="二级", built_year=now.year - 1, organization_id=org, **coords)

    def journal(source, provider, external_id, kind, data, status, note, *, subject=(None, None), observed=None):
        record_event(cur, event_key(source, provider, external_id), kind=kind, org=org,
                     at=observed or now, payload=data, status=status, note=note, subject=subject)

    add("site_changes", green_site_id=site, actor_id=actors["resource"], proposed=document({"area": 1860}))
    tree = add("ancient_trees", code="GS-DEMO-001", plant_id=actors["plant"], age=146, protection="二级", health="衰弱",
               green_site_id=site, location="教学绿地北侧树池", organization_id=org,
               designation_date=now.date() - timedelta(days=365), **coords)
    add("restorations", ancient_tree_id=tree, plan="【演示】检查树池排水与根区板结，确定复壮范围。", actor_id=actors["resource"])
    add("plantings", green_site_id=site, plant_id=actors["plant"], quantity=27, area=330,
        planted_date=now.date() - timedelta(days=700), growth="壮龄")

    plan = add("plans", green_site_id=site, project="修剪", cycle="月", hours=3, team_id=actors["team"], status="有效")
    add("plans", green_site_id=site, project="补植", cycle="季", hours=5, team_id=actors["team"])
    material = add("materials", name="【演示】树木支撑带", unit="件", stock=25, unit_price="12.50")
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
                  ended_at=ended, content="【演示】修剪遮挡步道的低垂枝条，记录现场作业。", hours="1.50",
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
    for stage, age, area in (("监测审核", 1, 124), ("方案审核", 3, 46), ("执行防治", 2, 68), ("效果复核", 12, 81)):
        monitored_at = now - timedelta(days=age)
        pending = stage == "监测审核"
        monitoring = add("monitoring", green_site_id=site, plant_id=actors["plant"], pest_id=actors["pest"],
                         area=area, severity="中", monitored_at=monitored_at, user_id=pest_user,
                         status="待审核" if pending else "已审核", image=f"/api/photos/{monitoring_photo}" if pending else None)
        journal("人工", "植保监测", monitoring, "植保监测", {"发生面积（平方米）": area, "危害程度": "中"},
                "待核验" if pending else "已核验", "课程演示 · " + stage,
                subject=("monitoring", monitoring), observed=monitored_at)
        if pending:
            journal("AI识别", "课程演示·DeepSeek", "photo-review-v1", "植保照片识别",
                    {"类别": "无法判断", "可见现象": "示例配图为公园全景，缺少叶片近照。", "模型自报置信度": None},
                    "待核验", "模拟识别结果，用于核验流程。", subject=("monitoring", monitoring))
            continue
        approved = stage != "方案审核"
        treatment_plan = add("treatment_plans", monitoring_id=monitoring, title=f"【演示】槐蚜防治 · {stage}", method="物理",
                             details="现场复核后清理受害枝叶，记录前后变化。", scheduled_at=monitored_at + timedelta(days=1),
                             actor_id=pest_user, status="已批准" if approved else "待审核", created_at=monitored_at,
                             reviewer_id=actors["manager"] if approved else None, reviewed_at=monitored_at if approved else None)
        if stage == "效果复核":
            add("treatments", monitoring_id=monitoring, method="物理", treated_at=monitored_at + timedelta(days=2),
                organization_id=org, plan_id=treatment_plan)

    facility_user = actors["facility_user"]
    watering_station = add("facilities", green_site_id=site, code="SS-DEMO-001", type="滴灌", coverage=450,
                           launched_date=now.date() - timedelta(days=100))
    repair_station = add("facilities", green_site_id=site, code="SS-DEMO-002", type="喷灌", coverage=300,
                         launched_date=now.date() - timedelta(days=120))
    add("inspections", facility_id=repair_station, inspector_id=facility_user, inspected_at=now - timedelta(hours=2),
        problem="【演示】末端喷头堵塞，需更换滤网。", handling="转维修")
    add("inspections", facility_id=watering_station, inspector_id=facility_user, inspected_at=now - timedelta(hours=3),
        problem="【演示】过滤网积沙，已清洗。", handling="现场处理", completed_at=now - timedelta(hours=3))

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
                    "土壤含水率", {"含水率（%）": moisture, "预报降雨（毫米）": rain}, "已核验", "课程演示 · 模拟气象模型估值。",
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
                    ended_at=confirmed + timedelta(minutes=35), method="【演示】分区滴灌", volume="1.20", source="再生水",
                    user_id=facility_user, advice_id=cur.fetchone()["id"])

    for metric, unit, value in (("air_temperature", "°C", 22.5), ("rainfall", "mm", 2),
                                ("water_flow", "m³/h", 3.2), ("air_humidity", "%", 105)):
        kind, normalized, status, note = telemetry(value, unit, metric)
        journal("设备", "课程演示·遥测", "telemetry-" + metric, kind,
                {"指标": metric, "读数": normalized, "单位": unit, "设施编号": "SS-DEMO-001"},
                status, "模拟设备上报。" + note, subject=("facilities", watering_station))

    target = add("adoption_targets", object_type="绿地", green_site_id=site)
    public_user = actors["public_user"]
    add("applications", user_id=public_user, applicant_type="个人", applicant_name="【演示】待审核认养人",
        contact="课程演示", adoption_target_id=target, applied_at=now - timedelta(hours=2), years=2, amount=260)
    add("applications", user_id=actors["public_other"], applicant_type="个人", applicant_name="【演示】待签约认养人",
        contact="课程演示", adoption_target_id=target, applied_at=now - timedelta(days=2), years=1,
        amount=0, status="通过", reviewer_id=actors["manager"])
    application = add("applications", user_id=public_user, applicant_type="单位", applicant_name="【演示】志愿养护小组",
                      contact="课程演示", adoption_target_id=target, years=3, amount=400,
                      applied_at=now - timedelta(days=555), status="通过", reviewer_id=actors["manager"])
    agreement = add("agreements", application_id=application, signed_at=now - timedelta(days=540), amount=400,
                    cycle="季", status="已公示", published_at=now - timedelta(days=538))
    add("fulfillments", agreement_id=agreement, period=1, fulfilled_at=now - timedelta(days=460),
        method="志愿服务", content="【演示】志愿小组完成第一期树池清理。", reviewer_id=actors["manager"])
    order_ref = token_hex(16)
    payment = add("adoption_payments", agreement_id=agreement, order_ref=order_ref, amount_minor=40000,
                  status="已支付", checkout_mode="测试", checkout_session=f"cs_test_demo_{order_ref}",
                  payment_intent=f"pi_demo_{order_ref}", paid_at=now - timedelta(days=537), created_at=now - timedelta(days=540))
    journal("支付平台", "课程演示·Stripe", "test-payment-v1", "认养支付", {"金额（分）": 40000, "币种": "cny", "模式": "测试"},
            "已核验", "本地模拟支付回执，无真实交易。", subject=("adoption_payments", payment), observed=now - timedelta(days=537))

    feedback = add("feedback", user_id=public_user, name="【演示】社区居民", contact="课程演示", type="设施损坏",
                   location="教学绿地南入口", green_site_id=site, description="【演示】入口座椅有松动，待受理与现场核实。", **coords)
    journal("人工", "公众反馈", feedback, "公众反馈", {"类型": "设施损坏", "绿地": SITE_NAME},
            "待核验", "课程演示 · 待受理", subject=("feedback", feedback))
    journal("城管平台", "课程演示·城管", "ticket-review-v1", "城管转办",
            {"site_id": site, "green_site_code": SITE_CODE, "type": "环境卫生", "location": "北侧步道",
             "description": "【演示】巡查发现落叶遮挡盲道。"}, "待核验", "模拟城管来件，核验后可转入公众反馈。")

    add("audit_log", user_id=admin["id"], entity="green_sites", row_id=site, operation=IMPORT_ACTION,
        changes=document({"code": SITE_CODE, "sample": "course-v1"}))
    cur.execute("CALL refresh_notices()")
    return True
