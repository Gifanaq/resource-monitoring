import asyncio
import math
import os
from collections import deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime
from time import monotonic
from types import SimpleNamespace

from fastapi import FastAPI, Response
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import create_async_engine

DB = os.environ["DATABASE_URL"]
writer = create_async_engine(DB)
pools = {
    n: create_async_engine(DB, pool_size=n, max_overflow=0, pool_timeout=0.25)
    for n in (1, 8)
}
samples = deque()
started = datetime.now(UTC)
state = SimpleNamespace(active=0, waiting=0, size=8, paused=False)
WAIT_LIMIT = 50
WINDOW = 60
MAX_AGE = 120
LIMIT = 150


async def publish() -> None:
    async with writer.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO published VALUES (1, now()) "
                "ON CONFLICT (id) DO UPDATE SET stamp = excluded.stamp"
            )
        )


async def importer() -> None:
    while True:
        await asyncio.sleep(30)
        if not state.paused:
            with suppress(SQLAlchemyError):
                await publish()


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    async with writer.begin() as conn:
        await conn.execute(
            text(
                "CREATE TABLE IF NOT EXISTS published (id integer primary key, "
                "stamp timestamptz not null)"
            )
        )
    await publish()
    task = asyncio.create_task(importer())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        for engine in [writer, *pools.values()]:
            await engine.dispose()


app = FastAPI(lifespan=lifespan)


@app.get("/")
async def home() -> dict[str, str]:
    return {"service": "rasp"}


def trim(now: float) -> None:
    while samples and now - samples[0][0] > WINDOW:
        samples.popleft()


@app.get("/data")
async def read_data() -> object:
    begin = monotonic()
    state.active += 1
    state.waiting += 1
    acquired = None
    success = False
    try:
        async with pools[state.size].connect() as conn:
            acquired = monotonic()
            state.waiting -= 1
            row = await conn.scalar(
                text("SELECT stamp FROM published, pg_sleep(0.08) WHERE id=1")
            )
            success = row is not None
            if success:
                return {"data_as_of": row}
    except SQLAlchemyError:
        pass
    finally:
        end = monotonic()
        if acquired is None:
            state.waiting -= 1
        state.active -= 1
        trim(end)
        samples.append(
            (end, success, (end - begin) * 1000, ((acquired or end) - begin) * 1000)
        )
    return Response(status_code=503)


@app.post("/scenario/{mode}")
async def scenario(mode: str) -> object:
    if mode == "small":
        state.size = 1
    elif mode == "large":
        state.size = 8
    elif mode == "pause":
        state.paused = True
    elif mode == "resume":
        await publish()
        state.paused = False
    else:
        return Response(status_code=404)
    return {"pool": state.size, "paused": state.paused}


def percentile(values: list[float], p: int) -> float | None:
    return sorted(values)[math.ceil(len(values) * p / 100) - 1] if values else None


def latency(values: list[float]) -> dict[str, float | None]:
    return {
        "sample_count": len(values),
        **{f"p{p}": percentile(values, p) for p in (50, 95, 99)},
    }


@app.get("/healthcheck")
async def health(response: Response) -> dict[str, object]:
    begin = monotonic()
    stamp = None
    with suppress(SQLAlchemyError, TimeoutError):
        async with asyncio.timeout(2), writer.connect() as conn:
            stamp = await conn.scalar(text("SELECT stamp FROM published WHERE id=1"))
    now = datetime.now(UTC)
    trim(monotonic())
    ok = [s[2] for s in samples if s[1]]
    errors = [s[2] for s in samples if not s[1]]
    wait = percentile([s[3] for s in samples], 95)
    pressure = bool(
        errors or (wait or 0) > WAIT_LIMIT or (percentile(ok, 95) or 0) > LIMIT
    )
    metrics = [
        {"name": "pool_capacity", "value": state.size, "unit": "connections"},
        {
            "name": "pool_in_use",
            "value": pools[state.size].sync_engine.pool.checkedout(),
            "unit": "connections",
        },
        {"name": "pool_waiters", "value": state.waiting, "unit": "requests"},
    ]
    if wait is not None:
        metrics.append({"name": "pool_wait_p95", "value": wait, "unit": "ms"})
    checks = [
        {
            "name": "storage.read",
            "status": "ok" if stamp else "fail",
            "checked_at": now,
            "duration_ms": (monotonic() - begin) * 1000,
            "reason": None if stamp else "read_failed",
        },
        {
            "name": "storage.pool",
            "status": "degraded" if pressure else "ok",
            "checked_at": now,
            "reason": "request_slow_or_failed" if pressure else None,
            "metrics": metrics,
        },
    ]
    stale = False
    if stamp:
        age = max(0, (now - stamp).total_seconds())
        stale = age > MAX_AGE
        checks.append(
            {
                "name": "schedule.data_freshness",
                "status": "degraded" if stale else "ok",
                "checked_at": now,
                "reason": "data_stale" if stale else None,
                "details": {"data_as_of": stamp, "max_data_age_sec": MAX_AGE},
                "metrics": [{"name": "data_age", "value": age, "unit": "s"}],
            }
        )
    status = "degraded" if stale or pressure else "ok"
    if not stamp:
        response.status_code = 503
        status = "unavailable"
    return {
        "schema_version": 1,
        "service_code": "rasp",
        "instance_id": "lab-01",
        "reported_at": now,
        "runtime": {
            "ready": bool(stamp),
            "started_at": started,
            "uptime_sec": int((now - started).total_seconds()),
        },
        "status": status,
        "checks": checks,
        "capacity": {"measured_at": now, "in_flight_requests": state.active},
        "http": {
            "window_end_at": now,
            "window_sec": WINDOW,
            "requests_completed": len(samples),
            "responses_2xx": len(ok),
            "responses_3xx": 0,
            "responses_4xx": 0,
            "responses_5xx": len(errors),
            "success_latency_ms": latency(ok),
            "server_error_latency_ms": latency(errors),
        },
    }
