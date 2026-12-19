import asyncio
from collections.abc import Callable
from datetime import date
from typing import Any, Protocol

from feishu_ops.api.feishu_events import parse_event
from feishu_ops.application.agent_runtime import AgentRunService
from feishu_ops.application.analysis import BatchAnalysisService
from feishu_ops.application.message_processor import MessageProcessor
from feishu_ops.application.message_routing import extract_event_text, should_use_legacy_batch_flow
from feishu_ops.config import get_settings
from feishu_ops.delivery.cards import render_text_card
from feishu_ops.delivery.sender import CardSender
from feishu_ops.integrations.feishu.auth import TenantTokenProvider
from feishu_ops.integrations.feishu.client import FeishuClient
from feishu_ops.integrations.pi_agent import PiAgentClient
from feishu_ops.persistence.database import create_database_engine, create_session_factory
from feishu_ops.scheduler.daily_operations_report import DailyOperationsReport
from feishu_ops.workers.celery_app import celery_app
from feishu_ops.workers.pipeline import AnalysisPipeline

_pipeline_factory: Callable[[], AnalysisPipeline] | None = None


class DailyReportRunner(Protocol):
    async def run_for_date(self, report_date: date) -> int:
        ...


_daily_report_factory: Callable[[], DailyReportRunner] | None = None


def configure_pipeline(factory: Callable[[], AnalysisPipeline]) -> None:
    global _pipeline_factory
    _pipeline_factory = factory


def configure_daily_report(factory: Callable[[], DailyReportRunner]) -> None:
    global _daily_report_factory
    _daily_report_factory = factory


def _build_daily_report_runner() -> DailyOperationsReport:
    settings = get_settings()
    engine = create_database_engine(settings.database_url)
    session_factory = create_session_factory(engine)
    token_provider = TenantTokenProvider(settings)
    feishu_client = FeishuClient(token_provider)
    return DailyOperationsReport(settings, session_factory, feishu_client)


configure_daily_report(_build_daily_report_runner)


@celery_app.task(name="feishu_ops.process_message_event")  # type: ignore[untyped-decorator]
def process_message_event_task(payload: dict[str, Any]) -> None:
    settings = get_settings()
    engine = create_database_engine(settings.database_url)
    session_factory = create_session_factory(engine)
    token_provider = TenantTokenProvider(settings)
    feishu_client = FeishuClient(token_provider)
    event = parse_event(payload, {})

    async def process() -> None:
        if event.message_type == "text" and not should_use_legacy_batch_flow(
            extract_event_text(event.content)
        ):
            request = AgentRunService(session_factory).create_from_event(event)
            result = await PiAgentClient(
                settings.pi_agent_url,
                settings.pi_agent_timeout_seconds,
            ).run(request.as_payload())
            text = str(result.get("text") or "Pi Agent 没有返回可展示的内容")
            await CardSender(feishu_client).send_for_message(event, render_text_card(text))
            return
        processor = MessageProcessor(
            settings,
            session_factory,
            feishu_client,
            lambda batch_id, event_payload: run_batch_task.delay(batch_id, event_payload),
        )
        await processor.handle(event)

    asyncio.run(process())


@celery_app.task(name="feishu_ops.run_batch")  # type: ignore[untyped-decorator]
def run_batch_task(batch_id: str, event_payload: dict[str, Any] | None = None) -> None:
    if event_payload is None:
        raise ValueError("event payload is required to send batch results")
    settings = get_settings()
    engine = create_database_engine(settings.database_url)
    session_factory = create_session_factory(engine)
    token_provider = TenantTokenProvider(settings)
    feishu_client = FeishuClient(token_provider)
    asyncio.run(BatchAnalysisService(settings, session_factory, feishu_client).process(batch_id, event_payload))


@celery_app.task(name="feishu_ops.daily_report")  # type: ignore[untyped-decorator]
def daily_report_task(report_date: str) -> int:
    if _daily_report_factory is None:
        raise RuntimeError("daily report scheduler has not been configured")
    scheduler = _daily_report_factory()
    result = asyncio.run(scheduler.run_for_date(date.fromisoformat(report_date)))
    return int(result)
