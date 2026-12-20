# Publish a public source release

Run these steps from the repository root after reviewing the changes. The scripts select current working-tree source, not the contents of ignored local directories.

## Check the files

```bash
python3 -m unittest discover -s scripts/tests
python3 scripts/check_docs.py
python3 scripts/check_release.py
gitleaks git --redact=100 --log-opts=--all
```

Install Gitleaks from its official distribution. Keep scanner reports private. Do not paste a leaked credential into an issue while fixing a finding.

`check_release.py` checks tracked files and non-ignored additions. It rejects environment files containing secrets, database files, generated eval runs, recordings, private keys, symlinks, and personal filesystem paths. This file check complements secret scanning; it does not inspect the meaning of arbitrary transcripts or detect every kind of credential.

## Build a source archive

```bash
python3 scripts/export_source.py
mkdir -p /tmp/open-front-desk-review
tar -xzf dist/open-front-desk-source.tar.gz -C /tmp/open-front-desk-review
gitleaks dir /tmp/open-front-desk-review/open-front-desk --redact=100
```

The archive contains the license, application, lockfiles, tests, contributor documents, and deployment files. It excludes Git history and ignored local files. Use an empty review directory so unrelated files do not affect the scan.

For a local candidate, use a clean committed checkout and a separate output directory:

```sh
python3 scripts/export_source.py --output dist/release-candidate/open-front-desk-source.tar.gz
```

Keep the emitted checksum with the archive. Record the exact source commit, Git tree,
verification-source references and remaining launch gates. Scan the extracted candidate
before sharing it. A locally prepared candidate does not publish a GitHub release or make
failed/unexecuted hosted checks pass. Gzip output is not claimed byte-for-byte reproducible.

## Publish the reviewed revision

Before publication, complete the remaining developer-preview inputs:

- Record fresh-checkout results on the supported platforms. Use the [walkthrough form](contributing/quickstart-feedback.md)
  for the three unfamiliar-developer trials. An automated smoke is separate evidence.
- Review the [code of conduct](../CODE_OF_CONDUCT.md), confirm its reporting address remains
  deliverable and monitored, and review the [maintenance policy](../MAINTAINERS.md).
- Confirm the public name, release description, actual maintainer roles and [release notes](../CHANGELOG.md).
- Review the final source and Actions logs/artifacts for private information and third-party obligations.
  Prepare starter issues only when a reviewer has agreed to handle them.

Review `git diff`, staged removals, new files, and `git status` before committing. Generated eval runs have been removed from Git tracking; their local files remain available and ignored. Existing Git history is still present and must pass the history scan.

Enable private vulnerability reporting under GitHub repository security settings. An administrator
must verify rules and required `backend`, `frontend`, `quickstart`, `release`, `postgres` and
`containers` checks on the plan in use. A billing or runner startup failure is not a passing check.
Set the repository visibility to public only after you have reviewed the release and rotated previously exposed credentials.

The preparation scripts do not change GitHub visibility, push commits, deploy services, or rotate provider credentials. If you distribute the archive, retain `LICENSE`. Downstream users can modify and redistribute the software under that license, including commercial use.
