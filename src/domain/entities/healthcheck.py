from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class HealthcheckStatus(StrEnum):
    OK = "ok"
    DEGRADED = "degraded"
    UNAVAILABLE = "unavailable"


class HealthcheckError(StrEnum):
    TIMEOUT = "timeout"
    REQUEST_ERROR = "request_error"
    UNEXPECTED_HTTP_STATUS = "unexpected_http_status"
    RESPONSE_TOO_LARGE = "response_too_large"
    INVALID_PAYLOAD = "invalid_payload"
    UNSUPPORTED_SCHEMA_VERSION = "unsupported_schema_version"
    SERVICE_CODE_MISMATCH = "service_code_mismatch"
    STATUS_CODE_MISMATCH = "status_code_mismatch"
    STALE_SNAPSHOT = "stale_snapshot"


@dataclass(frozen=True, slots=True)
class HealthcheckResult:
    checked_at: datetime
    status: HealthcheckStatus | None = None
    reported_at: datetime | None = None
    error: HealthcheckError | None = None
    snapshot: dict[str, object] | None = None
