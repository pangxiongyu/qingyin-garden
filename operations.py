"""Transactional business actions. The caller commits only after audit succeeds."""
from datetime import datetime
from decimal import Decimal, ROUND_DOWN
import json

from flask import g
from pymysql.err import IntegrityError
from catalog import ADOPTION_TYPES, COMPOSITE, E, F, R, HEALTH, PROJECTS, RESOURCE, editable_fields
from db.core import hash_password
from repository import Problem, audit, execute, first, insert, label, member, module, raw_record, update, values_for

NOW = lambda: datetime.now().replace(microsecond=0)
REASON = F("note","处理说明","textarea")
DUE = F("due_at","要求完成时间","datetime-local")
REVIEW = E("decision","审核结论","通过 驳回")
MANAGEMENT = "admin manager"

# (command, label, roles, required state, input fields). None allows any record.
ACTIONS = {
    "green_sites": [
        ("propose","提交绿地变更","admin resource manager",None,())],
    "site_changes": [
        ("review","审核变更",RESOURCE,"待审核",(REVIEW,))],
    "restorations": [
        ("review","审核复壮方案",RESOURCE,"待审核",(REVIEW,)),
        ("restore","登记复壮实施","admin resource","已批准",
         (F("implementation","实施记录","textarea"),E("result_health","复壮后状况",HEALTH)))],
    "plans": [
        ("review","审核计划",MANAGEMENT,"待审核",(REVIEW,)),
        ("generate","生成工单",MANAGEMENT,"有效",(DUE,)),
        ("stop","停用计划",MANAGEMENT,"有效",())],
    "work_orders": [
        ("dispatch","派发工单",MANAGEMENT,"待派单",()),
        ("start","接单开工","admin crew","已派单",()),
        ("finish","提交验收","admin crew","作业中",()),
        ("inspect","登记验收",MANAGEMENT,"已完工",(E("decision","验收结论","通过 返工"),REASON,F("due_at","返工完成期限","datetime-local",optional=True))),
        ("void","作废工单",MANAGEMENT,"待派单 已派单",(REASON,))],
    "monitoring": [
        ("review","审核监测","admin pest","待审核",(REVIEW,))],
    "treatment_plans": [
        ("review","审核防治方案",MANAGEMENT,"待审核",(REVIEW,REASON))],
    "treatments": [
        ("evaluate","复核防治效果","admin pest",None,(E("effect","效果评价","有效 部分有效 无效"),))],
    "facilities": [
        ("facility_state","调整运行状态","admin facility",None,(E("status","运行状态","正常 停用"),))],
    "inspections": [
        ("repair","完成维修","admin facility",None,(F("cost","维修费用","number"),))],
    "irrigation_advice": [
        ("confirm","确认灌溉建议","admin facility","待确认",(E("status","处置意见","已确认 不执行"),))],
    "applications": [
        ("review","审核申请",MANAGEMENT,"待审核",(REVIEW,REASON))],
    "agreements": [
        ("publish","发布认养公示",MANAGEMENT,"未公示",())],
    "feedback": [
        ("receive","受理并派发",MANAGEMENT,"待受理",(REASON,)),
        ("handle","登记处理",MANAGEMENT,"处理中",(REASON,)),
        ("resolve","办结并回复",MANAGEMENT,"处理中",(F("reply","办结回复","textarea"),))],
    "users": [
        ("access","账号启停","admin",None,(F("is_active","启用账号","bool"),)),
        ("assign_role","调整角色与归属","admin",None,())],
    "plants": [("delete","删除植物字典项","admin",None,())],
    "materials": [("delete","删除物料字典项","admin",None,())],
    "pesticides": [("delete","删除药剂字典项","admin",None,())],
    "pests": [("delete","删除病虫害字典项","admin",None,())],
}

def fields_for_action(key, action):
    if action[0]=="propose":
        return [f for f in editable_fields("green_sites") if f.key!="code"]
    if action[0]=="assign_role":
        return [f for f in editable_fields("users") if f.key in ("role","organization_id","team_id")]
    return action[4]

def actions_for(key,row):
    return [item for item in ACTIONS.get(key,()) if member(item[2]) and
            (item[3] is None or row.get("status") in item[3].split()) and
            (item[0]!="review" or key not in ("site_changes","restorations") or row["actor_id"]!=g.user["id"]) and
            (item[0]!="evaluate" or not row["reviewed_at"]) and
            (item[0]!="repair" or (row["handling"]=="转维修" and not row["completed_at"])) and
            (key!="users" or row["id"]!=g.user["id"])]

