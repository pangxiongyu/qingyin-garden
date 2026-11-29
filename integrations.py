"""Map authenticated integration events into the journal and authorized business records."""
from datetime import datetime
import json
import re
from secrets import token_hex
from urllib.parse import urlsplit

from flask import g

from db.deepseek import MODEL, identify_photo
from db.ingestion import (IntakeError, MEASUREMENTS, authenticate_device, event_key, existing_event,
                          fingerprint, identifier, observed, record_event, record_moisture, telemetry)
from db.stripe_pay import api_key, stripe_session
from repository import audit, db, execute, first, insert, raw_record

CITY_TYPES = ("设施损坏","病虫害","环境卫生","其他")


def result(row, created):
    return {"id":row["id"],"created":created,"quality":row["status"],"note":row["quality_note"],
            "business_id":row["subject_id"] if row["subject_type"] != "facilities" else None}


def store_manual(key, row_id, values):
    if key=="moisture_readings":
        with db().cursor() as cursor:
            record_moisture(cursor,row_id,values["facility_id"],values["moisture"],values["forecast_rain"],
                            values["measured_at"],"人工")
        return
    if key not in ("monitoring","feedback"):
        return
    site = raw_record("green_sites",values["green_site_id"])
    stamp = values.get("monitored_at") or datetime.now()
    kind = "植保监测" if key=="monitoring" else "公众反馈"
    payload = ({"发生面积（平方米）":values["area"],"受害株数":values["affected_trees"],"危害程度":values["severity"]}
               if key=="monitoring" else {"类型":values["type"],"绿地":site["name"]})
    with db().cursor() as cursor:
        record_event(cursor,event_key("人工",kind,row_id),kind=kind,org=site["organization_id"],at=stamp,
                     payload=payload,status="待核验",note="已入库，等待业务审核。",subject=(key,row_id))


def sync_manual_review(key, row_id, status, note):
    execute("""UPDATE ingestion_events SET status=%s,quality_note=%s,reviewer_id=%s,reviewed_at=NOW()
               WHERE source='人工' AND subject_type=%s AND subject_id=%s""",
            (status,note,g.user["id"],key,row_id))


def receive_measurement(payload, token):
    device = payload.get("device_id")
    config = authenticate_device(device,token)
    external_id = identifier(payload.get("event_id"))
    metric = payload.get("metric")
    metrics = config.get("metrics")
    if not isinstance(metric,str) or metric not in MEASUREMENTS or not isinstance(metrics,list) or metric not in metrics:
        raise IntakeError("设备未获准上报该指标。",403)
    facility = first("""SELECT f.id,g.organization_id FROM facilities f JOIN green_sites g ON g.id=f.green_site_id
                       WHERE f.code=%s AND f.status<>'停用'""",(config.get("facility_code"),))
    if not facility:
        raise IntakeError("通道对应设施不存在或已停用。",404)
    at = observed(payload.get("observed_at"))
    unit = payload.get("unit")
    reading = payload.get("value")
    if not isinstance(unit,str) or len(unit)>24 or type(reading) not in (str,int,float) or len(str(reading))>80:
        raise IntakeError("读数或单位无效。")
    kind,value,status,note = telemetry(reading,unit,metric)
    normalized = {"指标":metric,"读数":value,"单位":unit,"设施编号":config["facility_code"]}
    with db().cursor() as cursor:
        return record_event(cursor,event_key("设备",device,external_id),kind=kind,org=facility["organization_id"],
                            at=at,payload=normalized,status=status,note=note,subject=("facilities",facility["id"]),
                            fingerprint_value=fingerprint(normalized|{"采集时间":at}))


def city_ticket(provider, config, payload):
    external_id = identifier(payload.get("event_id"))
    site_code = payload.get("green_site_code")
    coverage = config.get("green_sites")
    if not isinstance(site_code,str) or not isinstance(coverage,list) or site_code not in coverage:
        raise IntakeError("上报绿地不在该城管通道的管辖范围。",403)
    site = first("SELECT id,organization_id FROM green_sites WHERE code=%s",(site_code,))
    if not site:
        raise IntakeError("对应绿地不存在。",404)
    kind,location,description = (payload.get(field) for field in ("type","location","description"))
    if kind not in CITY_TYPES or not all(isinstance(value,str) and 1<=len(value.strip())<=limit
                                         for value,limit in ((location,180),(description,2000))):
        raise IntakeError("请填写有效的问题类型、地点和内容。")
    at = observed(payload.get("observed_at"),hours=7*24)
    normalized = {"site_id":site["id"],"green_site_code":site_code,"type":kind,
                  "location":location.strip(),"description":description.strip()}
    with db().cursor() as cursor:
        return record_event(cursor,event_key("城管平台",provider,external_id),kind="城管转办",
                            org=site["organization_id"],at=at,payload=normalized,status="待核验",
                            note="签名校验通过，待管理人员核验转办。",
                            fingerprint_value=fingerprint(normalized|{"采集时间":at}))


