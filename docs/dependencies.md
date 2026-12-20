# Dependency maintenance

Python dependencies use `backend/uv.lock`. Frontend dependencies use `frontend/package-lock.json`. Build with `uv sync --locked` and `npm ci` so installs use the reviewed versions.

The frontend temporarily overrides `@typescript-eslint/typescript-estree`'s `minimatch` dependency to version 11.0.1 or newer. This fixes [GHSA-g3hv-75wg-m249](https://github.com/advisories/GHSA-g3hv-75wg-m249) while keeping the Next.js and ESLint configuration versions aligned. Remove the override after the upstream dependency range includes the fix. Run the frontend lint, tests, and build after changing it.

GitHub Actions and the release scanner are pinned to immutable revisions. The application base images, uv image, and production gateway image are pinned by digest. Dependabot proposes updates to actions, packages, and container base images. Review the update and its checks before merging.

Provider SDKs and hosted services have their own licenses, accounts, usage limits, and terms. MIT licensing of this repository does not grant rights to those services. Do not include third-party source or assets without checking redistribution rights.

Postgres support adds Psycopg and its binary distribution. [Psycopg's upstream license is LGPLv3](https://github.com/psycopg/psycopg/blob/master/LICENSE.txt). Keep the installed package license files and bundled-library notices when distributing built images. The source archive contains our driver adapter and dependency lock, not a vendored copy of Psycopg. Its terms are separate from this repository's MIT license.

Run `python3 scripts/audit_python.py` from the repository root to export and audit locked Python runtime dependencies. The script rejects empty reports or reports missing any direct runtime dependency. `pip-audit --local` inside a temporary tool environment can inspect the wrong environment.
