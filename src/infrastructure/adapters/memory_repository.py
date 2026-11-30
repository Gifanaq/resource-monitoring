from collections import deque
from collections.abc import Callable, Iterable

from src.domain.entities.service import CheckResult, Service, ServiceStatus


class InMemoryServiceRepository:
    def __init__(self, services: Iterable[Service]) -> None:
        self._services = {s.id: s for s in services}
        self._service_ids = {
            service.code: service.id for service in self._services.values()
        }
        self._statuses: dict[int, ServiceStatus] = {}
        self._results: deque[CheckResult] = deque(maxlen=10_000)
        self._last_results: dict[int, CheckResult] = {}

    async def list_services(self) -> list[Service]:
        return list(self._services.values())

    async def list_statuses(
        self,
    ) -> list[tuple[Service, ServiceStatus, CheckResult | None]]:
        return [
            (
                service,
                self._statuses.get(service.id, ServiceStatus(service.id)),
                self._last_results.get(service.id),
            )
            for service in self._services.values()
        ]

    async def get_status(self, service_id: int) -> ServiceStatus:
        return self._statuses.get(service_id, ServiceStatus(service_id))

    async def get_status_by_code(
        self, code: str
    ) -> tuple[Service, ServiceStatus, CheckResult | None] | None:
        service_id = self._service_ids.get(code)
        if service_id is None:
            return None
        return (
            self._services[service_id],
            await self.get_status(service_id),
            await self.get_last_result(service_id),
        )

    async def save_status(self, status: ServiceStatus) -> None:
        self._statuses[status.service_id] = status

    async def add_result(self, result: CheckResult) -> None:
        self._results.append(result)
        self._last_results[result.service_id] = result

    async def get_last_result(self, service_id: int) -> CheckResult | None:
        return self._last_results.get(service_id)

    async def record_check(
        self, result: CheckResult, transition: Callable[[ServiceStatus], ServiceStatus]
    ) -> ServiceStatus:
        status = transition(await self.get_status(result.service_id))
        await self.add_result(result)
        await self.save_status(status)
        return status
