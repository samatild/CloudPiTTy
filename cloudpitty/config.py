from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


ARM_SCOPE = "https://management.azure.com/.default"
DEFAULT_TENANT = "organizations"


@dataclass(frozen=True)
class AppConfig:
    secret_key: str
    session_cookie_name: str
    session_cookie_secure: bool
    app_data_dir: Path
    azure_tenant_id: str
    azure_client_id: str | None
    azure_authority_host: str
    azure_auth_port: int
    log_level: str
    azure_scopes: tuple[str, ...]

    @property
    def auth_configured(self) -> bool:
        return True

    @property
    def authority(self) -> str:
        return f"{self.azure_authority_host.rstrip('/')}/{self.azure_tenant_id}"


def _env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.lower() in {"1", "true", "yes", "on"}


def load_config() -> AppConfig:
    app_data_dir = Path(os.getenv("CLOUDPITTY_APP_DATA", "data")).resolve()
    return AppConfig(
        secret_key=os.getenv("FLASK_SECRET_KEY", "dev-only-cloudpitty-secret"),
        session_cookie_name=os.getenv("CLOUDPITTY_SESSION_COOKIE", "cloudpitty_session"),
        session_cookie_secure=_env_bool("CLOUDPITTY_SESSION_COOKIE_SECURE", False),
        app_data_dir=app_data_dir,
        azure_tenant_id=os.getenv("AZURE_TENANT_ID", DEFAULT_TENANT),
        azure_client_id=os.getenv("AZURE_CLIENT_ID") or None,
        azure_authority_host=os.getenv("AZURE_AUTHORITY_HOST", "https://login.microsoftonline.com"),
        azure_auth_port=int(os.getenv("AZURE_AUTH_PORT", "8400")),
        log_level=os.getenv("CLOUDPITTY_LOG_LEVEL", "INFO").upper(),
        azure_scopes=(
            ARM_SCOPE,
        ),
    )
