import asyncio
import json
import logging
from datetime import date, datetime, timedelta
from pathlib import PurePath
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import select

from feishu_ops.api.feishu_events import EventEnvelope, parse_event
from feishu_ops.application.agent_attachments import AgentAttachmentService
from feishu_ops.application.agent_runtime import AgentRunService
from feishu_ops.application.chat_data import answer_chat
from feishu_ops.application.pi_business import delivery_id
from feishu_ops.application.pi_context import event_order, select_team
from feishu_ops.config import disabled_skill_names, get_settings
from feishu_ops.delivery.cards import render_error_card
from feishu_ops.delivery.pi_cards import (
    actions_for,
    anchor_approval_card,
    batch_upload_receipt_card,
    business_card,
    team_upload_card,
    team_upload_form,
)
from feishu_ops.delivery.sender import CardSender
from feishu_ops.integrations.feishu.apps import FeishuAppError, resolve_tenant_app
from feishu_ops.integrations.feishu.auth import TenantTokenProvider
from feishu_ops.integrations.feishu.client import FeishuClient
from feishu_ops.integrations.pi_agent import PiAgentClient
from feishu_ops.persistence.database import create_database_engine, create_session_factory
from feishu_ops.persistence.models import PiDeliveryModel, PiTeamModel, UserModel
from feishu_ops.scheduler.pi_missing_submissions import send_missing_submissions
from feishu_ops.skills.operations import compute_anchor_support_guard_for_all_teams
from feishu_ops.workers.celery_app import celery_app

logger = logging.getLogger(__name__)


def _event_mentions(event: EventEnvelope) -> list[dict[str, Any]]:
    message = event.payload.get("event", {}).get("message", {})
    mentions = message.get("mentions") if isinstance(message, dict) else None
    if not isinstance(mentions, list):
        return []
    return [mention for mention in mentions if isinstance(mention, dict)]




def _post_attachments(event: EventEnvelope) -> list[dict[str, str]]:
    """Extract images and files from a Feishu rich-text post message."""
    if event.message_type != "post":
        return []
    try:
        body = json.loads(event.content)
    except (json.JSONDecodeError, TypeError):
        return []
    if not isinstance(body, dict):
        return []
    attachments: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    rows = body.get("content_v2", body.get("content"))
    if isinstance(rows, list):
        for row in rows:
            if not isinstance(row, list):
                continue
            for element in row:
                if not isinstance(element, dict) or element.get("tag") != "img":
                    continue
                image_key = element.get("image_key")
                if not isinstance(image_key, str) or not image_key:
                    continue
                key = ("image", image_key)
                if key in seen:
                    continue
                seen.add(key)
                attachments.append({
                    "key": image_key, "type": "image",
                    "name": f"图片{len(attachments) + 1}.png",
                })
    files = body.get("files")
    if isinstance(files, list):
        for item in files:
            if not isinstance(item, dict) or item.get("is_folder"):
                continue
            file_key = item.get("file_key") or item.get("fileKey")
            file_name = str(item.get("file_name") or item.get("fileName") or "附件")
            if not isinstance(file_key, str) or not file_key:
                continue
            suffix = PurePath(file_name).suffix.lower()
            resource_type = "image" if suffix in {".png", ".jpg", ".jpeg", ".webp"} else "file"
            key = (resource_type, file_key)
            if key in seen:
                continue
            seen.add(key)
            attachments.append({
                "key": file_key, "type": resource_type, "name": file_name,
            })
    return attachments


def _post_attachment_event(
    event: EventEnvelope, attachment: dict[str, str], index: int,
) -> EventEnvelope:
    resource_type = attachment["type"]
    body = {
        "image_key" if resource_type == "image" else "file_key": attachment["key"],
        "file_name": attachment["name"],
    }
    return EventEnvelope(
        event_id=f"{event.event_id}:att{index}",
        event_type=event.event_type,
        app_id=event.app_id,
        tenant_key=event.tenant_key,
        message_id=event.message_id,
        chat_id=event.chat_id,
        chat_type=event.chat_type,
        message_type=resource_type,
        content=json.dumps(body, ensure_ascii=False),
        payload={**event.payload, "post_image_index": index},
        sender_open_id=event.sender_open_id,
        sender_union_id=event.sender_union_id,
    )


def _post_image_event(event: EventEnvelope, image_key: str, index: int) -> EventEnvelope:
    return _post_attachment_event(
        event,
        {"key": image_key, "type": "image", "name": f"图片{index + 1}.png"},
        index,
    )


