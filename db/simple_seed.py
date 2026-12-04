"""Create a small set of connected practice records in the separate local instance."""
from datetime import datetime, timedelta
import json
import os
import subprocess
import sys

from pymysql.err import OperationalError

from .core import BASE_RUNTIME, SIMPLE_DATA, connect, hash_password, transaction
from .seed import DEFAULT_ACCOUNTS, PASSWORD, seed_example_photos

ORGANIZATION_COLUMNS = "id parent_id name district level"
TEAM_COLUMNS = "id organization_id name"
USER_COLUMNS = "id username password_hash name role organization_id team_id is_active failures locked_until"


def existing_accounts():
    if not (BASE_RUNTIME / "schema-ready-v2").is_file():
        return None
    try:
        source = connect(runtime=BASE_RUNTIME)
    except OperationalError as error:
        if error.args[0] != 2003:
            raise
        env = {**os.environ, "GARDEN_SIMPLE_DATA": "0"}
        subprocess.run([sys.executable, "-m", "db.start", "--engine-only"], env=env, check=True)
        source = connect(runtime=BASE_RUNTIME)
    with source, source.cursor() as cursor:
        cursor.execute("SELECT " + USER_COLUMNS.replace(" ", ",") + " FROM users ORDER BY id")
        users = cursor.fetchall()
        cursor.execute("""SELECT DISTINCT t.id,t.organization_id,t.name
                          FROM teams t JOIN users u ON u.team_id=t.id ORDER BY t.id""")
        teams = cursor.fetchall()
        cursor.execute("""WITH RECURSIVE hierarchy AS (
                          SELECT o.*,0 AS depth FROM organizations o WHERE parent_id IS NULL
                          UNION ALL SELECT o.*,h.depth+1 FROM organizations o JOIN hierarchy h ON o.parent_id=h.id
                          ) SELECT id,parent_id,name,district,level FROM hierarchy ORDER BY depth,id""")
        organizations = cursor.fetchall()
    chain = {org["id"]: org["parent_id"] for org in organizations}
    required = set()
    for row in (*users, *teams):
        org_id = row["organization_id"]
        while org_id is not None and org_id not in required:
            required.add(org_id)
            org_id = chain[org_id]
    return [org for org in organizations if org["id"] in required], teams, users


def default_accounts():
    organizations = [
        (1,None,"青荫市园林管理中心","全市","市"),
        (2,1,"云台区公园绿地管理处","云台区","区"),
        (3,1,"鹭溪区公园绿地管理处","鹭溪区","区"),
        (4,2,"清溪公园养护站","云台区","养护单位"),
        (10,3,"白露苗圃养护站","鹭溪区","养护单位"),
    ]
    teams = [(1,4,"清溪公园养护班组"), (7,10,"白露苗圃养护班组")]
    users = [(i,username,hash_password(PASSWORD),name,role,org,team,1,0,None)
             for i,(username,name,role,org,team) in enumerate(DEFAULT_ACCOUNTS,1)]
    return tuple([dict(zip(columns.split(), row)) for row in rows]
                 for columns,rows in ((ORGANIZATION_COLUMNS,organizations), (TEAM_COLUMNS,teams), (USER_COLUMNS,users)))


