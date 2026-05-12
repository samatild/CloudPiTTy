## CloudPitty plan

### Problem
Build a first PoC for **CloudPitty**, a compact cockpit-style web dashboard that runs as a Flask app behind Gunicorn in Docker and lets a user authenticate to Azure, choose a subscription and resource group, view VMs in that resource group, and perform core VM actions.

### Proposed approach
Create a small server-rendered Flask application with a control-panel UI theme and a thin Azure integration layer. The first version will focus on a single Azure tenant/session path:

1. User opens CloudPitty and signs in with an interactive browser-based Azure login.
2. The app stores the authenticated session and a persistent token cache so the user does not need to repeat login on every restart.
3. The app loads available subscriptions, lets the user select one, then lists resource groups and stores the chosen RG as the active scope.
4. The dashboard displays VMs in that RG as status cards/panels with power state, provisioning state, size, location, and action controls.
5. The user can start, stop/deallocate, restart, and refresh VM state from the dashboard.

Implementation direction:
- **Backend:** Flask app, Gunicorn entrypoint, Azure SDK management clients, MSAL-based user auth flow with a reusable Azure `TokenCredential` adapter for SDK clients.
- **Frontend:** Jinja templates plus a focused CSS/JS layer for a dockable cockpit/industrial control-panel look.
- **State:** Persistent config and token cache stored on a mounted app data path inside the container; Flask session for active user context.
- **Containerization:** Dockerfile and compose-friendly env/config layout for local PoC runs.

### Todos
1. Define project scaffold and runtime configuration for Flask, Gunicorn, Docker, and persistent app data paths.
2. Implement Azure sign-in flow, token cache persistence, session handling, and SDK credential bridging.
3. Implement subscription and resource-group selection flow with saved active scope.
4. Implement Azure VM service layer for listing VMs and invoking start, stop/deallocate, restart, and instance-view refresh.
5. Build cockpit-style dashboard templates, CSS, and client-side interactions for VM controls and live status updates.
6. Add container/runtime docs and local startup instructions for the PoC.

### Notes and considerations
- Browser-based Azure login in a containerized local app is best handled as a web OAuth flow rather than device code.
- Persistent token storage should be isolated to a writable mounted directory and designed so we can later swap to stronger OS-backed secret storage where available.
- VM actions should expose real operation state clearly; long-running Azure operations should surface pending/running/completed feedback in the UI.
- The PoC should be intentionally single-scope: one signed-in user, one active subscription, one active resource group.
- The UI should prioritize dense status visibility and tactile controls over general-purpose admin-screen layout.
