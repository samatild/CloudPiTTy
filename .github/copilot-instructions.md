# CloudPitty Copilot instructions

## Project purpose

CloudPitty is a compact Flask-based Azure VM control panel with a cockpit-style UI. The current PoC is Azure-only and is focused on:

- browser-based Azure sign-in
- tenant-aware scope selection
- subscription/resource-group scoped VM control
- compact, dockable dashboard UX

## Current architecture

- **Runtime:** Flask app served by Gunicorn
- **Containerization:** Dockerfile + docker-compose
- **Azure auth:** `azure-identity` using `InteractiveBrowserCredential`
- **Azure resource access:** `azure-mgmt-subscription`, `azure-mgmt-resource`, `azure-mgmt-compute`
- **State storage:** local JSON/settings plus token cache under `CLOUDPITTY_APP_DATA`

## Authentication rules

- Do **not** reintroduce the old hand-rolled MSAL auth-code web flow.
- The current auth path is implemented in `cloudpitty/auth.py`.
- Default behavior is **no custom app registration required**:
  - if `AZURE_CLIENT_ID` is unset, use Azure Identity's built-in development client behavior
  - keep `AZURE_CLIENT_ID` as an optional override only
- Persistent auth uses:
  - stored `AuthenticationRecord`
  - persistent token cache via `TokenCachePersistenceOptions`
- Keep `additionally_allowed_tenants=["*"]` on the interactive credential so tenant switching works after initial sign-in.
- When rebuilding `InteractiveBrowserCredential` from a stored auth record, do **not** also pass conflicting authority/client initialization values.
- Sign-out must clear CloudPitty local auth state, including:
  - account
  - auth record
  - tenant/subscription/resource-group selection
  - local token cache

## Scope-selection rules

The scope flow is intentionally **two-stage**:

1. Select **tenant + subscription**
2. Select **resource group**

Important expectations:

- Do **not** revert to the previous duplicate two-column subscription UI.
- Resource groups should load only after tenant and subscription are chosen.
- The UI should stay tenant-aware:
  - list tenants first
  - then list subscriptions for the selected tenant
  - then list resource groups for the selected subscription
- Tenant labels should prefer friendly metadata:
  - `display_name`
  - `default_domain`
  - first `domains` entry
  - GUID only as fallback

## Azure SDK usage rules

- Prefer the Azure Python SDK over raw REST calls for subscription/resource-group/VM operations.
- Tenant-specific listing and operations must use credentials that can request tokens for the selected tenant.
- VM actions currently supported:
  - start
  - stop/deallocate
  - restart
  - refresh

## UI/UX rules

- Keep the control-panel / cockpit feel.
- Favor compact, high-signal layouts over generic admin-page spacing.
- Preserve the current stage-based scope workflow unless explicitly asked to redesign it.
- Dashboard context should remain clear:
  - tenant
  - subscription
  - resource group

## Logging and debugging

- Keep auth/debug logging useful but never log raw tokens.
- `CLOUDPITTY_LOG_LEVEL=DEBUG` is the intended troubleshooting switch.
- Authentication failures should be surfaced clearly in logs and flashed back to the UI.

## Important files

- `cloudpitty/auth.py` - browser sign-in, cached token retrieval, local sign-out
- `cloudpitty/azure.py` - tenant/subscription/RG/VM SDK operations
- `cloudpitty/routes.py` - Flask routes and scope flow
- `cloudpitty/storage.py` - persisted settings and auth state
- `cloudpitty/templates/scope.html` - two-stage scope selection UI
- `cloudpitty/templates/dashboard.html` - active VM control panel
- `cloudpitty/static/style.css` - cockpit/control-panel styling

## Current product assumptions

- single signed-in user
- one active tenant/subscription/resource-group at a time
- Azure-only PoC
- local/desktop-style deployment is the primary target for now

## If extending the project

- Keep new work consistent with the tenant-aware auth model already in place.
- Reuse stored scope and auth state rather than inventing parallel state stores.
- If adding production-grade auth later, treat that as a deliberate migration from the current PoC model rather than incremental drift.