def require(condition,message):
    if not condition:
        raise Problem(message,409)

def normalize_boundary(value, previous=None):
    if value is None:
        return None
    boundary = json.loads(value)
    if previous is not None and boundary == json.loads(previous):
        return previous
    geometry = boundary.get("geometry") if isinstance(boundary,dict) and boundary.get("type")=="Feature" else boundary
    if not isinstance(geometry,dict) or geometry.get("type") not in ("Polygon","MultiPolygon"):
        raise Problem("请沿绿地边缘填写边界点。")
    coordinates = geometry.get("coordinates")
    polygons = [coordinates] if geometry["type"]=="Polygon" else coordinates
    if not isinstance(polygons,list) or not polygons:
        raise Problem("绿地边界至少需要 3 个不同的点。")
    for polygon in polygons:
        if not isinstance(polygon,list) or not polygon:
            raise Problem("绿地边界至少需要 3 个不同的点。")
        for ring in polygon:
            close_boundary_ring(ring)
    return json.dumps(boundary,ensure_ascii=False)

def close_boundary_ring(ring):
    if not isinstance(ring,list):
        raise Problem("请沿绿地边缘填写边界点。")
    points = []
    for index, point in enumerate(ring,1):
        if not isinstance(point,list) or len(point) not in (2,3) or any(type(n) not in (int,float) for n in point):
            raise Problem(f"边界第 {index} 个点须填写有效的经度和纬度。")
        longitude, latitude = point[:2]
        if not (-180<=longitude<=180 and -90<=latitude<=90):
            raise Problem(f"边界第 {index} 个点的经度须在 −180 到 180 之间，纬度须在 −90 到 90 之间。")
        points.append((Decimal(str(longitude)),Decimal(str(latitude))))
    if len(points)>1 and points[0]==points[-1]:
        points.pop()
        ring.pop()
    if len(set(points))<3:
        raise Problem("绿地边界至少需要 3 个不同的点。")
    if len(set(points))!=len(points):
        raise Problem("绿地边界有重复的点，请删除重复项。")
    closed = [*points,points[0]]
    if not sum(x1*y2-y1*x2 for (x1,y1),(x2,y2) in zip(closed,closed[1:])):
        raise Problem("这些边界点无法围成区域，请检查点的位置和填写顺序。")
    ring.append(ring[0])

def site_team(site_id,team_id):
    site = raw_record("green_sites",site_id,lock=True)
    team = raw_record("teams",team_id)
    require(team["organization_id"]==site["organization_id"],"班组须归属该绿地的养护单位。")

def validate_order_plan(values):
    plan = raw_record("plans",values["plan_id"],lock=True)
    require(plan["status"]!="停用","该养护计划已停用，请重新选择有效计划，或改建临时工单。")
    require(plan["status"]=="有效","该养护计划尚未生效，请重新选择有效计划，或改建临时工单。")
    source = f"#{plan['id']} {plan['project']}计划"
    remedy = "请更换来源计划，或选择临时工单。"
    if values["green_site_id"]!=plan["green_site_id"]:
        raise Problem(f"{source}属于{label('green_sites',plan['green_site_id'])}，{remedy}",409)
    if values["team_id"]!=plan["team_id"]:
        raise Problem(f"{source}的养护班组是{label('teams',plan['team_id'])}，{remedy}",409)
    require(values["project"]==plan["project"],f"{source}的作业类型是「{plan['project']}」，{remedy}")

def validate_account(values):
    if values["role"]=="public":
        require(not values["organization_id"] and not values["team_id"],"公众账号无需归属机构或班组。")
    else:
        require(values["organization_id"],"业务账号须归属组织。")
        if values["role"]=="crew":
            require(values["team_id"],"班组长须绑定班组。")
            team = raw_record("teams",values["team_id"])
            require(team["organization_id"]==values["organization_id"],"班组与组织归属不符。")
        else:
            require(not values["team_id"],"仅班组长账号绑定班组。")

def work_hours(started, ended):
    """工时由起止时间折算，向下取两位小数，保证不超过库内 hours<=时长 的约束。"""
    require(ended>started,"结束时间须晚于开始时间。")
    hours = (Decimal((ended-started).total_seconds())/Decimal(3600)).quantize(Decimal("0.01"),rounding=ROUND_DOWN)
    require(hours>0,"作业时长不足 1 分钟，请核对起止时间。")
    return hours

