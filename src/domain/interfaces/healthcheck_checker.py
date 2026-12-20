from typing import Protocol

from src.domain.entities.healthcheck import HealthcheckResult
from src.domain.entities.service import Service


class HealthcheckChecker(Protocol):
    async def check(self, service: Service) -> HealthcheckResult | None: ...
