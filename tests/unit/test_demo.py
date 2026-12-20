import asyncio
import importlib
import json
from datetime import UTC, datetime, timedelta
from typing import Self

import pytest
from fastapi import Response
from fastapi.encoders import jsonable_encoder

from src.infrastructure.adapters.healthcheck_schema import HealthcheckPayload


@pytest.fixture
def lab(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://localhost/demo")
    module = importlib.import_module("demo.application.lab")
    monkeypatch.setattr(module, "samples", module.samples.copy())
    return module


def test_window_counts_and_percentiles(lab):
    assert lab.latency([]) == dict.fromkeys(["p50", "p95", "p99"]) | {"sample_count": 0}
    assert lab.percentile(list(range(100, 0, -1)), 95) == 95
    lab.samples.extend([(0, True, 5, 1), (58, False, 255, 250)])
    lab.trim(61)
    assert list(lab.samples) == [(58, False, 255, 250)]


@pytest.mark.parametrize(
    ("age", "status", "code"),
    [(30, "ok", 200), (121, "degraded", 200), (None, "unavailable", 503)],
)
def test_lab_contract(lab, monkeypatch, age, status, code):
    class Source:
        def connect(self):
            return self

        async def __aenter__(self) -> Self:
            return self

        async def __aexit__(self, *_args: object) -> None:
            pass

        async def scalar(self, _query):
            if age is None:
                return None
            return datetime.now(UTC) - timedelta(seconds=age)

    monkeypatch.setattr(lab, "writer", Source())
    response = Response()
    body = jsonable_encoder(asyncio.run(lab.health(response)))
    payload = HealthcheckPayload.model_validate_json(json.dumps(body))
    assert response.status_code == code
    assert payload.status == status
    if age == 121:
        assert payload.checks[-1].reason == "data_stale"
