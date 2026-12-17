#!/usr/bin/env python3
"""Entrega por Azure Run Command. Solo usa Python estándar, Docker y OpenSSL."""

import base64
import contextlib
import datetime
import fcntl
import io
import ipaddress
import json
import os
from pathlib import Path, PurePosixPath
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request


ROOT = Path('/srv/synkron')
BACKENDS = ('api', 'sync', 'academic', 'sport', 'personal', 'monitoring', 'automation')
SCHEMAS = {'api': 'auth', **{name: name for name in BACKENDS if name != 'api'}}
APIS = list(BACKENDS)
WORKERS = ['sync-publisher', 'sync-event-publisher', 'sync-worker',
           'monitoring-consumer', 'automation-scheduler', 'automation-consumer',
           'automation-notifications', 'automation-reminders']
FRONTENDS = ['web', 'academic-web', 'sport-web', 'personal-web']
RUNTIME = APIS + WORKERS + FRONTENDS + ['gateway']
FILES = ['compose.cloud.yaml', 'infra/gateway/Caddyfile.cloud', 'infra/deploy/cd.py']
FILES += [f'infra/postgres/{name}/01-create-app.sql' for name in BACKENDS]
BUNDLE_FILES = set(FILES + ['compose.images.json', 'release.json',
                          'private/cloud.env', 'private/registry-token'])
VM_PATTERN = re.compile(
    r'/subscriptions/[a-fA-F0-9-]+/resourceGroups/[\w.-]+/'
    r'providers/Microsoft\.Compute/virtualMachines/[\w.-]+', re.IGNORECASE)


class DeploymentError(Exception):
    """Mensaje controlado: no incluye salidas ni valores de configuración privada."""


def command(args, *, env=None, capture=True, timeout=600, log=None):
    result = subprocess.run(args, env=env, text=True, timeout=timeout,
                            stdout=subprocess.PIPE if capture else log,
                            stderr=subprocess.PIPE if capture else subprocess.STDOUT)
    if result.returncode:
        # No incluir stdout/stderr: pueden contener valores del entorno o SQL.
        raise DeploymentError(f'Ha fallado la operación {args[0]} (código {result.returncode}).')
    return result.stdout if capture else ''


def parse_env(text):
    values = {}
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        name, separator, value = line.partition('=')
        if (not separator or not re.fullmatch(r'[A-Z][A-Z0-9_]*', name)
                or not re.fullmatch(r'[A-Za-z0-9_./:@,+-]+', value) or name in values):
            raise DeploymentError('Configuración cloud inválida; usar el formato generado en tmp/cloud.env.')
        if value == 'replace-me-locally':
            raise DeploymentError('La configuración cloud conserva un valor de ejemplo.')
        values[name] = value
    return values


def validate_env(text, compose_text):
    values = parse_env(text)
    required = set(re.findall(r'\$\{([A-Z][A-Z0-9_]*):\?', compose_text))
    required.discard('SYNKRON_IMAGE_TAG')
    if required - values.keys():
        raise DeploymentError('Faltan variables requeridas en SYNKRON_CLOUD_ENV.')
    if 'SYNKRON_IMAGE_TAG' in values:
        raise DeploymentError('La versión debe proceder de CI, no de SYNKRON_CLOUD_ENV.')
    if not re.fullmatch(r'[a-f0-9]{64}', values.get('SYNC_CREDENTIALS_KEY', '')):
        raise DeploymentError('La clave de cifrado de Sync no tiene el formato esperado.')
    if len(values.get('CSRF_SECRET', '')) < 64:
        raise DeploymentError('La clave CSRF no tiene la longitud requerida.')
    return values


def private_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, 'w') as stream:
        stream.write(data)


def check_current():
    sha = os.environ.get('DEPLOY_SHA', '')
    repo = os.environ.get('GITHUB_REPOSITORY', '')
    if not re.fullmatch(r'[a-f0-9]{40}', sha) or not re.fullmatch(r'[\w.-]+/[\w.-]+', repo):
        raise DeploymentError('Referencia de despliegue inválida.')
    request = urllib.request.Request(
        f'https://api.github.com/repos/{repo}/git/ref/heads/main',
        headers={'Authorization': 'Bearer ' + os.environ['GH_TOKEN'],
                 'Accept': 'application/vnd.github+json', 'User-Agent': 'synkron-cd'})
    with urllib.request.urlopen(request, timeout=30) as response:
        current = json.load(response)['object']['sha']
    if current != sha:
        raise DeploymentError('Este CI ha sido sustituido por otra versión de main; no se desplegará.')


