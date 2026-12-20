"""Read-only chart snapshots from the selected EHR, with explicit unavailable components.

Only an authenticated staff route may expose these snapshots. This module never dereferences a
clinical attachment, medication URL, or resource-provided link. Search results are filtered by
exact patient reference even when a vendor ignores its search parameter. Narrative HTML and
embedded binary data are omitted, and bounded projections are marked incomplete when truncated.
"""

import json
import re
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from typing import Protocol
from urllib.parse import urlsplit

from app.db.database import connect
from app.ehr.fhir.adapter import FhirEhr
from app.ehr.port import EhrError, EhrNotFound, EhrPort
from app.ehr.sqlite import SqliteEhr

RESOURCE_TYPES = ("MedicationRequest", "MedicationStatement", "AllergyIntolerance", "Condition", "Observation",
                  "DiagnosticReport", "DocumentReference")
RESOURCE_ID = re.compile(r"[A-Za-z0-9.-]{1,64}\Z")
MAX_RECORDS_PER_TYPE = 50
MAX_PROJECTED_BYTES = 40_000
MAX_SNAPSHOT_BYTES = 600_000
# Preserve clinical facts and citations, not arbitrary narrative instructions, binary attachments,
# or credentials a custom vendor extension might have embedded in a resource.
FIELDS = frozenset({
    "resourceType", "id", "meta", "status", "clinicalStatus", "verificationStatus", "category", "code",
    "subject", "patient", "medicationCodeableConcept", "medicationReference", "effectiveDateTime", "effectivePeriod",
    "issued", "authoredOn", "dateAsserted", "recordedDate", "date", "dosageInstruction", "dosage", "valueQuantity",
    "valueString", "valueBoolean", "valueInteger", "valueCodeableConcept", "valueRange", "valueRatio", "dataAbsentReason",
    "interpretation", "referenceRange", "component", "encounter", "performer", "requester", "asserter",
    "onsetDateTime", "onsetPeriod", "abatementDateTime", "note", "reaction", "criticality", "type", "docStatus",
    "description", "severity", "stage", "evidence", "method", "specimen", "device", "content", "context", "result", "conclusion", "conclusionCode", "bodySite", "reasonCode",
    "reasonReference", "intent", "statusReason", "doNotPerform", "reportedBoolean", "reportedReference",
    "dispenseRequest", "substitution", "informationSource", "derivedFrom",
})


class ChartReader(Protocol):
    def read(self, patient_id: str, *, resource_types: tuple[str, ...] = RESOURCE_TYPES) -> dict: ...


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _snapshot(patient_id: str, source: str, resources: list[dict], unavailable) -> dict:
    return {"patient_id": patient_id, "source": source, "fetched_at": _now(), "resources": resources,
            "unavailable": [kind for kind in RESOURCE_TYPES if kind in unavailable]}


def _patient_reference(resource: dict, patient_id: str, base: str | None = None) -> bool:
    field = "patient" if resource.get("resourceType") == "AllergyIntolerance" else "subject"
    reference = resource.get(field, {})
    if not isinstance(reference, dict) or not isinstance(reference.get("reference"), str):
        return False
    value = reference["reference"]
    target = f"Patient/{patient_id}"
    if value == target:
        return True
    if base:
        try:
            url, endpoint = urlsplit(value), urlsplit(base)
        except ValueError:
            return False
        if (url.scheme, url.netloc) != (endpoint.scheme, endpoint.netloc) or url.query or url.fragment:
            return False
        return url.path == endpoint.path.rstrip("/") + "/" + target
    return False


_LINK_WITH_QUERY = re.compile(r"(?i)https?://[^\s]*[?#]")


