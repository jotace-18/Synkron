"""Pruebas de límites de confianza y resultados; no acceden a Azure ni a GHCR."""

import copy
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

import cd


class DeploymentTests(unittest.TestCase):
    def test_receipt_requires_one_matching_nonce_even_when_azure_reports_success(self):
        response = {'value': [{'code': 'ProvisioningState/succeeded', 'message': '[stdout]\nnothing'}]}
        with self.assertRaises(cd.DeploymentError):
            cd.parse_result(response, 'expected')
        receipt = {'nonce': 'expected', 'status': 'failed'}
        response['value'][0]['message'] = 'SYNKRON_RESULT=' + json.dumps(receipt)
        self.assertEqual(cd.parse_result(response, 'expected')['status'], 'failed')
        response['value'].append(copy.deepcopy(response['value'][0]))
        with self.assertRaises(cd.DeploymentError):
            cd.parse_result(response, 'expected')

    def test_configuration_rejects_expansion_and_preserves_no_values_in_error(self):
        for value in ['KEY=$(echo private-value)', 'KEY=${PRIVATE}', 'KEY=one\nKEY=two']:
            with self.assertRaises(cd.DeploymentError) as failure:
                cd.parse_env(value)
            self.assertNotIn('private-value', str(failure.exception))
        self.assertEqual(cd.parse_env('KEY=abc123\n'), {'KEY': 'abc123'})

    def test_persistent_credentials_cannot_be_rotated_by_replacing_containers(self):
        old = {'API_DB_PASSWORD': 'old', 'SYNC_CREDENTIALS_KEY': 'key',
               'RABBITMQ_PASSWORD': 'old', 'CSRF_SECRET': 'first'}
        changed = {**old, 'API_DB_PASSWORD': 'new'}
        self.assertTrue(cd.protected_changes(old, changed))
        self.assertTrue(cd.protected_changes(old, {**old, 'SYNC_CREDENTIALS_KEY': 'other'}))
        self.assertFalse(cd.protected_changes(old, {**old, 'CSRF_SECRET': 'second'}))

    def test_older_ci_cannot_deploy_after_main_advanced(self):
        response = io.BytesIO(json.dumps({'object': {'sha': 'b' * 40}}).encode())
        with patch.dict(os.environ, {'DEPLOY_SHA': 'a' * 40, 'GITHUB_REPOSITORY': 'owner/repo', 'GH_TOKEN': 'fake'}):
            with patch('urllib.request.urlopen', return_value=response):
                with self.assertRaises(cd.DeploymentError):
                    cd.check_current()

    def test_archive_rejects_links_and_unexpected_files(self):
        with tempfile.TemporaryDirectory() as name:
            archive = Path(name) / 'bad.tar.gz'
            with tarfile.open(archive, 'w:gz') as tar:
                for item in cd.BUNDLE_FILES:
                    info = tarfile.TarInfo(item)
                    info.size = 0
                    if item == 'private/cloud.env':
                        info.type = tarfile.SYMTYPE
                        info.linkname = '/etc/shadow'
                    tar.addfile(info, io.BytesIO())
            with self.assertRaises(cd.DeploymentError):
                cd.extract_bundle(archive, Path(name) / 'output')

    def test_image_selection_pins_digests_and_keeps_infrastructure_version(self):
        previous = {'postgres:17-bookworm': 'postgres:17-bookworm@sha256:' + 'b' * 64}
        config = {'services': {'db': {'image': 'postgres:17-bookworm'},
                               'api': {'image': 'ghcr.io/owner/api:sha-version'}}}
        with patch.object(cd, 'command', return_value=json.dumps({'digest': 'sha256:' + 'a' * 64})) as run:
            images, override = cd.resolve_images(config, previous)
        self.assertEqual(run.call_count, 1)
        self.assertEqual(override['services']['db']['image'], previous['postgres:17-bookworm'])
        self.assertTrue(images['ghcr.io/owner/api:sha-version'].endswith('@sha256:' + 'a' * 64))

    def test_encrypted_delivery_round_trip_and_tamper_rejection(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            key, cert, encrypted, decoded = [root / item for item in ['key', 'cert', 'encrypted', 'decoded']]
            subprocess.run(['openssl', 'req', '-new', '-x509', '-newkey', 'rsa:2048', '-nodes',
                '-keyout', str(key), '-out', str(cert), '-subj', '/CN=test', '-days', '1'],
                check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            plain = cd.make_bundle(root, 'KEY=private-value-to-protect\n', 'private-registry-token',
                                   {'sha': 'a' * 40}, {'services': {}})
            cd.command(['openssl', 'cms', '-encrypt', '-binary', '-aes-256-gcm', '-outform', 'DER',
                        '-in', str(plain), '-out', str(encrypted), str(cert)])
            self.assertNotIn(plain.read_bytes(), encrypted.read_bytes())
            script = cd.receive_script(encrypted, 'a' * 40, 'b' * 32)
            self.assertNotIn('private-value-to-protect', script)
            self.assertNotIn('private-registry-token', script)
            subprocess.run(['bash', '-n'], input=script, text=True, check=True)
            decrypt = ['openssl', 'cms', '-decrypt', '-binary', '-inform', 'DER', '-in', str(encrypted),
                       '-recip', str(cert), '-inkey', str(key), '-out', str(decoded)]
            cd.command(decrypt)
            self.assertEqual(decoded.read_bytes(), plain.read_bytes())
            cd.extract_bundle(decoded, root / 'unpacked')
            self.assertEqual((root / 'unpacked/private/registry-token').read_text(), 'private-registry-token')
            data = bytearray(encrypted.read_bytes())
            data[-1] ^= 1
            encrypted.write_bytes(data)
            with self.assertRaises(cd.DeploymentError):
                cd.command(decrypt)

    def test_run_command_forces_bash_and_checks_remote_receipt(self):
        nonce = 'b' * 32
        with tempfile.TemporaryDirectory() as name:
            script = Path(name) / 'script.sh'
            script.write_text('[[ 1 == 1 ]]\n')
            response = json.dumps({'value': [{'message': 'SYNKRON_RESULT=' + json.dumps({'nonce': nonce, 'status': 'success'})}]})
            with patch.dict(os.environ, {'VM_ID': '/subscriptions/1234/resourceGroups/lab/providers/Microsoft.Compute/virtualMachines/vm'}):
                with patch.object(cd, 'command', return_value=response) as run:
                    self.assertEqual(cd.run_command(script, nonce)['status'], 'success')
                wrapper = script.with_suffix('.invoke.sh')
                self.assertIn('exec /bin/bash', wrapper.read_text())
                subprocess.run(['sh', '-n', str(wrapper)], check=True)

    def test_job_outputs_do_not_contain_the_subscription_identifier(self):
        vm = '/subscriptions/1234/resourceGroups/lab/providers/Microsoft.Compute/virtualMachines/vm'
        with tempfile.TemporaryDirectory() as name:
            output = Path(name) / 'outputs'
            with patch.dict(os.environ, {'GITHUB_OUTPUT': str(output)}):
                with patch.object(cd, 'command', side_effect=[vm, '203.0.113.1']):
                    cd.audit_outputs()
            self.assertNotIn('1234', output.read_text())
            self.assertIn('resource_group=lab\n', output.read_text())
            self.assertIn('vm_name=vm\n', output.read_text())

    def exercise_host(self, fail_rollout=False, schema_changed=False):
        """Orquestación real del host con Docker sustituido por respuestas controladas."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'data'
            root.mkdir()
            previous = root / 'releases' / 'previous'
            previous.mkdir(parents=True)
            incoming = Path(directory) / 'incoming'
            incoming.mkdir()
            sha, nonce = 'a' * 40, 'b' * 32
            for release, version in [(previous, 'c' * 40), (incoming, sha)]:
                for filename in cd.FILES:
                    target = release / filename
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text('fixture')
                (release / 'private').mkdir()
                (release / 'private/cloud.env').write_text('API_DB_PASSWORD=unchanged\n')
                (release / 'private/registry-token').write_text('fake-registry-token')
                (release / 'compose.images.json').write_text('{}')
                (release / 'release.json').write_text(json.dumps({
                    'sha': version, 'nonce': nonce, 'registry_user': 'user'}))
            (root / 'current').symlink_to(previous)
            migrated = False
            failed = False
            operations = []

            def fake_command(args, **kwargs):
                nonlocal migrated, failed
                operations.append(args)
                if args[:2] == ['docker', 'inspect']:
                    return '\n'.join(json.dumps({'Running': True, 'StartedAt': 'fixed',
                        'Health': {'Status': 'healthy'}}) for _ in cd.RUNTIME)
                if 'exec' in args:
                    if 'to_regclass' in args[-1]:
                        return 't\n'
                    return 'new\n' if schema_changed and migrated else 'old\n'
                if 'run' in args and any(item.endswith('-migrate') for item in args):
                    migrated = True
                if 'ps' in args:
                    return '\n'.join('id' + str(index) for index in range(len(cd.RUNTIME)))
                if fail_rollout and '--force-recreate' in args and not failed:
                    failed = True
                    raise cd.DeploymentError('Fallo simulado de gateway.')
                return ''

            original_stat = os.stat

            def fake_stat(path, *args, **kwargs):
                result = original_stat(path, *args, **kwargs)
                if Path(path) == root.parent:
                    values = list(result)
                    values[2] += 1
                    return os.stat_result(values)
                return result

            with patch.object(cd, 'ROOT', root), patch.object(cd, 'command', side_effect=fake_command):
                with patch('os.geteuid', return_value=0), patch('os.stat', side_effect=fake_stat):
                    with patch('subprocess.run', return_value=SimpleNamespace(returncode=0)), patch('time.sleep'):
                        with contextlib.redirect_stdout(io.StringIO()):
                            status = cd.host(incoming, sha, nonce)
            release = root / 'releases' / (sha + '-' + nonce)
            result = json.loads((release / 'result.json').read_text())
            self.assertFalse((release / 'private/registry-token').exists())
            self.assertFalse(any('down' in args for args in operations))
            if status == 0:
                self.assertEqual((root / 'current').resolve(), release)
            else:
                self.assertEqual((root / 'current').resolve(), previous)
            return result, operations

    def test_host_records_success_only_after_healthy_runtime(self):
        result, _ = self.exercise_host()
        self.assertEqual(result['status'], 'success')
        self.assertEqual(result['phase'], 'complete')

    def test_host_restores_previous_version_after_failure_without_schema_changes(self):
        result, _ = self.exercise_host(fail_rollout=True)
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['rollback'], 'completed')

    def test_host_never_rolls_back_old_images_across_changed_migrations(self):
        result, operations = self.exercise_host(fail_rollout=True, schema_changed=True)
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['rollback'], 'manual_schema_review')
        self.assertTrue(any('stop' in args for args in operations))


if __name__ == '__main__':
    unittest.main()
