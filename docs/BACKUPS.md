# Backups and restore

`deploy/backup.sh` backs up a Compose deployment into one archive; `deploy/restore.sh` puts it back, on the same
server or a new one. Both run from the repository root on the server, as root.

The archive holds every database (Guard's decisions and audit log, the API's jobs, the dashboard's sign-in state),
`deploy/.env` (all tokens and passwords), `deploy/config/`, the audit exports and anchors, and the self-service
accounts file. **It contains secrets**: keep it private, and encrypt it if it leaves the server (below).

## Back up now

```bash
sudo deploy/backup.sh
```

It writes `/var/lib/qedra/backups/qedra-<UTC time>.tar.gz` (readable by root only) and removes local archives
older than 7 days. It fails (non-zero exit) if any step fails, including a database dump that was cut short.

## Every night, copied off the server

A backup that lives only on the server is lost with the server. Create `deploy/backup.env` (git-ignored):

```bash
QEDRA_BACKUP_BUCKET=gs://<your-bucket>/qedra
QEDRA_BACKUP_PASSPHRASE_FILE=/root/qedra-backup-passphrase
QEDRA_BACKUP_KEEP_DAYS=7
```

Make the passphrase file and **store the same passphrase in your password manager**; without it the copies cannot
be opened:

```bash
sudo sh -c 'umask 077; openssl rand -base64 32 > /root/qedra-backup-passphrase'
```

Then schedule it (03:17 UTC daily):

```bash
echo "17 3 * * * root cd $HOME/qedra && deploy/backup.sh >> /var/log/qedra-backup.log 2>&1" | sudo tee /etc/cron.d/qedra-backup
```

### Google Cloud bucket

1. Cloud Storage, Buckets, Create: a name such as `qedra-backups-<something unique>`, the same region as the VM,
   Standard class, **Enforce public access prevention** on, uniform access control.
2. Optional but recommended: under the bucket's Protection settings, turn on **Object versioning** or a
   **retention policy** of 30 days, so a mistake or an intruder on the VM cannot delete the copies at once.
3. Give the VM permission to write there. By default a VM may only read Cloud Storage: stop the VM, Edit, under
   Security "Access scopes" choose "Set access for each API" and set **Storage** to **Read Write**, save and start
   it. (Or give the VM's service account the "Storage Object Creator" role on just this bucket.)
4. Test from the VM: `sudo deploy/backup.sh` should end with `copied to gs://...`.

On AWS use `QEDRA_BACKUP_BUCKET=s3://<bucket>/qedra` with the `aws` CLI installed and an instance role allowed to
`s3:PutObject` on that bucket.

## Restore

On a **new server**: create it as in the deployment guide, clone the repository and build (or pull) the images,
but **do not run `deploy/init.py`**: the backup brings back `deploy/.env`, so tokens, passwords and the dashboard
secret stay the same and agents keep working. Copy the archive over (for example
`gcloud storage cp gs://<bucket>/qedra/qedra-<time>.tar.gz.gpg .`), then:

```bash
sudo deploy/restore.sh qedra-<time>.tar.gz.gpg --passphrase-file /root/qedra-backup-passphrase
```

It asks before changing anything, then stops QEDRA, replaces the databases (anything recorded after the backup is
lost), puts the files back, starts QEDRA and runs the audit anchor check. If the database restore reports any
error other than the two a full dump always causes (dropping and recreating the role it runs as), it stops with
the errors and leaves QEDRA stopped; if the anchor check fails it says so and exits non-zero. Point your DNS at the new server if its
address changed.

**Test a restore at least once**, on a throwaway VM, before you need it. A backup nobody has restored is a hope,
not a backup. Auditors (SOC 2, ISO 27001) ask for evidence of a restore test; keep the date and result.

Tested: backup, encrypted backup, restore of both and a wrong passphrase refused, against Postgres 16 with
`docker compose` replaced by the local server (the full Compose stack was not run).
