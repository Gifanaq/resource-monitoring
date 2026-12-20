import asyncio
import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import psycopg
import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from psycopg import sql
from sqlalchemy import create_engine as create_sync_engine
from sqlalchemy import func, insert, inspect, make_url, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

from src.application.services.status_calculator import next_status
from src.core.config import DatabaseSettings
from src.domain.entities.healthcheck import (
    HealthcheckError,
    HealthcheckResult,
    HealthcheckStatus,
)
from src.domain.entities.service import CheckResult, Service, ServiceStatus, StatusLevel
from src.domain.entities.tls import TlsResult, TlsState
from src.infrastructure.db.models import (
    Base,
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
from src.infrastructure.db.repositories.services import PostgresServiceRepository
from src.infrastructure.db.session import create_engine, create_session_factory


@pytest.fixture
def database():
    address = os.environ.get("TPUMON_TEST_DATABASE_URL")
    if not address:
        pytest.skip("TPUMON_TEST_DATABASE_URL is required for PostgreSQL tests")
    admin_url = make_url(address)
    name = "tpumon_test_" + uuid4().hex
    dsn = admin_url.set(drivername="postgresql").render_as_string(hide_password=False)
    with psycopg.connect(dsn, autocommit=True) as connection:
        connection.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    url = admin_url.set(database=name, drivername="postgresql+psycopg")
    engine = create_sync_engine(url)
    try:
        yield url, engine
    finally:
        engine.dispose()
        with psycopg.connect(dsn, autocommit=True) as connection:
            connection.execute(
                sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name))
            )


def migrate(engine, target):
    config = Config("alembic.ini")
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        if target == "base":
            command.downgrade(config, target)
        else:
            command.upgrade(config, target)


@pytest.fixture
def migrated_database(database):
    url, engine = database
    migrate(engine, "head")
    return url, engine


def test_upgrade_matches_metadata_and_downgrade_is_reversible(migrated_database):
    _, engine = migrated_database
    expected = set(Base.metadata.tables)
    assert len(expected) == 9
    assert set(inspect(engine).get_table_names()) == expected | {"alembic_version"}
    with engine.connect() as connection:
        assert (
            compare_metadata(MigrationContext.configure(connection), Base.metadata)
            == []
        )
        assert set(connection.scalars(select(CheckTypeModel.code))) == {
            "http",
            "tls",
            "tcp",
        }
        assert set(connection.scalars(select(StatusLevelModel.code))) == {
            "UNKNOWN",
            "GREEN",
            "YELLOW",
            "RED",
        }
    indexes = inspect(engine).get_indexes("check_results")
    index = next(
        item
        for item in indexes
        if item["name"] == "ix_check_results_check_id_checked_at"
    )
    assert index["column_names"] == ["check_id", "checked_at"]
    assert index["column_sorting"]["checked_at"] == ("desc",)
    migrate(engine, "base")
    assert set(inspect(engine).get_table_names()) == {"alembic_version"}
    migrate(engine, "head")
    with engine.connect() as connection:
        assert (
            compare_metadata(MigrationContext.configure(connection), Base.metadata)
            == []
        )


