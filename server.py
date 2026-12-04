"""Scoped authentication, JSON API and static frontend for the MySQL workbench."""
import argparse
from datetime import date, datetime, timedelta
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import re
import secrets
from threading import Event, Lock, Thread
from time import monotonic
from flask import Flask, abort, g, jsonify, request, send_file, send_from_directory
from pymysql import MySQLError

from analytics import analysis, analysis_records
from catalog import ALL, FACILITY, INTERNAL, MODULES, NOTICE_ORIGINS, ORDER, PEST, PUBLIC, RESOURCE, ROLES, editable_fields
from db.core import PASSWORD_SCHEME, SIMPLE_DATA, hash_password, verify_password
from db.ingestion import IntakeError, authenticate_city
from db.weather import WeatherError, receive_sensor, weather_loop
from integrations import city_status, city_ticket, receive_measurement, result as intake_result
from operations import actions_for, create_record, edit_record, fields_for_action, perform
from repository import Problem, audit, content_search_expressions, db, execute, field_spec, first, insert, label, member, module, query, raw_record, rendered, scalar, scope, source
from workbench import chart_records, charts, handover, notifications, read_notice, unread_count

ROOT = Path(__file__).resolve().parent
COOKIE = "garden_simple_session" if SIMPLE_DATA else "garden_session"
IDLE = 1800
LIFETIME = 28800
PENDING_ORDER_FILTER = " AND t.status IN ('待派单','已派单','作业中','已完工')"
REPORTS = {
    "v_resource_annual": ("年度绿地与古树资源",RESOURCE,"built_year grade sites area ancient_count"),
    "v_ancient_health": ("古树健康档案",RESOURCE,"code species age protection health site restorations"),
    "v_plant_inventory": ("植物配置统计",RESOURCE,"site species quantity area growth"),
    "v_order_performance": ("工单工时与验收",ORDER,"site team project status due_at actual_hours"),
    "v_team_performance": ("班组完工考核",ORDER,"team month orders finished accepted completion_rate avg_hours"),
    "v_material_cost": ("工单物料成本",ORDER,"work_order_id material quantity cost"),
    "v_pest_trend": ("病虫害发生趋势",PEST,"site pest month observations affected_area affected_trees"),
    "v_pest_annual": ("年度病虫害与防治汇总",PEST,"report_year site pest observations affected_area affected_trees treatment_count cost"),
    "v_treatment_effect": ("防治效果与投入",PEST,"site pest method treated_at earliest_review latest_review effect cost"),
    "v_pest_alerts": ("植保预警明细",PEST,"site title severity created_at"),
    "v_facility_water": ("设施月度用水",FACILITY,"facility_id site month volume recycled"),
    "v_site_water": ("绿地再生水替代率",FACILITY,"site month volume recycled recycled_rate"),
    "v_facility_repair": ("设施巡检维修",FACILITY,"site code status problem handling completed_at cost"),
    "v_irrigation_execution": ("灌溉建议与执行对账",FACILITY,"advice_number code status confirmed_at suggested_volume volume water_source started_at volume_difference"),
    "v_public_agreements": ("认养公开公示",PUBLIC,"name object_type amount years cycle published_at"),
    "v_fulfillment_progress": ("认养履约进度",PUBLIC,"name cycle signed_at total_periods completed_periods overdue_periods"),
    "v_feedback_progress": ("公众反馈办理进度",PUBLIC,"site type location status action_count reply"),
}
COLUMN_NAMES = dict(item.split(":") for item in (
    "built_year:建成／认定年份 grade:养护等级 sites:绿地数 area:面积（㎡） ancient_count:认定古树数 species:树种 age:树龄 protection:保护等级 health:生长状况 "
    "site:绿地 restorations:复壮次数 code:编号 quantity:数量 growth:状态 team:班组 project:项目 status:状态 due_at:要求完成 "
    "actual_hours:实际工时 month:月份 orders:工单数 finished:已完工 accepted:已验收 completion_rate:完成率（%） avg_hours:平均工时 "
    "work_order_id:工单号 material:物料 cost:成本 pest:病虫害 observations:监测数 affected_area:发生面积 affected_trees:株数 "
    "method:方法 treated_at:防治时间 earliest_review:最早复核 latest_review:最晚复核 effect:效果 title:内容 severity:危害程度 "
    "created_at:登记时间 facility_id:设施编号 volume:用水量（m³） recycled:再生水（m³） recycled_rate:替代率（%） problem:故障 "
    "handling:处理方式 completed_at:完成时间 name:对象 object_type:对象类型 amount:金额 years:年限 cycle:周期 published_at:公示时间 "
    "signed_at:签订时间 total_periods:总期次 completed_periods:已完成期次 overdue_periods:欠履约期次 "
    "type:反馈类型 location:位置 action_count:处理记录数 reply:回复 report_year:监测年份 treatment_count:防治次数 "
    "advice_number:建议编号 confirmed_at:确认时间 suggested_volume:建议用水（m³） water_source:实际水源 "
    "started_at:实际开始时间 volume_difference:实际减建议（m³）"
).split())

