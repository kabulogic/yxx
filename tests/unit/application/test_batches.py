from dataclasses import replace
from datetime import date

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from feishu_ops.application.batches import BatchService
from feishu_ops.domain.enums import FileType
from feishu_ops.persistence.models import Base
from feishu_ops.storage.object_store import StoredAsset


def create_session_factory():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)

    def factory() -> Session:
        return Session(engine)

    return factory


def asset(file_type: FileType, name: str) -> StoredAsset:
    return StoredAsset(
        resource_key=f"resource-{name}",
        file_name=name,
        file_type=file_type,
        file_hash=f"hash-{name}",
        object_key=f"assets/{name}",
        content_type="application/octet-stream",
        size_bytes=10,
    )


def test_start_reports_missing_required_assets() -> None:
    service = BatchService(create_session_factory())
    service.create_batch("batch-1", "tenant-1", "chat-1", date(2026, 12, 15))
    service.attach_asset("batch-1", asset(FileType.TEAM_DETAIL, "team.xlsx"))

    result = service.readiness("batch-1")

    assert result.ready is False
    assert set(result.missing_types) == {
        FileType.ACCOUNT_DAILY,
        FileType.TEAM_LIST,
        FileType.VIOLATION_DETAIL,
    }


def test_unknown_file_is_not_ready() -> None:
    service = BatchService(create_session_factory())
    service.create_batch("batch-1", "tenant-1", "chat-1", date(2026, 12, 15))
    service.attach_asset("batch-1", asset(FileType.UNKNOWN, "unknown.bin"))

    result = service.readiness("batch-1")

    assert result.ready is False
    assert result.unknown_assets == ("unknown.bin",)


def test_asset_hash_prevents_duplicate_attachment() -> None:
    service = BatchService(create_session_factory())
    service.create_batch("batch-1", "tenant-1", "chat-1", date(2026, 12, 15))
    first = service.attach_asset("batch-1", asset(FileType.TEAM_DETAIL, "team.xlsx"))
    second = service.attach_asset(
        "batch-1",
        replace(asset(FileType.TEAM_DETAIL, "team-copy.xlsx"), file_hash=first.file_hash),
    )

    assert second.asset_id == first.asset_id
