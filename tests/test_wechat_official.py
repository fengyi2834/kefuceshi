from __future__ import annotations

import hashlib
import unittest

from wechat_official import build_text_reply_xml, verify_wechat_signature


class WeChatOfficialTests(unittest.TestCase):
    def test_verify_signature_known(self) -> None:
        token = "testtoken"
        timestamp = "1400000000"
        nonce = "abcdef"
        arr = sorted([token, timestamp, nonce])
        expected = hashlib.sha1("".join(arr).encode("utf-8")).hexdigest()
        self.assertTrue(verify_wechat_signature(token, timestamp, nonce, expected))
        self.assertFalse(verify_wechat_signature(token, timestamp, nonce, "deadbeef"))

    def test_build_text_xml_contains_cdata(self) -> None:
        xml = build_text_reply_xml(to_user="u1", from_user="o2", content="hello")
        self.assertIn("<ToUserName><![CDATA[u1]]></ToUserName>", xml)
        self.assertIn("<Content><![CDATA[hello]]></Content>", xml)
