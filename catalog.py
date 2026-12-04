"""Form fields, role permissions and SQL projections for the five ledgers."""
from dataclasses import dataclass

ROLES = {
    "admin": "系统管理员", "resource": "绿地资源管理员", "crew": "养护班组长",
    "pest": "植保技术员", "facility": "设施运维人员", "manager": "园林管理机构", "public": "公众用户",
}
INTERNAL = "admin resource crew pest facility manager"
ALL = INTERNAL + " public"
RESOURCE = "admin resource manager"
ORDER = "admin manager crew"
PEST = "admin pest manager"
FACILITY = "admin facility manager"
PUBLIC = "admin manager public"
INTAKE = "admin manager pest facility"
GROUPS = ("资源与古树", "养护与工单", "病虫害防治", "灌溉与设施", "公众与认养", "系统管理")
PROJECTS = "修剪 除草 施肥 补植 保洁 防寒"
HEALTH = "良好 一般 衰弱 濒危"
NOTICE_ORIGINS = {"工单超期": "work_orders", "植保预警": "monitoring", "履约提醒": "agreements"}

@dataclass(frozen=True)
class Field:
    key: str
    label: str
    kind: str = "text"
    choices: tuple = ()
    ref: str = ""
    optional: bool = False

def enum(key, label, options, optional=False):
    return Field(key, label, "select", tuple(options.split()), optional=optional)

def ref(key, label, table, optional=False):
    return Field(key, label, "select", ref=table, optional=optional)

@dataclass(frozen=True)
class Module:
    label: str
    group: str
    roles: str
    create: str
    update: str
    summary: tuple
    fields: tuple
    organization: str = ""
    joins: str = ""
    owner: str = ""
    team: str = ""
    order: str = "t.id DESC"

def ledger(label, group, roles, create, summary, *fields, org="", joins="", owner="", team="", edit="", order="t.id DESC"):
    return Module(label, GROUPS[group], roles, create, edit, tuple(summary.split()), fields, org, joins, owner, team, order)

