"""Scoped datasets and drill-downs for operational visualizations."""
from datetime import date, timedelta

from catalog import HEALTH, MODULES, NOTICE_ORIGINS
from repository import Problem, first, member, module, query, rendered, scalar, source
from workbench import date_interval

SOURCES = ("人工", "设备", "气象接入", "城管平台", "支付平台", "AI识别")
FACILITY_STATES = ("正常", "故障", "停用")
HEALTH_STATES = tuple(HEALTH.split())
DISTRICT_FIELDS = {"green_sites": "t.district", "facilities": "g.district", "inspections": "g.district"}
REPAIRS = " AND t.handling='转维修' AND t.completed_at IS NULL"
GRID_SCALE = 50  # heatmap cell width is 0.02 degrees


def scoped(key, district):
    select, params = source(key, module(key))
    if district:
        if key in DISTRICT_FIELDS:
            select += f" AND {DISTRICT_FIELDS[key]}=%s"
        else:
            select += " AND t.organization_id IN (SELECT id FROM organizations WHERE district=%s)"
        params.append(district)
    return select, params


def in_period(key, district, field, interval):
    select, params = scoped(key, district)
    return select+f" AND t.{field}>=%s AND t.{field}<%s", [*params, *interval]


def capture_filter(select, params, channel):
    if channel:
        return select+" AND t.source=%s", [*params, channel]
    return select, params


def validate_filters(days, district, channel):
    if len(district) > 40 or (channel and channel not in SOURCES):
        raise Problem("请选择有效的辖区和数据来源。")
    return date_interval(days)


def geo_notices(district, interval):
    select, params = in_period("notices", district, "created_at", interval)
    return f"""(SELECT n.*, COALESCE(a.longitude,g.longitude) AS longitude, COALESCE(a.latitude,g.latitude) AS latitude
        FROM (SELECT t.* {select}) n
        LEFT JOIN work_orders w ON n.kind='工单超期' AND w.id=n.source_id
        LEFT JOIN monitoring m ON n.kind='植保预警' AND m.id=n.source_id
        LEFT JOIN agreements r ON n.kind='履约提醒' AND r.id=n.source_id
        LEFT JOIN applications p ON p.id=r.application_id
        LEFT JOIN adoption_targets o ON o.id=p.adoption_target_id
        LEFT JOIN ancient_trees a ON a.id=o.ancient_tree_id
        LEFT JOIN facilities f ON f.id=o.facility_id
        LEFT JOIN green_sites g ON g.id=COALESCE(w.green_site_id,m.green_site_id,o.green_site_id,a.green_site_id,f.green_site_id)) t""", params


def distribution(select, params, field, options):
    values = {r["label"]: r["value"] for r in query(f"SELECT {field} AS label,COUNT(*) AS value {select} GROUP BY {field}", params)}
    return [{"label": label, "value": values.get(label, 0)} for label in options]


def analysis(days, district, channel):
    interval = validate_filters(days, district, channel)
    start, end = interval
    sites, site_args = scoped("green_sites", district)
    all_sites, all_args = scoped("green_sites", "")
    output = {
        "from": start.date().isoformat(), "through": (end.date()-timedelta(days=1)).isoformat(),
        "districts": [r["district"] for r in query(f"SELECT DISTINCT t.district {all_sites} ORDER BY t.district", all_args)],
        "areas": query(f"SELECT t.id,t.name,t.area AS value {sites} ORDER BY t.area DESC,t.id LIMIT 10", site_args),
        "resource_map": query(f"""SELECT MIN(t.id) AS id,MIN(t.name) AS name,t.longitude,t.latitude,COUNT(*) AS value
                              {sites} GROUP BY t.longitude,t.latitude ORDER BY t.longitude,t.latitude""", site_args),
    }

    if member(MODULES["ingestion_events"].roles):
        select, params = capture_filter(*in_period("ingestion_events", district, "observed_at", interval), channel)
        daily = {r["day"]: r for r in query(f"""SELECT DATE(t.observed_at) AS day,COUNT(*) AS total,
                   SUM(t.status='异常') AS abnormal,SUM(t.status='已核验') AS verified
                   {select} GROUP BY DATE(t.observed_at)""", params)}
        output["sources"] = SOURCES
        output["intake"] = [
            {"date": day.isoformat(), **{field: int(daily.get(day, {}).get(field, 0)) for field in ("total", "abnormal", "verified")}}
            for day in (start.date()+timedelta(days=i) for i in range(days))
        ]

    notices, notice_args = in_period("notices", district, "created_at", interval)
    output["warnings"] = distribution(notices, notice_args, "t.kind", NOTICE_ORIGINS)
    output["open_notices"] = first(f"SELECT COUNT(*) AS n {notices} AND t.resolved_at IS NULL", notice_args)["n"]
    geo, geo_args = geo_notices(district, interval)
    cells = query(f"""SELECT FLOOR(t.longitude*{GRID_SCALE}) AS x,FLOOR(t.latitude*{GRID_SCALE}) AS y,COUNT(*) AS value
                  FROM {geo} WHERE t.longitude IS NOT NULL AND t.latitude IS NOT NULL
                  GROUP BY x,y ORDER BY value DESC,x,y""", geo_args)
    output["heat_map"] = [{"id": f"{int(r['x'])},{int(r['y'])}", "longitude": (float(r["x"])+0.5)/GRID_SCALE,
                           "latitude": (float(r["y"])+0.5)/GRID_SCALE, "value": r["value"]} for r in cells]

    if member(MODULES["ancient_trees"].roles):
        trees, tree_args = scoped("ancient_trees", district)
        output["health"] = distribution(trees, tree_args, "t.health", HEALTH_STATES)
        output["health_districts"] = query(f"""SELECT o.district,t.health AS label,COUNT(*) AS value FROM
                   (SELECT t.organization_id,t.health {trees}) t JOIN organizations o ON o.id=t.organization_id
                   GROUP BY o.district,t.health ORDER BY o.district""", tree_args)
        output["tree_rank"] = query(f"""SELECT g.id,g.name,COUNT(*) AS value FROM
                         (SELECT t.green_site_id {trees}) a JOIN (SELECT t.id,t.name {sites}) g ON g.id=a.green_site_id
                         GROUP BY g.id,g.name ORDER BY value DESC,g.id LIMIT 10""", [*tree_args, *site_args])

    if member(MODULES["facilities"].roles):
        facilities, facility_args = scoped("facilities", district)
        output["facilities"] = distribution(facilities, facility_args, "t.status", FACILITY_STATES)
        inspections, inspection_args = scoped("inspections", district)
        output["open_repairs"] = first(f"SELECT COUNT(*) AS n {inspections}{REPAIRS}", inspection_args)["n"]
    return output


