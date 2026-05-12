from __future__ import annotations

import json
import secrets
from pathlib import Path
from typing import Any


class PersistentStateStore:
    def __init__(self, app_data_dir: Path) -> None:
        self.app_data_dir = app_data_dir
        self.app_data_dir.mkdir(parents=True, exist_ok=True)
        self.settings_path = self.app_data_dir / "settings.json"
        self.token_cache_path = self.app_data_dir / "token_cache.json"

    def load_settings(self) -> dict[str, Any]:
        if not self.settings_path.exists():
            return {}
        return json.loads(self.settings_path.read_text(encoding="utf-8"))

    def save_settings(self, settings: dict[str, Any]) -> None:
        self.settings_path.write_text(
            json.dumps(settings, indent=2, sort_keys=True),
            encoding="utf-8",
        )

    def load_token_cache(self) -> str | None:
        if not self.token_cache_path.exists():
            return None
        return self.token_cache_path.read_text(encoding="utf-8")

    def save_token_cache(self, cache_state: str) -> None:
        self.token_cache_path.write_text(cache_state, encoding="utf-8")

    def clear_token_cache(self) -> None:
        if self.token_cache_path.exists():
            self.token_cache_path.unlink()

    def clear_auth_state(self) -> None:
        settings = self.load_settings()
        for key in ("account", "auth_record", "tenant_id", "subscription_id", "resource_group"):
            settings.pop(key, None)
        self.save_settings(settings)
        self.clear_token_cache()

    def new_csrf_token(self) -> str:
        return secrets.token_urlsafe(32)
