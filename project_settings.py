from __future__ import annotations

import json
import os
from pathlib import Path

DEFAULT_SETTINGS = {
    "openai_api_key": "",
    "openai_base_url": "https://api.openai.com/v1",
    "openai_model": "gpt-4o-mini",
    # AMap (Gaode) keys
    # - amap_web_key: Web服务 API Key（后端请求 POI）
    # - amap_js_key: JS API Key（前端地图展示/框选）
    # - amap_security_js_code: 安全密钥（部分账户/配置下前端底图渲染必需）
    "amap_web_key": "",
    "amap_js_key": "",
    "amap_security_js_code": "",
    # Customer service (sales agent)
    "admin_access_token": "",
    "cs_model": "gpt-4o-mini",
    "cs_temperature": "0.2",
    "cs_api_key": "",
    "cs_base_url": "https://api.openai.com/v1",
    "cs_kb_dir": "knowledge_base",
    "cs_rollout_percent": "100",
    "cs_rollout_allowlist": "",
    "cs_db_backend": "sqlite",
    "cs_db_path": "web_runs/sales_cs.sqlite",
    "cs_db_host": "127.0.0.1",
    "cs_db_port": "3306",
    "cs_db_user": "",
    "cs_db_password": "",
    "cs_db_name": "ai_customer_service",
    "cs_db_charset": "utf8mb4",
    "app_host": "127.0.0.1",
    "app_port": "7860",
    "app_trust_proxy": "0",
    "app_proxy_hops": "1",
    "app_public_base_url": "",
    # WeChat Official Account (plain mode): server URL token (not AppSecret).
    "wechat_token": "",
}


def _normalize_setting(value: object, default: str) -> str:
    text = str(value or "").strip()
    return text or default


def _merge_local_settings_file(path: Path, settings: dict[str, str]) -> None:
    if not path.is_file():
        return
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return
    if not isinstance(raw, dict):
        return
    for key in settings:
        settings[key] = _normalize_setting(raw.get(key, settings[key]), settings[key])


def _apply_nonempty_env(settings: dict[str, str], env_name: str, key: str) -> None:
    """If env var is set and non-empty after strip, override settings[key]; otherwise keep file/default."""
    if env_name not in os.environ:
        return
    val = str(os.environ.get(env_name, "") or "").strip()
    if val:
        settings[key] = val


def load_local_settings(base_dir: str | Path | None = None) -> dict[str, str]:
    root = Path(base_dir) if base_dir is not None else Path(__file__).resolve().parent
    settings = DEFAULT_SETTINGS.copy()
    settings_path = root / "local_settings.json"
    parent_path = root.parent / "local_settings.json"
    if parent_path.resolve() != settings_path.resolve():
        _merge_local_settings_file(parent_path, settings)
    _merge_local_settings_file(settings_path, settings)

    _apply_nonempty_env(settings, "OPENAI_API_KEY", "openai_api_key")
    _apply_nonempty_env(settings, "OPENAI_BASE_URL", "openai_base_url")
    _apply_nonempty_env(settings, "OPENAI_MODEL", "openai_model")
    _apply_nonempty_env(settings, "AMAP_WEB_KEY", "amap_web_key")
    _apply_nonempty_env(settings, "AMAP_JS_KEY", "amap_js_key")
    _apply_nonempty_env(settings, "AMAP_SECURITY_JS_CODE", "amap_security_js_code")
    _apply_nonempty_env(settings, "ADMIN_ACCESS_TOKEN", "admin_access_token")
    _apply_nonempty_env(settings, "CS_MODEL", "cs_model")
    _apply_nonempty_env(settings, "CS_TEMPERATURE", "cs_temperature")
    _apply_nonempty_env(settings, "CS_API_KEY", "cs_api_key")
    _apply_nonempty_env(settings, "CS_BASE_URL", "cs_base_url")
    _apply_nonempty_env(settings, "CS_KB_DIR", "cs_kb_dir")
    _apply_nonempty_env(settings, "CS_ROLLOUT_PERCENT", "cs_rollout_percent")
    _apply_nonempty_env(settings, "CS_ROLLOUT_ALLOWLIST", "cs_rollout_allowlist")
    _apply_nonempty_env(settings, "CS_DB_BACKEND", "cs_db_backend")
    _apply_nonempty_env(settings, "CS_DB_PATH", "cs_db_path")
    _apply_nonempty_env(settings, "CS_DB_HOST", "cs_db_host")
    _apply_nonempty_env(settings, "CS_DB_PORT", "cs_db_port")
    _apply_nonempty_env(settings, "CS_DB_USER", "cs_db_user")
    _apply_nonempty_env(settings, "CS_DB_PASSWORD", "cs_db_password")
    _apply_nonempty_env(settings, "CS_DB_NAME", "cs_db_name")
    _apply_nonempty_env(settings, "CS_DB_CHARSET", "cs_db_charset")
    _apply_nonempty_env(settings, "APP_HOST", "app_host")
    _apply_nonempty_env(settings, "APP_PORT", "app_port")
    _apply_nonempty_env(settings, "APP_TRUST_PROXY", "app_trust_proxy")
    _apply_nonempty_env(settings, "APP_PROXY_HOPS", "app_proxy_hops")
    _apply_nonempty_env(settings, "APP_PUBLIC_BASE_URL", "app_public_base_url")
    _apply_nonempty_env(settings, "WECHAT_TOKEN", "wechat_token")
    return settings
    