def seed():
    if not SIMPLE_DATA:
        raise RuntimeError("简版样例须通过启动参数 --simple-data 初始化。")
    with transaction() as connection, connection.cursor() as cur:
        cur.execute("SELECT 1 FROM users LIMIT 1")
        if cur.fetchone():
            return
        snapshot = existing_accounts()
        organizations, teams, users = snapshot if snapshot is not None else default_accounts()

        def add(table, columns, *rows):
            fields = columns.split()
            if rows:
                cur.executemany(f"INSERT INTO {table} ({','.join(fields)}) VALUES ({','.join(['%s'] * len(fields))})", rows)

        for table,columns,rows in (
            ("organizations",ORGANIZATION_COLUMNS,organizations), ("teams",TEAM_COLUMNS,teams), ("users",USER_COLUMNS,users),
        ):
            add(table,columns,*(tuple(row[c] for c in columns.split()) for row in rows))

        orgs = {org["id"]:org for org in organizations}
        primary = next((team for team in teams if team["id"]==1), teams[0] if teams else None)
        if primary is None:
            raise RuntimeError("现有账号至少需要关联一个养护班组，才能初始化简版工单。")
        secondary = next((team for team in teams if team["organization_id"]!=primary["organization_id"]), primary)
        main_org, other_org = primary["organization_id"], secondary["organization_id"]
        active = [user for user in users if user["is_active"]]
        fallback = next((user for user in active if user["role"]=="admin"), active[0] if active else users[0])

        def actor(role, organization=None, team=None):
            scope = set()
            while organization is not None:
                scope.add(organization)
                organization = orgs[organization]["parent_id"]
            account = next((u for u in active if u["role"]==role and (not scope or u["organization_id"] in scope)
                            and (team is None or u["team_id"]==team)),fallback)
            return account["id"]

        manager = actor("manager",main_org)
        crew = actor("crew",main_org,primary["id"])
        pest = actor("pest",main_org)
        facility = actor("facility",main_org)
        other_facility = actor("facility",other_org)
        public = next((u for u in active if u["role"]=="public"),fallback)
        name = public["name"]
        contact = "000-0000-0000"
        now = datetime.now().replace(microsecond=0)
        today = now.date()
        yesterday = now - timedelta(days=1)
        long_ago = now - timedelta(days=235)

        add("plants","name latin_name category",("国槐","Styphnolobium japonicum","乔木"),("银杏","Ginkgo biloba","乔木"))
        add("materials","name unit stock unit_price",("支撑杆","根",20,10),("树皮覆盖料","千克",50,4))
        add("pesticides","name unit stock unit_price",("矿物油","千克",10,40))
        add("pests","name latin_name host_plant_id pattern hazard season",
            ("槐蚜","Aphis craccivora",1,"检查新梢和叶背是否有蚜虫。","中","春"))
        add("green_sites","code name type area district grade longitude latitude built_year organization_id",
            ("GD-S-01","清溪公园","公园绿地",3000,orgs[main_org]["district"],"一级",116.235,39.858,today.year,main_org),
            ("GD-S-02","白露苗圃","生产绿地",1200,orgs[other_org]["district"],"二级",116.325,39.906,today.year,other_org))
        add("plantings","green_site_id plant_id quantity area planted_date growth",
            (1,1,12,180,today-timedelta(days=60),"壮龄"),(2,2,8,100,today-timedelta(days=30),"幼苗"))
        add("ancient_trees","code plant_id age protection health green_site_id location organization_id designation_date longitude latitude",
            ("GS-S-01",1,180,"二级","一般",1,"清溪公园东门",main_org,today,116.236,39.858),
            ("GS-S-02",2,130,"三级","良好",None,"白露苗圃西门外",other_org,today,116.324,39.906))
        add("site_changes","green_site_id actor_id proposed",(1,manager,json.dumps({"area":3200})))
        add("restorations","ancient_tree_id actor_id plan",(1,manager,"疏松树池土壤，补铺树皮，记录新梢长势。"))

        add("plans","green_site_id project cycle hours team_id status",
            (1,"修剪","月",2,primary["id"],"有效"),(1,"保洁","周",1,primary["id"],"待审核"))
        add("work_orders","plan_id green_site_id team_id project due_at created_at",
            (1,1,primary["id"],"修剪",now+timedelta(days=7),now),
            (None,1,primary["id"],"补植",yesterday+timedelta(hours=4),yesterday-timedelta(hours=4)))
        cur.execute("UPDATE work_orders SET status='已派单',dispatched_at=%s WHERE id=2",(yesterday-timedelta(hours=3),))
        cur.execute("UPDATE work_orders SET status='作业中' WHERE id=2")
        add("work_logs","work_order_id user_id started_at ended_at content hours weather",
            (2,crew,yesterday-timedelta(hours=2),yesterday,"补植一处花坛，固定两根支撑杆。",2,"晴"))
        add("material_usage","work_log_id material_id quantity unit unit_price",(1,1,2,"根",10))
        seed_example_photos(cur)
        cur.execute("UPDATE work_orders SET status='已完工',completed_at=%s WHERE id=2",(yesterday,))

        monitored = now-timedelta(days=10)
        treated = now-timedelta(days=8)
        add("monitoring","green_site_id plant_id pest_id area affected_trees severity monitored_at user_id status",
            (1,1,1,100,6,"中",now,pest,"待审核"),
            (1,1,1,40,4,"轻",monitored,pest,"已审核"))
        add("treatment_plans","monitoring_id title method details scheduled_at status actor_id reviewer_id reviewed_at created_at",
            (2,"东门国槐防治","化学","对已确认的受害区域进行处理并复查长势。",treated,"已批准",pest,manager,monitored,monitored))
        add("treatments","monitoring_id method pesticide_id amount dilution treated_at organization_id safety_days plan_id",
            (2,"化学",1,"0.5","1:1000",treated,main_org,7,1))
        add("rules","organization_id kind threshold effective_date",
            (main_org,"发病面积",100,today-timedelta(days=30)),(main_org,"墒情下限",30,today-timedelta(days=30)))

        add("facilities","green_site_id code type coverage launched_date",
            (1,"SS-S-01","喷灌",400,today-timedelta(days=60)),(2,"SS-S-02","滴灌",200,today-timedelta(days=60)))
        add("moisture_readings","facility_id moisture forecast_rain measured_at source",
            (1,26,0,now-timedelta(days=2),"人工"),(1,24,0,now-timedelta(hours=1),"设备"))
        cur.execute("UPDATE irrigation_advice SET status='已确认',reviewer_id=%s,confirmed_at=%s WHERE moisture_reading_id=1",
                    (facility,yesterday-timedelta(hours=2)))
        add("irrigation","facility_id started_at ended_at method volume source user_id advice_id",
            (1,yesterday-timedelta(hours=1),yesterday,"喷灌",1.1,"再生水",facility,1))
        add("inspections","facility_id inspected_at inspector_id problem handling",
            (2,yesterday,other_facility,"滴灌接头漏水","转维修"))

        add("adoption_targets","object_type green_site_id ancient_tree_id",("绿地",1,None),("古树名木",None,1))
        add("applications","user_id applicant_type applicant_name contact adoption_target_id years amount applied_at status reviewer_id",
            (public["id"],"个人",name,contact,1,1,0,long_ago-timedelta(days=1),"通过",manager),
            (public["id"],"个人",name,contact,2,1,0,now,"待审核",None))
        add("agreements","application_id signed_at amount cycle status published_at",(1,long_ago,0,"季","已公示",long_ago))
        add("fulfillments","agreement_id period fulfilled_at method content reviewer_id",
            (1,1,now-timedelta(days=135),"志愿服务","完成树池清理。",manager))
        add("feedback","user_id name contact type location longitude latitude green_site_id description",
            (public["id"],name,contact,"环境卫生","东门步道",116.236,39.858,1,"步道旁落叶较多，建议安排清理。"))
        cur.execute("CALL refresh_notices()")
