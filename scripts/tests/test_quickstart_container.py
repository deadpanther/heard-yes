import copy
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).parents[1]
with patch.object(sys, 'path', [str(SCRIPTS), *sys.path]):
    spec = importlib.util.spec_from_file_location('quickstart_container', SCRIPTS / 'check_quickstart_container.py')
    check = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(check)


@unittest.skipUnless(os.name == 'posix', 'Local Linux check uses POSIX signals and Docker sockets')
class LinuxQuickstartCheckTest(unittest.TestCase):
    def test_failed_build_replaces_old_outputs_and_explicitly_selects_engine_builder(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dockerfile = root / 'Dockerfile'
            dockerfile.write_text('FROM scratch\n')
            report = root / 'result.json'
            siblings = [report, report.with_suffix('.txt'), report.with_suffix('.tests.txt'),
                        report.with_suffix('.build.txt')]
            for path in siblings:
                path.write_text('{"result":"pass","source_commit":"old"}')
            builds = []

            def run(command, **_kwargs):
                if command[:2] == ['git', 'init']:
                    (Path(command[-1]) / '.git').mkdir(parents=True)
                if command[:2] == ['docker', 'build']:
                    builds.append(command)
                    return subprocess.CompletedProcess(command, 1, '', 'synthetic build failure')
                return subprocess.CompletedProcess(command, 0, '', '')

            with (patch.object(check, 'ROOT', root), patch.object(check, 'DOCKERFILE', dockerfile),
                  patch.object(check, 'local_docker_environment', return_value={}),
                  patch.object(check.subprocess, 'check_output', side_effect=['a' * 40, 'b' * 40]),
                  patch.object(check.subprocess, 'run', side_effect=run)):
                self.assertEqual(check.verify('HEAD', 'linux/amd64', report, 1), 1)
            self.assertFalse(report.exists())
            self.assertFalse(report.with_suffix('.txt').exists())
            self.assertFalse(report.with_suffix('.tests.txt').exists())
            self.assertIn('synthetic build failure', report.with_suffix('.build.txt').read_text())
            self.assertEqual(builds[0][builds[0].index('--builder') + 1], 'default')

    def test_preflight_failure_cannot_leave_a_previous_pass_report(self):
        with tempfile.TemporaryDirectory() as directory:
            report = Path(directory) / 'result.json'
            report.write_text('{"result":"pass"}')
            with (patch.object(check, 'local_docker_environment', side_effect=ValueError('synthetic preflight failure')),
                  self.assertRaises(ValueError)):
                check.verify('HEAD', 'linux/amd64', report, 1)
            self.assertFalse(report.exists())

    def report(self):
        report = {'source_commit': 'a' * 40, 'result': 'pass', 'platform': 'Linux', 'machine': 'x86_64',
                  'unprivileged_execution': True, 'source_tree_before_sha256': 'c' * 64,
                  'source_tree_after_sha256': 'c' * 64, 'changed_source_paths': [], 'added_source_paths': []}
        report.update({name: True for name in ('no_git_metadata_required', 'installed_locked_dependencies',
            'owned_demo_directories_removed', 'demo_ports_closed', 'installer_uv_cache_populated')})
        return {'runner_exit_status': 0, 'script_tests_exit_status': 0,
                'runner_unprivileged': True, 'source_commit': 'a' * 40,
                'source_tree': 'b' * 40, 'verification': report}

    def test_full_unprivileged_linux_evidence_is_accepted(self):
        self.assertTrue(check.valid_result(self.report(), 'a' * 40, 'b' * 40, 'linux/amd64'))

    def test_root_wrong_source_wrong_platform_and_incomplete_cleanup_are_refused(self):
        variants = [('unprivileged_execution', False), ('source_commit', 'd' * 40),
                    ('platform', 'Darwin'), ('machine', 'aarch64'), ('owned_demo_directories_removed', False),
                    ('source_tree_after_sha256', 'd' * 64)]
        for key, value in variants:
            with self.subTest(field=key):
                payload = copy.deepcopy(self.report())
                payload['verification'][key] = value
                self.assertFalse(check.valid_result(payload, 'a' * 40, 'b' * 40, 'linux/amd64'))

    def test_success_exit_without_a_verifier_report_is_refused(self):
        payload = self.report()
        payload['verification'] = None
        self.assertFalse(check.valid_result(payload, 'a' * 40, 'b' * 40, 'linux/amd64'))

    def test_failed_linux_script_tests_cannot_report_success(self):
        payload = self.report()
        payload['script_tests_exit_status'] = 1
        self.assertFalse(check.valid_result(payload, 'a' * 40, 'b' * 40, 'linux/amd64'))

    def test_timeout_removes_only_the_named_owned_container(self):
        name = 'ofd-quickstart-check-synthetic'
        with (patch.object(check.subprocess, 'run', side_effect=subprocess.TimeoutExpired('docker', 1)),
              patch.object(check, '_remove_owned', return_value=True) as cleanup,
              self.assertRaises(subprocess.TimeoutExpired)):
            check.run_container(name, 'sha256:synthetic', Path('/tmp/synthetic-snapshot'), 'linux/amd64', 1)
        cleanup.assert_called_once_with(name, env=None)

    def test_remote_explicit_context_cannot_hide_behind_a_local_host_variable(self):
        with (patch.dict(os.environ, {'DOCKER_CONTEXT': 'synthetic-remote',
                                      'DOCKER_HOST': 'unix:///tmp/synthetic.sock'}, clear=True),
              patch.object(check.subprocess, 'check_output', side_effect=['synthetic-remote\n', 'ssh://never-contact.invalid\n']),
              self.assertRaisesRegex(ValueError, 'local Unix-socket')):
            check.local_docker_environment()

    def test_effective_unix_endpoint_is_pinned_without_mutating_the_parent_environment(self):
        with (patch.dict(os.environ, {'DOCKER_CONTEXT': 'synthetic-local',
                                      'BUILDX_BUILDER': 'synthetic-remote-builder',
                                      'BUILDKIT_HOST': 'tcp://never-contact.invalid'}, clear=True),
              patch.object(check.subprocess, 'check_output', side_effect=['synthetic-local\n', 'unix:///tmp/synthetic.sock\n'])):
            env = check.local_docker_environment()
            self.assertEqual(env['DOCKER_HOST'], 'unix:///tmp/synthetic.sock')
            self.assertNotIn('DOCKER_CONTEXT', env)
            self.assertNotIn('BUILDX_BUILDER', env)
            self.assertNotIn('BUILDKIT_HOST', env)
            self.assertEqual(os.environ['DOCKER_CONTEXT'], 'synthetic-local')

    def test_failed_container_cleanup_cannot_report_success(self):
        completed = subprocess.CompletedProcess([], 0, json.dumps(self.report()), '')
        with (patch.object(check.subprocess, 'run', return_value=completed),
              patch.object(check, '_remove_owned', return_value=False),
              self.assertRaisesRegex(RuntimeError, 'could not be confirmed removed')):
            check.run_container('ofd-quickstart-check-synthetic', 'sha256:synthetic',
                                Path('/tmp/synthetic-snapshot'), 'linux/amd64', 1)
