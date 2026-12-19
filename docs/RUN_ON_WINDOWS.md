# Running QEDRA on a Windows laptop (for demos)

This runs the same stack as the Azure guide (Caddy, Guard, the REST API, the dashboard and Postgres) on your own
Windows computer, inside WSL 2 (Ubuntu running alongside Windows). It costs nothing. It is for demos and testing:
only your laptop can reach it, and it stops when the laptop sleeps or shuts down.

Everything after step 2 happens in the **Ubuntu terminal**, not in PowerShell, and the code lives in Ubuntu's own
file system (`~/qedra`), not under `C:\`. Docker runs inside Ubuntu, so you do not need Docker Desktop.

## 0. Check the laptop

- **x86 processor** (Intel or AMD). Verify scans do not run on ARM Windows laptops.
- **RAM:** 16 GB or more is comfortable. With 8 GB, Guard and the dashboard run, but scans are slow and may run out
  of memory. (Settings, System, About.)
- **Disk:** about 20 GB free.
- **Virtualisation enabled:** Task Manager, Performance, CPU, "Virtualization: Enabled". If it says Disabled, turn
  on Intel VT-x in the BIOS (on HP laptops: press F10 at start-up, then Advanced, System Options).

## 1. Install WSL with Ubuntu (PowerShell, as administrator)

Right-click Start, choose "Terminal (Admin)" or "Windows PowerShell (Admin)", and run:

```powershell
wsl --install -d Ubuntu-24.04
```

Restart when asked. Ubuntu then opens and asks you to create a Linux user name and password (they are separate
from your Windows ones). From now on, open "Ubuntu 24.04" from the Start menu whenever this guide says "Ubuntu
terminal".

If you already have Docker Desktop, turn off its integration for this distribution (Docker Desktop, Settings,
Resources, WSL integration) so two Docker engines do not compete.

## 2. Install Docker inside Ubuntu (Ubuntu terminal)

```bash
sudo apt-get update && sudo apt-get install -y docker.io docker-compose-v2 docker-buildx git python3
```

```bash
sudo usermod -aG docker $USER
```

Close the Ubuntu window and open it again (so the group change applies), then check:

```bash
docker run --rm hello-world
```

If it says it cannot connect to the Docker daemon, systemd is probably off: run
`echo -e "[boot]\nsystemd=true" | sudo tee /etc/wsl.conf`, then in PowerShell run `wsl --shutdown`, reopen Ubuntu
and try again.

## 3. Get the code (Ubuntu terminal)

The repository is private. Make an SSH key in Ubuntu and add it to your GitHub account:

```bash
ssh-keygen -t ed25519 -C "qedra-laptop"
```

```bash
cat ~/.ssh/id_ed25519.pub
```

Copy the line it prints into GitHub, Settings (your profile), SSH and GPG keys, New SSH key. Then:

```bash
cd ~ && git clone git@github.com:Lushegs01/Qedra.git qedra && cd qedra
```

## 4. Build the images (Ubuntu terminal, inside ~/qedra)

```bash
docker build -f docker/analyser.Dockerfile -t qedra-analyser:local .
```

```bash
docker build -f docker/qedra.Dockerfile -t qedra:local .
```

```bash
docker build -f docker/dashboard.Dockerfile -t qedra-dashboard:local .
```

The first one takes the longest (it downloads Foundry, compilers, Halmos and Slither). Every download is pinned by
version and checksum.

## 5. Generate secrets and start

```bash
sudo python3 deploy/init.py --domain localhost --internal-tls --https-port 8443 --http-port 8080
```

It prints the dashboard admin password **once**; save it in your password manager. (Port 8443 avoids clashes
with anything else on Windows that uses 443.)

```bash
sudo docker compose -f deploy/compose.yml up -d
```

```bash
sudo docker compose -f deploy/compose.yml ps
```

All five services should be "running" (Postgres "healthy") after about half a minute.

## 6. Open it (in your Windows browser)

Go to **https://localhost:8443/** and sign in as `admin` with the printed password.

The browser warns that the certificate is not trusted, because Caddy made it itself for `localhost`. For a demo
on your own machine, choose "Advanced", then "Continue to localhost". Do not install Caddy's certificate as a
trusted root on Windows unless you understand that it could then vouch for any website on this laptop.

## 7. Try it (Ubuntu terminal)

Load the tokens into this terminal session (they stay out of your shell history):

```bash
set -a && . deploy/.env && set +a
```

A small helper that asks Guard about a transfer from the demo payout agent:

```bash
check() { curl -sk https://localhost:8443/guard/v1/check -H "Authorization: Bearer $QEDRA_AGENT_TOKEN" -H 'content-type: application/json' -d "{\"tool\":\"transfer_funds\",\"arguments\":{\"amount_kobo\":$1,\"to\":\"$2\",\"reference\":\"$3\"}}"; echo; }
```

```bash
check 100000 0123456789 demo-1
```

1,000 NGN to a known beneficiary: `"verdict":"allow"`.

```bash
check 200000000 0222222222 demo-2
```

2,000,000 NGN: `"verdict":"hold"`, waiting for a finance lead. Open **Approvals** in the dashboard and approve it;
Guard re-checks it against the current rules before allowing it.

```bash
check 100000 9988776655 demo-3
```

A beneficiary first seen an hour ago: `"verdict":"deny"`, reason "new beneficiary".

```bash
check 600000000 0123456789 demo-4
```

6,000,000 NGN: denied, "over hard cap".

The **Decisions** and **Audit** pages show each decision; **Audit** also runs the tamper check.

To scan a smart contract with Verify, copy a Foundry project into the projects folder and start a scan:

```bash
sudo cp -r examples/vault-exploit/project /var/lib/qedra/projects/vault
```

```bash
curl -sk https://localhost:8443/rest/v1/scans -H "Authorization: Bearer $QEDRA_API_TOKEN" -H 'content-type: application/json' -d '{"project":"vault","fixture":"VaultFixture","test_paths":["test/VaultFixture.t.sol"],"invariant_runs":8192,"halmos_timeout_s":120}'
```

Then follow it under **Scans** in the dashboard. On this example QEDRA finds the share-inflation bug and produces
a runnable exploit test (`test_QEDRA_erc4626_depositor_protection`). A scan takes several minutes on a laptop.

## Everyday use

- **Stop:** `sudo docker compose -f deploy/compose.yml stop` (from `~/qedra`).
- **Start again:** open the Ubuntu terminal, then `cd ~/qedra && sudo docker compose -f deploy/compose.yml up -d`.
  Data (decisions, held approvals, the audit log) is kept between restarts.
- **Free the memory WSL uses:** `wsl --shutdown` in PowerShell.
- **Update to the latest code:** `git pull`, rebuild the three images (step 4), then `up -d` again.
- **Start over completely:** `sudo docker compose -f deploy/compose.yml down -v`, then `sudo rm -rf deploy/.env deploy/config`,
  then steps 5 and 6. This deletes all decisions and the audit log.

## If something goes wrong

| Symptom | Fix |
|---|---|
| `docker build` says `--mount` "requires BuildKit" | `sudo apt-get install -y docker-buildx` |
| "port is already allocated" for 8443 or 8080 | Start over (above) and pass other ports to `init.py`, e.g. `--https-port 9443 --http-port 9080` |
| A scan ends with every property UNKNOWN and "out of memory" or "killed" | Give WSL more memory: create `C:\Users\<you>\.wslconfig` with `[wsl2]` and `memory=10GB`, then `wsl --shutdown` |
| The browser cannot reach `https://localhost:8443` | Check `sudo docker compose -f deploy/compose.yml ps`; if all are running, run `wsl --shutdown` and start again (WSL's port forwarding occasionally sticks) |
| `init.py` says no Docker socket | Docker is not running: `sudo systemctl start docker` |

Anything else: run `sudo docker compose -f deploy/compose.yml logs --tail 50` and send the output (it contains no
secrets; `deploy/.env` does, so never share that file).

## Safety

- `deploy/.env` holds every token and password for this installation. It is readable only by root and is never
  committed. Turn on BitLocker if the laptop could be lost.
- Only this laptop can reach the services. Do not forward ports on your router to it.
- This setup uses the demo policy and mock beneficiaries. Never put live payment-provider keys on it.
