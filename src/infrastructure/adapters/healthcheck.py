import asyncio
import json
from datetime import UTC, datetime, timedelta

import httpx
from pydantic import ValidationError

from src.domain.entities.healthcheck import (
    HealthcheckError,
    HealthcheckResult,
    HealthcheckStatus,
)
from src.domain.entities.service import Service
from src.infrastructure.adapters.healthcheck_schema import HealthcheckPayload

MAX_BODY_BYTES = 64 * 1024
RESPONSE_CODES = {
    HealthcheckStatus.OK: httpx.codes.OK,
    HealthcheckStatus.DEGRADED: httpx.codes.OK,
    HealthcheckStatus.UNAVAILABLE: httpx.codes.SERVICE_UNAVAILABLE,
}


class HttpHealthcheckChecker:
    def __init__(self, client: httpx.AsyncClient, max_age_sec: int) -> None:
        self._client = client
        self._max_age = timedelta(seconds=max_age_sec)

    async def check(self, service: Service) -> HealthcheckResult | None:
        if service.healthcheck_url is None:
            return None

        body = bytearray()
        try:
            async with (
                asyncio.timeout(service.timeout_sec),
                self._client.stream(
                    "GET",
                    service.healthcheck_url,
                    follow_redirects=False,
                    timeout=service.timeout_sec,
                    headers={
                        "Accept": "application/json",
                        "Accept-Encoding": "identity",
                    },
                ) as response,
            ):
                if response.status_code not in RESPONSE_CODES.values():
                    return self._failure(HealthcheckError.UNEXPECTED_HTTP_STATUS)
                async for chunk in response.aiter_bytes():
                    if len(body) + len(chunk) > MAX_BODY_BYTES:
                        return self._failure(HealthcheckError.RESPONSE_TOO_LARGE)
                    body.extend(chunk)
        except (TimeoutError, httpx.TimeoutException):
            return self._failure(HealthcheckError.TIMEOUT)
        except httpx.RequestError:
            return self._failure(HealthcheckError.REQUEST_ERROR)

        return self._validate(service, response.status_code, body)

    def _validate(
        self, service: Service, status_code: int, body: bytearray
    ) -> HealthcheckResult:
        checked_at = datetime.now(UTC)
        try:
            payload = HealthcheckPayload.model_validate_json(body)
            snapshot = payload.model_dump(mode="json", exclude_unset=True)
            encoded = json.dumps(snapshot, ensure_ascii=False, allow_nan=False)
            encoded.encode("utf-8")
        except (ValidationError, ValueError):
            return self._failure(HealthcheckError.INVALID_PAYLOAD)
        age = checked_at - payload.reported_at
        if "\\u0000" in encoded or age < -self._max_age:
            return self._failure(HealthcheckError.INVALID_PAYLOAD)
        error = self._contract_error(service, status_code, payload)
        if error is not None:
            return self._failure(error)
        if age > self._max_age:
            return HealthcheckResult(
                checked_at,
                reported_at=payload.reported_at,
                error=HealthcheckError.STALE_SNAPSHOT,
                snapshot=snapshot,
            )
        return HealthcheckResult(
            checked_at,
            status=payload.status,
            reported_at=payload.reported_at,
            snapshot=snapshot,
        )

    @staticmethod
    def _contract_error(
        service: Service, status_code: int, payload: HealthcheckPayload
    ) -> HealthcheckError | None:
        if payload.schema_version != 1:
            return HealthcheckError.UNSUPPORTED_SCHEMA_VERSION
        if payload.service_code != service.code:
            return HealthcheckError.SERVICE_CODE_MISMATCH
        if status_code != RESPONSE_CODES[payload.status]:
            return HealthcheckError.STATUS_CODE_MISMATCH
        return None

    @staticmethod
    def _failure(error: HealthcheckError) -> HealthcheckResult:
        return HealthcheckResult(checked_at=datetime.now(UTC), error=error)
