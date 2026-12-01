"""Initialize a self-consistent demonstration dataset in a fresh schema."""
from datetime import datetime, timedelta
import secrets
from .core import ROOT, hash_password, transaction
from .demo_samples import add_demo_samples

SITES = ["清溪公园","槐荫游园","星河滨水绿道","望松防护林","鸣泉社区绿地","栖鸟湿地","白露苗圃","杏林街心公园","金秋生态廊道","玉兰广场","青石河岸","新叶口袋公园"]
PLANTS = ["国槐","银杏","油松","白皮松","紫薇","海棠","白蜡","元宝枫","玉兰","榆树","丁香","萱草"]
LATIN = ["Styphnolobium japonicum","Ginkgo biloba","Pinus tabuliformis","Pinus bungeana","Lagerstroemia indica","Malus spectabilis","Fraxinus chinensis","Acer truncatum","Magnolia denudata","Ulmus pumila","Syringa oblata","Hemerocallis fulva"]
PESTS = ["槐蚜","叶斑病","松毛虫","松梢螟","白粉病","海棠锈病","白蜡梢距甲","枫叶斑病","玉兰炭疽病","榆紫叶甲","丁香黑斑病","萱草锈病"]
PEST_LATIN = ["Aphis craccivora","Alternaria alternata","Dendrolimus tabulaeformis","Dioryctria rubella","Erysiphe lagerstroemiae","Gymnosporangium yamadae","Argopistes tsekooni","Phyllosticta spp.","Colletotrichum spp.","Ambrostoma quadriimpressum","Alternaria spp.","Puccinia hemerocallidis"]
JOBS = ["修剪","除草","施肥","补植","保洁","防寒"]
SEASONS = ["春","夏","秋","冬"]
PASSWORD = "Garden2026!"

def ensure_pest_area_boundary(cursor):
    """Keep one demonstration observation whose area alone triggers an alert."""
    cursor.execute("""SELECT g.id AS site_id,p.id AS pest_id,p.host_plant_id AS plant_id,u.id AS user_id,
                             rule_value(g.organization_id,'发病面积',100) AS threshold
                      FROM green_sites g JOIN users u ON u.username='pest' AND u.role='pest'
                      JOIN pests p ON p.name='槐蚜'
                      JOIN plantings s ON s.green_site_id=g.id AND s.plant_id=p.host_plant_id
                      WHERE g.code='GD-001' AND g.name='清溪公园'""")
    source = cursor.fetchone()
    if not source or source["threshold"] != 100:
        raise RuntimeError("缺少清溪公园的验收演示档案，或发生面积阈值已调整。")
    keys = (source["site_id"], source["plant_id"], source["pest_id"])
    cursor.execute("""SELECT m.id FROM monitoring m
                      JOIN notices n ON n.kind='植保预警' AND n.source_id=m.id AND n.stage=0
                      WHERE m.green_site_id=%s AND m.plant_id=%s AND m.pest_id=%s
                        AND m.area=100 AND m.severity='中' AND m.affected_trees IS NULL
                      ORDER BY m.id LIMIT 1""", keys)
    existing = cursor.fetchone()
    if existing:
        return existing["id"], False

    cursor.execute("""INSERT INTO monitoring(green_site_id,plant_id,pest_id,area,severity,monitored_at,user_id)
                      VALUES(%s,%s,%s,100,'中',NOW(),%s)""", (*keys, source["user_id"]))
    record_id = cursor.lastrowid
    cursor.execute("SELECT id FROM notices WHERE kind='植保预警' AND source_id=%s AND stage=0", (record_id,))
    if not cursor.fetchone():
        raise RuntimeError("100 平方米的验收样本未触发预警。请核对植保触发器。")
    return record_id, True