def usage_values(payload):
    """作业记录随单提交的一份物料明细；两项都为空表示本次不领用。"""
    values = values_for(COMPOSITE["work_logs"], payload)
    material, quantity = values["material_id"], values["quantity"]
    if material is None and quantity is None:
        return None
    require(material is not None, "请选择消耗物料，或清空领用数量。")
    require(quantity is not None, "请填写领用数量。")
    require(quantity > 0, "领用数量须大于 0。")
    return {"material_id": material, "quantity": quantity}

def add_usage(work_log_id, usage):
    """逐项扣减库存并留存领用时的单位与单价，规则见 material_stock 触发器。"""
    usage_id = insert("material_usage", {**usage, "work_log_id": work_log_id, "unit": "", "unit_price": 0})
    audit("material_usage", usage_id, "新增", {"work_log_id": work_log_id, **usage})
    return usage_id

def create_record(key,payload):
    meta = module(key)
    if not member(meta.create):
        raise Problem("当前账号无权新增该记录。",403)
    values = values_for(editable_fields(key),payload)
    actor = g.user["id"]
    match key:
        case "green_sites":
            values["boundary"] = normalize_boundary(values["boundary"])
        case "adoption_targets":
            selected = [kind for field, kind in ADOPTION_TYPES.items() if values[field] is not None]
            require(selected == [values["object_type"]], "请选择一个与认养类型一致的对象。")
        case "users":
            validate_account(values)
            password = values.pop("password")
            require(8<=len(password)<=128,"密码应为 8 至 128 个字符。")
            values["password_hash"] = hash_password(password)
        case "ancient_trees":
            if values["green_site_id"]:
                site = raw_record("green_sites",values["green_site_id"])
                require(site["organization_id"]==values["organization_id"],"古树归属须与所在绿地一致。")
        case "plans":
            site_team(values["green_site_id"],values["team_id"])
        case "work_orders":
            if values["plan_id"]:
                validate_order_plan(values)
            site_team(values["green_site_id"],values["team_id"])
            require(values["due_at"]>NOW(),"完成期限须晚于当前时间。")
        case "restorations":
            values["actor_id"] = actor
        case "work_logs":
            order = raw_record("work_orders",values["work_order_id"],lock=True)
            require(order["status"]=="作业中","只有作业中的工单可以登记作业。")
            require(values["started_at"]>=order["dispatched_at"] and values["ended_at"]<=NOW(),"作业时间须在派单之后且不晚于当前时间。")
            values["hours"] = work_hours(values["started_at"],values["ended_at"])
            values["user_id"] = actor
        case "material_usage":
            log = raw_record("work_logs",values["work_log_id"])
            order = raw_record("work_orders",log["work_order_id"],lock=True)
            require(order["status"] in ("作业中","已完工"),"只有作业中或已完工的工单可以登记物料。")
            values.update(unit="",unit_price=0)
        case "monitoring":
            pest = raw_record("pests",values["pest_id"])
            require(pest["host_plant_id"]==values["plant_id"],"植物种类须与所选病虫害的寄主一致。")
            require(values["monitored_at"]<=NOW(),"监测时间不能晚于当前时间。")
            values["user_id"] = actor
        case "treatment_plans":
            monitoring = raw_record("monitoring",values["monitoring_id"],lock=True)
            require(monitoring["status"]=="已审核","只有已审核的监测可编制防治方案。")
            require(values["scheduled_at"]>=monitoring["monitored_at"],"计划时间不得早于监测时间。")
            values["actor_id"] = actor
        case "treatments":
            monitoring = raw_record("monitoring",values["monitoring_id"],lock=True)
            site = raw_record("green_sites",monitoring["green_site_id"],lock=True)
            require(values["organization_id"]==site["organization_id"],"防治单位须归属该绿地。")
            require(values["treated_at"]<=NOW(),"防治时间不能晚于当前时间。")
            if values["plan_id"]:
                plan = raw_record("treatment_plans",values["plan_id"],lock=True)
                require(plan["status"]=="已批准","防治方案须已批准且尚未执行。")
                require(plan["monitoring_id"]==monitoring["id"] and plan["method"]==values["method"],
                        "防治监测和方式须与方案一致。")
            if values["pesticide_id"]:
                repeated = first("""SELECT t.id FROM treatments t JOIN monitoring m ON m.id=t.monitoring_id
                    WHERE m.green_site_id=%s AND t.pesticide_id=%s
                    AND ABS(TIMESTAMPDIFF(SECOND,t.treated_at,%s)) < 86400 *
                     GREATEST(COALESCE(t.safety_days,0),rule_value(%s,'重复施药',7)) LIMIT 1""",
                    (site["id"],values["pesticide_id"],values["treated_at"],site["organization_id"]))
                require(not repeated or values["is_repeat_confirmed"],"同一绿地在安全期内有同药剂记录。请核对后勾选确认。")
        case "irrigation":
            facility = raw_record("facilities",values["facility_id"],lock=True)
            require(facility["status"]=="正常","设施故障或停用期间不可登记灌溉。")
            require(values["ended_at"]<=NOW(),"灌溉结束时间不能晚于当前时间。")
            conflict = first("SELECT id FROM irrigation WHERE facility_id=%s AND started_at<%s AND ended_at>%s LIMIT 1",
                             (facility["id"],values["ended_at"],values["started_at"]))
            require(not conflict,"该设施的灌溉时段已有记录。")
            if values["advice_id"]:
                advice = raw_record("irrigation_advice",values["advice_id"],lock=True)
                measurement = raw_record("moisture_readings",advice["moisture_reading_id"])
                require(advice["status"]=="已确认" and advice["volume"]>0 and measurement["facility_id"]==facility["id"],
                        "请关联该设施一条已确认、未执行的有效灌溉建议。")
            values["user_id"] = actor
        case "moisture_readings":
            require(values["measured_at"]<=NOW(),"采样时间不能晚于当前时间。")
            values["source"] = "人工"
        case "inspections":
            raw_record("facilities",values["facility_id"],lock=True)
            require(values["inspected_at"]<=NOW(),"巡检时间不能晚于当前时间。")
            if values["handling"]!="转维修":
                values["completed_at"] = NOW()
            values["inspector_id"] = actor
        case "applications" | "feedback":
            values["user_id"] = actor
        case "agreements":
            application = raw_record("applications",values["application_id"],lock=True)
            values["amount"] = application["amount"]
        case "fulfillments":
            agreement = raw_record("agreements",values["agreement_id"],lock=True)
            application = raw_record("applications",agreement["application_id"])
            periods = application["years"] * (4 if agreement["cycle"]=="季" else 1)
            require(1<=values["period"]<=periods,"履约期次超出协议周期。")
            require(agreement["signed_at"]<=values["fulfilled_at"]<=NOW(),"履约时间须在签约后且不晚于当前时间。")
            values["reviewer_id"] = actor
    usage = usage_values(payload) if key=="work_logs" else None
    try:
        row_id = insert(key,values)
    except IntegrityError as error:
        if key == "adoption_targets" and error.args[0] == 1062:
            raise Problem("该对象已有认养项目，请刷新后选择其他对象。",409) from error
        raise
    if usage:
        add_usage(row_id,usage)
    audit(key,row_id,"新增",values)
    return row_id