def test_async_orm_stores_http_tls_and_status(migrated_database):
    url, _ = migrated_database

    async def run():
        settings = DatabaseSettings(
            _env_file=None,
            postgres_user=url.username,
            postgres_password=url.password or "",
            postgres_db=url.database,
            postgres_host=url.host,
            postgres_port=url.port,
        )
        engine = create_engine(settings)
        factory = create_session_factory(engine)
        now = datetime.now(UTC)
        try:
            async with factory.begin() as session:
                category = CategoryModel(name="TPU")
                session.add(category)
                await session.flush()
                service = ServiceModel(category_id=category.id, name="demo")
                session.add(service)
                await session.flush()
                http = CheckModel(
                    service_id=service.id,
                    check_type_id=1,
                    target="https://example.org",
                    timeout_sec=0.5,
                )
                tls = CheckModel(
                    service_id=service.id, check_type_id=2, target="https://example.org"
                )
                session.add_all([http, tls])
                await session.flush()
                session.add_all(
                    [
                        HttpCheckSettingsModel(
                            check_id=http.id, follow_redirects=False
                        ),
                        TlsCheckSettingsModel(check_id=tls.id),
                        CheckResultModel(
                            check_id=http.id,
                            checked_at=now,
                            success=True,
                            status_code=200,
                            response_time_ms=42,
                        ),
                        CheckResultModel(
                            check_id=tls.id,
                            checked_at=now,
                            success=True,
                            tls_expires_at=now + timedelta(days=30),
                        ),
                        ServiceStatusModel(
                            service_id=service.id,
                            status_level_id=2,
                            last_checked_at=now,
                        ),
                    ]
                )
            async with factory() as session:
                check = await session.get(CheckModel, http.id)
                assert check.timeout_sec == 0.5
                http_settings = await session.get(HttpCheckSettingsModel, http.id)
                assert not http_settings.follow_redirects
                tls_settings = await session.get(TlsCheckSettingsModel, tls.id)
                assert tls_settings.warn_before_days == 14
                result = await session.scalar(
                    select(CheckResultModel).where(CheckResultModel.check_id == tls.id)
                )
                assert result.tls_expires_at == now + timedelta(days=30)
                status = await session.get(ServiceStatusModel, service.id)
                assert status.last_checked_at == now
                assert status.changed_at is None
                assert status.consecutive_failures == 0
        finally:
            await engine.dispose()

    asyncio.run(run())


@pytest.mark.parametrize(
    "invalid",
    [
        "threshold",
        "timeout",
        "infinite_timeout",
        "foreign_key",
        "unique",
        "http_status",
        "tls_threshold",
        "counter",
    ],
)
def test_database_rejects_invalid_monitoring_data(migrated_database, invalid):
    _, engine = migrated_database
    with engine.begin() as connection:
        category_id = connection.scalar(
            insert(CategoryModel).values(name="TPU").returning(CategoryModel.id)
        )
        service_id = connection.scalar(
            insert(ServiceModel)
            .values(category_id=category_id, name="demo")
            .returning(ServiceModel.id)
        )
        check_id = connection.scalar(
            insert(CheckModel)
            .values(
                service_id=service_id, check_type_id=1, target="https://example.org"
            )
            .returning(CheckModel.id)
        )
    statements = {
        "threshold": insert(ServiceModel).values(
            category_id=category_id, name="bad", failure_threshold=0
        ),
        "timeout": insert(CheckModel).values(
            service_id=service_id, check_type_id=1, target="x", timeout_sec=0
        ),
        "infinite_timeout": insert(CheckModel).values(
            service_id=service_id, check_type_id=1, target="x", timeout_sec=float("inf")
        ),
        "foreign_key": insert(CheckModel).values(
            service_id=service_id, check_type_id=999, target="x"
        ),
        "unique": insert(CategoryModel).values(name="TPU"),
        "http_status": insert(HttpCheckSettingsModel).values(
            check_id=check_id, expected_status=600
        ),
        "tls_threshold": insert(TlsCheckSettingsModel).values(
            check_id=check_id, warn_before_days=0
        ),
        "counter": insert(ServiceStatusModel).values(
            service_id=service_id, status_level_id=1, consecutive_successes=-1
        ),
    }
    with pytest.raises(IntegrityError), engine.begin() as connection:
        connection.execute(statements[invalid])


