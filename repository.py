"""Parameterized MySQL storage and authorization for workbench records."""
import json
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from flask import g
from db.core import connect
from catalog import ADOPTION_TYPES, MODULES, NOTICE_ORIGINS, ROLES, SOURCES

class Problem(Exception):
    def __init__(self, message, status=400):
        self.message, self.status = message, status
        super().__init__(message)

def db():
    if "connection" not in g:
        g.connection = connect()
    return g.connection

def query(sql, parameters=()):
    with db().cursor() as cursor:
        cursor.execute(sql, parameters)
        return cursor.fetchall()

def first(sql, parameters=()):
    return next(iter(query(sql, parameters)), None)

def execute(sql, parameters=()):
    with db().cursor() as cursor:
        cursor.execute(sql, parameters)
        return cursor.lastrowid

def member(roles):
    return g.user["role"] in roles.split()

def module(key):
    meta = MODULES.get(key)
    if not meta:
        raise Problem("业务模块不存在。", 404)
    if not member(meta.roles):
        raise Problem("当前账号无权访问该业务。", 403)
    return meta

def scope(organization="", owner="", team=""):
    if member("admin"):
        return "TRUE", []
    if member("public"):
        return (owner + "=%s", [g.user["id"]]) if owner else ("TRUE", [])
    if team and member("crew"):
        return team + "=%s", [g.user["team_id"]]
    if not organization:
        return "TRUE", []
    return organization + """ IN (
      WITH RECURSIVE children AS (
        SELECT id FROM organizations WHERE id=%s
        UNION ALL SELECT o.id FROM organizations o JOIN children c ON o.parent_id=c.id
      ) SELECT id FROM children
    )""", [g.user["organization_id"]]

def source(key, meta):
    clause, values = scope(meta.organization, meta.owner, meta.team)
    if key=="ingestion_events":
        # Existing installations may retain archived events from retired sources.
        clause += " AND t.source IN %s"
        values = [*values, SOURCES]
        if member("pest"):
            clause += " AND (t.source='AI识别' OR t.kind='植保监测')"
        elif member("facility"):
            clause += " AND (t.source IN ('设备','气象接入') OR t.kind='土壤含水率')"
    if key == "notices":
        visible = []
        for kind, related in NOTICE_ORIGINS.items():
            target = MODULES[related]
            if member(target.roles):
                other, params = source(related,target)
                visible.append(f"(t.kind=%s AND t.source_id IN (SELECT t.id {other}))")
                values.extend([kind,*params])
        clause += " AND (" + (" OR ".join(visible) or "FALSE") + ")"
    return f"FROM {key} t {meta.joins} WHERE {clause}", values

def raw_record(key, row_id, lock=False):
    meta = module(key)
    select, values = source(key,meta)
    if lock:
        # Resolve permission, then recheck the scope after taking the write lock.
        if not first(f"SELECT t.id {select} AND t.id=%s",[*values,row_id]):
            raise Problem("未找到该记录。",404)
        first(f"SELECT id FROM {key} WHERE id=%s FOR UPDATE",(row_id,))
    extra = ",x.name" if key=="adoption_targets" else ""
    row = first(f"SELECT t.*{extra} {select} AND t.id=%s",[*values,row_id])
    if not row:
        raise Problem("未找到该记录。",404)
    return row

def scalar(value):
    if isinstance(value, datetime):
        return value.isoformat(timespec="seconds")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    return value

LABEL_SELECTS = {
    "green_sites":"t.name", "organizations":"t.name", "teams":"t.name", "plants":"t.name",
    "pests":"t.name", "materials":"t.name", "pesticides":"t.name", "users":"t.name",
    "ancient_trees":"t.code", "facilities":"CONCAT(t.type,' · ',t.code)", "adoption_targets":"x.name",
    "plans":"CONCAT('#',t.id,' · ',t.project)", "work_orders":"CONCAT('#',t.id,' · ',t.project)",
    "monitoring":"CONCAT('#',t.id,' · ',t.severity)",
    "applications":"CONCAT('#',t.id,' · ',t.applicant_name,'（',x.name,'）')",
    "agreements":"CASE WHEN t.id=a.id THEN CONCAT('#',t.id,' · ',a.applicant_name,'（',x.name,'）') ELSE CONCAT('#',t.id,' · 申请#',a.id,' · ',a.applicant_name,'（',x.name,'）') END",
    "treatment_plans":"CONCAT('#',t.id,' · ',t.title)",
    "irrigation_advice":"CONCAT('#',t.id,' · ',f.code,' · ',t.status)",
}
def label(key, row_id):
    labels = g.setdefault("record_labels", {})
    token = (key,row_id)
    if token not in labels:
        expression = LABEL_SELECTS.get(key)
        if not expression:
            return "#" + str(row_id)
        joins = MODULES[key].joins if key in ("adoption_targets","irrigation_advice","applications","agreements") else ""
        found = first(f"SELECT {expression} AS label FROM {key} t {joins} WHERE t.id=%s",(row_id,))
        labels[token] = found["label"] if found else "#" + str(row_id)
    return labels[token]

SEARCH_SKIP_KINDS = {"json","password","image"}

def reference_search(field):
    """Searchable SQL expression for a foreign key, using its visible label."""
    joins = MODULES[field.ref].joins.replace("t.","s.") if field.ref in MODULES else ""
    expression = LABEL_SELECTS.get(field.ref,"CONCAT('#',s.id)").replace("t.","s.")
    return f"(SELECT {expression} FROM {field.ref} s {joins} WHERE s.id=t.{field.key})"