def clean_rows(rows):
    return [{k:scalar(v) for k,v in row.items()} for row in rows]

def create_app():
    try:
        from db.core import connect as _connect
        from db.demo_samples import sync_agreement_ids
        with _connect(admin=True) as _conn, _conn.cursor() as _cur:
            sync_agreement_ids(_cur)
            _conn.commit()
    except Exception:
        pass
    app = Flask(__name__,static_folder=None)
    app.config["MAX_CONTENT_LENGTH"] = 4*1024*1024
    sessions = {}
    lock = Lock()
    notice_lock = Lock()
    last_refresh = [0.0]

    def ticket():
        return sha256(request.cookies.get(COOKIE,"").encode()).digest()

    def sign_in(user):
        now,key = monotonic(),secrets.token_urlsafe(40)
        with lock:
            sessions.pop(ticket(),None)
            stale = [k for k,(_,idle,end) in sessions.items() if min(idle,end)<=now]
            for k in stale:
                del sessions[k]
            sessions[sha256(key.encode()).digest()] = (user["id"],now+IDLE,now+LIFETIME)
        response = jsonify(message="已登录")
        response.set_cookie(COOKIE,key,max_age=LIFETIME,httponly=True,samesite="Strict",secure=request.is_secure)
        return response

    @app.before_request
    def identify():
        if not request.path.startswith("/api/"):
            return
        if request.method in ("POST","PUT","DELETE"):
            if request.headers.get("Origin") not in (None,request.host_url.rstrip("/")):
                raise Problem("请从系统页面提交操作。",403)
            if request.path!="/api/photos" and not request.is_json:
                raise Problem("请提交 JSON 数据。",415)
        if (request.path in ("/api/health","/api/public","/api/sensors/moisture") or
            request.endpoint in ("ingest_device","ingest_city","ingest_city_status")):
            return
        g.user = None
        now,key = monotonic(),ticket()
        with lock:
            uid,idle,end = sessions.get(key,(None,0,0))
            if uid and min(idle,end)>now:
                sessions[key] = (uid,now+IDLE,end)
            else:
                uid = None
                sessions.pop(key,None)
        if uid:
            g.user = first("SELECT id,username,name,role,organization_id,team_id FROM users WHERE id=%s AND is_active",(uid,))
        if not g.user and request.path not in ("/api/bootstrap","/api/login","/api/logout"):
            raise Problem("请先登录。",401)

    @app.after_request
    def headers(response):
        if request.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "same-origin"
        return response

    @app.teardown_appcontext
    def cleanup(_exc):
        connection = g.pop("connection",None)
        if connection:
            connection.close()

    @app.errorhandler(Problem)
    def problem(error):
        return jsonify(error=error.message),error.status

    @app.errorhandler(WeatherError)
    def weather_problem(error):
        return jsonify(error=str(error)),error.status

    @app.errorhandler(IntakeError)
    def intake_problem(error):
        return jsonify(error=str(error)),error.status

    @app.errorhandler(MySQLError)
    def sql_error(error):
        code = error.args[0]
        if code==1644:
            return jsonify(error=str(error.args[1])),409
        if code in (1217,1451):
            return jsonify(error="已有业务记录引用此项，无法删除。"),409
        if code in (1062,1406,1452,1264,1366,3819,4025):
            return jsonify(error="保存失败。请核对编号唯一性、关联记录及取值范围。"),409
        if code in (1205,1213):
            return jsonify(error="记录正在更新，请重试。"),409
        app.logger.error("Database operation failed",exc_info=error)
        return jsonify(error="暂时无法访问数据库。"),503

    def data():
        value = request.get_json()
        if not isinstance(value,dict):
            raise Problem("表单格式不正确。")
        return value

    @app.get("/api/health")
    def health():
        first("SELECT id FROM green_sites LIMIT 1")
        return jsonify(service="urban-garden-simple" if SIMPLE_DATA else "urban-garden",ready=True)

    @app.get("/api/bootstrap")
    def bootstrap():
        u = g.user
        return jsonify(user={**u,"role_label":ROLES[u["role"]]} if u else None,
                       date=date.today().isoformat(),
                       modules=[{"id":k,"label":m.label,"group":m.group} for k,m in MODULES.items() if u and member(m.roles)])

    @app.post("/api/login")
    def login():
        name,password = data().get("username"),data().get("password")
        if not isinstance(name,str) or not isinstance(password,str) or len(name)>60 or len(password)>128:
            raise Problem("账号或密码错误。",401)
        user = first("SELECT * FROM users WHERE username=%s AND is_active FOR UPDATE",(name.strip(),))
        if not user:
            raise Problem("账号或密码错误。",401)
        now = datetime.now()
        if user["locked_until"] and user["locked_until"]>now:
            raise Problem("账号暂时锁定，请在 15 分钟后重试。",429)
        if not verify_password(password,user["password_hash"]):
            failures = (0 if user["locked_until"] else user["failures"])+1
            execute("UPDATE users SET failures=%s,locked_until=%s WHERE id=%s",
                    (failures,now+timedelta(minutes=15) if failures>=5 else None,user["id"]))
            db().commit()
            raise Problem("账号或密码错误。",401)
        password_hash = user["password_hash"]
        if not password_hash.startswith(PASSWORD_SCHEME):
            password_hash = hash_password(password)
        execute("UPDATE users SET failures=0,locked_until=NULL,password_hash=%s WHERE id=%s",(password_hash,user["id"]))
        db().commit()
        return sign_in(user)

    @app.post("/api/logout")
    def logout():
        with lock:
            sessions.pop(ticket(),None)
        response = jsonify(message="已退出")
        response.delete_cookie(COOKIE)
        return response

    @app.get("/api/modules/<key>")
    def records(key):
        meta = module(key)
        page = max(1,request.args.get("page",1,type=int))
        select,params = source(key,meta)
        pending_orders = key=="work_orders" and request.args.get("preset")=="queue"
        if pending_orders:
            select += PENDING_ORDER_FILTER
        q = request.args.get("q","").strip()[:80]
        mode = request.args.get("mode","")
        pest_search = meta.group == "病虫害防治"
        selected = request.args.get("status","")
        status_field = next((f for f in meta.fields if f.key=="status"),None)
        statuses = []
        if status_field:
            statuses = [r["status"] for r in query(f"SELECT DISTINCT t.status {select} ORDER BY t.status",params)]
            if selected:
                select += " AND t.status=%s"
                params = [*params,selected]
        if q:
            if pest_search and mode in ("id","content"):
                if mode == "id":
                    number = q[1:] if q.startswith("#") else q
                    try:
                        row_id = int(number)
                    except ValueError:
                        select += " AND FALSE"
                    else:
                        select += " AND t.id=%s"
                        params = [*params,row_id]
                else:
                    select += " AND CONCAT_WS(' ',"+",".join(content_search_expressions(meta,key))+") LIKE %s"
                    params = [*params,"%"+q+"%"]
            else:
                search_keys = [f.key for f in meta.fields if f.key in meta.summary and not f.ref and f.key!="name"]
                search = ["CAST(t.id AS CHAR)",*["t."+item for item in search_keys]]
                if "name" in meta.summary:
                    search.append("x.name" if key=="adoption_targets" else "t.name")
                select += " AND CONCAT_WS(' ',"+",".join(search)+") LIKE %s"
                params = [*params,"%"+q+"%"]
        count = first(f"SELECT COUNT(*) AS total {select}",params)["total"]
        size = min(12,max(1,request.args.get("size",12,type=int)))
        page = min(page,max(1,(count+size-1)//size))
        extra = ",x.name" if key=="adoption_targets" else ""
        order = "t.due_at,t.id" if pending_orders else meta.order
        rows = query(f"SELECT t.*{extra} {select} ORDER BY {order} LIMIT %s OFFSET %s",
                     [*params,size,(page-1)*size])
        definitions = {f.key:f for f in meta.fields}
        return jsonify(label=meta.label,columns=[{"key":i,"label":definitions[i].label} for i in meta.summary],
                       rows=[rendered(meta,r,True) for r in rows],total=count,page=page,size=size,statuses=statuses,
                       can_create=member(meta.create))

    @app.get("/api/modules/<key>/<int:row_id>")
    def detail(key,row_id):
        meta = module(key)
        row = raw_record(key,row_id)
        definitions = {f.key:f for f in meta.fields}
        fields = rendered(meta,row)
        title = label(key,row_id)
        events = clean_rows(query("""SELECT operation,created_at FROM audit_log
                     WHERE entity=%s AND row_id=%s ORDER BY id DESC LIMIT 16""",(key,row_id)))
        related = []
        if key=="notices":
            origin=NOTICE_ORIGINS[row["kind"]]
            related.append({"module":origin,"id":row["source_id"],"label":"查看原始"+MODULES[origin].label})
        if key=="work_orders" and row["rework_of_id"]:
            related.append({"module":key,"id":row["rework_of_id"],"label":"查看返工来源"})
        if key=="agreements":
            related.append({"module":"applications","id":row["application_id"],"label":"查看认养申请"})
        if key=="ingestion_events" and row["subject_type"] and member(MODULES[row["subject_type"]].roles):
            related.append({"module":row["subject_type"],"id":row["subject_id"],"label":"查看关联业务记录"})
        if key in ("monitoring","moisture_readings","feedback","facilities") and member(MODULES["ingestion_events"].roles):
            select, params = source("ingestion_events",MODULES["ingestion_events"])
            for item in query(f"""SELECT t.id,t.source,t.kind {select} AND t.subject_type=%s AND t.subject_id=%s
                                  ORDER BY t.id DESC LIMIT 5""",[*params,key,row_id]):
                related.append({"module":"ingestion_events","id":item["id"],"label":f"{item['source']} · {item['kind']}"})
        create_related = []
        if key in ("monitoring","treatment_plans","treatments","irrigation_advice","irrigation",
                   "moisture_readings","facilities","applications","agreements","fulfillments"):
            related, create_related = workflow_links(key,row,related)
        return jsonify(label=meta.label,title=title,fields=[{"key":k,"label":definitions[k].label,"value":v,"type":definitions[k].kind}
                       for k,v in fields.items() if k!="id"],
                       actions=[{"id":a[0],"label":a[1]} for a in actions_for(key,row)],can_edit=member(meta.update),
                       events=events,related=related,create_related=create_related)

    def workflow_links(key,row,related):
        create_related = []
        if key=="monitoring":
            if row["status"]=="已审核" and member(MODULES["treatment_plans"].create):
                create_related.append({"module":"treatment_plans","label":"编制防治方案"})
            for item in query("SELECT id FROM treatment_plans WHERE monitoring_id=%s ORDER BY id DESC LIMIT 5",(row["id"],)):
                related.append({"module":"treatment_plans","id":item["id"],"label":"查看防治方案 #"+str(item["id"])})
        elif key=="treatment_plans":
            related.append({"module":"monitoring","id":row["monitoring_id"],"label":"查看监测依据"})
            if row["status"]=="已批准" and member(MODULES["treatments"].create):
                create_related.append({"module":"treatments","label":"登记防治执行"})
            done=first("SELECT id FROM treatments WHERE plan_id=%s",(row["id"],))
            if done:
                related.append({"module":"treatments","id":done["id"],"label":"查看实际防治"})
        elif key=="treatments" and row["plan_id"]:
            related.append({"module":"treatment_plans","id":row["plan_id"],"label":"查看来源防治方案"})
        elif key=="irrigation_advice":
            related.append({"module":"moisture_readings","id":row["moisture_reading_id"],"label":"查看墒情依据"})
            if row["status"]=="已确认" and row["volume"]>0 and member(MODULES["irrigation"].create):
                create_related.append({"module":"irrigation","label":"登记实际灌溉"})
            done=first("SELECT id,volume FROM irrigation WHERE advice_id=%s",(row["id"],))
            if done:
                related.append({"module":"irrigation","id":done["id"],"label":f"查看实际灌溉（{done['volume']} m³）"})
        elif key=="irrigation" and row["advice_id"]:
            related.append({"module":"irrigation_advice","id":row["advice_id"],"label":"查看来源灌溉建议"})
        elif key=="moisture_readings":
            advice=first("SELECT id FROM irrigation_advice WHERE moisture_reading_id=%s",(row["id"],))
            if advice:
                related.append({"module":"irrigation_advice","id":advice["id"],"label":"查看生成的灌溉建议"})
        elif key=="facilities":
            reading=first("SELECT id FROM moisture_readings WHERE facility_id=%s ORDER BY measured_at DESC LIMIT 1",(row["id"],))
            if reading:
                related.append({"module":"moisture_readings","id":reading["id"],"label":"查看最新墒情"})
        elif key=="applications":
            signed=first("SELECT id FROM agreements WHERE application_id=%s",(row["id"],))
            if signed:
                related.append({"module":"agreements","id":signed["id"],"label":"查看认养协议 #"+str(signed["id"])})
            elif row["status"]=="通过" and member(MODULES["agreements"].create):
                create_related.append({"module":"agreements","label":"签订认养协议"})
        elif key=="agreements":
            if member(MODULES["fulfillments"].create):
                create_related.append({"module":"fulfillments","label":"登记认养履约"})
            for item in query("SELECT id,period FROM fulfillments WHERE agreement_id=%s ORDER BY period DESC LIMIT 5",(row["id"],)):
                related.append({"module":"fulfillments","id":item["id"],"label":f"查看第 {item['period']} 期履约"})
        elif key=="fulfillments":
            related.append({"module":"agreements","id":row["agreement_id"],"label":"查看认养协议 #"+str(row["agreement_id"])})
        return related,create_related

    @app.get("/api/modules/<key>/form")
    def creation_form(key):
        if not member(module(key).create):
            raise Problem("当前账号无权新增。",403)
        preset = {}
        source_id = request.args.get("source",type=int)
        if source_id and key=="treatment_plans":
            monitoring = raw_record("monitoring",source_id)
            if monitoring["status"]!="已审核":
                raise Problem("监测须通过审核。",409)
            preset={"monitoring_id":source_id}
        elif source_id and key=="treatments":
            plan = raw_record("treatment_plans",source_id)
            if plan["status"]!="已批准":
                raise Problem("方案须已批准且尚未执行。",409)
            monitoring = raw_record("monitoring",plan["monitoring_id"])
            site = raw_record("green_sites",monitoring["green_site_id"])
            preset={"plan_id":source_id,"monitoring_id":plan["monitoring_id"],"method":plan["method"],
                    "organization_id":site["organization_id"]}
        elif source_id and key=="irrigation":
            advice = raw_record("irrigation_advice",source_id)
            if advice["status"]!="已确认" or advice["volume"]<=0:
                raise Problem("需要已确认、未执行的有效建议。",409)
            measurement=raw_record("moisture_readings",advice["moisture_reading_id"])
            preset={"advice_id":source_id,"facility_id":measurement["facility_id"]}
        elif source_id and key=="agreements":
            application = raw_record("applications",source_id)
            if application["status"]!="通过":
                raise Problem("认养申请须先通过审核。",409)
            if first("SELECT id FROM agreements WHERE application_id=%s",(source_id,)):
                raise Problem("该认养申请已签订协议。",409)
            preset={"application_id":source_id}
        elif source_id and key=="fulfillments":
            raw_record("agreements",source_id)
            preset={"agreement_id":source_id}
        return jsonify(fields=[{**field_spec(f,preset.get(f.key),work_order=key=="work_orders",adoption_target=key=="adoption_targets"),"locked":f.key in preset}
                               for f in editable_fields(key)])

    @app.get("/api/modules/<key>/<int:row_id>/form")
    def edit_form(key,row_id):
        if not member(module(key).update):
            raise Problem("当前账号无权编辑。",403)
        row = raw_record(key,row_id)
        return jsonify(fields=[field_spec(f,row.get(f.key)) for f in editable_fields(key)])

    @app.get("/api/modules/<key>/<int:row_id>/actions/<action>")
    def action_form(key,row_id,action):
        row = raw_record(key,row_id)
        item = next((a for a in actions_for(key,row) if a[0]==action),None)
        if not item:
            raise Problem("该操作不可用。",403)
        hints = {
            "identify":"确认后会把这张监测照片发送至 DeepSeek。请仅提交植被照片，识别结果需要人工核验。",
        }
        return jsonify(label=item[1],hint=hints.get(action),fields=[
            field_spec(f,row.get(f.key) if action in ("propose","access","assign_role") else None)
            for f in fields_for_action(key,item)])

    @app.post("/api/modules/<key>")
    def create(key):
        row_id = create_record(key,data())
        db().commit()
        return jsonify(id=row_id,message="已新增"),201

    @app.put("/api/modules/<key>/<int:row_id>")
    def edit(key,row_id):
        edit_record(key,row_id,data())
        db().commit()
        return jsonify(message="已保存")

    @app.post("/api/modules/<key>/<int:row_id>/actions/<action>")
    def act(key,row_id,action):
        result = perform(key,row_id,action,data())
        db().commit()
        result.setdefault("message","操作已完成")
        return jsonify(result)

    @app.post("/api/sensors/moisture")
    def sensor_moisture():
        scheme, _, token = request.headers.get("Authorization","").partition(" ")
        if scheme.lower()!="bearer" or not token:
            raise WeatherError("设备认证失败。",401)
        row_id, created = receive_sensor(data(),token)
        return jsonify(id=row_id,created=created),201 if created else 200

    @app.post("/api/ingestion/devices")
    def ingest_device():
        scheme, _, token = request.headers.get("Authorization","").partition(" ")
        if scheme.lower()!="bearer" or not token:
            raise IntakeError("设备认证失败。",401)
        row, created = receive_measurement(data(),token)
        db().commit()
        return jsonify(intake_result(row,created)),201 if created else 200

    def authorized_city(provider):
        return authenticate_city(provider,request.headers.get("X-Garden-Timestamp",""),
                                 request.headers.get("X-Garden-Signature",""),request.method,request.path,
                                 request.get_data(cache=True))

    @app.post("/api/ingestion/city/<provider>")
    def ingest_city(provider):
        configuration = authorized_city(provider)
        row, created = city_ticket(provider,configuration,data())
        db().commit()
        return jsonify(intake_result(row,created)),201 if created else 200

    @app.get("/api/ingestion/city/<provider>/<external_id>")
    def ingest_city_status(provider,external_id):
        authorized_city(provider)
        return jsonify(city_status(provider,external_id))

    @app.post("/api/photos")
    def upload_photo():
        if not member("admin crew pest"):
            raise Problem("当前账号无权上传现场照片。",403)
        upload = request.files.get("photo")
        if not upload:
            raise Problem("请选择照片。")
        body=upload.stream.read(3*1024*1024+1)
        if len(body)>3*1024*1024:
            raise Problem("照片不能超过 3 MB。")
        mime = ("image/png" if body.startswith(b"\x89PNG\r\n\x1a\n") else
                "image/jpeg" if body.startswith(b"\xff\xd8\xff") else
                "image/webp" if body.startswith(b"RIFF") and body[8:12]==b"WEBP" else "")
        if not mime:
            raise Problem("仅接受 PNG、JPEG 或 WebP 照片。")
        photo_id = secrets.token_hex(16)
        insert("photos",{"id":photo_id,"user_id":g.user["id"],"mime":mime,"content":body})
        db().commit()
        return jsonify(path="/api/photos/"+photo_id)

    @app.get("/api/photos/<photo_id>")
    def photo(photo_id):
        if not re.fullmatch("[0-9a-f]{32}",photo_id):
            raise Problem("未找到照片。",404)
        photo = first("SELECT user_id,mime,content FROM photos WHERE id=%s",(photo_id,))
        if not photo:
            raise Problem("未找到照片。",404)
        if not member("admin") and g.user["id"]!=photo["user_id"]:
            path = "/api/photos/"+photo_id
            visible=False
            for key,column in (("work_logs","photo"),("monitoring","image")):
                if member(MODULES[key].roles):
                    select,params=source(key,MODULES[key])
                    visible=visible or bool(first(f"SELECT t.id {select} AND t.{column}=%s",[*params,path]))
            if not visible:
                raise Problem("未找到照片。",404)
        return send_file(BytesIO(photo["content"]),mimetype=photo["mime"])

    @app.get("/api/dashboard")
    def dashboard():
        if member(INTERNAL) and monotonic()-last_refresh[0]>50 and notice_lock.acquire(False):
            try:
                execute("CALL refresh_notices()")
                db().commit()
                last_refresh[0]=monotonic()
            finally:
                notice_lock.release()
        overview = []
        for key, title, extra in (
            ("green_sites","绿地台账",""),("work_orders","待处理工单",PENDING_ORDER_FILTER),
            ("monitoring","待审核监测"," AND t.status='待审核'"),("facilities","故障设施"," AND t.status='故障'"),
            ("applications","认养申请",""),("feedback","待办公众反馈"," AND t.status<>'已办结'"),
        ):
            meta=MODULES[key]
            if member(meta.roles):
                select,params=source(key,meta)
                overview.append({"id":key,"label":title,"n":first("SELECT COUNT(*) AS n "+select+extra,params)["n"]})
        work=[]
        today=[]
        queue=[]
        trend=[]
        if member(ORDER):
            select,params=source("work_orders",MODULES["work_orders"])
            projection = f"SELECT t.id,t.project,t.status,t.due_at,g.name AS site {select}"
            work=clean_rows(query(projection+" ORDER BY t.due_at DESC LIMIT 5",params))
            today=clean_rows(query(projection+""" AND t.status<>'已作废' AND t.due_at>=CURRENT_DATE
                     AND t.due_at<CURRENT_DATE+INTERVAL 1 DAY ORDER BY t.due_at,t.id LIMIT 4""",params))
            queue=clean_rows(query(projection+PENDING_ORDER_FILTER+" ORDER BY t.due_at,t.id LIMIT 4",params))
            rows=query(f"""SELECT DATE(t.due_at) AS day,COUNT(*) AS orders,SUM(t.status='已验收') AS accepted {select}
                 AND t.due_at>=CURRENT_DATE-INTERVAL 6 DAY AND t.due_at<CURRENT_DATE+INTERVAL 1 DAY
                 GROUP BY DATE(t.due_at)""",params)
            by_day={r["day"]:r for r in rows}
            trend=clean_rows([by_day.get(day,{"day":day,"orders":0,"accepted":0})
                              for day in (date.today()-timedelta(days=i) for i in range(6,-1,-1))])
        notes=[]
        if member(MODULES["notices"].roles):
            select,params=source("notices",MODULES["notices"])
            notes=clean_rows(query(f"SELECT t.id,t.kind,t.title,t.created_at {select} AND t.resolved_at IS NULL ORDER BY t.id DESC LIMIT 4",params))
        return jsonify(metrics=overview,orders=work,notices=notes,trend=trend,today=today,queue=queue,
                       can_create_orders=member(MODULES["work_orders"].create),unread=unread_count())

    @app.get("/api/charts")
    def operational_charts():
        return jsonify(charts(request.args.get("days",30,type=int)))

    @app.get("/api/charts/<chart_id>/records")
    def operational_chart_records(chart_id):
        return jsonify(chart_records(chart_id,request.args.get("category",""),
                       request.args.get("days",30,type=int),request.args.get("page",1,type=int)))

    @app.get("/api/analysis")
    def visual_analysis():
        return jsonify(analysis(request.args.get("days",30,type=int), request.args.get("district",""),
                                request.args.get("source","")))

    @app.get("/api/analysis/<chart_id>/records")
    def visual_analysis_records(chart_id):
        return jsonify(analysis_records(chart_id, request.args.get("category",""), request.args.get("days",30,type=int),
                                        request.args.get("district",""), request.args.get("source",""),
                                        request.args.get("page",1,type=int)))

    @app.get("/api/handover")
    def shift_handover():
        return jsonify(handover(preview=request.args.get("preview")=="1"))

    @app.get("/api/notifications")
    def inbox():
        return jsonify(notifications(request.args.get("filter","all"),request.args.get("page",1,type=int)))

    @app.get("/api/notifications/unread")
    def inbox_unread():
        module("notices")
        return jsonify(unread=unread_count())

    @app.post("/api/notifications/<int:row_id>/read")
    def mark_notice(row_id):
        read_notice(row_id)
        db().commit()
        return jsonify(unread=unread_count())

    @app.get("/api/reports")
    def reports():
        return jsonify([{"id":k,"label":v[0]} for k,v in REPORTS.items() if member(v[1])])

    @app.get("/api/reports/<key>")
    def report(key):
        spec = REPORTS.get(key)
        if not spec or not member(spec[1]):
            raise Problem("当前账号无权访问统计。",403)
        title,_,names=spec
        cols = names.split()
        if key=="v_public_agreements":
            where,params="TRUE",[]
        else:
            owner="user_id" if key in ("v_fulfillment_progress","v_feedback_progress") else ""
            team="team_id" if key in ("v_order_performance","v_team_performance","v_material_cost") else ""
            where,params=scope("organization_id",owner,team)
        page = max(1,request.args.get("page",1,type=int))
        query_total = first(f"SELECT COUNT(*) AS n FROM {key} WHERE {where}",params)["n"]
        size=min(20,max(1,request.args.get("size",20,type=int)))
        page=min(page,max(1,(query_total+size-1)//size))
        order=", ".join(cols)
        rows=query(f"SELECT {','.join(cols)} FROM {key} WHERE {where} ORDER BY {order} LIMIT %s OFFSET %s",[*params,size,(page-1)*size])
        return jsonify(label=title,columns=[{"key":c,"label":COLUMN_NAMES[c]} for c in cols],rows=clean_rows(rows),page=page,total=query_total,size=size)

    @app.get("/api/public")
    def public():
        return jsonify(sites=clean_rows(query("SELECT id,name,type,area,district,grade,longitude,latitude FROM green_sites ORDER BY district,name")),
                       targets=clean_rows(query("SELECT id,name,object_type FROM v_adoption_objects ORDER BY object_type,name")),
                       agreements=clean_rows(query("SELECT * FROM v_public_agreements ORDER BY published_at DESC")))

    @app.get("/")
    def home():
        return send_from_directory(ROOT/"web","welcome.html")

    @app.get("/workspace/")
    def workspace():
        return send_from_directory(ROOT/"web","index.html")

    @app.get("/<path:asset>")
    def static(asset):
        if asset.startswith("api/"):
            abort(404)
        return send_from_directory(ROOT/"web",asset,mimetype="image/webp" if asset.endswith(".webp") else None)

    return app

if __name__=="__main__":
    args=argparse.ArgumentParser()
    args.add_argument("--port",type=int,default=8767)
    app=create_app()
    weather_codes={code.strip() for code in os.getenv("GARDEN_WEATHER_FACILITIES","").split(",") if code.strip()}
    stop=Event()
    if weather_codes:
        try:
            minutes=int(os.getenv("GARDEN_WEATHER_SYNC_MINUTES","60"))
            if minutes<5:
                raise ValueError
        except ValueError:
            args.error("GARDEN_WEATHER_SYNC_MINUTES 须为至少 5 分钟的整数")
        Thread(target=weather_loop,args=(weather_codes,minutes,stop,app.logger),daemon=True).start()
    try:
        app.run(host="127.0.0.1",port=args.parse_args().port,threaded=True)
    finally:
        stop.set()
