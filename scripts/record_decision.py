#!/usr/bin/env python3
"""Append a reviewable implementation decision without multiline or spreadsheet-formula cells."""
import argparse
import csv
from datetime import UTC, datetime
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('log', type=Path)
    for field in ('phase', 'decision', 'why', 'evidence', 'result'):
        parser.add_argument(field)
    args = parser.parse_args()
    fields = [args.phase, args.decision, args.why, args.evidence, args.result]
    cells = [' '.join(str(value).split()) for value in fields]
    cells = ["'" + cell if cell.startswith(('=', '+', '-', '@')) else cell for cell in cells]
    args.log.parent.mkdir(parents=True, exist_ok=True)
    exists = args.log.exists()
    with args.log.open('a', newline='') as output:
        writer = csv.writer(output, delimiter='\t', lineterminator='\n')
        if not exists:
            writer.writerow(['ts', 'phase', 'decision', 'why', 'evidence', 'result'])
        writer.writerow([datetime.now(UTC).isoformat(timespec='seconds'), *cells])


if __name__ == '__main__':
    main()
