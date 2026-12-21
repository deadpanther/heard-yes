#!/usr/bin/env python3
"""Build the SDK, the sample plugin and the first-party webhook connectors, install the wheels into a
fresh venv, and prove they import and conform with no access to the private `app` package.

Builds from uv's local cache (--offline). The install tries the cache first and falls back to the
package index for the SDK's own dependencies: `uv sync --locked` downloads wheels without caching
the index pages an offline resolve needs, so a fresh machine or CI runner has none. Creates and
removes its own temporary directory. Publishes nothing.
"""

import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

SDK = Path(__file__).resolve().parent
EXAMPLE = SDK / "examples" / "checklist_preview"
WEBHOOKS = SDK / "plugins" / "webhook_connectors"

CHECK = """
import importlib.util, sys
import voice_connector_sdk, checklist_preview, webhook_connectors
from voice_connector_sdk.testing import RecordingRegistry
import test_checklist_preview as t
t.test_registration_conforms_offline()
t.test_local_preview_handler_returns_a_sandbox_receipt()
registry = RecordingRegistry()
webhook_connectors.register_integrations(registry, environ={})
assert sorted(registry.connectors) == ["slack.webhook", "webhook.signed"]
assert not any(row.configured for row in registry.connectors.values()), "webhook connectors must start unconfigured"
assert importlib.util.find_spec("app") is None, "private application package is importable"
assert not any(m == "app" or m.startswith("app.") for m in sys.modules)
for module in (voice_connector_sdk, checklist_preview, webhook_connectors):
    assert "site-packages" in module.__file__, module.__file__
print("voice-connector-sdk", voice_connector_sdk.__version__, "API", voice_connector_sdk.API_VERSION,
      "imports and conforms without the application")
"""


def run(*args: str, cwd: Path) -> None:
    subprocess.run(args, cwd=cwd, check=True)


def wheel_names(dist: Path) -> dict[str, list[str]]:
    return {wheel.name: zipfile.ZipFile(wheel).namelist() for wheel in dist.glob("*.whl")}


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="connector-sdk-verify-") as temp:
        root = Path(temp)
        dist, venv, work = root / "dist", root / "venv", root / "work"
        work.mkdir()
        run("uv", "build", "--offline", "--out-dir", str(dist), str(SDK), cwd=root)
        run("uv", "build", "--offline", "--wheel", "--out-dir", str(dist), str(EXAMPLE), cwd=root)
        run("uv", "build", "--offline", "--wheel", "--out-dir", str(dist), str(WEBHOOKS), cwd=root)
        wheels = wheel_names(dist)
        sdk_files = next(files for name, files in wheels.items() if name.startswith("voice_connector_sdk-"))
        assert "voice_connector_sdk/py.typed" in sdk_files, "py.typed missing from SDK wheel"
        assert any(f.endswith("licenses/LICENSE") for f in sdk_files), "LICENSE missing from SDK wheel"
        assert not any(f.startswith("app/") for files in wheels.values() for f in files), "wheel ships app/"
        run("uv", "venv", "--offline", "--python", f"{sys.version_info.major}.{sys.version_info.minor}", str(venv), cwd=root)
        python = venv / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
        install = ("uv", "pip", "install", "--python", str(python), "--find-links", str(dist),
                   "voice-connector-sdk", "checklist-preview", "webhook-connectors")
        if subprocess.run((*install, "--offline"), cwd=root, capture_output=True).returncode:
            print("Dependencies are not in the local cache; resolving them from the package index.")
            run(*install, cwd=root)
        # The example's test module is copied beside nothing else; -I keeps cwd and PYTHONPATH off sys.path.
        (work / "test_checklist_preview.py").write_bytes((EXAMPLE / "test_checklist_preview.py").read_bytes())
        run(str(python), "-I", "-c", f"import sys; sys.path.append({str(work)!r})\n{CHECK}", cwd=root)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