def city_status(provider, external_id):
    identifier(external_id)
    with db().cursor() as cursor:
        row = existing_event(cursor,event_key("城管平台",provider,external_id))
    if not row:
        raise IntakeError("该通道下没有此城管事件。",404)
    business = first("SELECT status,reply FROM feedback WHERE id=%s",(row["subject_id"],)) if row["subject_id"] else None
    return {"quality":row["status"],"note":row["quality_note"],"feedback":business}


def identify_monitoring(row_id):
    monitoring = raw_record("monitoring",row_id)
    image = re.fullmatch(r"/api/photos/([0-9a-f]{32})",monitoring["image"] or "")
    if not image:
        raise IntakeError("请先为该监测记录上传现场照片。",409)
    photo_id = image[1]
    key = event_key("AI识别","DeepSeek",f"{row_id}:{photo_id}:{MODEL}")
    with db().cursor() as cursor:
        previous = existing_event(cursor,key)
    if previous:
        return previous["id"]
    photo = first("SELECT mime,content FROM photos WHERE id=%s",(photo_id,))
    if not photo:
        raise IntakeError("现场照片已不可用。",404)
    findings = identify_photo(photo["mime"],photo["content"])
    site = raw_record("green_sites",monitoring["green_site_id"])
    with db().cursor() as cursor:
        row, created = record_event(cursor,key,kind="植保照片识别",org=site["organization_id"],
                                    at=datetime.now(),payload=findings,status="待核验",
                                    note="模型结果仅供复核，需人工确认可见现象。",
                                    subject=("monitoring",row_id))
    if created:
        audit("ingestion_events",row["id"],"提交 AI 识别结果",{"monitoring_id":row_id,"model":MODEL})
    return row["id"]


def review_event(row_id, row, status, note):
    if len(note)>240:
        raise IntakeError("核验说明最多 240 字。")
    changes = {"status":status,"quality_note":note,"reviewer_id":g.user["id"],"reviewed_at":datetime.now()}
    if row["source"]=="城管平台" and status=="已核验":
        data = json.loads(row["payload"])
        site = raw_record("green_sites",data["site_id"],lock=True)
        if row["organization_id"]!=site["organization_id"]:
            raise IntakeError("所属绿地已变更，请联系城管平台重新转办。",409)
        feedback_id = insert("feedback",{
            "user_id":g.user["id"],"name":"城管平台转办","contact":row["provider"],"type":data["type"],
            "location":data["location"],"description":data["description"],"green_site_id":site["id"],
            "longitude":site["longitude"],"latitude":site["latitude"],
        })
        audit("feedback",feedback_id,"城管转办",{"接入记录":row_id})
        changes.update(subject_type="feedback",subject_id=feedback_id)
    return changes


def prepare_payment(agreement_id, amount):
    if amount>0:
        execute("""INSERT INTO adoption_payments(agreement_id,order_ref,amount_minor) VALUES(%s,%s,%s)
                   ON DUPLICATE KEY UPDATE id=adoption_payments.id""",(agreement_id,token_hex(16),int(amount*100)))


