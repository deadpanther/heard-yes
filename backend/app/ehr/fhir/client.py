"""Minimal FHIR R4 RESTful client (https://hl7.org/fhir/R4/http.html), JSON only.

- application/fhir+json both ways; Prefer: return=representation on writes.
- Searches that name a patient go as POST [type]/_search with a form body (allowed by R4 search), so
  names and birth dates never sit in a URL, where proxies and EHR access logs would keep them.
- Paging follows Bundle link[relation=next], capped at max_pages.
- Retries are for safe requests only: reads, searches, and creates sent with If-None-Exist
  (conditional create: a retried create finds the first one instead of booking twice).
- A 401 refreshes the access token once (SMART tokens can expire mid-call).
- Errors raise FhirError with the HTTP status and OperationOutcome issue codes. Never diagnostics
  text: servers may echo patient data in it.
"""

import logging
import re
from typing import Protocol
from urllib.parse import urlencode, urljoin, urlsplit

import httpx

from app.ehr.port import EhrError

logger = logging.getLogger(__name__)

FHIR_JSON = "application/fhir+json"
RETRYABLE = {502, 503, 504}
FHIR_ID = re.compile(r"[A-Za-z0-9.-]{1,64}\Z")


class TokenSource(Protocol):
    def token(self) -> str: ...
    def invalidate(self) -> None: ...
    def close(self) -> None: ...


class FhirError(EhrError):
    def __init__(self, status: int, codes: list[str], action: str):
        detail = f" ({', '.join(codes)})" if codes else ""
        super().__init__(f"The EHR refused to {action}: HTTP {status}{detail}.")
        self.status, self.codes = status, codes


def _issue_codes(response: httpx.Response) -> list[str]:
    try:
        body = response.json()
    except ValueError:
        return []
    if not isinstance(body, dict) or body.get("resourceType") != "OperationOutcome":
        return []
    return [i.get("code", "") for i in body.get("issue", []) if i.get("code")]


