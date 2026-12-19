from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

from sqlalchemy.orm import Session

from feishu_ops.domain.enums import BatchStatus, FileType
from feishu_ops.domain.models import AssetRecord, Batch
from feishu_ops.persistence.repositories import AssetRepository, BatchRepository
from feishu_ops.storage.object_store import StoredAsset


@dataclass(frozen=True, slots=True)
class ReadinessResult:
    ready: bool
    missing_types: tuple[FileType, ...]
    unknown_assets: tuple[str, ...]


class BatchService:
    legacy_required_file_types = frozenset(
        {
            FileType.TEAM_DETAIL,
            FileType.ACCOUNT_DAILY,
            FileType.TEAM_LIST,
            FileType.VIOLATION_DETAIL,
        }
    )
    real_data_required_file_types = frozenset(
        {
            FileType.ANCHOR_LIST,
            FileType.ANCHOR_OVERVIEW,
            FileType.ANCHOR_PROFILE,
            FileType.SESSION_LIST,
        }
    )

    def __init__(self, session_factory: Callable[[], Session]) -> None:
        self.session_factory = session_factory

    def create_batch(
        self,
        batch_id: str,
        tenant_key: str,
        chat_id: str,
        report_date: date,
        operator_open_id: str | None = None,
        team_name: str | None = None,
    ) -> Batch:
        with self.session_factory() as session:
            return BatchRepository(session).create(
                batch_id,
                tenant_key,
                chat_id,
                report_date,
                operator_open_id,
                team_name,
                "explicit" if team_name else None,
            )

    def attach_asset(self, batch_id: str, asset: StoredAsset) -> AssetRecord:
        with self.session_factory() as session:
            return AssetRepository(session).attach(batch_id, asset)

    def readiness(self, batch_id: str) -> ReadinessResult:
        with self.session_factory() as session:
            assets = AssetRepository(session).list_by_batch(batch_id)
        types = {FileType(asset.file_type) for asset in assets}
        real_data_started = bool(types & self.real_data_required_file_types)
        required = self.real_data_required_file_types if real_data_started else self.legacy_required_file_types
        missing = tuple(sorted(required - types, key=lambda item: item.value))
        unknown = tuple(sorted(asset.file_name for asset in assets if asset.file_type == FileType.UNKNOWN.value))
        return ReadinessResult(
            ready=not missing and not unknown,
            missing_types=missing,
            unknown_assets=unknown,
        )

    def start(self, batch_id: str) -> Batch | None:
        readiness = self.readiness(batch_id)
        if not readiness.ready:
            return None
        with self.session_factory() as session:
            repository = BatchRepository(session)
            batch = repository.get(batch_id)
            if batch is None:
                return None
            if batch.status is BatchStatus.COLLECTING:
                return repository.transition(batch_id, BatchStatus.COLLECTING, BatchStatus.READY)
            return batch
