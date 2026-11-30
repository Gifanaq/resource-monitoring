from collections.abc import Callable
from typing import Protocol

from src.domain.entities.service import CheckResult, Service, ServiceStatus


class ServiceRepository(Protocol):
    async def list_services(self) -> list[Service]: ...

    async def list_statuses(
        self,
    ) -> list[tuple[Service, ServiceStatus, CheckResult | None]]: ...

    async def get_status_by_code(
        self, code: str
    ) -> tuple[Service, ServiceStatus, CheckResult | None] | None: ...

    async def record_check(
        self, result: CheckResult, transition: Callable[[ServiceStatus], ServiceStatus]
    ) -> ServiceStatus: ...
