# Deploying QEDRA on Azure (one VM)

This puts the whole of QEDRA on one Ubuntu virtual machine in your Azure subscription:

```
internet ──443──▶ Caddy (TLS, Let's Encrypt) ──▶ /guard/*  Guard gateway   ─┐
                                              ├─▶ /rest/*   REST API (Verify) ├─▶ Postgres
                                              └─▶ /*        dashboard        ─┘
                         REST API ──job table──▶ scan worker ──Docker socket──▶ sandbox containers (no network)
```

Everything runs in Docker Compose (`deploy/compose.yml`). Only Caddy is reachable from outside; SSH is open only to
the address range you give.

**It costs money.** A VM, its disk and a static public IP are billed while they exist; the VM itself only while it
is running. Check current prices in the Azure pricing calculator for your region and VM size before you start, and
see "Stopping and deleting" below. A new Azure account may come with free credit; that is Azure's offer, not
something QEDRA controls.

**It is a demo deployment until you change the config.** It starts with the payout-agent demo's tools and policy
(naira, mock beneficiaries). Replace `deploy/config/` with your own tool schema, overlay and policies before any real
agent uses it, and never point it at live payment-provider keys while testing.

## 1. Before you start (on your own computer)

- An Azure subscription, and the Azure CLI (`az`), signed in:

```bash
az login
```

- An SSH key. If you have none:

```bash
ssh-keygen -t ed25519
```

- Your public IP address, to limit SSH to it:

```bash
curl -s https://api.ipify.org
```

## 2. Create the VM

Pick a resource group name, a region and a DNS label (the VM becomes `<label>.<region>.cloudapp.azure.com`; the
label must be unique in that region). `southafricanorth` is Azure's closest region to Nigeria.

```bash
az group create --name qedra-rg --location southafricanorth
```

```bash
az deployment group create --resource-group qedra-rg --template-file deploy/azure/main.bicep \
  --parameters dnsLabel=<your-label> sshPublicKey="$(cat ~/.ssh/id_ed25519.pub)" sshSourceCidr=<your-ip>/32
```

Optional parameters: `vmSize` (default `Standard_B2ms`, 2 vCPU and 8 GiB, enough for Guard plus Verify scans;
`Standard_B2s` is enough for Guard alone), `osDiskSizeGB` (default 64), and `autoShutdownUtc` (for example `2200`)
to switch the VM off every night and save money. The command prints `fqdn` and an `ssh` command.

Cloud-init installs Docker (with Compose and BuildKit), git and Python on first boot. Give it two or three minutes, then:

```bash
ssh qedra@<your-label>.southafricanorth.cloudapp.azure.com
```

## 3. Get the code onto the VM

The repository is private. Give the VM read-only access with a deploy key:

```bash
ssh-keygen -t ed25519 -f ~/.ssh/qedra_deploy -N ""
```

```bash
cat ~/.ssh/qedra_deploy.pub
```

Add that public key on GitHub under the repository's Settings, Deploy keys (leave "Allow write access" off). Then:

```bash
GIT_SSH_COMMAND="ssh -i ~/.ssh/qedra_deploy" git clone git@github.com:Lushegs01/Qedra.git qedra
```

```bash
cd qedra
```

Make later `git pull`s use the same key (without this they fail with "Permission denied (publickey)"):

```bash
git config core.sshCommand "ssh -i ~/.ssh/qedra_deploy -o IdentitiesOnly=yes"
```

## 4. Build the images (on the VM)

```bash
docker build -f docker/analyser.Dockerfile -t qedra-analyser:local .
```

```bash
docker build -f docker/qedra.Dockerfile -t qedra:local .
```

```bash
docker build -f docker/dashboard.Dockerfile -t qedra-dashboard:local .
```

The analyser image is the largest (Foundry, solc, Halmos, Slither) and takes the longest. Every download in these
builds is pinned by version and checksum.

## 5. Generate secrets and config

```bash
sudo python3 deploy/init.py --domain <your-label>.southafricanorth.cloudapp.azure.com --acme-email you@example.com
```

This writes `deploy/.env` (every token and password, readable by root only) and `deploy/config/`, and prints the
dashboard admin's initial password **once**. Store it in your password manager. Both paths are git-ignored. The
script refuses to run again while `deploy/.env` exists, so it cannot rotate secrets by accident.

To add a two-factor code to the admin sign-in, or to sign people in through your company's identity provider
(Microsoft Entra ID works), see "Two-factor codes" and "Single sign-on" in docs/DEPLOYMENT.md. Both are settings in
`deploy/config/users.json` and `deploy/.env`, picked up after `sudo docker compose -f deploy/compose.yml up -d dashboard`.

