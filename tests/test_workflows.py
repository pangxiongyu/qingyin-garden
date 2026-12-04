"""Run with python -m tests.verify against a disposable MySQL instance."""
import base64
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import hmac
from io import BytesIO
import json
import os
from time import time
from threading import Event, Thread
import unittest
from unittest.mock import patch
from pymysql import MySQLError

from db.core import PASSWORD_SCHEME, connect, transaction, verify_password
from db.demo_samples import DRIP_CODE, IMPORT_ACTION, SITE_CODE, SITE_NAME, add_demo_samples
from db.repair_demo import repair_demo
from server import create_app

PASSWORD = "Garden2026!"

def at(delta=timedelta()):
    return (datetime.now()+delta).replace(microsecond=0).isoformat()

class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.client=create_app().test_client()

    def login(self,user,password=PASSWORD):
        return self.client.post("/api/login",json={"username":user,"password":password})

    def sign_in(self, user):
        result = self.login(user)
        self.assertEqual(result.status_code,200,result.json)

    def add(self,key,data,status=201):
        result=self.client.post("/api/modules/"+key,json=data)
        self.assertEqual(result.status_code,status,result.json)
        return result.json.get("id")

    def action(self,key,record,verb,data=None,status=200):
        result=self.client.post(f"/api/modules/{key}/{record}/actions/{verb}",json=data or {})
        self.assertEqual(result.status_code,status,result.json)
        return result.json

    def sql(self,statement,args=()):
        with connect() as con,con.cursor() as cur:
            cur.execute(statement,args)
            return cur.fetchall()

    def test_device_channels_keep_quality_and_reject_conflicting_replays(self):
        token = "d"*48
        configs = {"air-1":{"secret":token,"facility_code":"SS-001","metrics":["air_humidity"]},
                   "water-2":{"secret":"w"*48,"facility_code":"SS-007","metrics":["water_flow"]}}
        path = "/api/ingestion/devices"
        stamp = datetime.now(timezone.utc).isoformat()
        payload = {"device_id":"air-1","event_id":"air-reading-1","observed_at":stamp,
                   "metric":"air_humidity","value":42,"unit":"%"}
        headers = {"Authorization":"Bearer "+token}
        with patch.dict(os.environ,{"GARDEN_DEVICE_CHANNELS":json.dumps(configs)}):
            self.assertEqual(self.client.post(path,json=payload).status_code,401)
            self.assertEqual(self.client.post(path,json={**payload,"metric":"water_flow"},headers=headers).status_code,403)
            response = self.client.post(path,json=payload,headers=headers)
            self.assertEqual(response.status_code,201,response.json)
            reading = response.json
            self.assertEqual(reading["quality"],"已核验")
            repeated = self.client.post(path,json=payload,headers=headers)
            self.assertEqual((repeated.status_code,repeated.json["id"]),(200,reading["id"]))
            self.assertEqual(self.client.post(path,json={**payload,"value":43},headers=headers).status_code,409)
            abnormal = self.client.post(path,json={**payload,"event_id":"air-reading-2","value":101},headers=headers)
            self.assertEqual((abnormal.status_code,abnormal.json["quality"]),(201,"异常"))
            flow = self.client.post(path,json={**payload,"device_id":"water-2","event_id":"meter-reading-1",
                                    "metric":"water_flow","value":"4.2","unit":"m³/h"},
                                    headers={"Authorization":"Bearer "+"w"*48})
            self.assertEqual((flow.status_code,flow.json["quality"]),(201,"已核验"))
        self.sign_in("manager")
        self.assertEqual(self.client.get(f"/api/modules/ingestion_events/{reading['id']}").status_code,200)
        self.assertEqual(self.client.get(f"/api/modules/ingestion_events/{flow.json['id']}").status_code,404)

    def test_city_ticket_verifies_signature_and_links_feedback_after_review(self):
        secret = "c"*48
        config = json.dumps({"city-test":{"secret":secret,"green_sites":["GD-001"]},
                             "other-city":{"secret":"z"*48,"green_sites":["GD-001"]}})
        path = "/api/ingestion/city/city-test"
        payload = {"event_id":"city-case-1","green_site_code":"GD-001","type":"设施损坏",
                   "location":"公园东侧","description":"发现试验线路标志松动。",
                   "observed_at":datetime.now(timezone.utc).isoformat()}
        raw = json.dumps(payload).encode()

        def signed(method, url, body=b"", offset=0, key=secret):
            stamp = str(int(time())+offset)
            signature = hmac.digest(key.encode(),f"{stamp}\n{method}\n{url}\n".encode()+body,"sha256").hex()
            return {"X-Garden-Timestamp":stamp,"X-Garden-Signature":signature}

        with patch.dict(os.environ,{"GARDEN_CITY_CHANNELS":config}):
            self.assertEqual(self.client.post(path,data=raw,content_type="application/json").status_code,401)
            expired = self.client.post(path,data=raw,content_type="application/json",headers=signed("POST",path,raw,-360))
            self.assertEqual(expired.status_code,401)
            new = self.client.post(path,data=raw,content_type="application/json",headers=signed("POST",path,raw))
            self.assertEqual((new.status_code,new.json["quality"]),(201,"待核验"))
            retry = self.client.post(path,data=raw,content_type="application/json",headers=signed("POST",path,raw))
            self.assertEqual((retry.status_code,retry.json["id"]),(200,new.json["id"]))
            self.sign_in("manager")
            event_id = new.json["id"]
            review = self.action("ingestion_events",event_id,"quality_review",{"status":"已核验","note":"绿地与来件相符。"})
            feedback_id = self.sql("SELECT subject_id FROM ingestion_events WHERE id=%s",(review["id"],))[0]["subject_id"]
            self.action("feedback",feedback_id,"receive",{"note":"转给园林运维核查。"})
            self.action("feedback",feedback_id,"resolve",{"reply":"已在现场固定标志。"})
            check = path+"/city-case-1"
            read = self.client.get(check,headers=signed("GET",check))
            self.assertEqual(read.json["feedback"],{"status":"已办结","reply":"已在现场固定标志。"})
            other = "/api/ingestion/city/other-city/city-case-1"
            self.assertEqual(self.client.get(other,headers=signed("GET",other,key="z"*48)).status_code,404)
            self.sign_in("public")
            self.assertEqual(self.client.get(f"/api/modules/feedback/{feedback_id}").status_code,404)

    def test_ai_results_coexist_with_manual_records_and_need_review(self):
        self.sign_in("pest")
        upload = self.client.post("/api/photos",data={"photo":(BytesIO(b"\x89PNG\r\n\x1a\n example"),"example.png")})
        record = self.add("monitoring",{"green_site_id":1,"plant_id":1,"pest_id":1,"area":"17",
                                       "severity":"轻","monitored_at":at(),"image":upload.json["path"]})
        summary = {"类别":"叶片异常","可见现象":"有轻微色差","模型自报置信度":0.6,"模型":"deepseek-flash"}
        with patch("integrations.identify_photo",return_value=summary) as model:
            ai = self.action("monitoring",record,"identify")["id"]
            self.assertEqual(self.action("monitoring",record,"identify")["id"],ai)
            model.assert_called_once()
        results = self.sql("""SELECT source,status FROM ingestion_events
                             WHERE subject_type='monitoring' AND subject_id=%s""",(record,))
        self.assertEqual({(r["source"],r["status"]) for r in results},{("人工","待核验"),("AI识别","待核验")})
        self.action("ingestion_events",ai,"quality_review",{"status":"已核验","note":"已检查照片，仅记录现象。"})
        self.assertEqual(self.sql("SELECT status FROM monitoring WHERE id=%s",(record,))[0]["status"],"待审核")
        self.action("monitoring",record,"review",{"decision":"通过"})
        self.assertEqual(self.sql("SELECT status FROM ingestion_events WHERE subject_id=%s AND source='人工' AND subject_type='monitoring'",
                                  (record,))[0]["status"],"已核验")

    def test_stripe_flow_validates_amount_idempotency_and_ownership(self):
        secret = "whsec_"+"k"*36
        path = "/api/ingestion/stripe"
        payment = self.sql("SELECT * FROM adoption_payments WHERE agreement_id=1")[0]
        session_id = "cs_test_DemoVerify1"
        self.sign_in("public2")
        self.action("adoption_payments",payment["id"],"checkout",status=404)
        self.sign_in("public")
        checkout = {"object":"checkout.session","status":"open","livemode":False,"id":session_id,
                    "url":"https://checkout.stripe.com/c/pay/cs_test_DemoVerify1","mode":"payment",
                    "client_reference_id":payment["order_ref"],"amount_total":payment["amount_minor"],"currency":"cny"}
        order = {"object":"checkout.session","id":session_id,"mode":"payment","metadata":{"order_ref":payment["order_ref"]},
                 "payment_intent":"pi_DemoVerify1","payment_status":"paid","amount_total":payment["amount_minor"],"currency":"cny"}
        with patch.dict(os.environ,{"STRIPE_WEBHOOK_SECRET":""}):
            self.assertEqual(self.client.post(path,json={}).status_code,503)

        def notify(event_id, session):
            stamp = str(int(time()))
            raw = json.dumps({"id":event_id,"created":int(stamp),"type":"checkout.session.completed",
                              "livemode":False,"data":{"object":session}}).encode()
            signature = hmac.digest(secret.encode(),stamp.encode()+b"."+raw,"sha256").hex()
            return self.client.post(path,data=raw,content_type="application/json",
                                    headers={"Stripe-Signature":f"t={stamp},v1={signature}"})

        with patch.dict(os.environ,{"STRIPE_SECRET_KEY":"sk_test_example","STRIPE_WEBHOOK_SECRET":secret}):
            self.assertEqual(self.client.post(path,json={}).status_code,401)
            with patch("integrations.stripe_session",return_value=checkout) as transport:
                response = self.action("adoption_payments",payment["id"],"checkout")
                self.assertEqual(response["checkout_url"],checkout["url"])
                self.assertEqual(transport.call_args.kwargs["payment"]["amount_minor"],payment["amount_minor"])
            bad = notify("evt_badAmount",{**order,"amount_total":payment["amount_minor"]+1})
            self.assertEqual((bad.status_code,bad.json["quality"]),(200,"异常"))
            self.assertEqual(self.sql("SELECT status FROM adoption_payments WHERE id=%s",(payment["id"],))[0]["status"],"待支付")
            with patch("tests.test_workflows.time",return_value=time()):
                paid = notify("evt_paidOk",order)
                replay = notify("evt_paidOk",order)
            self.assertEqual((paid.status_code,paid.json["quality"]),(200,"已核验"))
            self.assertEqual((replay.status_code,replay.json["created"]),(200,False))
        self.assertEqual(self.sql("SELECT status FROM adoption_payments WHERE id=%s",(payment["id"],))[0]["status"],"已支付")

    def test_public_permissions_and_lock(self):
        self.assertEqual(self.client.get("/api/dashboard").status_code,401)
        self.assertEqual(self.client.get("/api/public").status_code,200)
        self.assertNotIn("contact",self.client.get("/api/public").json["agreements"][0])
        self.sign_in("public")
        self.assertEqual(self.client.get("/api/modules/applications/2").status_code,404)
        self.assertEqual(self.client.get("/api/modules/work_orders").status_code,403)
        self.assertEqual(self.client.get("/api/reports/v_team_performance").status_code,403)
        self.client.post("/api/logout",json={})
        self.assertEqual(self.client.get("/api/modules/applications").status_code,401)
        for _ in range(5):
            self.assertEqual(self.login("resource2","错误的密码").status_code,401)
        self.assertEqual(self.login("resource2").status_code,429)

    def test_resource_reviews_and_constraints(self):
        self.sign_in("resource")
        self.assertEqual(self.client.get("/api/modules/green_sites/12").status_code,404)
        self.add("plantings",{"green_site_id":1,"plant_id":1,"quantity":12,"area":"30",
                              "planted_date":"2025-09-30","growth":"壮龄"},409)
        proposal={"name":"清溪公园","type":"公园绿地","area":"3390.00","district":"云台区",
                  "grade":"一级","longitude":"116.235","latitude":"39.858","built_year":2001,"organization_id":4}
        change=self.action("green_sites",1,"propose",proposal)["id"]
        self.sign_in("manager")
        restoration=self.add("restorations",{"ancient_tree_id":3,"plan":"改善根区通气并复查长势"})
        for module, pending_id, submitter, reviewer in (
            ("site_changes",change,"resource","manager"),
            ("restorations",restoration,"manager","resource"),
        ):
            record_path=f"/api/modules/{module}/{pending_id}"
            review_path=record_path+"/actions/review"
            self.sign_in(submitter)
            detail=self.client.get(record_path)
            self.assertEqual(detail.status_code,200)
            self.assertNotIn("review",[action["id"] for action in detail.json["actions"]])
            self.assertEqual(self.client.get(review_path).status_code,403)
            for decision in ("通过","驳回"):
                self.action(module,pending_id,"review",{"decision":decision},status=403)
            self.assertEqual(self.sql(f"SELECT status,reviewer_id FROM {module} WHERE id=%s",(pending_id,))[0],
                             {"status":"待审核","reviewer_id":None})
            self.sign_in(reviewer)
            self.assertEqual(self.client.get(review_path).status_code,200)
            self.action(module,pending_id,"review",{"decision":"通过"})
            outside_path=f"/api/modules/{module}/9/actions/review"
            self.assertEqual(self.client.get(outside_path).status_code,404)
            self.action(module,9,"review",{"decision":"通过"},status=404)
        self.assertEqual(str(self.sql("SELECT area FROM green_sites WHERE id=1")[0]["area"]),"3390.00")
        self.action("restorations",restoration,"restore",{"implementation":"补充覆盖并监测根区","result_health":"一般"})
        self.assertEqual(self.sql("SELECT health FROM ancient_trees WHERE id=3")[0]["health"],"一般")

    def test_order_rework_and_inventory_rollback(self):
        self.sign_in("manager")
        due=at(timedelta(days=3))
        order=self.action("plans",1,"generate",{"due_at":due})["id"]
        self.action("plans",1,"generate",{"due_at":due},status=409)
        past=datetime.now().replace(microsecond=0)-timedelta(hours=3)
        with patch("operations.NOW",return_value=past):
            self.action("work_orders",order,"dispatch")
        self.sign_in("crew")
        self.assertEqual(self.client.get("/api/modules/work_orders/2").status_code,404)
        self.action("work_orders",order,"start")
        self.action("work_orders",order,"finish",status=409)
        log=self.add("work_logs",{"work_order_id":order,"started_at":at(timedelta(hours=-2)),"ended_at":at(timedelta(hours=-1)),
                                  "content":"检查边界并修剪，完成现场清点","hours":"0.75","weather":"晴"})
        stock=self.sql("SELECT stock FROM materials WHERE id=1")[0]["stock"]
        self.add("material_usage",{"work_log_id":log,"material_id":1,"quantity":"999999"},409)
        self.assertEqual(self.sql("SELECT stock FROM materials WHERE id=1")[0]["stock"],stock)
        self.add("material_usage",{"work_log_id":log,"material_id":1,"quantity":"2"})
        self.assertEqual(self.sql("SELECT stock FROM materials WHERE id=1")[0]["stock"],stock-2)
        self.action("work_orders",order,"finish")
        self.sign_in("manager")
        rework=self.action("work_orders",order,"inspect",{"decision":"返工","note":"东侧漏修，请补做","due_at":at(timedelta(days=5))})["rework_id"]
        self.action("work_orders",order,"inspect",{"decision":"通过","note":"二次重复验收"},403)
        self.assertEqual(self.sql("SELECT rework_of_id FROM work_orders WHERE id=%s",(rework,))[0]["rework_of_id"],order)
        self.assertEqual(self.sql("SELECT status FROM work_orders WHERE id=%s",(order,))[0]["status"],"已作废")

    def test_pending_order_list_matches_dashboard_and_account_scope(self):
        self.sign_in("admin")
        dashboard = self.client.get("/api/dashboard").json
        queue_url = "/api/modules/work_orders?preset=queue"
        first_page = self.client.get(queue_url).json
        self.assertTrue(first_page["rows"])
        self.assertEqual(first_page["total"], next(
            metric["n"] for metric in dashboard["metrics"] if metric["id"]=="work_orders"))
        self.assertEqual([row["id"] for row in first_page["rows"][:len(dashboard["queue"])]],
                         [row["id"] for row in dashboard["queue"]])
        self.assertFalse({"已验收","已作废"} & set(first_page["statuses"]))
        self.assertEqual(self.client.get(queue_url+"&status=已验收").json["total"],0)
        self.assertGreater(self.client.get("/api/modules/work_orders").json["total"],first_page["total"])

        self.sign_in("crew")
        crew_queue = self.client.get(queue_url).json
        self.assertTrue(crew_queue["rows"])
        self.assertTrue(all(row["team_id"]=="清溪公园养护班组" for row in crew_queue["rows"]))
        self.assertLess(crew_queue["total"],first_page["total"])

    def test_work_order_form_and_plan_validation(self):
        self.sign_in("admin")
        form = self.client.get("/api/modules/work_orders/form")
        self.assertEqual(form.status_code, 200, form.json)
        fields = {field["key"]: field for field in form.json["fields"]}
        plans = {option["value"]: option for option in fields["plan_id"]["options"]}
        self.assertEqual(plans[1], {"value":1,"label":"#1 · 清溪公园 · 修剪",
                                   "green_site_id":1,"team_id":1,"project":"修剪"})
        self.assertNotIn(12, plans)
        self.assertEqual(
            next(option["organization_id"] for option in fields["green_site_id"]["options"] if option["value"]==1),
            next(option["organization_id"] for option in fields["team_id"]["options"] if option["value"]==1),
        )

        self.sign_in("manager")
        due = at(timedelta(days=4))
        order = {"plan_id":1,"green_site_id":1,"team_id":1,"project":"修剪","due_at":due}
        for key, value, message in (("green_site_id",2,"属于清溪公园"),
                                    ("team_id",2,"养护班组是清溪公园养护班组"),
                                    ("project","除草","作业类型是「修剪」")):
            with self.subTest(key=key):
                result = self.client.post("/api/modules/work_orders", json={**order,key:value})
                self.assertEqual(result.status_code, 409, result.json)
                self.assertIn(message, result.json["error"])
        created = self.add("work_orders", order)
        self.assertEqual(self.sql("SELECT plan_id FROM work_orders WHERE id=%s",(created,))[0]["plan_id"], 1)
        self.add("work_orders", {**order,"plan_id":None,"green_site_id":2},409)
        temporary = self.add("work_orders", {**order,"plan_id":None,"green_site_id":2,"team_id":2})
        self.assertIsNone(self.sql("SELECT plan_id FROM work_orders WHERE id=%s",(temporary,))[0]["plan_id"])

        new_plan = self.add("plans", {"green_site_id":1,"team_id":1,"project":"修剪","cycle":"周","hours":"2"})
        self.action("plans",new_plan,"review",{"decision":"通过"})
        stale = self.client.get("/api/modules/work_orders/form")
        self.assertIn(new_plan, [plan["value"] for plan in stale.json["fields"][0]["options"]])
        self.action("plans",new_plan,"stop")
        result = self.client.post("/api/modules/work_orders", json={**order,"plan_id":new_plan})
        self.assertEqual(result.status_code,409,result.json)
        self.assertIn("该养护计划已停用",result.json["error"])
        fresh = self.client.get("/api/modules/work_orders/form")
        self.assertNotIn(new_plan, [plan["value"] for plan in fresh.json["fields"][0]["options"]])
        self.assertFalse(self.sql("SELECT id FROM work_orders WHERE plan_id=%s",(new_plan,)))

    def test_monitoring_treatment_and_alert(self):
        self.sign_in("pest")
        observed=self.add("monitoring",{"green_site_id":1,"plant_id":1,"pest_id":1,
            "area":"130","severity":"重","monitored_at":at(timedelta(days=-12))})
        self.assertTrue(self.sql("SELECT id FROM notices WHERE kind='植保预警' AND source_id=%s",(observed,)))
        treatment={"monitoring_id":observed,"method":"化学","pesticide_id":1,"amount":"1","dilution":"1:1000",
                   "treated_at":at(timedelta(days=-8)),"organization_id":4,"safety_days":7}
        self.add("treatments",treatment,409)
        self.action("monitoring",observed,"review",{"decision":"通过"})
        self.add("treatments",treatment,409)
        treatment["is_repeat_confirmed"]=True
        execution=self.add("treatments",treatment)
        self.action("treatments",execution,"evaluate",{"effect":"部分有效"})
        self.action("treatments",execution,"evaluate",{"effect":"有效"},403)

    def test_facilities_repair_and_water(self):
        self.sign_in("facility")
        self.action("facilities",3,"facility_state",{"status":"正常"},409)
        watering={"facility_id":3,"started_at":at(timedelta(hours=-3)),"ended_at":at(timedelta(hours=-2)),
                  "method":"定时灌溉","volume":"2.20","source":"再生水"}
        self.add("irrigation",watering,409)
        self.action("inspections",3,"repair",{"cost":"69"})
        self.assertEqual(self.sql("SELECT status FROM facilities WHERE id=3")[0]["status"],"正常")
        self.add("irrigation",watering)
        self.add("irrigation",watering,409)
        reading=self.add("moisture_readings",{"facility_id":3,"moisture":"17","forecast_rain":"1","measured_at":at()})
        advice=self.sql("SELECT id,volume FROM irrigation_advice WHERE moisture_reading_id=%s",(reading,))[0]
        self.assertGreater(advice["volume"],0)
        self.action("irrigation_advice",advice["id"],"confirm",{"status":"已确认"})

    def test_adoption_and_feedback_closed(self):
        self.sign_in("public")
        application=self.add("applications",{"applicant_type":"个人","applicant_name":"课程演示申请人","contact":"18800000099",
                             "adoption_target_id":1,"years":2,"amount":"250"})
        feedback=self.add("feedback",{"name":"课程演示反馈人","contact":"18800000098","type":"设施损坏","green_site_id":1,
                         "location":"清溪公园东门","longitude":"116.235","latitude":"39.858","description":"入口附近喷头漏水"})
        self.sign_in("manager")
        agreement={"application_id":application,"signed_at":at(),"cycle":"季"}
        self.add("agreements",agreement,409)
        self.action("applications",application,"review",{"decision":"通过","note":"核对材料，准予认养"})
        signed=self.add("agreements",{**agreement,"signed_at":at()})
        self.add("agreements",{**agreement,"signed_at":at()},409)
        self.action("agreements",signed,"publish")
        self.assertTrue(any(x["id"]==signed for x in self.client.get("/api/public").json["agreements"]))
        self.action("feedback",feedback,"resolve",{"reply":"未经受理就回复"},403)
        self.action("feedback",feedback,"receive",{"note":"派发给清溪公园养护站"})
        self.action("feedback",feedback,"handle",{"note":"现场更换漏水喷头"})
        self.action("feedback",feedback,"resolve",{"reply":"已更换喷头并复查水压"})
        self.sign_in("public")
        response=self.client.get(f"/api/modules/feedback/{feedback}")
        self.assertEqual(response.status_code,200)
        self.assertIn("已办结",[r["value"] for r in response.json["fields"]])

    def test_all_views_and_seed_volume(self):
        self.sign_in("admin")
        reports=self.client.get("/api/reports").json
        self.assertEqual(len(reports),17)
        for report in reports:
            r=self.client.get("/api/reports/"+report["id"])
            self.assertEqual(r.status_code,200,r.json)
        for r in self.sql("SHOW FULL TABLES WHERE Table_type='BASE TABLE'"):
            name=next(iter(r.values()))
            self.assertGreaterEqual(self.sql(f"SELECT COUNT(*) AS n FROM {name}")[0]["n"],10,name)

    def test_course_samples_cover_actionable_states_and_provenance(self):
        with transaction() as con, con.cursor() as cur:
            self.assertFalse(add_demo_samples(cur))
        site = self.sql("SELECT id,organization_id FROM green_sites WHERE code=%s", (SITE_CODE,))[0]
        site_id = site["id"]
        change = self.sql("SELECT id FROM site_changes WHERE green_site_id=%s", (site_id,))[0]["id"]
        restoration = self.sql("""SELECT r.id FROM restorations r JOIN ancient_trees t ON t.id=r.ancient_tree_id
                                  WHERE t.green_site_id=%s""", (site_id,))[0]["id"]
        self.sign_in("manager")
        for key, row in (("site_changes", change), ("restorations", restoration)):
            url = f"/api/modules/{key}/{row}/actions/review"
            self.assertEqual(self.client.get(url).status_code, 200)
        self.sign_in("resource2")
        self.assertEqual(self.client.get(f"/api/modules/site_changes/{change}/actions/review").status_code, 404)

        orders = self.sql("SELECT id,status,rework_of_id FROM work_orders WHERE green_site_id=%s", (site_id,))
        self.assertEqual({r["status"] for r in orders}, {"待派单", "已派单", "作业中", "已完工", "已验收", "已作废"})
        self.assertEqual(sum(r["rework_of_id"] is not None for r in orders), 1)
        active = next(r["id"] for r in orders if r["status"] == "作业中")
        self.sign_in("crew")
        self.assertEqual(self.client.get(f"/api/modules/work_orders/{active}/actions/finish").status_code, 200)

        advice = self.sql("""SELECT a.status,a.volume,COALESCE(i.volume,0) AS actual
                             FROM irrigation_advice a JOIN moisture_readings m ON m.id=a.moisture_reading_id
                             JOIN facilities f ON f.id=m.facility_id LEFT JOIN irrigation i ON i.advice_id=a.id
                             WHERE f.green_site_id=%s""", (site_id,))
        self.assertEqual({r["status"] for r in advice}, {"待确认", "不执行", "已确认", "已执行"})
        self.assertTrue(any(r["status"] == "待确认" and r["volume"] == 0 for r in advice))
        self.assertTrue(any(r["status"] == "已执行" and r["actual"] > 0 for r in advice))

        sources = self.sql("SELECT DISTINCT source,status FROM ingestion_events WHERE organization_id=%s",
                           (site["organization_id"],))
        self.assertEqual({r["source"] for r in sources}, {"人工", "设备", "气象接入", "城管平台", "支付平台", "AI识别"})
        self.assertIn({"source": "设备", "status": "异常"}, sources)
        pending = self.sql("SELECT id FROM ingestion_events WHERE provider='本地模拟·城管'")[0]["id"]
        self.sign_in("manager")
        self.assertEqual(self.client.get(f"/api/modules/ingestion_events/{pending}/actions/quality_review").status_code, 200)
        paid = self.sql("""SELECT p.id,p.status,p.checkout_mode FROM adoption_payments p
                           JOIN agreements a ON a.id=p.agreement_id JOIN applications ap ON ap.id=a.application_id
                           JOIN adoption_targets o ON o.id=ap.adoption_target_id WHERE o.green_site_id=%s""", (site_id,))[0]
        self.assertEqual((paid["status"], paid["checkout_mode"]), ("已支付", "测试"))
        self.sign_in("public")
        self.assertEqual(self.client.get(f"/api/modules/adoption_payments/{paid['id']}").status_code, 200)
        self.sign_in("public2")
        self.assertEqual(self.client.get(f"/api/modules/adoption_payments/{paid['id']}").status_code, 404)

    def test_legacy_course_sample_labels_are_renamed_in_place(self):
        with connect() as connection, connection.cursor() as cur:
            cur.execute("SELECT id FROM green_sites WHERE code=%s", (SITE_CODE,))
            site = cur.fetchone()["id"]
            cur.execute("SELECT id FROM facilities WHERE code=%s", (DRIP_CODE,))
            facility = cur.fetchone()["id"]
            cur.execute("UPDATE green_sites SET code='GD-DEMO-001',name='【演示】清溪教学绿地' WHERE id=%s", (site,))
            cur.execute("UPDATE audit_log SET operation='导入课程样例' WHERE entity='green_sites' AND row_id=%s AND operation=%s",
                        (site, IMPORT_ACTION))
            cur.execute("UPDATE facilities SET code='SS-DEMO-001' WHERE id=%s", (facility,))
            cur.execute("""UPDATE ingestion_events SET provider='课程演示·城管',
                               payload=JSON_SET(payload,'$.green_site_code','GD-DEMO-001')
                           WHERE provider='本地模拟·城管' AND external_id='ticket-review-v1'""")
            cur.execute("""UPDATE feedback SET description='【演示】保留用户修改的描述'
                           WHERE green_site_id=%s AND name='社区居民'""", (site,))
            cur.execute("""UPDATE ingestion_events e JOIN feedback f ON f.id=e.subject_id
                           SET e.payload=JSON_SET(e.payload,'$."绿地"','【演示】清溪教学绿地')
                           WHERE e.subject_type='feedback' AND e.source='人工' AND f.green_site_id=%s""", (site,))
            self.assertFalse(add_demo_samples(cur))
            self.assertFalse(add_demo_samples(cur))
            cur.execute("SELECT code,name FROM green_sites WHERE id=%s", (site,))
            self.assertEqual(cur.fetchone(), {"code": SITE_CODE, "name": SITE_NAME})
            cur.execute("SELECT code FROM facilities WHERE id=%s AND green_site_id=%s", (facility, site))
            self.assertEqual(cur.fetchone(), {"code": DRIP_CODE})
            cur.execute("""SELECT JSON_UNQUOTE(JSON_EXTRACT(payload,'$.green_site_code')) AS code FROM ingestion_events
                           WHERE provider='本地模拟·城管' AND external_id='ticket-review-v1'""")
            self.assertEqual(cur.fetchone(), {"code": SITE_CODE})
            cur.execute("SELECT description FROM feedback WHERE green_site_id=%s AND name='社区居民'", (site,))
            self.assertEqual(cur.fetchone(), {"description": "保留用户修改的描述"})
            cur.execute("""SELECT JSON_UNQUOTE(JSON_EXTRACT(e.payload,'$."绿地"')) AS name
                           FROM ingestion_events e JOIN feedback f ON f.id=e.subject_id
                           WHERE e.subject_type='feedback' AND e.source='人工' AND f.green_site_id=%s""", (site,))
            self.assertEqual(cur.fetchone(), {"name": SITE_NAME})
            connection.rollback()

    def test_demo_repair_preserves_existing_records_and_can_be_repeated(self):
        with connect() as conn, conn.cursor() as cur:
            cur.execute("SELECT id FROM monitoring WHERE area=100 AND severity='中' AND affected_trees IS NULL")
            sample_id, = (row["id"] for row in cur.fetchall())
            cur.execute("SELECT user_id, notice_id, read_at FROM notice_reads ORDER BY notice_id LIMIT 1")
            original_read = cur.fetchone()
            cur.execute("DELETE FROM notice_reads WHERE notice_id<>%s", (original_read["notice_id"],))
            cur.execute("DELETE FROM notices WHERE kind='植保预警' AND source_id=%s", (sample_id,))
            cur.execute("DELETE FROM monitoring WHERE id=%s", (sample_id,))
            cur.execute("UPDATE treatments SET plan_id=NULL WHERE plan_id IS NOT NULL")
            cur.execute("DELETE FROM treatment_plans")
            cur.execute("SELECT COUNT(*) AS n FROM treatments")
            treatments_before = cur.fetchone()["n"]

            plans, reads, repaired_sample, inserted = repair_demo(cur)
            self.assertEqual((plans, reads, inserted), (10, 9, True))
            self.assertEqual(repair_demo(cur), (0, 0, repaired_sample, False))
            cur.execute("""SELECT COUNT(*) AS n FROM treatment_plans p JOIN monitoring m ON m.id=p.monitoring_id
                           WHERE m.status='已审核' AND p.status='待审核' AND p.scheduled_at>=m.monitored_at""")
            self.assertEqual(cur.fetchone()["n"], 10)
            cur.execute("SELECT COUNT(*) AS n FROM treatments")
            self.assertEqual(cur.fetchone()["n"], treatments_before)
            cur.execute("SELECT user_id,notice_id,read_at FROM notice_reads ORDER BY notice_id LIMIT 1")
            self.assertEqual(cur.fetchone(), original_read)
            cur.execute("SELECT COUNT(*) AS n FROM notice_reads")
            self.assertEqual(cur.fetchone()["n"], 10)
            conn.rollback()

    def test_pest_area_alert_includes_the_exact_threshold(self):
        self.sign_in("pest")
        for area, expected in (("99.99", False), ("100.00", True), ("100.01", True)):
            with self.subTest(area=area):
                record_id = self.add("monitoring", {"green_site_id":1,"plant_id":1,"pest_id":1,
                    "area":area,"severity":"中","monitored_at":at()})
                alerts = self.sql("SELECT id FROM notices WHERE kind='植保预警' AND source_id=%s", (record_id,))
                self.assertEqual(len(alerts), int(expected))

    def test_pest_ledger_separates_exact_id_and_content_search(self):
        self.sign_in("pest")
        exact = self.client.get("/api/modules/monitoring", query_string={"q":"1","mode":"id"})
        self.assertEqual(exact.status_code, 200, exact.json)
        self.assertEqual([row["id"] for row in exact.json["rows"]], [1])
        for q in ("#1", " 1 "):
            with self.subTest(q=q):
                response = self.client.get("/api/modules/monitoring", query_string={"q":q,"mode":"id"})
                self.assertEqual([row["id"] for row in response.json["rows"]], [1])
        non_numeric = self.client.get("/api/modules/monitoring", query_string={"q":"槐蚜","mode":"id"})
        self.assertEqual(non_numeric.json["total"], 0)
        content = self.client.get("/api/modules/monitoring", query_string={"q":"槐蚜","mode":"content"})
        self.assertGreater(content.json["total"], 0)
        host = self.client.get("/api/modules/pests", query_string={"q":"国槐","mode":"content"})
        self.assertGreater(host.json["total"], 0)

    def test_workbench_statistics_and_handover_follow_account_scope(self):
        self.sign_in("admin")
        response = self.client.get("/api/charts?days=30")
        self.assertEqual(response.status_code, 200, response.json)
        by_id = {chart["id"]: chart for chart in response.json["charts"]}
        self.assertEqual(set(by_id), {"workflow", "projects", "pest", "water", "feedback", "adoption"})
        for chart in by_id.values():
            for bar in chart["bars"]:
                records = self.client.get(f"/api/charts/{chart['id']}/records", query_string={
                    "category": bar["id"], "days": 30,
                })
                self.assertEqual(records.status_code, 200, records.json)
                self.assertEqual(records.json["value"], bar["value"])
        self.assertEqual(self.client.get("/api/charts?days=8").status_code, 400)
        handover = self.client.get("/api/handover?preview=1")
        self.assertEqual(handover.status_code, 200, handover.json)
        self.assertIn("restorations", {item["id"] for item in handover.json["sections"]})
        self.assertTrue(all(len(item["rows"]) <= 3 for item in handover.json["sections"]))
        self.sign_in("crew")
        self.assertEqual(self.client.get("/api/charts/water/records?category=雨水").status_code, 403)
        self.assertEqual({item["id"] for item in self.client.get("/api/handover").json["sections"]}, {"work_orders"})
        self.sign_in("public")
        self.assertEqual(self.client.get("/api/handover").status_code, 403)
        charts = {item["id"] for item in self.client.get("/api/charts").json["charts"]}
        self.assertEqual(charts, {"feedback", "adoption"})

    def test_visual_analysis_drills_into_the_same_scoped_records(self):
        self.assertEqual(self.client.get("/api/analysis").status_code, 401)
        self.sign_in("admin")
        params = {"days": 30, "district": "云台区", "source": "人工"}
        response = self.client.get("/api/analysis", query_string=params)
        self.assertEqual(response.status_code, 200, response.json)
        data = response.json
        self.assertEqual(len(data["intake"]), 30)
        self.assertTrue(all(data[key] for key in ("warnings", "areas", "tree_rank", "health", "health_districts",
                                                 "facilities", "resource_map", "heat_map")))
        self.assertEqual({row["district"] for row in data["health_districts"]}, {"云台区"})
        day = next(row for row in reversed(data["intake"]) if row["total"])
        cases = [("intake", day["date"], day["total"]), ("warnings", "open", data["open_notices"]),
                 ("repairs", "open", data["open_repairs"])]
        cases.extend((key, data[key][0][field], data[key][0]["value"]) for key, field in (
            ("warnings", "label"), ("areas", "id"), ("tree_rank", "id"), ("health", "label"),
            ("facilities", "label"), ("resource_map", "id"), ("heat_map", "id")))
        for key, category, value in cases:
            with self.subTest(chart=key, category=category):
                drill = self.client.get(f"/api/analysis/{key}/records", query_string={**params, "category": category})
                self.assertEqual(drill.status_code, 200, drill.json)
                self.assertEqual(drill.json["value"], value)
                if key == "intake":
                    self.assertEqual({row["source"] for row in drill.json["rows"]}, {"人工"})
        self.assertEqual(self.client.get("/api/analysis?days=8").status_code, 400)

        self.sign_in("resource")
        scoped = self.client.get("/api/analysis").json
        self.assertEqual(scoped["districts"], ["云台区"])
        self.assertEqual(self.client.get("/api/analysis", query_string={**params, "district":"鹭溪区"}).json["areas"], [])
        self.sign_in("public")
        public = self.client.get("/api/analysis").json
        self.assertFalse({"intake", "health", "tree_rank", "facilities", "open_repairs"} & public.keys())
        self.assertEqual(self.client.get("/api/analysis/facilities/records?category=正常").status_code, 403)

    def test_notice_reads_are_idempotent_and_account_specific(self):
        self.sign_in("admin")
        result = self.client.get("/api/notifications?filter=unread")
        self.assertEqual(result.status_code, 200, result.json)
        notice = result.json["rows"][0]
        path = f"/api/notifications/{notice['id']}/read"
        initial = result.json["unread"]
        self.assertEqual(self.client.post(path, json={}).json["unread"], initial - 1)
        self.assertEqual(self.client.post(path, json={}).json["unread"], initial - 1)
        detail = self.client.get(f"/api/modules/notices/{notice['id']}").json
        self.assertEqual(detail["related"][0]["id"], notice["source_id"])
        self.sign_in("public")
        self.assertEqual(self.client.post(path, json={}).status_code, 404)
        self.sign_in("crew")
        result = self.client.get("/api/notifications")
        self.assertEqual(result.status_code, 200, result.json)
        for row in result.json["rows"]:
            self.assertIsNone(row["read_at"])
            self.assertEqual(row["module"], "work_orders")
            self.assertEqual(self.client.get(f"/api/modules/work_orders/{row['source_id']}").status_code, 200)

    def test_catalog_create_edit_delete(self):
        self.sign_in("admin")
        plant={"name":"紫叶李","latin_name":"Prunus cerasifera","category":"乔木"}
        record=self.add("plants",plant)
        changed=self.client.put(f"/api/modules/plants/{record}",json={**plant,"category":"观花乔木"})
        self.assertEqual(changed.status_code,200)
        self.action("plants",record,"delete")
        self.assertEqual(self.client.get(f"/api/modules/plants/{record}").status_code,404)
        self.action("plants",1,"delete",status=409)

    def test_annual_statistics_do_not_duplicate_registers(self):
        self.sign_in("admin")
        annual=self.client.get("/api/reports/v_resource_annual?size=20")
        self.assertEqual(annual.status_code,200,annual.json)
        totals=self.sql("SELECT SUM(sites) AS sites,SUM(area) AS area,SUM(ancient_count) AS trees FROM v_resource_annual")[0]
        sites=self.sql("SELECT COUNT(*) AS sites,SUM(area) AS area FROM green_sites")[0]
        self.assertEqual((totals["sites"],totals["area"]),(sites["sites"],sites["area"]))
        self.assertEqual(totals["trees"],self.sql("SELECT COUNT(*) AS n FROM ancient_trees")[0]["n"])
        self.assertTrue(any(r["grade"]=="独立古树" for r in self.sql("SELECT grade FROM v_resource_annual")))
        actual=self.sql("SELECT SUM(observations) AS n,SUM(affected_area) AS area FROM v_pest_annual")[0]
        expected=self.sql("SELECT COUNT(*) AS n,SUM(area) AS area FROM monitoring WHERE status<>'驳回'")[0]
        self.assertEqual(actual,expected)

    def test_treatment_plan_requires_review_and_matches_execution(self):
        self.sign_in("pest")
        plan=self.add("treatment_plans",{"monitoring_id":1,"title":"现场生物防治","method":"生物",
                      "details":"核验发生范围，安排复查","scheduled_at":at(timedelta(hours=2))})
        record={"plan_id":plan,"monitoring_id":1,"method":"生物","organization_id":4,"treated_at":at()}
        self.add("treatments",record,409)
        self.action("treatment_plans",plan,"review",{"decision":"通过","note":"审核通过"},403)
        self.sign_in("manager")
        self.action("treatment_plans",plan,"review",{"decision":"通过","note":"审核通过"})
        self.sign_in("pest")
        form=self.client.get(f"/api/modules/treatments/form?source={plan}").json
        self.assertEqual({f["key"] for f in form["fields"] if f["locked"]},
                         {"plan_id","monitoring_id","method","organization_id"})
        self.add("treatments",{**record,"treated_at":at(),"method":"物理"},409)
        executed=self.add("treatments",{**record,"treated_at":at()})
        self.assertEqual(self.sql("SELECT status FROM treatment_plans WHERE id=%s",(plan,))[0]["status"],"已执行")
        self.assertIn(executed,[r["id"] for r in self.client.get(f"/api/modules/treatment_plans/{plan}").json["related"]])
        self.add("treatments",{**record,"treated_at":at()},409)

    def test_irrigation_advice_links_one_real_execution(self):
        self.sign_in("facility")
        reading=self.add("moisture_readings",{"facility_id":2,"moisture":17,"forecast_rain":0,
                                             "measured_at":at(timedelta(hours=-2))})
        advice=self.sql("SELECT id FROM irrigation_advice WHERE moisture_reading_id=%s",(reading,))[0]["id"]
        watering={"advice_id":advice,"facility_id":2,"started_at":at(timedelta(minutes=-40)),
                  "ended_at":at(timedelta(minutes=-20)),"method":"分区灌溉","volume":"2.25","source":"再生水"}
        self.add("irrigation",watering,409)
        with patch("operations.NOW",return_value=datetime.now()-timedelta(hours=1)):
            self.action("irrigation_advice",advice,"confirm",{"status":"已确认"})
        self.add("irrigation",{**watering,"facility_id":1},409)
        self.add("irrigation",{**watering,"started_at":at(timedelta(minutes=-80))},409)
        row=self.add("irrigation",watering)
        state=self.sql("SELECT status,volume FROM v_irrigation_execution WHERE advice_number=%s",(advice,))[0]
        self.assertEqual(state,{"status":"已执行","volume":Decimal("2.250")})
        self.assertIn(row,[r["id"] for r in self.client.get(f"/api/modules/irrigation_advice/{advice}").json["related"]
                           if r["module"]=="irrigation"])
        self.add("irrigation",{**watering,"started_at":at(timedelta(minutes=-18)),
                              "ended_at":at(timedelta(minutes=-9))},409)

    def test_irrigation_import_guards_and_rollback(self):
        insert = """INSERT INTO irrigation(facility_id,started_at,ended_at,method,volume,source,user_id)
                    VALUES (%s,%s,%s,'阶段06测试',1,'再生水',5)"""
        window = ("2000-01-02 08:00:00", "2000-01-02 09:00:00")
        with connect() as connection, connection.cursor() as cursor:
            cursor.execute(insert, (1, *window))
            retained_id = cursor.lastrowid
            cursor.execute(insert, (1, window[1], "2000-01-02 10:00:00"))
            with self.assertRaisesRegex(MySQLError, "灌溉时段已有记录"):
                cursor.execute(insert, (1, *window))
            cursor.execute("SELECT id FROM irrigation WHERE facility_id=1 AND method='阶段06测试'")
            self.assertEqual(len(cursor.fetchall()), 2)
            cursor.execute("UPDATE facilities SET status='故障' WHERE id=1")
            with self.assertRaisesRegex(MySQLError, "设施故障或停用"):
                cursor.execute(insert, (1, "2000-01-03 08:00:00", "2000-01-03 09:00:00"))
            with self.assertRaisesRegex(MySQLError, "设施故障或停用"):
                cursor.execute("UPDATE irrigation SET ended_at='2000-01-02 08:55:00' WHERE id=%s", (retained_id,))
            with self.assertRaisesRegex(MySQLError, "ck_inspection_repair_reason"):
                cursor.execute("""INSERT INTO inspections(facility_id,inspected_at,inspector_id,problem,handling)
                                  VALUES (1,'2000-01-02',5,%s,'转维修')""", (" \t\n",))
            cursor.execute("SELECT id FROM irrigation_advice WHERE status='待确认' LIMIT 1")
            advice_id = cursor.fetchone()["id"]
            with self.assertRaisesRegex(MySQLError, "ck_irrigation_confirmation"):
                cursor.execute("UPDATE irrigation_advice SET status='已确认',reviewer_id=5 WHERE id=%s", (advice_id,))
            connection.rollback()
        self.assertFalse(self.sql("SELECT id FROM irrigation WHERE id=%s", (retained_id,)))
        self.assertEqual(self.sql("SELECT status FROM facilities WHERE id=1"), [{"status": "正常"}])

    def test_irrigation_database_serializes_conflicting_writes(self):
        insert = """INSERT INTO irrigation(facility_id,started_at,ended_at,method,volume,source,user_id)
                    VALUES (1,'2000-02-10 08:00:00','2000-02-10 09:00:00','并发测试',1,'再生水',5)"""
        ready = Event()
        outcomes = []

        def competing_insert():
            try:
                with connect() as connection, connection.cursor() as cursor:
                    cursor.execute("SET SESSION innodb_lock_wait_timeout=5")
                    cursor.execute("SET SESSION TRANSACTION ISOLATION LEVEL REPEATABLE READ")
                    cursor.execute("START TRANSACTION WITH CONSISTENT SNAPSHOT")
                    cursor.execute("SELECT COUNT(*) FROM irrigation")
                    ready.set()
                    cursor.execute(insert)
                    connection.rollback()
                    outcomes.append("unexpected success")
            except Exception as error:
                outcomes.append(str(error))
                ready.set()

        with connect() as winner, winner.cursor() as cursor:
            cursor.execute(insert)
            row_id = cursor.lastrowid
            competitor = Thread(target=competing_insert, daemon=True)
            competitor.start()
            self.assertTrue(ready.wait(7), "second transaction failed to open its snapshot")
            winner.commit()
            try:
                competitor.join(8)
                self.assertFalse(competitor.is_alive())
                self.assertEqual(len(outcomes), 1)
                self.assertIn("灌溉时段已有记录", outcomes[0])
                self.assertEqual(self.sql("SELECT id FROM irrigation WHERE method='并发测试'"), [{"id": row_id}])
            finally:
                cursor.execute("DELETE FROM irrigation WHERE id=%s", (row_id,))
                winner.commit()

    def test_irrigation_role_access(self):
        self.assertEqual(self.client.get("/api/modules/irrigation").status_code, 401)
        self.sign_in("public")
        self.assertEqual(self.client.get("/api/modules/irrigation").status_code, 403)
        self.assertEqual(self.client.get("/api/reports/v_site_water").status_code, 403)
        self.sign_in("facility")
        self.assertEqual(self.client.get("/api/modules/irrigation").status_code, 200)
        self.assertEqual(self.client.get("/api/reports/v_site_water").status_code, 200)

    def test_historical_fulfillment_notices_are_private_and_resolve_by_period(self):
        old=datetime.now()-timedelta(days=500)
        with transaction() as con, con.cursor() as cur:
            cur.execute("""INSERT INTO applications(user_id,applicant_type,applicant_name,contact,adoption_target_id,
                       years,amount,applied_at,status) VALUES(7,'个人','历史提醒验收','18800000091',1,1,10,%s,'通过')""",
                        (old-timedelta(days=2),))
            cur.execute("""INSERT INTO agreements(application_id,signed_at,amount,cycle) VALUES(%s,%s,10,'季')""",
                        (cur.lastrowid,old))
            agreement=cur.lastrowid
            cur.execute("""INSERT INTO fulfillments(agreement_id,period,fulfilled_at,method,content,reviewer_id)
                           VALUES(%s,2,NOW(),'志愿服务','第二期已履约',1)""",(agreement,))
            cur.execute("CALL refresh_notices()")
            cur.execute("CALL refresh_notices()")
        rows=self.sql("SELECT id,stage FROM notices WHERE kind='履约提醒' AND source_id=%s ORDER BY stage",(agreement,))
        self.assertEqual([r["stage"] for r in rows],[1,3,4])
        self.sign_in("public")
        visible=self.client.get("/api/notifications").json["rows"]
        self.assertTrue({r["id"] for r in rows}.issubset({r["id"] for r in visible}))
        self.sign_in("public2")
        self.assertEqual(self.client.get(f"/api/modules/notices/{rows[0]['id']}").status_code,404)
        self.sign_in("manager")
        self.add("fulfillments",{"agreement_id":agreement,"period":1,"fulfilled_at":at(),
                                 "method":"志愿服务","content":"补登第一期"})
        self.assertIsNotNone(self.sql("SELECT resolved_at FROM notices WHERE id=%s",(rows[0]["id"],))[0]["resolved_at"])
        self.assertEqual(self.sql("SELECT overdue_periods FROM v_fulfillment_progress WHERE id=%s",(agreement,))[0]["overdue_periods"],2)
        with connect(admin=True) as con, con.cursor() as cur:
            cur.execute("""SELECT STATUS FROM information_schema.EVENTS WHERE EVENT_SCHEMA=DATABASE()
                           AND EVENT_NAME='scheduled_notice_refresh'""")
            self.assertEqual(cur.fetchone(),{"STATUS":"ENABLED"})

    def test_authenticated_sensor_and_weather_model_store_distinct_sources(self):
        key="integration-local-device-token-001"
        payload={"facility_code":"SS-001","moisture":"18.25",
                 "measured_at":(datetime.now(timezone.utc)-timedelta(minutes=5)).isoformat()}
        with patch.dict(os.environ, {"GARDEN_SENSOR_TOKENS":'{"SS-001":"'+key+'"}'}), \
             patch("db.weather.forecast",return_value=Decimal("1.2")) as provider:
            path="/api/sensors/moisture"
            self.assertEqual(self.client.post(path,json=payload).status_code,401)
            headers={"Authorization":"Bearer "+key}
            self.assertEqual(self.client.post(path,json={**payload,"facility_code":"SS-002"},headers=headers).status_code,401)
            first=self.client.post(path,json=payload,headers=headers)
            retry=self.client.post(path,json=payload,headers=headers)
            self.assertEqual((first.status_code,retry.status_code),(201,200))
            self.assertEqual(first.json["id"],retry.json["id"])
            self.assertEqual(provider.call_count,1)
        reading=first.json["id"]
        self.assertEqual(self.sql("SELECT source FROM moisture_readings WHERE id=%s",(reading,))[0]["source"],"设备")
        self.assertTrue(self.sql("SELECT id FROM irrigation_advice WHERE moisture_reading_id=%s",(reading,)))
        self.sign_in("facility")
        measured_at = self.sql("SELECT measured_at FROM moisture_readings WHERE id=%s",(reading,))[0]["measured_at"]
        with patch("db.weather.forecast",return_value=(Decimal("12"),Decimal("3.1"),measured_at)):
            self.assertEqual(self.action("facilities",1,"sync_weather")["id"],reading)
        self.assertEqual(self.sql("SELECT source FROM moisture_readings WHERE id=%s",(reading,))[0]["source"],"设备")
        self.assertEqual(self.sql("""SELECT provider FROM ingestion_events WHERE source='气象接入'
                                      AND subject_type='facilities' AND subject_id=1 AND observed_at=%s""",
                                  (measured_at,)),[{"provider":"Open-Meteo"}])
        stamp=datetime.now().replace(minute=0,second=0,microsecond=0)-timedelta(hours=2)
        with patch("db.weather.forecast",return_value=(Decimal("12"),Decimal("3.1"),stamp)):
            sampled=self.action("facilities",2,"sync_weather")["id"]
        self.assertEqual(self.sql("SELECT source FROM moisture_readings WHERE id=%s",(sampled,))[0]["source"],"气象接入")

    def test_legacy_hash_is_upgraded_only_after_valid_login(self):
        salt=b"test-legacy-salt!"
        digest=hashlib.scrypt(PASSWORD.encode(),salt=salt,n=16384,r=8,p=1,dklen=32)
        legacy="scrypt$"+base64.b64encode(salt).decode()+"$"+base64.b64encode(digest).decode()
        with transaction() as con, con.cursor() as cur:
            cur.execute("UPDATE users SET password_hash=%s WHERE username='admin'",(legacy,))
        self.assertEqual(self.login("admin","错误的密码").status_code,401)
        self.assertEqual(self.sql("SELECT password_hash FROM users WHERE username='admin'")[0]["password_hash"],legacy)
        self.sign_in("admin")
        upgraded=self.sql("SELECT password_hash FROM users WHERE username='admin'")[0]["password_hash"]
        self.assertTrue(upgraded.startswith(PASSWORD_SCHEME))
        self.assertTrue(verify_password(PASSWORD,upgraded))
