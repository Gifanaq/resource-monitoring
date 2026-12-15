from src.domain.entities.healthcheck import HealthcheckStatus
from src.domain.entities.service import (
    CheckResult,
    Service,
    ServiceStatus,
    StatusLevel,
)


def next_status(
    service: Service, current: ServiceStatus, result: CheckResult
) -> ServiceStatus:
    if result.success:
        failures, successes = 0, current.consecutive_successes + 1
    else:
        failures, successes = current.consecutive_failures + 1, 0
    http_level = _http_level(
        service, current.http_level or current.level, result, failures, successes
    )
    level = _combined_level(service, result, http_level)
    changed_at = result.checked_at if level != current.level else current.changed_at
    return ServiceStatus(
        service.id,
        level,
        failures,
        successes,
        changed_at,
        result.checked_at,
        http_level if service.healthcheck_url is not None else None,
    )


def _combined_level(
    service: Service, result: CheckResult, http_level: StatusLevel
) -> StatusLevel:
    if service.healthcheck_url is None:
        return http_level
    status = result.healthcheck.status if result.healthcheck is not None else None
    if status is HealthcheckStatus.UNAVAILABLE:
        return StatusLevel.RED
    if http_level is not StatusLevel.GREEN:
        return http_level
    if status is None:
        return StatusLevel.UNKNOWN
    if status is HealthcheckStatus.DEGRADED:
        return StatusLevel.YELLOW
    return StatusLevel.GREEN


def _http_level(
    service: Service,
    previous: StatusLevel,
    result: CheckResult,
    failures: int,
    successes: int,
) -> StatusLevel:
    if failures >= service.failure_threshold:
        return StatusLevel.RED
    if not result.success:
        return StatusLevel.RED if previous is StatusLevel.RED else StatusLevel.YELLOW
    degraded = previous in (StatusLevel.RED, StatusLevel.YELLOW)
    if degraded and successes < service.recovery_threshold:
        return previous
    slow = (
        result.response_time_ms is not None
        and result.response_time_ms > service.slow_response_ms
    )
    return StatusLevel.YELLOW if slow else StatusLevel.GREEN
