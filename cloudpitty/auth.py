from __future__ import annotations

import logging
import threading
import webbrowser
from dataclasses import dataclass, field

from azure.core.credentials import AccessToken, TokenCredential
from azure.core.exceptions import ClientAuthenticationError
from azure.identity import (
    AuthenticationRecord,
    AuthenticationRequiredError,
    DeviceCodeCredential,
    InteractiveBrowserCredential,
    TokenCachePersistenceOptions,
)

from .config import ARM_SCOPE, AppConfig
from .storage import PersistentStateStore

_HEADLESS_ERRORS = ("failed to open a browser", "no browser")


def _make_all_interfaces_server_class():
    """Build a server class that binds to 0.0.0.0 so Docker port mapping works.

    The Azure Identity redirect server normally binds to ``localhost``
    (127.0.0.1) which is unreachable through Docker's port forwarding.
    This wrapper keeps the redirect URI as ``http://localhost:PORT`` for Azure
    but binds the socket to ``0.0.0.0`` so the callback arrives.
    """
    from azure.identity._internal.auth_code_redirect_handler import AuthCodeRedirectServer

    class _AllInterfacesServer(AuthCodeRedirectServer):
        def __init__(self, hostname: str, port: int, timeout: int) -> None:
            super().__init__("0.0.0.0", port, timeout)

    return _AllInterfacesServer


@dataclass
class RedirectAuthAttempt:
    """Tracks a redirect-based browser auth attempt."""
    auth_url: str | None = None
    url_ready: threading.Event = field(default_factory=threading.Event)
    completed: threading.Event = field(default_factory=threading.Event)
    status: str = "pending"  # pending | succeeded | failed
    user: AuthenticatedUser | None = None
    error: str | None = None


class AzureAuthError(RuntimeError):
    pass


@dataclass(frozen=True)
class AuthenticatedUser:
    username: str
    display_name: str


class CloudPittyCredential(TokenCredential):
    def __init__(self, auth_service: "AzureAuthService", tenant_id: str | None = None) -> None:
        self.auth_service = auth_service
        self.tenant_id = tenant_id

    def get_token(self, *scopes: str, **kwargs: object) -> AccessToken:
        if self.tenant_id and "tenant_id" not in kwargs:
            kwargs["tenant_id"] = self.tenant_id
        return self.auth_service.acquire_access_token(scopes or [ARM_SCOPE], **kwargs)


