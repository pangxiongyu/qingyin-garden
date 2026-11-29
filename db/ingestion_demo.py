"""Send labeled local IoT and city demonstration events to the running web server."""
import argparse
from datetime import datetime, timezone
import hmac
import json
import os
from secrets import token_hex
from time import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from db.core import RUNTIME
from db.ingestion import configured_map, document


def configure_demo():
    path = RUNTIME / "integrations.local.json"
    RUNTIME.mkdir(parents=True,exist_ok=True)
    local = json.loads(path.read_text("utf-8-sig")) if path.is_file() else {}
    devices = local.setdefault("GARDEN_DEVICE_CHANNELS",{})
    cities = local.setdefault("GARDEN_CITY_CHANNELS",{})
    devices.setdefault("demo-soil-1",{"secret":token_hex(24),"facility_code":"SS-001",
                                       "metrics":["soil_moisture","air_temperature"]})
    devices.setdefault("demo-water-2",{"secret":token_hex(24),"facility_code":"SS-002",
                                        "metrics":["water_flow","rainfall","air_humidity"]})
    cities.setdefault("demo-city",{"secret":token_hex(24),"green_sites":["GD-001","GD-002"]})
    tmp = path.with_suffix(f".{token_hex(8)}.tmp")
    with os.fdopen(os.open(tmp,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600),"w",encoding="utf-8") as out:
        json.dump(local,out,ensure_ascii=False,indent=2)
    os.replace(tmp,path)


def submit(base, path, data, headers):
    request = Request(base+path,data=data,headers={**headers,"Content-Type":"application/json"})
    try:
        with urlopen(request,timeout=10) as response:
            result = json.load(response)
    except HTTPError as error:
        raise SystemExit(f"接入请求失败（HTTP {error.code}）。请核对演示通道配置。") from None
    except URLError:
        raise SystemExit("无法连接本地青荫网页服务，请先启动系统。") from None
    print(f"接入记录 #{result['id']} · {result['quality']}")


def main():
    parser = argparse.ArgumentParser(description="向本机青荫发送带签名的课程演示数据")
    parser.add_argument("--port",type=int,default=8767)
    args = parser.parse_args()
    configure_demo()
    devices = configured_map("GARDEN_DEVICE_CHANNELS")
    cities = configured_map("GARDEN_CITY_CHANNELS")
    if not {"demo-soil-1","demo-water-2"} <= devices.keys() or "demo-city" not in cities:
        raise SystemExit("运行环境覆盖了本机演示通道配置。")
    base = f"http://127.0.0.1:{args.port}"
    at = datetime.now(timezone.utc).isoformat()
    for device,metric,unit,value in (
        ("demo-soil-1","soil_moisture","%",27),
        ("demo-soil-1","air_temperature","°C",19.7),
        ("demo-water-2","water_flow","m³/h",3.25),
        ("demo-water-2","rainfall","mm",1.2),
        ("demo-water-2","air_humidity","%",105),
    ):
        payload = {"device_id":device,"event_id":"demo-"+token_hex(8),"metric":metric,"unit":unit,
                   "value":value,"observed_at":at}
        print(f"{device} · {metric}",end=" · ")
        submit(base,"/api/ingestion/devices",document(payload).encode(),
               {"Authorization":"Bearer "+devices[device]["secret"]})
    path = "/api/ingestion/city/demo-city"
    city = document({"event_id":"demo-"+token_hex(8),"green_site_code":"GD-001","type":"设施损坏",
                     "location":"清溪公园东侧步道","description":"演示来件。模拟步道指示牌需要现场核查。",
                     "observed_at":at}).encode()
    stamp = str(int(time()))
    signature = hmac.digest(cities["demo-city"]["secret"].encode(),f"{stamp}\nPOST\n{path}\n".encode()+city,"sha256").hex()
    print("城管演示 ·",end=" ")
    submit(base,path,city,{"X-Garden-Timestamp":stamp,"X-Garden-Signature":signature})


if __name__ == "__main__":
    main()
