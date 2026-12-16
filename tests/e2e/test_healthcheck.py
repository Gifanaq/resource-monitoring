from functools import partial
from threading import Event

import httpx
import pytest
from fastapi.testclient import TestClient

from src.core.config import MonitoredService, settings
from src.domain.entities.service import CheckResult, ServiceStatus
from src.infrastructure.adapters.memory_repository import InMemoryServiceRepository
from src.main import create_app
from tests.fixtures.healthcheck_service import app as demo_service


@pytest.mark.parametrize(
    ("scenario", "status"),
    [("ok", "GREEN"), ("degraded", "YELLOW"), ("unavailable", "RED")],
)
def test_background_cycle_combines_public_http_and_healthcheck(
    monkeypatch: pytest.MonkeyPatch, scenario: str, status: str
) -> None:
    completed = Event()
    requests: list[str] = []
    original_record = InMemoryServiceRepository.record_check
    transport = httpx.ASGITransport(app=demo_service)

    async def record(
        repository: InMemoryServiceRepository, result: CheckResult, transition
    ) -> ServiceStatus:
        calculated = await original_record(repository, result, transition)
        completed.set()
        return calculated

    async def capture_request(request: httpx.Request) -> None:
        requests.append(request.url.path)

    monkeypatch.setattr(InMemoryServiceRepository, "record_check", record)
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        partial(
            httpx.AsyncClient,
            transport=transport,
            event_hooks={"request": [capture_request]},
        ),
    )
    monkeypatch.setattr(settings, "use_postgres", False)
    monkeypatch.setattr(
        settings,
        "services",
        [
            MonitoredService(
                code="rasp",
                name="Schedule",
                url=f"http://demo.test/{scenario}",
                healthcheck_url=f"http://demo.test/{scenario}/healthcheck",
            ),
        ],
    )

    with TestClient(create_app()) as client:
        assert completed.wait(timeout=5)
        item = client.get("/services/rasp").json()
        assert client.get("/services").json() == [item]

    assert sorted(requests) == [f"/{scenario}", f"/{scenario}/healthcheck"]
    assert item["status_code"] == 200
    assert item["status"] == status
    summary = item["healthcheck"]
    assert summary == {
        "status": scenario,
        "reported_at": summary["reported_at"],
        "checked_at": summary["checked_at"],
        "error": None,
    }
    assert summary["reported_at"]
    assert summary["checked_at"]
