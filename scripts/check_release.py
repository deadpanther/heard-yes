#!/usr/bin/env python3
"""Check the files Git would publish. Never print file contents or credentials."""

import argparse
import re
import subprocess
from pathlib import Path

REQUIRED = ("LICENSE", "README.md", "SECURITY.md", "CONTRIBUTING.md", "docs/deployment.md")
PRIVATE_SUFFIXES = {".pem", ".key", ".p12", ".pfx", ".env", ".db", ".sqlite", ".sqlite3", ".log",
                    ".wav", ".mp3", ".ogg", ".webm", ".m4a", ".flac", ".mp4"}
PRIVATE_DIRS = {".venv", "node_modules", ".next", "__pycache__", "secrets", "recordings", "backups"}


def release_files(root: Path) -> list[str]:
    result = subprocess.check_output(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"], cwd=root)
    return sorted(set(result.decode().strip("\0").split("\0")) - {""})


def check(root: Path) -> list[str]:
    files = release_files(root)
    issues = [f"Missing release document: {p}" for p in REQUIRED if p not in files]
    for name in files:
        path = Path(name)
        local = root / path
        private = (path.suffix.lower() in PRIVATE_SUFFIXES or bool(PRIVATE_DIRS.intersection(path.parts))
                   or bool(re.search(r"\.(?:db|sqlite3?)-(?:wal|shm|journal)$", path.name))
                   or name.startswith(("backend/data/", "backend/evals/runs/", "dist/"))
                   or (path.name.startswith(".env") and not path.name.endswith(".example")))
        if private:
            issues.append(f"Private or generated file included in release: {name}")
        if local.is_symlink():
            issues.append(f"Symlink requires review before publication: {name}")
            continue
        if not local.is_file():
            issues.append(f"Tracked file missing from working tree: {name}")
            continue
        data = local.read_bytes()
        if len(data) > 2_000_000:
            issues.append(f"Large file requires review before publication: {name}")
        if re.search(rb"(?m)^-----BEGIN (?:RSA |EC |OPENSSH |ENCRYPTED )?PRIVATE KEY-----", data):
            issues.append(f"Private key material included in release: {name}")
        if re.search(rb"/(?:Users|home)/[a-zA-Z0-9_.-]+/", data):
            issues.append(f"Personal filesystem path included in release: {name}")
    return issues


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    root = parser.parse_args().root.resolve()
    issues = check(root)
    for issue in issues:
        print(issue)
    if issues:
        return 1
    print(f"Release file checks passed ({len(release_files(root))} files). Run Gitleaks separately for secrets.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
