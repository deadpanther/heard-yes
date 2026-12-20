import importlib.util
import tempfile
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("audit_python", Path(__file__).parents[1] / "audit_python.py")
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)


class AuditCoverage(unittest.TestCase):
    def test_local_package_dependencies_must_be_audited(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'plugin').mkdir()
            (root / 'pyproject.toml').write_text('[project]\nname="host"\n'
                'dependencies=["local-plugin>=1", "openai"]\n'
                '[tool.uv.sources]\nlocal-plugin={path="plugin"}\n')
            (root / 'plugin/pyproject.toml').write_text('[project]\nname="local-plugin"\n'
                'dependencies=["plugin-only-dependency>=1"]\n')
            expected = audit.expected_dependencies(root)
            self.assertEqual(expected, {'openai', 'plugin-only-dependency'})
            with self.assertRaises(ValueError):
                audit.coverage({'dependencies': [{'name': 'openai'}]}, expected)

    def test_local_path_cannot_hide_an_unrelated_package(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'plugin').mkdir()
            (root / 'pyproject.toml').write_text('[project]\nname="host"\n'
                'dependencies=["expected-plugin"]\n[tool.uv.sources]\nexpected-plugin={path="plugin"}\n')
            (root / 'plugin/pyproject.toml').write_text('[project]\nname="different-package"\ndependencies=[]\n')
            with self.assertRaisesRegex(ValueError, 'does not match'):
                audit.expected_dependencies(root)

    def test_empty_clean_report_is_not_accepted(self):
        with self.assertRaisesRegex(ValueError, "Do not report this scan as clean"):
            audit.coverage({"dependencies": []}, {"openai"})

    def test_missing_runtime_sdk_is_not_accepted(self):
        with self.assertRaises(ValueError):
            audit.coverage({"dependencies": [{"name": "unrelated-tool"}]}, {"openai"})

    def test_runtime_dependencies_are_covered(self):
        audit.coverage({"dependencies": [{"name": "openai"}, {"name": "livekit-api"}]}, {"openai", "livekit-api"})