def audit_outputs():
    vm_id = command(['terraform', '-chdir=infra/terraform/environments/lab',
                     'output', '-raw', 'virtual_machine_id']).strip()
    public_ip = command(['terraform', '-chdir=infra/terraform/environments/lab',
                         'output', '-raw', 'public_ip_address']).strip()
    if not VM_PATTERN.fullmatch(vm_id):
        raise DeploymentError('El estado no contiene una VM válida para desplegar.')
    ipaddress.IPv4Address(public_ip)
    # El ID completo contiene la suscripción guardada en Secrets. GitHub suprime
    # outputs de jobs que incluyan secretos; reconstruirlo en deploy desde el Secret.
    parts = vm_id.split('/')
    values = {'resource_group': parts[4], 'vm_name': parts[8], 'public_ip': public_ip}
    with open(os.environ['GITHUB_OUTPUT'], 'a') as stream:
        for key, value in values.items():
            stream.write(f'{key}={value}\n')


def parse_result(response, nonce):
    text = '\n'.join(item.get('message', '') for item in response.get('value', []))
    matches = []
    for line in re.findall(r'SYNKRON_RESULT=(\{[^\r\n]*\})', text):
        try:
            result = json.loads(line)
        except ValueError:
            continue
        if result.get('nonce') == nonce:
            matches.append(result)
    if len(matches) != 1:
        raise DeploymentError('Azure no devolvió un recibo inequívoco de ejecución; revisar la VM.')
    return matches[0]


def run_command(script, nonce):
    vm_id = os.environ.get('VM_ID', '')
    if not VM_PATTERN.fullmatch(vm_id):
        raise DeploymentError('VM_ID no tiene el formato esperado.')
    # El agente puede invocar /bin/sh e ignorar el shebang del archivo recibido.
    wrapper = script.with_suffix('.invoke.sh')
    body = script.read_text()
    delimiter = 'SYNKRON_BASH_' + nonce
    if delimiter in body:
        raise DeploymentError('Delimitador de transporte inesperado.')
    private_write(wrapper, "#!/bin/sh\nexec /bin/bash <<'" + delimiter + "'\n" + body + '\n' + delimiter + '\n')
    if wrapper.stat().st_size > 128 * 1024:
        raise DeploymentError('El paquete supera el tamaño admitido por esta entrega.')
    response = command(['az', 'vm', 'run-command', 'invoke', '--ids', vm_id,
                        '--command-id', 'RunShellScript', '--scripts', '@' + str(wrapper),
                        '--output', 'json', '--only-show-errors'], timeout=2700)
    return parse_result(json.loads(response), nonce)


def check_dns(hosts, expected_ip):
    ipaddress.IPv4Address(expected_ip)
    for host in hosts:
        if not re.fullmatch(r'[a-zA-Z0-9.-]+', host):
            raise DeploymentError('Nombre público inválido.')
        addresses = {item[4][0] for item in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)}
        if addresses != {expected_ip}:
            raise DeploymentError('Los cuatro nombres DNS deben apuntar únicamente a la IP pública del lab.')


def resolve_images(config, previous):
    images = {}
    for ref in sorted({service['image'] for service in config['services'].values()}):
        if not ref.startswith('ghcr.io/') and ref in previous:
            pin = previous[ref]
            if not re.fullmatch(re.escape(ref) + r'@sha256:[a-f0-9]{64}', pin):
                raise DeploymentError('Referencia de infraestructura anterior inválida.')
        else:
            descriptor = json.loads(command(['docker', 'buildx', 'imagetools', 'inspect',
                                               ref, '--format', '{{json .Manifest}}']))
            digest = descriptor.get('digest', '')
            if not re.fullmatch(r'sha256:[a-f0-9]{64}', digest):
                raise DeploymentError('No se pudo determinar el digest de una imagen.')
            pin = f'{ref}@{digest}'
        images[ref] = pin
    override = {'services': {name: {'image': images[service['image']]}
                            for name, service in config['services'].items()}}
    return images, override


