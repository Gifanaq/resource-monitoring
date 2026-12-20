import re
from typing import Annotated, Self

from pydantic import BaseModel, Field, HttpUrl, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class MonitoredService(BaseModel):
    name: str = Field(min_length=1)
    url: HttpUrl
    healthcheck_url: HttpUrl | None = None
    code: str | None = Field(
        default=None, max_length=253, pattern=r"^[a-z0-9][a-z0-9._-]*$"
    )
    expected_status: int = Field(default=200, ge=100, le=599)
    follow_redirects: bool = True
    timeout_sec: float = Field(default=10.0, gt=0, allow_inf_nan=False)
    slow_response_ms: int = Field(default=2000, gt=0)
    tls_warn_before_days: int = Field(default=14, gt=0, strict=True)

    @property
    def service_code(self) -> str:
        if self.code is not None:
            return self.code
        host = str(self.url.host).lower()
        if host.startswith("["):
            return "ipv6-" + host.strip("[]").replace(":", "-")
        slug = re.sub(r"[^a-z0-9._-]", "-", host)
        return slug.lstrip("._-") or "service"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "tpumon"
    app_env: str = "dev"
    use_postgres: bool = False
    check_interval_sec: Annotated[int, Field(ge=60)] = 60
    services: list[MonitoredService] = []

    @field_validator("services")
    @classmethod
    def unique_service_codes(
        cls: type[Self], services: list[MonitoredService]
    ) -> list[MonitoredService]:
        seen: dict[str, str] = {}
        for service in services:
            code = service.service_code
            if code in seen:
                message = (
                    f"Duplicate service code {code!r} for {seen[code]!r} and "
                    f"{service.name!r}. Set distinct codes in SERVICES."
                )
                raise ValueError(message)
            seen[code] = service.name
        return services


class DatabaseSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    postgres_user: str = Field(min_length=1)
    postgres_password: SecretStr
    postgres_db: str = Field(min_length=1)
    postgres_host: str = "localhost"
    postgres_port: int = Field(default=5432, ge=1, le=65535)


settings = Settings()
