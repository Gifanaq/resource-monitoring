from collections.abc import Callable
from dataclasses import replace

from pydantic import TypeAdapter
from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import aliased

from src.domain.entities.healthcheck import HealthcheckResult
from src.domain.entities.service import CheckResult, Service, ServiceStatus, StatusLevel
from src.domain.entities.tls import TlsResult, TlsState
from src.infrastructure.db.models import (
    CategoryModel,
    CheckModel,
    CheckResultModel,
    CheckTypeModel,
    HttpCheckSettingsModel,
    ServiceModel,
    ServiceStatusModel,
    StatusLevelModel,
    TlsCheckSettingsModel,
)

type Snapshot = tuple[Service, ServiceStatus, CheckResult | None]

_healthcheck_type = TypeAdapter(HealthcheckResult)


def _status(
    service_id: int, row: ServiceStatusModel | None, level: str | None
) -> ServiceStatus:
    if row is None or level is None:
        return ServiceStatus(service_id)
    return ServiceStatus(
        service_id,
        StatusLevel(level),
        row.consecutive_failures,
        row.consecutive_successes,
        row.changed_at,
        row.last_checked_at,
        StatusLevel(row.http_level) if row.http_level is not None else None,
    )


def _result(
    service: Service, http: CheckResultModel | None, tls: CheckResultModel | None
) -> CheckResult | None:
    if http is None:
        return None
    certificate = TlsResult()
    if tls is not None and tls.tls_state is not None:
        certificate = TlsResult(
            TlsState(tls.tls_state),
            tls.checked_at if tls.tls_state != TlsState.NOT_CHECKED else None,
            tls.tls_expires_at,
            tls.error,
        )
    stored = http.healthcheck
    healthcheck = (
        _healthcheck_type.validate_python(stored["result"])
        if stored is not None
        and service.healthcheck_url is not None
        and stored["target"] == service.healthcheck_url
        else None
    )
    return CheckResult(
        service.id,
        http.checked_at,
        http.success,
        http.status_code,
        http.response_time_ms,
        http.error,
        certificate,
        healthcheck,
    )