def _bounded(value, changed: list[bool], depth: int = 0):
    if depth > 8:
        changed[0] = True
        return None
    if isinstance(value, str):
        if _LINK_WITH_QUERY.match(value):  # signed or tokenized links are never shown or forwarded
            return None
        if len(value) > 4000:
            changed[0] = True
        return value[:4000]
    if isinstance(value, list):
        if len(value) > 50:
            changed[0] = True
        return [_bounded(item, changed, depth + 1) for item in value[:50]]
    if isinstance(value, dict):
        if len(value) > 60:
            changed[0] = True
        return {key: _bounded(item, changed, depth + 1) for key, item in list(value.items())[:60]
                if isinstance(key, str) and key not in ("div", "data", "url", "extension", "modifierExtension")}
    return value if value is None or isinstance(value, (int, float, bool)) else None


def _unsupported_modifier(value) -> bool:
    if isinstance(value, dict):
        return bool(value.get("modifierExtension") or value.get("implicitRules")) or any(_unsupported_modifier(v) for v in value.values())
    if isinstance(value, list):
        return any(_unsupported_modifier(v) for v in value)
    return False


def _record(resource: dict) -> tuple[dict | None, bool]:
    # A modifier can negate the apparent meaning. Never silently drop one and show the fact as valid.
    if _unsupported_modifier(resource):
        return None, True
    kind, rid = resource.get("resourceType"), resource.get("id")
    if kind not in RESOURCE_TYPES or not isinstance(rid, str) or not RESOURCE_ID.fullmatch(rid) or rid in (".", ".."):
        return None, True
    changed = [False]
    data = _bounded({k: v for k, v in resource.items() if k in FIELDS}, changed)
    try:
        size = len(json.dumps(data, allow_nan=False).encode())
    except (TypeError, ValueError):
        return None, True
    if size > MAX_PROJECTED_BYTES:
        return None, True
    meta = resource.get("meta") if isinstance(resource.get("meta"), dict) else {}
    version = meta.get("versionId")
    if not isinstance(version, str) or len(version) > 128:
        version = None
    stamp = next((resource[k] for k in ("recordedDate", "authoredOn", "issued", "effectiveDateTime", "dateAsserted", "date")
                  if isinstance(resource.get(k), str)), meta.get("lastUpdated"))
    if not isinstance(stamp, str) or len(stamp) > 100:
        stamp = None
    return {"type": kind, "id": rid, "version": version, "recorded_at": stamp,
            "reference": f"{kind}/{rid}", "data": data, "truncated": changed[0]}, changed[0]


def _verify_patient(ehr: EhrPort, patient_id: str) -> None:
    if not isinstance(patient_id, str) or not patient_id or len(patient_id) > 200:
        raise EhrError("A valid patient record reference is required.")
    if ehr.patient(patient_id) is None:
        raise EhrNotFound("The requested patient record is unavailable.")


class FhirChartReader:
    def __init__(self, ehr: FhirEhr):
        self.ehr = ehr

    def read(self, patient_id: str, *, resource_types: tuple[str, ...] = RESOURCE_TYPES) -> dict:
        _verify_patient(self.ehr, patient_id)
        resources, unavailable, used = [], set(), 0
        for kind in resource_types:
            try:
                found, _ = self.ehr.client.search(kind, [("patient", f"Patient/{patient_id}"), ("_count", "50")], post=True)
            except EhrError:
                unavailable.add(kind)
                continue
            if len(found) > MAX_RECORDS_PER_TYPE:
                unavailable.add(kind)
            seen = set()
            for resource in found[:MAX_RECORDS_PER_TYPE]:
                if not isinstance(resource, dict) or resource.get("resourceType") != kind \
                        or not _patient_reference(resource, patient_id, self.ehr.client.base):
                    unavailable.add(kind)
                    continue
                record, truncated = _record(resource)
                if record is None:
                    unavailable.add(kind)
                    continue
                if record["id"] in seen:
                    continue
                seen.add(record["id"])
                used += len(json.dumps(record).encode())
                if used > MAX_SNAPSHOT_BYTES:
                    unavailable.add(kind)
                    continue
                resources.append(record)
                if truncated:
                    unavailable.add(kind)
        return _snapshot(patient_id, "fhir", resources, unavailable)