def test_postgres_preserves_snapshot_history_and_hysteresis(migrated_database):
    url, engine = migrated_database
    checked_at = datetime(2026, 11, 30, tzinfo=UTC)
    rasp = Service(1, "Расписание", "https://rasp.example.org/", code="rasp")
    lk = Service(2, "Личный кабинет", "https://lk.example.org/", code="lk")

    async def run():
        async_engine = create_async_engine(url)
        try:
            factory = create_session_factory(async_engine)
            repository = PostgresServiceRepository(factory)
            await repository.synchronize([rasp, lk], 60)
            snapshot = await repository.get_status_by_code("rasp")
            assert snapshot is not None
            service = snapshot[0]
            assert snapshot[1:] == (ServiceStatus(service.id), None)
            for cycle in range(2):
                current_time = checked_at + timedelta(minutes=cycle)
                result = CheckResult(
                    service.id,
                    current_time,
                    success=False,
                    status_code=503,
                    tls=TlsResult(TlsState.ERROR, current_time, error="TimeoutError"),
                )
                status = await repository.record_check(
                    result,
                    lambda current, result=result: next_status(
                        service, current, result
                    ),
                )
            assert (status.level, status.consecutive_failures) == (
                StatusLevel.YELLOW,
                2,
            )

            restarted = PostgresServiceRepository(factory)
            await restarted.synchronize([lk, rasp], 60)
            assert [item[0].code for item in await restarted.list_statuses()] == [
                "lk",
                "rasp",
            ]
            assert await restarted.get_status_by_code("rasp") == (
                service,
                status,
                result,
            )
            invalid = CheckResult(
                service.id,
                checked_at + timedelta(minutes=2),
                success=False,
                status_code=700,
            )
            with pytest.raises(IntegrityError):
                await restarted.record_check(
                    invalid, lambda current: next_status(service, current, invalid)
                )
            assert await restarted.get_status_by_code("rasp") == (
                service,
                status,
                result,
            )

            third = CheckResult(
                service.id,
                checked_at + timedelta(minutes=2),
                success=False,
                status_code=503,
            )
            red = await restarted.record_check(
                third, lambda current: next_status(service, current, third)
            )
            assert (red.level, red.consecutive_failures) == (StatusLevel.RED, 3)
            assert await restarted.get_status_by_code("rasp") == (service, red, third)
            await restarted.synchronize([lk], 60)
            assert await restarted.get_status_by_code("rasp") is None
            assert [item.code for item in await restarted.list_services()] == ["lk"]
            await restarted.synchronize([lk, rasp], 60)
            assert await restarted.get_status_by_code("rasp") == (service, red, third)
        finally:
            await async_engine.dispose()

    asyncio.run(run())
    with engine.connect() as connection:
        assert (
            connection.scalar(select(func.count()).select_from(CheckResultModel)) == 6
        )


@pytest.mark.parametrize("old_revision", ["0001", "0002"])
def test_persistent_api_migration_preserves_legacy_http_result(database, old_revision):
    url, engine = database
    migrate(engine, old_revision)
    checked_at = datetime(2026, 11, 30, tzinfo=UTC)
    with engine.begin() as connection:
        category_id = connection.scalar(
            insert(CategoryModel).values(name="TPU").returning(CategoryModel.id)
        )
        service_id = connection.scalar(
            text(
                "INSERT INTO services (category_id, name) "
                "VALUES (:id, 'Schedule') RETURNING id"
            ),
            {"id": category_id},
        )
        check_id = connection.scalar(
            insert(CheckModel)
            .values(
                service_id=service_id, check_type_id=1, target="https://example.org/"
            )
            .returning(CheckModel.id)
        )
        connection.execute(
            text(
                "INSERT INTO check_results (check_id, checked_at, success, "
                "status_code) VALUES (:id, :checked_at, true, 200)"
            ),
            {"id": check_id, "checked_at": checked_at},
        )
        connection.execute(
            insert(ServiceStatusModel).values(
                service_id=service_id,
                status_level_id=2,
                last_checked_at=checked_at,
            )
        )
    migrate(engine, "head")

    async def run():
        async_engine = create_async_engine(url)
        try:
            repository = PostgresServiceRepository(create_session_factory(async_engine))
            await repository.synchronize(
                [Service(1, "Schedule", "https://example.org/", code="rasp")], 60
            )
            snapshot = await repository.get_status_by_code("rasp")
            assert snapshot is not None
            service, status, result = snapshot
            assert service.id == service_id
            assert status.level == StatusLevel.GREEN
            assert result == CheckResult(
                service.id, checked_at, success=True, status_code=200
            )
        finally:
            await async_engine.dispose()

    asyncio.run(run())


