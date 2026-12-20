import importlib.util
import subprocess
import tempfile
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("check_release", Path(__file__).parents[1] / "check_release.py")
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)


class ReleaseChecks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        for name in release.REQUIRED:
            self.write(name, "public documentation")

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def test_public_source_and_env_examples_pass(self):
        self.write("backend/.env.example", "API_KEY=")
        self.assertEqual(release.check(self.root), [])

    def test_tracked_ignored_secret_and_generated_run_fail(self):
        self.write(".gitignore", ".env\nbackend/evals/runs/\n")
        self.write(".env", "PRIVATE=value")
        self.write("backend/evals/runs/call.jsonl", "transcript")
        subprocess.run(["git", "add", "-f", ".env", "backend/evals/runs/call.jsonl"], cwd=self.root, check=True)
        issues = release.check(self.root)
        self.assertTrue(any(".env" in x for x in issues))
        self.assertTrue(any("call.jsonl" in x for x in issues))
        self.assertFalse(any("PRIVATE=value" in x for x in issues))

    def test_ignored_local_data_is_excluded(self):
        self.write(".gitignore", ".env\nbackend/data/\n")
        self.write(".env", "PRIVATE=value")
        self.write("backend/data/ehr.db", "private")
        self.assertEqual(release.check(self.root), [])

    def test_private_key_in_an_innocent_filename_fails(self):
        self.write("notes.txt", "-----BEGIN " + "PRIVATE KEY-----\nprivate\n")
        self.assertTrue(any("Private key material" in x for x in release.check(self.root)))

    def test_symlinks_cannot_export_local_files(self):
        (self.root / "linked.txt").symlink_to(self.root / "LICENSE")
        self.assertTrue(any("Symlink" in x for x in release.check(self.root)))

    def test_database_sidecars_and_recordings_require_review(self):
        for name in ("ehr.db-wal", "ehr.sqlite3-shm", "caller.webm", "backup.env"):
            self.write(name, "private")
        issues = release.check(self.root)
        self.assertEqual(len([x for x in issues if "Private or generated" in x]), 4)


if __name__ == "__main__":
    unittest.main()