def _mentions_bot(mentions: list[dict[str, Any]], bot_open_id: str) -> bool:
    for mention in mentions:
        identity = mention.get("id")
        if isinstance(identity, dict) and identity.get("open_id") == bot_open_id:
            return True
    return False


@celery_app.task(  # type: ignore[untyped-decorator]
    name="feishu_ops.send_upload_form", autoretry_for=(httpx.HTTPError,),
    retry_backoff=True, retry_kwargs={"max_retries": 3},
)
def send_upload_form_task(tenant_key: str, operator_id: str, event_id: str) -> None:
    settings = get_settings()

    engine = create_database_engine(settings.database_url)
    session_factory = create_session_factory(engine)

    async def send() -> None:
        try:
            with session_factory() as session:
                credentials = resolve_tenant_app(session, tenant_key, settings)
        except FeishuAppError as exc:
            logger.warning("upload form skipped tenant=%s: %s", tenant_key, exc)
            return
        async with httpx.AsyncClient(base_url="https://open.feishu.cn") as client:
            feishu = FeishuClient(
                TenantTokenProvider(
                    settings, client, app_id=credentials.app_id,
                    app_secret=credentials.app_secret,
                ),
                client,
            )
            await feishu.send_message(
                "open_id", operator_id, team_upload_form(operator_id),
                idempotency_key=delivery_id("upload-form", tenant_key, operator_id, event_id),
            )

    try:
        asyncio.run(send())
    finally:
        engine.dispose()


@celery_app.task(  # type: ignore[untyped-decorator]
    name="feishu_ops.process_message_event", autoretry_for=(httpx.HTTPError,),
    retry_backoff=True, retry_kwargs={"max_retries": 3},
)
def process_message_event_task(payload: dict[str, Any]) -> None:
    event = parse_event(payload, {})
    settings = get_settings()
    engine = create_database_engine(settings.database_url)
    session_factory = create_session_factory(engine)
    try:
        with session_factory() as session:
            credentials = resolve_tenant_app(session, event.tenant_key, settings)
    except FeishuAppError as exc:
        logger.warning("message skipped tenant=%s: %s", event.tenant_key, exc)
        engine.dispose()
        return
    token_provider = TenantTokenProvider(
        settings, app_id=credentials.app_id, app_secret=credentials.app_secret,
    )
    feishu_client = FeishuClient(token_provider)
    pi = PiAgentClient(settings.pi_agent_url, settings.pi_agent_timeout_seconds)

    async def process() -> None:
        if event.chat_type != "p2p":
            mentions = _event_mentions(event)
            if not mentions:
                return
            try:
                bot_open_id = await feishu_client.bot_open_id()
            except Exception:
                logger.warning(
                    "group message skipped: failed to resolve bot identity message_id=%s",
                    event.message_id, exc_info=True,
                )
                return
            if not _mentions_bot(mentions, bot_open_id):
                return
        if event.message_type == "folder":
            await CardSender(feishu_client).send_text_for_message(
                event, "飞书只向机器人提供文件夹名称。请将整个文件夹压缩为 ZIP 后发送。",
            )
            return
        if event.message_type == "post":
            post_attachments = _post_attachments(event)
            if post_attachments:
                service = AgentAttachmentService(
                    session_factory, feishu_client, pi, settings.object_store_path,
                )
                batch = len(post_attachments) > 1
                if batch:
                    service.begin_batch()
                for index, attachment in enumerate(post_attachments):
                    synthetic = _post_attachment_event(event, attachment, index)
                    try:
                        await service.handle(synthetic)
                    except Exception:
                        logger.exception(
                            "post attachment processing failed message_id=%s index=%s",
                            event.message_id, index,
                        )
                        if batch:
                            service.batch_receipts.append({
                                "title": "附件处理失败",
                                "message": "附件处理失败，请稍后单独重新上传。",
                                "artifact_type": None,
                            })
                        else:
                            await CardSender(feishu_client).send_text_for_message(
                                event, f"第 {index + 1} 个附件处理失败，请单独重新上传。",
                            )
                if batch:
                    receipts = service.end_batch()
                    await CardSender(feishu_client).send_for_message(
                        event, batch_upload_receipt_card(len(post_attachments), receipts),
                    )
                    await service.finalize_batch(event)
                return
        if event.message_type in {"file", "image"}:
            try:
                await AgentAttachmentService(
                    session_factory,
                    feishu_client,
                    pi,
                    settings.object_store_path,
                ).handle(event)
            except Exception:
                logger.exception(
                    "attachment processing failed message_id=%s", event.message_id,
                )
                await CardSender(feishu_client).send_for_message(
                    event,
                    render_error_card(
                        "附件处理失败",
                        "处理附件时出现异常，数据已回滚。请稍后重新上传，或拆分为更小的 ZIP 重试。",
                    ),
                )
            return
        if event.message_type not in {"text", "post"}:
            await CardSender(feishu_client).send_text_for_message(
                event, "请发送文本、CSV、XLSX、图片或文件夹 ZIP。",
            )
            return
        order = event_order(event)
        request = AgentRunService(session_factory).create_from_event(event)
        if not request.message:
            await CardSender(feishu_client).send_text_for_message(
                event, "请发送文本，或单独上传 CSV、XLSX、图片和 ZIP。",
            )
            return
        sender = CardSender(feishu_client)
        with session_factory() as session:
            selection = select_team(session, request, order)
            if selection and selection.team_name:
                session.commit()
        if selection:
            if selection.team_name:
                await sender.send_for_message(event, team_upload_card(selection.team_name, selection.upload_groups))
            else:
                await sender.send_text_for_message(event, selection.message)
            return
        text = await answer_chat(session_factory, pi, request, settings.timezone)
        await sender.send_text_for_message(event, text)

    try:
        asyncio.run(process())
    finally:
        engine.dispose()


