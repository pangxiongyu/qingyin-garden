"""Collect device measurements and local weather forecasts for irrigation."""
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import hmac
import json
import os
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import urlopen

from db.core import transaction
from db.ingestion import record_moisture

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
SOIL = "soil_moisture_0_to_1cm"
RAIN = "rain"
FACILITY_SQL = """SELECT f.id,f.code,f.status,g.latitude,g.longitude
                  FROM facilities f JOIN green_sites g ON g.id=f.green_site_id"""


class WeatherError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def local_time(stamp):
    return stamp.astimezone().replace(tzinfo=None, microsecond=0)


def forecast(latitude, longitude, *, include_soil=False):
    fields = f"{RAIN},{SOIL}" if include_soil else RAIN
    params = urlencode({"latitude": latitude, "longitude": longitude, "hourly": fields,
                        "forecast_hours": 26, "timezone": "GMT", "precipitation_unit": "mm"})
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    try:
        with urlopen(f"{FORECAST_URL}?{params}", timeout=6) as response:
            body = json.load(response, parse_float=Decimal)
        hourly = body["hourly"]
        stamps = [datetime.fromisoformat(t).replace(tzinfo=timezone.utc) for t in hourly["time"]]
        if body["hourly_units"][RAIN] != "mm":
            raise ValueError("rain unit")
        by_time = dict(zip(stamps, hourly[RAIN], strict=True))
        values = [Decimal(str(by_time[now+timedelta(hours=i)])) for i in range(1, 25)]
        if not all(x.is_finite() and x >= 0 for x in values):
            raise ValueError("rain value")
        rain = sum(values).quantize(Decimal("0.01"))
        if not include_soil:
            return rain
        soil_by_time = dict(zip(stamps, hourly[SOIL], strict=True))
        moisture = Decimal(str(soil_by_time[now])) * 100
        if not moisture.is_finite() or not 0 <= moisture <= 100:
            raise ValueError("soil value")
        return moisture.quantize(Decimal("0.01")), rain, local_time(now)
    except (URLError, OSError, ValueError, InvalidOperation, KeyError, TypeError) as error:
        raise WeatherError("气象服务暂未返回完整数据，请稍后重试。",502) from error


def facility_location(facility_id):
    with transaction() as con, con.cursor() as cur:
        cur.execute(FACILITY_SQL+" WHERE f.id=%s", (facility_id,))
        facility = cur.fetchone()
    if not facility or facility["status"] == "停用":
        raise WeatherError("设施不存在或已停用。",404)
    return facility


def write_reading(facility_id, moisture, rain, measured_at, source, *, connection=None):
    with (nullcontext(connection) if connection else transaction()) as con, con.cursor() as cur:
        cur.execute("SELECT status FROM facilities WHERE id=%s FOR UPDATE", (facility_id,))
        facility = cur.fetchone()
        if not facility or facility["status"] == "停用":
            raise WeatherError("设施不存在或已停用。",404)
        cur.execute("""SELECT id,source,moisture FROM moisture_readings
                       WHERE facility_id=%s AND measured_at=%s""", (facility_id,measured_at))
        existing = cur.fetchone()
        if existing:
            if source=="气象接入" and existing["source"]!=source:
                record_moisture(cur,None,facility_id,moisture,rain,measured_at,source)
            if source == "气象接入" or (existing["source"] == source and existing["moisture"] == moisture):
                return existing["id"], False
            raise WeatherError("同一设施该时刻已有墒情记录。",409)
        cur.execute("""INSERT INTO moisture_readings(facility_id,moisture,forecast_rain,measured_at,source)
                       VALUES(%s,%s,%s,%s,%s)""", (facility_id,moisture,rain,measured_at,source))
        record_id = cur.lastrowid
        record_moisture(cur,record_id,facility_id,moisture,rain,measured_at,source)
        return record_id, True


def models_for_facility(facility_id, *, connection=None):
    facility = facility_location(facility_id)
    moisture, rain, stamp = forecast(facility["latitude"], facility["longitude"], include_soil=True)
    return write_reading(facility_id,moisture,rain,stamp,"气象接入",connection=connection)


def sensor_tokens():
    try:
        tokens = json.loads(os.getenv("GARDEN_SENSOR_TOKENS", "{}"))
        if not isinstance(tokens,dict) or any(not isinstance(v,str) or len(v)<24 for v in tokens.values()):
            raise ValueError
        if len(set(tokens.values()))!=len(tokens):
            raise ValueError
        return tokens
    except ValueError as error:
        raise WeatherError("设备采集密钥配置无效。",503) from error


def receive_sensor(payload, token):
    code = payload.get("facility_code")
    tokens = sensor_tokens()
    expected = tokens.get(code) if isinstance(code,str) else None
    if not expected or not hmac.compare_digest(expected.encode(), token.encode()):
        raise WeatherError("设备认证失败。",401)
    try:
        at = datetime.fromisoformat(str(payload.get("measured_at")))
        if at.tzinfo is None or not datetime.now(timezone.utc)-timedelta(days=1) <= at <= datetime.now(timezone.utc):
            raise ValueError
        stamp = local_time(at)
        moisture = Decimal(str(payload.get("moisture")))
        if not moisture.is_finite() or not 0 <= moisture <= 100:
            raise ValueError
        moisture = moisture.quantize(Decimal("0.01"))
    except (ValueError, InvalidOperation):
        raise WeatherError("含水率须在 0–100 之间，采样时间须带时区且在最近 24 小时。") from None
    with transaction() as con, con.cursor() as cur:
        cur.execute(FACILITY_SQL+" WHERE f.code=%s AND f.status<>'停用'",(code,))
        facility = cur.fetchone()
        if not facility:
            raise WeatherError("设施不存在或已停用。",404)
        cur.execute("""SELECT id,moisture,source FROM moisture_readings
                       WHERE facility_id=%s AND measured_at=%s""",(facility["id"],stamp))
        existing = cur.fetchone()
    if existing:
        if existing["source"] == "设备" and existing["moisture"] == moisture:
            return existing["id"], False
        raise WeatherError("同一设施该时刻已有墒情记录。",409)
    rain = forecast(facility["latitude"],facility["longitude"])
    return write_reading(facility["id"],moisture,rain,stamp,"设备")


def weather_loop(codes, minutes, stop, logger):
    while not stop.is_set():
        try:
            tokens = sensor_tokens()
            with transaction() as con, con.cursor() as cur:
                cur.execute("SELECT id,code FROM facilities WHERE status<>'停用'")
                sites = [r for r in cur.fetchall() if r["code"] in codes and r["code"] not in tokens]
            for site in sites:
                if stop.is_set():
                    break
                try:
                    models_for_facility(site["id"])
                except WeatherError as error:
                    logger.warning("气象同步 %s：%s",site["code"],error)
        except Exception:
            logger.exception("气象采集任务暂未完成，将在下次周期重试。")
        stop.wait(minutes*60)
