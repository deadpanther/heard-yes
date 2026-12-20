#!/usr/bin/env python3
"""Audit locked runtime requirements and reject an empty or incomplete scan."""

import json
import re
import subprocess
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def dependency_name(requirement: str) -> str:
    if not (match := re.match(r"[A-Za-z0-9][A-Za-z0-9._-]*", requirement)):
        raise ValueError("A runtime requirement has no auditable package name.")
    return re.sub(r"[-_.]+", "-", match.group()).lower()


def expected_dependencies(backend: Path) -> set[str]:
    """Audit index dependencies of local packages too; never silently exclude their dependencies."""
    root, seen = backend.resolve(), set()

    def walk(directory: Path) -> set[str]:
        directory = directory.resolve()
        if not directory.is_relative_to(root):
            raise ValueError("Local runtime packages must be inside the backend source tree.")
        if directory in seen:
            return set()
        seen.add(directory)
        data = tomllib.loads((directory / "pyproject.toml").read_text())
        project = data["project"]
        if "dependencies" in project.get("dynamic", []):
            raise ValueError("Dynamic local runtime dependencies need an explicit audit contract.")
        sources = {dependency_name(name): source for name, source in
                   data.get("tool", {}).get("uv", {}).get("sources", {}).items()}
        expected = set()
        for requirement in project.get("dependencies", []):
            name = dependency_name(requirement)
            source = sources.get(name, {})
            if isinstance(source, dict) and "path" in source:
                local = (directory / source["path"]).resolve()
                if not local.is_relative_to(root):
                    raise ValueError("Local runtime packages must be inside the backend source tree.")
                metadata = tomllib.loads((local / "pyproject.toml").read_text())["project"]
                if dependency_name(metadata["name"]) != name:
                    raise ValueError("A local runtime package name does not match its dependency.")
                expected.update(walk(local))
            else:
                expected.add(name)
        return expected

    return walk(root)


def coverage(report: dict, expected: set[str]) -> None:
    names = {dependency_name(d["name"]) for d in report.get("dependencies", [])}
    if not names or not expected <= names:
        raise ValueError("The audit did not cover all direct runtime dependencies. Do not report this scan as clean.")


def main() -> int:
    backend = ROOT / "backend"
    expected = expected_dependencies(backend)
    with tempfile.TemporaryDirectory(prefix="voice-audit-") as temp:
        requirements, report_path = Path(temp) / "requirements.txt", Path(temp) / "audit.json"
        subprocess.run(["uv", "export", "--locked", "--no-dev", "--no-hashes", "--format", "requirements-txt",
                        "--no-emit-local", "--output-file", str(requirements)], cwd=backend, check=True, stdout=subprocess.DEVNULL)
        result = subprocess.run(["uv", "run", "--with", "pip-audit", "pip-audit", "--no-deps", "--disable-pip",
                                 "--requirement", str(requirements), "--format", "json", "--output", str(report_path)],
                                cwd=backend, check=False)
        if result.returncode not in (0, 1) or not report_path.exists():
            raise RuntimeError("Dependency audit failed to produce a report.")
        report = json.loads(report_path.read_text())
        coverage(report, expected)
        vulnerable = [d for d in report["dependencies"] if d.get("vulns")]
        print(f"Audited {len(report['dependencies'])} locked runtime requirements; {len(vulnerable)} packages with advisories.")
        for dependency in vulnerable:
            print(dependency["name"], dependency["version"], ", ".join(v["id"] for v in dependency["vulns"]))
        return 1 if vulnerable or result.returncode else 0


if __name__ == "__main__":
    raise SystemExit(main())
