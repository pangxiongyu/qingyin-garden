"""Stripe Checkout transport. All amounts are integer minor units."""
import hmac
import json
from time import time
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

from db.ingestion import IntakeError, settings

BASE = "https://api.stripe.com/v1/checkout/sessions"


def api_key():
    key = settings("STRIPE_SECRET_KEY")
    if not isinstance(key,str) or not key.startswith(("sk_test_","sk_live_")):
        raise IntakeError("支付尚未启用，请配置 Stripe 商户密钥。",503)
    return key


def stripe_session(session_id=None, *, payment=None, key):
    headers = {"Authorization":"Bearer "+key,"Stripe-Version":"2024-06-20"}
    data = None
    url = BASE
    if payment is None:
        url += "/" + session_id
    else:
        app_url = settings("GARDEN_PUBLIC_URL","http://127.0.0.1:8767")
        parsed = urlsplit(app_url)
        local = parsed.hostname in ("localhost","127.0.0.1")
        if (parsed.username or not parsed.hostname or parsed.query or parsed.fragment or
            (parsed.scheme!="https" and not (local and key.startswith("sk_test_")))):
            raise IntakeError("正式支付需要有效的 HTTPS 系统地址。",503)
        back = app_url.rstrip("/") + "/workspace/#/adoption_payments"
        raw = {
            "mode":"payment","success_url":back,"cancel_url":back,
            "client_reference_id":payment["order_ref"],
            "metadata[order_ref]":payment["order_ref"],
            "line_items[0][quantity]":1,
            "line_items[0][price_data][currency]":payment["currency"],
            "line_items[0][price_data][unit_amount]":payment["amount_minor"],
            "line_items[0][price_data][product_data][name]":f"青荫认养协议 #{payment['agreement_id']}",
        }
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        headers["Idempotency-Key"] = payment["order_ref"]+"-"+(session_id or "initial")
        data = urlencode(raw).encode()
    try:
        with urlopen(Request(url,data=data,headers=headers),timeout=10) as response:
            result = json.loads(response.read(256*1024))
        if not isinstance(result,dict) or result.get("object")!="checkout.session":
            raise ValueError()
        return result
    except (OSError,ValueError):
        raise IntakeError("暂未能连接 Stripe 支付，请稍后重试。",502) from None


def verify_webhook(payload, signature):
    secret = settings("STRIPE_WEBHOOK_SECRET")
    if not isinstance(secret,str) or not secret.startswith("whsec_") or len(secret)<20:
        raise IntakeError("尚未配置 Stripe 回调签名密钥。",503)
    parts = [part.strip().partition("=") for part in signature.split(",")]
    stamps = [value for name,sep,value in parts if name=="t" and sep]
    signatures = [value for name,sep,value in parts if name=="v1" and sep]
    if (len(stamps)!=1 or not stamps[0].isascii() or not stamps[0].isdecimal() or
        len(stamps[0])>12 or abs(time()-int(stamps[0]))>300):
        raise IntakeError("Stripe 回调时间已过期或无效。",401)
    expected = hmac.digest(secret.encode(),stamps[0].encode()+b"."+payload,"sha256").hex()
    if not any(hmac.compare_digest(expected.encode(),digest.encode()) for digest in signatures):
        raise IntakeError("Stripe 回调签名校验失败。",401)
