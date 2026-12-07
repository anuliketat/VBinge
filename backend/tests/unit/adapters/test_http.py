import httpx
import pytest
import respx

from vbinge.adapters.errors import CircuitOpen, CredentialInvalid, NotFound, RateLimited, UpstreamUnavailable
from vbinge.adapters.http import CircuitBreaker, SourceClient

BASE = "https://example.test"


def make(**kw):
    sleeps: list[float] = []

    async def fake_sleep(s: float) -> None:
        sleeps.append(s)

    c = SourceClient("t", BASE, sleep=fake_sleep, rate_per_s=1000, burst=1000, **kw)
    return c, sleeps


@respx.mock
async def test_retries_5xx_then_succeeds():
    route = respx.get(f"{BASE}/x").mock(
        side_effect=[httpx.Response(503), httpx.Response(502), httpx.Response(200, json={"ok": 1})]
    )
    c, sleeps = make()
    assert await c.get_json("/x") == {"ok": 1}
    assert route.call_count == 3 and len(sleeps) == 2
    assert c.usage.errors == 2


@respx.mock
async def test_429_honours_retry_after():
    respx.get(f"{BASE}/x").mock(
        side_effect=[httpx.Response(429, headers={"Retry-After": "7"}), httpx.Response(200, json={})]
    )
    c, sleeps = make()
    await c.get_json("/x")
    assert sleeps == [7.0] and c.usage.rate_limited == 1


@respx.mock
async def test_429_exhausts_into_rate_limited():
    respx.get(f"{BASE}/x").mock(return_value=httpx.Response(429))
    c, _ = make(max_retries=2)
    with pytest.raises(RateLimited):
        await c.get("/x")


@respx.mock
@pytest.mark.parametrize("status", [401, 403])
async def test_auth_failure_stops_without_retry_and_notifies(status):
    route = respx.get(f"{BASE}/x").mock(return_value=httpx.Response(status))
    seen: list[str] = []
    c, sleeps = make(on_credential_invalid=seen.append)
    with pytest.raises(CredentialInvalid):
        await c.get("/x")
    assert route.call_count == 1 and not sleeps and seen == ["t"]


@respx.mock
async def test_404_is_not_retried():
    route = respx.get(f"{BASE}/x").mock(return_value=httpx.Response(404))
    c, _ = make()
    with pytest.raises(NotFound):
        await c.get("/x")
    assert route.call_count == 1


@respx.mock
async def test_transport_error_retried_then_unavailable():
    respx.get(f"{BASE}/x").mock(side_effect=httpx.ConnectError("boom"))
    c, _ = make(max_retries=1)
    with pytest.raises(UpstreamUnavailable):
        await c.get("/x")


@respx.mock
async def test_non_json_is_unavailable():
    respx.get(f"{BASE}/x").mock(return_value=httpx.Response(200, text="<html>"))
    c, _ = make()
    with pytest.raises(UpstreamUnavailable):
        await c.get_json("/x")


@respx.mock
async def test_circuit_opens_after_threshold_and_recovers():
    now = [0.0]
    breaker = CircuitBreaker(threshold=2, cooldown_s=30, clock=lambda: now[0])
    route = respx.get(f"{BASE}/x").mock(return_value=httpx.Response(500))
    c, _ = make(max_retries=0, breaker=breaker)
    for _ in range(2):
        with pytest.raises(UpstreamUnavailable):
            await c.get("/x")
    calls = route.call_count
    with pytest.raises(CircuitOpen):
        await c.get("/x")
    assert route.call_count == calls  # fail fast, no request
    now[0] = 31
    route.mock(return_value=httpx.Response(200, json={}))
    await c.get("/x")  # half-open probe succeeds
    assert breaker.opened_at is None