def make_bundle(directory, env_text, token, manifest, override):
    archive = directory / 'release.tar.gz'
    generated = {'private/cloud.env': env_text,
                 'private/registry-token': token,
                 'release.json': json.dumps(manifest),
                 'compose.images.json': json.dumps(override)}
    with tarfile.open(archive, 'w:gz') as tar:
        for name in FILES:
            info = tar.gettarinfo(name, arcname=name)
            info.mode = 0o600
            with open(name, 'rb') as stream:
                tar.addfile(info, stream)
        for name, value in generated.items():
            data = value.encode()
            info = tarfile.TarInfo(name)
            info.mode, info.size = 0o600, len(data)
            tar.addfile(info, io.BytesIO(data))
    return archive


def extract_bundle(archive, destination):
    with tarfile.open(archive, 'r:gz') as tar:
        members = tar.getmembers()
        if (len(members) != len(BUNDLE_FILES)
                or {item.name for item in members} != BUNDLE_FILES
                or sum(item.size for item in members) > 2 * 1024 * 1024):
            raise DeploymentError('Contenido de entrega inesperado.')
        for item in members:
            path = PurePosixPath(item.name)
            if not item.isfile() or path.is_absolute() or '..' in path.parts:
                raise DeploymentError('Ruta o tipo de archivo no permitido en la entrega.')
        for item in members:
            target = destination / item.name
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            with tar.extractfile(item) as source, open(target, 'xb') as output:
                os.chmod(target, 0o600)
                shutil.copyfileobj(source, output)


def receive_script(envelope, sha, nonce):
    """Solo el paquete cifrado entra en el script almacenado por Azure Run Command."""
    encoded = base64.b64encode(envelope.read_bytes()).decode()
    # El extractor se obtiene de este mismo fichero para no duplicar su política.
    import inspect
    extractor = inspect.getsource(extract_bundle)
    return f'''#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
work="$(mktemp -d /srv/synkron/.receive-XXXXXXXX)"
trap 'rm -rf -- "$work"' EXIT
failure() {{
  printf 'SYNKRON_RESULT={{"nonce":"{nonce}","sha":"{sha}","status":"failed","phase":"receive"}}\\n'
}}
trap failure ERR
base64 --decode >"$work/envelope.cms" <<'SYNKRON_CIPHERTEXT'
{encoded}
SYNKRON_CIPHERTEXT
openssl cms -decrypt -binary -inform DER -in "$work/envelope.cms" \\
  -recip /var/lib/synkron-deploy/transport.crt \\
  -inkey /var/lib/synkron-deploy/transport.key \\
  -out "$work/release.tar.gz" 2>"$work/decrypt.log"
python3 - "$work/release.tar.gz" "$work" <<'SYNKRON_EXTRACTOR'
import os, shutil, sys, tarfile
from pathlib import Path, PurePosixPath
class DeploymentError(Exception): pass
BUNDLE_FILES = {repr(BUNDLE_FILES)}
{extractor}
extract_bundle(Path(sys.argv[1]), Path(sys.argv[2]) / 'release')
SYNKRON_EXTRACTOR
trap - ERR
python3 "$work/release/infra/deploy/cd.py" host "$work/release" {sha} {nonce}
'''


def summary(text):
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as stream:
            stream.write(text + '\n')