@celery_app.task(name="feishu_ops.confirm_performance_import")
def confirm_performance_import_task(
    tenant_key: str, team_id: str, artifact_id: str, operator_id: str, event_id: str,
) -> None:
    settings = get_settings()
    engine = create_database_engine(settings.database_url)
    session_factory = create_session_factory(engine)

    async def process() -> None:
        try:
            with session_factory() as session:
                credentials = resolve_tenant_app(session, tenant_key, settings)
        except FeishuAppError:
            logger.warning("performance confirm app missing tenant=%s", tenant_key)
            return
        async with httpx.AsyncClient(base_url="https://open.feishu.cn") as client:
            feishu = FeishuClient(
                TenantTokenProvider(
                    settings, client, app_id=credentials.app_id,
                    app_secret=credentials.app_secret,
                ),
                client,
            )
            service = AgentAttachmentService(
                session_factory, feishu,
                PiAgentClient(settings.pi_agent_url, settings.pi_agent_timeout_seconds),
                settings.object_store_path,
            )
            await service.confirm_performance_import(
                tenant_key, team_id, artifact_id, operator_id, event_id,
            )

    try:
        asyncio.run(process())
    finally:
        engine.dispose()


@celery_app.task(bind=True, name="feishu_ops.check_pi_missing_submissions")  # type: ignore[untyped-decorator]
def check_pi_missing_submissions_task(task: Any, business_date: str | None = None) -> int:
    settings = get_settings()
    day = date.fromisoformat(business_date) if business_date else datetime.now(
        ZoneInfo(settings.timezone),
    ).date() - timedelta(days=1)
    engine = create_database_engine(settings.database_url)

    async def process() -> int:
        session_factory = create_session_factory(engine)
        async with httpx.AsyncClient(base_url="https://open.feishu.cn") as client:
            def client_for(tenant_key: str) -> FeishuClient | None:
                try:
                    with session_factory() as session:
                        credentials = resolve_tenant_app(session, tenant_key, settings)
                except FeishuAppError as exc:
                    logger.warning("missing submissions skipped tenant=%s: %s", tenant_key, exc)
                    return None
                return FeishuClient(
                    TenantTokenProvider(
                        settings, client, app_id=credentials.app_id,
                        app_secret=credentials.app_secret,
                    ),
                    client,
                )
            return await send_missing_submissions(session_factory, client_for, day)

    try:
        return asyncio.run(process())
    except (httpx.HTTPError, RuntimeError) as exc:
        raise task.retry(exc=exc, args=(day.isoformat(),), countdown=60, max_retries=3) from exc
    finally:
        engine.dispose()


