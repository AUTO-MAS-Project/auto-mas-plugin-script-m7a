"""Offline M7A release discovery: no network or real Windows credentials."""

import asyncio
import sys
from importlib import import_module
from types import SimpleNamespace

import httpx
import pytest

discovery = import_module("m7a_adapter.installation.discover")
SWITCH = "AUTO_MAS_M7A_GITHUB_AUTH"
FAKE = "synthetic-only"


@pytest.fixture
def transport(monkeypatch):
    monkeypatch.delenv(SWITCH, raising=False)
    seen = []
    replies = []
    reads = []

    def read(target, kind, flags):
        reads.append((target, kind, flags))
        return {"CredentialBlob": FAKE.encode("utf-16-le")}

    monkeypatch.setitem(sys.modules, "pywintypes", SimpleNamespace(error=OSError))
    monkeypatch.setitem(
        sys.modules, "win32cred", SimpleNamespace(CRED_TYPE_GENERIC=1, CredRead=read)
    )

    def send(request):
        seen.append(request)
        if not replies:
            pytest.fail("unexpected retry")
        return replies.pop(0)

    async def mirror(*args, **kwargs):
        return {"data": {"version_name": "v2.0"}}

    real = httpx.AsyncClient
    monkeypatch.setattr(discovery, "request_mirror_resource", mirror)
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(send), **kw),
    )
    return seen, replies, reads


def check(**kwargs):
    return asyncio.run(
        discovery.discover(current_version="1.0", source="GitHub", **kwargs)
    )


@pytest.mark.parametrize("enabled", [False, True])
def test_release_credentials_are_opt_in(monkeypatch, transport, enabled):
    seen, replies, reads = transport
    if enabled:
        monkeypatch.setenv(SWITCH, "1")
    link = "https://example.invalid/package.zip"
    replies.extend(
        [
            httpx.Response(404),
            httpx.Response(
                200,
                json={
                    "assets": [
                        {
                            "name": "March7thAssistant_full.zip",
                            "browser_download_url": link,
                            "digest": "sha256:abc",
                        }
                    ]
                },
            ),
        ]
    )
    result = check()
    assert result.installable and result.candidate.download_url == link
    assert result.candidate.sha256 == "abc"
    assert [r.url.path.split("/")[-1] for r in seen] == ["v2.0", "2.0"]
    assert all(r.url.host == "api.github.com" for r in seen)
    assert all(
        r.headers.get("authorization") == ("Bearer " + FAKE if enabled else None)
        for r in seen
    )
    assert bool(reads) == enabled
    assert all(row == ("AUTO-MAS:HSR:GitHub:public-releases", 1, 0) for row in reads)


@pytest.mark.parametrize("channel", ["stable", "beta"])
@pytest.mark.parametrize("enabled", [False, True])
def test_fallback_respects_auth_mode(monkeypatch, transport, channel, enabled):
    seen, replies, _ = transport

    async def unavailable(*args, **kwargs):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(discovery, "request_mirror_resource", unavailable)
    monkeypatch.setenv(SWITCH, "1" if enabled else "0")
    release = {"tag_name": "v1.0"}
    replies.append(
        httpx.Response(200, json=[release] if channel == "beta" else release)
    )
    assert not check(channel=channel).update_available
    assert len(seen) == 1
    suffix = "?per_page=5" if channel == "beta" else "/latest"
    assert (
        str(seen[0].url)
        == "https://api.github.com/repos/moesnow/March7thAssistant/releases" + suffix
    )
    assert seen[0].headers.get("authorization") == (
        "Bearer " + FAKE if enabled else None
    )


def test_anonymous_redirect_and_unauthorized(transport):
    seen, replies, reads = transport
    replies.extend(
        [
            httpx.Response(302, headers={"Location": "https://example.invalid/"}),
            httpx.Response(401, text=FAKE),
        ]
    )
    with pytest.raises(discovery.UpdateDiscoveryError, match="HTTP 401") as exc:
        check()
    assert not reads and len(seen) == 2
    assert all("authorization" not in request.headers for request in seen)
    assert FAKE not in str(exc.value) and "凭据" not in str(exc.value)


