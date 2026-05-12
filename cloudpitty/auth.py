from __future__ import annotations

import logging
from dataclasses import dataclass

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

    def _build_credential(self, interactive: bool) -> InteractiveBrowserCredential:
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
            "Building InteractiveBrowserCredential interactive=%s has_record=%s client_override=%s additional_tenants=*",
            interactive,
            record is not None,
            bool(self.config.azure_client_id),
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
