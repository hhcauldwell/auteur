#!/usr/bin/env bash
# Manage the otteur VM from your laptop. See deploy/README.md.
#
#   export OTTEUR_PROJECT=my-gcp-project      # required, never guessed
#   deploy/otteur-vm.sh create                 # create the VM and backup bucket (once)
#   deploy/otteur-vm.sh setup [REF]            # install or update to REF (default main)
#   deploy/otteur-vm.sh copy-data [--force]    # upload .env and data/auteur.json (once)
#   deploy/otteur-vm.sh status                 # services, timers, last run
#   deploy/otteur-vm.sh logs [web|run|backup] [-f]
#   deploy/otteur-vm.sh cli <auteur args...>   # e.g. cli db runs, cli rate, cli run --no-sync
#   deploy/otteur-vm.sh ssh
set -euo pipefail

PROJECT="${OTTEUR_PROJECT:?Set OTTEUR_PROJECT to your GCP project id first}"
ZONE="${OTTEUR_ZONE:-us-central1-a}"   # e2-micro is free only in us-central1, us-east1, us-west1
VM="${OTTEUR_VM:-otteur}"
REGION="${ZONE%-*}"
BUCKET="gs://${OTTEUR_BUCKET:-$PROJECT-otteur-backups}"
ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"

gc() { gcloud --project "$PROJECT" "$@"; }
on_vm() { gc compute ssh "$VM" --zone "$ZONE" --command "$1" "${@:2}"; }

cmd="${1:-help}"
shift || true
case "$cmd" in
create)
    gc compute instances create "$VM" --zone "$ZONE" \
        --machine-type e2-micro \
        --image-family debian-13 --image-project debian-cloud \
        --boot-disk-size 30GB --boot-disk-type pd-standard \
        --scopes logging-write,monitoring-write,storage-rw
    if ! gc storage buckets describe "$BUCKET" >/dev/null 2>&1; then
        gc storage buckets create "$BUCKET" --location "$REGION" --uniform-bucket-level-access
        rules=$(mktemp)
        echo '{"rule": [{"action": {"type": "Delete"}, "condition": {"age": 30}}]}' > "$rules"
        gc storage buckets update "$BUCKET" --lifecycle-file "$rules"
        rm -f "$rules"
    fi
    echo "Created $VM in $ZONE and backup bucket $BUCKET. Next: $0 setup"
    ;;
setup)
    ref="${1:-main}"
    missing="'$ref' has no deploy/setup-vm.sh (is it pushed, and does it include the deploy files?). Nothing was changed."
    # Fetch the requested code first, then run that version's setup script.
    # Check the script exists at that ref before switching, so a wrong ref
    # leaves the VM untouched.
    on_vm "set -e
        if [ -d /opt/otteur/app/.git ]; then
            sudo git -C /opt/otteur/app fetch -q --tags origin
            target=origin/$ref
            sudo git -C /opt/otteur/app rev-parse -q --verify \$target >/dev/null || target=$ref
            if ! sudo git -C /opt/otteur/app cat-file -e \$target:deploy/setup-vm.sh 2>/dev/null; then
                echo \"$missing\" >&2; exit 1
            fi
            sudo git -C /opt/otteur/app checkout -q --detach \$target
            script=/opt/otteur/app/deploy/setup-vm.sh
        else
            script=\$(mktemp)
            curl -fsSL https://raw.githubusercontent.com/hhcauldwell/auteur/$ref/deploy/setup-vm.sh -o \$script \
                || { echo \"$missing\" >&2; exit 1; }
        fi
        sudo REF=$ref BUCKET=$BUCKET bash \$script"
    ;;
copy-data)
    [ -f "$ROOT_DIR/.env" ] && [ -f "$ROOT_DIR/data/auteur.json" ] || { echo "Need .env and data/auteur.json in $ROOT_DIR" >&2; exit 1; }
    if [ "${1:-}" != "--force" ] && on_vm "sudo test -e /opt/otteur/data/auteur.json" 2>/dev/null; then
        echo "The VM already has a database. Copying would overwrite it (and any feedback" >&2
        echo "recorded there). Use --force if that's really what you want." >&2
        exit 1
    fi
    gc compute scp --zone "$ZONE" "$ROOT_DIR/.env" "$ROOT_DIR/data/auteur.json" "$VM:~/"
    on_vm "set -e
        sudo systemctl stop otteur-web 2>/dev/null || true
        sudo install -d -o otteur -g otteur -m 750 /opt/otteur/data
        sudo install -o otteur -g otteur -m 600 ~/.env /opt/otteur/.env
        sudo install -o otteur -g otteur -m 640 ~/auteur.json /opt/otteur/data/auteur.json
        rm -f ~/.env ~/auteur.json
        sudo systemctl start otteur-web 2>/dev/null || true"
    echo "Copied. If this is the first time, run: $0 setup"
    ;;
status)
    on_vm "systemctl status otteur-web --no-pager -n 0; echo; systemctl list-timers 'otteur-*' --no-pager; echo
        echo 'Last weekly run:'; journalctl -u otteur-run -n 5 --no-pager -o cat
        echo; echo 'Code:'; git -C /opt/otteur/app log -1 --format='%h %s (%cr)'"
    ;;
logs)
    unit="otteur-${1:-web}"
    follow=""
    [ "${2:-}" = "-f" ] && follow="-f"
    on_vm "journalctl -u $unit -n 100 --no-pager $follow"
    ;;
cli)
    args=$(printf '%q ' "$@")
    on_vm "cd /opt/otteur && sudo -u otteur .venv/bin/auteur $args" --ssh-flag=-t
    ;;
ssh)
    gc compute ssh "$VM" --zone "$ZONE"
    ;;
*)
    sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'
    ;;
esac
