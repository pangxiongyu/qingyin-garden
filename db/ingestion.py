"""Shared ingestion journal and device/city wire contracts."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import hmac
import json
import os
import re
from time import time

from db.core import RUNTIME


class IntakeError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def settings(name, default=None):
    value = os.getenv(name)
    if value is not None:
        return value
    path = RUNTIME / "integrations.local.json"
    if path.is_file():
        try:
            return json.loads(path.read_text("utf-8-sig")).get(name, default)
        except (ValueError, OSError, AttributeError):
            raise IntakeError("本机接入配置无法读取。",503) from None
    return default


def configured_map(name):
    value = settings(name, {})
    try:
        result = json.loads(value) if isinstance(value,str) else value
        if not isinstance(result,dict):
            raise ValueError()
    except ValueError:
        raise IntakeError("接入通道配置无效。",503) from None
    return result


def identifier(value, label="事件编号", length=128):
    if not isinstance(value,str) or len(value)>length or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]*",value):
        raise IntakeError(f"{label}无效。")
    return value


def channel(setting, code):
    identifier(code,"通道编号",48)
    configuration = configured_map(setting).get(code)
    if not isinstance(configuration,dict) or not isinstance(configuration.get("secret"),str) or len(configuration["secret"])<32:
        raise IntakeError("通道认证失败。",401)
    return configuration


def authenticate_device(code, token):
    configuration = channel("GARDEN_DEVICE_CHANNELS",code)
    if not hmac.compare_digest(configuration["secret"].encode(),token.encode()):
        raise IntakeError("通道认证失败。",401)
    return configuration


def authenticate_city(code, stamp, signature, method, path, raw):
    configuration = channel("GARDEN_CITY_CHANNELS",code)
    if not stamp.isascii() or not stamp.isdecimal() or len(stamp)>12 or abs(time()-int(stamp))>300:
        raise IntakeError("城管平台签名已过期或无效。",401)
    signed = f"{stamp}\n{method}\n{path}\n".encode() + raw
    expected = hmac.digest(configuration["secret"].encode(),signed,"sha256").hex()
    if not hmac.compare_digest(expected.encode(),signature.encode()):
        raise IntakeError("城管平台签名校验失败。",401)
    return configuration


def observed(value, hours=24):
    try:
        stamp = datetime.fromisoformat(value)
        now = datetime.now(timezone.utc)
        if stamp.tzinfo is None or not now-timedelta(hours=hours) <= stamp <= now:
            raise ValueError()
    except (ValueError, TypeError, OverflowError):
        raise IntakeError("采集时间须带时区，且在允许的上报时间范围内。") from None
    return stamp.astimezone().replace(tzinfo=None,microsecond=0)


def document(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False,default=str)


def event_key(source, provider, external_id):
    return (source,provider,str(external_id))


def existing_event(cursor, key):
    cursor.execute("""SELECT id,status,subject_type,subject_id,quality_note,fingerprint
                      FROM ingestion_events WHERE source=%s AND provider=%s AND external_id=%s""",key)
    return cursor.fetchone()


def fingerprint(payload):
    return sha256(document(payload).encode()).hexdigest()


def record_event(cursor, key, *, kind, org, at, payload, status, note, subject=(None,None), fingerprint_value=None):
    cursor.execute("""INSERT INTO ingestion_events
                      (source,provider,external_id,kind,organization_id,observed_at,payload,status,quality_note,
                       subject_type,subject_id,fingerprint)
                      VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                      ON DUPLICATE KEY UPDATE id=LAST_INSERT_ID(id)""",
                   (*key,kind,org,at,document(payload),status,note,*subject,fingerprint_value))
    created = cursor.rowcount==1
    result = existing_event(cursor,key)
    if fingerprint_value and result["fingerprint"]!=fingerprint_value:
        raise IntakeError("同一来源事件编号已关联不同内容。",409)
    return result,created


def record_moisture(cursor, record_id, facility, moisture, rain, stamp, source):
    cursor.execute("""SELECT g.organization_id FROM facilities f
                      JOIN green_sites g ON g.id=f.green_site_id WHERE f.id=%s""",(facility,))
    org = cursor.fetchone()["organization_id"]
    model = source=="气象接入"
    provider = "Open-Meteo" if model else "墒情台账"
    external_id = f"{facility}:{stamp.isoformat(timespec='seconds')}" if model else record_id
    subject = ("facilities",facility) if record_id is None else ("moisture_readings",record_id)
    note = ("气象模型估算，已保留同一时刻原墒情记录。" if record_id is None else
            "气象模型估算，已通过数据范围校验。" if model else "已通过入库校验。")
    record_event(cursor,event_key(source,provider,external_id),kind="土壤含水率",org=org,at=stamp,
                 payload={"含水率（%）":moisture,"预报降雨（毫米）":rain},status="已核验",note=note,subject=subject)


MEASUREMENTS = {
    "soil_moisture": ("土壤含水率","%",0,100),
    "air_temperature": ("空气温度","°C",-60,70),
    "air_humidity": ("空气湿度","%",0,100),
    "water_flow": ("瞬时灌溉流量","m³/h",0,10000),
    "rainfall": ("实测降雨","mm",0,1000),
}


def telemetry(raw_value, unit, metric):
    kind, expected, low, high = MEASUREMENTS[metric]
    try:
        reading = Decimal(str(raw_value))
        if isinstance(raw_value,bool) or unit!=expected or not reading.is_finite() or not low<=reading<=high:
            raise ValueError()
        return kind, str(reading.quantize(Decimal("0.001"))), "已核验", "量纲、范围和采样时间通过校验。"
    except (ValueError,InvalidOperation):
        return kind, str(raw_value)[:80], "异常", f"预期单位 {expected}，有效范围 {low} 至 {high}。"