def runner():
    check_current()
    sha = os.environ['DEPLOY_SHA']
    env_text = os.environ.get('SYNKRON_CLOUD_ENV', '')
    values = validate_env(env_text, Path('compose.cloud.yaml').read_text())
    token = os.environ.get('GH_TOKEN', '')
    if not token:
        raise DeploymentError('Falta el token de lectura de GHCR.')
    nonce = secrets.token_hex(16)
    with tempfile.TemporaryDirectory(prefix='synkron-release-') as name:
        directory = Path(name)
        env_file = directory / 'cloud.env'
        private_write(env_file, env_text)
        environment = {**os.environ, **values, 'SYNKRON_IMAGE_TAG': 'sha-' + sha}
        config = json.loads(command(['docker', 'compose', '--env-file', str(env_file),
                                      '-f', 'compose.cloud.yaml', 'config', '--format', 'json'], env=environment))
        hosts = [config['services']['gateway']['environment'][key]
                 for key in ['SYNKRON_HOST', 'CAMPUS_HOST', 'SPORT_HOST', 'PERSONAL_HOST']]
        check_dns(hosts, os.environ['PUBLIC_IP'])
        prepare = directory / 'prepare.sh'
        private_write(prepare, 'export SYNKRON_NONCE=' + nonce + '\n' +
                      Path('infra/deploy/prepare-host.sh').read_text())
        prepared = run_command(prepare, nonce)
        if prepared.get('status') != 'success':
            raise DeploymentError('La VM no ha superado las comprobaciones del host.')
        cert = directory / 'transport.crt'
        private_write(cert, prepared['certificate'])
        command(['openssl', 'x509', '-in', str(cert), '-noout', '-checkend', '0'])
        images, override = resolve_images(config, prepared.get('infrastructure_images', {}))
        username = os.environ['GITHUB_ACTOR']
        if not re.fullmatch(r'[A-Za-z0-9_\[\]-]+', username):
            raise DeploymentError('Usuario del registro inválido.')
        manifest = {'sha': sha, 'nonce': nonce, 'images': images, 'hosts': hosts,
                    'registry_user': username, 'created_at': datetime.datetime.now(datetime.timezone.utc).isoformat()}
        archive = make_bundle(directory, env_text, token, manifest, override)
        envelope = directory / 'release.cms'
        command(['openssl', 'cms', '-encrypt', '-binary', '-aes-256-gcm', '-outform', 'DER',
                 '-in', str(archive), '-out', str(envelope), str(cert)])
        script = directory / 'receive.sh'
        private_write(script, receive_script(envelope, sha, nonce))
        # Volver a comprobar main inmediatamente antes de modificar la aplicación.
        check_current()
        result = run_command(script, nonce)
        if result.get('sha') != sha or result.get('status') != 'success':
            summary('Despliegue fallido. Reversión: ' + result.get('rollback', 'no confirmada') + '.')
            raise DeploymentError('La VM no confirmó el despliegue. Fase: ' + result.get('phase', 'desconocida') +
                                  '. Revisar su recibo y registro privado.')
        public_check(hosts)
        summary(f'Desplegado `{sha}`. Imágenes fijadas por digest; cuatro interfaces verificadas por HTTPS.')


def public_check(hosts, attempts=12):
    pending = set(hosts)
    for attempt in range(attempts):
        for hostname in list(pending):
            try:
                with urllib.request.urlopen('https://' + hostname + '/healthz', timeout=5) as response:
                    if response.status == 200 and response.url.startswith('https://' + hostname + '/'):
                        pending.remove(hostname)
            except (OSError, ValueError):
                pass
        if not pending:
            return
        if attempt + 1 < attempts:
            time.sleep(10)
    raise DeploymentError('No se confirmó HTTPS público en las cuatro interfaces; revisar DNS y Caddy.')


def protected_changes(previous, current):
    names = {name for name in previous.keys() | current.keys()
             if '_DB_' in name or name.startswith('RABBITMQ_') or name == 'SYNC_CREDENTIALS_KEY'}
    return any(previous.get(name) != current.get(name) for name in names)


def install_config(release):
    for name in [item for item in FILES if item.startswith('infra/') and item != 'infra/deploy/cd.py']:
        destination = ROOT / name
        destination.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
        temporary = destination.with_suffix(destination.suffix + '.new')
        shutil.copyfile(release / name, temporary)
        temporary.chmod(0o644)
        os.replace(temporary, destination)


