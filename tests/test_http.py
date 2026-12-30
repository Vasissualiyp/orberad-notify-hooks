from __future__ import annotations

import time

import pytest

from orberad_notify_hooks.http import HttpFailed, check_url, post_json


def post(url: str, *, timeout: float = 5, allow_http: bool = False) -> int:
    return post_json(url, {"a": "ü"}, {}, timeout=timeout, allow_http=allow_http)


@pytest.mark.parametrize(
    "url",
    ["https://example.com/x", "http://127.0.0.1:1/", "http://127.9.9.9/", "http://[::1]:2/x",
     "http://localhost/x"],
)  # fmt: skip
def test_urls_that_are_taken(url: str) -> None:
    check_url(url, allow_http=False)


@pytest.mark.parametrize(
    "url",
    ["http://example.com/x", "http://192.0.2.1/", "ftp://example.com/", "https://",
     "https://user:pw@example.com/", "https://@example.com/", "https://example.com:x/",
     "https://example.com/a b", "https://example.com/" + "x" * 2000, "file:///etc/hostname"],
)  # fmt: skip
def test_urls_that_are_refused(url: str) -> None:
    with pytest.raises(ValueError) as caught:
        check_url(url, allow_http=False)
    assert "pw" not in str(caught.value)


def test_http_elsewhere_needs_allow_http() -> None:
    check_url("http://192.0.2.1/", allow_http=True)


def test_a_loopback_post_arrives(receiver) -> None:
    assert post(receiver.url + "/hook") == 200
    (seen,) = receiver.requests
    assert (seen.method, seen.path, seen.body) == ("POST", "/hook", {"a": "ü"})


def test_loopback_never_goes_through_a_proxy(receiver, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("http_proxy", "http://192.0.2.1:3128")
    assert post(receiver.url) == 200


def test_a_redirect_is_not_followed(receiver) -> None:
    receiver.status, receiver.location = 302, receiver.url + "/elsewhere"
    with pytest.raises(HttpFailed) as caught:
        post(receiver.url)
    assert caught.value.status == 302 and len(receiver.requests) == 1


def test_an_error_status(receiver) -> None:
    receiver.status = 500
    with pytest.raises(HttpFailed) as caught:
        post(receiver.url + "/secret-path")
    assert caught.value.status == 500 and "secret-path" not in str(caught.value)


def test_a_slow_answer_times_out(receiver) -> None:
    receiver.delay = 2
    started = time.monotonic()
    with pytest.raises(HttpFailed) as caught:
        post(receiver.url, timeout=0.3)
    assert caught.value.status is None and time.monotonic() - started < 1.5


def test_a_large_answer_is_not_read_whole(receiver, monkeypatch: pytest.MonkeyPatch) -> None:
    import http.client

    receiver.answer = b"x" * 200_000
    read: list[int] = []
    real = http.client.HTTPResponse.read1

    def read1(self, n=-1):
        found = real(self, n)
        read.append(len(found))
        return found

    monkeypatch.setattr(http.client.HTTPResponse, "read1", read1)
    assert post(receiver.url) == 200
    assert sum(read) <= 4096


def test_no_server_at_all() -> None:
    with pytest.raises(HttpFailed) as caught:
        post("http://127.0.0.1:1/token-in-path")
    assert caught.value.status is None and "token-in-path" not in str(caught.value)
