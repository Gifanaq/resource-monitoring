import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from src.application.services.status_calculator import next_status
from src.domain.entities.healthcheck import (
    HealthcheckError,
    HealthcheckResult,
    HealthcheckStatus,
)
from src.domain.entities.service import CheckResult, Service, ServiceStatus, StatusLevel
from src.infrastructure.adapters.healthcheck import (
    MAX_BODY_BYTES,
    HttpHealthcheckChecker,
)

SERVICE = Service(
    1,
    "Schedule",
    "https://demo.test/",
    code="rasp",
    healthcheck_url="https://demo.test/healthcheck",
)


def payload():
    return {
        "schema_version": 1,
        "service_code": "rasp",
        "instance_id": "rasp-test",
        "status": "ok",
        "reported_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "runtime": {"ready": True},
        "checks": [],
        "http": {"window_sec": 300, "requests_completed": 0},
        "capacity": {"workers": {"busy": 1, "capacity": 4}},
    }


def poll(handler, service=SERVICE):
    async def run():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler), follow_redirects=True
        ) as client:
            return await HttpHealthcheckChecker(client, max_age_sec=120).check(service)

    return asyncio.run(run())


def test_unconfigured_healthcheck_does_not_send_request() -> None:
    def unexpected(request):
        pytest.fail(f"Unexpected request to {request.url}")

    assert poll(unexpected, replace(SERVICE, healthcheck_url=None)) is None


def test_healthcheck_preserves_optional_metrics() -> None:
    snapshot = payload()
    result = poll(lambda _: httpx.Response(200, json=snapshot))
    assert result.status is HealthcheckStatus.OK
    assert result.snapshot == snapshot


@pytest.mark.parametrize(
    ("updates", "error"),
    [
        ({"schema_version": 2}, HealthcheckError.UNSUPPORTED_SCHEMA_VERSION),
        ({"service_code": "lk"}, HealthcheckError.SERVICE_CODE_MISMATCH),
        ({"status": "unavailable"}, HealthcheckError.STATUS_CODE_MISMATCH),
        ({"runtime": {"ready": "true"}}, HealthcheckError.INVALID_PAYLOAD),
        ({"reported_at": "2026-12-01T10:00:00"}, HealthcheckError.INVALID_PAYLOAD),
    ],
)
def test_invalid_healthcheck(updates, error) -> None:
    result = poll(lambda _: httpx.Response(200, json=payload() | updates))
    assert result.status is None
    assert result.error is error


def test_stale_healthcheck_preserves_source_timestamp() -> None:
    reported_at = datetime.now(UTC) - timedelta(seconds=121)
    snapshot = payload() | {"reported_at": reported_at.isoformat()}
    result = poll(lambda _: httpx.Response(200, json=snapshot))
    assert result.error is HealthcheckError.STALE_SNAPSHOT
    assert result.reported_at == reported_at


def test_timeout_when_server_stalls() -> None:
    async def stall(_):
        await asyncio.sleep(10)

    result = poll(stall, replace(SERVICE, timeout_sec=0.05))
    assert result.error is HealthcheckError.TIMEOUT


def test_healthcheck_does_not_follow_redirects() -> None:
    def redirect(request):
        assert request.url.path == "/healthcheck"
        return httpx.Response(302, headers={"Location": "/unexpected"})

    result = poll(redirect)
    assert result.error is HealthcheckError.UNEXPECTED_HTTP_STATUS


@pytest.mark.parametrize(
    ("body", "error"),
    [
        (b"not json", HealthcheckError.INVALID_PAYLOAD),
        (b"x" * (MAX_BODY_BYTES + 1), HealthcheckError.RESPONSE_TOO_LARGE),
    ],
)
def test_rejects_bad_response_bodies(body, error) -> None:
    result = poll(lambda _: httpx.Response(200, content=body))
    assert result.error is error


@pytest.mark.parametrize(
    ("success", "health_status", "expected"),
    [
        (True, None, StatusLevel.UNKNOWN),
        (False, None, StatusLevel.YELLOW),
        (False, HealthcheckStatus.DEGRADED, StatusLevel.YELLOW),
        (False, HealthcheckStatus.OK, StatusLevel.YELLOW),
    ],
)
def test_preserves_confirmed_public_http_outcome(success, health_status, expected):
    now = datetime.now(UTC)
    result = CheckResult(
        SERVICE.id,
        now,
        success=success,
        healthcheck=HealthcheckResult(now, status=health_status),
    )
    assert next_status(SERVICE, ServiceStatus(SERVICE.id), result).level is expected


def test_internal_failure_does_not_increment_public_http_failure_count() -> None:
    now = datetime.now(UTC)
    public = CheckResult(SERVICE.id, now, success=True)
    unavailable = HealthcheckResult(now, status=HealthcheckStatus.UNAVAILABLE)
    combined = next_status(
        SERVICE, ServiceStatus(SERVICE.id), replace(public, healthcheck=unavailable)
    )
    assert combined.level is StatusLevel.RED
    assert combined.http_level is StatusLevel.GREEN
    assert combined.consecutive_failures == 0
    assert next_status(SERVICE, combined, public).level is StatusLevel.UNKNOWN
