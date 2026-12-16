from typing import Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    NonNegativeFloat,
    NonNegativeInt,
    PositiveInt,
)

from src.domain.entities.healthcheck import HealthcheckStatus


class ContractModel(BaseModel):
    model_config = ConfigDict(strict=True, allow_inf_nan=False)


class Runtime(ContractModel):
    ready: bool
    release: str | None = None
    started_at: AwareDatetime | None = None
    uptime_sec: NonNegativeInt | None = None


class Latency(ContractModel):
    sample_count: NonNegativeInt | None = None
    p50: NonNegativeFloat | None = None
    p95: NonNegativeFloat | None = None
    p99: NonNegativeFloat | None = None


class HttpMetrics(ContractModel):
    window_end_at: AwareDatetime | None = None
    window_sec: PositiveInt | None = None
    requests_completed: NonNegativeInt | None = None
    responses_2xx: NonNegativeInt | None = None
    responses_3xx: NonNegativeInt | None = None
    responses_4xx: NonNegativeInt | None = None
    responses_5xx: NonNegativeInt | None = None
    success_latency_ms: Latency | None = None
    server_error_latency_ms: Latency | None = None


class Workers(ContractModel):
    busy: NonNegativeInt | None = None
    capacity: NonNegativeInt | None = None
    queued_jobs: NonNegativeInt | None = None


class Memory(ContractModel):
    used_bytes: NonNegativeInt | None = None
    limit_bytes: NonNegativeInt | None = None


class Cpu(ContractModel):
    window_sec: PositiveInt | None = None
    used_cores: NonNegativeFloat | None = None
    limit_cores: NonNegativeFloat | None = None


class Capacity(ContractModel):
    measured_at: AwareDatetime | None = None
    in_flight_requests: NonNegativeInt | None = None
    workers: Workers | None = None
    container_memory: Memory | None = None
    container_cpu: Cpu | None = None


class Metric(ContractModel):
    name: str = Field(min_length=1)
    value: int | float
    unit: str = Field(min_length=1)


class Check(ContractModel):
    name: str = Field(min_length=1)
    status: Literal["ok", "degraded", "fail"]
    checked_at: AwareDatetime
    duration_ms: NonNegativeFloat | None = None
    reason: str | None = None
    details: dict[str, JsonValue] | None = None
    metrics: list[Metric] | None = None


class HealthcheckPayload(ContractModel):
    schema_version: int
    service_code: str = Field(min_length=1)
    instance_id: str = Field(min_length=1)
    status: HealthcheckStatus
    reported_at: AwareDatetime
    runtime: Runtime
    checks: list[Check]
    http: HttpMetrics | None = None
    capacity: Capacity | None = None
