import contextlib
import importlib.util
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('pilot_container', Path(__file__).parents[1] / 'check_pilot_container.py')
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)


def completed(code=0, stdout='', stderr=''):
    return subprocess.CompletedProcess([], code, stdout, stderr)


class PilotContainerChecks(unittest.TestCase):
    def exercise(self, result, args=(), cleanup=None):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(check.subprocess, 'run', side_effect=[result, cleanup or completed()]) as run:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = check.main(list(args))
            command = run.call_args_list[0].args[0]
            name = command[command.index('--name') + 1]
            self.assertTrue(name.startswith('pilot-container-check-'))
            self.assertEqual(run.call_args_list[1].args[0], ['docker', 'rm', '-f', '-v', name])
        return code, out.getvalue(), err.getvalue()

    def test_timeout_removes_only_the_owned_container(self):
        code, out, _ = self.exercise(subprocess.TimeoutExpired('docker run', 1), ['--timeout', '1'])
        self.assertEqual(code, 1)
        self.assertIn('timed out', out)

    def test_failure_shows_gate_report_without_raw_stderr(self):
        report = {'report': 'pilot-rehearsal', 'synthetic_only': True, 'result': 'fail',
                  'gates': [{'name': 'booking', 'status': 'failed', 'reason': 'Expected booking absent.'}]}
        code, out, err = self.exercise(completed(1, json.dumps(report), 'raw-stderr-sentinel'))
        self.assertEqual(code, 1)
        self.assertIn('Expected booking absent.', out)
        self.assertNotIn('raw-stderr-sentinel', out + err)

    def test_stderr_debug_is_explicit(self):
        code, out, err = self.exercise(completed(1, 'not JSON', 'synthetic-traceback'), ['--show-container-stderr'])
        self.assertEqual(code, 1)
        self.assertIn('synthetic-traceback', err)
        self.assertNotIn('not JSON', out)

    def test_success_and_missing_already_removed_container(self):
        report = {'result': 'pass', 'synthetic_only': True, 'gates': [{'status': 'passed'}] * 11,
                  'launcher': {'dedicated_process': True, 'inherited_environment': False,
                               'work_directory_removed': True}}
        code, out, _ = self.exercise(completed(stdout=json.dumps(report)),
            cleanup=completed(1, stderr='Error response from daemon: No such container: already-removed'))
        self.assertEqual(code, 0)
        self.assertIn('passed all 11 gates', out)

    def test_cleanup_failure_cannot_report_success(self):
        report = {'result': 'pass', 'synthetic_only': True, 'gates': [{'status': 'passed'}] * 11,
                  'launcher': {'dedicated_process': True, 'inherited_environment': False,
                               'work_directory_removed': True}}
        code, out, _ = self.exercise(completed(stdout=json.dumps(report)), cleanup=completed(1, stderr='daemon unavailable'))
        self.assertEqual(code, 1)
        self.assertIn('cleanup', out)

    def test_owner_suite_requires_its_seven_gates(self):
        report = {'result': 'pass', 'synthetic_only': True, 'gates': [{'status': 'passed'}] * 7,
                  'launcher': {'dedicated_process': True, 'inherited_environment': False,
                               'work_directory_removed': True}}
        code, out, _ = self.exercise(completed(stdout=json.dumps(report)), ['--suite', 'owner'])
        self.assertEqual(code, 0)
        self.assertIn('owner rehearsal passed all 7 gates', out)
        report['gates'] = [{'status': 'passed'}] * 11
        code, _, _ = self.exercise(completed(stdout=json.dumps(report)), ['--suite', 'owner'])
        self.assertEqual(code, 1)

    def test_report_preserves_complete_validated_evidence_and_ignores_incomplete_results(self):
        report = {'result': 'pass', 'synthetic_only': True,
                  'gates': [{'name': 'gate ' + str(n), 'status': 'passed'} for n in range(7)],
                  'launcher': {'dedicated_process': True, 'inherited_environment': False,
                               'work_directory_removed': True}}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'report.json'
            args = ['--suite', 'owner', '--report', str(path)]
            code, _, _ = self.exercise(completed(stdout=json.dumps(report)), args)
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(path.read_text()), report)
            saved = path.read_text()
            report['gates'].pop()
            code, _, _ = self.exercise(completed(stdout=json.dumps(report)), args)
            self.assertEqual(code, 1)
            self.assertEqual(path.read_text(), saved)

    def test_unwritable_report_cannot_report_success(self):
        report = {'result': 'pass', 'synthetic_only': True, 'gates': [{'status': 'passed'}] * 7,
                  'launcher': {'dedicated_process': True, 'inherited_environment': False,
                               'work_directory_removed': True}}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'missing' / 'report.json'
            code, out, _ = self.exercise(completed(stdout=json.dumps(report)),
                                        ['--suite', 'owner', '--report', str(path)])
            self.assertEqual(code, 1)
            self.assertIn('Could not save', out)
