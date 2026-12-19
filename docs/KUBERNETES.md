# Running QEDRA on Kubernetes (Helm)

`deploy/helm/qedra` deploys Guard, the REST API, the dashboard and (optionally) the scan worker, using the images
that `release.yml` publishes ([RELEASES.md](RELEASES.md)). It suits a company that wants QEDRA inside its own
cluster. For one machine, the Compose stack is simpler.

What the chart does **not** create: Postgres (use a managed one: Cloud SQL, RDS, Azure Database for PostgreSQL),
TLS certificates (your ingress controller or cert-manager), and the three Secrets below. No secret ever goes in
`values.yaml`.

## 1. Postgres

Create two databases, `qedra_guard` and `qedra_api`, owned by one user, reachable from the cluster over TLS.

## 2. Secrets

Start from the Compose files, which have the right shape: run `deploy/init.py` on any machine with Docker (it only
needs the Docker socket to exist to read its group), then edit what it wrote.

**`qedra-env`**: every token and URL, from `deploy/.env`. Change the database URLs to your Postgres
(`postgresql+psycopg://user:password@host:5432/qedra_api?sslmode=verify-full` for `QEDRA_API_DATABASE` and
`QEDRA_GUARD_DATABASE`; `postgres://user:password@host:5432/qedra_guard?sslmode=verify-full` for
`QEDRA_DASHBOARD_DATABASE_URL`). Then:

```bash
kubectl create secret generic qedra-env --from-env-file=deploy/.env
```

**`qedra-guard-config`**: `deploy/config/` without `users.json`. In `guard.json`, set `"database"` to the same
Guard URL, and set `"rate_limit"` to share buckets across replicas and trust your ingress controller's pods:

```json
"rate_limit": {"shared": true, "trusted_proxies": ["10.0.0.0/8"]}
```

```bash
kubectl create secret generic qedra-guard-config --from-file=deploy/config/guard.json --from-file=deploy/config/tools.json --from-file=deploy/config/overlay.json --from-file=deploy/config/fixed.plx
```

**`qedra-dashboard-users`**:

```bash
kubectl create secret generic qedra-dashboard-users --from-file=deploy/config/users.json
```

For private images, also a pull secret (a token with only `read:packages`), named in `imagePullSecrets`:

```bash
kubectl create secret docker-registry ghcr-pull --docker-server=ghcr.io --docker-username=<user> --docker-password=<token>
```

## 3. Install

```bash
helm install qedra deploy/helm/qedra --set image.tag=0.1.0 --set ingress.enabled=true --set ingress.className=nginx --set ingress.hosts.dashboard=qedra.example.com --set ingress.hosts.guard=guard.example.com --set ingress.hosts.api=api.example.com
```

Each host gets its own name (`guard.example.com/v1/check`, not a path prefix), which works with any ingress
controller. Add `ingress.tls` with your certificate Secret, or cert-manager annotations. Never expose the Services
without TLS.

Guard and the API run two replicas each and the dashboard two; that is safe because rate limits, idempotency,
approvals, the audit chain and dashboard sign-in state all live in Postgres (DEPLOYMENT.md, "Several instances").
Every pod runs as non-root with a read-only root filesystem, no capabilities and no service account token.

## Scans (Verify)

Scans start sandbox containers through a Docker daemon, which Kubernetes does not give to pods. The API only
queues scan jobs; something must run them:

- **A VM next to the cluster (recommended):** run `qedra api worker --root <projects> --database <QEDRA_API_DATABASE>`
  in the `qedra` image on a small VM with Docker, as the Compose `worker` service does. It needs only outbound access
  to Postgres; nothing connects to it.
- **A dedicated node pool:** label and taint nodes that run Docker (`qedra.io/scan-node=true`) and set
  `worker.enabled=true`. The worker mounts that node's Docker socket, which is root-equivalent on the node: use the
  pool for nothing else.

Policy analysis jobs need no Docker but are run by the same worker.

## Scheduled jobs

`jobs.retain` (audit export, then pruning) and `jobs.anchor` (hourly audit anchors) need a persistent claim you
create (`jobs.existingClaim`); the chart refuses to enable them without one, because retain deletes audit entries
only after exporting them to that volume. Copy the anchor file and exports off the cluster as well.

## Metrics

Set `QEDRA_METRICS_TOKEN` in `qedra-env` and scrape `qedra-guard:8787/metrics` and `qedra-api:8790/metrics` with
it (DEPLOYMENT.md, "Metrics"). The ingress does not route `/metrics`.

## Checked

`helm lint` and `helm template` with kubeconform (strict, Kubernetes schemas) on the default values and with every
option turned on. The chart has not been installed on a real cluster yet.
