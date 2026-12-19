from collections.abc import Callable
from pathlib import Path
from typing import Any

from feishu_ops.api.feishu_events import parse_event
from feishu_ops.config import Settings
from feishu_ops.delivery.alert_router import AlertRouter
from feishu_ops.delivery.cards import render_result_card
from feishu_ops.delivery.sender import CardSender
from feishu_ops.domain.enums import BatchStatus, FileType
from feishu_ops.domain.models import AssetRecord, Batch
from feishu_ops.extractors.contracts import ExcelExtractionResult
from feishu_ops.extractors.excel import ExcelExtractor
from feishu_ops.extractors.image import ImageExtractionResult, VisionExtractor
from feishu_ops.integrations.feishu.client import FeishuClient
from feishu_ops.integrations.model_gateway import ModelGateway
from feishu_ops.persistence.repositories import (
    AssetRepository,
    BatchRepository,
    SkillRunRepository,
)
from feishu_ops.skills.contracts import SkillRunResult
from feishu_ops.skills.runner import SkillRunner
from feishu_ops.storage.object_store import FileSystemObjectStore, StoredAsset
from feishu_ops.validation.normalizer import normalize_batch
from feishu_ops.validation.rules import validate_analysis


class BatchAnalysisService:
    def __init__(
        self,
        settings: Settings,
        session_factory: Callable[[], Any],
        feishu_client: FeishuClient,
    ) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self.feishu_client = feishu_client
        self.object_store = FileSystemObjectStore(settings.object_store_path)
        self.card_sender = CardSender(feishu_client)

    async def process(self, batch_id: str, event_payload: dict[str, Any]) -> None:
        batch, assets = self._begin(batch_id)
        extractions: list[ExcelExtractionResult | ImageExtractionResult] = []
        excel_extractor = ExcelExtractor()
        vision_extractor = VisionExtractor(
            ModelGateway(self.settings),
            self.settings.vision_confidence_threshold,
        )
        for asset in assets:
            stored = self._stored_asset(asset)
            if stored.file_type is FileType.SCREENSHOT:
                extractions.append(await vision_extractor.extract(stored))
            else:
                extractions.append(excel_extractor.extract(stored, batch.report_date))

        self._transition(batch_id, BatchStatus.EXTRACTING, BatchStatus.VALIDATING)
        analysis = normalize_batch(extractions)
        if batch.team_name:
            analysis.team_name = batch.team_name
        report = validate_analysis(analysis)
        if report.errors:
            self._transition(batch_id, BatchStatus.VALIDATING, BatchStatus.PARTIAL_FAILED)
            return

        self._transition(batch_id, BatchStatus.VALIDATING, BatchStatus.ANALYZING)
        runner = SkillRunner(
            ModelGateway(self.settings),
            self.settings.model_name,
            self.settings.skills_path,
        )
        outputs: dict[str, dict[str, Any]] = {}
        skill_failed = False
        alert_router = AlertRouter(self.settings, self.session_factory, self.feishu_client)
        definitions = runner.markdown_definitions or runner.legacy_definitions
        for skill_name in definitions:
            result = await runner.run(skill_name, report)
            self._record_skill_run(result, batch_id)
            if result.status == "succeeded":
                outputs[skill_name] = {
                    "title": definitions[skill_name].title or skill_name,
                    "output": result.output,
                }
                await alert_router.dispatch(batch, skill_name, result.output)
            else:
                skill_failed = True

        final_status = BatchStatus.PARTIAL_FAILED if skill_failed else BatchStatus.COMPLETED
        self._transition(batch_id, BatchStatus.ANALYZING, final_status)
        event = parse_event(event_payload, {})
        await self.card_sender.send_for_message(
            event,
            render_result_card({"skills": outputs}),
        )

    def _begin(self, batch_id: str) -> tuple[Batch, list[AssetRecord]]:
        with self.session_factory() as session:
            repository = BatchRepository(session)
            batch = repository.get(batch_id)
            if batch is None:
                raise ValueError(f"unknown batch {batch_id}")
            if batch.status in {
                BatchStatus.READY,
                BatchStatus.PARTIAL_FAILED,
                BatchStatus.FAILED,
                BatchStatus.COMPLETED,
            }:
                batch = repository.transition(batch_id, batch.status, BatchStatus.QUEUED)
            if batch is None:
                raise ValueError(f"batch {batch_id} is not ready")
            batch = repository.transition(batch_id, BatchStatus.QUEUED, BatchStatus.EXTRACTING)
            if batch is None:
                raise ValueError(f"batch {batch_id} could not enter extraction")
            assets = AssetRepository(session).list_by_batch(batch_id)
            return batch, assets

    def _transition(self, batch_id: str, expected: BatchStatus, target: BatchStatus) -> None:
        with self.session_factory() as session:
            if BatchRepository(session).transition(batch_id, expected, target) is None:
                raise RuntimeError(f"batch {batch_id} transition failed")

    def _stored_asset(self, asset: Any) -> StoredAsset:
        path = self.object_store.path_for(asset.object_key)
        return StoredAsset(
            resource_key=asset.resource_key,
            file_name=asset.file_name,
            file_type=FileType(asset.file_type),
            file_hash=asset.file_hash,
            object_key=asset.object_key,
            content_type=asset.content_type,
            size_bytes=asset.size_bytes or path.stat().st_size,
            message_id=asset.message_id,
            local_path=str(Path(path)),
        )

    def _record_skill_run(self, result: SkillRunResult, batch_id: str) -> None:
        with self.session_factory() as session:
            SkillRunRepository(session).record(
                batch_id=batch_id,
                skill_name=result.skill_name,
                skill_version=result.skill_version,
                model_version=result.model_version,
                status=result.status,
                output=result.output,
                error=result.error,
            )
