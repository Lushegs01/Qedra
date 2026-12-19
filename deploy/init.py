#!/usr/bin/env python3
"""Create deploy/.env and deploy/config/ for a one-VM QEDRA deployment (docs/DEPLOY_AZURE.md).

Run once, as root, from the repository root:
    sudo python3 deploy/init.py --domain <name>.<region>.cloudapp.azure.com --acme-email you@example.com

* Generates every token and secret with ``secrets`` and writes them to deploy/.env (mode 0600). Nothing secret is
  printed except the dashboard admin's initial password, once.
* Starts from the payout-agent demo's Guard config (mock bank, naira); replace deploy/config/ with your own tools,
  overlay and policies before real use.
* Refuses to overwrite an existing deploy/.env, so running it twice cannot rotate secrets by accident.
Standard library only, so it runs on a fresh Ubuntu VM.
"""

from __future__ import annotations

import argparse
import base64
import grp
import hashlib
import json
import os
import secrets
import shutil
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DEPLOY = REPO / "deploy"
DEMO = REPO / "examples" / "payout-agent"
APP_UID = 10001  # the qedra user in docker/qedra.Dockerfile
DASHBOARD_UID = 1000  # the node user in docker/dashboard.Dockerfile


def scrypt_hash(password: str) -> str:
    """Same format and parameters as dashboard/lib/session.ts hashPassword (N=2^15, r=8, p=1, 32-byte key)."""
    n, r, p = 1 << 15, 8, 1
    salt = secrets.token_bytes(16)
    key = hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, dklen=32, maxmem=256 * n * r)
    b64 = lambda b: base64.urlsafe_b64encode(b).decode().rstrip("=")  # noqa: E731
    return f"scrypt${n}${r}${p}${b64(salt)}${b64(key)}"


def docker_socket_gid() -> int | None:
    """The group that may use the Docker socket: the socket's own group (Docker Engine on Linux or in WSL, and
    Docker Desktop's WSL integration), falling back to a group named 'docker'."""
    try:
        return os.stat("/var/run/docker.sock").st_gid
    except OSError:
        pass
    try:
        return grp.getgrnam("docker").gr_gid
    except KeyError:
        return None


