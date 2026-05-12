from __future__ import annotations

import threading
import uuid
from http import HTTPStatus
from typing import Any

from flask import (
    Blueprint,
    Response,
    current_app,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from .auth import AuthenticatedUser, AzureAuthError, AzureAuthService, RedirectAuthAttempt
from .azure import AzureOperationError, AzureResourceService, VMRecord, VM_IMAGE_CATALOG, VM_SKU_CATALOG, DISK_TIER_CATALOG
from .config import AppConfig
from .storage import PersistentStateStore

bp = Blueprint("main", __name__)

# In-memory store for background login attempts
_login_attempts: dict[str, dict] = {}
# In-memory store for redirect-based auth attempts
_redirect_attempts: dict[str, RedirectAuthAttempt] = {}


def _runtime() -> AppConfig:
    return current_app.extensions["cloudpitty.runtime"]


def _store() -> PersistentStateStore:
    return current_app.extensions["cloudpitty.store"]


def _auth() -> AzureAuthService:
    return current_app.extensions["cloudpitty.auth"]


def _azure() -> AzureResourceService:
    return current_app.extensions["cloudpitty.azure"]


def _current_user() -> AuthenticatedUser | None:
    user = session.get("user")
    if user:
        return AuthenticatedUser(
            username=user["username"],
            display_name=user["display_name"],
        )
    return _auth().get_cached_user()


def _require_user() -> AuthenticatedUser:
    user = _current_user()
    if not user:
        raise AzureAuthError("Sign in to Azure before using the dashboard.")
    return user


def _require_scope() -> tuple[str | None, str, str]:
    settings = _store().load_settings()
    tenant_id = settings.get("tenant_id")
    subscription_id = settings.get("subscription_id")
    resource_group = settings.get("resource_group")
    if not subscription_id or not resource_group:
        raise AzureOperationError("Choose a subscription and resource group first.")
    return tenant_id, subscription_id, resource_group


def _verify_csrf() -> None:
    token = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token")
    if not token or token != session.get("_csrf_token"):
        raise AzureOperationError("The request was rejected because the CSRF token was missing or invalid.")


def _serialize_vm(vm: VMRecord) -> dict[str, Any]:
    return vm.to_dict()


@bp.get("/")
def index() -> str | Response:
    settings = _store().load_settings()
    user = _current_user()
    # If fully onboarded, go straight to the dashboard
    if user and settings.get("subscription_id") and settings.get("resource_group"):
        return redirect(url_for("main.dashboard"))
    return render_template(
        "index.html",
        auth_configured=_runtime().auth_configured,
        user=user,
        active_subscription=settings.get("subscription_id"),
        active_resource_group=settings.get("resource_group"),
    )


@bp.get("/healthz")
def healthz() -> Response:
    return jsonify({"status": "ok"})


@bp.get("/sw.js")
def service_worker() -> Response:
    """Serve the service worker from the root scope so the PWA covers all routes."""
    return current_app.send_static_file("sw.js")


@bp.get("/manifest.webmanifest")
def pwa_manifest() -> Response:
    """Serve PWA manifest from root path with correct MIME type."""
    resp = current_app.send_static_file("icons/site.webmanifest")
    resp.headers["Content-Type"] = "application/manifest+json"
    return resp


@bp.get("/auth/login")
def login() -> Response:
    current_app.logger.info("CloudPitty login requested")

    auth = _auth()

    # --- Tier 1: direct browser auth (works on bare metal / desktop) ---
    try:
        credential = auth._build_credential(interactive=True)
        record = credential.authenticate(scopes=list(auth.config.azure_scopes))
        user = auth._finish_auth(credential, record)
        session["user"] = {
            "username": user.username,
            "display_name": user.display_name,
        }
        current_app.logger.info("CloudPitty login succeeded (direct browser) for username=%s", user.username)
        flash(f"Signed in as {user.display_name}.", "success")
        return redirect(url_for("main.scope"))
    except Exception as exc:
        if not any(msg in str(exc).lower() for msg in ("failed to open a browser", "no browser")):
            current_app.logger.warning("CloudPitty login failed: %s", exc)
            flash(str(exc), "error")
            return redirect(url_for("main.index"))

    # --- Tier 2: redirect auth (headless but user has a browser, e.g. Docker Desktop) ---
    current_app.logger.info("No local browser — trying redirect-based auth")
    attempt = auth.start_redirect_auth()

    if attempt.auth_url and attempt.status == "pending":
        attempt_id = str(uuid.uuid4())
        _redirect_attempts[attempt_id] = attempt
        current_app.logger.info("Redirect auth started, sending user to Azure login (attempt=%s)", attempt_id)
        return render_template(
            "login_wait.html",
            attempt_id=attempt_id,
            mode="redirect",
            auth_url=attempt.auth_url,
            device_code_message=None,
        )

    # --- Tier 3: device code (true headless, no browser reachable) ---
    current_app.logger.warning("Redirect auth unavailable — falling back to device-code flow")
    attempt_id = str(uuid.uuid4())
    _login_attempts[attempt_id] = {"status": "pending", "message": None, "user": None, "error": None}

    def _run_device_code(app_obj: Any) -> None:
        with app_obj.app_context():
            try:
                user = auth._authenticate_device_code()
                _login_attempts[attempt_id]["user"] = {
                    "username": user.username,
                    "display_name": user.display_name,
                }
                _login_attempts[attempt_id]["status"] = "succeeded"
            except AzureAuthError as dc_exc:
                _login_attempts[attempt_id]["error"] = str(dc_exc)
                _login_attempts[attempt_id]["status"] = "failed"

    t = threading.Thread(target=_run_device_code, args=(current_app._get_current_object(),), daemon=True)
    t.start()

    # Wait briefly for the device-code prompt to be generated
    t.join(timeout=5)
    device_msg = getattr(auth, "_last_device_code_message", None)
    _login_attempts[attempt_id]["message"] = device_msg

    return render_template(
        "login_wait.html",
        attempt_id=attempt_id,
        mode="device_code",
        auth_url=None,
        device_code_message=device_msg,
    )


@bp.get("/auth/login/wait/<attempt_id>")
def login_wait(attempt_id: str) -> str | Response:
    # Check redirect attempts first, then device-code attempts
    if attempt_id in _redirect_attempts:
        attempt = _redirect_attempts[attempt_id]
        return render_template(
            "login_wait.html",
            attempt_id=attempt_id,
            mode="redirect",
            auth_url=attempt.auth_url,
            device_code_message=None,
        )

    attempt = _login_attempts.get(attempt_id)
    if not attempt:
        flash("Login session expired.", "error")
        return redirect(url_for("main.index"))
    return render_template(
        "login_wait.html",
        attempt_id=attempt_id,
        mode="device_code",
        auth_url=None,
        device_code_message=attempt.get("message"),
    )


@bp.get("/api/auth/login/<attempt_id>/status")
def login_status(attempt_id: str) -> Response:
    # --- Redirect auth attempts ---
    if attempt_id in _redirect_attempts:
        attempt = _redirect_attempts[attempt_id]
        if attempt.status == "succeeded" and attempt.user:
            session["user"] = {
                "username": attempt.user.username,
                "display_name": attempt.user.display_name,
            }
            flash(f"Signed in as {attempt.user.display_name}.", "success")
            _redirect_attempts.pop(attempt_id, None)
            return jsonify({"status": "succeeded", "redirect": url_for("main.scope")})
        if attempt.status == "failed":
            error = attempt.error or "Browser authentication failed"
            _redirect_attempts.pop(attempt_id, None)
            return jsonify({"status": "failed", "error": error})
        return jsonify({"status": "pending", "message": "Waiting for Azure sign-in to complete..."})

    # --- Device-code attempts ---
    attempt_dc = _login_attempts.get(attempt_id)
    if not attempt_dc:
        return jsonify({"status": "expired"}), HTTPStatus.NOT_FOUND

    # Refresh device-code message if it arrived after redirect
    if not attempt_dc.get("message"):
        auth = _auth()
        msg = getattr(auth, "_last_device_code_message", None)
        if msg:
            attempt_dc["message"] = msg

    if attempt_dc["status"] == "succeeded":
        user_data = attempt_dc["user"]
        session["user"] = user_data
        flash(f"Signed in as {user_data['display_name']}.", "success")
        _login_attempts.pop(attempt_id, None)
        return jsonify({"status": "succeeded", "redirect": url_for("main.scope")})

    if attempt_dc["status"] == "failed":
        error = attempt_dc.get("error", "Unknown error")
        _login_attempts.pop(attempt_id, None)
        return jsonify({"status": "failed", "error": error})

    return jsonify({"status": "pending", "message": attempt_dc.get("message")})


@bp.post("/auth/logout")
def logout() -> Response:
    try:
        _verify_csrf()
    except AzureOperationError as exc:
        flash(str(exc), "error")
        return redirect(url_for("main.index"))

    _auth().sign_out()
    session.pop("user", None)
    current_app.logger.info("CloudPitty local sign-out completed")
    flash("Signed out of the current web session.", "success")
    return redirect(url_for("main.index"))


@bp.get("/scope")
def scope() -> str | Response:
    try:
        user = _require_user()
        settings = _store().load_settings()
        tenants = _azure().list_tenants()
        tenant_ids = {tenant.id for tenant in tenants}
        selected_tenant = request.args.get("tenant_id") or settings.get("tenant_id")
        if selected_tenant not in tenant_ids:
            selected_tenant = tenants[0].id if tenants else None

        selected_subscription = request.args.get("subscription_id") or settings.get("subscription_id")
        subscriptions = _azure().list_subscriptions(selected_tenant)
        subscription_ids = {subscription.id for subscription in subscriptions}
        if selected_subscription not in subscription_ids:
            selected_subscription = None

        selected_resource_group = request.args.get("resource_group") or settings.get("resource_group")
        resource_groups = []
        if selected_tenant and selected_subscription:
            resource_groups = _azure().list_resource_groups(selected_subscription, tenant_id=selected_tenant)
        resource_group_names = {resource_group.name for resource_group in resource_groups}
        if selected_resource_group not in resource_group_names:
            selected_resource_group = None

        return render_template(
            "scope.html",
            user=user,
            tenants=tenants,
            subscriptions=subscriptions,
            resource_groups=resource_groups,
            selected_tenant=selected_tenant,
            selected_subscription=selected_subscription,
            selected_resource_group=selected_resource_group,
        )
    except AzureAuthError as exc:
        session.pop("user", None)
        flash(str(exc), "error")
        return redirect(url_for("main.index"))
    except AzureOperationError as exc:
        flash(str(exc), "error")
        return redirect(url_for("main.index"))


@bp.post("/scope")
def save_scope() -> Response:
    try:
        _verify_csrf()
        _require_user()
        tenant_id = request.form.get("tenant_id", "").strip() or None
        subscription_id = request.form.get("subscription_id", "").strip()
        resource_group = request.form.get("resource_group", "").strip()
        if not tenant_id or not subscription_id or not resource_group:
            raise AzureOperationError("Choose a tenant, a subscription, and a resource group.")

        settings = _store().load_settings()
        settings["tenant_id"] = tenant_id
        settings["subscription_id"] = subscription_id
        settings["resource_group"] = resource_group
        _store().save_settings(settings)
        flash("Azure scope updated.", "success")
        return redirect(url_for("main.dashboard"))
    except (AzureAuthError, AzureOperationError) as exc:
        flash(str(exc), "error")
        return redirect(
            url_for(
                "main.scope",
                tenant_id=request.form.get("tenant_id"),
                subscription_id=request.form.get("subscription_id"),
                resource_group=request.form.get("resource_group"),
            )
        )


@bp.get("/dashboard")
def dashboard() -> str | Response:
    try:
        user = _require_user()
        tenant_id, subscription_id, resource_group = _require_scope()
        resource_groups = _azure().list_resource_groups(subscription_id, tenant_id=tenant_id)
        vms = _azure().list_vms(subscription_id, resource_group, tenant_id=tenant_id)
        return render_template(
            "dashboard.html",
            user=user,
            vms=vms,
            tenant_id=tenant_id,
            subscription_id=subscription_id,
            resource_group=resource_group,
            resource_groups=resource_groups,
        )
    except AzureAuthError as exc:
        session.pop("user", None)
        flash(str(exc), "error")
        return redirect(url_for("main.index"))
    except AzureOperationError as exc:
        flash(str(exc), "error")
        return redirect(url_for("main.scope"))


@bp.get("/api/vms")
def api_list_vms() -> Response:
    try:
        _require_user()
        tenant_id, subscription_id, resource_group = _require_scope()
        rg_list = request.args.getlist("rg")
        if not rg_list:
            rg_list = [resource_group]
        all_vms: list[VMRecord] = []
        for rg in rg_list:
            all_vms.extend(_azure().list_vms(subscription_id, rg, tenant_id=tenant_id))
        all_vms.sort(key=lambda v: v.name.lower())
        return jsonify(
            {
                "tenant_id": tenant_id,
                "resource_group": resource_group,
                "subscription_id": subscription_id,
                "vms": [_serialize_vm(vm) for vm in all_vms],
            }
        )
    except (AzureAuthError, AzureOperationError) as exc:
        return jsonify({"error": str(exc)}), HTTPStatus.BAD_REQUEST


@bp.post("/api/vms/<vm_name>/actions")
def vm_action(vm_name: str) -> Response:
    try:
        _verify_csrf()
        _require_user()
        tenant_id, subscription_id, resource_group = _require_scope()
        payload = request.get_json(silent=True) or {}
        action = str(payload.get("action", "")).strip().lower()
        if not action:
            raise AzureOperationError("No VM action was provided.")

        vm = _azure().run_vm_action(tenant_id, subscription_id, resource_group, vm_name, action)
        return jsonify(
            {
                "message": f"{action.capitalize()} completed for {vm_name}.",
                "vm": _serialize_vm(vm),
            }
        )
    except (AzureAuthError, AzureOperationError) as exc:
        return jsonify({"error": str(exc)}), HTTPStatus.BAD_REQUEST


@bp.get("/api/vm-create/options")
def api_vm_create_options() -> Response:
    try:
        _require_user()
        tenant_id, subscription_id, resource_group = _require_scope()
        location = _azure().get_resource_group_location(subscription_id, resource_group, tenant_id=tenant_id)
        resource_groups = _azure().list_resource_groups(subscription_id, tenant_id=tenant_id)
        vnets = _azure().list_vnets_and_subnets(subscription_id, tenant_id=tenant_id)
        settings = _store().load_settings()
        return jsonify({
            "images": VM_IMAGE_CATALOG,
            "skus": VM_SKU_CATALOG,
            "disk_tiers": DISK_TIER_CATALOG,
            "vnets": vnets,
            "resource_groups": [{"name": rg.name, "location": rg.location} for rg in resource_groups],
            "location": location,
            "scope": {
                "tenant_id": tenant_id or "",
                "subscription_id": subscription_id,
                "resource_group": resource_group,
            },
        })
    except (AzureAuthError, AzureOperationError) as exc:
        return jsonify({"error": str(exc)}), HTTPStatus.BAD_REQUEST


@bp.post("/api/vm-create")
def api_vm_create() -> Response:
    try:
        _verify_csrf()
        _require_user()
        tenant_id, subscription_id, resource_group = _require_scope()
        payload = request.get_json(silent=True) or {}

        vm_name = str(payload.get("vm_name", "")).strip()
        vm_size = str(payload.get("vm_size", "")).strip()
        image_index = int(payload.get("image_index", 0))
        subnet_id = str(payload.get("subnet_id", "")).strip()
        want_pip = bool(payload.get("public_ip", False))
        admin_username = str(payload.get("admin_username", "azureuser")).strip()
        admin_password = str(payload.get("admin_password", "")).strip()
        vm_generation = str(payload.get("vm_generation", "V2")).strip()
        target_rg = str(payload.get("resource_group", "")).strip() or resource_group
        data_disks = payload.get("data_disks", [])
        if not isinstance(data_disks, list):
            data_disks = []

        if not vm_name:
            raise AzureOperationError("VM name is required.")
        if not vm_size:
            raise AzureOperationError("VM size is required.")
        if not subnet_id:
            raise AzureOperationError("Subnet is required.")
        if not admin_password or len(admin_password) < 12:
            raise AzureOperationError("Admin password must be at least 12 characters.")
        if image_index < 0 or image_index >= len(VM_IMAGE_CATALOG):
            raise AzureOperationError("Invalid image selection.")

        image = VM_IMAGE_CATALOG[image_index]
        location = _azure().get_resource_group_location(subscription_id, target_rg, tenant_id=tenant_id)

        deploy_id = _azure().create_vm(
            tenant_id=tenant_id,
            subscription_id=subscription_id,
            resource_group=target_rg,
            location=location,
            vm_name=vm_name,
            vm_size=vm_size,
            image=image,
            subnet_id=subnet_id,
            public_ip=want_pip,
            admin_username=admin_username,
            admin_password=admin_password,
            vm_generation=vm_generation,
            data_disks=data_disks,
        )
        return jsonify({"deploy_id": deploy_id})
    except (AzureAuthError, AzureOperationError) as exc:
        return jsonify({"error": str(exc)}), HTTPStatus.BAD_REQUEST


@bp.get("/api/vm-create/<deploy_id>/status")
def api_vm_create_status(deploy_id: str) -> Response:
    try:
        _require_user()
        _require_scope()
        status = _azure().get_deployment_status(deploy_id)
        if status is None:
            return jsonify({"error": "Deployment not found."}), HTTPStatus.NOT_FOUND
        return jsonify(status)
    except (AzureAuthError, AzureOperationError) as exc:
        return jsonify({"error": str(exc)}), HTTPStatus.BAD_REQUEST
