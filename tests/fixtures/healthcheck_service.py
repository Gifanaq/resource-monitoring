from datetime import UTC, datetime, timedelta
from typing import Literal

from fastapi import FastAPI
from fastapi.responses import JSONResponse

type Scenario = Literal["ok", "degraded", "unavailable"]

app = FastAPI()


@app.get("/{scenario}")
def public_page(scenario: Scenario) -> dict[str, str]:
    return {"service": "rasp", "scenario": scenario}


@app.get("/{scenario}/healthcheck")
def healthcheck(scenario: Scenario) -> JSONResponse:
    now = datetime.now(UTC)
    checks: list[dict[str, object]] = []
    if scenario == "degraded":
        checks.append(
            {
                "name": "schedule.data_freshness",
                "status": "degraded",
                "checked_at": now.isoformat(),
                "reason": "data_stale",
                "details": {
                    "data_as_of": (now - timedelta(hours=3)).isoformat(),
                    "max_data_age_sec": 3600,
                },
                "metrics": [{"name": "data_age", "value": 10800, "unit": "s"}],
            }
        )
    if scenario == "unavailable":
        checks.append(
            {
                "name": "storage.read",
                "status": "fail",
                "checked_at": now.isoformat(),
                "reason": "connection_refused",
            }
        )
    return JSONResponse(
        {
            "schema_version": 1,
            "service_code": "rasp",
            "instance_id": "rasp-test",
            "status": scenario,
            "reported_at": now.isoformat(),
            "runtime": {"ready": scenario != "unavailable"},
            "checks": checks,
        },
        status_code=503 if scenario == "unavailable" else 200,
    )
