"""One bounded JSON POST: checked URL, no redirects, a total time limit.

No message raised here holds the URL or a header value: both can be secrets.
"""

from __future__ import annotations

import ipaddress
import json
import threading
import urllib.error
import urllib.request
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

from orberad.kernel.errors import OrberadError

URL_MAX = 2000
BODY_MAX = 64 * 1024
ANSWER_MAX = 4096


class HttpFailed(OrberadError):
    """`status` is the answer's status, or None when there was no answer."""

    code = "http"

    def __init__(self, status: int | None, reason: str) -> None:
        super().__init__(reason)
        self.status = status


def is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def check_url(url: str, *, allow_http: bool) -> None:
    """ValueError with the reason when nothing may be sent to this URL."""
    if len(url) > URL_MAX:
        raise ValueError(f"the url is longer than {URL_MAX} characters")
    if not url.isascii() or not url.isprintable() or " " in url:
        raise ValueError("the url has spaces or characters outside ASCII")
    try:
        parts = urlsplit(url)
        host, _port = parts.hostname, parts.port  # a bad port raises here
    except ValueError:
        raise ValueError("the url cannot be read") from None
    if parts.scheme not in ("http", "https") or not host:
        raise ValueError("the url must start with https:// and name a host")
    if "@" in parts.netloc:
        raise ValueError("the url must not hold a user name or password")
    if parts.scheme == "http" and not allow_http and not is_loopback(host):
        raise ValueError("http:// is only for this machine: use https:// or set allow_http")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any) -> None:
        return None  # urllib then raises HTTPError with the 3xx status


def _send(request: urllib.request.Request, timeout: float) -> int:
    handlers: list[Any] = [_NoRedirect()]
    if is_loopback(urlsplit(request.full_url).hostname or ""):
        handlers.append(urllib.request.ProxyHandler({}))  # never through a proxy
    try:
        with urllib.request.build_opener(*handlers).open(request, timeout=timeout) as answer:
            answer.read1(ANSWER_MAX)
            return answer.status
    except urllib.error.HTTPError as error:
        error.close()
        raise HttpFailed(error.code, f"the server answered {error.code}") from None
    except urllib.error.URLError as error:
        raise HttpFailed(None, _reason(error.reason)) from None
    except Exception as error:
        raise HttpFailed(None, _reason(error)) from None


def _reason(error: object) -> str:
    if isinstance(error, TimeoutError):
        return "timed out"
    if isinstance(error, OSError) and error.strerror:
        return error.strerror
    return f"the request failed ({type(error).__name__})"


def post_json(
    url: str,
    body: Mapping[str, Any],
    headers: Mapping[str, str],
    *,
    timeout: float,
    allow_http: bool,
) -> int:
    """The status of a 2xx answer; HttpFailed for everything else."""
    try:
        check_url(url, allow_http=allow_http)
    except ValueError as error:
        raise HttpFailed(None, str(error)) from None
    data = json.dumps(body, ensure_ascii=False).encode("utf-8", errors="replace")
    if len(data) > BODY_MAX:
        raise HttpFailed(None, "the message is too large to send")
    request = urllib.request.Request(url, data=data, headers=dict(headers), method="POST")  # noqa: S310
    result: list[int | HttpFailed] = []

    def run() -> None:
        try:
            result.append(_send(request, timeout))
        except HttpFailed as error:
            result.append(error)

    # The socket timeout is per read; a thread bounds the whole exchange, name lookup included.
    worker = threading.Thread(target=run, name="notify-hooks-post", daemon=True)
    worker.start()
    worker.join(timeout)
    if not result:
        raise HttpFailed(None, "timed out")
    if isinstance(result[0], HttpFailed):
        raise result[0]
    return result[0]