class SqliteChartReader:
    """Optional explicit synthetic records; the existing mock schedule is not a clinical chart.

    A fixture/import can create `clinical_resources` with patient_id, resource_type, resource_id,
    and resource_json columns. An optional `clinical_resource_coverage` table with patient_id and
    resource_type declares components known to be available (including known-empty components).
    Without coverage metadata, stored rows are shown but absence never means no clinical history.
    """

    def __init__(self, ehr: SqliteEhr):
        self.ehr = ehr

    def read(self, patient_id: str, *, resource_types: tuple[str, ...] = RESOURCE_TYPES) -> dict:
        _verify_patient(self.ehr, patient_id)
        resources, available, used = [], set(), 0
        with self.ehr._db() as conn:
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "clinical_resources" not in tables:
                return _snapshot(patient_id, "sqlite-synthetic", [], set(resource_types))
            if "clinical_resource_coverage" in tables:
                available = {r[0] for r in conn.execute(
                    "SELECT resource_type FROM clinical_resource_coverage WHERE patient_id = ?", (patient_id,))
                    if r[0] in RESOURCE_TYPES}
            try:
                placeholders = ','.join('?' for _ in resource_types)
                rows = conn.execute(
                    "SELECT resource_type, resource_id, resource_json FROM clinical_resources WHERE patient_id = ? "
                    f"AND resource_type IN ({placeholders}) ORDER BY resource_type, resource_id LIMIT 351",
                    (patient_id, *resource_types)).fetchall()
            except sqlite3.Error:
                raise EhrError("The synthetic clinical store is not compatible with the chart reader.") from None
        unavailable = set(resource_types) - available
        counts = {}
        for row in rows:
            kind = row["resource_type"]
            if kind not in RESOURCE_TYPES:
                continue
            counts[kind] = counts.get(kind, 0) + 1
            if counts[kind] > MAX_RECORDS_PER_TYPE:
                unavailable.add(kind)
                continue
            try:
                resource = json.loads(row["resource_json"])
            except (TypeError, ValueError):
                unavailable.add(kind)
                continue
            if not isinstance(resource, dict) or resource.get("resourceType") != kind \
                    or resource.get("id") != row["resource_id"] or not _patient_reference(resource, patient_id):
                unavailable.add(kind)
                continue
            record, truncated = _record(resource)
            if record is None:
                unavailable.add(kind)
                continue
            used += len(json.dumps(record).encode())
            if used > MAX_SNAPSHOT_BYTES:
                unavailable.add(kind)
                continue
            resources.append(record)
            if truncated:
                unavailable.add(kind)
        if len(rows) > 350:
            unavailable.update(resource_types)
        return _snapshot(patient_id, "sqlite-synthetic", resources, unavailable)


class UnavailableChartReader:
    def __init__(self, ehr: EhrPort):
        self.ehr = ehr

    def read(self, patient_id: str, *, resource_types: tuple[str, ...] = RESOURCE_TYPES) -> dict:
        _verify_patient(self.ehr, patient_id)
        return _snapshot(patient_id, "unavailable", [], set(resource_types))


def reader_from_ehr(ehr: EhrPort) -> ChartReader:
    if isinstance(ehr, FhirEhr):
        return FhirChartReader(ehr)
    if isinstance(ehr, SqliteEhr):
        return SqliteChartReader(ehr)
    return UnavailableChartReader(ehr)


def initialize_synthetic_chart(path) -> None:
    """Create an empty synthetic fixture store, never real or invented clinical records."""
    with closing(connect(path)) as conn, conn:
        conn.execute("CREATE TABLE IF NOT EXISTS clinical_resources (patient_id TEXT NOT NULL, resource_type TEXT NOT NULL, "
                     "resource_id TEXT NOT NULL, resource_json TEXT NOT NULL, PRIMARY KEY(patient_id, resource_type, resource_id))")
        conn.execute("CREATE TABLE IF NOT EXISTS clinical_resource_coverage (patient_id TEXT NOT NULL, resource_type TEXT NOT NULL, "
                     "PRIMARY KEY(patient_id, resource_type))")
