"""Read models for the workbench, operational charts and notifications."""
from datetime import datetime, timedelta
from flask import g

from catalog import MODULES, NOTICE_ORIGINS
from repository import Problem, execute, first, member, module, query, raw_record, rendered, scalar, source

PERIODS = (7, 30, 90)

# Predicates are authored locally and shared by the aggregate and its records.
ORDER_SCOPE = " AND t.status<>'已作废'"
CHARTS = {
    "workflow": ("工单履约漏斗", "work_orders", "due_at", "单", ORDER_SCOPE, "COUNT(*)", {
        "registered":("有效工单","TRUE"), "dispatched":("已派发","t.dispatched_at IS NOT NULL"),
        "field":("已开工","t.status IN ('作业中','已完工','已验收')"),
        "finished":("已完工","t.completed_at IS NOT NULL"), "accepted":("已验收","t.status='已验收'"),
    }),
    "projects": ("养护项目分布", "work_orders", "due_at", "单", ORDER_SCOPE, "COUNT(*)", {
        item:(item,f"t.project='{item}'") for item in ("修剪","除草","施肥","补植","保洁","防寒")
    }),
    "pest": ("病虫害危害程度", "monitoring", "monitored_at", "次", " AND t.status<>'驳回'", "COUNT(*)", {
        item:(item,f"t.severity='{item}'") for item in ("轻","中","重")
    }),
    "water": ("灌溉用水与水源", "irrigation", "started_at", "m³", "", "COALESCE(SUM(t.volume),0)", {
        item:(item,f"t.source='{item}'") for item in ("自来水","再生水","雨水")
    }),
    "feedback": ("公众反馈办理进度", "feedback", "created_at", "条", "", "COUNT(*)", {
        item:(item,f"t.status='{item}'") for item in ("待受理","处理中","已办结")
    }),
    "adoption": ("认养申请进度", "applications", "applied_at", "份", "", "COUNT(*)", {
        item:(item,f"t.status='{item}'") for item in ("待审核","通过","驳回")
    }),
}

def date_interval(days):
    if days not in PERIODS:
        raise Problem("请选择最近 7 天、30 天或 90 天。")
    end = datetime.combine(datetime.now().date() + timedelta(days=1), datetime.min.time())
    return end-timedelta(days=days), end

def chart_query(chart, days):
    _, key, time_field, _, base, _, _ = chart
    meta = module(key)
    select, values = source(key,meta)
    return select + base + f" AND t.{time_field}>=%s AND t.{time_field}<%s", [*values,*date_interval(days)]

def charts(days):
    start, end = date_interval(days)
    output = []
    for key, chart in CHARTS.items():
        title, origin, _, unit, _, aggregate, categories = chart
        if not member(MODULES[origin].roles):
            continue
        select, values = chart_query(chart,days)
        measure="t.volume" if key=="water" else "1"
        sums=", ".join(f"COALESCE(SUM(CASE WHEN {condition} THEN {measure} ELSE 0 END),0) AS n{i}"
                       for i,(_,condition) in enumerate(categories.values()))
        result=first(f"SELECT {aggregate} AS total, {sums} {select}",values)
        format_value=scalar if key=="water" else int
        bars=[{"id":category,"label":caption,"value":format_value(result[f"n{i}"])}
              for i,(category,(caption,_)) in enumerate(categories.items())]
        output.append({"id":key,"title":title,"module":origin,"unit":unit,"total":scalar(result["total"]),"bars":bars})
    return {"days":days,"from":start.date().isoformat(),"through":(end.date()-timedelta(days=1)).isoformat(),"charts":output}

