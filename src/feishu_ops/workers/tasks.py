import asyncio
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from feishu_ops.api.feishu_events import parse_event
from feishu_ops.application.agent_attachments import AgentAttachmentService
from feishu_ops.application.agent_runtime import AgentRunService
from feishu_ops.application.chat_data import answer_chat
from feishu_ops.application.pi_business import delivery_id
from feishu_ops.application.pi_context import event_order, select_team
from feishu_ops.config import get_settings
from feishu_ops.delivery.pi_cards import team_upload_card, team_upload_form
from feishu_ops.delivery.sender import CardSender
from feishu_ops.integrations.feishu.auth import TenantTokenProvider
from feishu_ops.integrations.feishu.client import FeishuClient
from feishu_ops.integrations.pi_agent import PiAgentClient
from feishu_ops.persistence.database import create_database_engine, create_session_factory
from feishu_ops.scheduler.pi_missing_submissions import send_missing_submissions
from feishu_ops.workers.celery_app import celery_app


@celery_app.task(  # type: ignore[untyped-decorator]
    name="feishu_ops.send_upload_form", autoretry_for=(httpx.HTTPError,),
    retry_backoff=True, retry_kwargs={"max_retries": 3},
)
def send_upload_form_task(tenant_key: str, operator_id: str, event_id: str) -> None:
    settings = get_settings()

    async def send() -> None:
        async with httpx.AsyncClient(base_url="https://open.feishu.cn") as client:
            feishu = FeishuClient(TenantTokenProvider(settings, client), client)
            await feishu.send_message(
                "open_id", operator_id, team_upload_form(operator_id),
                idempotency_key=delivery_id("upload-form", tenant_key, operator_id, event_id),
            )

    asyncio.run(send())


@celery_app.task(  # type: ignore[untyped-decorator]
    name="feishu_ops.process_message_event", autoretry_for=(httpx.HTTPError,),
    retry_backoff=True, retry_kwargs={"max_retries": 3},
)
def process_message_event_task(payload: dict[str, Any]) -> None:
    event = parse_event(payload, {})
    settings = get_settings()
    engine = create_database_engine(settings.database_url)
    session_factory = create_session_factory(engine)
    token_provider = TenantTokenProvider(settings)
    feishu_client = FeishuClient(token_provider)
    pi = PiAgentClient(settings.pi_agent_url, settings.pi_agent_timeout_seconds)

    async def process() -> None:
        if event.message_type == "folder":
            await CardSender(feishu_client).send_text_for_message(
                event, "飞书只向机器人提供文件夹名称。请将整个文件夹压缩为 ZIP 后发送。",
            )
            return
        if event.message_type in {"file", "image"}:
            await AgentAttachmentService(
                session_factory,
                feishu_client,
                pi,
                settings.object_store_path,
            ).handle(event)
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


@celery_app.task(bind=True, name="feishu_ops.check_pi_missing_submissions")  # type: ignore[untyped-decorator]
def check_pi_missing_submissions_task(task: Any, business_date: str | None = None) -> int:
    settings = get_settings()
    day = date.fromisoformat(business_date) if business_date else datetime.now(
        ZoneInfo(settings.timezone),
    ).date()
    engine = create_database_engine(settings.database_url)

    async def process() -> int:
        async with httpx.AsyncClient(base_url="https://open.feishu.cn") as client:
            return await send_missing_submissions(
                create_session_factory(engine), FeishuClient(TenantTokenProvider(settings), client), day,
            )

    try:
        return asyncio.run(process())
    except (httpx.HTTPError, RuntimeError) as exc:
        raise task.retry(exc=exc, args=(day.isoformat(),), countdown=60, max_retries=3) from exc
    finally:
        engine.dispose()