def checkout(payment):
    key = api_key()
    mode = "测试" if key.startswith("sk_test_") else "正式"
    session = None
    if payment["checkout_session"]:
        if payment["checkout_mode"]!=mode:
            raise IntakeError("此订单已有其他模式的支付会话，请联系管理员核对。",409)
        session = stripe_session(payment["checkout_session"],key=key)
        if session.get("status")=="complete":
            raise IntakeError("支付会话已完成，正在等待平台核验。",409)
        if session.get("status")=="expired":
            session = None
    if session is None:
        session = stripe_session(payment["checkout_session"],payment=payment,key=key)
    url = session.get("url")
    checkout_id = session.get("id")
    address = urlsplit(url) if isinstance(url,str) else None
    if (not address or address.scheme!="https" or address.netloc!="checkout.stripe.com" or
        not isinstance(checkout_id,str) or not re.fullmatch(r"cs_(?:test|live)_[A-Za-z0-9]+",checkout_id) or
        len(checkout_id)>128 or session.get("status")!="open" or
        session.get("livemode")!=(mode=="正式") or session.get("mode")!="payment" or
        session.get("client_reference_id")!=payment["order_ref"] or
        session.get("amount_total")!=payment["amount_minor"] or session.get("currency")!=payment["currency"]):
        raise IntakeError("Stripe 未返回有效的支付会话，请联系管理员。",502)
    execute("UPDATE adoption_payments SET checkout_session=%s,checkout_mode=%s WHERE id=%s",(checkout_id,mode,payment["id"]))
    return {"checkout_url":url,"message":"已打开 Stripe 支付页面。"}


def receive_stripe(event):
    kind = event.get("type")
    if kind not in ("checkout.session.completed","checkout.session.async_payment_succeeded"):
        return None,False
    event_id = identifier(event.get("id"))
    try:
        session = event["data"]["object"]
        reference = identifier(session["metadata"]["order_ref"],"支付订单号",32)
        checkout_id = identifier(session["id"],"支付会话编号")
        at = datetime.fromtimestamp(event["created"])
        if session["object"]!="checkout.session" or session["mode"]!="payment" or type(event["livemode"]) is not bool:
            raise ValueError()
    except (TypeError,KeyError,AttributeError,ValueError,OverflowError,OSError):
        raise IntakeError("Stripe 回调结构无效。") from None
    payment = first("""SELECT p.*,x.organization_id FROM adoption_payments p JOIN agreements a ON a.id=p.agreement_id
                       JOIN applications q ON q.id=a.application_id JOIN v_adoption_objects x ON x.id=q.adoption_target_id
                       WHERE p.order_ref=%s""",(reference,))
    if payment:
        first("SELECT id FROM adoption_payments WHERE id=%s FOR UPDATE",(payment["id"],))
        payment = first("SELECT p.*, %s AS organization_id FROM adoption_payments p WHERE id=%s",
                        (payment["organization_id"],payment["id"]))
    intent = session.get("payment_intent")
    paid = session.get("payment_status")=="paid"
    mode = "正式" if event["livemode"] else "测试"
    amount,currency = session.get("amount_total"),session.get("currency")
    status,note = "待核验","平台已确认会话，仍在等待成功付款通知。"
    if (not payment or payment["checkout_session"]!=checkout_id or payment["checkout_mode"]!=mode or
        type(amount) is not int or amount!=payment["amount_minor"] or currency!=payment["currency"]):
        status,note = "异常","支付回调和本地订单、会话、币种或金额不一致。"
    elif paid:
        prior = first("SELECT order_ref FROM adoption_payments WHERE payment_intent=%s",(intent,)) if isinstance(intent,str) else None
        if (not isinstance(intent,str) or len(intent)>128 or not re.fullmatch("pi_[A-Za-z0-9]+",intent) or
            (prior and prior["order_ref"]!=reference) or
            (payment["payment_intent"] and payment["payment_intent"]!=intent)):
            status,note = "异常","付款交易编号无效或已关联其他订单。"
        else:
            status,note = "已核验","签名、会话、金额和币种均已校验，交易已入账。"
    data = {"订单号":reference,"支付会话":checkout_id,"模式":mode,"币种":currency,
            "金额（分）":amount,"付款状态":session.get("payment_status"),"交易编号":intent}
    options = {"subject":("adoption_payments",payment["id"]),"org":payment["organization_id"]} if payment else {"org":None}
    with db().cursor() as cursor:
        row,created = record_event(cursor,event_key("支付平台","Stripe",event_id),kind="认养支付回调",
                                   at=at,payload=data,status=status,note=note,
                                   fingerprint_value=fingerprint(data|{"事件类型":kind,"采集时间":at}),**options)
    if created and status=="已核验" and payment["status"]!="已支付":
        execute("""UPDATE adoption_payments SET status='已支付',payment_intent=%s,paid_at=%s WHERE id=%s""",
                (intent,at,payment["id"]))
    return row,created