def own(path: Path, uid: int, mode: int) -> None:
    os.chmod(path, mode)
    if os.geteuid() == 0:
        os.chown(path, uid, uid)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--domain", required=True, help="DNS name that points at this VM")
    ap.add_argument("--acme-email", help="Email for Let's Encrypt notices (omit with --internal-tls)")
    ap.add_argument(
        "--internal-tls", action="store_true", help="Caddy's own CA instead of Let's Encrypt (testing only)"
    )
    ap.add_argument("--data", default="/var/lib/qedra", help="Host directory for projects, scan work and audit exports")
    ap.add_argument("--admin", default="admin", help="Dashboard admin user id")
    ap.add_argument("--https-port", type=int, default=443, help="Host port for HTTPS (e.g. 8443 if 443 is taken)")
    ap.add_argument("--http-port", type=int, default=80, help="Host port for HTTP (e.g. 8080 if 80 is taken)")
    args = ap.parse_args()
    if not args.internal_tls and not args.acme_email:
        ap.error("give --acme-email (Let's Encrypt) or --internal-tls")
    env_file = DEPLOY / ".env"
    if env_file.exists():
        print(f"{env_file} already exists; remove it deliberately to start over", file=sys.stderr)
        return 1
    docker_gid = docker_socket_gid()
    if docker_gid is None:
        print("no Docker socket at /var/run/docker.sock: install and start Docker first", file=sys.stderr)
        return 1

    data = Path(args.data)
    for sub in ("projects", "work", "audit-exports", "audit-anchors"):
        d = data / sub
        d.mkdir(parents=True, exist_ok=True)
        own(d, APP_UID, 0o750 if sub != "projects" else 0o755)
    # self-service dashboard accounts (QEDRA_DASHBOARD_ACCOUNTS_FILE); the dashboard replaces the file atomically,
    # so it needs the directory, not just the file
    (data / "dashboard").mkdir(exist_ok=True)
    own(data / "dashboard", DASHBOARD_UID, 0o700)

    pg_password = secrets.token_urlsafe(32)
    tokens = {name: secrets.token_urlsafe(32) for name in
              ("QEDRA_AGENT_TOKEN", "QEDRA_LEAD_TOKEN", "QEDRA_GUARD_TOKEN_ADMIN", "QEDRA_API_TOKEN",
               "QEDRA_METRICS_TOKEN")}  # fmt: skip
    env = {
        "QEDRA_DOMAIN": args.domain,
        "QEDRA_TLS": "internal" if args.internal_tls else args.acme_email,
        "QEDRA_DATA": str(data),
        "QEDRA_HTTPS_PORT": str(args.https_port),
        "QEDRA_HTTP_PORT": str(args.http_port),
        "QEDRA_DOCKER_GID": str(docker_gid),
        "QEDRA_PG_PASSWORD": pg_password,
        "QEDRA_API_DATABASE": f"postgresql+psycopg://qedra:{pg_password}@postgres:5432/qedra_api",
        "QEDRA_GUARD_DATABASE": f"postgresql+psycopg://qedra:{pg_password}@postgres:5432/qedra_guard",  # anchor job
        "QEDRA_DASHBOARD_SECRET": secrets.token_urlsafe(48),
        # sign-in lockouts, two-factor replay refusal and signed-out sessions survive restarts (tables dashboard_*)
        "QEDRA_DASHBOARD_DATABASE_URL": f"postgres://qedra:{pg_password}@postgres:5432/qedra_guard",
        **tokens,
    }
    env_file.write_text("".join(f"{k}={v}\n" for k, v in env.items()))
    os.chmod(env_file, 0o600)

    config = DEPLOY / "config"
    config.mkdir(exist_ok=True)
    for f in ("tools.json", "overlay.json", "fixed.plx"):
        shutil.copy(DEMO / f, config / f)
        own(config / f, APP_UID, 0o440)
    guard = json.loads((DEMO / "guard.json").read_text())
    guard["database"] = f"postgresql+psycopg://qedra:{pg_password}@postgres:5432/qedra_guard"
    guard["retention"] = {"audit_days": 365, "audit_export_dir": "/exports"}  # mounted by the retain service
    # Guard's port is reachable only on the Compose network, where Caddy forwards each client's address in
    # X-Forwarded-For. Docker gives that network a private range, so the private ranges are the trusted proxies.
    guard["rate_limit"] = {"trusted_proxies": ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"]}
    guard["principals"].append({"token_env": "QEDRA_GUARD_TOKEN_ADMIN", "role": "approver", "tenant": "demo",
                                "approver": {"id": f"u-{args.admin}", "roles": ["finance_lead"]}})  # fmt: skip
    (config / "guard.json").write_text(json.dumps(guard, indent=2) + "\n")
    own(config / "guard.json", APP_UID, 0o400)
    own(config, APP_UID, 0o755)

    password = secrets.token_urlsafe(18)
    users = {"users": [{"id": args.admin, "name": "QEDRA admin", "password": scrypt_hash(password),
                        "roles": ["viewer", "scanner", "policy_editor", "approver", "auditor", "admin"],
                        "guard_token_env": "QEDRA_GUARD_TOKEN_ADMIN"}]}  # fmt: skip
    (config / "users.json").write_text(json.dumps(users, indent=2) + "\n")
    own(config / "users.json", DASHBOARD_UID, 0o400)

    print(f"wrote {env_file} (0600) and {config}/")
    host = args.domain if args.https_port == 443 else f"{args.domain}:{args.https_port}"
    print(f"dashboard: https://{host}/  user '{args.admin}', initial password (shown once): {password}")
    print(f"agents call Guard at https://{host}/guard with QEDRA_AGENT_TOKEN from deploy/.env")
    return 0


if __name__ == "__main__":
    sys.exit(main())