def edit_record(key,row_id,payload):
    meta = module(key)
    if not member(meta.update):
        raise Problem("当前账号无权编辑该记录。",403)
    raw_record(key,row_id,lock=True)
    values = values_for(editable_fields(key),payload)
    if key=="ancient_trees" and values["green_site_id"]:
        site = raw_record("green_sites",values["green_site_id"])
        require(site["organization_id"]==values["organization_id"],"古树归属须与所在绿地一致。")
    update(key,row_id,values)
    audit(key,row_id,"编辑",values)

def perform(key,row_id,action_id,payload):
    row = raw_record(key,row_id,lock=True)
    action = next((a for a in actions_for(key,row) if a[0]==action_id),None)
    if not action:
        raise Problem("当前账号或记录状态不允许执行该操作。",403)
    values = values_for(fields_for_action(key,action),payload)
    actor, now = g.user["id"], NOW()
    change = {}
    output = {}
    match key,action_id:
        case _, "delete":
            execute(f"DELETE FROM {key} WHERE id=%s",(row_id,))
            audit(key,row_id,"删除字典项",row)
            return {"id":row_id}
        case "green_sites","propose":
            # Existing dependent teams remain associated with the recorded maintenance organization.
            require(values["organization_id"]==row["organization_id"],"变更申请保留当前养护单位。")
            if "boundary" in payload:
                values["boundary"] = normalize_boundary(values["boundary"],row["boundary"])
            else:
                values.pop("boundary")
            request_id = insert("site_changes",{"green_site_id":row_id,"actor_id":actor,
                "proposed":json.dumps(values,ensure_ascii=False,default=str)})
            audit("site_changes",request_id,"提交变更",values)
            return {"id":request_id}
        case "site_changes","review":
            if values["decision"]=="通过":
                site = raw_record("green_sites",row["green_site_id"],lock=True)
                editable = {f.key for f in editable_fields("green_sites")} - {"code","organization_id"}
                proposed = {k:v for k,v in json.loads(row["proposed"]).items() if k in editable}
                if proposed:
                    update("green_sites",site["id"],proposed)
                    audit("green_sites",site["id"],"批准变更",proposed)
            change = {"status":values["decision"],"reviewer_id":actor,"reviewed_at":now}
        case "restorations","review":
            change = {"status":"已批准" if values["decision"]=="通过" else "驳回","reviewer_id":actor}
        case "restorations","restore":
            change = {**values,"status":"已实施","completed_at":now}
            audit("ancient_trees",row["ancient_tree_id"],"复壮后更新生长状况",{"health":values["result_health"]})
        case "plans","review":
            change = {"status":"有效" if values["decision"]=="通过" else "驳回"}
        case "plans","generate":
            require(values["due_at"]>now,"完成期限须晚于当前时间。")
            existing = first("SELECT id FROM work_orders WHERE plan_id=%s AND due_at=%s AND status<>'已作废'",(row_id,values["due_at"]))
            require(not existing,"该计划已生成相同期限的工单。")
            order = {k:row[k] for k in ("green_site_id","team_id","project")}
            order.update(values,plan_id=row_id)
            new_id = insert("work_orders",order)
            audit("work_orders",new_id,"计划生成",order)
            return {"id":new_id}
        case "plans","stop":
            change = {"status":"停用"}
        case "work_orders","dispatch":
            require(row["due_at"]>=now,"工单期限已过，请作废并另建工单。")
            change = {"status":"已派单","dispatched_at":now}
        case "work_orders","start":
            change = {"status":"作业中"}
        case "work_orders","finish":
            change = {"status":"已完工","completed_at":now}
        case "work_orders","inspect":
            change = {"status":"已验收" if values["decision"]=="通过" else "已作废",
                      "result":values["note"],"inspector_id":actor,"inspected_at":now}
            if values["decision"]=="返工":
                require(values["due_at"] and values["due_at"]>now,"返工须填写未来的完成期限。")
                order = {k:row[k] for k in ("green_site_id","team_id","project")}
                order.update(rework_of_id=row_id,due_at=values["due_at"])
                new_id = insert("work_orders",order)
                audit("work_orders",new_id,"创建返工",order)
                output = {"rework_id":new_id}
        case "work_orders","void":
            change = {"status":"已作废","result":values["note"]}
        case "monitoring","review":
            change = {"status":"已审核" if values["decision"]=="通过" else "驳回"}
        case "treatment_plans","review":
            change = {"status":"已批准" if values["decision"]=="通过" else "驳回",
                      "review_note":values["note"],"reviewer_id":actor,"reviewed_at":now}
        case "treatments","evaluate":
            elapsed = (now-row["treated_at"]).total_seconds()/86400
            require(7<=elapsed<=15,"防治后第 7 至 15 天方可复核。")
            change = {**values,"reviewed_at":now,"reviewer_id":actor}
        case "facilities","facility_state":
            change = values
        case "inspections","repair":
            raw_record("facilities",row["facility_id"],lock=True)
            change = {"cost":values["cost"],"completed_at":now}
        case "irrigation_advice","confirm":
            require(values["status"]!="已确认" or row["volume"]>0,"建议用水量为零，请选择不执行。")
            change = {**values,"reviewer_id":actor,"confirmed_at":now if values["status"]=="已确认" else None}
        case "applications","review":
            change = {"status":values["decision"],"reviewer_id":actor,"review_note":values["note"]}
        case "agreements","publish":
            change = {"status":"已公示","published_at":now}
        case "feedback","receive" | "handle":
            site = raw_record("green_sites",row["green_site_id"])
            handling = {"feedback_id":row_id,"organization_id":site["organization_id"],"user_id":actor,"content":values["note"]}
            handling_id = insert("feedback_actions",handling)
            audit("feedback_actions",handling_id,"登记处理",handling)
            if action_id=="handle":
                return {"id":handling_id}
            change = {"status":"处理中"}
        case "feedback","resolve":
            change = {"status":"已办结",**values}
        case "users","access":
            change = values
        case "users","assign_role":
            validate_account(values)
            change = values
    if change:
        update(key,row_id,change)
        audit(key,row_id,action[1],change)
    return output or {"id":row_id}
