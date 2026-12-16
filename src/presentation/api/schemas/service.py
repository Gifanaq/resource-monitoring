from datetime import datetime

from pydantic import BaseModel, Field

from src.domain.entities.healthcheck import HealthcheckError, HealthcheckStatus
from src.domain.entities.service import StatusLevel
from src.domain.entities.tls import TlsResult


class HealthcheckOut(BaseModel):
    status: HealthcheckStatus | None
    checked_at: datetime
    reported_at: datetime | None
    error: HealthcheckError | None


class ServiceStatusOut(BaseModel):
    id: int
    code: str
    name: str
    url: str
    status: StatusLevel
    changed_at: datetime | None
    last_checked_at: datetime | None
    status_code: int | None
    response_time_ms: int | None
    tls: TlsResult
    error: str | None
    healthcheck: HealthcheckOut | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
