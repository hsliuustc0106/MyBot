from __future__ import annotations

import http.client
import ipaddress
import json
import os
import socket
import urllib.error
import urllib.request
from email.message import Message
from typing import IO, cast
from urllib.parse import urlparse

DEFAULT_BASE_URL = "https://api.keenable.ai"
APP_TITLE = "MyBot"
REQUEST_TIMEOUT_S = 20.0
FETCH_MAX_CHARS = 20000
SEARCH_DEFAULT_RESULTS = 5
SEARCH_MAX_RESULTS = 10
SEARCH_SNIPPET_MAX = 400
MAX_RESPONSE_BYTES = 2_097_152
ENV_API_KEY = "KEENABLE_API_KEY"
ENV_BASE_URL = "MYBOT_KEENABLE_BASE_URL"
ENV_TIMEOUT = "MYBOT_KEENABLE_TIMEOUT_S"

JsonDict = dict[str, object]


class KeenableFailure(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        retry_after_seconds: int | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retry_after_seconds = retry_after_seconds

    def as_payload(self) -> JsonDict:
        payload: JsonDict = {"ok": False, "error": self.code, "message": self.message}
        if self.retry_after_seconds is not None:
            payload["retry_after_seconds"] = self.retry_after_seconds
        return payload


def timeout_seconds() -> float:
    raw = os.environ.get(ENV_TIMEOUT, "").strip()
    if raw == "":
        return REQUEST_TIMEOUT_S
    try:
        value = float(raw)
    except ValueError:
        return REQUEST_TIMEOUT_S
    if value <= 0:
        return REQUEST_TIMEOUT_S
    return value


def base_url() -> str:
    raw = os.environ.get(ENV_BASE_URL, "").strip()
    if raw == "":
        return DEFAULT_BASE_URL
    return raw.rstrip("/")


def api_key() -> str | None:
    raw = os.environ.get(ENV_API_KEY)
    if raw is None:
        return None
    stripped = raw.strip()
    if stripped == "":
        return None
    return stripped


def redact_secret(text: str, secret: str | None) -> str:
    if secret is None or secret == "":
        return text
    return text.replace(secret, "[redacted]")


def reject_fetch_url(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise KeenableFailure("rejected_url", "only http and https URLs are allowed")
    host = parsed.hostname
    if host is None or host == "":
        raise KeenableFailure("rejected_url", "URL host is required")
    lowered = host.rstrip(".").lower()
    if lowered == "localhost" or lowered.endswith(".localhost"):
        raise KeenableFailure("rejected_url", "loopback and localhost targets are rejected")
    literal = _parse_ip(lowered)
    if literal is not None:
        _reject_blocked_ip(literal)
        return
    port = parsed.port
    if port is None:
        port = 443 if parsed.scheme == "https" else 80
    try:
        resolved = socket.getaddrinfo(lowered, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise KeenableFailure("rejected_url", "URL host could not be resolved") from exc
    if not resolved:
        raise KeenableFailure("rejected_url", "URL host could not be resolved")
    for item in resolved:
        sockaddr = item[4]
        if not sockaddr:
            continue
        address = sockaddr[0]
        if not isinstance(address, str):
            continue
        parsed_ip = _parse_ip(address)
        if parsed_ip is None:
            raise KeenableFailure("rejected_url", "URL host resolved to an unreadable address")
        _reject_blocked_ip(parsed_ip)


def web_search(arguments: dict[str, object]) -> str:
    query = arguments.get("query")
    if not isinstance(query, str) or query.strip() == "":
        return _dump(KeenableFailure("invalid_request", "query is required").as_payload())
    body: JsonDict = {"query": query.strip(), "max_results": _max_results(arguments)}
    site = arguments.get("site")
    if isinstance(site, str) and site.strip() != "":
        body["site"] = site.strip()
    published_after = arguments.get("published_after")
    if isinstance(published_after, str) and published_after.strip() != "":
        body["published_after"] = published_after.strip()
    published_before = arguments.get("published_before")
    if isinstance(published_before, str) and published_before.strip() != "":
        body["published_before"] = published_before.strip()
    body["snippet_max_length"] = SEARCH_SNIPPET_MAX
    try:
        payload = _post(_search_path(), body)
        return _dump(_compact_search(payload))
    except KeenableFailure as exc:
        return _dump(exc.as_payload())


def web_fetch(arguments: dict[str, object]) -> str:
    url = arguments.get("url")
    if not isinstance(url, str) or url.strip() == "":
        return _dump(KeenableFailure("invalid_request", "url is required").as_payload())
    target = url.strip()
    try:
        reject_fetch_url(target)
        payload = _post(
            _fetch_path(),
            {"urls": [target], "content": {"max_chars": FETCH_MAX_CHARS}},
        )
        return _dump(_compact_fetch(target, payload))
    except KeenableFailure as exc:
        return _dump(exc.as_payload())


def _search_path() -> str:
    if api_key() is None:
        return "/v1/search/public"
    return "/v1/search"


def _fetch_path() -> str:
    if api_key() is None:
        return "/v1/fetch/public"
    return "/v1/fetch"


def _max_results(arguments: dict[str, object]) -> int:
    raw = arguments.get("max_results")
    if raw is None:
        return SEARCH_DEFAULT_RESULTS
    if isinstance(raw, bool) or not isinstance(raw, int):
        return SEARCH_DEFAULT_RESULTS
    if raw < 1:
        return 1
    if raw > SEARCH_MAX_RESULTS:
        return SEARCH_MAX_RESULTS
    return raw


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: object,
        code: int,
        msg: str,
        headers: object,
        newurl: str,
    ) -> urllib.request.Request | None:
        del req, fp, code, msg, headers, newurl
        return None

    def http_error_301(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: Message[str, str],
    ) -> None:
        raise urllib.error.HTTPError(req.full_url, code, msg, headers, fp)

    http_error_302 = http_error_301
    http_error_303 = http_error_301
    http_error_307 = http_error_301
    http_error_308 = http_error_301


def _open(request: urllib.request.Request, timeout: float) -> http.client.HTTPResponse:
    opener = urllib.request.build_opener(_NoRedirect)
    opened = opener.open(request, timeout=timeout)
    if not isinstance(opened, http.client.HTTPResponse):
        raise KeenableFailure("upstream", "Keenable request failed")
    return opened


def _post(path: str, body: JsonDict) -> JsonDict:
    secret = api_key()
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "X-Keenable-Title": APP_TITLE,
    }
    if secret is not None:
        headers["X-API-Key"] = secret
    encoded = json.dumps(body, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        base_url() + path,
        data=encoded,
        headers=headers,
        method="POST",
    )
    timeout = timeout_seconds()
    try:
        with _open(request, timeout) as response:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
            status = int(response.status)
            retry_after = _retry_after(response.headers.get("Retry-After"), None)
    except TimeoutError as exc:
        raise KeenableFailure("timeout", "Keenable request timed out") from exc
    except urllib.error.HTTPError as exc:
        raw = exc.read(MAX_RESPONSE_BYTES + 1)
        parsed = _parse_json_object(raw)
        retry_after = _retry_after(exc.headers.get("Retry-After") if exc.headers else None, parsed)
        raise _http_failure(int(exc.code), parsed, retry_after, secret) from exc
    except urllib.error.URLError as exc:
        reason = exc.reason
        if isinstance(reason, TimeoutError) or "timed out" in str(reason).lower():
            raise KeenableFailure("timeout", "Keenable request timed out") from exc
        raise KeenableFailure("upstream", "Keenable request failed") from exc
    except OSError as exc:
        if "timed out" in str(exc).lower():
            raise KeenableFailure("timeout", "Keenable request timed out") from exc
        raise KeenableFailure("upstream", "Keenable request failed") from exc
    if len(raw) > MAX_RESPONSE_BYTES:
        raise KeenableFailure("upstream", "Keenable response exceeded the read limit")
    parsed = _parse_json_object(raw)
    if status == 429:
        raise _http_failure(status, parsed, retry_after, secret)
    if status < 200 or status >= 300:
        raise _http_failure(status, parsed, retry_after, secret)
    if parsed is None:
        raise KeenableFailure("upstream", "Keenable returned a non-object response")
    return parsed


def _http_failure(
    status: int,
    parsed: JsonDict | None,
    retry_after: int | None,
    secret: str | None,
) -> KeenableFailure:
    if status == 429:
        message = "Keenable rate limited the request"
        if parsed is not None:
            upstream = parsed.get("code")
            if isinstance(upstream, str) and upstream:
                message = f"Keenable rate limited the request ({upstream})"
        return KeenableFailure(
            "rate_limited",
            redact_secret(message, secret),
            retry_after_seconds=retry_after,
        )
    message = f"Keenable upstream returned HTTP {status}"
    if parsed is not None:
        upstream = parsed.get("code")
        if isinstance(upstream, str) and upstream:
            message = f"Keenable upstream returned HTTP {status} ({upstream})"
    return KeenableFailure("upstream", redact_secret(message, secret))


def _retry_after(header: str | None, parsed: JsonDict | None) -> int | None:
    if parsed is not None:
        raw = parsed.get("retry_after_seconds")
        if isinstance(raw, int) and raw >= 0:
            return raw
        if isinstance(raw, float) and raw >= 0:
            return int(raw)
    if header is None or header.strip() == "":
        return None
    try:
        value = int(header.strip())
    except ValueError:
        return None
    if value < 0:
        return None
    return value


def _compact_search(payload: JsonDict) -> JsonDict:
    raw_results = payload.get("results")
    items: list[JsonDict] = []
    if isinstance(raw_results, list):
        for entry in cast(list[object], raw_results):
            typed = _as_dict(entry)
            if typed is None:
                continue
            title = typed.get("title")
            url = typed.get("url")
            snippet = typed.get("snippet")
            published = typed.get("published_at")
            acquired = typed.get("acquired_at")
            stamp = published if isinstance(published, str) and published else acquired
            item: JsonDict = {
                "title": title if isinstance(title, str) else "",
                "url": url if isinstance(url, str) else "",
                "time": stamp if isinstance(stamp, str) else "",
                "snippet": _clip_chars(
                    snippet if isinstance(snippet, str) else "", SEARCH_SNIPPET_MAX
                ),
            }
            items.append(item)
    return {"ok": True, "results": items}


def _compact_fetch(requested: str, payload: JsonDict) -> JsonDict:
    raw_results = payload.get("results")
    first: JsonDict | None = None
    if isinstance(raw_results, list) and raw_results:
        first = _as_dict(cast(list[object], raw_results)[0])
    if first is None:
        raise KeenableFailure("upstream", "Keenable fetch returned no page")
    status = first.get("status")
    if isinstance(status, str) and status not in {"", "ok"}:
        error = _as_dict(first.get("error"))
        code = "upstream"
        message = "Keenable fetch failed"
        if error is not None:
            err_code = error.get("code")
            if isinstance(err_code, str) and err_code:
                message = f"Keenable fetch failed ({err_code})"
        raise KeenableFailure(code, message)
    content = first.get("content")
    text = content if isinstance(content, str) else ""
    clipped, truncated = _clip_chars_flag(text, FETCH_MAX_CHARS)
    title = first.get("title")
    url = first.get("url")
    final_url = url if isinstance(url, str) and url else requested
    reject_fetch_url(final_url)
    upstream_truncated = first.get("truncated") is True
    return {
        "ok": True,
        "url": final_url,
        "title": title if isinstance(title, str) else "",
        "content": clipped,
        "truncated": truncated or upstream_truncated,
    }


def _clip_chars(text: str, limit: int) -> str:
    clipped, _truncated = _clip_chars_flag(text, limit)
    return clipped


def _clip_chars_flag(text: str, limit: int) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    return text[:limit], True


def _parse_ip(value: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    candidate = value
    if candidate.startswith("[") and candidate.endswith("]"):
        candidate = candidate[1:-1]
    try:
        return ipaddress.ip_address(candidate)
    except ValueError:
        return None


def _reject_blocked_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> None:
    mapped = ip.ipv4_mapped if isinstance(ip, ipaddress.IPv6Address) else None
    target: ipaddress.IPv4Address | ipaddress.IPv6Address = mapped if mapped is not None else ip
    if not target.is_global:
        raise KeenableFailure(
            "rejected_url", "loopback, private, and link-local targets are rejected"
        )


def _parse_json_object(raw: bytes) -> JsonDict | None:
    if not raw:
        return None
    try:
        loaded = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    return _as_dict(loaded)


def _as_dict(value: object) -> JsonDict | None:
    if not isinstance(value, dict):
        return None
    typed = cast(dict[object, object], value)
    result: JsonDict = {}
    for key, item in typed.items():
        if isinstance(key, str):
            result[key] = item
    return result


def _dump(payload: JsonDict) -> str:
    return json.dumps(payload, ensure_ascii=False)