def chart_records(chart_id, category, days, page):
    chart = CHARTS.get(chart_id)
    if not chart:
        raise Problem("图表不存在。",404)
    title, key, date_field, unit, _base, aggregate, categories = chart
    meta = module(key)
    if category not in categories:
        raise Problem("统计分类不存在。",404)
    caption, condition = categories[category]
    select, values = chart_query(chart,days)
    select += " AND ("+condition+")"
    totals = first(f"SELECT COUNT(*) AS n, {aggregate} AS amount {select}",values)
    size=12
    page = min(max(1,page),max(1,(totals["n"]+size-1)//size))
    rows = query(f"SELECT t.* {select} ORDER BY t.{date_field} DESC,t.id DESC LIMIT %s OFFSET %s",
                 [*values,size,(page-1)*size])
    fields={f.key:f.label for f in meta.fields}
    return {"label":title+" · "+caption,"value":scalar(totals["amount"]),"unit":unit,"module":key,
            "columns":[{"key":k,"label":fields[k]} for k in meta.summary],
            "rows":[rendered(meta,r,True) for r in rows],"total":totals["n"],"page":page,"size":size}

HANDOVER = (
    ("work_orders","在办养护工单","t.status IN ('待派单','已派单','作业中','已完工')",
     "t.due_at ASC","green_site_id project due_at status"),
    ("restorations","待处理古树复壮","t.status IN ('待审核','已批准')",
     "t.created_at ASC","ancient_tree_id plan status"),
    ("monitoring","待审病虫害监测","t.status='待审核'",
     "FIELD(t.severity,'重','中','轻'),t.monitored_at ASC","green_site_id pest_id severity monitored_at"),
    ("treatment_plans","待审核或执行的防治方案","t.status IN ('待审核','已批准')",
     "t.scheduled_at ASC","title monitoring_id scheduled_at status"),
    ("treatments","防治效果待复核","t.effect IS NULL AND t.treated_at<=NOW()-INTERVAL 7 DAY",
     "t.treated_at ASC","monitoring_id method treated_at effect"),
    ("inspections","未闭环维修","t.handling='转维修' AND t.completed_at IS NULL",
     "t.inspected_at ASC","facility_id problem inspected_at handling"),
    ("irrigation_advice","待确认或执行的灌溉建议","t.status IN ('待确认','已确认')",
     "t.id DESC","moisture_reading_id volume status"),
    ("feedback","公众反馈待办理","t.status<>'已办结'",
     "t.created_at ASC","green_site_id type created_at status"),
)

def handover(preview=False):
    if member("public"):
        raise Problem("当前账号无权查看班次交接。",403)
    sections=[]
    for key,title,condition,ordering,fields in HANDOVER:
        meta=MODULES[key]
        if not member(meta.roles):
            continue
        select,values=source(key,meta)
        select+=" AND ("+condition+")"
        rows=query(f"SELECT t.* {select} ORDER BY {ordering},t.id LIMIT %s",[*values,3 if preview else 12])
        labels={f.key:f.label for f in meta.fields}
        sections.append({"id":key,"label":title,"columns":[{"key":f,"label":labels[f]} for f in fields.split()],
                         "rows":[rendered(meta,r) for r in rows],"total":first("SELECT COUNT(*) AS n "+select,values)["n"]})
    return {"generated_at":datetime.now().isoformat(timespec="minutes"),"sections":sections}

def unread_count():
    if not member(MODULES["notices"].roles):
        return 0
    select, values = source("notices",MODULES["notices"])
    return first(f"""SELECT COUNT(*) AS n {select}
       AND t.resolved_at IS NULL AND NOT EXISTS (SELECT 1 FROM notice_reads r WHERE r.notice_id=t.id AND r.user_id=%s)""",
       [*values,g.user["id"]])["n"]

def notifications(filter_name,page):
    meta=module("notices")
    select,values=source("notices",meta)
    if filter_name=="unread":
        select += " AND t.resolved_at IS NULL AND NOT EXISTS (SELECT 1 FROM notice_reads r WHERE r.notice_id=t.id AND r.user_id=%s)"
        values = [*values,g.user["id"]]
    size=12
    total=first(f"SELECT COUNT(*) AS n {select}",values)["n"]
    page=min(max(1,page),max(1,(total+size-1)//size))
    rows=query(f"""SELECT t.id,t.kind,t.title,t.source_id,t.created_at,t.resolved_at,
       (SELECT read_at FROM notice_reads r WHERE r.notice_id=t.id AND r.user_id=%s) AS read_at
       {select} ORDER BY t.id DESC LIMIT %s OFFSET %s""",[g.user["id"],*values,size,(page-1)*size])
    return {"rows":[{**{k:scalar(v) for k,v in r.items()},"module":NOTICE_ORIGINS[r["kind"]]} for r in rows],
            "unread":unread_count(),"total":total,"page":page,"size":size}

def read_notice(row_id):
    raw_record("notices",row_id)
    execute("""INSERT INTO notice_reads(user_id,notice_id) VALUES(%s,%s)
               ON DUPLICATE KEY UPDATE read_at=notice_reads.read_at""",(g.user["id"],row_id))
