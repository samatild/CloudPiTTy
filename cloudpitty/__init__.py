import logging
import mimetypes

from flask import Flask, session

from .auth import AzureAuthService
from .azure import AzureResourceService
from .config import load_config
from .routes import bp
from .storage import PersistentStateStore

# Ensure Flask serves .webmanifest with the correct MIME type
mimetypes.add_type("application/manifest+json", ".webmanifest")


def create_app() -> Flask:
    app = Flask(__name__)
    runtime = load_config()

    app.config.update(
        SECRET_KEY=runtime.secret_key,
        SESSION_COOKIE_NAME=runtime.session_cookie_name,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=runtime.session_cookie_secure,
    )
    app.logger.setLevel(getattr(logging, runtime.log_level, logging.INFO))

    store = PersistentStateStore(runtime.app_data_dir)
    auth_service = AzureAuthService(runtime, store)
    azure_service = AzureResourceService(auth_service)

    app.extensions["cloudpitty.runtime"] = runtime
    app.extensions["cloudpitty.store"] = store
    app.extensions["cloudpitty.auth"] = auth_service
    app.extensions["cloudpitty.azure"] = azure_service

    @app.before_request
    def ensure_csrf_token() -> None:
        session.setdefault("_csrf_token", store.new_csrf_token())

    @app.context_processor
    def inject_template_globals() -> dict[str, object]:
        return {"csrf_token": session.get("_csrf_token")}

    app.register_blueprint(bp)
    return app
