from typing import Annotated, cast

from fastapi import APIRouter, Depends, HTTPException, Request

from src.application.services.monitoring import MonitoringService
from src.domain.entities.service import CheckResult, Service, ServiceStatus
from src.domain.entities.tls import TlsResult
from src.presentation.api.schemas.service import HealthcheckOut, ServiceStatusOut

router = APIRouter(tags=["services"])
SERVICE_PATH = "/services/{service}"


def get_monitoring(request: Request) -> MonitoringService:
    return cast("MonitoringService", request.app.state.monitoring)


def _status_out(
    service: Service, status: ServiceStatus, result: CheckResult | None
) -> ServiceStatusOut:
    healthcheck = result.healthcheck if result is not None else None
    return ServiceStatusOut(
        id=service.id,
        code=service.code,
        name=service.name,
        url=service.url,
        status=status.level,
        changed_at=status.changed_at,
        last_checked_at=status.last_checked_at,
        status_code=result.status_code if result else None,
        response_time_ms=result.response_time_ms if result else None,
        error=result.error if result else None,
        tls=result.tls if result else TlsResult(),
        healthcheck=(
            HealthcheckOut(
                status=healthcheck.status,
                checked_at=healthcheck.checked_at,
                reported_at=healthcheck.reported_at,
                error=healthcheck.error,
            )
            if healthcheck is not None
            else None
        ),
    )


@router.get("/services")
async def list_services(
    monitoring: Annotated[MonitoringService, Depends(get_monitoring)],
) -> list[ServiceStatusOut]:
    return [_status_out(*item) for item in await monitoring.list_statuses()]


@router.get(SERVICE_PATH, responses={404: {"description": "Service not found"}})
async def get_service(
    service: str,
    monitoring: Annotated[MonitoringService, Depends(get_monitoring)],
) -> ServiceStatusOut:
    item = await monitoring.get_status_by_code(service)
    if item is None:
        raise HTTPException(status_code=404, detail="Service not found")
    return _status_out(*item)
