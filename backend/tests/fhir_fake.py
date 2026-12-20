"""An in-memory FHIR R4 server behind httpx.MockTransport, for offline adapter tests.

Implements only what FhirEhr uses, with R4 semantics: read (ETag), search by GET and POST _search
(Bundle searchset, _include, paging), conditional create (If-None-Exist: 200 on a match), update
with If-Match (412 on a stale version), OperationOutcome errors. Seed resources are shaped like the
R4 and US Core examples and are validated against the official models in the tests.
"""

import json
from datetime import datetime, timedelta
from urllib.parse import parse_qsl, urlsplit

import httpx

from app.ehr.fhir import mapping

BASE = "https://ehr.test/fhir/R4"
ID_SYSTEM = "https://clinic.test/fhir/sid/appointment-id"


def outcome(status: int, code: str, diagnostics: str = "") -> httpx.Response:
    return httpx.Response(status, json={"resourceType": "OperationOutcome", "issue": [
        {"severity": "error", "code": code, "diagnostics": diagnostics}]},
        headers={"Content-Type": "application/fhir+json"})


def _seed(now: datetime) -> list[dict]:
    loc = {"resourceType": "Location", "id": "loc1", "status": "active", "name": "Downtown Medical Center",
           "hoursOfOperation": [{"daysOfWeek": ["mon", "tue", "wed", "thu", "fri"], "openingTime": "08:00:00",
                                 "closingTime": "18:00:00"}]}
    chen = {"resourceType": "Practitioner", "id": "pr1", "active": True,
            "identifier": [{"system": mapping.NPI, "value": "1487650123"}],
            "name": [{"use": "official", "family": "Chen", "given": ["Sarah"], "prefix": ["Dr."]}],
            "qualification": [{"code": {"text": "MD"}}],
            "communication": [{"text": "English"}, {"coding": [{"system": "urn:ietf:bcp:47", "code": "zh",
                                                                 "display": "Mandarin"}]}]}
    novak = {"resourceType": "Practitioner", "id": "pr2", "active": True,
             "name": [{"family": "Novak", "given": ["Emily"]}]}
    roles = [
        {"resourceType": "PractitionerRole", "id": "role1", "active": True,
         "practitioner": {"reference": "Practitioner/pr1"}, "location": [{"reference": "Location/loc1"}],
         "specialty": [{"coding": [{"system": mapping.NUCC, "code": "207RC0000X",
                                    "display": "Cardiovascular Disease Physician"}]}],
         "extension": [{"url": mapping.NEW_PATIENTS, "extension": [{"url": "acceptingPatients", "valueCodeableConcept": {
             "coding": [{"system": "http://hl7.org/fhir/us/davinci-pdex-plan-net/CodeSystem/AcceptingPatientsCS",
                         "code": "newpt"}]}}]}]},
        {"resourceType": "PractitionerRole", "id": "role2", "active": True,
         "practitioner": {"reference": "Practitioner/pr2"}, "location": [{"reference": "Location/loc1"}],
         "specialty": [{"text": "Dermatology"}]},
    ]
    schedule = {"resourceType": "Schedule", "id": "sch1", "active": True,
                "actor": [{"reference": "Practitioner/pr1"}, {"reference": "Location/loc1"}]}
    day = (now + timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0)
    slots = [{"resourceType": "Slot", "id": f"slot{i}", "schedule": {"reference": "Schedule/sch1"}, "status": "free",
              "start": mapping.to_instant(day + timedelta(minutes=30 * i)),
              "end": mapping.to_instant(day + timedelta(minutes=30 * i + 30))} for i in range(6)]
    patients = [
        {"resourceType": "Patient", "id": "pat1", "active": True, "birthDate": "1978-03-14",
         "name": [{"use": "official", "family": "Gonzalez", "given": ["Maria"]}],
         "telecom": [{"system": "phone", "value": "555-0101"}]},
        {"resourceType": "Patient", "id": "pat2", "active": True, "birthDate": "1978-03-14",
         "name": [{"family": "Gonzalez-Ruiz", "given": ["Mariana"]}]},  # a prefix match, not the patient
    ]
    coverage = {"resourceType": "Coverage", "id": "cov1", "status": "active",
                "beneficiary": {"reference": "Patient/pat1"}, "payor": [{"display": "Aetna"}],
                "class": [{"type": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/coverage-class",
                                                "code": "plan"}]}, "value": "AET-PPO", "name": "Aetna"}]}
    past = now - timedelta(days=40)
    visit = {"resourceType": "Appointment", "id": "appt-past", "status": "fulfilled",
             "start": mapping.to_instant(past), "end": mapping.to_instant(past + timedelta(minutes=30)),
             "participant": [{"actor": {"reference": "Patient/pat1"}, "status": "accepted"},
                             {"actor": {"reference": "Practitioner/pr1"}, "status": "accepted"}]}
    return [loc, chen, novak, *roles, schedule, *slots, *patients, coverage, visit]


