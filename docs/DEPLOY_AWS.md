# Deploying QEDRA on AWS (one EC2 instance)

The same single-machine stack as [DEPLOY_AZURE.md](DEPLOY_AZURE.md) (Caddy, Guard, the REST API, the dashboard and
Postgres in Docker Compose), on one Amazon EC2 instance. Only the machine is created differently; building,
configuring and running QEDRA on it is identical, so this guide points back to the Azure guide for those steps.

**Watch the cost.** New AWS accounts usually get free credit for a limited time; check the current offer on the
AWS Free Tier page. The instance below is larger than the always-free instances (1 GiB is far too small for
QEDRA), so it spends that credit, and AWS bills your card once the credit or its time limit runs out. Set a budget
alert (step 1) and delete everything when you are done ("Stopping and deleting").

**It is a demo deployment until you change the config.** It starts with the payout-agent demo's tools and policy.
Replace `deploy/config/` with your own before any real agent uses it, and never use live payment-provider keys
while testing.

## 1. Budget alert (AWS console)

Billing and Cost Management, Budgets, Create budget, "Zero spend budget" (or a monthly cost budget of a few
dollars) with your email. You then hear from AWS before any real charge.

## 2. Launch the instance (AWS console, EC2, Launch instance)

- **Region** (top right): one close to your users, for example Europe (Ireland) `eu-west-1`. Africa (Cape Town)
  `af-south-1` is closer to Nigeria but must first be enabled under Account, AWS Regions, and costs more.
- **Name:** `qedra`.
- **Image:** Ubuntu Server 24.04 LTS, architecture **64-bit (x86)**. Not Arm: the scan image only runs on x86.
- **Instance type:** `t3.large` (2 vCPU, 8 GiB) for Guard plus Verify scans; `t3.medium` (4 GiB) is enough for
  Guard and the dashboard alone. If the account's free plan refuses the type, upgrade the account to the paid plan
  in the billing console; remaining credit still applies.
- **Key pair:** create one (ED25519, `.pem`) and keep the downloaded file.
- **Network settings, Edit, security group** `qedra-sg` with three inbound rules:
  - SSH, port 22, source **My IP**
  - HTTP, port 80, source Anywhere (Let's Encrypt needs it)
  - HTTPS, port 443, source Anywhere
- **Storage:** 64 GiB gp3.
- **Advanced details, User data** (installs Docker on first boot, as the Azure template does):

```
#cloud-config
package_update: true
package_upgrade: true
packages: [docker.io, docker-compose-v2, docker-buildx, git, python3]
runcmd:
  - systemctl enable --now docker
  - usermod -aG docker ubuntu
```

Launch it.

## 3. Give it a fixed address and a name

An instance's public IP changes every time it stops. EC2, Elastic IPs, Allocate, then Actions, Associate with the
`qedra` instance. (AWS bills a small hourly charge for every public IPv4 address.)

Then choose the name people will use:

- **Your own domain:** add an A record pointing at the Elastic IP.
- **No domain:** use `<elastic-ip>.sslip.io`, for example `203.0.113.5.sslip.io`. sslip.io is a free public DNS
  service that answers with the IP written in the name, and Let's Encrypt issues certificates for it.

## 4. Connect

On your own computer (on Windows, in PowerShell; skip `chmod`):

```bash
chmod 400 ~/Downloads/qedra.pem
```

```bash
ssh -i ~/Downloads/qedra.pem ubuntu@<elastic-ip>
```

Give the user data two or three minutes after the first boot, then check that Docker works (log out and in again
if it says permission denied):

```bash
docker run --rm hello-world
```

## 5. Install and start QEDRA

Follow [DEPLOY_AZURE.md](DEPLOY_AZURE.md) sections 3 to 7 unchanged, on the instance:

3. Clone the repository with a read-only deploy key.
4. Build the three images (`qedra-analyser:local`, `qedra:local`, `qedra-dashboard:local`).
5. Generate secrets, with your name from step 3:

```bash
sudo python3 deploy/init.py --domain <your-name> --acme-email you@example.com
```

6. `sudo docker compose -f deploy/compose.yml up -d`, then open `https://<your-name>/` and sign in as `admin` with the
   password `init.py` printed.
7. Daily housekeeping (retention, audit anchors) and nightly backups with `deploy/backup.sh`
   ([BACKUPS.md](BACKUPS.md)). Amazon S3 is the natural place for backups off the
   instance.

## Stopping and deleting

Stop the instance when you are not using it (EC2, Instances, Instance state, Stop). No compute charge while it is
stopped; the disk and the Elastic IP are still billed. Start it again the same way; the Elastic IP keeps the name
working.

Delete everything when you are done, in this order (deleting the instance also deletes its disk and the database):

1. EC2, Instances, Terminate the `qedra` instance.
2. EC2, Elastic IPs, Release the address (it is billed until released).
3. Optionally delete the `qedra-sg` security group and the key pair.

## Security notes

The notes at the end of DEPLOY_AZURE.md apply as written: keep the instance dedicated to QEDRA (the scan worker holds
the Docker socket), only 80 and 443 are open to the internet, and copy the audit anchor file and database backups
off the machine. If your own IP changes, edit the SSH rule in `qedra-sg`. For managed Postgres, Amazon RDS for
PostgreSQL replaces the Postgres container (change the two database URLs in `deploy/.env` and
`deploy/config/guard.json`).
