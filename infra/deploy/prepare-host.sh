#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

[[ "$EUID" -eq 0 ]]
[[ "${SYNKRON_NONCE:-}" =~ ^[a-f0-9]{32}$ ]]
install -d -m 700 /var/lib/synkron-deploy
exec 3>&1
exec >>/var/lib/synkron-deploy/prepare.log 2>&1

failed() {
  printf 'SYNKRON_RESULT={"nonce":"%s","status":"failed","phase":"prepare"}\n' \
    "$SYNKRON_NONCE" >&3
}
trap failed ERR

timeout 900 cloud-init status --wait
mountpoint -q /srv/synkron
systemctl is-active --quiet docker
[[ "$(docker info --format '{{.DockerRootDir}}')" == /srv/synkron/docker ]]
docker compose version
command -v openssl
command -v python3

# Esta clave solo descifra entregas destinadas a esta VM; no es una clave SSH.
exec 9>/var/lib/synkron-deploy/transport.lock
flock -w 30 9
key=/var/lib/synkron-deploy/transport.key
cert=/var/lib/synkron-deploy/transport.crt
new_key=false
if [[ ! -s "$key" ]]; then
  openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:3072 -out "$key"
  new_key=true
fi
if [[ "$new_key" == true || ! -s "$cert" ]] || ! openssl x509 -in "$cert" -noout -checkend 86400; then
  openssl req -new -x509 -key "$key" -days 3650 \
    -subj /CN=synkron-deployment -out "$cert"
fi
chmod 600 "$key" "$cert"

python3 - <<'PY' >&3
import json
import os
from pathlib import Path

pins = {}
current = Path('/srv/synkron/current')
if current.is_symlink():
    manifest = json.loads((current / 'release.json').read_text())
    pins = {ref: pin for ref, pin in manifest['images'].items()
            if not ref.startswith('ghcr.io/')}
print('SYNKRON_RESULT=' + json.dumps({
    'nonce': os.environ['SYNKRON_NONCE'], 'status': 'success',
    'certificate': Path('/var/lib/synkron-deploy/transport.crt').read_text(),
    'infrastructure_images': pins,
}, separators=(',', ':')))
PY
