import json
import re
from datetime import date
from typing import Any
from uuid import uuid4

from feishu_ops.api.feishu_events import EventEnvelope
from feishu_ops.application.batches import BatchService
from feishu_ops.config import Settings
from feishu_ops.delivery.cards import (
    BatchView,
    render_ack_card,
    render_error_card,
    render_processing_card,
)
from feishu_ops.delivery.sender import CardSender
from feishu_ops.domain.enums import BatchStatus
from feishu_ops.domain.models import Batch
from feishu_ops.integrations.feishu.client import FeishuClient
from feishu_ops.persistence.repositories import AssetRepository, BatchRepository
from feishu_ops.storage.object_store import AssetDownloader, FileSystemObjectStore

START_COMMAND = re.compile(r"^\s*开始分析\s+(?P<report_date>\d{4}-\d{2}-\d{2})\s*$")
TEAM_COMMAND = re.compile(r"^\s*(?:当前团队|团队)\s*[:：=]\s*(?P<team_name>.+?)\s*$")


class MessageProcessor:
    def __init__(
        self,
        settings: Settings,
        session_factory: Any,
        feishu_client: FeishuClient,
        enqueue_batch: Any,
    ) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self.feishu_client = feishu_client
        self.enqueue_batch = enqueue_batch
        self.object_store = FileSystemObjectStore(settings.object_store_path)
        self.card_sender = CardSender(feishu_client)

    async def handle(self, event: EventEnvelope) -> None:
        content = self._decode_content(event.content)
        if event.message_type == "text":
            await self._handle_text(event, content)
            return
        if event.message_type in {"file", "image"}:
            await self._handle_asset(event, content)
            return
        await self._send_help(event)

    async def _handle_text(self, event: EventEnvelope, content: dict[str, Any]) -> None:
        text = self._normalize_text(str(content.get("text", "")))
        team_command = TEAM_COMMAND.match(text)
        if team_command is not None:
            await self._handle_team_context(event, team_command.group("team_name"))
            return
        command = START_COMMAND.match(text)
        if command is None:
            await self._send_help(event)
            return

        report_date = date.fromisoformat(command.group("report_date"))
        batch = self._get_or_create_batch(event, report_date)
        with self.session_factory() as session:
            batch = BatchRepository(session).update_report_date(batch.batch_id, report_date) or batch
        if batch.team_status != "confirmed":
            await self.card_sender.send_for_message(
                event,
                render_error_card("请先确认团队", "请先发送：`当前团队：团队名称`，再开始分析。"),
            )
            return
        with self.session_factory() as session:
            updated_batch = BatchRepository(session).update_report_date(batch.batch_id, report_date)
        if updated_batch is not None:
            batch = updated_batch
        readiness = BatchService(self.session_factory).readiness(batch.batch_id)
        view = self._batch_view(batch.batch_id, readiness)
        if not readiness.ready:
            await self.card_sender.send_for_message(event, render_ack_card(view))
            return

        started = BatchService(self.session_factory).start(batch.batch_id)
        if started is None:
            await self.card_sender.send_for_message(event, render_ack_card(view))
            return

        await self.card_sender.send_for_message(event, render_processing_card(view))
        try:
            self.enqueue_batch(batch.batch_id, event.payload)
        except Exception:  # noqa: BLE001 - user receives a failure card
            await self.card_sender.send_for_message(
                event,
                render_error_card("任务提交失败", "分析任务未能提交，请稍后重新发送开始分析命令。"),
            )

    async def _handle_asset(self, event: EventEnvelope, content: dict[str, Any]) -> None:
        resource_key = content.get("file_key") or content.get("image_key")
        if not isinstance(resource_key, str) or not resource_key:
            await self._send_help(event)
            return

        report_date = self._date_from_filename(str(content.get("file_name", ""))) or date.today()
        batch = self._get_or_create_batch(event, report_date)
        resource_type = "image" if event.message_type == "image" else "file"
        default_name = f"{resource_key}.png" if resource_type == "image" else f"{resource_key}.bin"
        file_name = str(content.get("file_name") or default_name)
        downloader = AssetDownloader(self.feishu_client, self.object_store)
        try:
            stored_asset = await downloader.download(
                event.message_id,
                resource_key,
                resource_type,
                file_name,
            )
        except Exception:  # noqa: BLE001 - user receives a failure card
            await self.card_sender.send_for_message(
                event,
                render_error_card("文件处理失败", f"文件 `{file_name}` 下载失败，请重新上传后再试。"),
            )
            return
        BatchService(self.session_factory).attach_asset(batch.batch_id, stored_asset)
        readiness = BatchService(self.session_factory).readiness(batch.batch_id)
        await self.card_sender.send_for_message(
            event,
            render_ack_card(self._batch_view(batch.batch_id, readiness)),
        )

    def _get_or_create_batch(self, event: EventEnvelope, report_date: date) -> Batch:
        with self.session_factory() as session:
            repository = BatchRepository(session)
            batch = repository.latest_collecting_for_chat(event.chat_id, report_date)
            if batch is None:
                batch = repository.latest_for_chat(event.chat_id, report_date)
            if batch is not None and batch.status in {
                BatchStatus.COLLECTING,
                BatchStatus.READY,
                BatchStatus.PARTIAL_FAILED,
                BatchStatus.FAILED,
            }:
                return batch
            return repository.create(
                batch_id=f"batch-{uuid4().hex}",
                tenant_key=event.tenant_key,
                chat_id=event.chat_id,
                report_date=report_date,
                operator_open_id=event.sender_open_id,
            )

    async def _handle_team_context(self, event: EventEnvelope, team_name: str) -> None:
        with self.session_factory() as session:
            batch = BatchRepository(session).latest_collecting_for_chat(event.chat_id)
        if batch is None:
            batch = self._get_or_create_batch(event, date.today())
        with self.session_factory() as session:
            updated = BatchRepository(session).update_team(batch.batch_id, team_name)
        if updated is None:
            await self.card_sender.send_for_message(
                event,
                render_error_card("团队设置失败", "当前批次已经开始处理，请新建批次后再设置团队。"),
            )
            return
        await self.card_sender.send_for_message(
            event,
            render_error_card("团队已确认", f"本批次团队：`{updated.team_name}`。现在可以继续上传文件。"),
        )

    def _batch_view(self, batch_id: str, readiness: Any) -> BatchView:
        with self.session_factory() as session:
            assets = BatchRepository(session)
            batch = assets.get(batch_id)
            asset_rows = []
            if batch is not None:
                asset_rows = AssetRepository(session).list_by_batch(batch_id)
        return BatchView(
            batch_id=batch_id,
            received_count=len(asset_rows),
            file_types=sorted({asset.file_type for asset in asset_rows}),
            missing_files=[item.value for item in readiness.missing_types],
            status="待补齐文件" if not readiness.ready else "已准备处理",
        )

    @staticmethod
    def _decode_content(content: str) -> dict[str, Any]:
        try:
            decoded = json.loads(content)
        except json.JSONDecodeError:
            return {"text": content}
        return decoded if isinstance(decoded, dict) else {"text": str(decoded)}

    @staticmethod
    def _normalize_text(text: str) -> str:
        text = re.sub(r"<at[^>]*>.*?</at>", "", text, flags=re.IGNORECASE | re.DOTALL)
        text = re.sub(r"^\s*@[^\s]+\s*", "", text)
        return text.strip()

    @staticmethod
    def _date_from_filename(file_name: str) -> date | None:
        match = re.search(r"((?:20)?\d{2})[-_](\d{2})[-_](\d{2})", file_name)
        if match is None:
            return None
        try:
            year, month, day = match.groups()
            full_year = int(year) if len(year) == 4 else 2000 + int(year)
            return date(full_year, int(month), int(day))
        except ValueError:
            return None

    async def _send_help(self, event: EventEnvelope) -> None:
        await self.card_sender.send_for_message(
            event,
            {
                "schema": "2.0",
                "header": {"template": "blue", "title": {"tag": "plain_text", "content": "使用说明"}},
                "body": {
                    "elements": [
                        {
                            "tag": "markdown",
                            "content": "请先上传 Excel 或截图，然后发送：`开始分析 YYYY-MM-DD`",
                        }
                    ]
                },
            },
        )
