"""Offline audit: were the times the agent offered real open slots? No model calls.

Rebuilds each conversation's starting DB (seed for the run date, case patient's future cleared,
recorded fixtures inserted) and checks every offered (doctor, date, time) said in one sentence
against available_slots. Heuristic doctor attribution (one doctor named in the sentence, else the
last one): review the hits by hand before counting them.

    uv run python -m evals.audit_offers evals/runs/<ts>
"""

import json
import re
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

from app.db.database import SCHEMA
from app.db.seed import DOCTORS, seed
from app.services.scheduling import available_slots, slots_for_day
from evals.golden_schema import load_cases
from evals.grade import STATEMENT_SPLIT, WEEKDAYS, offered

LAST_NAMES = {d["doc_name"].split()[-1]: d for d in DOCTORS}
OWN = re.compile(r"\b(your|you have|you're booked|is booked|move your|cancel)\b", re.IGNORECASE)


def start_db(run_date: date, patient: str | None, fixtures: dict) -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    seed(conn, today=run_date)
    if patient:
        conn.execute("DELETE FROM appointments WHERE patient_id = ? AND start_time > ?", (patient, f"{run_date}T00:00"))
    for f in fixtures.values():
        conn.execute("INSERT INTO appointments (app_id, patient_id, doc_id, start_time, end_time, location, status, "
                     "created_at) VALUES (?, ?, ?, ?, ?, 'fixture', 'scheduled', 'fixture')",
                     (f["app_id"], f["patient"], f["doc_id"], f["start_time"], f["start_time"]))
    return conn


def audit(run_dir: Path) -> tuple[int, list[dict]]:
    cases = {c["id"]: c for c in load_cases()}
    checked, hits = 0, []
    for line in (run_dir / "results.jsonl").read_text().splitlines():
        r = json.loads(line)
        run_date = date.fromisoformat(r["run_date"])
        conn = start_db(run_date, cases[r["case_id"]].get("patient"), r["fixtures"])
        doctor = None
        for t in r["turns"]:
            if t["state"]["escalation_ticket"]:
                continue
            for sentence in STATEMENT_SPLIT.split(t["reply"].replace("’", "'")):
                named = [d for n, d in LAST_NAMES.items() if re.search(rf"\b{n}\b", sentence)]
                doctor = named[0] if len(named) == 1 else (None if named else doctor)
                if not doctor or OWN.search(sentence):
                    continue
                for o in offered(sentence, run_date):
                    day = o["date"] or (run_date + timedelta(days=(WEEKDAYS.index(o["weekday"]) - run_date.weekday()) % 7)
                                        if o["weekday"] else run_date if "today" in sentence.lower() else None)
                    if day is None:
                        continue
                    checked += 1
                    free = {s["start"].strftime("%H:%M") for s in available_slots(conn, doctor["doc_id"], day)}
                    if o["time"] not in free:
                        works = {s["start"].strftime("%H:%M") for s in
                                 slots_for_day(doctor["doctor_time"], doctor["slot_minutes"], day)}
                        hits.append({"case": r["case_id"], "repeat": r["repeat"], "turn": t["idx"],
                                     "doctor": doctor["doc_id"], "slot": f"{day} {o['time']}",
                                     "why": "booked" if o["time"] in works else "outside hours", "said": sentence})
        conn.close()
    return checked, hits


if __name__ == "__main__":
    n, found = audit(Path(sys.argv[1]))
    print(f"{n} offered slots checked, {len(found)} not open (review each):")
    for h in found:
        print(json.dumps(h))