def test_postgres_preserves_healthcheck_snapshot_and_failed_poll(migrated_database):
    url, engine = migrated_database
    configured_service = Service(
        1,
        "Schedule",
        "https://example.org/",
        code="rasp",
        healthcheck_url="https://example.org/healthcheck",
    )
    now = datetime.now(UTC)
    healthy_snapshot = HealthcheckResult(
        checked_at=now,
        status=HealthcheckStatus.OK,
        reported_at=now,
        snapshot={
            "schema_version": 1,
            "service_code": "rasp",
            "instance_id": "rasp-test",
            "runtime": {"ready": True},
            "status": "ok",
            "reported_at": now.isoformat(),
            "checks": [],
        },
    )
    failed_poll = HealthcheckResult(
        checked_at=now + timedelta(minutes=1), error=HealthcheckError.TIMEOUT
    )

    async def run():
        async_engine = create_async_engine(url)
        try:
            sessions = create_session_factory(async_engine)
            repository = PostgresServiceRepository(sessions)
            await repository.synchronize([configured_service], 60)
            (service,) = await repository.list_services()
            result = CheckResult(
                service.id,
                now,
                success=True,
                status_code=200,
                healthcheck=healthy_snapshot,
            )
            state = await repository.record_check(
                result, lambda current: next_status(service, current, result)
            )
            assert state.level is StatusLevel.GREEN
            restarted = PostgresServiceRepository(sessions)
            await restarted.synchronize([configured_service], 60)
            assert await restarted.get_status_by_code("rasp") == (
                service,
                state,
                result,
            )

            failed_result = CheckResult(
                service.id,
                failed_poll.checked_at,
                success=True,
                status_code=200,
                healthcheck=failed_poll,
            )
            state = await restarted.record_check(
                failed_result,
                lambda current: next_status(service, current, failed_result),
            )
            assert state.level is StatusLevel.UNKNOWN
            assert state.http_level is StatusLevel.GREEN
            assert await restarted.get_status_by_code("rasp") == (
                service,
                state,
                failed_result,
            )
        finally:
            await async_engine.dispose()

    asyncio.run(run())
    with engine.connect() as connection:
        levels = connection.scalars(
            select(CheckResultModel.overall_level)
            .where(CheckResultModel.healthcheck.is_not(None))
            .order_by(CheckResultModel.checked_at)
        ).all()
        assert levels == ["GREEN", "UNKNOWN"]
        saved = connection.scalars(
            select(CheckResultModel.healthcheck)
            .where(CheckResultModel.healthcheck.is_not(None))
            .order_by(CheckResultModel.checked_at)
        ).all()
    assert len(saved) == 2
    assert saved[0]["result"]["snapshot"] == healthy_snapshot.snapshot
    assert saved[1]["result"]["error"] == "timeout"


def test_history_upgrade_keeps_legacy_results_unknown(database):
    _, engine = database
    migrate(engine, "0003")
    with engine.begin() as conn:
        conn.execute(insert(CategoryModel).values(id=1, name="demo"))
        conn.execute(insert(ServiceModel).values(id=1, category_id=1, name="rasp"))
        conn.execute(
            insert(CheckModel).values(
                id=1, service_id=1, check_type_id=1, target="https://example.org"
            )
        )
        conn.execute(
            text(
                "INSERT INTO check_results (check_id, checked_at, success, status_code)"
                " VALUES (1, now(), true, 200)"
            )
        )
    migrate(engine, "head")
    with engine.connect() as conn:
        assert conn.execute(
            select(CheckResultModel.status_code, CheckResultModel.overall_level)
        ).one() == (200, None)