class FakeFhir:
    def __init__(self, now: datetime, page_size: int = 50, manages_slots: bool = True):
        """manages_slots=False: a generic FHIR store (like HAPI) that keeps Appointments and Slots
        independent; booking neither checks nor marks the Slot."""
        self.manages_slots = manages_slots
        self.store: dict[str, dict[str, dict]] = {}
        self.versions: dict[str, int] = {}
        self.page_size = page_size
        self.requests: list[httpx.Request] = []
        self.pages: dict[str, list[dict]] = {}
        self.fail_next: list[httpx.Response] = []  # canned responses served before normal handling
        self._ids = 0
        for resource in _seed(now):
            self._put(resource)

    # ---- storage ------------------------------------------------------------------------------

    def _put(self, resource: dict) -> dict:
        key = f"{resource['resourceType']}/{resource['id']}"
        self.versions[key] = self.versions.get(key, 0) + 1
        resource = {**resource, "meta": {"versionId": str(self.versions[key])}}
        self.store.setdefault(resource["resourceType"], {})[resource["id"]] = resource
        return resource

    def get(self, ref: str) -> dict | None:
        kind, _, rid = ref.partition("/")
        return self.store.get(kind, {}).get(rid)

    def _json(self, status: int, body: dict, **headers) -> httpx.Response:
        return httpx.Response(status, json=body, headers={"Content-Type": "application/fhir+json", **headers})

    def _etag(self, resource: dict) -> str:
        return f'W/"{resource["meta"]["versionId"]}"'

    # ---- transport ----------------------------------------------------------------------------

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(lambda request: self.handle(request))  # tests may wrap handle

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.fail_next:
            return self.fail_next.pop(0)
        path = request.url.path.removeprefix(urlsplit(BASE).path).strip("/").split("/")
        if path == ["_page"]:
            return self._page(request.url.params["token"])
        if request.method == "POST" and len(path) == 2 and path[1] == "_search":
            assert request.headers["Content-Type"] == "application/x-www-form-urlencoded"
            return self._search(path[0], parse_qsl(request.content.decode()))
        if request.method == "GET" and len(path) == 1:
            return self._search(path[0], list(request.url.params.multi_items()))
        if request.method == "GET" and len(path) == 2:
            resource = self.store.get(path[0], {}).get(path[1])
            if resource is None:
                return outcome(404, "not-found")
            return self._json(200, resource, ETag=self._etag(resource))
        if request.method == "POST" and path == ["Appointment"]:
            return self._create(request)
        if request.method == "PUT" and len(path) == 2:
            return self._update(path[0], path[1], request)
        return outcome(400, "not-supported")

    # ---- search -------------------------------------------------------------------------------

    def _search(self, kind: str, params: list[tuple[str, str]]) -> httpx.Response:
        values: dict[str, list[str]] = {}
        for k, v in params:
            values.setdefault(k, []).append(v)
        matches = [r for r in self.store.get(kind, {}).values() if self._matches(kind, r, values)]
        includes = {}
        for inc in values.get("_include", []):
            _, field = inc.split(":")
            for r in matches:
                refs = r.get(field)
                for ref in refs if isinstance(refs, list) else [refs]:
                    if ref and (target := self.get(ref["reference"])):
                        includes[ref["reference"]] = target
        entries = [{"resource": r, "search": {"mode": "match"}} for r in matches]
        entries += [{"resource": r, "search": {"mode": "include"}} for r in includes.values()]
        return self._bundle(entries)

    def _bundle(self, entries: list[dict]) -> httpx.Response:
        page, rest = entries[:self.page_size], entries[self.page_size:]
        bundle = {"resourceType": "Bundle", "type": "searchset", "entry": page, "link": []}
        if rest:
            token = f"p{len(self.pages)}"
            self.pages[token] = rest
            bundle["link"].append({"relation": "next", "url": f"{BASE}/_page?token={token}"})
        return self._json(200, bundle)

    def _page(self, token: str) -> httpx.Response:
        return self._bundle(self.pages.pop(token))

    def _matches(self, kind: str, r: dict, q: dict[str, list[str]]) -> bool:
        actors = [p.get("actor", {}).get("reference") for p in r.get("participant", [])]
        checks = {
            "active": lambda v: str(r.get("active", True)).lower() == v,
            "status": lambda v: r.get("status") in v.split(","),
            "family": lambda v: any(n.get("family", "").lower().startswith(v.lower()) for n in r.get("name", [])),
            "given": lambda v: any(g.lower().startswith(v.lower()) for n in r.get("name", []) for g in n.get("given", [])),
            "birthdate": lambda v: r.get("birthDate") == v,
            "beneficiary": lambda v: r.get("beneficiary", {}).get("reference") == v,
            "patient": lambda v: v in actors,
            "practitioner": lambda v: v in actors,
            "identifier": lambda v: any(f"{i.get('system')}|{i.get('value')}" == v for i in r.get("identifier", [])),
            "schedule.actor": lambda v: any(a["reference"] == v for a in self.get(r["schedule"]["reference"])["actor"]),
            "start": lambda v: self._compare(r.get("start"), v),
            "date": lambda v: self._compare(r.get("start"), v),
        }
        return all(checks[k](v) for k, vs in q.items() if k in checks for v in vs)

    @staticmethod
    def _compare(value: str | None, query: str) -> bool:
        if value is None:
            return False
        prefix, bound = query[:2], datetime.fromisoformat(query[2:])
        actual = datetime.fromisoformat(value)
        return {"ge": actual >= bound, "gt": actual > bound, "lt": actual < bound, "le": actual <= bound}[prefix]

    # ---- writes -------------------------------------------------------------------------------

    def _create(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if criteria := request.headers.get("If-None-Exist"):
            found = [r for r in self.store.get("Appointment", {}).values()
                     if self._matches("Appointment", r, {k: [v] for k, v in parse_qsl(criteria)})]
            if len(found) > 1:
                return outcome(412, "duplicate")
            if found:  # R4: the server ignores the post and returns 200 OK
                return self._json(200, found[0])
        for ref in body.get("slot", []) if self.manages_slots else []:
            slot = self.get(ref["reference"])
            if slot is None or slot["status"] != "free":
                return outcome(409, "conflict", "Slot already booked for Maria Gonzalez")  # PHI: must not leak
        self._ids += 1
        created = self._put({**body, "id": f"a{self._ids}"})
        for ref in body.get("slot", []) if self.manages_slots else []:
            self._put({**self.get(ref["reference"]), "status": "busy"})
        return self._json(201, created, Location=f"{BASE}/Appointment/{created['id']}/_history/1",
                          ETag=self._etag(created))

    def _update(self, kind: str, rid: str, request: httpx.Request) -> httpx.Response:
        current = self.store.get(kind, {}).get(rid)
        if current is None:
            return outcome(404, "not-found")
        if request.headers.get("If-Match") != self._etag(current):
            return outcome(412, "conflict")
        body = json.loads(request.content)
        if body.get("status") == "cancelled" and self.manages_slots:
            for ref in body.get("slot", []):
                self._put({**self.get(ref["reference"]), "status": "free"})
        updated = self._put({**body, "id": rid})
        return self._json(200, updated, ETag=self._etag(updated))
