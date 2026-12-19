import json
from datetime import date
from pathlib import Path

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from feishu_ops.application.batches import BatchService
from feishu_ops.config import Settings
from feishu_ops.delivery.alerts import AlertDispatcher
from feishu_ops.domain.enums import FileType
from feishu_ops.extractors.image import ImageExtractionResult, VisionField
from feishu_ops.main import create_app
from feishu_ops.persistence.models import Base
from feishu_ops.validation.normalizer import normalize_batch
from feishu_ops.validation.rules import validate_analysis

ROOT = Path(__file__).parents[2]
FIXTURE = ROOT / "tests" / "integration" / "fixtures" / "feishu_events" / "receive_text.json"


def session_factory():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)

    def factory() -> Session:
        return Session(engine)

    return factory


@pytest.mark.asyncio
async def test_acceptance_duplicate_event() -> None:
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    enqueued: list[str] = []
    app = create_app(
        Settings(feishu_event_encrypt_key=""),
        session_factory(),
        lambda event: enqueued.append(event.message_id),
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        first = await client.post("/feishu/events", json=payload)
        second = await client.post("/feishu/events", json=payload)

    assert first.status_code == 200
    assert second.status_code == 200
    assert enqueued == ["message-fixture-1"]


def test_acceptance_missing_files() -> None:
    service = BatchService(session_factory())
    service.create_batch("batch-1", "tenant-1", "chat-1", date(2026, 12, 15))

    readiness = service.readiness("batch-1")

    assert readiness.ready is False
    assert FileType.ACCOUNT_DAILY in readiness.missing_types


def test_acceptance_low_confidence_field_requires_confirmation() -> None:
    analysis = normalize_batch(
        [
            ImageExtractionResult(
                source_asset_id="image-1",
                fields={
                    "fan_change": VisionField(
                        value=-18,
                        confidence=0.5,
                        evidence_text="-18",
                        validation_status="needs_confirmation",
                    )
                },
                warnings=[],
            )
        ]
    )

    report = validate_analysis(analysis)

    assert report.can_analyze is True
    assert report.needs_confirmation[0].code == "LOW_CONFIDENCE_FIELD"


@pytest.mark.asyncio
async def test_acceptance_high_risk_alert() -> None:
    dispatched: list[str] = []
    dispatcher = AlertDispatcher(lambda alert: dispatched.append(alert["subject_id"]))

    result = await dispatcher.dispatch(
        {"subject_id": "account-1", "risk_level": "high", "realtime": True}
    )

    assert result.status == "sent"
    assert dispatched == ["account-1"]


def test_deployment_declares_runtime_services() -> None:
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")

    for service in (
        "api:",
        "worker:",
        "beat:",
        "event_listener:",
        "postgres:",
        "redis:",
        "minio:",
    ):
        assert service in compose


def test_runbook_documents_migrations_and_retry() -> None:
    runbook = (ROOT / "docs" / "operations-runbook.md").read_text(encoding="utf-8")

    assert "alembic upgrade head" in runbook
    assert "partial_failed" in runbook
    assert "重试" in runbook