class FhirClient:
    def __init__(self, base_url: str, auth: TokenSource | None = None, http: httpx.Client | None = None,
                 timeout: float = 10.0, max_pages: int = 10):
        self.base = base_url.rstrip("/")
        self.auth = auth
        self.http = http or httpx.Client(timeout=timeout)
        self.max_pages = max_pages

    # ---- transport ----------------------------------------------------------------------------

    def _url(self, url: str) -> str:
        try:
            resolved = urljoin(self.base + "/", url)
            base, target = urlsplit(self.base), urlsplit(resolved)
        except ValueError:
            raise EhrError("The EHR returned an invalid paging link.") from None
        if ((target.scheme, target.netloc) != (base.scheme, base.netloc)
                or not target.path.startswith(base.path.rstrip("/") + "/")):
            raise EhrError("The EHR returned a paging link outside its FHIR endpoint.")
        return resolved

    @staticmethod
    def _json(response: httpx.Response, resource_type: str) -> dict:
        try:
            body = response.json()
        except ValueError:
            raise EhrError("The EHR returned invalid JSON.") from None
        if not isinstance(body, dict) or body.get("resourceType") != resource_type:
            raise EhrError(f"The EHR didn't return the expected {resource_type} resource.")
        return body

    def _send(self, method: str, url: str, action: str, retry: bool, **kwargs) -> httpx.Response:
        url = self._url(url)
        headers = {"Accept": FHIR_JSON, **kwargs.pop("headers", {})}
        for attempt in (1, 2):
            if self.auth:
                headers["Authorization"] = f"Bearer {self.auth.token()}"
            try:
                response = self.http.request(method, url, headers=headers, **kwargs)
            except httpx.TransportError as e:
                if retry and attempt == 1:
                    continue
                raise EhrError(f"The EHR is unreachable ({type(e).__name__}).") from None
            if response.status_code == 401 and self.auth and attempt == 1:
                self.auth.invalidate()  # expired or revoked token: get a new one, once
                continue
            if response.status_code in RETRYABLE and retry and attempt == 1:
                continue
            break
        if response.status_code >= 400:
            codes = _issue_codes(response)
            logger.warning("FHIR %s %s -> %s", method, action, response.status_code)  # no URLs: ids
            raise FhirError(response.status_code, codes, action)
        return response

    def _resource(self, response: httpx.Response, action: str, resource_type: str) -> dict:
        if response.content:
            return self._json(response, resource_type)
        # A server may ignore Prefer: return=representation (or answer a matched conditional create
        # with an empty 200): read what the Location header points at.
        location = response.headers.get("Location") or response.headers.get("Content-Location")
        if not location:
            raise EhrError(f"The EHR didn't return the resource after it was asked to {action}.")
        returned_type, resource_id = location.split("/_history")[0].rstrip("/").split("/")[-2:]
        if returned_type != resource_type:
            raise EhrError("The EHR returned an unexpected resource location.")
        return self.read(resource_type, resource_id)[0]

    # ---- interactions -------------------------------------------------------------------------

    def read(self, resource_type: str, resource_id: str) -> tuple[dict, str | None]:
        """The resource and its ETag (W/"<versionId>"), for If-Match on update."""
        if not FHIR_ID.fullmatch(resource_id) or resource_id in (".", ".."):
            raise EhrError("Invalid FHIR resource ID. Use an ID returned by an appointment tool.")
        response = self._send("GET", f"{self.base}/{resource_type}/{resource_id}", f"read {resource_type}", True)
        body = self._json(response, resource_type)
        if body.get("id") != resource_id:
            raise EhrError("The EHR returned a different resource ID.")
        return body, response.headers.get("ETag")

    def search(self, resource_type: str, params: list[tuple[str, str]], post: bool = False) -> tuple[list[dict], dict]:
        """(matches, included resources keyed 'Type/id'), across pages."""
        action = f"search {resource_type}"
        if post:
            response = self._send("POST", f"{self.base}/{resource_type}/_search", action, True,
                                  content=urlencode(params),  # repeated keys (start=ge..&start=lt..) kept
                                  headers={"Content-Type": "application/x-www-form-urlencoded"})
        else:
            response = self._send("GET", f"{self.base}/{resource_type}", action, True, params=params)
        matches: list[dict] = []
        included: dict[str, dict] = {}
        for page in range(self.max_pages):
            bundle = self._json(response, "Bundle")
            for entry in bundle.get("entry", []):
                resource = entry.get("resource", {})
                if entry.get("search", {}).get("mode", "match") == "include":
                    included[f"{resource.get('resourceType')}/{resource.get('id')}"] = resource
                elif resource.get("resourceType") == resource_type:
                    matches.append(resource)  # skips OperationOutcome entries (mode "outcome")
            nxt = next((link["url"] for link in bundle.get("link", []) if link.get("relation") == "next"), None)
            if not nxt:
                break
            if page == self.max_pages - 1:
                raise EhrError(f"The EHR returned too many pages to {action} safely. Ask clinic staff to help.")
            response = self._send("GET", nxt, action, True)
        return matches, included

    def create(self, resource: dict, if_none_exist: str | None = None) -> dict:
        """POST a new resource. With if_none_exist (a search query), the server creates it only if
        nothing matches, so the request is safe to retry."""
        action = f"create {resource['resourceType']}"
        headers = {"Content-Type": FHIR_JSON, "Prefer": "return=representation"}
        if if_none_exist:
            headers["If-None-Exist"] = if_none_exist
        response = self._send("POST", f"{self.base}/{resource['resourceType']}", action, bool(if_none_exist),
                              json=resource, headers=headers)
        return self._resource(response, action, resource["resourceType"])

    def update(self, resource: dict, etag: str | None) -> dict:
        """PUT with If-Match, so a concurrent change gets 412 instead of being overwritten."""
        action = f"update {resource['resourceType']}"
        headers = {"Content-Type": FHIR_JSON, "Prefer": "return=representation"}
        if etag:
            headers["If-Match"] = etag
        response = self._send("PUT", f"{self.base}/{resource['resourceType']}/{resource['id']}", action, False,
                              json=resource, headers=headers)
        return self._resource(response, action, resource["resourceType"])
