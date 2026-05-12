<p align="center">
  <img src="cloudpitty/static/icons/logo-horizontal.png" alt="CloudPiTTy" width="420">
</p>

<p align="center">
  <strong>Cockpit-style  VM flight deck.</strong>
</p>

<p align="center">
  <a href="https://hub.docker.com/r/samuelmatildes/cloudpitty"><img src="https://img.shields.io/docker/v/samuelmatildes/cloudpitty?sort=semver&label=Docker%20Hub&color=d49400" alt="Docker Hub"></a>
  <a href="https://github.com/samatild/CloudPiTTy/actions"><img src="https://img.shields.io/github/actions/workflow/status/samatild/CloudPiTTy/docker-publish.yml?label=Build&color=5b9a3c" alt="Build"></a>
  <img src="https://img.shields.io/badge/platform-linux%2Famd64%20%7C%20arm64-1a1a1a" alt="Platform">
</p>

---

## What is CloudPiTTy?

CloudPiTTy is a lightweight, self-hosted Azure VM control panel built for engineers who just want to **start, stop, and manage VMs** without opening the Azure portal. It runs as a single Docker container, authenticates via browser-based Azure SSO, and presents a compact cockpit-style dashboard.

<p align="center">
  <em>Sign in → pick your tenant/subscription/RG → fly.</em>
</p>

<p align="center">
  <img src="demo.png" alt="CloudPiTTy Dashboard" width="900">
</p>

---

## Quick start

```bash
docker run -d \
  --name cloudpitty \
  -p 8000:8000 \
  -v cloudpitty_data:/var/lib/cloudpitty \
  samuelmatildes/cloudpitty:latest
```

Open **http://localhost:8000**, sign in with your Azure account, and select your scope.

### Docker Compose

```yaml
services:
  cloudpitty:
    image: samuelmatildes/cloudpitty:latest
    ports:
      - "8000:8000"
    volumes:
      - ./data:/var/lib/cloudpitty
```

```bash
docker compose up -d
```

---

## How it works

1. **Sign in** — CloudPiTTy opens a browser tab for Microsoft SSO. No custom Entra app registration needed.
2. **Select scope** — Choose your tenant → subscription → resource group.
3. **Fly** — The dashboard loads your VMs. Start, stop, restart, or create new ones.

Auth tokens are cached locally so you stay signed in across restarts. The `data/` volume holds your session and scope preferences.

---


## Building from source

```bash
git clone https://github.com/samatild/CloudPiTTy.git
cd CloudPiTTy
docker build -t cloudpitty .
docker run -p 8000:8000 -v cloudpitty_data:/var/lib/cloudpitty cloudpitty
```

---

## License

MIT

---

<p align="center">
  <sub>Built with ☕ and AI.</sub>
</p>
