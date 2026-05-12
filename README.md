# CloudPitty

CloudPitty is a compact Flask-based Azure VM control panel with a cockpit-inspired UI. This PoC targets a single signed-in user, one active Azure subscription, and one active resource group.

## Current PoC scope

- Browser-based Azure SSO sign-in using MSAL interactive login
- Persistent token cache and saved active subscription/resource group
- Tenant-aware scope selection for multi-tenant Azure users
- Azure VM dashboard for the selected resource group
- VM actions: start, stop/deallocate, restart, refresh
- Dockerized Gunicorn runtime for local desktop-style deployment

## Azure prerequisites

No custom app registration is required for this PoC.

CloudPitty uses Azure Identity's interactive browser credential. If `AZURE_CLIENT_ID` is not set, it falls back to Azure Identity's built-in development application for local browser sign-in.

The browser is used for the interactive Microsoft sign-in experience and can benefit from an already signed-in Microsoft session, but the app's reusable token cache is stored by CloudPitty on the runtime side in `data/`.

What the user still needs:

1. A user account with access to the target Azure subscription and resource group
2. A machine/runtime that can launch a browser for the interactive sign-in step

Set these values in `.env` or your container runtime:

| Variable | Description |
| --- | --- |
| `AZURE_TENANT_ID` | Optional tenant ID override. Defaults to `organizations` |
| `AZURE_CLIENT_ID` | Optional custom public client ID if you later add your own app registration |
| `AZURE_AUTH_PORT` | Local callback port for the browser sign-in helper |
| `CLOUDPITTY_LOG_LEVEL` | Set to `DEBUG` for detailed auth logging while troubleshooting |
| `FLASK_SECRET_KEY` | Session signing key |
| `CLOUDPITTY_APP_DATA` | Writable path for settings and token cache |

## Local run without Docker

```bash
cp .env.example .env
python3 -m pip install --user -r requirements.txt
export $(grep -v '^#' .env | xargs)
gunicorn --bind 0.0.0.0:8000 wsgi:app
```

## Local run with Docker Compose

```bash
cp .env.example .env
docker compose up --build
```

The app stores its persistent state in `./data` for local runs and mounts `./data` to `/var/lib/cloudpitty` when started via Compose.

## Scope selection

CloudPitty now scopes the dashboard in this order:

1. Tenant
2. Subscription
3. Resource group

This is important for accounts that can see subscriptions across multiple Microsoft Entra tenants.

## Sign-in behavior

- Clicking **Sign in with Azure SSO** starts an interactive browser login on the machine running the Python process.
- The acquired token cache is stored in CloudPitty's `data/` path so the selected user can keep using the dashboard across app restarts.
- If `CLOUDPITTY_LOG_LEVEL=DEBUG`, the app logs the auth stages and token-acquisition failures without printing raw tokens.
- This PoC is not browser-storage-based or serverless-auth in the strict sense; the browser provides SSO for the login prompt, while the Flask app keeps the durable token cache.
- For the current no-app-registration PoC, host or WSL execution is the simplest path for the first login. A fully containerized browser-launch experience can depend on how the container runtime exposes the host browser.

## Project layout

- `cloudpitty/` - Flask app package
- `cloudpitty/templates/` - server-rendered UI
- `cloudpitty/static/` - cockpit styling and dashboard interactions
- `data/` - runtime state when mounted locally

## Notes

- Token caching is file-based for the PoC so the runtime can keep the signed-in session context across restarts.
- The built-in Azure Identity development client is appropriate for this PoC, but a production deployment should move to a dedicated Entra app registration.
- VM status loading calls Azure instance view for each VM in the selected resource group, which is acceptable for a PoC but should be optimized later for larger fleets.