class PostgresServiceRepository:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions
        self._services: dict[str, Service] = {}
        self._checks: dict[int, tuple[int, int, str | None]] = {}
        self._status_levels: dict[str, int] = {}
        self._check_types: dict[str, int] = {}

    async def synchronize(self, services: list[Service], interval_sec: int) -> None:
        configured: dict[str, Service] = {}
        checks: dict[int, tuple[int, int, str | None]] = {}
        async with self._sessions.begin() as session:
            await session.execute(
                insert(CategoryModel).values(name="TPUMON").on_conflict_do_nothing()
            )
            category_id = (
                await session.scalars(
                    select(CategoryModel.id)
                    .where(CategoryModel.name == "TPUMON")
                    .with_for_update()
                )
            ).one()
            self._check_types = {
                row.code: row.id
                for row in await session.execute(
                    select(CheckTypeModel.code, CheckTypeModel.id)
                )
            }
            self._status_levels = {
                row.code: row.id
                for row in await session.execute(
                    select(StatusLevelModel.code, StatusLevelModel.id)
                )
            }
            for service in services:
                row = await self._sync_service(session, category_id, service)
                http = await self._sync_check(
                    session, row.id, "http", service, interval_sec
                )
                tls = await self._sync_check(
                    session, row.id, "tls", service, interval_sec
                )
                await session.execute(
                    insert(HttpCheckSettingsModel)
                    .values(
                        check_id=http.id,
                        expected_status=service.expected_status,
                        follow_redirects=service.follow_redirects,
                        slow_response_ms=service.slow_response_ms,
                    )
                    .on_conflict_do_update(
                        index_elements=["check_id"],
                        set_={
                            "expected_status": service.expected_status,
                            "follow_redirects": service.follow_redirects,
                            "slow_response_ms": service.slow_response_ms,
                        },
                    )
                )
                await session.execute(
                    insert(TlsCheckSettingsModel)
                    .values(
                        check_id=tls.id, warn_before_days=service.tls_warn_before_days
                    )
                    .on_conflict_do_update(
                        index_elements=["check_id"],
                        set_={"warn_before_days": service.tls_warn_before_days},
                    )
                )
                configured[service.code] = replace(service, id=row.id)
                checks[row.id] = http.id, tls.id, service.healthcheck_url
            await session.execute(
                update(ServiceModel)
                .where(ServiceModel.is_active, ServiceModel.id.not_in(checks))
                .values(is_active=False)
            )
        self._services = configured
        self._checks = checks

    async def _sync_service(
        self, session: AsyncSession, category_id: int, service: Service
    ) -> ServiceModel:
        row = await session.scalar(
            select(ServiceModel)
            .where(ServiceModel.code == service.code)
            .with_for_update()
        )
        if row is None:
            row = await session.scalar(
                select(ServiceModel)
                .where(ServiceModel.code.is_(None), ServiceModel.name == service.name)
                .with_for_update()
            )
        if row is None:
            row = ServiceModel(category_id=category_id)
            session.add(row)
        row.code = service.code
        row.name = service.name
        row.failure_threshold = service.failure_threshold
        row.recovery_threshold = service.recovery_threshold
        row.is_active = True
        await session.flush()
        return row

    async def _sync_check(
        self,
        session: AsyncSession,
        service_id: int,
        kind: str,
        service: Service,
        interval_sec: int,
    ) -> CheckModel:
        check_type_id = self._check_types[kind]
        active = (
            await session.scalars(
                select(CheckModel)
                .where(
                    CheckModel.service_id == service_id,
                    CheckModel.check_type_id == check_type_id,
                    CheckModel.is_active,
                )
                .order_by(CheckModel.id)
            )
        ).all()
        row = next((check for check in active if check.target == service.url), None)
        if row is None:
            if active and kind == "http":
                await session.execute(
                    delete(ServiceStatusModel).where(
                        ServiceStatusModel.service_id == service_id
                    )
                )
            row = CheckModel(
                service_id=service_id, check_type_id=check_type_id, target=service.url
            )
            session.add(row)
        for check in active:
            if check is not row:
                check.is_active = False
        row.interval_sec = interval_sec
        row.timeout_sec = service.timeout_sec
        await session.flush()
        return row

    async def list_services(self) -> list[Service]:
        return list(self._services.values())

    async def list_statuses(self) -> list[Snapshot]:
        return await self._snapshots(await self.list_services())

    async def get_status_by_code(self, code: str) -> Snapshot | None:
        service = self._services.get(code)
        if service is None:
            return None
        return next(iter(await self._snapshots([service])), None)

    async def _snapshots(self, services: list[Service]) -> list[Snapshot]:
        if not services:
            return []
        tls = aliased(CheckResultModel)
        latest = (
            select(CheckResultModel.id)
            .join(CheckModel, CheckModel.id == CheckResultModel.check_id)
            .where(
                CheckModel.service_id == ServiceModel.id,
                CheckModel.check_type_id == self._check_types["http"],
                CheckModel.is_active,
            )
            .order_by(CheckResultModel.checked_at.desc(), CheckResultModel.id.desc())
            .limit(1)
            .correlate(ServiceModel)
            .scalar_subquery()
        )
        statement = (
            select(
                ServiceModel.id,
                ServiceStatusModel,
                StatusLevelModel.code,
                CheckResultModel,
                tls,
            )
            .select_from(ServiceModel)
            .outerjoin(
                ServiceStatusModel, ServiceStatusModel.service_id == ServiceModel.id
            )
            .outerjoin(
                StatusLevelModel,
                StatusLevelModel.id == ServiceStatusModel.status_level_id,
            )
            .outerjoin(CheckResultModel, CheckResultModel.id == latest)
            .outerjoin(tls, tls.id == CheckResultModel.tls_result_id)
            .where(
                ServiceModel.id.in_([service.id for service in services]),
                ServiceModel.is_active,
            )
        )
        configured = {service.id: service for service in services}
        async with self._sessions() as session:
            rows = {
                service_id: (
                    _status(service_id, row, level),
                    _result(configured[service_id], http, cert),
                )
                for service_id, row, level, http, cert in await session.execute(
                    statement
                )
            }
        return [
            (service, *rows[service.id]) for service in services if service.id in rows
        ]

    async def record_check(
        self, result: CheckResult, transition: Callable[[ServiceStatus], ServiceStatus]
    ) -> ServiceStatus:
        service_id = result.service_id
        http_id, tls_id, healthcheck_target = self._checks[service_id]
        async with self._sessions.begin() as session:
            monitored = (
                await session.scalars(
                    select(ServiceModel)
                    .where(ServiceModel.id == service_id)
                    .with_for_update()
                )
            ).one()
            row, level = (
                await session.execute(
                    select(ServiceStatusModel, StatusLevelModel.code)
                    .join(StatusLevelModel)
                    .where(ServiceStatusModel.service_id == service_id)
                )
            ).one_or_none() or (None, None)
            current = _status(service_id, row, level)
            http_check = await session.get(CheckModel, http_id)
            if (
                not monitored.is_active
                or http_check is None
                or not http_check.is_active
            ):
                return current
            if (
                current.last_checked_at is not None
                and result.checked_at <= current.last_checked_at
            ):
                return current

            status = transition(current)
            certificate = result.tls
            tls_result = CheckResultModel(
                check_id=tls_id,
                checked_at=certificate.checked_at or result.checked_at,
                success=certificate.state != TlsState.ERROR,
                error=certificate.error,
                tls_expires_at=certificate.expires_at,
                tls_state=certificate.state,
            )
            session.add(tls_result)
            await session.flush()
            session.add(
                CheckResultModel(
                    check_id=http_id,
                    checked_at=result.checked_at,
                    success=result.success,
                    status_code=result.status_code,
                    response_time_ms=result.response_time_ms,
                    error=result.error,
                    tls_result_id=tls_result.id,
                    overall_level=status.level,
                    healthcheck=(
                        {
                            "target": healthcheck_target,
                            "result": _healthcheck_type.dump_python(
                                result.healthcheck, mode="json"
                            ),
                        }
                        if result.healthcheck is not None
                        else None
                    ),
                )
            )
            if row is None:
                row = ServiceStatusModel(service_id=service_id)
                session.add(row)
            row.status_level_id = self._status_levels[status.level]
            row.http_level = status.http_level
            row.consecutive_failures = status.consecutive_failures
            row.consecutive_successes = status.consecutive_successes
            row.changed_at = status.changed_at
            row.last_checked_at = status.last_checked_at
        return status
