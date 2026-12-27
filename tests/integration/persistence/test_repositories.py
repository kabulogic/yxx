from datetime import date
from types import SimpleNamespace

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from feishu_ops.domain.enums import BatchStatus
from feishu_ops.persistence.models import AssetModel, Base, SkillRunModel
from feishu_ops.persistence.repositories import (
    AssetRepository,
    BatchRepository,
    MessageEventRepository,
    SkillRunRepository,
)


def create_session() -> Session:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    return Session(engine)


def test_batch_transition_is_compare_and_set() -> None:
    with create_session() as session:
        repository = BatchRepository(session)
        repository.create(
            batch_id="batch-1",
            tenant_key="tenant-1",
            chat_id="chat-1",
            report_date=date(2026, 12, 15),
        )

        repository.transition("batch-1", BatchStatus.COLLECTING, BatchStatus.READY)
        result = repository.transition(
            "batch-1", BatchStatus.READY, BatchStatus.QUEUED
        )

        assert result.status is BatchStatus.QUEUED


def test_batch_transition_rejects_stale_expected_status() -> None:
    with create_session() as session:
        repository = BatchRepository(session)
        repository.create(
            batch_id="batch-1",
            tenant_key="tenant-1",
            chat_id="chat-1",
            report_date=date(2026, 12, 15),
        )

        repository.transition("batch-1", BatchStatus.COLLECTING, BatchStatus.READY)
        result = repository.transition(
            "batch-1", BatchStatus.COLLECTING, BatchStatus.QUEUED
        )

        assert result is None


def test_message_id_is_unique() -> None:
    with create_session() as session:
        repository = MessageEventRepository(session)

        first = repository.claim("message-1", {"event": "first"})
        second = repository.claim("message-1", {"event": "second"})

        assert first is True
        assert second is False


def test_legacy_asset_and_skill_run_get_tenant_from_batch() -> None:
    with create_session() as session:
        BatchRepository(session).create(
            batch_id="batch-1", tenant_key="tenant-1", chat_id="chat-1",
            report_date=date(2026, 12, 15),
        )
        asset = SimpleNamespace(
            message_id="message-1", resource_key="key", file_name="report.xlsx",
            file_type=SimpleNamespace(value="xlsx"), file_hash="hash-1",
            object_key="assets/hash-1/report.xlsx", content_type="application/xlsx",
            size_bytes=10,
        )
        AssetRepository(session).attach("batch-1", asset)
        SkillRunRepository(session).record(
            batch_id="batch-1", skill_name="s", skill_version="1",
            model_version="m", status="succeeded",
        )
        assert session.query(AssetModel).one().tenant_key == "tenant-1"
        assert session.query(SkillRunModel).one().tenant_key == "tenant-1"
