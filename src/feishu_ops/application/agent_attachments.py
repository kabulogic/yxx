import asyncio
import csv
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any
from zipfile import BadZipFile

import httpx
from openpyxl.utils.exceptions import InvalidFileException  # type: ignore[import-untyped]
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from feishu_ops.api.agent_runtime import PiAgentClient
from feishu_ops.api.feishu_events import EventEnvelope
from feishu_ops.application.agent_requests import AgentRequest, build_agent_request
from feishu_ops.application.notification_settings import (
    resolve_celebration_threshold,
    resolve_management_chat_id,
)
from feishu_ops.application.operations_ingest import ingest_artifact_data
from feishu_ops.application.performance_preview import build_performance_preview
from feishu_ops.application.pi_business import (
    ARTIFACT_LABELS,
    ENGAGEMENT,
    FIRST_GIFT,
    PERFORMANCE,
    SCREENSHOTS,
    SESSIONS,
    TRAFFIC,
    business_result,
    canonicalize,
    delivery_id,
    update_submission,
)
from feishu_ops.application.pi_context import conversation, event_order
from feishu_ops.config import disabled_skill_names
from feishu_ops.delivery.cards import render_error_card
from feishu_ops.delivery.pi_cards import (
    actions_for,
    business_card,
    celebration_copy,
    celebration_png,
    performance_preview_card,
    safe_label,
)
from feishu_ops.delivery.sender import CardSender
from feishu_ops.extractors.attachment_archive import (
    ATTACHMENT_EXTENSIONS,
    ArchiveError,
    ArchiveMember,
    read_attachment_archive,
)
from feishu_ops.extractors.attachment_input import AttachmentInput, prepare_attachment
from feishu_ops.extractors.pi_canonical import AttachmentRecognition, read_mapped_table
from feishu_ops.integrations.feishu.client import FeishuClient
from feishu_ops.persistence.models import (
    AgentRunModel,
    ArtifactModel,
    DailySessionListModel,
    PiConversationModel,
    PiDeliveryModel,
    PiTeamModel,
)
from feishu_ops.skills.operations import operations_results
from feishu_ops.storage.object_store import FileSystemObjectStore
from feishu_ops.tools.authorization import ToolAuthorization, ToolAuthorizationError, ToolContext

logger = logging.getLogger(__name__)
ATTACHMENT_ERRORS = (ValueError, TypeError, BadZipFile, InvalidFileException, csv.Error)
ARCHIVE_RATE_LIMIT_DELAYS = (10, 20, 30, 60)
RECOGNITION_MESSAGE = (
    "识别本次上传的运营素材并返回 JSON。表格请同时返回 mapping 和零起点列号。"
    "流量明细请返回 session_start 和 traffic。粉丝截图请返回 fans。"
)


@dataclass(slots=True)
class RecognizedMember:
    member: ArchiveMember
    mime_type: str | None
    recognition: AttachmentRecognition | None
    rows: list[dict[str, object]]
    blocked: str | None = None


