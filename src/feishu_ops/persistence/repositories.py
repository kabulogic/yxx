from datetime import date
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from feishu_ops.domain.enums import BatchStatus
from feishu_ops.domain.models import AssetRecord, Batch
from feishu_ops.persistence.models import AssetModel, BatchModel, MessageEventModel


class MessageEventRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def claim(self, message_id: str, payload: dict[str, Any]) -> bool:
        existing = self.session.scalar(
            select(MessageEventModel).where(MessageEventModel.message_id == message_id)
        )
        if existing is not None:
            return False

        self.session.add(MessageEventModel(message_id=message_id, payload=payload))
        try:
            self.session.commit()
        except IntegrityError:
            self.session.rollback()
            return False
        return True


class BatchRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def create(
        self,
        batch_id: str,
        tenant_key: str,
        chat_id: str,
        report_date: date,
    ) -> Batch:
        model = BatchModel(
            batch_id=batch_id,
            tenant_key=tenant_key,
            chat_id=chat_id,
            report_date=report_date,
            status=BatchStatus.COLLECTING.value,
        )
        self.session.add(model)
        self.session.commit()
        return self._to_domain(model)

    def get(self, batch_id: str) -> Batch | None:
        model = self.session.scalar(
            select(BatchModel).where(BatchModel.batch_id == batch_id)
        )
        return self._to_domain(model) if model else None

    def transition(
        self,
        batch_id: str,
        expected_status: BatchStatus,
        new_status: BatchStatus,
    ) -> Batch | None:
        current = self.get(batch_id)
        if current is None or current.status is not expected_status:
            return None

        updated = current.transition(new_status)
        result = self.session.execute(
            update(BatchModel)
            .where(
                BatchModel.batch_id == batch_id,
                BatchModel.status == expected_status.value,
            )
            .values(status=updated.status.value)
        )
        if result.rowcount != 1:
            self.session.rollback()
            return None
        self.session.commit()
        return updated

    @staticmethod
    def _to_domain(model: BatchModel) -> Batch:
        return Batch(
            batch_id=model.batch_id,
            tenant_key=model.tenant_key,
            chat_id=model.chat_id,
            report_date=model.report_date,
            status=BatchStatus(model.status),
        )


class AssetRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def attach(self, batch_id: str, asset: Any) -> AssetRecord:
        existing = self.session.scalar(
            select(AssetModel).where(
                AssetModel.batch_id == batch_id,
                AssetModel.file_hash == asset.file_hash,
            )
        )
        if existing is not None:
            return self._to_domain(existing)

        model = AssetModel(
            batch_id=batch_id,
            message_id=asset.message_id,
            resource_key=asset.resource_key,
            file_name=asset.file_name,
            file_type=asset.file_type.value,
            file_hash=asset.file_hash,
            object_key=asset.object_key,
            content_type=asset.content_type,
            size_bytes=asset.size_bytes,
        )
        self.session.add(model)
        self.session.commit()
        return self._to_domain(model)

    def list_by_batch(self, batch_id: str) -> list[AssetRecord]:
        models = self.session.scalars(
            select(AssetModel).where(AssetModel.batch_id == batch_id)
        ).all()
        return [self._to_domain(model) for model in models]

    @staticmethod
    def _to_domain(model: AssetModel) -> AssetRecord:
        return AssetRecord(
            asset_id=model.id,
            batch_id=model.batch_id,
            message_id=model.message_id,
            resource_key=model.resource_key,
            file_name=model.file_name,
            file_type=model.file_type,
            file_hash=model.file_hash,
            object_key=model.object_key,
            content_type=model.content_type,
            size_bytes=model.size_bytes,
        )