def seed_example_photos(cursor):
    """Attach the bundled demonstration illustration to the first twelve demo work logs."""
    illustration = (ROOT/"web"/"assets"/"park.webp").read_bytes()
    cursor.execute("SELECT id,user_id FROM work_logs WHERE id<=12 AND photo IS NULL ORDER BY id")
    for row in cursor.fetchall():
        token = secrets.token_hex(16)
        cursor.execute("INSERT INTO photos(id,user_id,mime,content) VALUES(%s,%s,'image/webp',%s)",
                       (token,row["user_id"],illustration))
        cursor.execute("UPDATE work_logs SET photo=%s WHERE id=%s",("/api/photos/"+token,row["id"]))

def seed():
    with transaction() as connection, connection.cursor() as cur:
        cur.execute("SELECT COUNT(*) AS n FROM users")
        if cur.fetchone()["n"]:
            return

        def add(table, columns, rows):
            cols = columns.split()
            cur.executemany(
                f"INSERT INTO {table} ({','.join(cols)}) VALUES ({','.join(['%s'] * len(cols))})", rows
            )

        now = datetime.now().replace(microsecond=0)
        date = now.date()
        ids = range(1, 13)
        add("organizations", "id parent_id name district level", [
            (1,None,"青荫市园林管理中心","全市","市"),(2,1,"云台区公园绿地管理处","云台区","区"),(3,1,"鹭溪区公园绿地管理处","鹭溪区","区"),
            *[(i+3,2 if i<=6 else 3,SITES[i-1]+"养护站","云台区" if i<=6 else "鹭溪区","养护单位") for i in ids],
        ])
        add("teams","id organization_id name", [(i,i+3,SITES[i-1]+"养护班组") for i in ids])
        accounts = [
            ("admin","沈宁","admin",1,None),("resource","陆清","resource",2,None),("crew","周松","crew",4,1),
            ("pest","方棠","pest",2,None),("facility","许澜","facility",2,None),("manager","苏岩","manager",2,None),
            ("public","唐禾","public",None,None),("public2","冯叶","public",None,None),("resource2","姚川","resource",3,None),
            ("crew2","顾山","crew",10,7),("manager2","程枝","manager",3,None),("facility2","段汀","facility",3,None),
        ]
        add("users","id username password_hash name role organization_id team_id",[
            (i,name,hash_password(PASSWORD),display,role,org,team) for i,(name,display,role,org,team) in enumerate(accounts,1)
        ])
        add("plants","id name latin_name category",[(i,PLANTS[i-1],LATIN[i-1],"乔木" if i<=10 else "花卉") for i in ids])
        supplies=["支撑杆","园林营养土","缓释肥","椰丝毯","覆盖树皮","树干保护带","种植基质","草籽","滴灌管","保水剂","捆扎带","修剪锯片"]
        drugs=["矿物油","苦参碱","除虫脲","苏云金杆菌","硫磺","石硫合剂","高效氯氟氰菊酯","吡虫啉","代森锰锌","枯草芽孢杆菌","印楝素","三唑酮"]
        add("materials","id name unit stock unit_price",[(i,supplies[i-1],"件",250+i*10,5+i*2) for i in ids])
        add("pesticides","id name unit stock unit_price",[(i,drugs[i-1],"千克",65+i,18+i*3) for i in ids])
        add("green_sites","id code name type area district grade longitude latitude built_year organization_id boundary",[
            (i,f"GD-{i:03}",SITES[i-1],["公园绿地","防护绿地","附属绿地","生产绿地"][(i-1)%4],
             2800+i*580,"云台区" if i<=6 else "鹭溪区",["特级","一级","二级"][i%3],116.22+i*.015,39.85+i*.008,2000+i,i+3,None) for i in ids])
        add("site_changes","green_site_id actor_id proposed",[(i,2 if i<=6 else 9,'{"grade":"一级"}') for i in ids])
        add("ancient_trees","id code plant_id age protection health green_site_id location organization_id designation_date longitude latitude",[
            (i,f"GS-{i:03}",(i-1)%10+1,90+i*24,["一级","二级","三级","名木"][i%4],
             ["良好","一般","衰弱","濒危"][i%4],None if i%3==0 else i,
             SITES[i-1]+("北侧街角" if i%3==0 else "东门步道"),i+3,date.replace(day=1),116.22+i*.015,39.85+i*.008) for i in ids])
        add("restorations","ancient_tree_id plan actor_id",[(i,"评估根系通气与土壤板结，分区增设透气孔。",2 if i<=6 else 9) for i in ids])
        for i in (1,2,7,8):
            cur.execute("UPDATE restorations SET status='已批准',reviewer_id=1 WHERE id=%s",(i,))
            cur.execute("UPDATE restorations SET status='已实施',result_health='良好',implementation='完成根区松土并补充覆盖层',completed_at=%s WHERE id=%s",(now,i))
        add("plantings","green_site_id plant_id quantity area planted_date growth",[(i,j,20+i+j,105+j*4,date-timedelta(days=365+j*36),["幼苗","壮龄","衰老"][j%3]) for i in ids for j in (i,(i%12)+1)])
        add("plans","id green_site_id project cycle hours team_id status",[(i,i,JOBS[(i-1)%6],["周","月","季"][i%3],4+i,i,"有效" if i!=12 else "待审核") for i in ids])
        add("work_orders","id plan_id green_site_id team_id project due_at created_at",[
            (i,None if ((i-1)%12+1)==12 else (i-1)%12+1,(i-1)%12+1,(i-1)%12+1,JOBS[(i-1)%6],
             now+timedelta(days=(i-1)%7-2),now-timedelta(days=9)) for i in range(1,37)])
        for i in range(1,25):
            cur.execute("UPDATE work_orders SET status='已派单',dispatched_at=%s WHERE id=%s",(now-timedelta(days=8),i))
            if i<=20:
                cur.execute("UPDATE work_orders SET status='作业中' WHERE id=%s",(i,))
        add("work_logs","id work_order_id user_id started_at ended_at content hours weather",[
            (i,i,3 if i<=6 else 10,now-timedelta(days=7,hours=3),now-timedelta(days=7),JOBS[(i-1)%6]+"与现场清理，收集过程记录。",2.5,"晴") for i in range(1,21)])
        seed_example_photos(cur)
        add("material_usage","work_log_id material_id quantity unit unit_price",[(i,(i-1)%12+1,2+i%4,"件",0) for i in range(1,21)])
        for i in range(1,17):
            cur.execute("UPDATE work_orders SET status='已完工',completed_at=%s WHERE id=%s",(now-timedelta(days=6),i))
            if i<=10:
                cur.execute("UPDATE work_orders SET status='已验收',inspector_id=1,inspected_at=%s,result='作业范围与现场验收记录一致' WHERE id=%s",(now-timedelta(days=5),i))
        add("pests","id name latin_name host_plant_id pattern hazard season",[(i,PESTS[i-1],PEST_LATIN[i-1],i,"巡查叶面、枝梢，温湿度变化时加密观测。",["轻","中","重"][i%3],SEASONS[i%4]) for i in ids])
        add("monitoring","id green_site_id plant_id pest_id area affected_trees severity monitored_at user_id status",[
            (i,(i-1)%12+1,(i-1)%12+1,(i-1)%12+1,30+i*6 if i%4 else None,8+i,["轻","中","重"][i%3],
             now-timedelta(days=24 if i<=12 else i%5),4,"已审核" if i<=12 else "待审核") for i in range(1,25)])
        add("treatment_plans","id monitoring_id title method details scheduled_at status actor_id reviewer_id reviewed_at",[
            (i,i,"绿地植保防治方案", "化学" if i%2 else "物理","按监测范围实施防治并安排效果复核。",
             now-timedelta(days=12),"已批准",4,1,now-timedelta(days=18)) for i in ids])
        add("treatments","id monitoring_id method pesticide_id amount dilution treated_at organization_id safety_days effect reviewed_at reviewer_id plan_id",[
            (i,i,"化学" if i%2 else "物理",i if i%2 else None,1.25 if i%2 else None,"1:1000" if i%2 else None,
             now-timedelta(days=12),i+3,7 if i%2 else None,"有效" if i<=8 else None,now-timedelta(days=3) if i<=8 else None,
             4 if i<=8 else None,i if i<=10 else None) for i in ids])
        add("facilities","id green_site_id code type coverage launched_date",[(i,i,f"SS-{i:03}",["可调喷灌","滴灌","取水点","蓄水池","泵站"][i%5].replace("可调",""),250+i*65,date-timedelta(days=450)) for i in ids])
        add("irrigation","facility_id started_at ended_at method volume source user_id",[
            (i,now-timedelta(days=j+1,hours=2),now-timedelta(days=j+1),"分区定时灌溉",3+i*.75+j,["自来水","再生水","雨水"][(i+j)%3],5) for j in range(4) for i in ids])
        add("inspections","facility_id inspected_at inspector_id problem handling cost completed_at",[
            (i,now-timedelta(days=5),5,"末端压力不足","转维修",None if i%3==0 else 140,
             None if i%3==0 else now-timedelta(days=3)) for i in ids])
        add("moisture_readings","facility_id moisture forecast_rain measured_at source",[(i,18+i*2, i%6, now-timedelta(hours=4),"设备") for i in ids])
        add("adoption_targets","id object_type green_site_id ancient_tree_id facility_id",
            [(i,"绿地",i,None,None) for i in ids]+[(i+12,"古树名木",None,i,None) for i in ids]+[(i+24,"设施",None,None,i) for i in ids])
        add("applications","id user_id applicant_type applicant_name contact adoption_target_id years amount applied_at status reviewer_id",[
            (i,7 if i%2 else 8,"单位" if i%2 else "个人",SITES[(i-1)%12]+"志愿小组" if i%2 else "市民认养人",f"1880000{i:04}",i,
             2+i%3,1000+i*120,now-timedelta(days=150+i),"通过" if i<=12 else "待审核",1 if i<=12 else None) for i in range(1,19)])
        add("agreements","id application_id signed_at amount cycle status published_at",[(i,i,now-timedelta(days=125),1000+i*120,"季","已公示" if i<=8 else "未公示",now-timedelta(days=120) if i<=8 else None) for i in ids])
        add("fulfillments","agreement_id period fulfilled_at method content reviewer_id",[(i,1,now-timedelta(days=25),"志愿服务","完成落叶清理与树池覆盖物补充",1) for i in ids])
        add("feedback","id user_id name contact type location longitude latitude green_site_id description",[
            (i,7 if i%2 else 8,"社区居民",f"1770000{i:04}",["设施损坏","病虫害","环境卫生","其他"][i%4],"沿线步道入口",116.22+i*.015,39.85+i*.008,i,"巡查时发现设施或绿化状况需要核实。") for i in ids])
        for i in ids:
            cur.execute("UPDATE feedback SET status='处理中' WHERE id=%s",(i,))
        add("feedback_actions","feedback_id organization_id user_id content",[(i,i+3,6 if i<=6 else 11,"已派养护人员现场核查并记录。") for i in ids])
        for i in range(1,7):
            cur.execute("UPDATE feedback SET status='已办结',reply='已完成现场处理并复核。' WHERE id=%s",(i,))
        add("rules","organization_id kind threshold effective_date",[(i+3,kind,threshold,date-timedelta(days=30)) for i in ids for kind,threshold in (
            ("超期提醒",0),("发病面积",100),("受害株数",30),("重复施药",7),("墒情下限",30),("降雨暂停",5),("单位灌水",0.003))])
        add("audit_log","user_id entity row_id operation changes",[(1,"green_sites",i,"导入台账",'{"source":"seed"}') for i in ids])
        cur.execute("CALL refresh_notices()")
        cur.execute("INSERT INTO notice_reads(user_id,notice_id) SELECT 1,id FROM notices ORDER BY id LIMIT 10")
        ensure_pest_area_boundary(cur)
        add_demo_samples(cur)