class AgentAttachmentService:
    def __init__(
        self,
        session_factory: Callable[[], Session],
        feishu: FeishuClient,
        pi: PiAgentClient,
        storage_root: str | Path,
        management_chat_id: str | None = None,
        disabled_skills: set[str] | None = None,
    ) -> None:
        self.sessions = session_factory
        self.feishu = feishu
        self.pi = pi
        self.storage_root = storage_root
        self.management_chat_id = management_chat_id
        self.disabled_skills = (
            set(disabled_skills) if disabled_skills is not None else disabled_skill_names()
        )
        self.batch_mode = False
        self.batch_receipts: list[dict[str, Any]] = []
        self.batch_artifact_ids: list[str] = []

    def begin_batch(self) -> None:
        self.batch_mode = True
        self.batch_receipts = []
        self.batch_artifact_ids = []

    def end_batch(self) -> list[dict[str, Any]]:
        self.batch_mode = False
        receipts = self.batch_receipts
        self.batch_receipts = []
        return receipts

    async def _notify_error(self, event: EventEnvelope, title: str, message: str) -> None:
        if self.batch_mode:
            self.batch_receipts.append({
                "title": title, "message": message, "artifact_type": None,
            })
            return
        await CardSender(self.feishu).send_for_message(
            event, render_error_card(title, message),
        )

    async def handle(self, event: EventEnvelope) -> None:
        operator_id = event.operator_id
        if not operator_id:
            await self._notify_error(event, "附件识别失败", "无法确认飞书发送者身份。")
            return
        tenant_scope = sha256(event.tenant_key.encode()).hexdigest()[:32]
        source_parts: list[object] = [event.tenant_key, event.message_id]
        post_image_index = event.payload.get("post_image_index")
        if post_image_index is not None:
            source_parts.append(post_image_index)
        source = json.dumps(source_parts, separators=(",", ":"))
        upload_id = sha256(source.encode()).hexdigest()
        run_id = f"upload-{upload_id}"
        agent_request = build_agent_request(event, run_id)
        order = event_order(event)
        try:
            with self.sessions() as session:
                state = conversation(session, agent_request)
                team_id = state.team_id if state and state.selection_order < order else None
                context = ToolContext(event.tenant_key, operator_id, run_id, team_id)
                ToolAuthorization.from_session(session).require(context, "artifact", "analyze")
                existing = session.scalar(select(AgentRunModel).where(AgentRunModel.run_id == run_id))
                completed = existing is not None
                result = (existing.result_payload or {}) if existing else {}
        except ToolAuthorizationError:
            detail = "请联系管理员开通当前团队的附件解析权限。"
            if team_id is None:
                detail = "请先发送「当前团队：团队名」，收到确认后重新上传。如无法选队，请联系管理员。"
            await self._notify_error(event, "附件识别未授权", detail)
            return
        if completed:
            if result:
                await self._deliver(event, request=agent_request.as_payload(), result=result)
            return

        try:
            file_name, key, resource_type = self._resource(event)
            response = await self.feishu.download_message_resource(
                event.message_id, key, resource_type,
            )
        except (ValueError, TypeError, httpx.HTTPStatusError):
            await self._notify_error(event, "附件读取失败", "请重新上传原始附件或 ZIP 文件。")
            return
        content_hash = sha256(response.content).hexdigest()
        suffix = Path(file_name).suffix.lower()
        is_archive = resource_type == "file" and suffix == ".zip"
        if (
            context.team_id and (is_archive or resource_type == "image" or suffix in ATTACHMENT_EXTENSIONS)
            and await self._reuse_upload(
                event, agent_request, context, order, content_hash, file_name, is_archive,
            )
        ):
            return
        try:
            if is_archive:
                members, skipped = read_attachment_archive(response.content)
            else:
                members, skipped = [], 0
        except ArchiveError as exc:
            await self._notify_error(event, "文件夹读取失败", str(exc))
            return
        except ATTACHMENT_ERRORS:
            await self._notify_error(event, "附件读取失败", "请重新上传原始附件或 ZIP 文件。")
            return
        if members:
            await self._handle_archive(
                event, agent_request, context, order, file_name, response.content, members, skipped,
            )
            return

        try:
            payload = prepare_attachment(file_name, response.content, resource_type == "image")
        except ATTACHMENT_ERRORS:
            logger.warning("Attachment download or format check failed for %s", run_id)
            await self._notify_error(
                event, "附件读取失败", "请重新上传 8 MB 以内的 CSV、XLSX 或图片。",
            )
            return

        artifact_id = f"artifact-{upload_id}"
        object_key = f"tenants/{tenant_scope}/artifacts/{upload_id}"
        request = build_agent_request(
            event, run_id, attachments=[{"artifact_id": artifact_id, "file_name": file_name}],
            team_id=team_id,
        ).as_payload()
        request["message"] = RECOGNITION_MESSAGE
        FileSystemObjectStore(self.storage_root).put(object_key, response.content, payload.mime_type)
        with self.sessions() as session:
            session.add(AgentRunModel(
                run_id=run_id, tenant_key=event.tenant_key, operator_id=operator_id,
                conversation_id=request["conversation_id"], message_id=event.message_id,
                status="running", request_payload=request,
            ))
            session.add(ArtifactModel(
                artifact_id=artifact_id, tenant_key=event.tenant_key, team_id=team_id,
                source_message_id=event.message_id, uploaded_by=operator_id,
                artifact_type="unknown", file_name=file_name, size_bytes=len(response.content),
                content_type=payload.mime_type or response.headers.get("content-type"),
                sha256=content_hash, object_key=object_key,
            ))
            try:
                session.commit()
            except IntegrityError:
                session.rollback()
                if session.scalar(select(AgentRunModel.id).where(AgentRunModel.run_id == run_id)):
                    return
                raise

        recognition = await self._recognize(request, payload)
        rows = self._read_rows(response.content, payload, recognition)
        with self.sessions() as session:
            run = session.scalars(select(AgentRunModel).where(AgentRunModel.run_id == run_id)).one()
            artifact = session.scalars(
                select(ArtifactModel).where(ArtifactModel.artifact_id == artifact_id)
            ).one()
            if recognition is None:
                run.status = "failed"
                run.error = "attachment_recognition_failed"
                artifact.recognition_status = "failed"
                message = "附件已保存，Pi 识别失败。请重新上传以重试。"
            else:
                kind = recognition.artifact_type
                artifact.artifact_type = kind if kind in ARTIFACT_LABELS else "unknown"
                artifact.business_date = recognition.business_date
                artifact.recognition_status = (
                    "needs_confirmation" if artifact.artifact_type == "unknown" else "recognized"
                )
                run.status = "completed"
                message = f"素材类型 **{ARTIFACT_LABELS[artifact.artifact_type]}**。"
            queued: list[str] = []
            if recognition is not None and artifact.artifact_type != "unknown":
                try:
                    confirmation, queued = self._persist(
                        session, artifact, recognition, rows, context, agent_request, order,
                        content=response.content,
                    )
                except ToolAuthorizationError:
                    confirmation = "附件已保存，请联系管理员开通该数据的所需权限。"
                message += confirmation or f"已归档业务数据 · {artifact.business_date}。"
            elif recognition is not None:
                message += "请确认素材类型后重新上传。"
            if artifact.validation_status not in {"valid", "pending_confirmation"}:
                artifact.validation_status = "needs_confirmation"
            result = {
                "receipt": message, "delivery_ids": queued,
                "artifact_type": artifact.artifact_type,
            }
            run.result_payload = result
            session.commit()
        await self._deliver(event, request=request, result=result)

    async def _reuse_upload(
        self, event: EventEnvelope, request: AgentRequest, context: ToolContext, order: str,
        content_hash: str, file_name: str, is_archive: bool,
    ) -> bool:
        with self.sessions() as session:
            team = session.get(PiTeamModel, (context.tenant_key, context.team_id), with_for_update=True)
            state = conversation(session, request)
            if not team or not team.active or not state or state.team_id != team.team_id:
                return False
            if state.selection_order >= order:
                return False
            existing = session.scalar(select(AgentRunModel).where(AgentRunModel.run_id == context.run_id))
            if existing is not None:
                payload, result = existing.request_payload, existing.result_payload
            else:
                reusable = self._reusable_artifacts(session, team, state, content_hash, order, is_archive)
                if not reusable:
                    return False
                auth = ToolAuthorization.from_session(session)
                try:
                    auth.require(context, "artifact", "analyze")
                    for group in {self._group(item) for item in reusable}:
                        auth.require(context, group, "read")
                        auth.require(context, group, "write")
                except ToolAuthorizationError:
                    return False
                payload, result = self._record_reuse(
                    session, team, state, request, context, reusable, order, file_name, is_archive,
                )
                session.commit()
        if result:
            await self._deliver(event, request=payload, result=result)
        return True

    @staticmethod
    def _reusable_artifacts(
        session: Session, team: PiTeamModel, state: PiConversationModel,
        content_hash: str, order: str, is_archive: bool,
    ) -> list[ArtifactModel]:
        scoped = select(ArtifactModel).where(
            ArtifactModel.tenant_key == team.tenant_key,
            ArtifactModel.team_id == team.team_id,
            ArtifactModel.recognition_status == "recognized",
        )
        same_content = scoped.where(ArtifactModel.sha256 == content_hash).order_by(ArtifactModel.id.desc())
        if is_archive:
            archives = session.scalars(same_content.where(ArtifactModel.artifact_type == "folder_zip"))
            for archive in archives:
                expected = (archive.canonical_data or {}).get("members")
                if not isinstance(expected, int) or expected < 1:
                    continue
                members = list(session.scalars(scoped.where(
                    ArtifactModel.source_message_id == archive.source_message_id,
                    ArtifactModel.artifact_type.in_(SCREENSHOTS | PERFORMANCE | {SESSIONS}),
                    ArtifactModel.validation_status == "valid",
                ).order_by(ArtifactModel.id)))
                if len(members) == expected and all(item.canonical_data and item.business_date for item in members):
                    return members
            return []
        allowed_kinds = PERFORMANCE | {SESSIONS, TRAFFIC}
        if (
            state.session_key and state.session_date and state.session_order
            and state.session_order < order and state.session_expires_at
            and state.session_expires_at > datetime.now(UTC).replace(tzinfo=None)
        ):
            allowed_kinds |= {FIRST_GIFT, ENGAGEMENT}
        for artifact in session.scalars(same_content.where(
            ArtifactModel.artifact_type.in_(allowed_kinds),
            ArtifactModel.validation_status == "valid",
        )):
            if not artifact.canonical_data or not artifact.business_date:
                continue
            if artifact.artifact_type in {FIRST_GIFT, ENGAGEMENT} and (
                artifact.session_key != state.session_key or artifact.business_date != state.session_date
            ):
                continue
            return [artifact]
        return []

    def _record_reuse(
        self, session: Session, team: PiTeamModel, state: PiConversationModel,
        request: AgentRequest, context: ToolContext, artifacts: list[ArtifactModel], order: str,
        file_name: str, is_archive: bool,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        candidates: dict[tuple[date | None, str, str | None], ArtifactModel] = {}
        for item in artifacts:
            if not is_archive and item.artifact_type == TRAFFIC and (
                not state.session_order or state.session_order < order
            ):
                state.session_key = item.session_key
                state.session_date = item.business_date
                state.session_order = order
                state.session_expires_at = datetime.now(UTC).replace(tzinfo=None) + timedelta(hours=2)
            group = self._group(item)
            if item.artifact_type != FIRST_GIFT:
                candidates[(item.business_date, group, item.session_key)] = item
        queued = []
        for artifact in candidates.values():
            queued.extend(self._queue_analysis(session, team, artifact, context)[1])
            session.flush()
        payload = {
            **request.as_payload(), "message": "复用已归档的运营素材。", "team_id": team.team_id,
            "attachments": [{"artifact_id": item.artifact_id, "file_name": item.file_name} for item in artifacts],
        }
        title = "文件夹处理结果" if is_archive else "素材接收结果"
        receipt = (
            f"**{safe_label(file_name)}** 已处理过，已复用 **{len(artifacts)}** 项归档素材。"
            if is_archive else f"素材类型 **{ARTIFACT_LABELS[artifacts[0].artifact_type]}**。"
            f"已复用归档数据 · {artifacts[0].business_date}。"
        )
        result = {"receipt": receipt, "receipt_title": title, "delivery_ids": queued}
        session.add(AgentRunModel(
            run_id=context.run_id, tenant_key=context.tenant_key, operator_id=context.operator_id,
            conversation_id=request.conversation_id, message_id=request.message_id, status="completed",
            request_payload=payload, result_payload=result,
        ))
        return payload, result

    async def _handle_archive(
        self, event: EventEnvelope, request: AgentRequest, context: ToolContext, order: str,
        file_name: str, content: bytes, members: list[ArchiveMember], skipped: int,
    ) -> None:
        sender = CardSender(self.feishu)
        if context.team_id is None:
            await sender.send_for_message(event, render_error_card(
                "请先设置当前团队", "发送「当前团队：团队名」，再上传文件夹 ZIP。",
            ))
            return
        archive_id = f"artifact-{context.run_id.removeprefix('upload-')}"
        request_payload = request.as_payload()
        request_payload["team_id"] = context.team_id
        request_payload["message"] = "识别文件夹 ZIP 中的运营素材。"
        request_payload["attachments"] = [{"artifact_id": archive_id, "file_name": file_name}]

        recognized = []
        blocked = None
        for member in members:
            if blocked:
                recognized.append(RecognizedMember(member, None, None, [], blocked))
                continue
            item = await self._recognize_archive_member(member, archive_id, request_payload)
            blocked = item.blocked
            recognized.append(item)
        with self.sessions() as session:
            team = session.get(PiTeamModel, (context.tenant_key, context.team_id), with_for_update=True)
            state = conversation(session, request)
            if (
                not team or not team.active or not state
                or state.team_id != team.team_id or state.selection_order >= order
            ):
                result = None
            else:
                auth = ToolAuthorization.from_session(session)
                try:
                    auth.require(context, "artifact", "analyze")
                except ToolAuthorizationError:
                    result = None
                else:
                    run = session.scalar(select(AgentRunModel).where(
                        AgentRunModel.run_id == context.run_id,
                    ))
                    if run is not None:
                        result = run.result_payload
                    else:
                        result = self._commit_archive(
                            session, team, context, request, request_payload, order, archive_id,
                            file_name, content, recognized, skipped,
                        )
                        session.commit()
        if result is None:
            await sender.send_for_message(event, render_error_card(
                "文件夹需要确认", "请确认当前团队和附件解析权限后重新上传。",
            ))
            return
        await self._deliver(event, request=request_payload, result=result)

    async def _recognize_archive_member(
        self, member: ArchiveMember, archive_id: str, request: dict[str, Any],
    ) -> RecognizedMember:
        try:
            payload = prepare_attachment(member.path.name, member.content, False)
        except ATTACHMENT_ERRORS:
            return RecognizedMember(member, None, None, [])
        member_request = {
            **request,
            "run_id": f"member-{sha256((archive_id + str(member.path)).encode()).hexdigest()}",
            "message": RECOGNITION_MESSAGE,
            "attachments": [{"artifact_id": archive_id, "file_name": member.path.name[:512]}],
        }
        for attempt in range(len(ARCHIVE_RATE_LIMIT_DELAYS) + 1):
            try:
                recognition = await self._recognize(member_request, payload, report_rate_limit=True)
            except httpx.HTTPStatusError as exc:
                if exc.response.headers.get("x-pi-error-code") == "model_usage_limit":
                    return RecognizedMember(member, None, None, [], "模型已到用量上限，请在恢复后重传。")
                if attempt == len(ARCHIVE_RATE_LIMIT_DELAYS):
                    return RecognizedMember(member, None, None, [], "模型繁忙，请稍后重传。")
                await asyncio.sleep(ARCHIVE_RATE_LIMIT_DELAYS[attempt])
                continue
            return RecognizedMember(
                member, payload.mime_type, recognition,
                self._read_rows(member.content, payload, recognition),
            )
        raise AssertionError("Archive recognition attempts exhausted")

    def _commit_archive(
        self, session: Session, team: PiTeamModel, context: ToolContext, request: AgentRequest,
        request_payload: dict[str, Any], order: str, archive_id: str, file_name: str, content: bytes,
        members: list[RecognizedMember], skipped: int,
    ) -> dict[str, Any]:
        store = FileSystemObjectStore(self.storage_root)
        scope = sha256(context.tenant_key.encode()).hexdigest()[:32]
        object_prefix = f"tenants/{scope}/artifacts"
        archive_key = f"{object_prefix}/{archive_id.removeprefix('artifact-')}"
        store.put(archive_key, content, "application/zip")
        session.add(ArtifactModel(
            artifact_id=archive_id, tenant_key=context.tenant_key, team_id=team.team_id,
            uploaded_by=context.operator_id, source_message_id=request.message_id,
            artifact_type="folder_zip", file_name=file_name, size_bytes=len(content),
            content_type="application/zip", sha256=sha256(content).hexdigest(),
            object_key=archive_key, recognition_status="recognized",
            canonical_data={"members": len(members), "skipped": skipped},
        ))
        dates: dict[date, set[str]] = {}
        candidates: dict[tuple[date, str, str | None], ArtifactModel] = {}
        issues: list[str] = []
        registered: list[dict[str, str]] = []
        valid = 0
        anchors: dict[PurePosixPath, set[datetime]] = {}
        pending_deliveries: list[str] = []
        for item in members:
            source = item.recognition
            if source is None or source.artifact_type != TRAFFIC or source.traffic is None:
                continue
            start = source.session_time()
            if start is not None and source.business_date in {None, start.date()}:
                anchors.setdefault(item.member.path.parent, set()).add(
                    start.replace(second=0, microsecond=0),
                )
        all_starts = set().union(*anchors.values())
        for item in members:
            recognized = item.recognition
            path = item.member.path
            if item.blocked:
                issues.append(f"{safe_label(path.name)} · {item.blocked}")
                continue
            if recognized is None or recognized.artifact_type not in ARTIFACT_LABELS:
                issues.append(f"{safe_label(path.name)} · 素材未识别，请核对格式或清晰度。")
                continue
            if recognized.artifact_type == "unknown":
                issues.append(f"{safe_label(path.name)} · 素材类型待确认。")
                continue
            if recognized.artifact_type in {FIRST_GIFT, ENGAGEMENT} and not recognized.session_start:
                nearby = {
                    start for start in anchors.get(path.parent, all_starts)
                    if recognized.business_date in {None, start.date()}
                }
                if len(nearby) == 1:
                    recognized = recognized.model_copy(update={
                        "session_start": next(iter(nearby)).isoformat(),
                    })
                else:
                    issues.append(
                        f"{safe_label(path.name)} · 请将粉丝截图和同场流量明细放在同一子文件夹。",
                    )
                    continue
            member_key = sha256((archive_id + str(path)).encode()).hexdigest()
            artifact = ArtifactModel(
                artifact_id=f"artifact-{member_key}",
                tenant_key=context.tenant_key, team_id=team.team_id, uploaded_by=context.operator_id,
                source_message_id=request.message_id, artifact_type=recognized.artifact_type,
                business_date=recognized.business_date, file_name=path.name[:512],
                size_bytes=len(item.member.content), content_type=item.mime_type,
                sha256=sha256(item.member.content).hexdigest(), object_key=f"{object_prefix}/{member_key}",
                recognition_status="recognized", validation_status="pending",
            )
            store.put(artifact.object_key, item.member.content, artifact.content_type)
            session.add(artifact)
            registered.append({"artifact_id": artifact.artifact_id, "member_path": str(path)[:1024]})
            member_deliveries: list[str] = []
            try:
                issue, member_deliveries = self._persist(
                    session, artifact, recognized, item.rows, context, request, order,
                    from_archive=True, content=item.member.content,
                )
            except ToolAuthorizationError:
                issue = "请联系管理员开通该类素材的归档权限。"
            if artifact.validation_status == "pending_confirmation":
                pending_deliveries.extend(member_deliveries)
                continue
            if issue or artifact.business_date is None:
                artifact.validation_status = "needs_confirmation"
                issues.append(f"{safe_label(path.name)} · {issue or '请核对业务日期。'}")
                continue
            group = self._group(artifact)
            day = artifact.business_date
            dates.setdefault(day, set()).add(group)
            if artifact.artifact_type != FIRST_GIFT:
                candidates[(day, group, artifact.session_key)] = artifact
            valid += 1
        session.flush()
        for day, groups in dates.items():
            update_submission(session, team, day, groups)
        queued = list(pending_deliveries)
        for artifact in candidates.values():
            queued.extend(self._queue_analysis(session, team, artifact, context)[1])
            session.flush()
        receipt_line = f"已归档 **{valid}** 项 · 待确认 **{len(issues)}** 项"
        if pending_deliveries:
            receipt_line += f" · 业绩表待确认 **{len(pending_deliveries)}** 项"
        receipt_line += f" · 跳过 **{skipped}** 项"
        lines = [
            f"**{safe_label(file_name)}**",
            receipt_line,
        ]
        lines.extend(f"- {issue}" for issue in issues[:8])
        if len(issues) > 8:
            lines.append(f"另有 {len(issues) - 8} 项待确认。")
        result = {"receipt": "\n".join(lines), "receipt_title": "文件夹处理结果", "delivery_ids": queued}
        session.add(AgentRunModel(
            run_id=context.run_id, tenant_key=context.tenant_key, operator_id=context.operator_id,
            conversation_id=request.conversation_id, message_id=request.message_id, status="completed",
            request_payload={**request_payload, "archive_members": registered}, result_payload=result,
        ))
        return result

    @staticmethod
    def _read_rows(
        content: bytes, payload: AttachmentInput, recognition: AttachmentRecognition | None,
    ) -> list[dict[str, object]]:
        if recognition and payload.tables and recognition.artifact_type in PERFORMANCE | {SESSIONS}:
            try:
                return read_mapped_table(content, payload, recognition)
            except ATTACHMENT_ERRORS:
                logger.info("Table mapping requires confirmation")
        return []

    @staticmethod
    def _group(artifact: ArtifactModel) -> str:
        if artifact.artifact_type in PERFORMANCE:
            return "performance"
        return "sessions" if artifact.artifact_type == SESSIONS else "screenshots"

    def _persist(
        self,
        session: Session,
        artifact: ArtifactModel,
        recognition: AttachmentRecognition,
        rows: list[dict[str, object]],
        context: ToolContext,
        request: AgentRequest,
        order: str,
        *,
        from_archive: bool = False,
        content: bytes | None = None,
    ) -> tuple[str | None, list[str]]:
        if not context.team_id:
            return "已保存附件。请发送「当前团队：团队名」并重新上传以归档业务数据。", []
        team = session.get(PiTeamModel, (context.tenant_key, context.team_id), with_for_update=True)
        state = conversation(session, request)
        if not team or not team.active or not state or state.team_id != team.team_id:
            return "请确认当前团队后重新上传。", []
        if state.selection_order >= order:
            return "请在确认当前团队后重新上传。", []
        group = AgentAttachmentService._group(artifact)
        auth = ToolAuthorization.from_session(session)
        auth.require(context, "artifact", "analyze")
        auth.require(context, group, "write")
        if issue := canonicalize(
            artifact, recognition, rows, state, order, use_conversation_session=not from_archive,
        ):
            return issue, []
        if artifact.business_date is None:
            return "请核对素材里的业务日期。", []
        if artifact.artifact_type in PERFORMANCE:
            preview = build_performance_preview(
                session, team, artifact, content,
                (artifact.canonical_data or {}).get("rows") or [],
            )
            preview["owner_open_id"] = context.operator_id
            preview["artifact_id"] = artifact.artifact_id
            artifact.canonical_data = {
                **(artifact.canonical_data or {}), "preview": preview,
            }
            artifact.validation_status = "pending_confirmation"
            preview_key = delivery_id(
                context.tenant_key, team.team_id, "performance_preview", artifact.artifact_id,
            )
            row = session.get(PiDeliveryModel, preview_key)
            if row is None:
                session.add(PiDeliveryModel(
                    delivery_id=preview_key, tenant_key=context.tenant_key,
                    team_id=team.team_id, business_date=artifact.business_date,
                    kind="performance_preview",
                    payload={
                        "result": preview, "team": team.name,
                        "recipient": context.operator_id, "dataset": "performance",
                        "artifact_id": artifact.artifact_id,
                    },
                ))
            session.flush()
            return "已读取业绩表，请在下方核对更新内容，确认无误后点击「确认并保存」。", [preview_key]
        artifact.validation_status = "valid"
        ingest_artifact_data(
            session,
            team,
            artifact.artifact_id,
            artifact.artifact_type,
            artifact.session_key,
            artifact.business_date,
            recognition,
            content,
            canonical_rows=(artifact.canonical_data or {}).get("rows") or [],
        )
        if from_archive:
            return None, []
        session.flush()
        update_submission(session, team, artifact.business_date, {group})
        if self.batch_mode:
            self.batch_artifact_ids.append(artifact.artifact_id)
            return None, []
        return self._queue_analysis(session, team, artifact, context)

    def _queue_analysis(
        self, session: Session, team: PiTeamModel, artifact: ArtifactModel, context: ToolContext,
    ) -> tuple[str | None, list[str]]:
        group = AgentAttachmentService._group(artifact)
        auth = ToolAuthorization.from_session(session)
        try:
            auth.require(context, group, "read")
            auth.require(context, group, "send")
            can_analyze = True
        except ToolAuthorizationError:
            can_analyze = False
        threshold = resolve_celebration_threshold(session, context.tenant_key)
        queued: list[str] = []
        celebration_waves: float | None = None
        analysis: tuple[str, dict[str, Any], str] | None = None
        if can_analyze:
            analysis = business_result(
                session, team, artifact, celebration_threshold=threshold,
            )
            if analysis is not None:
                skill, result, signature = analysis
                if skill not in self.disabled_skills:
                    key = delivery_id(context.tenant_key, team.team_id, context.operator_id, skill,
                                      artifact.business_date, signature)
                    existing = session.get(PiDeliveryModel, key)
                    if existing is not None and not existing.message_id:
                        existing.payload = {**existing.payload, "result": result}
                    elif existing is not None and existing.payload.get("result") != result:
                        key = delivery_id(key, json.dumps(result, sort_keys=True, ensure_ascii=False))
                        existing = session.get(PiDeliveryModel, key)
                    if existing is None:
                        session.add(PiDeliveryModel(
                            delivery_id=key, tenant_key=context.tenant_key, team_id=team.team_id,
                            business_date=artifact.business_date, kind=skill,
                            payload={"result": result, "team": team.name,
                                     "recipient": context.operator_id, "dataset": group},
                        ))
                        queued.append(key)
                    elif not existing.message_id:
                        queued.append(key)
                if result.get("celebration_required"):
                    celebration_waves = float(result["daily_sound_waves"])
        elif artifact.artifact_type in PERFORMANCE:
            # 喜报只依赖数据是否超过阈值，不依赖上传人的查看/分析权限。
            # 这里只计算当日总音浪，不把分析卡片排入待发送队列。
            result_only = business_result(
                session, team, artifact, celebration_threshold=threshold,
            )
            if result_only is not None and result_only[1].get("celebration_required"):
                celebration_waves = float(result_only[1]["daily_sound_waves"])
        if (
            celebration_waves is None
            and artifact.artifact_type == SESSIONS
            and artifact.business_date is not None
        ):
            day_total = session.scalar(select(func.coalesce(func.sum(DailySessionListModel.wave), 0)).where(
                DailySessionListModel.tenant_key == team.tenant_key,
                DailySessionListModel.team_id == team.team_id,
                DailySessionListModel.biz_date == artifact.business_date,
            )) or 0
            if float(day_total) > threshold:
                celebration_waves = float(day_total)
        if celebration_waves is not None and artifact.business_date is not None:
            celebration_key = delivery_id(
                context.tenant_key, team.team_id, "celebration", artifact.business_date,
            )
            existing_celebration = session.get(PiDeliveryModel, celebration_key)
            if existing_celebration is None:
                session.add(PiDeliveryModel(
                    delivery_id=celebration_key, tenant_key=context.tenant_key,
                    team_id=team.team_id, business_date=artifact.business_date,
                    kind="celebration",
                    payload={"waves": celebration_waves,
                             "recipient": context.operator_id, "dataset": group,
                             "team": team.name, "threshold": threshold},
                ))
                queued.append(celebration_key)
            elif not existing_celebration.message_id:
                existing_celebration.payload = {
                    **existing_celebration.payload,
                    "recipient": context.operator_id, "dataset": group,
                }
                queued.append(celebration_key)
        if can_analyze:
            for skill, result, signature in operations_results(
                session, team, artifact, disabled_skills=self.disabled_skills,
            ):
                op_key = delivery_id(
                    context.tenant_key, team.team_id, context.operator_id, skill,
                    artifact.business_date, signature,
                )
                op_existing = session.get(PiDeliveryModel, op_key)
                if op_existing is not None and not op_existing.message_id:
                    op_existing.payload = {**op_existing.payload, "result": result}
                elif op_existing is not None and op_existing.payload.get("result") != result:
                    op_key = delivery_id(op_key, json.dumps(result, sort_keys=True, ensure_ascii=False))
                    op_existing = session.get(PiDeliveryModel, op_key)
                if op_existing is None:
                    session.add(PiDeliveryModel(
                        delivery_id=op_key, tenant_key=context.tenant_key, team_id=team.team_id,
                        business_date=artifact.business_date, kind=skill,
                        payload={"result": result, "team": team.name,
                                 "recipient": context.operator_id, "dataset": group},
                    ))
                    queued.append(op_key)
                elif not op_existing.message_id:
                    queued.append(op_key)
        if not can_analyze and not queued:
            return "已归档业务数据。当前权限仅支持本次归档。", []
        if not queued and analysis is None and artifact.artifact_type in {TRAFFIC, ENGAGEMENT}:
            return "已归档业务数据。补齐同场流量明细和点赞打赏截图后会自动研判。", []
        return None, queued

    async def confirm_performance_import(
        self, tenant_key: str, team_id: str, artifact_id: str,
        operator_id: str, event_id: str = "",
    ) -> None:
        issue: str | None = None
        queued: list[str] = []
        with self.sessions() as session:
            artifact = session.scalar(
                select(ArtifactModel).where(ArtifactModel.artifact_id == artifact_id)
            )
            team = session.get(PiTeamModel, (tenant_key, team_id))
            if (
                artifact is None or team is None
                or artifact.tenant_key != tenant_key or artifact.team_id != team_id
                or artifact.artifact_type not in PERFORMANCE
            ):
                return
            if artifact.validation_status == "valid":
                return
            preview = (artifact.canonical_data or {}).get("preview") or {}
            if not isinstance(preview, dict) or preview.get("owner_open_id") != operator_id:
                return
            try:
                content = FileSystemObjectStore(
                    self.storage_root,
                ).path_for(artifact.object_key).read_bytes()
            except OSError:
                logger.exception("performance preview file missing artifact=%s", artifact_id)
                return
            artifact.validation_status = "valid"
            try:
                ingest_artifact_data(
                    session, team, artifact.artifact_id, artifact.artifact_type,
                    artifact.session_key, artifact.business_date, None, content,
                    canonical_rows=(artifact.canonical_data or {}).get("rows") or [],
                )
                update_submission(session, team, artifact.business_date, {"performance"})
                context = ToolContext(
                    tenant_key, operator_id, f"confirm-{artifact_id}", team_id,
                )
                issue, queued = self._queue_analysis(session, team, artifact, context)
                session.commit()
            except Exception:
                session.rollback()
                logger.exception("performance confirm failed artifact=%s", artifact_id)
                return
        if issue:
            await self.feishu.send_message(
                "open_id", operator_id,
                {"text": f"业绩数据已保存，但分析卡片未生成：{issue}"},
                msg_type="text",
            )
            return
        if not queued:
            await self.feishu.send_message(
                "open_id", operator_id,
                {"text": "业绩数据已保存。"}, msg_type="text",
            )
            return
        envelope = EventEnvelope(
            event_id=event_id or artifact_id, event_type="card.action.trigger",
            app_id="", tenant_key=tenant_key, message_id=event_id or artifact_id,
            chat_id="", chat_type="p2p", message_type="text", content="",
            payload={}, sender_open_id=operator_id,
        )
        await self._deliver(
            envelope, request={"run_id": f"confirm-{artifact_id}"},
            result={"delivery_ids": queued},
        )

    async def finalize_batch(self, event: EventEnvelope) -> None:
        artifact_ids = list(self.batch_artifact_ids)
        self.batch_artifact_ids = []
        queued: list[tuple[ToolContext, list[str]]] = []
        with self.sessions() as session:
            artifacts: list[ArtifactModel] = []
            for artifact_id in artifact_ids:
                artifact = session.scalar(
                    select(ArtifactModel).where(ArtifactModel.artifact_id == artifact_id)
                )
                if artifact is not None and artifact.validation_status == "valid":
                    artifacts.append(artifact)
            grouped: dict[tuple[str, object], list[ArtifactModel]] = {}
            for artifact in artifacts:
                if artifact.artifact_type in SCREENSHOTS and artifact.session_key:
                    key: tuple[str, object] = ("session", artifact.session_key)
                else:
                    key = ("artifact", artifact.artifact_id)
                grouped.setdefault(key, []).append(artifact)
            groups: list[ArtifactModel] = []
            priority = {
                ENGAGEMENT: 3, FIRST_GIFT: 2, TRAFFIC: 1,
            }
            for items in grouped.values():
                best: ArtifactModel | None = None
                best_rank = -1
                for artifact in items:
                    rank = priority.get(artifact.artifact_type, 0)
                    if rank >= best_rank:
                        best = artifact
                        best_rank = rank
                if best is not None:
                    groups.append(best)
            for artifact in groups:
                if artifact.team_id is None:
                    continue
                team = session.get(PiTeamModel, (artifact.tenant_key, artifact.team_id))
                if team is None:
                    continue
                context = ToolContext(
                    artifact.tenant_key, artifact.uploaded_by,
                    f"batch-{artifact.artifact_id}", artifact.team_id,
                )
                _, delivery_ids = self._queue_analysis(session, team, artifact, context)
                if delivery_ids:
                    queued.append((context, delivery_ids))
            session.commit()
        for context, delivery_ids in queued:
            await self._deliver(
                event, request={"run_id": context.run_id},
                result={"delivery_ids": delivery_ids},
            )

    async def _deliver(
        self, event: EventEnvelope, request: dict[str, Any], result: dict[str, Any],
    ) -> None:
        receipt = result.get("receipt")
        if receipt and not result.get("receipt_sent"):
            with self.sessions() as session:
                run = session.scalar(select(AgentRunModel).where(
                    AgentRunModel.run_id == request["run_id"],
                ).with_for_update())
                if run is not None and not (run.result_payload or {}).get("receipt_sent"):
                    if self.batch_mode:
                        self.batch_receipts.append({
                            "title": result.get("receipt_title", "素材接收结果"),
                            "message": receipt,
                            "artifact_type": result.get("artifact_type"),
                        })
                    else:
                        await CardSender(self.feishu).send_for_message(
                            event, render_error_card(
                                result.get("receipt_title", "素材接收结果"), receipt,
                            ),
                        )
                    run.result_payload = {**(run.result_payload or {}), "receipt_sent": True}
                    session.commit()
        for key in result.get("delivery_ids", []):
            with self.sessions() as session:
                row = session.get(PiDeliveryModel, key, with_for_update=True)
                if row is None or row.message_id or row.tenant_key != event.tenant_key:
                    continue
                recipient = row.payload["recipient"]
                if not event.operator_id or recipient != event.operator_id:
                    continue
                if row.kind not in {"performance_preview", "celebration"}:
                    context = ToolContext(row.tenant_key, event.operator_id, request["run_id"], row.team_id)
                    try:
                        auth = ToolAuthorization.from_session(session)
                        auth.require(context, row.payload["dataset"], "read")
                        auth.require(context, row.payload["dataset"], "send")
                    except ToolAuthorizationError:
                        continue
                reply_type = "interactive"
                day = row.business_date.isoformat()
                target_type = "open_id"
                target = recipient
                if row.kind == "performance_preview":
                    content = performance_preview_card(
                        str(row.payload.get("team") or ""), day, row.payload["result"],
                        str(row.payload.get("artifact_id") or ""), row.team_id, recipient,
                    )
                elif row.kind == "celebration":
                    title, body = celebration_copy(
                        day, float(row.payload["waves"]), str(row.payload.get("team") or ""),
                    )
                    image_key = await self.feishu.upload_image(celebration_png(
                        day, row.payload["waves"],
                        team_name=str(row.payload.get("team") or ""),
                        threshold=int(row.payload.get("threshold") or 300_000),
                    ))
                    content = {
                        "zh_cn": {
                            "title": title,
                            "content": [
                                [{"tag": "text", "text": body}],
                                [{"tag": "img", "image_key": image_key}],
                            ],
                        },
                    }
                    reply_type = "post"
                    chat_id = self.management_chat_id or resolve_management_chat_id(
                        session, row.tenant_key,
                    )
                    if chat_id:
                        target_type = "chat_id"
                        target = chat_id
                else:
                    metrics = row.payload["result"]
                    actions = await self._skill_actions(request, row.kind, metrics)
                    content = business_card(row.kind, row.payload["team"], day, metrics, actions)
                row.message_id = await self.feishu.send_message(
                    target_type, target, content, msg_type=reply_type, idempotency_key=key,
                )
                session.commit()

    async def _skill_actions(
        self, request: dict[str, Any], skill: str, metrics: dict[str, Any],
    ) -> list[str]:
        choices = actions_for(skill, metrics)
        if skill not in {"performance-trend", "session-traffic-trend", "return-gift-potential-fans"}:
            return choices
        try:
            response = await self.pi.run({
                **request, "message": "根据已验证的业务指标选择建议顺序。",
                "business_analysis": {
                    "skill": skill, "actions": choices,
                    "metrics": {key: value for key, value in metrics.items() if not isinstance(value, list)},
                },
            })
            chosen = json.loads(response.get("text", "")).get("actions")
            if isinstance(chosen, list) and all(isinstance(item, str) and item in choices for item in chosen):
                return list(dict.fromkeys([*chosen, *choices]))
        except (httpx.HTTPError, ValueError, TypeError, AttributeError):
            logger.warning("Pi business summary unavailable for %s", request["run_id"])
        return choices

    async def _recognize(
        self, request: dict[str, object], payload: AttachmentInput, *, report_rate_limit: bool = False,
    ) -> AttachmentRecognition | None:
        try:
            result = await self.pi.run({
                **request, "attachment_input": payload.model_dump(exclude_none=True),
            })
            if result.get("status") != "completed":
                return None
            raw = result.get("text")
            if not isinstance(raw, str):
                return None
            text = raw.strip()
            fence = "\x60" * 3
            if text.startswith(fence) and text.endswith(fence):
                text = text.partition("\n")[2][:-3].strip()
            recognition = AttachmentRecognition.model_validate_json(text)
            if payload.image and recognition.artifact_type in PERFORMANCE | {SESSIONS}:
                return AttachmentRecognition(artifact_type="unknown")
            if payload.tables and recognition.artifact_type.endswith("_image"):
                return AttachmentRecognition(artifact_type="unknown")
            return recognition
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            if report_rate_limit and isinstance(exc, httpx.HTTPStatusError) and (
                exc.response.status_code == 429
                or exc.response.headers.get("x-pi-error-code") == "model_usage_limit"
            ):
                raise
            logger.warning("Pi attachment recognition failed for %s", request["run_id"])
            return None

    @staticmethod
    def _resource(event: EventEnvelope) -> tuple[str, str, str]:
        body = json.loads(event.content)
        if not isinstance(body, dict):
            raise TypeError("Invalid Feishu attachment")
        key = body.get("image_key" if event.message_type == "image" else "file_key")
        if not isinstance(key, str) or not key:
            raise ValueError("Missing Feishu resource key")
        name = PureWindowsPath(str(body.get("file_name") or "附件")).name
        return name[:512], key, event.message_type