def content_search_expressions(meta, key=""):
    """Visible record content, including labels behind foreign keys. IDs are excluded."""
    expressions = []
    for field in meta.fields:
        if field.kind in SEARCH_SKIP_KINDS:
            continue
        if key == "adoption_targets" and field.key == "name":
            expressions.append("x.name")
        elif field.ref:
            expressions.append(reference_search(field))
        elif field.kind == "bool":
            expressions.append(f"(CASE WHEN t.{field.key} THEN '是' ELSE '否' END)")
        else:
            expressions.append(f"CAST(t.{field.key} AS CHAR)")
    return expressions or ["''"]

def rendered(meta,row,summary=False):
    result = {"id":row["id"]}
    for field in meta.fields:
        if field.key not in row or (summary and field.key not in meta.summary):
            continue
        value = row[field.key]
        if value is not None and field.ref:
            value = label(field.ref,value)
        elif field.key == "role":
            value = ROLES[value]
        elif field.kind == "bool" and value is not None:
            value = "是" if value else "否"
        result[field.key] = scalar(value)
    return result

def field_spec(field, current=None, *, work_order=False, adoption_target=False):
    value = scalar(current)
    if value and field.kind == "datetime-local":
        value = str(value).replace(" ","T")[:16]
    options = []
    adoption_type = ADOPTION_TYPES.get(field.key) if adoption_target else None
    if field.ref:
        target = module(field.ref)
        select, values = source(field.ref,target)
        if adoption_type:
            select += f" AND NOT EXISTS (SELECT 1 FROM adoption_targets a WHERE a.{field.key}=t.id)"
        if field.ref=="treatment_plans":
            select += " AND t.status='已批准'"
        if field.ref=="irrigation_advice":
            select += " AND t.status='已确认' AND t.volume>0"
        if field.ref=="applications":
            select += " AND t.status='通过' AND NOT EXISTS (SELECT 1 FROM agreements z WHERE z.application_id=t.id)"
        expression = LABEL_SELECTS.get(field.ref,"CONCAT('#',t.id)")
        extra = ""
        if work_order and field.ref=="plans":
            select += " AND t.status='有效'"
            expression = "CONCAT('#',t.id,' · ',g.name,' · ',t.project)"
            extra = ",t.green_site_id,t.team_id,t.project"
        elif work_order and field.ref in ("green_sites","teams"):
            extra = ",t.organization_id"
        options = query(f"SELECT t.id AS value,{expression} AS label{extra} {select} ORDER BY t.id DESC",values)
    elif field.choices:
        options = [{"value":x,"label":ROLES.get(x,x)} for x in field.choices]
    return {"key":field.key,"label":field.label,"type":field.kind,"value":value,
            "required":not field.optional,"options":options, **({"adoption_type":adoption_type} if adoption_type else {})}

def values_for(fields, payload):
    result = {}
    for field in fields:
        value = payload.get(field.key)
        if field.kind == "bool":
            result[field.key] = bool(value in (True,1,"1","true","on"))
            continue
        if value is None or value == "":
            if not field.optional:
                raise Problem("请填写「"+field.label+"」。")
            result[field.key] = None
            continue
        try:
            if field.ref:
                value = int(str(value))
                raw_record(field.ref,value)
            elif field.choices:
                if value not in field.choices:
                    raise ValueError()
            elif field.kind == "int":
                value = int(str(value))
            elif field.kind == "number":
                value = Decimal(str(value))
                if not value.is_finite():
                    raise ValueError()
            elif field.kind == "date":
                value = date.fromisoformat(str(value))
            elif field.kind == "datetime-local":
                value = datetime.fromisoformat(str(value))
                if value.tzinfo:
                    raise ValueError()
            elif field.kind == "json":
                document = json.loads(value) if isinstance(value,str) else value
                if not isinstance(document,(dict,list)):
                    raise ValueError()
                value = json.dumps(document,ensure_ascii=False,allow_nan=False)
            elif field.kind in ("text","textarea","password","image"):
                if not isinstance(value,str) or not value.strip() or len(value)>12000:
                    raise ValueError()
                if field.kind=="image":
                    match = re.fullmatch(r"/api/photos/([0-9a-f]{32})",value)
                    if not match or not first("SELECT id FROM photos WHERE id=%s AND user_id=%s",(match[1],g.user["id"])):
                        raise ValueError()
                value = value if field.kind=="password" else value.strip()
        except (ValueError, TypeError, InvalidOperation):
            raise Problem("「"+field.label+"」的取值无效。") from None
        result[field.key] = value
    return result

def insert(key,data):
    row_id = execute(f"INSERT INTO {key} ({','.join(data)}) VALUES ({','.join(['%s']*len(data))})",list(data.values()))
    return data["id"] if data.get("id") is not None else row_id

def update(key,row_id,data):
    execute(f"UPDATE {key} SET "+",".join(name+"=%s" for name in data)+" WHERE id=%s",[*data.values(),row_id])

def audit(key,row_id,operation,data):
    safe = {k:("***" if k=="contact" else scalar(v)) for k,v in data.items() if k not in ("password","password_hash","failures","locked_until")}
    insert("audit_log",{"user_id":g.user["id"],"entity":key,"row_id":row_id,
                        "operation":operation,"changes":json.dumps(safe,ensure_ascii=False,default=str)})
