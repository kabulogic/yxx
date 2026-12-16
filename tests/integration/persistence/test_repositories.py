from datetime import date

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from feishu_ops.domain.enums import BatchStatus
from feishu_ops.persistence.models import Base
from feishu_ops.persistence.repositories import (
    BatchRepository,
    MessageEventRepository,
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
