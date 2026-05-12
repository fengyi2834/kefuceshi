from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from project_settings import load_local_settings


class ProjectSettingsTests(unittest.TestCase):
    def test_empty_cs_env_does_not_wipe_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "local_settings.json").write_text(
                json.dumps({"cs_api_key": "sk-from-file", "cs_base_url": "https://file.example/v1"}),
                encoding="utf-8",
            )
            os.environ["CS_API_KEY"] = ""
            os.environ["CS_BASE_URL"] = "   "
            try:
                s = load_local_settings(root)
                self.assertEqual(s["cs_api_key"], "sk-from-file")
                self.assertEqual(s["cs_base_url"], "https://file.example/v1")
            finally:
                os.environ.pop("CS_API_KEY", None)
                os.environ.pop("CS_BASE_URL", None)

    def test_parent_local_settings_merged_before_child(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "child"
            root.mkdir()
            parent = root.parent
            (parent / "local_settings.json").write_text(
                json.dumps({"cs_api_key": "sk-parent", "openai_model": "parent-model"}),
                encoding="utf-8",
            )
            (root / "local_settings.json").write_text(
                json.dumps({"openai_model": "child-model"}),
                encoding="utf-8",
            )
            s = load_local_settings(root)
            self.assertEqual(s["cs_api_key"], "sk-parent")
            self.assertEqual(s["openai_model"], "child-model")
