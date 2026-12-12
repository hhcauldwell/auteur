# Running otteur on a GCP VM

Everything runs on one small Compute Engine VM: the same code, the same
TinyDB file and the same `auteur` commands as on your laptop.

| Piece | What it does |
|---|---|
| `otteur-web` service | The feedback web app (`auteur serve`) on `127.0.0.1:8000`, not reachable directly from the internet |
| `cloudflared` | A Cloudflare Tunnel that connects your domain to that web app. Cloudflare provides HTTPS, and no ports are opened on the VM |
| `otteur-run` timer | `auteur run` every Sunday at 14:00 UTC; catches up if the VM was off |
| `otteur-backup` timer | Copies the database to Cloud Storage nightly, kept 30 days |
| unattended-upgrades | Installs security updates automatically |

Cost: an `e2-micro` VM with a 30 GB standard disk is in GCP's free tier in
`us-central1`, `us-east1` and `us-west1`. Expect a few dollars a month for its
public IP address. Backups cost pennies.

All commands below run on your laptop from the repo root, through
`deploy/otteur-vm.sh`. It needs the project set explicitly, so nothing lands in
another project by accident:

```sh
export OTTEUR_PROJECT=your-project-id   # optional: OTTEUR_ZONE (us-central1-a), OTTEUR_VM (otteur)
```

## First-time setup

1. **Create the VM and the backup bucket.** The project needs billing enabled,
   even for free-tier use.
   ```sh
   gcloud services enable compute.googleapis.com --project "$OTTEUR_PROJECT"
   deploy/otteur-vm.sh create
   ```

2. **Install otteur.** Installs packages, adds a swap file, clones the repo
   and installs the systemd units. It stops before starting anything because
   there's no `.env` yet.
   ```sh
   deploy/otteur-vm.sh setup          # or: setup some-branch
   ```

3. **Set the public URL, then copy your settings and database up.** Every
   feedback link in every email uses `AUTEUR_PUBLIC_URL`, so pick the address
   for good before the first real email (a subdomain such as
   `https://app.otteur.com` keeps `otteur.com` free for a website later).
   Edit `AUTEUR_PUBLIC_URL` in your local `.env`, then:
   ```sh
   deploy/otteur-vm.sh copy-data
   deploy/otteur-vm.sh setup          # starts the web app and timers
   ```

4. **Connect the domain with a Cloudflare Tunnel.** In the Cloudflare
   dashboard (dash.cloudflare.com), open **Networking**, then **Tunnels**, and
   create a tunnel (type *Cloudflared*) named `otteur`.
   - For the environment, choose **Debian** and copy the install commands it
     shows. Run them on the VM (`deploy/otteur-vm.sh ssh`, then paste). The last
     command, `sudo cloudflared service install <token>`, makes the tunnel start
     on boot.
   - Route your hostname to the app: open the tunnel, then the **Routes** tab,
     then **Add route**, then **Published application**. Enter the subdomain
     and domain from step 3 (e.g. `app` and `otteur.com`), leave the path
     empty, and set the Service URL to `http://localhost:8000`. Cloudflare
     creates the DNS record. (Older dashboards called this a "public hostname",
     under Zero Trust, then Networks, then Tunnels.)
   - Check it from your laptop: `curl https://<your hostname>/health` prints
     `ok`.

5. **Send a test email** with working links:
   ```sh
   deploy/otteur-vm.sh cli run --no-sync
   ```

From now on the VM's database is the real one. Don't run `auteur run`,
`feedback` or `rate` against your laptop copy. Run them on the VM with
`deploy/otteur-vm.sh cli ...`.

## Day to day

```sh
deploy/otteur-vm.sh status              # services, timers, last run, code version
deploy/otteur-vm.sh logs web -f         # follow the web app's log (also: logs run, logs backup)
deploy/otteur-vm.sh cli db runs         # any auteur command, run on the VM
deploy/otteur-vm.sh cli rate            # interactive commands work too
deploy/otteur-vm.sh setup               # deploy the latest main after merging
deploy/otteur-vm.sh ssh                 # a shell on the VM
```

On the VM, files are in `/opt/otteur`: `app/` (code), `.env`, `data/`.
`systemctl start otteur-run` runs the weekly job immediately.

## Backups and restore

Backups are at `gs://<project>-otteur-backups/auteur-YYYY-MM-DD.json`. To
restore one:

```sh
gcloud storage cp gs://<project>-otteur-backups/auteur-2027-01-01.json data/auteur.json
deploy/otteur-vm.sh copy-data --force   # also re-uploads your local .env
```

## Watch the API quota

Each weekly run syncs a week of Movie of the Night changes. Prime's catalog
changes often, so check the first few runs (`deploy/otteur-vm.sh logs run`).
The sync always stops at `AUTEUR_QUOTA_RESERVE` and resumes next time.
