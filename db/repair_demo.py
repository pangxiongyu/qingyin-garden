"""Add missing acceptance fixtures to the existing Qingyin demonstration database."""
from .core import transaction
from .demo_samples import SITE_CODE, add_demo_samples
from .seed import ensure_pest_area_boundary

MIN_RECORDS = 10
REPAIR_DETAILS = "复巡确认危害范围，清理受害枝叶并记录复核情况。"


def repair_demo(cursor):
    cursor.execute("SELECT id FROM users WHERE username='admin' AND role='admin' FOR UPDATE")
    admin = cursor.fetchone()
    if not admin:
        raise RuntimeError("缺少青荫初始化管理员账号。")
    admin_id = admin["id"]

    cursor.execute("SELECT COUNT(*) AS n FROM treatment_plans")
    plans_needed = max(0, MIN_RECORDS - cursor.fetchone()["n"])
    if plans_needed:
        cursor.execute("""SELECT m.id,g.name,GREATEST(NOW()+INTERVAL 1 DAY,m.monitored_at) AS scheduled_at
                          FROM monitoring m
                          JOIN green_sites g ON g.id=m.green_site_id
                          JOIN pests p ON p.id=m.pest_id AND p.host_plant_id=m.plant_id
                          WHERE m.id BETWEEN 1 AND 12 AND m.status='已审核'
                            AND g.code=CONCAT('GD-',LPAD(m.id,3,'0'))
                            AND NOT EXISTS (SELECT 1 FROM treatment_plans t WHERE t.monitoring_id=m.id)
                          ORDER BY m.id LIMIT %s FOR UPDATE""", (plans_needed,))
        candidates = cursor.fetchall()
        if len(candidates) != plans_needed:
            raise RuntimeError("已审核的初始监测档案数量不足。")
        cursor.executemany("""INSERT INTO treatment_plans
                              (monitoring_id,title,method,details,scheduled_at,actor_id)
                              VALUES(%s,%s,'物理',%s,%s,%s)""",
                           [(row["id"], row["name"]+"复巡防治方案", REPAIR_DETAILS,
                             row["scheduled_at"], admin_id) for row in candidates])

    cursor.execute("SELECT COUNT(*) AS n FROM notice_reads")
    reads_needed = max(0, MIN_RECORDS - cursor.fetchone()["n"])
    if reads_needed:
        cursor.execute("""SELECT n.id FROM notices n
                          JOIN monitoring m ON n.kind='植保预警' AND n.source_id=m.id
                          JOIN green_sites g ON g.id=m.green_site_id
                          WHERE m.id BETWEEN 1 AND 24 AND n.stage=0
                            AND g.code=CONCAT('GD-',LPAD(MOD(m.id-1,12)+1,3,'0'))
                            AND NOT EXISTS (SELECT 1 FROM notice_reads r
                                            WHERE r.user_id=%s AND r.notice_id=n.id)
                          ORDER BY n.id LIMIT %s""", (admin_id, reads_needed))
        notices = cursor.fetchall()
        if len(notices) != reads_needed:
            raise RuntimeError("可用于补齐已读记录的历史演示预警数量不足。")
        cursor.executemany("""INSERT INTO notice_reads(user_id,notice_id) VALUES(%s,%s)
                              ON DUPLICATE KEY UPDATE read_at=notice_reads.read_at""",
                           [(admin_id, row["id"]) for row in notices])
        reads_needed = cursor.rowcount

    record_id, inserted = ensure_pest_area_boundary(cursor)
    return plans_needed, reads_needed, record_id, inserted


def main():
    with transaction() as connection, connection.cursor() as cursor:
        plans, reads, record_id, inserted = repair_demo(cursor)
        added_suite = add_demo_samples(cursor)
        cursor.execute("""UPDATE treatment_plans p JOIN monitoring m ON m.id=p.monitoring_id
                          JOIN green_sites g ON g.id=m.green_site_id JOIN users a ON a.id=p.actor_id
                          SET p.title=CONCAT(g.name,'复巡防治方案')
                          WHERE a.username='admin' AND m.id BETWEEN 1 AND 12 AND p.method='物理'
                            AND p.details=%s AND g.code=CONCAT('GD-',LPAD(m.id,3,'0'))
                            AND p.title=CONCAT(g.name,'复巡防治方案（验收演示）')""", (REPAIR_DETAILS,))
        cursor.execute("""UPDATE ingestion_events
                          SET payload=JSON_SET(payload,'$.description','模拟步道指示牌需要现场核查。')
                          WHERE source='城管平台' AND provider='demo-city' AND external_id LIKE 'demo-%'
                            AND JSON_UNQUOTE(JSON_EXTRACT(payload,'$.description'))='演示来件。模拟步道指示牌需要现场核查。'""")
    action = "新增" if inserted else "已有"
    print(f"补录防治方案 {plans} 条、通知已读 {reads} 条，{action} 100 平方米监测样本 #{record_id}。")
    print(f"{SITE_CODE} 课程流程样例{'已导入' if added_suite else '已存在'}。")


if __name__ == "__main__":
    main()
