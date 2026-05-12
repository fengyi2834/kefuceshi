"""
WeChat Official Account (公众号) server callback — plain-text mode only.

Docs: https://developers.weixin.qq.com/doc/offiaccount/Basic_Information/Access_Overview.html
Configure URL: https://YOUR_DOMAIN/wx/callback  (GET verify + POST messages)
"""
from __future__ import annotations

import hashlib
import time
import xml.etree.ElementTree as ET
from typing import Any

# Passive text reply safe upper bound (official limit 2048 bytes for UTF-8 text).
WECHAT_TEXT_REPLY_MAX = 2000


def verify_wechat_signature(token: str, timestamp: str, nonce: str, signature: str) -> bool:
    if not (token and signature and timestamp and nonce):
        return False
    arr = sorted([str(token), str(timestamp), str(nonce)])
    digest = hashlib.sha1("".join(arr).encode("utf-8")).hexdigest()
    return digest == str(signature)


def parse_wechat_xml(body: str) -> dict[str, str]:
    root = ET.fromstring(body)
    out: dict[str, str] = {}
    for child in root:
        tag = str(child.tag or "")
        text = (child.text or "").strip()
        out[tag] = text
    return out


def cdata_safe(text: str) -> str:
    return (text or "").replace("]]>", "]] >")


def build_text_reply_xml(*, to_user: str, from_user: str, content: str) -> str:
    body = cdata_safe(content)[:WECHAT_TEXT_REPLY_MAX]
    ts = int(time.time())
    return (
        "<xml>"
        f"<ToUserName><![CDATA[{cdata_safe(to_user)}]]></ToUserName>"
        f"<FromUserName><![CDATA[{cdata_safe(from_user)}]]></FromUserName>"
        f"<CreateTime>{ts}</CreateTime>"
        "<MsgType><![CDATA[text]]></MsgType>"
        f"<Content><![CDATA[{body}]]></Content>"
        "</xml>"
    )


def extract_text_message(fields: dict[str, str]) -> tuple[str, str, str]:
    """Returns (from_openid, to_username, user_text). Empty user_text if not a text message."""
    from_user = str(fields.get("FromUserName", "")).strip()
    to_user = str(fields.get("ToUserName", "")).strip()
    msg_type = str(fields.get("MsgType", "")).strip()
    if msg_type != "text":
        return from_user, to_user, ""
    return from_user, to_user, str(fields.get("Content", "")).strip()