def host(incoming, sha, nonce):
    if os.geteuid() != 0 or not re.fullmatch(r'[a-f0-9]{40}', sha) or not re.fullmatch(r'[a-f0-9]{32}', nonce):
        raise DeploymentError('Invocación del host inválida.')
    manifest = json.loads((incoming / 'release.json').read_text())
    if manifest.get('sha') != sha or manifest.get('nonce') != nonce:
        raise DeploymentError('La entrega no corresponde a esta ejecución.')
    root_device = os.stat(ROOT).st_dev
    if root_device == os.stat(ROOT.parent).st_dev:
        raise DeploymentError('No está montado el disco de datos.')
    with open(ROOT / '.deploy.lock', 'a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise DeploymentError('Existe otro despliegue activo en la VM.')
        return deploy_on_host(incoming, sha, nonce, manifest)


def deploy_on_host(incoming, sha, nonce, manifest):
    releases = ROOT / 'releases'
    releases.mkdir(exist_ok=True, mode=0o700)
    release = releases / (sha + '-' + nonce)
    shutil.move(str(incoming), release)
    current_link = ROOT / 'current'
    previous = current_link.resolve() if current_link.is_symlink() else None
    if previous and previous.parent != releases:
        raise DeploymentError('La versión anterior está fuera del directorio de entregas.')
    log_path = release / 'private/deploy.log'
    result = {'nonce': nonce, 'sha': sha, 'status': 'failed', 'phase': 'preflight', 'rollback': 'not_needed'}
    token_file = release / 'private/registry-token'
    rollout = False
    unchanged_schema = False
    migration_started = False
    before = None
    with open(log_path, 'a', opener=lambda path, flags: os.open(path, flags, 0o600)) as log:
        with tempfile.TemporaryDirectory(prefix='registry-', dir=release / 'private') as docker_config:
            docker_env = {**os.environ, 'DOCKER_CONFIG': docker_config}

            def compose(version, args, capture=False, timeout=600):
                version_sha = json.loads((version / 'release.json').read_text())['sha']
                env = {**docker_env, 'SYNKRON_IMAGE_TAG': 'sha-' + version_sha}
                return command(['docker', 'compose', '-p', 'synkron-cloud', '--project-directory', str(ROOT),
                                '--env-file', str(version / 'private/cloud.env'),
                                '-f', str(version / 'compose.cloud.yaml'),
                                '-f', str(version / 'compose.images.json'), *args],
                               env=env, capture=capture, timeout=timeout, log=log)

            def fingerprint():
                snapshots = []
                for backend, schema in SCHEMAS.items():
                    def query(sql):
                        return compose(release, ['exec', '-T', backend + '-db', 'sh', '-c',
                            'psql -X -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atc "$1"', 'sh', sql], capture=True)
                    exists = query(f"SELECT to_regclass('{schema}.pgmigrations') IS NOT NULL").strip()
                    rows = query(f'SELECT name FROM {schema}.pgmigrations ORDER BY id') if exists == 't' else ''
                    snapshots.append((backend, rows))
                return snapshots

            def runtime(version):
                compose(version, ['up', '-d', '--no-deps', '--wait', '--wait-timeout', '180', *APIS])
                compose(version, ['up', '-d', '--no-deps', *WORKERS])
                compose(version, ['up', '-d', '--no-deps', '--wait', '--wait-timeout', '180', *FRONTENDS])
                compose(version, ['up', '-d', '--no-deps', '--force-recreate', '--wait',
                                  '--wait-timeout', '180', 'gateway'])
                previous_samples = None
                for _ in range(2):
                    time.sleep(5)
                    ids = compose(version, ['ps', '--all', '--quiet', *RUNTIME], capture=True).split()
                    if len(ids) != len(RUNTIME):
                        raise DeploymentError('Faltan procesos de aplicación.')
                    states = command(['docker', 'inspect', '--format',
                        '{{json .State}}', *ids])
                    samples = {}
                    for identifier, line in zip(ids, states.splitlines(), strict=True):
                        state = json.loads(line)
                        if not state.get('Running') or state.get('Health', {}).get('Status', 'healthy') != 'healthy':
                            raise DeploymentError('Un proceso no permanece disponible.')
                        samples[identifier] = state['StartedAt']
                    if previous_samples is not None and samples != previous_samples:
                        raise DeploymentError('Un proceso se reinicia durante la comprobación.')
                    previous_samples = samples

            try:
                values = parse_env((release / 'private/cloud.env').read_text())
                if current_link.exists() and not current_link.is_symlink():
                    raise DeploymentError('La ruta current no es un enlace de despliegue.')
                if shutil.disk_usage(ROOT).free < 2 * 1024**3:
                    raise DeploymentError('El disco de datos no tiene margen para descargar una versión.')
                if previous:
                    old_values = parse_env((previous / 'private/cloud.env').read_text())
                    if protected_changes(old_values, values):
                        raise DeploymentError('La rotación de credenciales persistentes necesita un procedimiento específico.')
                install_config(release)
                compose(release, ['config', '--quiet'])
                with open(token_file) as secret:
                    login = subprocess.run(['docker', '--config', docker_config, 'login', 'ghcr.io',
                                            '--username', manifest['registry_user'], '--password-stdin'],
                                           stdin=secret, stdout=log, stderr=subprocess.STDOUT, timeout=60)
                if login.returncode:
                    raise DeploymentError('No se pudo autenticar la descarga de imágenes.')
                result['phase'] = 'pull'
                compose(release, ['pull', '--quiet'], timeout=900)
                token_file.unlink()
                result['phase'] = 'persistence'
                infra = [name + '-db' for name in BACKENDS] + ['rabbitmq']
                compose(release, ['up', '-d', '--no-deps', '--wait', '--wait-timeout', '180', *infra])
                before = fingerprint()
                result['phase'] = 'migrations'
                migration_started = True
                for backend in BACKENDS:
                    compose(release, ['run', '--rm', '--no-deps', backend + '-migrate'], timeout=180)
                unchanged_schema = before == fingerprint()
                compose(release, ['run', '--rm', '--no-deps', 'monitoring-setup'])
                result['phase'] = 'rollout'
                rollout = True
                runtime(release)
                temporary_link = ROOT / ('.current-' + nonce)
                temporary_link.symlink_to(release)
                os.replace(temporary_link, current_link)
                result.update(status='success', phase='complete')
            except Exception as error:
                # Detalle solo en el registro privado de la VM, sin publicar logs de servicios en Actions.
                detail = str(error) if isinstance(error, DeploymentError) else type(error).__name__
                log.write(f'Fallo de fase {result["phase"]}: {detail}\n')
                if previous:
                    install_config(previous)
                if rollout and previous and unchanged_schema:
                    try:
                        runtime(previous)
                        result['rollback'] = 'completed'
                    except Exception:
                        result['rollback'] = 'failed'
                elif rollout:
                    result['rollback'] = 'manual_schema_review' if previous else 'no_previous_release'
                    # No ejecutar imágenes antiguas contra un esquema cuya compatibilidad desconocemos.
                    with contextlib.suppress(Exception):
                        compose(release, ['stop', '-t', '30', *RUNTIME])
                elif migration_started and previous:
                    # Una migración fallida puede haber confirmado otras anteriores del lote.
                    try:
                        safe = before == fingerprint()
                    except Exception:
                        safe = False
                    if not safe:
                        result['rollback'] = 'manual_schema_review'
                        with contextlib.suppress(Exception):
                            compose(release, ['stop', '-t', '30', *RUNTIME])
            finally:
                token_file.unlink(missing_ok=True)
                private_write(release / 'result.json', json.dumps(result))
    print('SYNKRON_RESULT=' + json.dumps(result, separators=(',', ':')))
    return 0 if result['status'] == 'success' else 1


def validate_config():
    """Validación de CI con valores exclusivamente ficticios, sin leer .env real."""
    with tempfile.TemporaryDirectory(prefix='synkron-config-') as name:
        env_file = Path(name) / 'fake.env'
        text = Path('.env.example').read_text().replace('replace-me-locally', '0' * 64)
        private_write(env_file, text)
        env = {**os.environ, **parse_env(text), 'SYNKRON_IMAGE_TAG': 'sha-' + '0' * 40}
        config = json.loads(command(['docker', 'compose', '--env-file', str(env_file),
            '-f', 'compose.cloud.yaml', 'config', '--format', 'json'], env=env))
        services = config['services']
        if len(services) != 36 or any('build' in item for item in services.values()):
            raise DeploymentError('El Compose cloud no contiene el conjunto esperado de imágenes.')
        if [key for key, item in services.items() if item.get('ports')] != ['gateway']:
            raise DeploymentError('Solo gateway debe publicar puertos.')
        for backend in BACKENDS:
            if services[backend]['depends_on'][backend + '-migrate']['condition'] != 'service_completed_successfully':
                raise DeploymentError('Una aplicación no espera a su migración.')
        print('Compose cloud correcto: 36 servicios, sin builds y con migraciones previas.')


if __name__ == '__main__':
    try:
        operation = sys.argv[1]
        if operation == 'current':
            check_current()
        elif operation == 'outputs':
            audit_outputs()
        elif operation == 'deploy':
            runner()
        elif operation == 'validate':
            validate_config()
        elif operation == 'host':
            raise SystemExit(host(Path(sys.argv[2]), sys.argv[3], sys.argv[4]))
        else:
            raise DeploymentError('Operación no reconocida.')
    except DeploymentError as error:
        print('::error::' + str(error), file=sys.stderr)
        raise SystemExit(1)
    except Exception:
        print('::error::La operación no pudo completarse; no se publican datos privados del fallo.', file=sys.stderr)
        raise SystemExit(1)