F = Field
E = enum
R = ref
SITE = R("green_site_id","绿地","green_sites")
TREE = R("ancient_tree_id","古树名木","ancient_trees")
PLANT = R("plant_id","植物","plants")
TEAM = R("team_id","班组","teams")
ORG = R("organization_id","养护单位","organizations")
FAC = R("facility_id","灌溉设施","facilities")
LON = F("longitude","经度","number")
LAT = F("latitude","纬度","number")
STATE = F("status","状态")
SITE_JOIN = "JOIN green_sites g ON g.id=t.green_site_id"
FAC_JOIN = "JOIN facilities f ON f.id=t.facility_id JOIN green_sites g ON g.id=f.green_site_id"
MON_JOIN = "JOIN monitoring m ON m.id=t.monitoring_id JOIN green_sites g ON g.id=m.green_site_id"
TARGET_JOIN = "JOIN v_adoption_objects x ON x.id=t.adoption_target_id"
AGREEMENT_JOIN = "JOIN applications a ON a.id=t.application_id JOIN v_adoption_objects x ON x.id=a.adoption_target_id"
MODULES = {
    "green_sites": ledger("绿地台账",0,ALL,RESOURCE,"code name type district grade area",
        F("code","绿地编号"),F("name","绿地名称"),E("type","绿地类型","公园绿地 防护绿地 附属绿地 生产绿地"),
        F("area","面积（平方米）","number"),F("district","行政区"),E("grade","养护等级","特级 一级 二级"),LON,LAT,
        F("built_year","建成年份","int"),ORG,F("boundary","边界坐标（GeoJSON）","json",optional=True),org="t.organization_id"),
    "site_changes": ledger("绿地变更",0,RESOURCE,"","green_site_id status created_at",
        SITE,F("proposed","提议变更","json"),STATE,F("created_at","提交时间"),R("reviewer_id","审核人","users",True),org="g.organization_id",joins=SITE_JOIN),
    "ancient_trees": ledger("古树名木",0,RESOURCE,RESOURCE,"code plant_id age protection health green_site_id",
        F("code","古树编号"),PLANT,F("age","树龄（年）","int"),E("protection","保护等级","一级 二级 三级 名木"),
        E("health","生长状况",HEALTH),R("green_site_id","所在绿地","green_sites",True),F("location","具体位置"),ORG,
        F("designation_date","认定日期","date"),LON,LAT,org="t.organization_id",edit=RESOURCE),
    "restorations": ledger("古树复壮",0,RESOURCE,RESOURCE,"ancient_tree_id status result_health completed_at",
        TREE,F("plan","复壮方案","textarea"),F("implementation","实施记录","textarea",optional=True),
        E("result_health","恢复后状况",HEALTH,True),STATE,F("completed_at","完成时间",optional=True),
        org="g.organization_id",joins="JOIN ancient_trees g ON g.id=t.ancient_tree_id"),
    "plantings": ledger("植物配置",0,RESOURCE,RESOURCE,"green_site_id plant_id quantity area growth",
        SITE,PLANT,F("quantity","种植数量","int"),F("area","种植面积","number"),F("planted_date","种植日期","date"),
        E("growth","生长状态","幼苗 壮龄 衰老"),F("updated_at","更新时间",optional=True),org="g.organization_id",joins=SITE_JOIN,edit=RESOURCE),
    "plans": ledger("养护计划",1,ORDER,"admin manager","green_site_id project cycle hours team_id status",
        SITE,E("project","养护项目",PROJECTS),E("cycle","计划周期","周 月 季"),F("hours","计划工时","number"),TEAM,STATE,
        org="g.organization_id",joins=SITE_JOIN,team="t.team_id"),
    "work_orders": ledger("养护工单",1,ORDER,"admin manager","green_site_id project due_at team_id status",
        R("plan_id","来源计划","plans",True),SITE,TEAM,E("project","作业类型",PROJECTS),F("due_at","要求完成","datetime-local"),
        STATE,F("dispatched_at","派单时间",optional=True),F("completed_at","实际完工",optional=True),
        F("inspected_at","验收时间",optional=True),R("inspector_id","验收人","users",True),F("result","验收结论",optional=True),
        R("rework_of_id","返工来源","work_orders",True),org="g.organization_id",joins=SITE_JOIN,team="t.team_id",order="t.due_at DESC,t.id DESC"),
    "work_logs": ledger("作业记录",1,ORDER,"admin crew","work_order_id user_id started_at ended_at hours",
        R("work_order_id","工单","work_orders"),F("started_at","开工时间","datetime-local"),F("ended_at","结束时间","datetime-local"),
        F("content","作业内容","textarea"),F("hours","投入工时","number",optional=True),F("photo","现场照片","image",optional=True),F("weather","天气条件"),
        R("user_id","作业人员","users"),org="g.organization_id",team="w.team_id",
        joins="JOIN work_orders w ON w.id=t.work_order_id JOIN green_sites g ON g.id=w.green_site_id"),
    "material_usage": ledger("物料消耗",1,ORDER,"admin crew","work_log_id material_id quantity unit unit_price",
        R("work_log_id","作业记录","work_logs"),R("material_id","物料","materials"),F("quantity","领用数量","number"),
        F("unit","计量单位"),F("unit_price","领用单价"),
        org="g.organization_id",team="w.team_id",joins="JOIN work_logs l ON l.id=t.work_log_id JOIN work_orders w ON w.id=l.work_order_id JOIN green_sites g ON g.id=w.green_site_id"),
    "pests": ledger("病虫害字典",2,PEST,"admin","name latin_name host_plant_id hazard season",
        F("name","中文名"),F("latin_name","拉丁名"),R("host_plant_id","寄主植物","plants"),F("pattern","发生规律"),
        E("hazard","危害等级","轻 中 重"),E("season","易发季节","春 夏 秋 冬"),edit="admin"),
    "monitoring": ledger("病虫害监测",2,PEST,"admin pest","green_site_id pest_id severity area monitored_at status",
        SITE,PLANT,R("pest_id","病虫害","pests"),F("area","发生面积","number",optional=True),F("affected_trees","受害株数","int",optional=True),
        E("severity","危害程度","轻 中 重"),F("monitored_at","监测时间","datetime-local"),F("image","现场影像","image",optional=True),
        R("user_id","监测人","users"),STATE,org="g.organization_id",joins=SITE_JOIN,order="t.monitored_at DESC,t.id DESC"),
    "treatment_plans": ledger("防治方案",2,PEST,"admin pest","title monitoring_id method scheduled_at status",
        R("monitoring_id","来源监测","monitoring"),F("title","方案名称"),E("method","防治方式","生物 化学 物理"),
        F("details","防治措施与注意事项","textarea"),F("scheduled_at","计划作业时间","datetime-local"),STATE,
        R("actor_id","编制人","users"),R("reviewer_id","审核人","users",True),
        F("reviewed_at","审核时间",optional=True),F("review_note","审核意见",optional=True),org="g.organization_id",joins=MON_JOIN),
    "treatments": ledger("植保防治",2,PEST,"admin pest","monitoring_id method pesticide_id treated_at safety_days effect plan_id",
        R("plan_id","来源防治方案","treatment_plans",True),R("monitoring_id","来源监测","monitoring"),
        E("method","防治方式","生物 化学 物理"),R("pesticide_id","药剂","pesticides",True),
        F("amount","用药量","number",optional=True),F("dilution","稀释比例",optional=True),F("treated_at","作业时间","datetime-local"),
        ORG,F("safety_days","安全间隔（天）","int",optional=True),F("is_repeat_confirmed","确认重复施药警示","bool",optional=True),
        E("effect","复核评价","有效 部分有效 无效",True),F("reviewed_at","复核时间",optional=True),org="g.organization_id",joins=MON_JOIN),
    "facilities": ledger("灌溉设施",3,FACILITY,"admin facility","code green_site_id type coverage status",
        SITE,F("code","设施编号"),E("type","设施类型","喷灌 滴灌 取水点 蓄水池 泵站"),F("coverage","覆盖面积","number"),
        F("launched_date","投运日期","date"),STATE,org="g.organization_id",joins=SITE_JOIN),
    "irrigation": ledger("灌溉用水",3,FACILITY,"admin facility","facility_id started_at ended_at source volume advice_id",
        R("advice_id","来源灌溉建议","irrigation_advice",True),
        FAC,F("started_at","开始时间","datetime-local"),F("ended_at","结束时间","datetime-local"),F("method","灌溉方式"),
        F("volume","用水量（立方米）","number"),E("source","水源类型","自来水 再生水 雨水"),
        R("user_id","执行人","users"),org="g.organization_id",joins=FAC_JOIN),
    "inspections": ledger("巡检维修",3,FACILITY,"admin facility","facility_id inspected_at problem handling completed_at cost",
        FAC,F("inspected_at","巡检时间","datetime-local"),F("problem","发现问题",optional=True),E("handling","处理方式","现场处理 转维修 无需处理"),
        F("cost","维修费用","number",optional=True),F("completed_at","完成时间",optional=True),R("inspector_id","巡检人","users"),org="g.organization_id",joins=FAC_JOIN),
    "moisture_readings": ledger("墒情与降雨",3,FACILITY,"admin facility","facility_id moisture forecast_rain measured_at source",
        FAC,F("moisture","土壤含水率（%）","number"),F("forecast_rain","预测降雨（毫米）","number"),F("measured_at","测量时间","datetime-local"),
        F("source","数据来源"),org="g.organization_id",joins=FAC_JOIN),
    "irrigation_advice": ledger("灌溉建议",3,FACILITY,"","moisture_reading_id volume reason status",
        R("moisture_reading_id","墒情记录","moisture_readings"),F("volume","建议用水量（立方米）","number"),F("reason","建议依据"),STATE,
        F("confirmed_at","确认时间",optional=True),
        org="g.organization_id",joins="JOIN moisture_readings r ON r.id=t.moisture_reading_id JOIN facilities f ON f.id=r.facility_id JOIN green_sites g ON g.id=f.green_site_id"),
    "adoption_targets": ledger("认养项目",4,PUBLIC,"admin manager","object_type name",
        E("object_type","认养类型","绿地 古树名木 设施"),R("green_site_id","绿地","green_sites",True),
        R("ancient_tree_id","古树名木","ancient_trees",True),R("facility_id","设施","facilities",True),F("name","对象"),
        org="x.organization_id",joins="JOIN v_adoption_objects x ON x.id=t.id"),
    "applications": ledger("认养申请",4,PUBLIC,"admin public","applicant_name adoption_target_id years amount status",
        E("applicant_type","申请人类型","单位 个人"),F("applicant_name","申请人名称"),F("contact","联系方式"),
        R("adoption_target_id","认养项目","adoption_targets"),F("years","认养期限（年）","int"),F("amount","认养金额","number"),STATE,
        F("applied_at","申请时间"),F("review_note","审核备注",optional=True),org="x.organization_id",joins=TARGET_JOIN,owner="t.user_id"),
    "agreements": ledger("认养协议",4,PUBLIC,"admin manager","application_id signed_at amount cycle status",
        R("application_id","认养申请","applications"),F("signed_at","签订时间","datetime-local"),F("amount","协议金额","number"),
        E("cycle","履约周期","年 季"),STATE,F("published_at","公示时间",optional=True),
        org="x.organization_id",joins=AGREEMENT_JOIN,owner="a.user_id"),
    "adoption_payments": ledger("认养支付",4,PUBLIC,"","agreement_id amount_minor currency checkout_mode status paid_at",
        R("agreement_id","认养协议","agreements"),F("order_ref","订单号"),F("amount_minor","金额（分）","int"),
        F("currency","币种"),F("checkout_mode","支付模式",optional=True),STATE,F("paid_at","支付时间",optional=True),
        org="x.organization_id",owner="a.user_id",
        joins="JOIN agreements z ON z.id=t.agreement_id JOIN applications a ON a.id=z.application_id JOIN v_adoption_objects x ON x.id=a.adoption_target_id"),
    "fulfillments": ledger("认养履约",4,PUBLIC,"admin manager","agreement_id period fulfilled_at method content",
        R("agreement_id","认养协议","agreements"),F("period","履约期次","int"),F("fulfilled_at","履约时间","datetime-local"),
        E("method","履约方式","资金 物资 志愿服务"),F("content","履约内容","textarea"),R("reviewer_id","确认人","users"),
        org="x.organization_id",joins="JOIN agreements z ON z.id=t.agreement_id JOIN applications a ON a.id=z.application_id JOIN v_adoption_objects x ON x.id=a.adoption_target_id",owner="a.user_id"),
    "feedback": ledger("公众反馈",4,PUBLIC,"admin public","type green_site_id location created_at status",
        F("name","反馈人"),F("contact","联系方式"),E("type","反馈类型","设施损坏 病虫害 环境卫生 其他"),
        SITE,F("location","位置描述"),LON,LAT,F("description","反馈内容","textarea"),STATE,
        F("created_at","反馈时间"),F("reply","办结回复",optional=True),org="g.organization_id",joins=SITE_JOIN,owner="t.user_id"),
    "feedback_actions": ledger("反馈处理记录",4,PUBLIC,"","feedback_id organization_id user_id content created_at",
        R("feedback_id","公众反馈","feedback"),ORG,R("user_id","处理人","users"),F("content","处理记录"),F("created_at","登记时间"),
        org="t.organization_id",joins="JOIN feedback b ON b.id=t.feedback_id",owner="b.user_id"),
    "organizations": ledger("组织与辖区",5,INTERNAL,"admin","name level district parent_id",
        F("name","组织名称"),E("level","行政层级","市 区 养护单位"),F("district","行政区"),R("parent_id","上级组织","organizations",True),org="t.id"),
    "teams": ledger("养护班组",5,INTERNAL,"admin","name organization_id",F("name","班组名称"),ORG,org="t.organization_id"),
    "plants": ledger("植物字典",5,INTERNAL,"admin","name latin_name category",F("name","植物名称"),F("latin_name","拉丁名"),F("category","植物类别"),edit="admin"),
    "materials": ledger("物料库存",5,ORDER,"admin","name unit stock unit_price",F("name","物料名称"),F("unit","单位"),
        F("stock","库存","number"),F("unit_price","单价","number"),edit="admin"),
    "pesticides": ledger("药剂库存",5,PEST,"admin","name unit stock unit_price",F("name","药剂名称"),F("unit","单位"),
        F("stock","库存","number"),F("unit_price","单价","number"),edit="admin"),
    "users": ledger("账号管理",5,"admin","admin","username name role organization_id is_active",
        F("username","登录账号"),F("name","显示姓名"),E("role","角色"," ".join(ROLES)),R("organization_id","归属组织","organizations",True),
        R("team_id","班组","teams",True),F("password","初始密码","password"),F("is_active","启用账号","bool")),
    "rules": ledger("业务阈值",5,"admin manager","admin","organization_id kind threshold effective_date",
        ORG,E("kind","规则类型","超期提醒 发病面积 受害株数 重复施药 墒情下限 降雨暂停 单位灌水"),
        F("threshold","阈值","number"),F("effective_date","生效日期","date"),org="t.organization_id"),
    "notices": ledger("预警提醒",5,ALL,"","kind title created_at resolved_at",F("kind","类型"),F("title","提醒"),
        F("created_at","时间"),F("resolved_at","办结时间",optional=True),org="t.organization_id"),
    "audit_log": ledger("审计日志",5,"admin","","user_id entity row_id operation created_at",
        R("user_id","操作人","users"),F("entity","数据表"),F("row_id","记录编号"),F("operation","操作"),
        F("created_at","时间"),F("changes","变更内容","json")),
    "ingestion_events": ledger("数据接入与核验",5,INTAKE,"","source kind provider status observed_at",
        F("source","数据来源"),F("provider","来源通道"),F("external_id","来源记录号"),F("kind","数据类型"),
        F("status","质量状态"),F("quality_note","质量说明","textarea"),F("observed_at","采集时间"),F("received_at","接收时间"),
        F("payload","接入数据","json"),R("reviewer_id","核验人","users",True),
        F("reviewed_at","人工核验时间",optional=True),org="t.organization_id"),
}

READONLY = {
    "restorations": "implementation result_health status completed_at",
    "plans": "status", "work_orders": "status dispatched_at completed_at inspected_at inspector_id result rework_of_id",
    "work_logs": "user_id", "material_usage": "unit unit_price", "monitoring": "user_id status",
    "treatment_plans": "status actor_id reviewer_id reviewed_at review_note",
    "treatments": "effect reviewed_at", "facilities": "status", "irrigation": "user_id",
    "moisture_readings": "source",
    "inspections": "cost completed_at inspector_id", "adoption_targets": "name",
    "applications": "status applied_at review_note", "agreements": "amount status published_at",
    "fulfillments": "reviewer_id", "feedback": "status created_at reply", "plantings": "updated_at",
}

def editable_fields(key):
    return [f for f in MODULES[key].fields if f.key not in READONLY.get(key, "").split()]

# 随主记录一起提交的关联明细：不是主表的列，由 create_record 拆分后写入各自的明细表。
COMPOSITE = {
    "work_logs": (R("material_id", "消耗物料", "materials", True),
                  F("quantity", "领用数量", "number", optional=True)),
}