## 6. Start it

```bash
sudo docker compose -f deploy/compose.yml up -d
```

```bash
sudo docker compose -f deploy/compose.yml ps
```

Caddy obtains a Let's Encrypt certificate on the first request (port 80 must be reachable for that). Then:

- Dashboard: `https://<fqdn>/`, user `admin` and the printed password.
- Guard for agents: base URL `https://<fqdn>/guard`, with `QEDRA_AGENT_TOKEN` from `deploy/.env`. Set it as
  `QEDRA_GATEWAY_URL` and `QEDRA_GATEWAY_TOKEN` for the MCP proxy, or pass it to the TypeScript SDK; any HTTP client
  can call `POST /guard/v1/check`. (The Python `@guarded` decorator runs Guard inside your own process instead.)
- REST API: `https://<fqdn>/rest`, with `QEDRA_API_TOKEN`. To scan a Foundry project, copy it under
  `/var/lib/qedra/projects/<name>` on the VM and submit `{"project": "<name>"}` to `/rest/v1/scans`.

Quick check from the VM:

```bash
curl -s https://<fqdn>/guard/v1/health
```

## 7. Daily housekeeping

Retention (`retention` in `deploy/config/guard.json`; by default audit entries older than 365 days are exported to
`/var/lib/qedra/audit-exports` and then pruned, see docs/DEPLOYMENT.md). Run it daily from cron:

```bash
echo "17 3 * * * root cd $HOME/qedra && docker compose -f deploy/compose.yml run --rm retain >> /var/log/qedra-retain.log 2>&1" | sudo tee /etc/cron.d/qedra-retain
```

Anchor the audit log every hour, so a rewrite of the whole log in the database is detected later (see
docs/DEPLOYMENT.md, "Audit export, anchoring and retention"), and check the anchors daily:

```bash
echo "7 * * * * root cd $HOME/qedra && docker compose -f deploy/compose.yml run --rm anchor >> /var/log/qedra-anchor.log 2>&1" | sudo tee /etc/cron.d/qedra-anchor
```

```bash
echo "37 3 * * * root cd $HOME/qedra && docker compose -f deploy/compose.yml run --rm anchor audit check-anchors --file /anchors/audit-anchors.jsonl >> /var/log/qedra-anchor-check.log 2>&1" | sudo tee /etc/cron.d/qedra-anchor-check
```

Copy `/var/lib/qedra/audit-anchors/audit-anchors.jsonl` off the VM with your backups: on the VM, root could edit it.

Back up the databases, configuration and audit files every night and copy them off the VM with
`deploy/backup.sh`; restore with `deploy/restore.sh`. See [BACKUPS.md](BACKUPS.md).

Ubuntu installs security updates automatically. To update QEDRA itself: `git pull`, rebuild the three images, then
`sudo docker compose -f deploy/compose.yml up -d`.

## Stopping and deleting

Stop the VM (no compute charge while deallocated; the disk and IP are still billed):

```bash
az vm deallocate --resource-group qedra-rg --name qedra-vm
```

```bash
az vm start --resource-group qedra-rg --name qedra-vm
```

Delete everything (VM, disk, IP, network; this also deletes the database):

```bash
az group delete --name qedra-rg
```

## Security notes

- **Keep the VM dedicated to QEDRA.** The scan worker starts scan sandboxes through the Docker socket, which is
  root-equivalent on the VM. The REST API, which Caddy exposes, has no Docker access: it only records jobs in
  Postgres, and the worker (no port, no route from Caddy) picks them up. The analysed code itself runs with no
  network, read-only source and resource limits (SECURITY.md); the socket is the worker's, not the sandbox's.
- Only ports 80 and 443 are open to the internet; SSH only from `sshSourceCidr`. If your IP changes, update the
  `ssh-admin-only` rule in the network security group.
- Guard, the API, the dashboard and Postgres publish no ports; they talk to each other on a private Docker network.
  Containers run read-only, without Linux capabilities, as non-root users (Caddy keeps only the right to bind 80/443).
- Caddy limits request bodies to 2 MiB. Guard's gateway and the REST API rate-limit each token and each client
  address themselves, and the API also limits new scan jobs (docs/DEPLOYMENT.md, "Rate limiting"). Limits are per
  process; for heavy public traffic, Azure Front Door or Application Gateway can limit in front as well.
- Record the audit head somewhere the VM cannot write (docs/DEPLOYMENT.md, "Audit export, anchoring and
  retention"), so a full rewrite of the log would be detected.
- For several Guard instances or managed backups, move Postgres to Azure Database for PostgreSQL (Flexible Server)
  and change the two database URLs in `deploy/.env` and `deploy/config/guard.json`.
