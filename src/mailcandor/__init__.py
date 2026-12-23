"""Official Python SDK for the Mailcandor email API. Standard library only.

    import mailcandor
    client = mailcandor.Client("mc_live_...")   # or MAILCANDOR_API_KEY
    client.emails.send({"from": "Acme <hello@acme.com>", "to": "sam@example.com",
                        "subject": "Hi", "html": "<p>Hi</p>"})
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from typing import Any, Callable, Dict, List, Mapping, Optional, Union

__all__ = ["Client", "MailcandorError", "verify_webhook"]
__version__ = "1.0.0"

Json = Dict[str, Any]


class MailcandorError(Exception):
    """An API or network error. type and field come from the API's error body."""

    def __init__(self, message: str, type: str = "error", field: Optional[str] = None, status: int = 0):
        super().__init__(message)
        self.message, self.type, self.field, self.status = message, type, field, status


def _body(p: Mapping[str, Any]) -> Json:
    """Accept reply_to/replyTo and scheduled_at/scheduledAt; datetimes and bytes are encoded."""
    out = dict(p)
    for alias, name in (("replyTo", "reply_to"), ("scheduledAt", "scheduled_at")):
        if alias in out:
            out.setdefault(name, out.pop(alias))
    if isinstance(out.get("scheduled_at"), datetime):
        out["scheduled_at"] = out["scheduled_at"].isoformat()
    if "from_" in out:
        out["from"] = out.pop("from_")
    if out.get("attachments"):
        out["attachments"] = [
            {**a, "content": base64.b64encode(a["content"]).decode() if isinstance(a.get("content"), (bytes, bytearray)) else a.get("content")}
            for a in out["attachments"]
        ]
    return out


class _Area:
    def __init__(self, client: "Client", path: str):
        self._c, self._path = client, path

    def _p(self, *parts: str) -> str:
        return "/".join([self._path, *[urllib.parse.quote(x, safe="") for x in parts]])

    def create(self, params: Mapping[str, Any]) -> Json:
        return self._c.request("POST", self._path, params)

    def list(self, **params: Any) -> Json:
        return self._c.request("GET", self._path, query=params)

    def get(self, id: str) -> Json:
        return self._c.request("GET", self._p(id))

    def update(self, id: str, params: Mapping[str, Any]) -> Json:
        return self._c.request("PATCH", self._p(id), params)

    def remove(self, id: str) -> Json:
        return self._c.request("DELETE", self._p(id))


class _Emails(_Area):
    def send(self, email: Mapping[str, Any], idempotency_key: Optional[str] = None) -> Json:
        return self._c.request("POST", "emails", _body(email), idempotency_key=idempotency_key)

    def cancel(self, id: str) -> Json:
        return self._c.request("POST", self._p(id, "cancel"))

    def check(self, email: Mapping[str, Any]) -> Json:
        return self._c.request("POST", "emails/check", _body(email))


class _Batch:
    def __init__(self, client: "Client"):
        self._c = client

    def send(self, emails: List[Mapping[str, Any]], idempotency_key: Optional[str] = None) -> Json:
        return self._c.request("POST", "emails/batch", [_body(e) for e in emails], idempotency_key=idempotency_key)


class _Domains(_Area):
    def verify(self, id: str) -> Json:
        return self._c.request("POST", self._p(id, "verify"))

    def health(self, id: str) -> Json:
        return self._c.request("GET", self._p(id, "health"))


class _Receiving(_Area):
    def attachments(self, email_id: str) -> Json:
        return self._c.request("GET", self._p(email_id, "attachments"))

    def attachment(self, email_id: str, attachment_id: str) -> Json:
        return self._c.request("GET", self._p(email_id, "attachments", attachment_id))


class _Webhooks(_Area):
    def rotate_secret(self, id: str) -> Json:
        return self._c.request("POST", self._p(id, "rotate-secret"))

    def messages(self, id: str, **params: Any) -> Json:
        return self._c.request("GET", self._p(id, "messages"), query=params)

    def attempts(self, id: str, message_id: str) -> Json:
        return self._c.request("GET", self._p(id, "messages", message_id, "attempts"))

    def replay(self, id: str, message_id: str) -> Json:
        return self._c.request("POST", self._p(id, "messages", message_id, "replay"))

    @staticmethod
    def verify(payload: str, headers: Mapping[str, str], secret: str, tolerance: int = 300) -> Json:
        return verify_webhook(payload, headers, secret, tolerance)


class _Reviews(_Area):
    def reply(self, id: str, params: Mapping[str, Any]) -> Json:
        return self._c.request("POST", self._p(id, "reply"), params)


