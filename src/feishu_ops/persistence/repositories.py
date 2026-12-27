from datetime import UTC, date, datetime
from typing import Any, cast

from sqlalchemy import desc, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from feishu_ops.domain.enums import BatchStatus
from feishu_ops.domain.models import AssetRecord, Batch
from feishu_ops.persistence.models import (
    AgentRunModel,
    AlertModel,
    ArtifactModel,
    AssetModel,
    BatchModel,
    DailySubmissionModel,
    MessageEventModel,
    OperatorPermissionModel,
    SkillRunModel,
    ToolCallModel,
    UserModel,
)


class MessageEventRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def claim(
        self, message_id: str, payload: dict[str, Any], *, tenant_key: str | None = None,
    ) -> bool:
        conditions = [MessageEventModel.message_id == message_id]
        if tenant_key:
            conditions.append(MessageEventModel.tenant_key == tenant_key)
        existing = self.session.scalar(
            select(MessageEventModel).where(*conditions)
        )
        if existing is not None:
            return False

        self.session.add(MessageEventModel(
            message_id=message_id, tenant_key=tenant_key, payload=payload,
        ))
        try:
            self.session.commit()
        except IntegrityError:
            self.session.rollback()
            return False
        return True


class OperatorPermissionRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def grant(
        self,
        tenant_key: str,
        operator_id: str,
        role: str,
        dataset: str,
        actions: list[str],
        team_scope: list[str] | None = None,
        active: bool = True,
    ) -> OperatorPermissionModel:
        model = OperatorPermissionModel(
            tenant_key=tenant_key,
            operator_id=operator_id,
            role=role,
            dataset=dataset,
            actions=sorted(set(actions)),
            team_scope=sorted(set(team_scope)) if team_scope else None,
            active=active,
        )
        self.session.add(model)
        self.session.commit()
        return model

    def authorize(
        self,
        tenant_key: str,
        operator_id: str,
        dataset: str,
        action: str,
        team_id: str | None = None,
    ) -> bool:
        if not operator_id:
            return False
        now = datetime.now(UTC).replace(tzinfo=None)
        models = self.session.scalars(
            select(OperatorPermissionModel).where(
                OperatorPermissionModel.tenant_key == tenant_key,
                OperatorPermissionModel.operator_id == operator_id,
                OperatorPermissionModel.dataset == dataset,
                OperatorPermissionModel.active.is_(True),
            )
        ).all()
        for model in models:
            if action not in model.actions:
                continue
            if model.effective_from and model.effective_from > now:
                continue
            if model.effective_until and model.effective_until <= now:
                continue
            scope = model.team_scope or []
            if scope and "*" not in scope and team_id not in scope:
                continue
            return True
        return self._authorize_admin_grant(
            tenant_key, operator_id, dataset, action, team_id,
        )

    def _authorize_admin_grant(
        self,
        tenant_key: str,
        operator_id: str,
        dataset: str,
        action: str,
        team_id: str | None,
    ) -> bool:
        """Bridge admin-web users and grants into the existing Feishu tool checks."""
        from feishu_ops.admin.service import can as admin_can

        user = self.session.scalars(
            select(UserModel).where(
                UserModel.tenant_key == tenant_key,
                UserModel.feishu_open_id == operator_id,
                UserModel.status == "active",
            )
        ).first()
        if user is None:
            return False
        dataset_map = {
            "artifact": "traffic",
            "screenshots": "traffic",
            "submission": "team_profile",
        }
        action_map = {"write": "upload", "send": "analyze"}
        return admin_can(
            self.session,
            user,
            dataset_map.get(dataset, dataset),
            action_map.get(action, action),
            team_id,
        )


class AgentRunRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def create(
        self,
        run_id: str,
        tenant_key: str,
        operator_id: str,
        conversation_id: str,
        message_id: str,
        request_payload: dict[str, Any],
        status: str = "created",
    ) -> AgentRunModel:
        model = AgentRunModel(
            run_id=run_id,
            tenant_key=tenant_key,
            operator_id=operator_id,
            conversation_id=conversation_id,
            message_id=message_id,
            request_payload=request_payload,
            status=status,
        )
        self.session.add(model)
        self.session.commit()
        return model

    def get(self, run_id: str) -> AgentRunModel | None:
        return self.session.scalar(select(AgentRunModel).where(AgentRunModel.run_id == run_id))


class ToolCallRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def create(
        self,
        tool_call_id: str,
        run_id: str,
        tenant_key: str,
        operator_id: str,
        tool_name: str,
        idempotency_key: str,
        input_payload: dict[str, Any],
        status: str = "queued",
    ) -> ToolCallModel:
        model = ToolCallModel(
            tool_call_id=tool_call_id,
            run_id=run_id,
            tenant_key=tenant_key,
            operator_id=operator_id,
            tool_name=tool_name,
            idempotency_key=idempotency_key,
            input_payload=input_payload,
            status=status,
        )
        self.session.add(model)
        self.session.commit()
        return model

    def get_by_idempotency(self, run_id: str, idempotency_key: str) -> ToolCallModel | None:
        return self.session.scalar(
            select(ToolCallModel).where(
                ToolCallModel.run_id == run_id,
                ToolCallModel.idempotency_key == idempotency_key,
            )
        )


class ArtifactRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def create(
        self,
        artifact_id: str,
        tenant_key: str,
        source_message_id: str,
        uploaded_by: str,
        artifact_type: str,
        file_name: str,
        sha256: str,
        object_key: str,
        team_id: str | None = None,
        business_date: date | None = None,
        content_type: str | None = None,
        size_bytes: int | None = None,
    ) -> ArtifactModel:
        model = ArtifactModel(
            artifact_id=artifact_id,
            tenant_key=tenant_key,
            team_id=team_id,
            source_message_id=source_message_id,
            uploaded_by=uploaded_by,
            business_date=business_date,
            artifact_type=artifact_type,
            file_name=file_name,
            content_type=content_type,
            size_bytes=size_bytes,
            sha256=sha256,
            object_key=object_key,
        )
        self.session.add(model)
        self.session.commit()
        return model

    def get(self, artifact_id: str) -> ArtifactModel | None:
        return self.session.scalar(
            select(ArtifactModel).where(ArtifactModel.artifact_id == artifact_id)
        )


class DailySubmissionRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def upsert(
        self,
        submission_id: str,
        tenant_key: str,
        team_id: str,
        business_date: date,
        data_group: str,
        status: str,
        received_artifact_ids: list[str],
        missing_artifact_types: list[str],
    ) -> DailySubmissionModel:
        model = self.session.scalar(
            select(DailySubmissionModel).where(
                DailySubmissionModel.tenant_key == tenant_key,
                DailySubmissionModel.team_id == team_id,
                DailySubmissionModel.business_date == business_date,
                DailySubmissionModel.data_group == data_group,
            )
        )
        if model is None:
            model = DailySubmissionModel(
                submission_id=submission_id,
                tenant_key=tenant_key,
                team_id=team_id,
                business_date=business_date,
                data_group=data_group,
            )
            self.session.add(model)
        model.status = status
        model.received_artifact_ids = received_artifact_ids
        model.missing_artifact_types = missing_artifact_types
        model.last_checked_at = datetime.now(UTC).replace(tzinfo=None)
        self.session.commit()
        return model


class BatchRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def create(
        self,
        batch_id: str,
        tenant_key: str,
        chat_id: str,
        report_date: date,
        operator_open_id: str | None = None,
        team_name: str | None = None,
        team_source: str | None = None,
    ) -> Batch:
        model = BatchModel(
            batch_id=batch_id,
            tenant_key=tenant_key,
            chat_id=chat_id,
            report_date=report_date,
            operator_open_id=operator_open_id,
            team_name=team_name,
            team_source=team_source,
            team_status="confirmed" if team_name else "pending",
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

    def latest_for_chat(self, chat_id: str, report_date: date) -> Batch | None:
        model = self.session.scalar(
            select(BatchModel)
            .where(BatchModel.chat_id == chat_id, BatchModel.report_date == report_date)
            .order_by(desc(BatchModel.created_at))
            .limit(1)
        )
        return self._to_domain(model) if model else None

    def list_completed_for_date(self, report_date: date) -> list[Batch]:
        models = self.session.scalars(
            select(BatchModel)
            .where(
                BatchModel.report_date == report_date,
                BatchModel.status == BatchStatus.COMPLETED.value,
            )
            .order_by(BatchModel.created_at)
        ).all()
        return [self._to_domain(model) for model in models]

    def latest_collecting_for_chat(
        self,
        chat_id: str,
        report_date: date | None = None,
    ) -> Batch | None:
        filters = [
            BatchModel.chat_id == chat_id,
            BatchModel.status == BatchStatus.COLLECTING.value,
        ]
        if report_date is not None:
            filters.append(BatchModel.report_date == report_date)
        model = self.session.scalar(
            select(BatchModel)
            .where(*filters)
            .order_by(desc(BatchModel.created_at))
            .limit(1)
        )
        return self._to_domain(model) if model else None

    def update_report_date(self, batch_id: str, report_date: date) -> Batch | None:
        model = self.session.scalar(
            select(BatchModel).where(BatchModel.batch_id == batch_id)
        )
        if model is None or model.status not in {
            BatchStatus.COLLECTING.value,
            BatchStatus.READY.value,
            BatchStatus.PARTIAL_FAILED.value,
            BatchStatus.FAILED.value,
        }:
            return None
        model.report_date = report_date
        self.session.commit()
        return self._to_domain(model)

    def update_team(self, batch_id: str, team_name: str, source: str = "explicit") -> Batch | None:
        model = self.session.scalar(
            select(BatchModel).where(BatchModel.batch_id == batch_id)
        )
        if model is None or model.status not in {
            BatchStatus.COLLECTING.value,
            BatchStatus.READY.value,
            BatchStatus.PARTIAL_FAILED.value,
            BatchStatus.FAILED.value,
        }:
            return None
        model.team_name = team_name.strip()
        model.team_source = source
        model.team_status = "confirmed"
        self.session.commit()
        return self._to_domain(model)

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
        result = cast(CursorResult[Any], self.session.execute(
            update(BatchModel)
            .where(
                BatchModel.batch_id == batch_id,
                BatchModel.status == expected_status.value,
            )
            .values(status=updated.status.value)
        ))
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
            operator_open_id=model.operator_open_id,
            team_name=model.team_name,
            team_source=model.team_source,
            team_status=model.team_status,
            status=BatchStatus(model.status),
        )


class AssetRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def attach(
        self, batch_id: str, asset: Any, tenant_key: str | None = None,
    ) -> AssetRecord:
        if tenant_key is None:
            tenant_key = self.session.scalar(
                select(BatchModel.tenant_key).where(BatchModel.batch_id == batch_id)
            )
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
            tenant_key=tenant_key,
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

    def list_by_batch(
        self, batch_id: str, tenant_key: str | None = None,
    ) -> list[AssetRecord]:
        query = select(AssetModel).where(AssetModel.batch_id == batch_id)
        if tenant_key is not None:
            query = query.where(AssetModel.tenant_key == tenant_key)
        models = self.session.scalars(query).all()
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


class SkillRunRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def record(
        self,
        batch_id: str,
        skill_name: str,
        skill_version: str,
        model_version: str,
        status: str,
        output: dict[str, Any] | None = None,
        error: str | None = None,
        tenant_key: str | None = None,
    ) -> None:
        if tenant_key is None:
            tenant_key = self.session.scalar(
                select(BatchModel.tenant_key).where(BatchModel.batch_id == batch_id)
            )
        self.session.add(
            SkillRunModel(
                batch_id=batch_id,
                tenant_key=tenant_key,
                skill_name=skill_name,
                skill_version=skill_version,
                model_version=model_version,
                status=status,
                output=output,
                error=error,
            )
        )
        self.session.commit()

    def list_by_batches(
        self, batch_ids: list[str], tenant_key: str | None = None,
    ) -> list[SkillRunModel]:
        if not batch_ids:
            return []
        query = select(SkillRunModel).where(SkillRunModel.batch_id.in_(batch_ids))
        if tenant_key is not None:
            query = query.where(SkillRunModel.tenant_key == tenant_key)
        return list(self.session.scalars(query.order_by(SkillRunModel.created_at)).all())


class AlertRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def record(
        self,
        batch_id: str,
        skill_name: str,
        subject_id: str | None,
        risk_level: str,
        owner_open_id: str | None,
        management_chat_id: str | None,
        payload: dict[str, Any],
        message_id: str | None = None,
        tenant_key: str | None = None,
    ) -> AlertModel:
        if tenant_key is None:
            tenant_key = self.session.scalar(
                select(BatchModel.tenant_key).where(BatchModel.batch_id == batch_id)
            )
        model = AlertModel(
            batch_id=batch_id,
            tenant_key=tenant_key,
            skill_name=skill_name,
            subject_id=subject_id,
            risk_level=risk_level,
            owner_open_id=owner_open_id,
            management_chat_id=management_chat_id,
            payload=payload,
            message_id=message_id,
        )
        self.session.add(model)
        self.session.commit()
        return model

    def list_for_date(
        self, report_date: date, tenant_key: str | None = None,
    ) -> list[AlertModel]:
        query = (
            select(AlertModel)
            .join(BatchModel, BatchModel.batch_id == AlertModel.batch_id)
            .where(BatchModel.report_date == report_date)
        )
        if tenant_key is not None:
            query = query.where(AlertModel.tenant_key == tenant_key)
        return list(self.session.scalars(query.order_by(AlertModel.created_at)).all())
