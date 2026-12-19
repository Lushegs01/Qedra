# Deploying QEDRA on Google Cloud (one Compute Engine VM)

The same single-machine stack as [DEPLOY_AZURE.md](DEPLOY_AZURE.md) (Caddy, Guard, the REST API, the dashboard and
Postgres in Docker Compose), on one Google Compute Engine VM. Only the machine is created differently; building,
configuring and running QEDRA on it is identical, so this guide points back to the Azure guide for those steps.
Everything below is done in the Google Cloud console in a browser, including the terminal (the "SSH" button), so
nothing needs installing on your own computer.

**Watch the cost.** New Google Cloud accounts usually get a free-trial credit for a limited time; check the
current offer on the Google Cloud free program page. The VM below is larger than the always-free `e2-micro`
(1 GiB is far too small for QEDRA), so it spends that credit. Set a budget alert (step 1) and delete everything
when you are done ("Stopping and deleting"). Check the trial's terms for what happens when it ends; do not
upgrade the account to paid billing unless you mean to pay.

**It is a demo deployment until you change the config.** It starts with the payout-agent demo's tools and policy.
Replace `deploy/config/` with your own before any real agent uses it, and never use live payment-provider keys
while testing.

## 1. Project and budget alert

- Create a project (top bar, project picker, New project), for example `qedra`.
- Billing, Budgets & alerts, Create budget: a small monthly amount with email alerts at 50%, 90% and 100%.
- Compute Engine, VM instances: open it once and press Enable if it asks to enable the Compute Engine API.

## 2. Reserve a fixed address

A VM's ephemeral IP can change when it stops. VPC network, IP addresses, Reserve external static IP address:
name `qedra-ip`, type Regional, the same region you will use for the VM (for example `africa-south1`
Johannesburg, the closest to Nigeria, or `europe-west1`). Note the address.

Then choose the name people will use:

- **Your own domain:** add an A record pointing at that address.
- **No domain:** use `<address>.sslip.io`, for example `203.0.113.5.sslip.io`. sslip.io is a free public DNS
  service that answers with the IP written in the name, and Let's Encrypt issues certificates for it.

## 3. Create the VM (Compute Engine, VM instances, Create instance)

- **Name:** `qedra`. **Region:** the same as the address.
- **Machine configuration:** series E2, type `e2-standard-2` (2 vCPU, 8 GiB) for Guard plus Verify scans;
  `e2-medium` (4 GiB) is enough for Guard and the dashboard alone. Not a T2A or C4A (Arm) machine: the scan image
  only runs on x86.
- **OS and storage, Change:** Ubuntu, **Ubuntu 24.04 LTS (x86/64)** (not "Arm64"), Balanced persistent disk,
  **64 GB**.
- **Networking:** tick **Allow HTTP traffic** and **Allow HTTPS traffic** (Let's Encrypt needs port 80). Under
  Network interfaces, default, set External IPv4 address to `qedra-ip`.

Create it.

## 4. Connect and install Docker

In VM instances, press **SSH** next to `qedra`. A terminal opens in the browser. Run:

```bash
sudo apt-get update && sudo apt-get install -y docker.io docker-compose-v2 docker-buildx git python3
```

```bash
sudo usermod -aG docker $USER
```

Close the SSH window, open it again, and check:

```bash
docker run --rm hello-world
```

## 5. Install and start QEDRA

Follow [DEPLOY_AZURE.md](DEPLOY_AZURE.md) sections 3 to 7 unchanged, in that SSH window:

3. Clone the repository with a read-only deploy key (run the `ssh-keygen` there, on the VM).
4. Build the three images (`qedra-analyser:local`, `qedra:local`, `qedra-dashboard:local`).
5. Generate secrets, with your name from step 2:

```bash
sudo python3 deploy/init.py --domain <your-name> --acme-email you@example.com
```

6. `sudo docker compose -f deploy/compose.yml up -d`, then open `https://<your-name>/` and sign in as `admin` with the
   password `init.py` printed.
7. Daily housekeeping (retention, audit anchors) and nightly backups with `deploy/backup.sh`
   ([BACKUPS.md](BACKUPS.md)). A Cloud Storage bucket is the natural place for backups
   off the VM.

## Stopping and deleting

Stop the VM when you are not using it (VM instances, select `qedra`, Stop). No machine charge while it is
stopped; the disk is still billed, and so is a reserved address while it is not in use by a running VM. Start it
again the same way; the reserved address keeps the name working.

Delete everything when you are done (deleting the VM also deletes its disk and the database):

1. VM instances, select `qedra`, Delete.
2. VPC network, IP addresses, select `qedra-ip`, Release static address.
3. Or delete the whole `qedra` project (IAM & Admin, Settings, Shut down), which removes everything in it.

## Security notes

The notes at the end of DEPLOY_AZURE.md apply as written: keep the VM dedicated to QEDRA (the scan worker holds the
Docker socket), and copy the audit anchor file and database backups off the machine. The default network also
allows SSH (port 22) from anywhere; to narrow it, edit the `default-allow-ssh` firewall rule (VPC network,
Firewall) to your own IP plus `35.235.240.0/20`, the range the console's SSH button connects from. For managed
Postgres, Cloud SQL for PostgreSQL replaces the Postgres container (change the two database URLs in
`deploy/.env` and `deploy/config/guard.json`).