class _Contacts:
    """People in an audience. contact is a contact's id or email address."""

    def __init__(self, client: "Client"):
        self._c = client

    @staticmethod
    def _p(audience_id: str, *contact: str) -> str:
        return "/".join(["audiences", urllib.parse.quote(audience_id, safe=""), "contacts", *[urllib.parse.quote(x, safe="") for x in contact]])

    def create(self, audience_id: str, params: Mapping[str, Any]) -> Json:
        return self._c.request("POST", self._p(audience_id), params)

    def list(self, audience_id: str, **params: Any) -> Json:
        return self._c.request("GET", self._p(audience_id), query=params)

    def get(self, audience_id: str, contact: str) -> Json:
        return self._c.request("GET", self._p(audience_id, contact))

    def update(self, audience_id: str, contact: str, params: Mapping[str, Any]) -> Json:
        return self._c.request("PATCH", self._p(audience_id, contact), params)

    def remove(self, audience_id: str, contact: str) -> Json:
        return self._c.request("DELETE", self._p(audience_id, contact))


class _Broadcasts(_Area):
    def send(self, id: str, scheduled_at: Optional[Union[str, datetime]] = None) -> Json:
        """Send to every subscribed contact, now or at scheduled_at."""
        return self._c.request("POST", self._p(id, "send"), _body({"scheduled_at": scheduled_at}) if scheduled_at else {})


Transport = Callable[[str, str, Dict[str, str], Optional[bytes], float], "tuple[int, bytes]"]


def _urllib_transport(method: str, url: str, headers: Dict[str, str], body: Optional[bytes], timeout: float) -> "tuple[int, bytes]":
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            return res.status, res.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


class Client:
    def __init__(self, api_key: Optional[str] = None, base_url: str = "https://api.mailcandor.com/v1",
                 timeout: float = 30.0, transport: Optional[Transport] = None):
        key = api_key or os.environ.get("MAILCANDOR_API_KEY")
        if not key:
            raise ValueError('Missing API key. Pass it to mailcandor.Client("mc_live_...") or set MAILCANDOR_API_KEY.')
        self._key, self._base, self._timeout = key, base_url.rstrip("/"), timeout
        self._transport = transport or _urllib_transport
        self.emails = _Emails(self, "emails")
        self.batch = _Batch(self)
        self.domains = _Domains(self, "domains")
        self.api_keys = _Area(self, "api-keys")
        self.webhooks = _Webhooks(self, "webhooks")
        self.receiving = _Receiving(self, "emails/receiving")
        self.suppressions = _Area(self, "suppressions")
        self.reviews = _Reviews(self, "reviews")
        self.audiences = _Area(self, "audiences")
        self.contacts = _Contacts(self)
        self.topics = _Area(self, "topics")
        self.broadcasts = _Broadcasts(self, "broadcasts")
        self.templates = _Area(self, "templates")
        self.audit_events = _Area(self, "audit-events")

    def whoami(self) -> Json:
        return self.request("GET", "whoami")

    def usage(self) -> Json:
        return self.request("GET", "usage")

    def request(self, method: str, path: str, body: Any = None, query: Optional[Mapping[str, Any]] = None,
                idempotency_key: Optional[str] = None) -> Json:
        url = f"{self._base}/{path.lstrip('/')}"
        q = {k: v for k, v in (query or {}).items() if v is not None}
        if q:
            url += "?" + urllib.parse.urlencode(q)
        headers = {"Authorization": f"Bearer {self._key}", "Accept": "application/json", "User-Agent": f"mailcandor-python/{__version__}"}
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode()
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        try:
            status, raw = self._transport(method, url, headers, data, self._timeout)
        except OSError as e:
            raise MailcandorError(str(e), "network_error") from e
        try:
            parsed = json.loads(raw) if raw else {}
        except ValueError:  # an HTML error page from something in between
            raise MailcandorError(f"HTTP {status}: the reply was not JSON", "http_error", None, status) from None
        if status >= 400:
            err = parsed.get("error", {}) if isinstance(parsed, dict) else {}
            raise MailcandorError(err.get("message", f"HTTP {status}"), err.get("type", "http_error"), err.get("field"), status)
        return parsed


def verify_webhook(payload: str, headers: Mapping[str, str], secret: str, tolerance: int = 300) -> Json:
    """Check a webhook's signature (Standard Webhooks, also sent as svix-*) and return the event."""
    h = {k.lower(): v for k, v in headers.items()}
    msg_id = h.get("webhook-id") or h.get("svix-id")
    ts = h.get("webhook-timestamp") or h.get("svix-timestamp")
    sigs = h.get("webhook-signature") or h.get("svix-signature")
    if not (msg_id and ts and sigs):
        raise MailcandorError("Missing webhook signature headers", "invalid_signature")
    if not ts.isdigit() or abs(time.time() - int(ts)) > tolerance:
        raise MailcandorError("Webhook timestamp is too old or too far ahead", "invalid_signature")
    key = base64.b64decode(secret.split("_", 1)[1] if secret.startswith(("mcws_", "whsec_")) else secret)
    expected = base64.b64encode(hmac.new(key, f"{msg_id}.{ts}.{payload}".encode(), hashlib.sha256).digest()).decode()
    for part in sigs.split(" "):
        version, _, value = part.partition(",")
        if version == "v1" and hmac.compare_digest(value, expected):
            return json.loads(payload)
    raise MailcandorError("Webhook signature does not match", "invalid_signature")