def analysis_records(chart, category, days, district, channel, page):
    interval = validate_filters(days, district, channel)
    order = "t.id DESC"
    measure = "COUNT(*)"
    unit = "条"

    if chart == "intake":
        try:
            day = date.fromisoformat(category)
        except ValueError:
            raise Problem("采集日期无效。") from None
        if not interval[0].date() <= day < interval[1].date():
            raise Problem("采集日期不在筛选范围内。")
        key, title, order = "ingestion_events", f"接入记录 · {day}", "t.observed_at DESC,t.id DESC"
        select, params = capture_filter(*in_period(key, district, "observed_at", (day, day+timedelta(days=1))), channel)
    elif chart == "warnings" and category in (*NOTICE_ORIGINS, "open"):
        key = "notices"
        select, params = in_period(key, district, "created_at", interval)
        title = "未结提醒" if category == "open" else category
        if category == "open":
            select += " AND t.resolved_at IS NULL"
        else:
            select += " AND t.kind=%s"
            params.append(category)
    elif chart == "heat_map":
        try:
            x, y = map(int, category.split(","))
        except ValueError:
            raise Problem("预警网格编号无效。") from None
        key, title = "notices", "网格内预警"
        geo, params = geo_notices(district, interval)
        select = f"FROM {geo} WHERE FLOOR(t.longitude*{GRID_SCALE})=%s AND FLOOR(t.latitude*{GRID_SCALE})=%s"
        params.extend((x, y))
    elif chart in ("areas", "resource_map", "tree_rank") and category.isascii() and category.isdigit() and len(category) <= 10:
        sites, site_args = scoped("green_sites", district)
        anchor = first(f"SELECT t.id,t.name,t.longitude,t.latitude {sites} AND t.id=%s", [*site_args, int(category)])
        if not anchor:
            raise Problem("当前范围内找不到该绿地。", 404)
        if chart == "tree_rank":
            key, title, unit = "ancient_trees", anchor["name"]+" · 古树名木", "株"
            select, params = scoped(key, district)
            select += " AND t.green_site_id=%s"
            params.append(anchor["id"])
        else:
            key, select, params = "green_sites", sites, site_args
            title = anchor["name"]
            if chart == "areas":
                select += " AND t.id=%s"
                params.append(anchor["id"])
                measure, unit = "COALESCE(SUM(t.area),0)", "m²"
            else:
                select += " AND t.longitude=%s AND t.latitude=%s"
                params.extend((anchor["longitude"], anchor["latitude"]))
                title = "该坐标的绿地"
    elif chart == "health" and category in HEALTH_STATES:
        key, title, unit = "ancient_trees", "古树健康 · "+category, "株"
        select, params = scoped(key, district)
        select += " AND t.health=%s"
        params.append(category)
    elif chart == "facilities" and category in FACILITY_STATES:
        key, title, unit = "facilities", "设施状态 · "+category, "处"
        select, params = scoped(key, district)
        select += " AND t.status=%s"
        params.append(category)
    elif chart == "repairs" and category == "open":
        key, title = "inspections", "未闭环维修"
        select, params = scoped(key, district)
        select += REPAIRS
    else:
        raise Problem("统计分类不存在。", 404)

    meta = module(key)
    count = first(f"SELECT COUNT(*) AS n,{measure} AS value {select}", params)
    size = 12
    page = min(max(1, page), max(1, (count["n"]+size-1)//size))
    rows = query(f"SELECT t.* {select} ORDER BY {order} LIMIT %s OFFSET %s", [*params, size, (page-1)*size])
    labels = {f.key: f.label for f in meta.fields}
    return {"label": title, "module": key, "value": scalar(count["value"]), "unit": unit,
            "columns": [{"key": k, "label": labels[k]} for k in meta.summary],
            "rows": [rendered(meta, r, True) for r in rows], "total": count["n"], "page": page, "size": size}
