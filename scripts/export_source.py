#!/usr/bin/env python3
"""Export reviewed working-tree files without Git history, ignored data, or local credentials."""

import argparse
import hashlib
import tarfile
from pathlib import Path

from check_release import check, release_files


def public_metadata(info: tarfile.TarInfo) -> tarfile.TarInfo:
    info.uid = info.gid = 0
    info.uname = info.gname = ""
    info.mtime = 0
    return info


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("dist/open-front-desk-source.tar.gz"))
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    issues = check(root)
    if issues:
        for issue in issues:
            print(issue)
        return 1
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(args.output, "w:gz") as archive:
        for name in release_files(root):
            archive.add(root / name, arcname=f"open-front-desk/{name}", recursive=False, filter=public_metadata)
    checksum = hashlib.sha256(args.output.read_bytes()).hexdigest()
    args.output.with_name(args.output.name + ".sha256").write_text(f"{checksum}  {args.output.name}\n")
    print(f"Exported {args.output}. Scan this archive's extracted contents with Gitleaks before publication.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
