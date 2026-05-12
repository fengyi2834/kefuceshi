from __future__ import annotations

import os
import unittest
from unittest.mock import patch

import app as app_module


class AppRuntimeTests(unittest.TestCase):
    def test_lab_host_prefers_app_host_env(self) -> None:
        with patch.dict(os.environ, {"APP_HOST": "0.0.0.0"}, clear=False):
            self.assertEqual(app_module._lab_host(), "0.0.0.0")

    def test_lab_port_prefers_port_then_app_port(self) -> None:
        with patch.dict(os.environ, {"PORT": "18787", "APP_PORT": "29999"}, clear=False):
            self.assertEqual(app_module._lab_port(), 18787)
        with patch.dict(os.environ, {"APP_PORT": "19999"}, clear=True):
            self.assertEqual(app_module._lab_port(), 19999)

    def test_require_admin_access_accepts_header_token(self) -> None:
        with patch.dict(os.environ, {"ADMIN_ACCESS_TOKEN": "token-666666"}, clear=False):
            with app_module.app.test_request_context(
                "/cs/chat",
                headers={"X-Admin-Token": "token-666666"},
                environ_base={"REMOTE_ADDR": "172.17.0.1"},
            ):
                allowed, denial = app_module.require_admin_access()
        self.assertTrue(allowed)
        self.assertIsNone(denial)

    def test_require_admin_access_accepts_form_token(self) -> None:
        with patch.dict(os.environ, {"ADMIN_ACCESS_TOKEN": "token-666666"}, clear=False):
            with app_module.app.test_request_context(
                "/cs/review/apply",
                method="POST",
                data={"admin_access_token": "token-666666"},
                environ_base={"REMOTE_ADDR": "172.17.0.1"},
            ):
                allowed, denial = app_module.require_admin_access()
        self.assertTrue(allowed)
        self.assertIsNone(denial)