@celery_app.task(name="feishu_ops.run_anchor_support_guard")  # type: ignore[untyped-decorator]
def run_anchor_support_guard_task(business_date: str | None = None) -> int:
    if "anchor_support_guard" in disabled_skill_names():
        logger.info("anchor_support_guard is disabled; scheduled run skipped")
        return 0
    settings = get_settings()
    day = date.fromisoformat(business_date) if business_date else datetime.now(
        ZoneInfo(settings.timezone),
    ).date()
    engine = create_database_engine(settings.database_url)
    sessions = create_session_factory(engine)
    try:
        with sessions() as session:
            results = compute_anchor_support_guard_for_all_teams(session, day)
            queued: list[tuple[str, str, str, str, dict[str, Any], str]] = []
            for result in results:
                tenant_key = result["tenant_key"]
                team = session.get(PiTeamModel, (tenant_key, result["team_id"]))
                if team is None:
                    continue
                owner_recipient = team.reminder_operator_id
                if not owner_recipient and team.owner_operator_id:
                    owner = session.get(UserModel, (tenant_key, team.owner_operator_id))
                    owner_recipient = owner.feishu_open_id if owner is not None else None
                reviews = result.get("reviews", [])
                pending = result.get("pending_approvals", [])
                if reviews and owner_recipient:
                    signature = json.dumps(reviews, sort_keys=True, ensure_ascii=False, default=str)
                    key = delivery_id("anchor-support-owner", tenant_key, result["team_id"], signature)
                    row = session.get(PiDeliveryModel, key)
                    if row is None:
                        session.add(PiDeliveryModel(
                            delivery_id=key, tenant_key=tenant_key, team_id=result["team_id"],
                            business_date=day, kind="anchor_support_guard",
                            payload={"result": {**result, "pending_approvals": []},
                                     "team": team.name, "recipient": owner_recipient,
                                     "dataset": "performance"},
                        ))
                        queued.append((
                            tenant_key, key, owner_recipient, team.name, result, "owner",
                        ))
                if pending:
                    directors = session.scalars(
                        select(UserModel).where(
                            UserModel.tenant_key == tenant_key,
                            UserModel.role == "director",
                            UserModel.status == "active",
                            UserModel.feishu_open_id.is_not(None),
                        )
                    ).all()
                    signature = json.dumps(pending, sort_keys=True, ensure_ascii=False, default=str)
                    for director in directors:
                        if not director.feishu_open_id:
                            continue
                        key = delivery_id(
                            "anchor-support-approval", tenant_key, result["team_id"],
                            director.user_id, signature,
                        )
                        row = session.get(PiDeliveryModel, key)
                        if row is not None:
                            continue
                        session.add(PiDeliveryModel(
                            delivery_id=key, tenant_key=tenant_key, team_id=result["team_id"],
                            business_date=day, kind="anchor_support_approval",
                            payload={"result": result, "team": team.name,
                                     "recipient": director.feishu_open_id,
                                     "dataset": "performance"},
                        ))
                        queued.append((
                            tenant_key, key, director.feishu_open_id, team.name, result,
                            "approval",
                        ))
            session.commit()

        async def send() -> int:
            if not queued:
                return 0
            async with httpx.AsyncClient(base_url="https://open.feishu.cn") as client:
                sent = 0
                clients: dict[str, FeishuClient] = {}
                for tenant_key, key, recipient, team_name, result, card_kind in queued:
                    feishu = clients.get(tenant_key)
                    if feishu is None:
                        try:
                            with sessions() as session:
                                credentials = resolve_tenant_app(
                                    session, tenant_key, settings,
                                )
                        except FeishuAppError as exc:
                            logger.warning(
                                "anchor support skipped tenant=%s: %s", tenant_key, exc,
                            )
                            continue
                        feishu = FeishuClient(
                            TenantTokenProvider(
                                settings, client, app_id=credentials.app_id,
                                app_secret=credentials.app_secret,
                            ),
                            client,
                        )
                        clients[tenant_key] = feishu
                    if card_kind == "approval":
                        content = anchor_approval_card(result, team_name, day.isoformat())
                    else:
                        actions = actions_for("anchor_support_guard", result)
                        content = business_card(
                            "anchor_support_guard", team_name, day.isoformat(), result, actions,
                        )
                    message_id = await feishu.send_message(
                        "open_id", recipient, content, idempotency_key=key,
                    )
                    with sessions() as session:
                        row = session.get(PiDeliveryModel, key, with_for_update=True)
                        if row is not None:
                            row.message_id = message_id
                            session.commit()
                    sent += 1
                return sent

        return asyncio.run(send())
    finally:
        engine.dispose()