class AzureAuthService:
    def __init__(self, config: AppConfig, store: PersistentStateStore) -> None:
        self.config = config
        self.store = store
        self.logger = logging.getLogger(__name__)

    def authenticate_interactively(self) -> AuthenticatedUser:
        credential = self._build_credential(interactive=True)
        self.logger.info(
            "Starting interactive Azure browser sign-in for tenant=%s client_id=%s scopes=%s port=%s",
            self.config.azure_tenant_id,
            self.config.azure_client_id or "azure-identity-default",
            list(self.config.azure_scopes),
            self.config.azure_auth_port,
        )
        try:
            record = credential.authenticate(scopes=list(self.config.azure_scopes))
        except (ClientAuthenticationError, Exception) as exc:
            self.logger.exception("Interactive Azure browser sign-in failed")
            raise AzureAuthError(str(exc)) from exc

        return self._finish_auth(credential, record)

    def start_redirect_auth(self) -> RedirectAuthAttempt:
        """Start browser auth with URL capture for headless environments.

        Intercepts ``webbrowser.open`` so the auth URL is captured rather than
        opened locally.  The caller should redirect the user's browser to the
        captured URL.  The credential's built-in redirect server will handle the
        callback, and the attempt object tracks progress.
        """
        attempt = RedirectAuthAttempt()
        credential = self._build_credential(interactive=True, bind_all_interfaces=True)
        scopes = list(self.config.azure_scopes)
        original_open = webbrowser.open

        def _capture_open(url: str, *args: object, **kwargs: object) -> bool:
            attempt.auth_url = url
            attempt.url_ready.set()
            self.logger.info("Captured Azure auth redirect URL (length=%d)", len(url))
            return True  # pretend the browser opened

        def _run_auth() -> None:
            try:
                record = credential.authenticate(scopes=scopes)
                user = self._finish_auth(credential, record)
                attempt.user = user
                attempt.status = "succeeded"
                self.logger.info("Redirect-based browser auth succeeded for %s", user.username)
            except Exception as exc:
                attempt.error = str(exc)
                attempt.status = "failed"
                self.logger.warning("Redirect-based browser auth failed: %s", exc)
            finally:
                webbrowser.open = original_open
                attempt.completed.set()

        # Patch webbrowser.open BEFORE starting the thread
        webbrowser.open = _capture_open

        thread = threading.Thread(target=_run_auth, daemon=True)
        thread.start()

        # Wait for the URL to be captured (should happen within seconds)
        if not attempt.url_ready.wait(timeout=15):
            webbrowser.open = original_open
            attempt.status = "failed"
            attempt.error = "Timed out waiting for Azure auth URL"
            self.logger.warning("Redirect auth: timed out waiting for URL capture")

        return attempt

    def _authenticate_device_code(self) -> AuthenticatedUser:
        cache_options = TokenCachePersistenceOptions(
            name="cloudpitty",
            allow_unencrypted_storage=True,
        )
        dc_kwargs: dict[str, object] = {
            "cache_persistence_options": cache_options,
            "additionally_allowed_tenants": ["*"],
            "tenant_id": self.config.azure_tenant_id,
        }
        if self.config.azure_client_id:
            dc_kwargs["client_id"] = self.config.azure_client_id

        # Store the last device-code message so the UI can show it
        self._last_device_code_message: str | None = None

        def _prompt_callback(verification_uri: str, user_code: str, expires_on: object) -> None:
            msg = f"To sign in, visit {verification_uri} and enter code {user_code}"
            self._last_device_code_message = msg
            self.logger.warning("DEVICE CODE AUTH: %s", msg)
            print(f"\n{'='*60}\n  CLOUDPITTY DEVICE CODE SIGN-IN\n  {msg}\n{'='*60}\n", flush=True)

        dc_kwargs["prompt_callback"] = _prompt_callback
        credential = DeviceCodeCredential(**dc_kwargs)

        try:
            record = credential.authenticate(scopes=list(self.config.azure_scopes))
        except ClientAuthenticationError as exc:
            self.logger.exception("Device-code Azure sign-in failed")
            raise AzureAuthError(str(exc)) from exc

        return self._finish_auth(credential, record)

    def _finish_auth(self, credential: object, record: AuthenticationRecord) -> AuthenticatedUser:
        token = credential.get_token(ARM_SCOPE)
        self.logger.info(
            "Azure sign-in completed for username=%s tenant=%s token_expires_on=%s",
            record.username,
            record.tenant_id,
            token.expires_on,
        )
        if not token.token or not token.expires_on:
            self.logger.error(
                "Azure sign-in finished without a usable ARM access token for username=%s",
                record.username,
            )
            raise AzureAuthError(
                "Azure login completed, but no Azure Resource Manager access token was issued for this session."
            )

        settings = self.store.load_settings()
        settings["account"] = {
            "username": record.username,
            "display_name": record.username,
        }
        settings["auth_record"] = record.serialize()
        self.store.save_settings(settings)
        return AuthenticatedUser(username=record.username, display_name=record.username)

    def get_cached_user(self) -> AuthenticatedUser | None:
        settings = self.store.load_settings()
        account = settings.get("account")
        if not account:
            return None
        return AuthenticatedUser(
            username=account.get("username", "unknown"),
            display_name=account.get("display_name", account.get("username", "unknown")),
        )

    def acquire_access_token(
        self,
        scopes: list[str] | tuple[str, ...] | None = None,
        **kwargs: object,
    ) -> AccessToken:
        token_scopes = list(scopes or [ARM_SCOPE])
        credential = self._build_credential(interactive=False)
        self.logger.debug("Acquiring cached Azure token for scopes=%s", token_scopes)
        try:
            token = credential.get_token(*token_scopes, **kwargs)
        except AuthenticationRequiredError as exc:
            self.logger.warning("Azure cached token unavailable; re-authentication required")
            raise AzureAuthError("Azure session needs interactive sign-in again.") from exc
        except ClientAuthenticationError as exc:
            self.logger.exception("Azure cached token acquisition failed")
            raise AzureAuthError(str(exc)) from exc

        if not token.token or not token.expires_on:
            self.logger.error("Azure token acquisition returned an unusable token object")
            raise AzureAuthError("Azure login succeeded but no usable access token was returned.")
        return token

    def get_sdk_credential(self, tenant_id: str | None = None) -> TokenCredential:
        return CloudPittyCredential(self, tenant_id=tenant_id)

    def sign_out(self) -> None:
        self.logger.info("Clearing CloudPitty local auth state")
        self.store.clear_auth_state()

    def _build_credential(self, interactive: bool, bind_all_interfaces: bool = False) -> InteractiveBrowserCredential:
        cache_options = TokenCachePersistenceOptions(
            name="cloudpitty",
            allow_unencrypted_storage=True,
        )
        cached_user = self.get_cached_user()
        record = self._load_auth_record()
        credential_kwargs: dict[str, object] = {
            "disable_automatic_authentication": not interactive,
            "cache_persistence_options": cache_options,
            "timeout": 300,
            "additionally_allowed_tenants": ["*"],
        }

        if bind_all_interfaces:
            credential_kwargs["_server_class"] = _make_all_interfaces_server_class()
            credential_kwargs["redirect_uri"] = f"http://localhost:{self.config.azure_auth_port}"

        if record is not None:
            credential_kwargs["authentication_record"] = record
        else:
            credential_kwargs["tenant_id"] = self.config.azure_tenant_id
            credential_kwargs["authority"] = self.config.azure_authority_host
            if cached_user:
                credential_kwargs["login_hint"] = cached_user.username
            if self.config.azure_client_id:
                credential_kwargs["client_id"] = self.config.azure_client_id

        self.logger.debug(
            "Building InteractiveBrowserCredential interactive=%s has_record=%s bind_all=%s additional_tenants=*",
            interactive,
            record is not None,
            bind_all_interfaces,
        )
        return InteractiveBrowserCredential(**credential_kwargs)

    def _load_auth_record(self) -> AuthenticationRecord | None:
        settings = self.store.load_settings()
        record_state = settings.get("auth_record")
        if not record_state:
            return None
        try:
            return AuthenticationRecord.deserialize(record_state)
        except Exception:
            self.logger.exception("Stored Azure auth record could not be deserialized; clearing auth state")
            self.store.clear_auth_state()
            return None