@pytest.mark.parametrize(
    "status,headers,hint",
    [
        (302, {"Location": "https://example.invalid/"}, "重定向"),
        (302, {"Location": "/elsewhere"}, "重定向"),
        (403, {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "-1"}, "稍后"),
        (401, {}, "认证失败"),
        (403, {}, "HTTP 403"),
        (
            403,
            {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1797859758"},
            "21:29:18",
        ),
        (429, {"Retry-After": "23"}, "23 秒"),
        (429, {}, "限流"),
    ],
)
def test_errors_are_safe_and_not_retried(monkeypatch, transport, status, headers, hint):
    seen, replies, _ = transport
    monkeypatch.setenv(SWITCH, "1")
    replies.append(httpx.Response(status, headers=headers, text=FAKE))
    with pytest.raises(discovery.UpdateDiscoveryError, match=hint) as exc:
        check()
    assert FAKE not in str(exc.value)
    assert len(seen) == 1


def test_missing_credentials_stop_before_network(monkeypatch, transport):
    seen, _, _ = transport
    monkeypatch.setenv(SWITCH, "1")

    def missing(*args):
        raise OSError(FAKE)

    monkeypatch.setattr(sys.modules["win32cred"], "CredRead", missing)
    with pytest.raises(discovery.UpdateDiscoveryError, match="凭据") as exc:
        check()
    assert not seen and FAKE not in str(exc.value)


def test_mirror_does_not_read_credentials(monkeypatch, transport):
    seen, replies, reads = transport
    monkeypatch.setenv(SWITCH, "1")
    result = asyncio.run(
        discovery.discover(current_version="1.0", source="MirrorChyan", cdk="fixture")
    )
    assert result.download_authorization_pending
    assert not reads and not seen


@pytest.mark.parametrize(
    "mode,repo", [("yes", "moesnow/March7thAssistant"), ("1", "other/project")]
)
def test_invalid_configuration_stops_before_read(monkeypatch, transport, mode, repo):
    seen, _, reads = transport
    monkeypatch.setenv(SWITCH, mode)
    monkeypatch.setattr(discovery, "GITHUB_REPO", repo)
    with pytest.raises(discovery.UpdateDiscoveryError):
        check()
    assert not seen and not reads


@pytest.mark.parametrize(
    "error,reason",
    [
        (httpx.ConnectTimeout(""), "请求超时"),
        (
            httpx.ProxyError(f"proxy failed https://example.invalid/?q={FAKE}"),
            "proxy failed",
        ),
    ],
)
def test_anonymous_network_error_keeps_diagnostics(
    monkeypatch, transport, error, reason
):
    warnings = []
    monkeypatch.setattr(discovery, "logger", SimpleNamespace(warning=warnings.append))

    async def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr(httpx.MockTransport, "handle_async_request", fail)
    with pytest.raises(discovery.UpdateDiscoveryError) as exc:
        check()
    for text in (str(exc.value), "\n".join(warnings)):
        assert type(error).__name__ in text
        assert reason in text
        assert FAKE not in text


def test_network_error_does_not_retain_secret(monkeypatch, transport):
    monkeypatch.setenv(SWITCH, "1")
    warnings = []
    monkeypatch.setattr(discovery, "logger", SimpleNamespace(warning=warnings.append))

    async def fail(*args, **kwargs):
        raise httpx.ConnectError(FAKE)

    monkeypatch.setattr(httpx.MockTransport, "handle_async_request", fail)
    with pytest.raises(discovery.UpdateDiscoveryError, match="网络错误") as exc:
        check()
    for text in (str(exc.value), "\n".join(warnings)):
        assert "ConnectError" in text
        assert FAKE not in text
    assert exc.value.__context__ is None


def test_default_rate_limit_message(transport):
    seen, replies, reads = transport
    replies.append(httpx.Response(403, headers={"x-ratelimit-remaining": "0"}))
    with pytest.raises(discovery.UpdateDiscoveryError, match="额度耗尽"):
        check()
    assert len(seen) == 1 and not reads


def test_fallback_ignores_drafts(monkeypatch, transport):
    monkeypatch.setenv(SWITCH, "1")
    _, replies, _ = transport

    async def offline(*args, **kwargs):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(discovery, "request_mirror_resource", offline)
    replies.append(
        httpx.Response(
            200,
            json=[
                {"draft": True, "tag_name": "v9.0"},
                {"draft": False, "tag_name": "v1.0"},
            ],
        )
    )
    assert check(channel="beta").latest_version == "v1.0"


def test_fallback_error_does_not_chain_mirror_failure(monkeypatch, transport):
    monkeypatch.setenv(SWITCH, "1")
    _, replies, _ = transport

    async def offline(*args, **kwargs):
        raise httpx.ConnectError(FAKE)

    monkeypatch.setattr(discovery, "request_mirror_resource", offline)
    replies.append(httpx.Response(401))
    with pytest.raises(discovery.UpdateDiscoveryError) as exc:
        check()
    assert exc.value.__context__ is None


@pytest.mark.parametrize("tag", ["../tag", "version?ref=main", "%2f"])
def test_invalid_tag_stops_before_read(monkeypatch, transport, tag):
    monkeypatch.setenv(SWITCH, "1")
    seen, _, reads = transport
    with pytest.raises(discovery.UpdateDiscoveryError):
        asyncio.run(discovery._github_asset(tag, "update.7z", proxy=None))
    assert not seen and not reads
